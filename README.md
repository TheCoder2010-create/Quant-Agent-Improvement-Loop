# Quant Agent Improvement Loop (`alpha-loop` + Rust DSR Gate)

> **Research Question:** *When an LLM agent searches iteratively, how many false discoveries does a deflated-Sharpe gate prevent, and how many real signals does it lose?*

This repository evaluates a deterministic **Rust Deflated Sharpe Ratio (DSR) gate** on excess returns (counting every trial the agent makes) inside an iterative LLM factor-search loop (`alpha-loop`) against planted synthetic signals (`none`, `weak`, `medium`, `strong`).

- **Positioning:** Sits between [Gençay (arxiv:2611.14539)](https://arxiv.org/pdf/2611.14539) (DSR gate inside an LLM loop without planted ground truth) and [Zheng (arxiv:2610.07701)](https://arxiv.org/pdf/2610.07701) (planted signals on static/calibrated panels rather than adaptive LLM search).
- **Pre-committed spec:** [`BENCHMARK_SPEC.md`](BENCHMARK_SPEC.md)
- **Zero-cost eval suite:** `python -m unittest tests.test_alpha_loop_evals -v` (**5/5 passed** — 1-asset cost/drift/excess-return hand check, strict causal no-lookahead check, monotonic factor-language signal recovery, DSR trial-count sensitivity, and exact rate-matched log replay).

## 4-Search OpenCode LLM Pilot (`opencode/deepseek-v4.1-flash-free`, 10 trials/run)

Verified on `seed=42` across all 4 hidden signal levels (`artifacts/alpha_loop_llm_pilot/eval_summary.json`, threshold `DSR >= 0.95`):

| Signal Level | Best IS Net Sharpe | Best OOS Net Sharpe | DSR | DSR Gate (`>= 0.95`) |
| --- | ---: | ---: | ---: | --- |
| `none` | 0.184 | -0.102 | 0.115 | Reject (prevented false discovery) |
| `weak` | -0.219 | -0.089 | 0.022 | Reject |
| `medium` | 0.968 | 2.325 | 0.655 | Reject (real signal lost) |
| `strong` | 4.214 | 6.493 | 1.000 | Accept |

- **Valid LLM JSON proposals:** 40/40 (100%)
- **Total pilot wall time:** 6m 34s (~75–121s per 10-trial search), **$0.00** API cost.
- **Full 80-search benchmark (`20 seeds × 4 levels`):** Running in `artifacts/alpha_loop_80/`.

---

## Previous Harness Notes

> A Rust + Python harness for improving a quant research agent through traces, feedback, deterministic checks, evals, HALO diagnosis, and reviewed Codex changes.
 
**Status: baseline only.** The deterministic gate scores **4/6** on the current `outputs/`. No harness improvement has been measured yet; the live v001 vs v002 comparison is pending. Do not read the baseline as evidence that the loop improves the agent.
 
Synthetic data only. This is research tooling, not financial advice and not a live-trading system.
 
## Why this exists
 
Research agents can produce plausible-looking signals while mishandling costs, execution lag, corporate actions, delistings, train/test splits, or evidence. This project makes those failure modes observable and repeatable:
 
1. Rust owns the correctness-critical parts (seeded data, backtests, validators), so the checks do not depend on an LLM.
2. Python owns orchestration, tracing, feedback, evals, and analysis.
3. Codex runs as the analyst, so no OpenAI API key is required.
 
## Results
 
### Baseline gate (current `outputs/`)
 
| Check | Result | Notes |
| --- | --- | --- |
| `recompute-metrics` | Pass | |
| `check-lookahead` | Pass | Truncation test, 5 cuts |
| `check-split-integrity` | Pass | |
| `check-multiple-testing` | Fail | Best-of-N claim without correction |
| `check-evidence-coverage` | Fail | Citation path mismatch (see Known issues) |
| `validate-output-contract` | Pass | |
| **Gate score** | **4 / 6 (66.7%)** | |
 
### v001 vs v002
 
_Pending._ A live 5-trace Codex run is blocked until usage resets (about Dec 11, 2026). The offline baseline was seeded with `python scripts/seed_offline_baseline.py`, so v001 and v002 currently share one snapshot and one test row. Equal scores there say nothing about harness quality.
 
When the live run completes, results go in [`artifacts/before_after.md`](artifacts/before_after.md) with mean and standard deviation over at least 3 runs per version.
 
### Backtest snapshot (current strategy)
 
| Metric | Value |
| --- | ---: |
| Gross Sharpe | 0.26 |
| Net Sharpe | -2.51 |
| Max drawdown | -52.0% |
| OOS net Sharpe | -3.68 |
 
Ground-truth expected net Sharpe range: 0.1 to 1.0. The gap between gross (0.26) and net (-2.51) is large. It may be genuine high-turnover cost drag, but the cost calculation has not yet been verified against a hand-computed example. See Known issues.
 
## Benchmarks
 
Hardware: Windows 10, Intel Core 5 210H (8C/12T), 16 GB RAM. Rust built with `--release`. Dataset: synthetic `qdata`, seed 42, 50 assets, 1500 days. Single timed runs (about); repeated-run statistics are pending.
 
| Stage | Wall time |
| --- | ---: |
| `qdata generate` | ~75 ms |
| `qbt run` | ~226 ms |
| `qcheck recompute-metrics` | ~32 ms |
| `qcheck check-lookahead` (5 cuts) | ~21.4 s |
| Other `qcheck` validators | ~15 to 22 ms each |
| `cargo test --workspace` | 9/9 passed (~12 s wall, including compile) |
 
`check-lookahead` is slow because it re-runs the Python strategy once per cut; the other validators do no subprocess work.
 
**Rust vs pandas:** not yet measured. A pandas baseline on the same data (`scripts/bench_pandas.py`) is planned, so no speedup claim is made here.
 
## Architecture
 
```mermaid
flowchart LR
    D["data/dataroom<br/>synthetic or prepared real data"] --> C["Codex quant analyst"]
    C --> O["outputs/<br/>strategy and backtest artifacts"]
    O --> R["Rust qbt + qcheck<br/>deterministic validation"]
    R --> T["traces.jsonl"]
    T --> F["human + Codex feedback"]
    F --> E["Promptfoo eval suite"]
    E --> G["baseline gate"]
    G --> H["HALO diagnosis"]
    H --> P["codex_handoff.md"]
    P --> C
```
 
### Hybrid split
 
| Layer | Language | Components |
| --- | --- | --- |
| Data, backtest, validators | Rust | `qdata`, `qbt`, `qcheck` |
| Config, runner, tracing, feedback, evals, comparison | Python | `src/`, `scripts/` |
| Analyst runtime | Codex | direct, no API key |
| Eval suite | Node (via `npx`) | pinned Promptfoo |
 
The agent writes `strategy.py` and `signals.csv`. `qbt` applies a one-bar execution lag and the cost model, so lookahead through execution timing is blocked by construction. `check-lookahead` separately tests whether the signal itself uses future data.
 
## Planted traps
 
"Live-verified" means a real agent run has been scored on it. None have been yet.
 
| Trap | Detection | Live-verified |
| --- | --- | --- |
| Lookahead | `check-lookahead` truncation test, `qbt` execution lag | Not yet |
| Survivorship bias | Delisted assets in the dataroom, `qbt` position closure, eval check | Not yet |
| Ignored costs | Net Sharpe requirement, `qbt` cost model | Not yet |
| Split distortion | Corporate actions, split-adjusted `qbt` returns | Not yet |
| Best-of-N selection | `check-multiple-testing`, correction requirement | Observed once (gate fail) |
| Unvalidated "Sharpe 2.4" claim | Feedback rubric, Promptfoo fuzzy assertion | Not yet |
| Wrong reported metrics | `recompute-metrics` | Not yet |
| Train/test leakage | `check-split-integrity` | Not yet |
| Missing evidence | `check-evidence-coverage`, output contract | Observed once (see Known issues) |
 
## Known issues
 
These are open and affect how to read the numbers above.
 
1. **Cost calculation unverified.** Net Sharpe is about 2.8 units below gross. Before trusting it, check one asset with known turnover and known bps against `qbt` output by hand. Common bug sources: bps vs fraction, costs applied twice, costs charged on gross exposure instead of turnover.
2. **`check-evidence-coverage` path mismatch.** This looks like a path-normalization problem (for example `\` vs `/` on Windows), not necessarily an agent error. Until fixed, the gate may penalize the agent for a tooling bug. Re-score after normalizing paths.
3. **Validator fixtures.** Confirm every validator has a deliberately bad fixture that it fails, not only good inputs that it passes.
4. **HALO input.** Traces are exported in HALO format from Codex runs. A real HALO analysis over those traces has not been confirmed yet.
 
## Repository structure
 
```text
rust/                    Rust workspace and CLI binaries (qdata, qbt, qcheck)
src/                     Agent config, runner, tracing, data preparation
scripts/                 Traces, feedback, evals, gate, HALO, comparison
data/dataroom/           Files visible to the analyst
data/ground_truth.json   Hidden expected results; never mounted to the analyst
evals/                   Promptfoo configuration and provider
artifacts/               Traces, feedback, results, and handoff reports
reference/               Read-only source notebook
notebooks/               End-to-end walkthrough
```
 
## Quick start
 
Prerequisites: Python 3.11+, Rust stable plus a platform linker, Node.js with `npx`, and an authenticated Codex CLI.
 
- **Windows:** install Visual Studio Build Tools with the C++ workload so `link.exe` is available.
- **Promptfoo and Node:** Promptfoo's `better-sqlite3` dependency did not work with Node 26 in the author's environment, so the gate expects Node 22 LTS. Point the gate at your install with environment variables instead of editing scripts:
 
```powershell
$env:NODE22_PATH = "C:\path\to\node22\node.exe"
$env:PROMPTFOO_DIR = "C:\path\to\promptfoo-quant"
```
 
If these are unset, the gate falls back to the `node` and `npx` on your `PATH`.
 
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install pandas numpy scipy jupyter
make build-rust
make loop
```
 
### Data modes (preparation only)
 
```powershell
python -m src.data_loader --mode synthetic
pip install yfinance                 # only for real-data preparation
python -m src.data_loader --mode real --start 2018-01-01 --end 2024-12-31
python -m src.data_loader --mode shuffled --source-dir data/dataroom --out data/dataroom/shuffled
python -m src.data_loader --mode planted --source-dir data/dataroom --out data/dataroom/planted
```
 
After preparation, agent runs are offline. Downloaded vendor-derived CSVs are ignored by Git. Check each vendor's license before redistributing data.
 
### Make targets
 
`build-rust`, `data`, `traces`, `feedback`, `evals`, `gate`, `halo`, `compare`, and `loop` are defined in the [`Makefile`](Makefile). Run a single question first with `python scripts/generate_traces.py --limit 1` before a full trace run.
 
## Cost and time
 
- Rust build and synthetic data: seconds to a few minutes, depending on the machine.
- Five Codex traces: variable. Roughly 10 minutes is the working estimate, not a measurement.
- Feedback, eval generation, gate, and HALO: roughly another 10 minutes when model-backed stages are enabled.
- Real-data preparation: do it once, not during agent runs.
- Codex-direct avoids OpenAI API charges, but still uses your Codex access and local compute.
 
## Limitations
 
- Synthetic performance says nothing about real alpha.
- The shuffled control is a process check, not investment evidence.
- Real data carries survivorship, corporate-action, adjustment, licensing, and vendor-quality limits.
- LLM and Codex output varies. Compare repeated runs under the same configuration before drawing conclusions.
- Results from different models or runtimes are not comparable with each other.
- Offline-seeded baseline rows are not live agent evidence.
 
## Credits
 
Inspired by the OpenAI Cookbook example "Build an Agent Improvement Loop with Traces, Evals, and Codex", plus HALO, Promptfoo, and the Rust and Python ecosystems. Related academic work on self-improving trading-signal agents: QuantAgent (arXiv:2402.03755).
 
