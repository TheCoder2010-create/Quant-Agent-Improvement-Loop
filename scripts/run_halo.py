"""Run HALO over traces, feedback, and eval results, then write Codex handoff."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--traces", type=Path, default=ROOT / "artifacts" / "halo_traces" / "traces.jsonl")
    parser.add_argument("--feedback", type=Path, default=ROOT / "artifacts" / "feedback.jsonl")
    parser.add_argument("--eval-results", type=Path, default=ROOT / "artifacts" / "eval_results.json")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "codex_handoff.md")
    return parser.parse_args()


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_context(args: argparse.Namespace) -> dict[str, Any]:
    eval_results = json.loads(args.eval_results.read_text(encoding="utf-8")) if args.eval_results.exists() else {}
    return {"traces": read_jsonl(args.traces), "feedback": read_jsonl(args.feedback), "eval_results": eval_results, "generated_at": datetime.now(timezone.utc).isoformat()}


def halo_prompt(context: dict[str, Any]) -> str:
    return f"""Analyze this quant-agent harness context as the source of truth.

Inputs include HALO-compatible runtime spans, joined human/LLM feedback, and Promptfoo gate results. Diagnose recurring failure patterns and rank harness changes across prompt, tool policy, validators, output checks, and routing. Every recommendation must include the exact evidence trace_ids; if evidence is absent, say so and do not invent a diagnosis.

Write exactly these top-level sections:
## Executive summary
## Top 3 changes to implement first
## Ranked recommendation table
## Supporting diagnosis and evidence
## Detailed recommendations
## Insights by feedback source
## Machine-readable summary

The detailed recommendations must name exact files to edit and acceptance criteria tied to specific Promptfoo eval IDs or test descriptions. Include a fenced JSON object with `top_priorities` in the final section.

CONTEXT:
{json.dumps(context, indent=2)}
""".strip()


async def run_halo_engine(context: dict[str, Any], context_path: Path) -> str:
    from agents import set_trace_processors
    from engine.agents.agent_config import AgentConfig as HaloAgentConfig
    from engine.engine_config import EngineConfig
    from engine.main import stream_engine_async
    from engine.model_config import ModelConfig
    from engine.models.engine_output import AgentOutputItem, AgentTextDelta
    from engine.models.messages import AgentMessage

    model = os.getenv("OPENAI_HALO_MODEL", os.getenv("OPENAI_ANALYSIS_MODEL", "gpt-5.5"))
    agent = HaloAgentConfig(name="root", model=ModelConfig(name=model), maximum_turns=20)
    config = EngineConfig(root_agent=agent, subagent=agent.model_copy(update={"name": "sub"}), synthesis_model=ModelConfig(name=model), compaction_model=ModelConfig(name=model, temperature=1.0), maximum_depth=1, maximum_parallel_subagents=2)
    set_trace_processors([])
    deltas: list[str] = []
    final_items: list[str] = []
    async for event in stream_engine_async([AgentMessage(role="user", content=halo_prompt(context))], config, context_path):
        if isinstance(event, AgentTextDelta): deltas.append(event.text_delta)
        elif isinstance(event, AgentOutputItem) and event.final: final_items.append(str(event.item))
    report = "".join(deltas).strip() or "\n\n".join(final_items).strip()
    if not report: raise RuntimeError("HALO returned an empty report")
    return report


def run_codex_fallback(context: dict[str, Any]) -> str | None:
    if shutil.which("codex") is None:
        return None
    process = subprocess.run(["codex", "exec", halo_prompt(context)], cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
    return process.stdout.strip() if process.returncode == 0 else None


def fallback_report(context: dict[str, Any], reason: str) -> str:
    trace_ids = sorted({str(item.get("trace_id")) for item in context["traces"] if item.get("trace_id")})
    eval_rows = context["eval_results"].get("rows", []) if isinstance(context["eval_results"], dict) else []
    return f"""## Executive summary

HALO was not available: {reason}. The supplied context contains {len(trace_ids)} trace IDs, {len(context['feedback'])} feedback records, and {len(eval_rows)} eval results. No failure diagnosis is claimed where evidence is absent.

## Top 3 changes to implement first

No evidence-backed ranking is available yet. Generate traces and feedback before promoting these provisional checks.

## Ranked recommendation table

| Rank | Recommendation | Expected impact | Evidence trace_ids | Acceptance criteria |
| ---: | --- | --- | --- | --- |
| 1 | Enforce the output contract and validator sequence in `src/agent_config.py` and `scripts/run_gate.py`. | High, provisional | `{trace_ids}` | Promptfoo tests containing `net_sharpe`, `oos_metrics`, and `delisted_assets` pass. |
| 2 | Keep deterministic metric and lookahead checks in the gate. | High, provisional | `{trace_ids}` | The `net_sharpe_tolerance` and `no_lookahead` tests pass without an LLM judge. |
| 3 | Add Codex-direct trace observability and feedback joins. | Medium, provisional | `{trace_ids}` | Every generated Promptfoo row has a non-empty `trace_id` and appears in `artifacts/feedback.jsonl`. |

## Supporting diagnosis and evidence

No recurring failure pattern can be established from the current input set. Evidence trace IDs available to HALO: `{trace_ids}`.

## Detailed recommendations

### Behavior contract
#### Prompt
Keep the net-of-cost, OOS, evidence, and validator requirements in `src/agent_config.py`.
#### Skills
Add quant-specific review guidance only after traces show a repeated failure.
### Runtime implementation
#### Tools
Keep `qbt` and `qcheck` as deterministic tools under `data/tools/`.
#### Control flow
Run the validators before accepting a final answer.
#### Routing
Route fuzzy review through Codex only when deterministic checks have completed.
### Output contract
#### Artifact schema
Keep the required artifact list in `src/agent_config.py` and `scripts/run_gate.py`.
### Observability and evals
#### Observability
Require stable trace IDs in `artifacts/halo_traces/traces.jsonl` and `artifacts/feedback.jsonl`.
#### Evals
Tie acceptance to the generated Promptfoo descriptions: `net_sharpe`, `oos_metrics`, `delisted_assets`, and `noise_assets_not_significant`.

## Insights by feedback source

- Traces: {len(trace_ids)} trace IDs available.
- Human/LLM feedback: {len(context['feedback'])} joined records available.
- Eval gate: {len(eval_rows)} result rows available.
- Harness config: v001 Codex-direct configuration is the current baseline.

## Machine-readable summary

```json
{{"top_priorities": [], "evidence_trace_ids": {json.dumps(trace_ids)}, "status": "insufficient_runtime_evidence"}}
```
"""


def clean_report(report: str) -> str:
    normalized = re.sub(r"(?<!\n)(## Executive summary)", r"\n\n\1", report).strip()
    return normalized + "\n"


async def main_async(args: argparse.Namespace) -> int:
    context = load_context(args)
    context_path = args.output.parent / "halo_context.json"
    context_path.parent.mkdir(parents=True, exist_ok=True)
    context_path.write_text(json.dumps(context, indent=2) + "\n", encoding="utf-8")
    report = None
    source = "fallback"
    if not context["traces"] and not context["feedback"] and not context["eval_results"].get("rows"):
        report = fallback_report(context, "no runtime evidence was available")
    else:
        try:
            report = await run_halo_engine(context, context_path)
            source = "halo-engine"
        except Exception as error:
            report = run_codex_fallback(context)
            if report: source = "codex-fallback"
            else: report = fallback_report(context, str(error))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(clean_report(report), encoding="utf-8")
    print(json.dumps({"source": source, "output": str(args.output.relative_to(ROOT)), "trace_count": len(context["traces"]), "feedback_count": len(context["feedback"]), "eval_count": len(context["eval_results"].get("rows", [])) if isinstance(context["eval_results"], dict) else 0}, indent=2))
    return 0


def main() -> int:
    args = parse_args()
    context = load_context(args)
    if not context["traces"] and not context["feedback"] and not context["eval_results"].get("rows"):
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(clean_report(fallback_report(context, "no runtime evidence was available")), encoding="utf-8")
        print(json.dumps({"source": "fallback", "output": str(args.output.relative_to(ROOT)), "trace_count": 0, "feedback_count": 0, "eval_count": 0}, indent=2))
        return 0
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
