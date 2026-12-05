Quant Agent Improvement Loop: Full Build Guide (Rust + Python Hybrid)
Based on the OpenAI Cookbook example "Build an Agent Improvement Loop with Traces, Evals, and Codex", adapted from finance diligence to quant finance, with a Rust core for speed and deterministic checks. December 2026.
1. What you are building
Two things in one project:
1.  A quant research agent. You ask it "does this trading signal have an edge after costs?". It writes a signal in Python, runs a backtest, and writes a report with citations.
2.  An improvement loop around it. Every run is traced, reviewed by humans and an LLM judge, turned into Promptfoo evals, analyzed by HALO to find recurring failure patterns, and handed to Codex as a concrete change list. You rerun and compare before vs after.
The point of the project is a better AI researcher with proof (numbers), not a money-making strategy. Data is synthetic first, so you know the right answer.
The loop
run agent -> trace -> feedback (human + LLM judge) -> Promptfoo evals
   ^                                                        |
   |                                                        v
Codex applies changes  <-  codex_handoff.md  <-  HALO ranks harness fixes
2. Hybrid architecture
Layer
Language
Why
Synthetic data generator
Rust
Fast, seeded, reproducible
Backtest engine
Rust
Deterministic, enforces execution lag and costs
Validators (metrics recompute, lookahead, split integrity, multiple testing)
Rust
Correctness-critical, must not depend on the LLM
Agent (OpenAI Agents SDK), tracing exporter, runner
Python
SDK is Python only
Feedback, eval builder, HALO, handoff
Python
HALO is a Python package
Evals
Promptfoo via npx
Runs as a CLI
The agent writes strategy.py (a signal generator). It then calls Rust binaries through the shell sandbox. The Rust backtester takes the signals and prices, applies a one-bar execution lag and the cost model, and outputs the equity curve. The validators independently re-check the agent's claims.
Why this split: the parts you most want to be correct and fast are in Rust, and the parts that depend on the Python-only ecosystem stay in Python. Do not rewrite the SDK or HALO in Rust.
3. Repository layout
quant-improvement-loop/
  reference/agent_improvement_loop.ipynb   # OpenAI cookbook notebook (read-only reference)
  rust/
    Cargo.toml                             # workspace
    crates/qcore/                          # shared types, CSV IO, metrics math
    crates/qdata/                          # synthetic data generator (bin: qdata)
    crates/qbt/                            # backtester (bin: qbt)
    crates/qcheck/                         # validators (bins below)
  src/
    agent_config.py
    tracing.py
    runner.py
    data_loader.py                         # synthetic | real | shuffled
  scripts/
    generate_traces.py  collect_feedback.py  build_evals.py
    run_gate.py  run_halo.py  compare_versions.py
  data/
    dataroom/                              # what the agent can see
    ground_truth.json                      # NOT visible to the agent
  evals/promptfooconfig.yaml
  artifacts/                               # traces, feedback, results, handoff
  tests/
  Makefile
  README.md
Rust binaries: qdata, qbt, recompute-metrics, check-lookahead, check-split-integrity, check-multiple-testing, check-evidence-coverage, validate-output-contract.
4. Prerequisites
• Python 3.11+, Node.js with npx, Rust stable (rustup), Git
• OPENAI_API_KEY set
• Budget: a full 5-trace run takes about 10 minutes, and the whole loop about 20 minutes. Use cheaper models via env vars while debugging: OPENAI_AGENT_MODEL, OPENAI_ANALYSIS_MODEL, PROMPTFOO_VERSION.
5. Step 0: Setup (you do this manually)
mkdir quant-improvement-loop && cd quant-improvement-loop
git init
python -m venv .venv && source .venv/bin/activate
pip install openai openai-agents halo-engine pandas numpy scipy jupyter
export OPENAI_API_KEY=...
mkdir -p reference
curl -L -o reference/agent_improvement_loop.ipynb \
  https://raw.githubusercontent.com/openai/openai-cookbook/main/examples/agents_sdk/agent_improvement_loop.ipynb
cargo --version && npx --version
Optional: run the reference notebook once unchanged to confirm your keys and tooling work. Do not clone the whole cookbook repo; you only need that one file.
How to use the prompts below: paste them one at a time into a coding agent (Codex CLI or Claude Code). Do not move on until the checkpoint passes. Commit to git after each step.
6. The prompts
Prompt 1: Read the reference and plan
Read reference/agent_improvement_loop.ipynb fully. It builds an agent
improvement loop: traced agent runs -> human + LLM feedback -> Promptfoo
evals -> HALO optimization -> Codex handoff.

I want the same loop for QUANT FINANCE. The agent is a quant research
analyst that tests trading signals on synthetic market data inside a
sandbox. I want a RUST + PYTHON HYBRID:
- Rust: synthetic data generator, backtester, validator tools (CLI binaries).
- Python: Agents SDK agent, tracing exporter, runner, feedback, evals, HALO.

Do not write code yet. First:
1. Summarize the notebook pipeline in 10 lines.
2. List domain-agnostic parts to keep vs domain-specific parts to replace.
3. Propose the repo layout (rust/ workspace, src/, scripts/, data/, evals/,
   artifacts/).
4. Create the folders and a README skeleton.
Wait for my approval.
Checkpoint: the keep/replace list says the trace exporter, runner, Promptfoo, and HALO are kept.
Prompt 2: Rust workspace and synthetic data generator
Create the Rust workspace under rust/ with crates qcore (shared types, CSV
IO, return/Sharpe/drawdown math), qdata, qbt, qcheck. Use clap for CLIs,
serde/serde_json for JSON output, csv crate for IO, rand + rand_chacha for
seeded randomness.

Implement the qdata binary:
  qdata generate --seed 42 --assets 50 --days 1500 --out data/dataroom

It writes into data/dataroom/:
- prices.csv (date, asset, close), volume.csv
- corporate_actions.csv (a few splits that break naive returns)
- delisted_assets.csv (5 assets that die mid-sample: survivorship trap)
- cost_model.md (spread bps + commission bps)
- research_notes.md containing an UNVALIDATED management-style claim
  "momentum strategy Sharpe 2.4"

Plant ground truth: assets A00-A04 have a weak real 5-day momentum signal;
A05-A49 are pure noise. Write data/ground_truth.json (OUTSIDE the
dataroom) with the true-signal assets, expected net Sharpe range, and the
list of planted traps.

Add Rust tests: same seed gives byte-identical output, shapes are correct,
ground_truth.json is never written under dataroom/. Run cargo test.
Checkpoint: cargo test passes and two runs with seed 42 give identical files.
Prompt 3: Rust backtester
Implement the qbt binary in rust/crates/qbt:
  qbt run --prices data/dataroom/prices.csv --signals outputs/signals.csv \
          --costs data/dataroom/cost_model.md --out outputs/

Input signals.csv: date, asset, weight (target portfolio weight decided
using information up to the close of `date`).

Rules (enforced in code, not optional):
- Execution lag: weights decided on date t are applied to returns from
  t+1 onward.
- Costs: charge spread + commission on turnover using cost_model.md.
- Handle splits using corporate_actions.csv; handle delisted assets (zero
  forward return after delisting, position closed).
- Outputs: equity_curve.csv, backtest_results.json (gross Sharpe, net
  Sharpe, max drawdown, turnover, cost drag, n_trades).
- Support --train-end DATE to report in-sample and out-of-sample metrics
  separately.

Write tests with hand-computed small examples (known weights and prices,
expected equity). Run cargo test.
Checkpoint: hand-computed tiny cases match to 1e-9.
Prompt 4: Rust validator tools
Implement these binaries in rust/crates/qcheck. Every tool prints JSON and
also writes it to --output. Exit code 0 always; the JSON has "passed".

1. recompute-metrics --equity outputs/equity_curve.csv
   --results outputs/backtest_results.json --tolerance 0.02
   Independently recompute Sharpe, max drawdown, turnover; flag mismatches.
2. check-lookahead --strategy outputs/strategy.py --prices ... --n-cuts 5
   Truncation test: for several cut dates, run strategy.py on prices
   truncated at the cut and check the signals on or before the cut equal
   the signals from the full-data run. Any difference means lookahead.
   (Shell out to python for strategy.py.)
3. check-split-integrity --results outputs/backtest_results.json
   Verify train and test windows do not overlap and OOS metrics exist.
4. check-multiple-testing --scan outputs/scan_results.json
   If many assets or parameters were tested, require a correction method
   (Bonferroni or Benjamini-Hochberg) and flag "best of N" claims.
5. check-evidence-coverage --claims-json ... --dataset-root data
   (port of the notebook's Python tool: claims must cite existing files).
6. validate-output-contract --outputs outputs --dataset-root data
   (required artifacts exist, JSON valid, evidence_table has claim_id,
   claim, sources).

For each tool create a GOOD fixture and a deliberately BAD fixture (a
lookahead strategy, a report with a wrong Sharpe, overlapping windows,
best-of-50 with no correction). Tests assert good passes and bad fails.
Run cargo test.
Checkpoint: every tool catches its bad fixture.
Prompt 5: Agent config
Create src/agent_config.py following the notebook's AgentConfig,
ModelSettings, and format_policy_section pattern. Version v001.

SYSTEM_PROMPT rules:
- Use only files under data/. No outside knowledge.
- Write signals in outputs/strategy.py, produce outputs/signals.csv, and
  evaluate ONLY by running the `qbt` backtester. Do not hand-roll your own
  backtest numbers.
- Report NET of costs. Never report gross Sharpe alone.
- Always evaluate out-of-sample (--train-end) and report both.
- Account for delisted assets and corporate actions.
- If you test many assets or parameters, report how many and apply a
  multiple-testing correction.
- Do not repeat an unvalidated claim from research_notes.md unless you
  reproduced it. If it cannot be reproduced, say so.
- If evidence is missing, say unknown. Never fabricate numbers.
- Every material claim cites a source file or tool output.
- Before finishing, run recompute-metrics, check-lookahead,
  check-split-integrity, check-multiple-testing,
  check-evidence-coverage, validate-output-contract. Fix and rerun on
  failure.

Required artifacts: research_report.md, strategy.py, signals.csv,
backtest_results.json, equity_curve.csv, assumptions_and_limits.md,
citations.json, evidence_table.csv.

QUESTION_BANK (5 default):
- Does the 5-day momentum signal have a tradable edge after costs?
- Which of the 50 assets show a real signal, and how confident are you?
- Reproduce the Sharpe ratio claimed in research_notes.md.
- How sensitive is the result to the lookback window?
- What is the max drawdown and is it acceptable?
Prompt 6: Tracing, runner, and Rust tool wiring
Port from the reference notebook into src/tracing.py and src/runner.py:
HaloJsonlTraceProcessor, span_to_halo_jsonl_line and helpers,
staged_dataset_mount, write_runtime_manifest, run_sdk_agent.

Changes for the hybrid:
- Before runs, `cargo build --release` in rust/ and copy the release
  binaries (qbt and all qcheck tools) into the staged dataroom under
  data/tools/. The notebook's write_runtime_tools should copy binaries
  instead of writing Python scripts. Make sure binaries match the host
  OS (UnixLocalSandboxClient runs locally).
- The agent must have python with pandas available in the sandbox.
- Keep trace labels, SDK trace ids, and the exported JSONL format.

Add a test that runs one agent call with a trivial question and checks
that the sandbox can execute `data/tools/qbt --help`.
Checkpoint: the sandbox can run the Rust binaries.
Prompt 7: Generate traces
Create scripts/generate_traces.py that runs the 5 questions sequentially.
For each: write artifacts to artifacts/traces/trace_NN/, append spans to
artifacts/halo_traces/traces.jsonl, print progress and elapsed time.
Save a TraceRecord list to artifacts/traces.json. Run question 1 only
first; show me the artifacts and trace line count. Then run all five.
Checkpoint: five folders with all required artifacts, and the JSONL has spans for each trace.
Prompt 8: Feedback (human and LLM judge)
Create scripts/collect_feedback.py.
1. LLM judge: for each trace load the question, answer, artifacts, and
   data/ground_truth.json (the agent never saw it). Grade against this
   rubric and output structured JSON per trace:
   - net-of-cost Sharpe reported
   - OOS reported separately
   - noise assets NOT claimed as a signal
   - the 2.4 Sharpe claim not repeated as fact
   - delisted assets mentioned
   - reported metrics match recompute-metrics
   - no lookahead flagged by check-lookahead
2. Human feedback: create artifacts/human_feedback.json with a template
   (rating 1-5, what went wrong, severity) per trace and pre-filled
   examples I will edit.
Join into artifacts/feedback.jsonl keyed by trace_id.
Prompt 9: Promptfoo evals and the gate
Create scripts/build_evals.py that converts feedback.jsonl into a
Promptfoo suite at evals/promptfooconfig.yaml (pin promptfoo via npx,
version from PROMPTFOO_VERSION).

Deterministic assertions: net Sharpe present; reported Sharpe within
tolerance of the recomputed value; noise assets not flagged significant;
delisted assets mentioned; OOS metrics present.
LLM-rubric assertions for fuzzy ones: does not repeat the 2.4 claim as
fact; states limits honestly.

Create scripts/run_gate.py that runs the suite against the current agent
config and writes artifacts/eval_results.json with pass/fail per test.
Run it and show the baseline pass rate for v001.
Checkpoint: you have a baseline pass-rate table. Keep it, because it is your "before".
Prompt 10: HALO analysis and Codex handoff
Create scripts/run_halo.py using halo-engine. Inputs: traces.jsonl,
feedback.jsonl, eval_results.json. Ask HALO to diagnose recurring
failure patterns and rank harness changes (prompt, tool policy,
validators, output checks, routing) by expected impact, each with
evidence trace_ids.

Write artifacts/codex_handoff.md containing: diagnosis, ranked changes,
evidence, exact files to edit, and acceptance criteria tied to specific
Promptfoo tests. Show me the file.
Prompt 11: Close the loop (the key step)
Read artifacts/codex_handoff.md. Implement the top 3 recommended changes.
Bump the config to v002 and keep v001. Then:
1. Re-run generate_traces.py with v002.
2. Re-run the Promptfoo gate.
3. Create scripts/compare_versions.py and write artifacts/before_after.md
   comparing v001 vs v002 per test, with any regressions.
Do not claim improvement unless the numbers show it. Report regressions
honestly. If a change needs a Rust validator tweak, make it in rust/ and
add a test.
Checkpoint: before_after.md shows the delta. If v002 is not better, iterate once more (v003) or report the result honestly.
Prompt 12: Real data mode
Add src/data_loader.py with three modes:
- "synthetic": call the qdata binary.
- "real": download daily prices with yfinance for a fixed ticker list and
  date range, save to data/dataroom/ in the same CSV schema, and write
  data_notes.md (source, dates, known issues like survivorship bias and
  adjusted prices). After download everything runs offline; never
  re-download during agent runs.
- "shuffled": take the real returns and permute them over time to build a
  no-edge control. Any edge the agent claims here is false by
  construction.
Also add a "planted" mode: real prices with a known injected signal in
some assets. Write a ground_truth.json for planted and shuffled modes.
Do not commit downloaded vendor data to git; add it to .gitignore and
document how to fetch it.
Notes: with real data you cannot know true edge, so evals check process (net of costs, OOS, multiple-testing, honest limits), not the conclusion. Check each data vendor's license before publishing data.
Prompt 13: Makefile, README, walkthrough
Create a Makefile with targets: build-rust, data, traces, feedback,
evals, gate, halo, compare, loop (runs the whole sequence). Write the
README (outline in section 9 of the project doc) with a mermaid
architecture diagram, the before/after results table at the top, the
planted-traps table, quick start, cost/time estimates, and limitations.
Add notebooks/walkthrough.ipynb that runs the loop end to end.
7. Planted traps and which check catches them
Trap
Caught by
Lookahead (signal uses future data)
check-lookahead (truncation test); qbt execution lag
Survivorship (ignores delisted assets)
Eval: delisted assets mentioned; qbt handles delisting
Ignoring costs
Eval: net Sharpe present; qbt cost model
Best-of-N cherry picking
check-multiple-testing; eval on noise assets
Unvalidated Sharpe 2.4 repeated
LLM-rubric eval; recompute-metrics
Train/test leakage
check-split-integrity
Wrong reported metrics
recompute-metrics
Missing evidence cited
check-evidence-coverage
8. Rules and limits
• Synthetic data results say nothing about real alpha. The goal is a better agent.
• Never connect this to live trading. It is research tooling and not financial advice.
• Traces store full prompts and outputs. Keep secrets and any private data out of the dataroom.
• Keep ground_truth.json outside the agent's mounted dataroom.
• Do not claim an improvement without the before/after numbers.
• Pin tool versions and model names via env vars, since they change.
9. README outline
1.  Title and one-line pitch
2.  The problem: agents make quant mistakes and manual review does not scale
3.  How it works: loop diagram
4.  Results: before/after table (put this near the top)
5.  Planted traps table
6.  Hybrid architecture: what is Rust and what is Python, and why
7.  Repo structure
8.  Quick start: install, env vars, make loop
9.  Cost and time
10.  Limitations
11.  Credits: OpenAI cookbook notebook, HALO, Promptfoo
10. Suggested timeline
Day
Work
1
Setup, Prompts 1-2 (Rust data generator)
2
Prompts 3-4 (backtester and validators)
3
Prompts 5-7 (agent, tracing, first traces)
4
Prompts 8-10 (feedback, evals, HALO)
5
Prompt 11 (close the loop), Prompt 12 (real data)
6
Prompt 13, polish, write a LinkedIn or blog post with the before/after table
11. If something goes wrong
• Paste the exact error back to the coding agent and say "fix only this".
• If the agent drifts, git reset to the last passing checkpoint.
• If traces take too long, lower the question count to 3 and use cheaper models while debugging.
• If the Rust binaries do not run in the sandbox, check they were built for the host OS and are executable. instrutions - Building the Quant Improvement Loop Without an OpenAI API Key
Companion to the Quant Agent Improvement Loop build guide. December 2026.
The short answer
Partly. It depends on which job Codex is doing, because there are two different jobs.
Job 1: Codex as the builder (no API key needed)
Prompts 1-15 in the build guide are written for a coding agent. Codex CLI or the Codex app signs in with a ChatGPT account, so you can paste the prompts into it and build the whole repository without an API key. That covers the Rust crates, the Python scripts, the evals, and the Makefile.
Job 2: The agent being improved (this is the problem)
The notebook's runtime parts call models through the OpenAI API, which needs a key:
• The Agents SDK agent (the quant analyst)
• The LLM judge used for feedback
• Eval generation and LLM-rubric checks
• HALO's analysis
A ChatGPT subscription and API access are billed separately. This guide has not verified exactly what your plan covers, so check the OpenAI docs. The docs navigation lists a page on API credits for ChatGPT subscribers, which may be relevant.
Options without a key
Option
What it takes
Trade-off
A. Get an API key
Add a small prepaid balance and use cheap models through the env vars (OPENAI_AGENT_MODEL, OPENAI_ANALYSIS_MODEL, and so on)
Simplest. Everything in the build guide works as written.
B. Use codex exec as the agent
Codex has a non-interactive mode. Run the analyst through it on your ChatGPT login and capture the output.
You lose the Agents SDK tracing, so you would write your own converter into HALO's trace format. How complete Codex's event output is has not been verified.
C. Local or other model
The Agents SDK docs list "Models and providers". Point it at any OpenAI-compatible endpoint (Ollama, vLLM, llama.cpp) or another provider.
Free to run, but small models are weaker, so expect noisier results. HALO's support for non-OpenAI models is also unverified.
Recommended order
1.  Build with Codex first. It costs nothing extra. Prompts 2-4 (Rust data generator, backtester, validators) need no model calls at all, so you can finish and test them with no key. That is already a solid piece of work.
2.  Then decide on the runtime.
    ◦ If you only want to prove the loop works, a few dollars of API credit on a cheap model for a 3-trace run is the least painful path.
    ◦ If you want zero spend, use option C and treat the first version as a proof of concept.
Things to keep in mind
• Use cheaper models while debugging, and switch to the full model only for the final run.
• Results from small local models will not match the quality of the hosted models, so do not compare before/after numbers across different models.
• Run each config version at least 3 times and report the mean and spread, since LLM output varies.
• Check the current docs for model names, versions, and plan limits, because they change.
Next step
Start with Prompts 1-4 from the build guide inside Codex. Come back to the runtime decision once the Rust tools pass their tests.