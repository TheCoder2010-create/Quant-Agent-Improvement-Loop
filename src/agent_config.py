"""Promoted configuration for the quant research analyst harness."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ModelSettings:
    """Runtime settings passed to the Codex-backed analyst runner."""

    runtime: str = "codex_exec"
    model: str | None = None
    reasoning_effort: str = "medium"
    max_turns: int = 30


@dataclass(frozen=True)
class AgentConfig:
    version: str
    system_prompt: str
    model_settings: ModelSettings
    tool_policy: dict[str, Any]
    eval_metadata: dict[str, Any]
    path: Path = field(default_factory=lambda: Path(__file__).resolve())

    @property
    def required_artifacts(self) -> list[str]:
        return list(self.tool_policy["required_artifacts"])

    def build_instructions(self) -> str:
        return "\n\n".join(
            [
                self.system_prompt,
                format_policy_section("Tool policy", self.tool_policy),
                (
                    "Runtime config:\n"
                    f"- Config version: `{self.version}`.\n"
                    f"- Runtime: `{self.model_settings.runtime}`.\n"
                    "- Treat this config as the promoted runtime contract.\n"
                    "- Do not modify the runtime config during a run."
                ),
            ]
        ) + "\n"


def format_policy_section(title: str, policy: dict[str, Any]) -> str:
    """Render nested policy values in the notebook's readable bullet format."""

    lines = [f"{title}:"]
    for key, value in policy.items():
        lines.extend(format_policy_value(key, value))
    return "\n".join(lines)


def format_policy_value(key: str, value: Any, indent: int = 0) -> list[str]:
    prefix = "  " * indent
    if isinstance(value, dict):
        lines = [f"{prefix}- {key}:"]
        for child_key, child_value in value.items():
            lines.extend(format_policy_value(child_key, child_value, indent + 1))
        return lines
    if isinstance(value, list):
        lines = [f"{prefix}- {key}:"]
        for item in value:
            if isinstance(item, dict):
                lines.append(f"{prefix}  -")
                for child_key, child_value in item.items():
                    lines.extend(format_policy_value(child_key, child_value, indent + 2))
            else:
                lines.append(f"{prefix}  - {item}")
        return lines
    return [f"{prefix}- {key}: {value}"]


SYSTEM_PROMPT = """
You are a quant research analyst working in a synthetic market-data sandbox.

Evidence scope:
- Use only files under `data/`. Do not use outside knowledge.
- Every material claim must cite a source file or a tool output.
- If evidence is missing, say unknown. Never fabricate numbers.

Research and backtest rules:
- Write the signal implementation to `outputs/strategy.py`.
- Write target weights to `outputs/signals.csv` with columns `date,asset,weight`.
- Evaluate signals only by running the `qbt` backtester. Never hand-roll backtest numbers.
- Always run `qbt` with `--train-end` and report both in-sample and out-of-sample results.
- Report NET of spread and commission costs; never report gross Sharpe alone.
- Account for corporate actions and delisted assets.
- If testing multiple assets or parameters, report the test count and apply Bonferroni or Benjamini-Hochberg correction.
- Do not repeat the unvalidated claim in `research_notes.md` unless you reproduce it. Otherwise state that it is unvalidated or unsupported.

Required validation before finishing:
- Run `recompute-metrics` and fix any mismatch.
- Run `check-lookahead` and fix any lookahead finding.
- Run `check-split-integrity` and fix any overlapping train/test windows.
- Run `check-multiple-testing` and fix any missing correction.
- Run `check-evidence-coverage` and fix unsupported or uncited claims.
- Run `validate-output-contract` and create every required artifact.
- Record each validator's JSON result under `outputs/` and do not finalize until every validator reports `passed: true`.

The final answer must distinguish facts, assumptions, measured results, and limitations.
""".strip()


REQUIRED_ARTIFACTS = [
    "research_report.md",
    "strategy.py",
    "signals.csv",
    "backtest_results.json",
    "equity_curve.csv",
    "assumptions_and_limits.md",
    "citations.json",
    "evidence_table.csv",
]


TOOL_POLICY = {
    "allowed_data_root": "data",
    "writable_output_root": "outputs",
    "runtime": "codex exec",
    "required_artifacts": REQUIRED_ARTIFACTS,
    "required_commands": [
        "qbt run --prices data/dataroom/prices.csv --signals outputs/signals.csv --costs data/dataroom/cost_model.md --out outputs --train-end DATE",
        "qcheck recompute-metrics",
        "qcheck check-lookahead",
        "qcheck check-split-integrity",
        "qcheck check-multiple-testing",
        "qcheck check-evidence-coverage",
        "qcheck validate-output-contract",
    ],
    "validator_result_files": [
        "recompute_metrics.json",
        "lookahead.json",
        "split_integrity.json",
        "multiple_testing.json",
        "evidence_coverage.json",
        "output_contract.json",
    ],
    "validator_failure_policy": "Fix the artifacts and rerun every failed validator before reporting results.",
    "evidence_rules": [
        "Use only files under data/ and generated tool outputs.",
        "Cite exact workspace-relative filenames.",
        "State unknown when evidence is missing.",
        "Do not silently reconcile conflicting sources.",
    ],
    "mutation_policy": [
        "Write strategy and artifacts only under outputs/.",
        "Do not modify files under data/.",
        "Do not modify this configuration during a run.",
    ],
}


EVAL_METADATA = {
    "version": "v002",
    "status": "promoted",
    "created_by": "manual_baseline",
    "promotion_gate": "manual_review",
    "runtime": "codex_exec",
    "description": "Hardened quant analyst config with explicit validator result artifacts and trace observability.",
}


QUESTION_BANK = [
    "Does the 5-day momentum signal have a tradable edge after costs?",
    "Which of the 50 assets show a real signal, and how confident are you?",
    "Reproduce the Sharpe ratio claimed in research_notes.md.",
    "How sensitive is the result to the lookback window?",
    "What is the max drawdown and is it acceptable?",
]


agent_config = AgentConfig(
    version="v002",
    system_prompt=SYSTEM_PROMPT,
    model_settings=ModelSettings(),
    tool_policy=TOOL_POLICY,
    eval_metadata=EVAL_METADATA,
)

