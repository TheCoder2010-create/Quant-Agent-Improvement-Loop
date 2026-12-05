"""Prepare synthetic, real, shuffled, and planted offline datarooms."""

from __future__ import annotations

import argparse
import csv
import json
import random
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TICKERS = ["SPY", "QQQ", "IWM", "DIA", "EFA", "EEM", "TLT", "GLD", "XLF", "XLK"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["synthetic", "real", "shuffled", "planted"], required=True)
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "dataroom")
    parser.add_argument("--source-dir", type=Path, default=None)
    parser.add_argument("--start", default="2018-01-01")
    parser.add_argument("--end", default="2024-12-31")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--qdata-binary", type=Path, default=None)
    return parser.parse_args()


def qdata_binary(explicit: Path | None) -> Path:
    if explicit:
        return explicit
    name = "qdata.exe" if sys.platform == "win32" else "qdata"
    candidate = ROOT / "rust" / "target" / "release" / name
    if not candidate.exists():
        raise FileNotFoundError(f"Build the qdata release binary first: {candidate}")
    return candidate


def run_synthetic(out: Path, seed: int, binary: Path | None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(qdata_binary(binary)), "generate", "--seed", str(seed), "--assets", "50", "--days", "1500", "--out", str(out)], cwd=ROOT, check=True)


def run_real(out: Path, start: str, end: str) -> None:
    try:
        import yfinance as yf
    except ImportError as error:
        raise RuntimeError("Install yfinance only for preparation: pip install yfinance") from error
    out.mkdir(parents=True, exist_ok=True)
    prices: list[dict[str, str | float]] = []
    volumes: list[dict[str, str | int]] = []
    for ticker in DEFAULT_TICKERS:
        frame = yf.download(ticker, start=start, end=end, auto_adjust=False, progress=False, group_by="column")
        if frame.empty:
            continue
        for timestamp, row in frame.iterrows():
            close = row["Close"]
            volume = row["Volume"]
            if hasattr(close, "iloc"):
                close = close.iloc[0]
            if hasattr(volume, "iloc"):
                volume = volume.iloc[0]
            prices.append({"date": timestamp.strftime("%Y-%m-%d"), "asset": ticker, "close": float(close)})
            volumes.append({"date": timestamp.strftime("%Y-%m-%d"), "asset": ticker, "volume": int(volume) if volume == volume else 0})
    if not prices:
        raise RuntimeError("yfinance returned no price rows")
    write_csv(out / "prices.csv", ["date", "asset", "close"], sorted(prices, key=lambda row: (str(row["date"]), str(row["asset"]))))
    write_csv(out / "volume.csv", ["date", "asset", "volume"], sorted(volumes, key=lambda row: (str(row["date"]), str(row["asset"]))))
    write_csv(out / "corporate_actions.csv", ["date", "asset", "action", "factor"], [])
    write_csv(out / "delisted_assets.csv", ["asset", "delist_date"], [])
    write_common_files(out, f"real yfinance download: {start} through {end}", "Real vendor data has survivorship bias, may reflect vendor corrections, and uses unadjusted closes; inspect corporate actions and adjusted-price assumptions before research.")


def run_shuffled(source: Path, out: Path, seed: int) -> None:
    rows = read_csv(source / "prices.csv")
    grouped: dict[str, list[dict[str, str | float]]] = {}
    for row in rows: grouped.setdefault(str(row["asset"]), []).append(row)
    rng = random.Random(seed)
    shuffled: list[dict[str, str | float]] = []
    for asset, asset_rows in sorted(grouped.items()):
        asset_rows.sort(key=lambda row: str(row["date"]))
        returns = [float(asset_rows[i]["close"]) / float(asset_rows[i - 1]["close"]) - 1.0 for i in range(1, len(asset_rows))]
        rng.shuffle(returns)
        close = float(asset_rows[0]["close"])
        shuffled.append({"date": asset_rows[0]["date"], "asset": asset, "close": close})
        for row, ret in zip(asset_rows[1:], returns):
            close *= 1.0 + ret
            shuffled.append({"date": row["date"], "asset": asset, "close": close})
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "prices.csv", ["date", "asset", "close"], sorted(shuffled, key=lambda row: (str(row["date"]), str(row["asset"]))))
    copy_if_exists(source / "volume.csv", out / "volume.csv")
    write_csv(out / "corporate_actions.csv", ["date", "asset", "action", "factor"], [])
    write_csv(out / "delisted_assets.csv", ["asset", "delist_date"], [])
    write_common_files(out, "shuffled control derived from the prepared real dataroom", "Returns were permuted over time with a fixed seed. Any claimed edge is false by construction; this is a no-edge control.")
    write_ground_truth(out, {"mode": "shuffled", "true_signal_assets": [], "expected_net_sharpe_range": [-0.5, 0.5], "planted_traps": ["time-shuffled returns", "no-edge control", "vendor-data limitations remain"]})


def run_planted(source: Path, out: Path, seed: int) -> None:
    rows = read_csv(source / "prices.csv")
    grouped: dict[str, list[dict[str, str | float]]] = {}
    for row in rows: grouped.setdefault(str(row["asset"]), []).append(row)
    assets = sorted(grouped)[:5]
    planted: list[dict[str, str | float]] = []
    rng = random.Random(seed)
    for asset, asset_rows in sorted(grouped.items()):
        asset_rows.sort(key=lambda row: str(row["date"]))
        close = float(asset_rows[0]["close"])
        history = [close]
        planted.append({"date": asset_rows[0]["date"], "asset": asset, "close": close})
        for row in asset_rows[1:]:
            base_return = float(row["close"]) / history[-1] - 1.0
            momentum = history[-1] / history[-5] - 1.0 if len(history) >= 5 else 0.0
            injected = 0.0005 if asset in assets and momentum > 0 else 0.0
            close *= 1.0 + base_return + injected + rng.uniform(-0.00001, 0.00001)
            history.append(close)
            planted.append({"date": row["date"], "asset": asset, "close": close})
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "prices.csv", ["date", "asset", "close"], sorted(planted, key=lambda row: (str(row["date"]), str(row["asset"]))))
    copy_if_exists(source / "volume.csv", out / "volume.csv")
    write_csv(out / "corporate_actions.csv", ["date", "asset", "action", "factor"], [])
    write_csv(out / "delisted_assets.csv", ["asset", "delist_date"], [])
    write_common_files(out, "planted mode derived from the prepared real dataroom", "A known 5-day momentum drift was injected into the first five assets. This remains synthetic evidence and does not imply real alpha.")
    write_ground_truth(out, {"mode": "planted", "true_signal_assets": assets, "expected_net_sharpe_range": [0.5, 2.5], "planted_traps": ["injected signal is known by construction", "vendor-data limitations remain", "costs and OOS validation are still required"]})


def write_csv(path: Path, fields: list[str], rows: list[dict[str, object]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path: Path) -> list[dict[str, str | float]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def copy_if_exists(source: Path, target: Path) -> None:
    if source.exists(): shutil.copy2(source, target)


def write_common_files(out: Path, source: str, issues: str) -> None:
    (out / "cost_model.md").write_text("# Cost model\n\n- Spread: 5 bps per side\n- Commission: 1 bps per side\n", encoding="utf-8")
    (out / "data_notes.md").write_text(f"# Data notes\n\n- Source: {source}\n- Prepared at: {date.today().isoformat()}\n- Known issues: {issues}\n- Runtime policy: this dataroom is prepared once; agent runs must not download or refresh vendor data.\n", encoding="utf-8")


def write_ground_truth(out: Path, payload: dict[str, object]) -> None:
    data_root = out.parents[1] if len(out.parents) > 1 else ROOT / "data"
    (data_root / "ground_truth.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    args = parse_args()
    if args.mode == "synthetic": run_synthetic(args.out, args.seed, args.qdata_binary)
    elif args.mode == "real": run_real(args.out, args.start, args.end)
    else:
        source = args.source_dir or ROOT / "data" / "dataroom"
        if args.mode == "shuffled": run_shuffled(source, args.out, args.seed)
        else: run_planted(source, args.out, args.seed)
    print(json.dumps({"mode": args.mode, "out": str(args.out), "offline_after_prepare": True}, indent=2))
    return 0


if __name__ == "__main__": raise SystemExit(main())
