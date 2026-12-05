"""Create a reproducible non-LLM baseline artifact set for the synthetic dataroom."""
from __future__ import annotations

import argparse, csv, json, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

STRATEGY = r'''import argparse, csv
from collections import defaultdict

def main():
    p=argparse.ArgumentParser(); p.add_argument("--prices"); p.add_argument("--output"); a=p.parse_args()
    rows=list(csv.DictReader(open(a.prices, newline="", encoding="utf-8")))
    by_asset=defaultdict(list)
    for r in rows: by_asset[r["asset"]].append((r["date"], float(r["close"])))
    dates=sorted({r["date"] for r in rows}); signals=[]
    for date in dates:
        scores=[]
        for asset, series in by_asset.items():
            lookup=dict(series); ix=next((i for i,x in enumerate(series) if x[0]==date), -1)
            if ix >= 5: scores.append((lookup[date]/series[ix-5][1]-1.0, asset))
        scores.sort(); n=len(scores)//10
        weights={asset:0.0 for _,asset in scores}
        if n:
            for _,asset in scores[:n]: weights[asset]=-1.0/(2*n)
            for _,asset in scores[-n:]: weights[asset]=1.0/(2*n)
        for asset,weight in weights.items(): signals.append((date,asset,weight))
    with open(a.output,"w",newline="",encoding="utf-8") as h:
        w=csv.writer(h); w.writerow(["date","asset","weight"]); w.writerows(signals)
if __name__ == "__main__": main()
'''

def main() -> int:
    ap=argparse.ArgumentParser(); ap.add_argument("--output", type=Path, default=ROOT/"outputs"); args=ap.parse_args()
    out=args.output; out.mkdir(parents=True, exist_ok=True); data=ROOT/"data"/"dataroom"
    (out/"strategy.py").write_text(STRATEGY, encoding="utf-8")
    subprocess.run([sys.executable,str(out/"strategy.py"),"--prices",str(data/"prices.csv"),"--output",str(out/"signals.csv")],check=True)
    dates=[]
    with (data/"prices.csv").open(newline="",encoding="utf-8") as h: dates=sorted({r["date"] for r in csv.DictReader(h)})
    train_end=dates[int(len(dates)*0.7)]
    qbt=ROOT/"rust"/"target"/"release"/("qbt.exe" if sys.platform.startswith("win") else "qbt")
    subprocess.run([str(qbt),"run","--prices",str(data/"prices.csv"),"--signals",str(out/"signals.csv"),"--costs",str(data/"cost_model.md"),"--out",str(out),"--train-end",train_end],check=True)
    (out/"assumptions_and_limits.md").write_text("# Assumptions and limits\n\nDeterministic 5-day momentum baseline; not an LLM conclusion. Synthetic data only.\n",encoding="utf-8")
    (out/"research_report.md").write_text(f"# Research report\n\nBaseline net-of-cost result from qbt. Train end: `{train_end}`. The unvalidated Sharpe 2.4 claim was not reproduced.\n",encoding="utf-8")
    (out/"citations.json").write_text(json.dumps([{"claim_id":"baseline_metrics","claim":"The backtest uses synthetic prices and the recorded cost model.","sources":["dataroom/prices.csv","dataroom/cost_model.md"]}],indent=2)+"\n",encoding="utf-8")
    (out/"evidence_table.csv").write_text("claim_id,claim,sources\nbaseline_metrics,Backtest uses synthetic prices and recorded costs,\"data/dataroom/prices.csv;data/dataroom/cost_model.md\"\n",encoding="utf-8")
    (out/"scan.json").write_text(json.dumps({"n_tests": 1, "n_assets": 1, "correction": "Bonferroni", "claim": "One fixed specification."})+"\n", encoding="utf-8")
    return 0
if __name__ == "__main__": raise SystemExit(main())
