import argparse, csv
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
