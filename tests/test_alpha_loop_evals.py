"""Zero-token deterministic eval suite to verify qbt, qdata, qcheck, and alpha_loop before running the 80-search LLM benchmark."""

from __future__ import annotations

import csv
import json
import math
import subprocess
import tempfile
import unittest
from pathlib import Path

from src.alpha_loop import (
    FactorSpec,
    evaluate_dsr,
    evaluate_logs,
    generate_signals,
    load_prices,
    run_search,
    rust_bin,
)


class AlphaLoopEvals(unittest.TestCase):
    def test_01_qbt_cost_drift_and_excess_return_hand_check(self) -> None:
        """Hand-verify 1-asset cost, drifted-weight turnover, and excess return in qbt."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prices = root / "prices.csv"
            signals = root / "signals.csv"
            costs = root / "cost_model.md"
            out = root / "out"

            prices.write_text(
                "date,asset,close\n"
                "2020-01-01,A00,100.0\n"
                "2020-01-02,A00,110.0\n"
                "2020-01-03,A00,121.0\n",
                encoding="utf-8",
            )
            signals.write_text(
                "date,asset,weight\n"
                "2020-01-01,A00,1.0\n"
                "2020-01-02,A00,0.5\n",
                encoding="utf-8",
            )
            costs.write_text("Spread: 5 bps\nCommission: 1 bps\n", encoding="utf-8")

            subprocess.run(
                [
                    str(rust_bin("qbt")),
                    "run",
                    "--prices",
                    str(prices),
                    "--signals",
                    str(signals),
                    "--costs",
                    str(costs),
                    "--rf-annual",
                    "0.0252",
                    "--out",
                    str(out),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            with (out / "equity_curve.csv").open(newline="", encoding="utf-8") as h:
                rows = list(csv.DictReader(h))

            self.assertEqual(len(rows), 2)
            # Day 1: weight 0 -> 1.0, turnover=1.0, cost=6 bps=0.0006, gross=0.10, net=0.0994, rf=0.0001
            self.assertAlmostEqual(float(rows[0]["gross_return"]), 0.10, places=9)
            self.assertAlmostEqual(float(rows[0]["cost"]), 0.0006, places=9)
            self.assertAlmostEqual(float(rows[0]["net_return"]), 0.0994, places=9)
            self.assertAlmostEqual(float(rows[0]["excess_return"]), 0.0993, places=9)
            # Day 2: drifted weight is 1.0*(1.1/1.1)=1.0 -> target 0.5, turnover=0.5, cost=0.0003, gross=0.5*0.10=0.05
            self.assertAlmostEqual(float(rows[1]["turnover"]), 0.5, places=9)
            self.assertAlmostEqual(float(rows[1]["cost"]), 0.0003, places=9)
            self.assertAlmostEqual(float(rows[1]["net_return"]), 0.0497, places=9)

    def test_02_factor_signals_are_strictly_causal_no_lookahead(self) -> None:
        """Truncating prices at date T must leave all signals <= T bit-for-bit identical."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dataroom = root / "dataroom"
            subprocess.run(
                [str(rust_bin("qdata")), "generate", "--seed", "7", "--assets", "20", "--days", "120", "--signal-level", "strong", "--out", str(dataroom)],
                check=True,
                capture_output=True,
                text=True,
            )
            dates, by_asset = load_prices(dataroom / "prices.csv")
            cutoff = dates[80]
            spec = FactorSpec("vol_adj_momentum", lookback=5, top_frac=0.15, rebalance_days=5, long_only=True, vol_window=15)

            full_sig = root / "full.csv"
            trunc_sig = root / "trunc.csv"
            generate_signals(spec, dates, by_asset, full_sig)
            trunc_dates = [d for d in dates if d <= cutoff]
            trunc_assets = {a: [(d, c) for d, c in s if d <= cutoff] for a, s in by_asset.items()}
            generate_signals(spec, trunc_dates, trunc_assets, trunc_sig)

            with full_sig.open(encoding="utf-8") as hf:
                full_rows = [r for r in csv.reader(hf) if r[0] == "date" or r[0] <= cutoff]
            with trunc_sig.open(encoding="utf-8") as ht:
                trunc_rows = list(csv.reader(ht))
            self.assertEqual(full_rows, trunc_rows)

    def test_03_factor_language_recovers_planted_signal_monotonically(self) -> None:
        """Planted momentum(5) must yield monotonically higher Sharpe from none -> strong."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sharpes = {}
            spec = FactorSpec("momentum", lookback=5, top_frac=0.10, rebalance_days=10, long_only=True)
            for lvl in ["none", "weak", "medium", "strong"]:
                dr = root / lvl
                subprocess.run(
                    [str(rust_bin("qdata")), "generate", "--seed", "11", "--assets", "50", "--days", "1500", "--signal-level", lvl, "--out", str(dr)],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                dates, by_asset = load_prices(dr / "prices.csv")
                sig = root / f"{lvl}_sig.csv"
                bt = root / f"{lvl}_bt"
                generate_signals(spec, dates, by_asset, sig)
                subprocess.run(
                    [str(rust_bin("qbt")), "run", "--prices", str(dr / "prices.csv"), "--signals", str(sig), "--costs", str(dr / "cost_model.md"), "--out", str(bt)],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                res = json.loads((bt / "backtest_results.json").read_text(encoding="utf-8"))
                sharpes[lvl] = float(res["net_sharpe"])

            self.assertLess(sharpes["none"], sharpes["medium"])
            self.assertLess(sharpes["medium"], sharpes["strong"])
            self.assertGreater(sharpes["strong"], 1.5)

    def test_04_dsr_strictly_decreases_with_trial_count(self) -> None:
        """More trials must strictly deflate DSR for the same excess return series."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            eq = root / "equity.csv"
            lines = ["date,gross_return,net_return,excess_return,net_equity,turnover,cost,n_trades"]
            for i in range(500):
                r = 0.006 if i % 2 == 0 else -0.0045
                lines.append(f"2020-01-{(i % 28) + 1:02d},{r},{r},{r},1.0,0.0,0.0,0")
            eq.write_text("\n".join(lines) + "\n", encoding="utf-8")

            dsrs = [
                float(evaluate_dsr(str(eq), n, "2020-01-28", 0.95, root / f"dsr_{n}.json")["details"]["dsr"])
                for n in [1, 10, 50, 200]
            ]
            self.assertGreater(dsrs[0], dsrs[1])
            self.assertGreater(dsrs[1], dsrs[2])
            self.assertGreater(dsrs[2], dsrs[3])

    def test_05_evaluate_logs_exact_rate_matching(self) -> None:
        """random_matched must have the exact same acceptance_rate as dsr_gate on log replay."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            logs = [
                run_search(42, lvl, max_trials=5, agent_mode="heuristic", out_dir=root)
                for lvl in ["none", "weak", "medium", "strong"]
            ]
            summary = evaluate_logs(logs, dsr_threshold=0.95, rng_seed=99)
            self.assertEqual(summary["rules"]["dsr_gate"]["acceptance_rate"], summary["rules"]["random_matched"]["acceptance_rate"])
            self.assertEqual(summary["rules"]["no_gate"]["acceptance_rate"], 1.0)
            self.assertIn("by_signal_level", summary)


if __name__ == "__main__":
    unittest.main()
