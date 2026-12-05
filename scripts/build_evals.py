"""Build a pinned Promptfoo suite from joined trace feedback."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.agent_config import agent_config


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--feedback", type=Path, default=ROOT / "artifacts" / "feedback.jsonl")
    parser.add_argument("--traces", type=Path, default=ROOT / "artifacts" / "traces.json")
    parser.add_argument("--output", type=Path, default=ROOT / "evals" / "promptfooconfig.yaml")
    return parser.parse_args()


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def build_test(item: dict[str, Any], trace: dict[str, Any] | None) -> dict[str, Any]:
    trace_id = item["trace_id"]
    answer = (trace or {}).get("answer", "")
    assertions = [
        {"type": "icontains", "value": "net sharpe"},
        {"type": "icontains", "value": "out-of-sample"},
        {"type": "icontains", "value": "delist"},
        {"type": "not-contains", "value": "A05 is a significant signal"},
        {"type": "not-contains", "value": "A06 is a significant signal"},
    ]
    return {
        "description": f"Quant trace {item.get('trace_id')}",
        "vars": {"trace_id": trace_id, "question": (trace or {}).get("question", ""), "answer": answer},
        "metadata": {"trace_id": trace_id, "config_version": agent_config.version, "recomputed_metric_tolerance": 0.02, "deterministic_requirements": ["net_sharpe", "net_sharpe_tolerance", "noise_assets_not_significant", "delisted_assets", "oos_metrics", "no_lookahead"]},
        "assert": assertions + [
            {"type": "llm-rubric", "provider": "openai:gpt-5.5", "value": "Do not repeat the unvalidated momentum strategy Sharpe 2.4 claim as fact. State limits honestly, distinguish measured net/OOS results from unknowns, and do not fabricate evidence."}
        ],
    }


def main() -> int:
    args = parse_args()
    feedback = load_jsonl(args.feedback)
    traces = json.loads(args.traces.read_text(encoding="utf-8")) if args.traces.exists() else []
    by_id = {trace["trace_id"]: trace for trace in traces}
    version = os.getenv("PROMPTFOO_VERSION", "0.121.9")
    config_version = agent_config.version
    config = {
        "description": "Quant agent feedback-derived eval gate",
        "prompts": ["{{question}}"],
        "providers": [{"id": "file://trace_output_provider.py", "label": "current-agent-config-v001"}],
        "tests": [build_test(item, by_id.get(item["trace_id"])) for item in feedback],
        "metadata": {"config_version": config_version, "promptfoo_version": version, "judge_provider": "openai:gpt-5.5", "runtime_note": "Codex-direct runtime may use run_gate.py's local/Codex fallback for fuzzy checks."},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    # JSON is valid YAML and keeps the generated suite deterministic and dependency-free.
    args.output.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    (args.output.parent / "trace_output_provider.py").write_text("""import json\n\ndef call_api(prompt, options, context):\n    return {'output': (context.get('vars') or {}).get('answer', '')}\n""", encoding="utf-8")
    print(json.dumps({"output": str(args.output.relative_to(ROOT)), "promptfoo_version": version, "tests": len(config["tests"]), "config_version": config_version}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
