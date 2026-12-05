"""Sandbox staging and Codex-direct execution for the quant analyst."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from .agent_config import AgentConfig, agent_config
from .tracing import setup_halo_tracing


@dataclass
class TraceRecord:
    trace_id: str
    sdk_trace_id: str
    trace_label: str
    question: str
    answer: str
    output_dir: str
    mode: str


def sdk_trace_id(label: str) -> str:
    return f"trace_{hashlib.sha256(label.encode('utf-8')).hexdigest()[:32]}"


def exported_trace_id(label: str) -> str:
    return sdk_trace_id(label).removeprefix("trace_")


def build_rust_runtime_tools(project_root: Path) -> list[Path]:
    rust_root = project_root / "rust"
    if os.name == "nt":
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(project_root / "scripts" / "build_rust.ps1")],
            cwd=project_root,
            check=True,
        )
    else:
        subprocess.run(["cargo", "build", "--release"], cwd=rust_root, check=True)
    release = rust_root / "target" / "release"
    tool_names = ["qdata", "qbt", "qcheck"]
    staged: list[Path] = []
    for name in tool_names:
        source = release / name
        if os.name == "nt": source = source.with_suffix(".exe")
        if not source.exists(): raise FileNotFoundError(f"Rust runtime binary was not built: {source}")
        staged.append(source)
    return staged


def copy_runtime_tools(project_root: Path, data_dir: Path) -> list[str]:
    tools_dir = data_dir / "tools"
    tools_dir.mkdir(parents=True, exist_ok=True)
    copied = []
    for source in build_rust_runtime_tools(project_root):
        target = tools_dir / source.name
        shutil.copy2(source, target)
        if os.name != "nt": target.chmod(0o755)
        copied.append(str(target.relative_to(data_dir)))
    return copied


def write_runtime_manifest(data_dir: Path) -> None:
    manifest = {"runtime_scope": "codex_quant_dataroom", "files": sorted(str(path.relative_to(data_dir)) for path in data_dir.rglob("*") if path.is_file() and path.name != "manifest.json")}
    (data_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def _check_pandas(python_executable: str) -> None:
    subprocess.run([python_executable, "-c", "import pandas"], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


@contextmanager
def staged_dataset_mount(dataset_dir: Path, *, project_root: Path | None = None, python_executable: str = "python") -> Iterator[Path]:
    """Create a disposable Codex workspace containing mounted data and outputs."""
    _check_pandas(python_executable)
    root = project_root or dataset_dir.parents[1]
    with tempfile.TemporaryDirectory(prefix="quant-dataroom-") as tmp:
        workspace = Path(tmp)
        staged_data = workspace / "data"
        shutil.copytree(dataset_dir, staged_data)
        copy_runtime_tools(root, staged_data)
        write_runtime_manifest(staged_data)
        (workspace / "outputs").mkdir()
        yield workspace


async def run_sdk_agent(dataset_dir: Path, output_dir: Path, question: str, model: str | None = None, agent_config: AgentConfig = agent_config, trace_id: str | None = None, trace_metadata: dict[str, Any] | None = None, halo_trace_path: str | Path | None = None, project_root: Path | None = None) -> str:
    """Run one Codex-backed analyst call while retaining the notebook API name."""
    project_root = project_root or Path(__file__).resolve().parents[1]
    output_dir.mkdir(parents=True, exist_ok=True)
    trace_label = (trace_metadata or {}).get("notebook_trace_id", "codex-run")
    trace_id = trace_id or sdk_trace_id(str(trace_label))
    processor = setup_halo_tracing(halo_trace_path, project_id="quant_agent_improvement_loop", service_version=agent_config.version) if halo_trace_path else None
    try:
        with staged_dataset_mount(dataset_dir, project_root=project_root) as workspace:
            qbt = workspace / "data" / "tools" / ("qbt.exe" if os.name == "nt" else "qbt")
            subprocess.run([str(qbt), "--help"], cwd=workspace, check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            prompt = f"{agent_config.build_instructions()}\n\nAnswer this question using the mounted data/ directory:\n{question}\n\nWrite all required artifacts under outputs/."
            prompt += "\n\nExecution order: first create strategy.py and signals.csv, then run qbt and create backtest_results.json/equity_curve.csv. Only after those exist, complete the report, citations, evidence table, and validators. Do not spend turns rereading the full prices.csv; use shell summaries and the Rust tools. Exact staged paths are required: prices are at data/dataroom/prices.csv, costs at data/dataroom/cost_model.md, and runtime binaries at data/tools/qbt.exe and data/tools/qcheck.exe. Use those exact paths for every validator; do not use data/prices.csv."
            command = [
                "codex", "exec",
                "--sandbox", "workspace-write",
                "--config", 'approval_policy="never"',
                "--config", 'model_reasoning_effort="low"',
                "--skip-git-repo-check",
                "--cd", str(workspace),
            ]
            if model: command.extend(["--model", model])
            command.append(prompt)
            timeout_seconds = int(os.getenv("CODEX_TIMEOUT_SECONDS", "600"))
            log_path = output_dir / "codex_exec.log"
            try:
                with log_path.open("w", encoding="utf-8") as log_handle:
                    process = await asyncio.to_thread(
                        subprocess.run,
                        command,
                        cwd=workspace,
                        text=True,
                        stdout=log_handle,
                        stderr=subprocess.STDOUT,
                        check=False,
                        timeout=timeout_seconds,
                    )
            except subprocess.TimeoutExpired as error:
                raise RuntimeError(f"codex exec timed out after {timeout_seconds} seconds; see {log_path}") from error
            output = log_path.read_text(encoding="utf-8", errors="replace")
            if process.returncode != 0: raise RuntimeError(f"codex exec failed ({process.returncode}): {output[-4000:]}")
            answer = output
            for filename in agent_config.required_artifacts:
                source = workspace / "outputs" / filename
                if source.exists(): shutil.copy2(source, output_dir / filename)
            if processor:
                processor.write_synthetic_span(trace_id=trace_id, span_id="span-run", name="codex.agent.run", observation_kind="AGENT", attributes={"agent.workflow.name": "Quant research analyst", "agent.trace_metadata.question": question, "agent.runtime": "codex_exec"})
                processor.write_synthetic_span(trace_id=trace_id, span_id="span-result", name="codex.agent.result", observation_kind="CHAIN", attributes={"agent.output": answer, "agent.exit_code": process.returncode})
            return answer
    finally:
        if processor: processor.shutdown()

