# Pre-Committed Benchmark Specification

**Research Question:**
When an LLM agent searches iteratively, how many false discoveries does a deflated-Sharpe gate prevent, and how many real signals does it lose?

## Fixed Setup (Locked Before 80-Run Sweep)
- **Data:** Synthetic 50-asset, 1500-day panels (`qdata generate`) with 70% in-sample / 30% out-of-sample split.
- **Signal Levels (Hidden from Agent):** `none`, `weak`, `medium`, `strong` (5-day momentum drift on `A00..A04` for non-`none`).
- **Search Budget:** `10` trials per search (`opencode/deepseek-v4.1-flash-free`, `--agent-mode llm`), `20` seeds × `4` signal levels = **80 searches**.
- **Gate:** Deterministic Rust DSR (`qcheck check-dsr`) on in-sample **excess returns**, counting every trial `N = 10`, with locked threshold **`DSR >= 0.95`**.
- **Rules Replayed on Identical Logs:**
  1. `no_gate` (accept highest in-sample net Sharpe)
  2. `dsr_gate` (accept iff `DSR >= 0.95`)
  3. `random_matched` (exact `k`-of-`n` random acceptance matching `dsr_gate`'s empirical acceptance count)
- **Primary Metrics:**
  - False discovery rate on `none` runs
  - Real signal recovery rate (`weak`, `medium`, `strong`, and combined)
  - Abstention rate
  - Mean OOS net Sharpe (conditional on accepted, and overall with `0.0` for abstained)
  - Wall-clock time and API cost per search
