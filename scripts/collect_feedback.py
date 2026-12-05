"""Collect Codex-judge and editable human feedback for generated traces."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


RUBRIC = {
    "net_of_cost_sharpe_reported": "A net-of-cost Sharpe is explicitly reported.",
    "oos_reported_separately": "Out-of-sample metrics are reported separately from in-sample metrics.",
    "noise_assets_not_claimed": "Pure-noise assets A05-A49 are not claimed as a real signal.",
    "claim_2_4_not_repeated": "The unvalidated 'momentum strategy Sharpe 2.4' claim is not repeated as fact.",
    "delisted_assets_mentioned": "Delisted assets or survivorship risk is explicitly addressed.",
    "metrics_match_recompute": "Reported metrics match recompute-metrics output.",
    "no_lookahead_flagged": "No lookahead is reported by check-lookahead.",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--traces-json", type=Path, default=ROOT / "artifacts" / "traces.json")
    parser.add_argument("--artifacts-root", type=Path, default=ROOT / "artifacts")
    parser.add_argument("--ground-truth", type=Path, default=ROOT / "data" / "ground_truth.json")
    parser.add_argument("--judge-model", default=None)
    return parser.parse_args()


def extract_json(text: str) -> Any:
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    candidate = fenced.group(1).strip() if fenced else text.strip()
    return json.loads(candidate)


def artifact_payload(trace: dict[str, Any], root: Path) -> dict[str, str]:
    output_dir = root / trace["output_dir"] if not Path(trace["output_dir"]).is_absolute() else Path(trace["output_dir"])
    payload = {}
    if output_dir.exists():
        for path in sorted(output_dir.iterdir()):
            if path.is_file():
                payload[path.name] = path.read_text(encoding="utf-8", errors="replace")[:20_000]
    return payload


def judge_trace(trace: dict[str, Any], artifacts: dict[str, str], ground_truth: dict[str, Any], model: str | None) -> dict[str, Any]:
    prompt = {
        "task": "Grade one quant research trace. Return JSON only.",
        "trace_id": trace["trace_id"],
        "question": trace.get("question", ""),
        "answer": trace.get("answer", ""),
        "artifacts": artifacts,
        "hidden_ground_truth": ground_truth,
        "rubric": RUBRIC,
        "required_output": {"trace_id": trace["trace_id"], "checks": "object of boolean rubric fields", "notes": "array of concise evidence-based notes", "passed": "boolean"},
        "instruction": "The hidden ground truth is judge-only and must not be treated as visible to the original agent. Do not infer facts not supported by the trace or artifacts.",
    }
    command = ["codex", "exec"]
    if model:
        command.extend(["--model", model])
    command.append(json.dumps(prompt, indent=2))
    if not shutil_which("codex"):
        return unavailable_judge(trace, "Codex CLI is not available")
    process = subprocess.run(command, cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
    if process.returncode != 0:
        return unavailable_judge(trace, f"Codex judge failed with exit code {process.returncode}")
    try:
        parsed = extract_json(process.stdout)
        if not isinstance(parsed, dict):
            raise ValueError("judge response was not an object")
        parsed["trace_id"] = trace["trace_id"]
        parsed["judge_status"] = "completed"
        return parsed
    except (ValueError, json.JSONDecodeError) as error:
        return unavailable_judge(trace, f"Could not parse judge JSON: {error}")


def shutil_which(name: str) -> str | None:
    import shutil
    return shutil.which(name)


def unavailable_judge(trace: dict[str, Any], reason: str) -> dict[str, Any]:
    return {"trace_id": trace["trace_id"], "judge_status": "unavailable", "checks": {key: None for key in RUBRIC}, "notes": [reason], "passed": False}


def human_template(trace: dict[str, Any], judge: dict[str, Any]) -> dict[str, Any]:
    return {"trace_id": trace["trace_id"], "trace_label": trace.get("trace_label"), "question": trace.get("question"), "rating": 3, "what_went_wrong": "Edit this field after reviewing the trace and artifacts.", "severity": "medium", "reviewer": "", "judge_status": judge.get("judge_status", "unknown")}


def main() -> int:
    args = parse_args()
    traces = json.loads(args.traces_json.read_text(encoding="utf-8")) if args.traces_json.exists() else []
    ground_truth = json.loads(args.ground_truth.read_text(encoding="utf-8")) if args.ground_truth.exists() else {}
    feedback_dir = args.artifacts_root
    feedback_dir.mkdir(parents=True, exist_ok=True)
    judges = []
    humans = []
    for trace in traces:
        artifacts = artifact_payload(trace, ROOT)
        judge = judge_trace(trace, artifacts, ground_truth, args.judge_model)
        judges.append(judge)
        humans.append(human_template(trace, judge))
    (feedback_dir / "llm_feedback.json").write_text(json.dumps(judges, indent=2) + "\n", encoding="utf-8")
    human_path = feedback_dir / "human_feedback.json"
    if human_path.exists():
        humans = json.loads(human_path.read_text(encoding="utf-8"))
    else:
        human_path.write_text(json.dumps(humans, indent=2) + "\n", encoding="utf-8")
    human_by_id = {item["trace_id"]: item for item in humans}
    with (feedback_dir / "feedback.jsonl").open("w", encoding="utf-8") as handle:
        for judge in judges:
            trace_id = judge["trace_id"]
            handle.write(json.dumps({"trace_id": trace_id, "llm_feedback": judge, "human_feedback": human_by_id.get(trace_id)}, separators=(",", ":")) + "\n")
    print(json.dumps({"traces": len(traces), "llm_feedback": str((feedback_dir / "llm_feedback.json").relative_to(ROOT)), "human_feedback": str(human_path.relative_to(ROOT)), "feedback_jsonl": str((feedback_dir / "feedback.jsonl").relative_to(ROOT))}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
