"""Frozen v001 baseline configuration used for before/after comparisons."""

from .agent_config import AgentConfig, EVAL_METADATA, ModelSettings, SYSTEM_PROMPT, TOOL_POLICY

SYSTEM_PROMPT_V001 = SYSTEM_PROMPT.split("- Record each validator's JSON result", 1)[0].rstrip()


agent_config_v001 = AgentConfig(
    version="v001",
    system_prompt=SYSTEM_PROMPT_V001,
    model_settings=ModelSettings(),
    tool_policy={key: value for key, value in TOOL_POLICY.items() if key not in {"validator_result_files", "validator_failure_policy"}},
    eval_metadata={**EVAL_METADATA, "version": "v001", "description": "Frozen v001 baseline configuration."},
)
