"""Generate sequential Codex analyst traces and HALO JSONL spans."""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
import time
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.agent_config import QUESTION_BANK, agent_config  # noqa: E402
from src.runner import TraceRecord, exported_trace_id, run_sdk_agent, sdk_trace_id  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=5, choices=range(1, 6), help="Number of questions to run sequentially.")
    parser.add_argument("--no-reset", action="store_true", help="Keep existing trace artifacts instead of resetting them.")
    return parser.parse_args()


def prepare_artifacts(reset: bool) -> tuple[Path, Path, Path]:
    artifacts = ROOT / "artifacts"
    traces_dir = artifacts / "traces"
    halo_dir = artifacts / "halo_traces"
    if reset:
        shutil.rmtree(traces_dir, ignore_errors=True)
        shutil.rmtree(halo_dir, ignore_errors=True)
    traces_dir.mkdir(parents=True, exist_ok=True)
    halo_dir.mkdir(parents=True, exist_ok=True)
    return artifacts, traces_dir, halo_dir / "traces.jsonl"


async def generate(limit: int, reset: bool) -> list[TraceRecord]:
    artifacts, traces_dir, halo_trace_path = prepare_artifacts(reset)
    dataset = ROOT / "data" / "dataroom"
    records: list[TraceRecord] = []
    started = time.perf_counter()
    for index, question in enumerate(QUESTION_BANK[:limit], start=1):
        label = f"trace-{index:02d}"
        output_dir = traces_dir / f"trace_{index:02d}"
        output_dir.mkdir(parents=True, exist_ok=True)
        print(f"[{index}/{limit}] Starting {label}: {question}", flush=True)
        run_started = time.perf_counter()
        answer = await run_sdk_agent(
            dataset_dir=dataset,
            output_dir=output_dir,
            question=question,
            model=None,
            agent_config=agent_config,
            trace_id=sdk_trace_id(label),
            trace_metadata={"notebook_trace_id": label, "config_version": agent_config.version},
            halo_trace_path=halo_trace_path,
            project_root=ROOT,
        )
        record = TraceRecord(
            trace_id=exported_trace_id(label),
            sdk_trace_id=sdk_trace_id(label),
            trace_label=label,
            question=question,
            answer=answer,
            output_dir=str(output_dir.relative_to(ROOT)),
            mode="codex",
        )
        records.append(record)
        print(f"[{index}/{limit}] Completed {label} in {time.perf_counter() - run_started:.1f}s", flush=True)

    (artifacts / "traces.json").write_text(json.dumps([asdict(record) for record in records], indent=2) + "\n", encoding="utf-8")
    line_count = sum(1 for line in halo_trace_path.read_text(encoding="utf-8").splitlines() if line.strip()) if halo_trace_path.exists() else 0
    print(f"Completed {len(records)} traces in {time.perf_counter() - started:.1f}s; HALO trace lines: {line_count}", flush=True)
    return records


def main() -> int:
    args = parse_args()
    try:
        asyncio.run(generate(args.limit, reset=not args.no_reset))
    except Exception as error:
        print(f"Trace generation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
