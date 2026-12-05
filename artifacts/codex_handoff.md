## Executive summary

HALO was not available: no runtime evidence was available. The supplied context contains 0 trace IDs, 0 feedback records, and 0 eval results. No failure diagnosis is claimed where evidence is absent.

## Top 3 changes to implement first

No evidence-backed ranking is available yet. Generate traces and feedback before promoting these provisional checks.

## Ranked recommendation table

| Rank | Recommendation | Expected impact | Evidence trace_ids | Acceptance criteria |
| ---: | --- | --- | --- | --- |
| 1 | Enforce the output contract and validator sequence in `src/agent_config.py` and `scripts/run_gate.py`. | High, provisional | `[]` | Promptfoo tests containing `net_sharpe`, `oos_metrics`, and `delisted_assets` pass. |
| 2 | Keep deterministic metric and lookahead checks in the gate. | High, provisional | `[]` | The `net_sharpe_tolerance` and `no_lookahead` tests pass without an LLM judge. |
| 3 | Add Codex-direct trace observability and feedback joins. | Medium, provisional | `[]` | Every generated Promptfoo row has a non-empty `trace_id` and appears in `artifacts/feedback.jsonl`. |

## Supporting diagnosis and evidence

No recurring failure pattern can be established from the current input set. Evidence trace IDs available to HALO: `[]`.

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

- Traces: 0 trace IDs available.
- Human/LLM feedback: 0 joined records available.
- Eval gate: 0 result rows available.
- Harness config: v001 Codex-direct configuration is the current baseline.

## Machine-readable summary

```json
{"top_priorities": [], "evidence_trace_ids": [], "status": "insufficient_runtime_evidence"}
```
