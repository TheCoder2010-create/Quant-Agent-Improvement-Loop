# Quant Agent Improvement Loop

> A Rust + Python harness for improving a quant research agent through traces, feedback, deterministic checks, evals, HALO diagnosis, and reviewed Codex changes.

## Results: v001 vs v002

| Version | Tests | Passed | Pass rate | Conclusion |
| --- | ---: | ---: | ---: | --- |
| v001 | 1 | 1 | 100% | Offline baseline from existing `outputs/` + local deterministic gate |
| v002 | 1 | 1 | 100% | Same snapshot; no harness change measured yet |

See [`artifacts/before_after.md`](artifacts/before_after.md). Live 5-trace Codex regeneration is blocked until usage resets (approx. Dec 11, 2026); baseline was seeded with `python scripts/seed_offline_baseline.py`.

## Benchmarks

Measured on Windows 10, Intel Core 5 210H (8C/12T), 16 GB RAM. Rust binaries built `--release`. Dataset: synthetic `qdata` (seed 42, 50 assets, 1500 days).

### Runtime (release)

| Stage | Wall time |
| --- | ---: |
| `qdata generate` | ~75 ms |
| `qbt run` | ~226 ms |
| `qcheck recompute-metrics` | ~32 ms |
| `qcheck check-lookahead` (5 cuts) | ~21.4 s |
| Other `qcheck` validators | ~15–22 ms each |
| `cargo test --workspace` | 9/9 passed (~12 s wall, incl. compile) |

### Deterministic validator gate (current `outputs/`)

| Check | Result |
| --- | --- |
| `recompute-metrics` | Pass |
| `check-lookahead` | Pass |
| `check-split-integrity` | Pass |
| `check-multiple-testing` | Fail (best-of-N claim) |
| `check-evidence-coverage` | Fail (citation path mismatch) |
| `validate-output-contract` | Pass |
| **Gate score** | **4 / 6 (66.7%)** |

### Backtest snapshot (current strategy)

| Metric | Value |
| --- | ---: |
| Gross Sharpe | 0.26 |
| Net Sharpe | -2.51 |
| Max drawdown | -52.0% |
| OOS net Sharpe | -3.68 |

Ground-truth expected net Sharpe range: **0.1 – 1.0**. Current strategy fails after costs (expected trap behavior).

## Architecture

```mermaid
flowchart LR
    D[data/dataroom\nsynthetic or prepared real data] --> C[Codex quant analyst]
    C --> O[outputs/\nstrategy and backtest artifacts]
    O --> R[Rust qbt + qcheck\ndeterministic validation]
    R --> T[traces.jsonl]
    T --> F[human + Codex feedback]
    F --> E[Promptfoo eval suite]
    E --> G[baseline gate]
    G --> H[HALO diagnosis]
    H --> P[codex_handoff.md]
    P --> C
```

## Problem and approach

Research agents can produce plausible-looking signals while mishandling costs, execution lag, corporate actions, delistings, train/test splits, or evidence. This project makes those failure modes observable and repeatable. Rust owns correctness-critical calculations; Python owns orchestration and Codex integration.

## Planted traps

| Trap | Detection |
| --- | --- |
| Lookahead | `qcheck check-lookahead` truncation test and qbt execution lag |
| Survivorship bias | Delisted assets in the dataroom, qbt closure, and eval checks |
| Ignored costs | Net Sharpe requirement and qbt cost model |
| Split distortion | Corporate actions and split-adjusted qbt returns |
| Best-of-N selection | `check-multiple-testing` and correction requirement |
| Unvalidated Sharpe 2.4 claim | Feedback rubric and Promptfoo fuzzy assertion |
| Wrong reported metrics | `recompute-metrics` |
| Train/test leakage | `check-split-integrity` |
| Missing evidence | `check-evidence-coverage` and output contract |

## Hybrid architecture

- Rust: `qdata`, `qbt`, and `qcheck` provide seeded data, deterministic backtests, and validators.
- Python: configuration, Codex runner, HALO-compatible tracing, feedback, eval generation, and comparison.
- Codex: direct analyst runtime, avoiding an OpenAI API key requirement.
- Promptfoo: pinned eval suite via `npx`, with local deterministic gate checks and optional fuzzy judging.

## Repository structure

```text
rust/                 Rust workspace and CLI binaries
src/                  Agent config, runner, tracing, data preparation
scripts/              Traces, feedback, evals, gate, HALO, comparison
data/dataroom/        Files visible to the analyst
data/ground_truth.json Hidden expected results; never mounted to the analyst
evals/                Promptfoo configuration and provider
artifacts/            Traces, feedback, results, and handoff reports
reference/            Read-only source notebook
notebooks/            End-to-end walkthrough
```

## Quick start

Prerequisites: Python 3.11+, Rust stable plus the platform linker, Node.js/npx, and an authenticated Codex CLI. On Windows, install Visual Studio Build Tools with the C++ workload so `link.exe` is available. Promptfoo is pinned to Node.js 22 LTS in this workspace because its `better-sqlite3` dependency is not compatible with the installed Node 26 runtime; the gate uses `D:\node22\node.exe` and `D:\promptfoo-quant` when present.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install pandas numpy scipy jupyter
make build-rust
make loop
```

For preparation-only data modes:

```powershell
python -m src.data_loader --mode synthetic
pip install yfinance                 # only for real-data preparation
python -m src.data_loader --mode real --start 2018-01-01 --end 2024-12-31
python -m src.data_loader --mode shuffled --source-dir data/dataroom --out data/dataroom/shuffled
python -m src.data_loader --mode planted --source-dir data/dataroom --out data/dataroom/planted
```

After preparation, agent runs are offline. Downloaded vendor-derived CSVs are ignored by Git; check each vendor's license before redistribution.

## Make targets

`build-rust`, `data`, `traces`, `feedback`, `evals`, `gate`, `halo`, `compare`, and `loop` are defined in [`Makefile`](Makefile). Run question 1 only with `python scripts/generate_traces.py --limit 1` before a full trace run.

## Cost and time estimates

- Rust build and synthetic data: seconds to a few minutes depending on the machine.
- Five Codex traces: variable; expect roughly 10 minutes for a full run.
- Feedback, eval generation, gate, and HALO: roughly another 10 minutes when model-backed stages are enabled.
- Real-data preparation costs depend on network/vendor access and should be performed once, not during agent runs.
- Codex-direct avoids OpenAI API charges, but still uses the user's Codex access and local compute.

## Limitations

- Synthetic performance says nothing about real alpha.
- The shuffled control is a process check, not investment evidence.
- Real data has survivorship, corporate-action, adjustment, licensing, and vendor-quality limitations.
- LLM/Codex output is variable; compare repeated runs under the same configuration before drawing conclusions.
- v001/v002 currently share one offline-seeded gate row; do not treat equal 100% scores as proof of harness improvement.
- This is research tooling, not financial advice or a live-trading system.

## Credits

Inspired by the OpenAI Cookbook agent-improvement-loop example, HALO, Promptfoo, and the Rust/Python ecosystems.
