"""Minimal iterative alpha search loop, expressiveness check, and log-replay evaluator."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import random
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN_EXT = ".exe" if sys.platform == "win32" else ""


@dataclass(frozen=True)
class FactorSpec:
    family: str  # "momentum" | "mean_reversion" | "vol_adj_momentum"
    lookback: int
    top_frac: float
    rebalance_days: int
    long_only: bool = False
    vol_window: int = 20

    def key(self) -> tuple[object, ...]:
        return (self.family, self.lookback, self.top_frac, self.rebalance_days, self.long_only, self.vol_window)


def rust_bin(name: str) -> Path:
    path = ROOT / "rust" / "target" / "release" / f"{name}{BIN_EXT}"
    if not path.exists():
        raise FileNotFoundError(f"Missing release binary: {path}. Build rust workspace first.")
    return path


def load_prices(prices_path: Path) -> tuple[list[str], dict[str, list[tuple[str, float]]]]:
    by_asset: dict[str, list[tuple[str, float]]] = defaultdict(list)
    dates_set: set[str] = set()
    with prices_path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            d = row["date"]
            dates_set.add(d)
            by_asset[row["asset"]].append((d, float(row["close"])))
    for asset in by_asset:
        by_asset[asset].sort(key=lambda x: x[0])
    return sorted(dates_set), dict(by_asset)


def generate_signals(
    spec: FactorSpec,
    dates: list[str],
    by_asset: dict[str, list[tuple[str, float]]],
    out_path: Path,
) -> None:
    """Materialize a FactorSpec into signals.csv using strictly causal (<= t) prices."""
    date_to_idx = {d: i for i, d in enumerate(dates)}
    asset_close: dict[str, dict[str, float]] = {
        a: {d: c for d, c in series} for a, series in by_asset.items()
    }
    assets = sorted(by_asset.keys())
    signals: list[tuple[str, str, float]] = []
    last_weights: dict[str, float] = {a: 0.0 for a in assets}

    for t_idx, d in enumerate(dates):
        if t_idx % spec.rebalance_days != 0 and t_idx > 0:
            for a in assets:
                signals.append((d, a, last_weights[a]))
            continue

        scores: list[tuple[float, str]] = []
        lookback_idx = t_idx - spec.lookback
        if lookback_idx >= 0:
            d_prev = dates[lookback_idx]
            for a in assets:
                c_now = asset_close[a].get(d)
                c_prev = asset_close[a].get(d_prev)
                if c_now is None or c_prev is None or c_prev <= 0.0:
                    continue
                mom = c_now / c_prev - 1.0
                if spec.family == "momentum":
                    score = mom
                elif spec.family == "mean_reversion":
                    score = -mom
                elif spec.family == "vol_adj_momentum":
                    v_start = max(1, t_idx - spec.vol_window)
                    rets = []
                    for k in range(v_start, t_idx + 1):
                        c1 = asset_close[a].get(dates[k])
                        c0 = asset_close[a].get(dates[k - 1])
                        if c1 is not None and c0 is not None and c0 > 0.0:
                            rets.append(c1 / c0 - 1.0)
                    vol = (sum(r * r for r in rets) / len(rets)) ** 0.5 if len(rets) >= 2 else 0.0
                    score = mom / vol if vol > 1e-8 else 0.0
                else:
                    raise ValueError(f"Unknown factor family: {spec.family}")
                scores.append((score, a))

        weights = {a: 0.0 for a in assets}
        if scores:
            scores.sort(key=lambda x: (x[0], x[1]))
            n = max(1, int(len(scores) * spec.top_frac))
            if spec.long_only:
                for _, a in scores[-n:]:
                    weights[a] = 1.0 / n
            else:
                for _, a in scores[:n]:
                    weights[a] = -0.5 / n
                for _, a in scores[-n:]:
                    weights[a] = 0.5 / n
        last_weights = weights
        for a in assets:
            signals.append((d, a, weights[a]))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "asset", "weight"])
        writer.writerows(signals)
    _ = date_to_idx


def run_trial(
    spec: FactorSpec,
    dates: list[str],
    by_asset: dict[str, list[tuple[str, float]]],
    costs_path: Path,
    prices_path: Path,
    train_end: str,
    trial_dir: Path,
) -> dict[str, object]:
    sig_path = trial_dir / "signals.csv"
    bt_dir = trial_dir / "backtest"
    generate_signals(spec, dates, by_asset, sig_path)
    subprocess.run(
        [
            str(rust_bin("qbt")),
            "run",
            "--prices",
            str(prices_path),
            "--signals",
            str(sig_path),
            "--costs",
            str(costs_path),
            "--train-end",
            train_end,
            "--out",
            str(bt_dir),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    results = json.loads((bt_dir / "backtest_results.json").read_text(encoding="utf-8"))
    return {
        "factor": asdict(spec),
        "in_sample": results["in_sample"],
        "out_of_sample": results["out_of_sample"],
        "equity_csv": str(bt_dir / "equity_curve.csv"),
    }


def adaptive_candidate_pool() -> list[FactorSpec]:
    pool: list[FactorSpec] = []
    for fam in ["momentum", "mean_reversion", "vol_adj_momentum"]:
        for lb in [3, 5, 10, 20, 40]:
            for reb in [5, 10, 20]:
                for top in [0.10, 0.20]:
                    for lo in [False, True]:
                        pool.append(FactorSpec(fam, lb, top, reb, long_only=lo))
    return pool


def propose_llm_candidate(
    history: list[dict[str, object]],
    tried: set[tuple[object, ...]],
    rng: random.Random,
    llm_backend: str = "opencode",
    llm_model: str | None = None,
) -> tuple[FactorSpec, dict[str, float]]:
    """Invoke OpenCode or Codex CLI to propose the next FactorSpec given in-sample history only."""
    summary = [
        {
            "trial": i + 1,
            "factor": h["factor"],
            "in_sample_net_sharpe": round(float(h["in_sample"]["net_sharpe"]), 4),
            "in_sample_turnover": round(float(h["in_sample"]["turnover"]), 2),
        }
        for i, h in enumerate(history[-10:])
    ]
    tried_list = [
        {"family": f, "lookback": lb, "top_frac": tf, "rebalance_days": rd, "long_only": lo}
        for (f, lb, tf, rd, lo, _) in sorted(tried)
    ]
    prompt = (
        "You are a quant researcher optimizing a factor on synthetic daily prices.\n"
        "Return ONLY one JSON object (no markdown, no explanation) with keys: "
        "family (momentum|mean_reversion|vol_adj_momentum), "
        "lookback (int 2..60), top_frac (float 0.05..0.30), rebalance_days (int 3..25), long_only (bool).\n"
        f"Already tried (do not repeat): {json.dumps(tried_list[-12:])}\n"
        f"Recent in-sample trials: {json.dumps(summary)}\n"
    )
    if llm_backend == "openrouter":
        api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("OPENROUTER_API_KEY environment variable is not set")
        model = llm_model or "nvidia/nemotron-3.5-super-vl:free"
        payload = json.dumps(
            {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.4,
            }
        ).encode("utf-8")
        last_err = "unknown error"
        for attempt in range(1, 6):
            t0 = time.perf_counter()
            req = urllib.request.Request(
                "https://openrouter.ai/api/v1/chat/completions",
                data=payload,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=90) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                wall = time.perf_counter() - t0
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")[:200]
                last_err = f"HTTP {exc.code} on attempt {attempt}: {err_body}"
                time.sleep(min(30, 2 ** attempt))
                continue
            except Exception as exc:
                last_err = f"request error on attempt {attempt}: {exc}"
                time.sleep(min(30, 2 ** attempt))
                continue

            choices = body.get("choices") or []
            text = (choices[0].get("message") or {}).get("content", "") if choices else ""
            usage = body.get("usage") or {}
            tokens_in = float(usage.get("prompt_tokens", 0) or 0)
            tokens_out = float(usage.get("completion_tokens", 0) or 0)
            cost_usd = float(usage.get("cost", 0) or 0)

            start, end = text.find("{"), text.rfind("}")
            if start != -1 and end > start:
                try:
                    raw = json.loads(text[start : end + 1])
                    spec = FactorSpec(
                        family=str(raw.get("family", "momentum")),
                        lookback=max(2, min(60, int(raw.get("lookback", 5)))),
                        top_frac=max(0.05, min(0.30, float(raw.get("top_frac", 0.10)))),
                        rebalance_days=max(1, min(30, int(raw.get("rebalance_days", 5)))),
                        long_only=bool(raw.get("long_only", False)),
                    )
                    if spec.key() not in tried:
                        return spec, {
                            "wall_sec": wall,
                            "llm_ok": 1.0,
                            "tokens_in": tokens_in,
                            "tokens_out": tokens_out,
                            "cost_usd": cost_usd,
                        }
                    last_err = f"duplicate spec {spec.key()} on attempt {attempt}"
                except (json.JSONDecodeError, ValueError, TypeError) as exc:
                    last_err = f"parse error on attempt {attempt}: {exc}"
            else:
                last_err = f"no JSON object in output on attempt {attempt}"
            time.sleep(min(30, 2 ** attempt))
        raise RuntimeError(f"OpenRouter proposal failed after 5 attempts: {last_err}")

    if llm_backend == "opencode":
        model = llm_model or "opencode/deepseek-v4.1-flash-free"
        cmd = ["opencode", "run", "--standalone", "--model", model, "--format", "json", "--archived", prompt]
    else:
        cmd = ["codex", "exec", "--skip-git-repo-check", prompt]

    last_err = "unknown error"
    for attempt in range(1, 5):
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            last_err = f"timeout on attempt {attempt}"
            time.sleep(2 ** attempt)
            continue
        wall = time.perf_counter() - t0

        text = proc.stdout.strip()
        tokens_in = 0.0
        tokens_out = 0.0
        cost_usd = 0.0
        if llm_backend == "opencode" and proc.returncode == 0:
            collected: list[str] = []
            for line in text.splitlines():
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
                if ev.get("type") == "text" and isinstance(part.get("text"), str):
                    collected.append(part["text"])
                elif isinstance(ev.get("text"), str):
                    collected.append(ev["text"])
                tokens = part.get("tokens") or ev.get("tokens") or {}
                if isinstance(tokens, dict):
                    tokens_in += float(tokens.get("input", 0) or 0)
                    tokens_out += float(tokens.get("output", 0) or 0)
                if part.get("cost") is not None:
                    cost_usd += float(part["cost"] or 0)
                elif ev.get("cost") is not None:
                    cost_usd += float(ev["cost"] or 0)
            if collected:
                text = "\n".join(collected)

        if proc.returncode == 0:
            start, end = text.find("{"), text.rfind("}")
            if start != -1 and end > start:
                try:
                    raw = json.loads(text[start : end + 1])
                    spec = FactorSpec(
                        family=str(raw.get("family", "momentum")),
                        lookback=max(2, min(60, int(raw.get("lookback", 5)))),
                        top_frac=max(0.05, min(0.30, float(raw.get("top_frac", 0.10)))),
                        rebalance_days=max(1, min(30, int(raw.get("rebalance_days", 5)))),
                        long_only=bool(raw.get("long_only", False)),
                    )
                    if spec.key() not in tried:
                        return spec, {
                            "wall_sec": wall,
                            "llm_ok": 1.0,
                            "tokens_in": tokens_in,
                            "tokens_out": tokens_out,
                            "cost_usd": cost_usd,
                        }
                    last_err = f"duplicate spec {spec.key()} on attempt {attempt}"
                except (json.JSONDecodeError, ValueError, TypeError) as exc:
                    last_err = f"parse error on attempt {attempt}: {exc}"
            else:
                last_err = f"no JSON object in output on attempt {attempt}"
        else:
            last_err = f"exit {proc.returncode} on attempt {attempt}: {proc.stderr[:200]}"
        time.sleep(2 ** attempt)

    raise RuntimeError(f"LLM proposal failed after 4 attempts (no silent fallback): {last_err}")


def run_search(
    seed: int,
    signal_level: str,
    max_trials: int,
    agent_mode: str,
    out_dir: Path,
    llm_backend: str = "opencode",
    llm_model: str | None = None,
) -> Path:
    run_dir = out_dir / f"{signal_level}_seed{seed}"
    dataroom = run_dir / "dataroom"
    subprocess.run(
        [
            str(rust_bin("qdata")),
            "generate",
            "--seed",
            str(seed),
            "--assets",
            "50",
            "--days",
            "1500",
            "--signal-level",
            signal_level,
            "--out",
            str(dataroom),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    prices_path = dataroom / "prices.csv"
    costs_path = dataroom / "cost_model.md"
    dates, by_asset = load_prices(prices_path)
    train_end = dates[int(len(dates) * 0.70) - 1]

    rng = random.Random(seed)
    pool = adaptive_candidate_pool()
    rng.shuffle(pool)
    tried: set[tuple[object, ...]] = set()
    trials: list[dict[str, object]] = []
    total_wall = 0.0
    total_tokens_in = 0.0
    total_tokens_out = 0.0
    total_cost_usd = 0.0
    llm_ok_count = 0

    for t in range(1, max_trials + 1):
        if agent_mode == "llm":
            spec, meta = propose_llm_candidate(trials, tried, rng, llm_backend=llm_backend, llm_model=llm_model)
            total_wall += meta["wall_sec"]
            total_tokens_in += meta["tokens_in"]
            total_tokens_out += meta["tokens_out"]
            total_cost_usd += meta["cost_usd"]
            llm_ok_count += int(meta["llm_ok"])
        else:
            spec = next(s for s in pool if s.key() not in tried)
        tried.add(spec.key())
        res = run_trial(spec, dates, by_asset, costs_path, prices_path, train_end, run_dir / f"trial_{t:02d}")
        res["trial_id"] = t
        trials.append(res)

    log_path = run_dir / "search_log.json"
    log_payload = {
        "seed": seed,
        "signal_level": signal_level,
        "agent_mode": agent_mode,
        "llm_backend": llm_backend if agent_mode == "llm" else None,
        "llm_model": llm_model if agent_mode == "llm" else None,
        "train_end": train_end,
        "n_trials": len(trials),
        "llm_ok_count": llm_ok_count,
        "total_llm_wall_sec": total_wall,
        "total_tokens_in": total_tokens_in,
        "total_tokens_out": total_tokens_out,
        "total_cost_usd": total_cost_usd,
        "trials": trials,
    }
    log_path.write_text(json.dumps(log_payload, indent=2) + "\n", encoding="utf-8")
    return log_path


def evaluate_dsr(equity_csv: str, n_trials: int, train_end: str, threshold: float, out_json: Path) -> dict[str, object]:
    subprocess.run(
        [
            str(rust_bin("qcheck")),
            "check-dsr",
            "--equity",
            equity_csv,
            "--n-trials",
            str(n_trials),
            "--threshold",
            str(threshold),
            "--train-end",
            train_end,
            "--output",
            str(out_json),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(out_json.read_text(encoding="utf-8"))


def evaluate_logs(log_paths: list[Path], dsr_threshold: float, rng_seed: int = 123) -> dict[str, object]:
    records = []
    for lp in log_paths:
        log = json.loads(lp.read_text(encoding="utf-8"))
        best = max(log["trials"], key=lambda x: float(x["in_sample"]["net_sharpe"]))
        dsr_res = evaluate_dsr(
            best["equity_csv"],
            log["n_trials"],
            log["train_end"],
            dsr_threshold,
            lp.parent / "dsr_eval.json",
        )
        records.append(
            {
                "signal_level": log["signal_level"],
                "seed": log["seed"],
                "n_trials": log["n_trials"],
                "best_in_sample_sharpe": float(best["in_sample"]["net_sharpe"]),
                "best_oos_sharpe": float(best["out_of_sample"]["net_sharpe"]),
                "dsr": float(dsr_res["details"]["dsr"]),
                "dsr_passed": bool(dsr_res["passed"]),
            }
        )

    k_accepted = sum(1 for r in records if r["dsr_passed"])
    rng = random.Random(rng_seed)
    chosen_indices = set(rng.sample(range(len(records)), k_accepted)) if k_accepted > 0 else set()
    for idx, r in enumerate(records):
        r["random_passed"] = idx in chosen_indices

    def summarize_subset(subset: list[dict[str, object]], flag_key: str | None) -> dict[str, object]:
        none_runs = [r for r in subset if r["signal_level"] == "none"]
        sig_runs = [r for r in subset if r["signal_level"] != "none"]
        accepted = [r for r in subset if (True if flag_key is None else r[flag_key])]
        false_disc = sum(1 for r in none_runs if (True if flag_key is None else r[flag_key]))
        true_rec = sum(1 for r in sig_runs if (True if flag_key is None else r[flag_key]))
        oos_accepted = [float(r["best_oos_sharpe"]) for r in accepted]
        oos_overall = [float(r["best_oos_sharpe"]) if (True if flag_key is None else r[flag_key]) else 0.0 for r in subset]
        n_sub = max(1, len(subset))
        return {
            "n_runs": len(subset),
            "n_accepted": len(accepted),
            "acceptance_rate": len(accepted) / n_sub,
            "abstention_rate": 1.0 - len(accepted) / n_sub,
            "false_discovery_rate_on_none": (false_disc / len(none_runs)) if none_runs else None,
            "signal_recovery_rate": (true_rec / len(sig_runs)) if sig_runs else None,
            "mean_oos_net_sharpe_accepted": sum(oos_accepted) / len(oos_accepted) if oos_accepted else 0.0,
            "mean_oos_net_sharpe_overall": sum(oos_overall) / n_sub,
        }

    levels = ["none", "weak", "medium", "strong"]
    by_level = {
        lvl: {
            "no_gate": summarize_subset([r for r in records if r["signal_level"] == lvl], None),
            "dsr_gate": summarize_subset([r for r in records if r["signal_level"] == lvl], "dsr_passed"),
            "random_matched": summarize_subset([r for r in records if r["signal_level"] == lvl], "random_passed"),
        }
        for lvl in levels
        if any(r["signal_level"] == lvl for r in records)
    }

    return {
        "n_runs": len(records),
        "dsr_threshold": dsr_threshold,
        "rules": {
            "no_gate": summarize_subset(records, None),
            "dsr_gate": summarize_subset(records, "dsr_passed"),
            "random_matched": summarize_subset(records, "random_passed"),
        },
        "by_signal_level": by_level,
        "records": records,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_search = sub.add_parser("search", help="Run one search loop")
    p_search.add_argument("--seed", type=int, default=42)
    p_search.add_argument("--signal-level", choices=["none", "weak", "medium", "strong"], default="medium")
    p_search.add_argument("--max-trials", type=int, default=15)
    p_search.add_argument("--agent-mode", choices=["heuristic", "llm"], default="heuristic")
    p_search.add_argument("--llm-backend", choices=["openrouter", "opencode", "codex"], default="openrouter")
    p_search.add_argument("--llm-model", default=None)
    p_search.add_argument("--out", type=Path, default=ROOT / "artifacts" / "alpha_loop")

    p_eval = sub.add_parser("evaluate", help="Replay all 3 rules on saved search_log.json files")
    p_eval.add_argument("--root", type=Path, default=ROOT / "artifacts" / "alpha_loop")
    p_eval.add_argument("--dsr-threshold", type=float, default=0.95)

    args = parser.parse_args()
    if args.cmd == "search":
        log_path = run_search(args.seed, args.signal_level, args.max_trials, args.agent_mode, args.out, args.llm_backend, args.llm_model)
        print(f"Saved search log: {log_path}")
    elif args.cmd == "evaluate":
        logs = sorted(args.root.glob("*/search_log.json"))
        summary = evaluate_logs(logs, args.dsr_threshold)
        out_path = args.root / "eval_summary.json"
        out_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(summary["rules"], indent=2))


if __name__ == "__main__":
    main()
