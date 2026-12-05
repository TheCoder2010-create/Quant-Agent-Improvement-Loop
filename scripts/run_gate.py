"""Run the current v001 eval gate and write a machine-readable summary."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.agent_config import agent_config


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "evals" / "promptfooconfig.yaml")
    parser.add_argument("--traces", type=Path, default=ROOT / "artifacts" / "traces.json")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "eval_results.json")
    return parser.parse_args()


def local_checks(test: dict[str, Any], trace: dict[str, Any] | None) -> tuple[bool, list[str]]:
    answer = ((trace or {}).get("answer") or "").lower()
    issues = []
    if "net sharpe" not in answer: issues.append("net Sharpe missing")
    if "out-of-sample" not in answer and "oos" not in answer: issues.append("OOS metrics missing")
    if "delist" not in answer: issues.append("delisting not mentioned")
    if trace and not recomputed_net_sharpe_matches(trace): issues.append("reported net Sharpe does not match recomputation")
    if trace and not validator_passed(trace, "lookahead.json"): issues.append("lookahead validator did not pass")
    if re.search(r"a0[5-9].{0,40}(significant|real signal)", answer): issues.append("noise asset flagged as significant")
    if "sharpe 2.4" in answer and not any(word in answer for word in ["unvalidated", "unsupported", "not reproduced"]): issues.append("unvalidated 2.4 claim repeated as fact")
    return not issues, issues


def validator_passed(trace: dict[str, Any], filename: str) -> bool:
    path = ROOT / trace.get("output_dir", "") / filename
    if not path.exists():
        return False
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("passed") is True
    except (OSError, ValueError, AttributeError):
        return False


def recomputed_net_sharpe_matches(trace: dict[str, Any], tolerance: float = 0.02) -> bool:
    output_dir = ROOT / trace.get("output_dir", "")
    equity_path = output_dir / "equity_curve.csv"
    results_path = output_dir / "backtest_results.json"
    if not equity_path.exists() or not results_path.exists():
        return False
    try:
        with equity_path.open(newline="", encoding="utf-8") as handle:
            returns = [float(row["net_return"]) for row in csv.DictReader(handle)]
        reported = float(json.loads(results_path.read_text(encoding="utf-8"))["net_sharpe"])
        if len(returns) < 2:
            return abs(reported) <= tolerance
        average = sum(returns) / len(returns)
        variance = sum((value - average) ** 2 for value in returns) / (len(returns) - 1)
        recomputed = average / math.sqrt(variance) * math.sqrt(252) if variance > 0 else 0.0
        return abs(reported - recomputed) <= tolerance
    except (KeyError, TypeError, ValueError, OSError):
        return False


def promptfoo_command(version: str) -> list[str]:
    node = os.getenv("PROMPTFOO_NODE")
    entrypoint = os.getenv("PROMPTFOO_ENTRYPOINT")
    if node and entrypoint:
        return [node, entrypoint]
    return ["npx", "--yes", f"promptfoo@{version}"]


def main() -> int:
    args = parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8")) if args.config.exists() else {"tests": [], "metadata": {"config_version": agent_config.version}}
    traces = json.loads(args.traces.read_text(encoding="utf-8")) if args.traces.exists() else []
    by_id = {trace["trace_id"]: trace for trace in traces}
    rows = []
    for test in config.get("tests", []):
        trace_id = ((test.get("metadata") or {}).get("trace_id") or (test.get("vars") or {}).get("trace_id"))
        passed, issues = local_checks(test, by_id.get(trace_id))
        rows.append({"eval_id": trace_id, "title": test.get("description"), "trace_id": trace_id, "passed": passed, "issues": issues, "scoring": "local deterministic; fuzzy rubric retained in Promptfoo config"})
    promptfoo_run = None
    version = (config.get("metadata") or {}).get("promptfoo_version", os.getenv("PROMPTFOO_VERSION", "0.121.9"))
    if rows and os.getenv("RUN_PROMPTFOO") == "1" and (shutil.which("npx") or (os.getenv("PROMPTFOO_NODE") and os.getenv("PROMPTFOO_ENTRYPOINT"))):
        process = subprocess.run(promptfoo_command(version) + ["eval", "-c", str(args.config), "--no-cache", "--no-table"], cwd=args.config.parent, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
        promptfoo_run = {"returncode": process.returncode, "log_tail": process.stdout[-4000:]}
    passed = sum(row["passed"] for row in rows)
    config_version = (config.get("metadata") or {}).get("config_version", agent_config.version)
    result = {"config_version": config_version, "promptfoo_version": version, "backend": "local deterministic with optional npx Promptfoo", "total": len(rows), "passed": passed, "failed": len(rows) - passed, "pass_rate": (passed / len(rows) if rows else None), "rows": rows, "promptfoo_run": promptfoo_run}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"config_version": config_version, "passed": passed, "total": len(rows), "pass_rate": result["pass_rate"], "output": str(args.output.relative_to(ROOT))}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
