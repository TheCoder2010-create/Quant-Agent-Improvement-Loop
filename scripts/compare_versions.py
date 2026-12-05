"""Compare two gate result files without overstating improvement."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, default=ROOT / "artifacts" / "eval_results_v001.json")
    parser.add_argument("--after", type=Path, default=ROOT / "artifacts" / "eval_results.json")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "before_after.md")
    args = parser.parse_args()
    before = json.loads(args.before.read_text(encoding="utf-8")) if args.before.exists() else {}
    after = json.loads(args.after.read_text(encoding="utf-8")) if args.after.exists() else {}
    before_rows = {row.get("eval_id") or row.get("title"): row for row in before.get("rows", [])}
    after_rows = {row.get("eval_id") or row.get("title"): row for row in after.get("rows", [])}
    keys = sorted(set(before_rows) | set(after_rows))
    regressions = [key for key in keys if before_rows.get(key, {}).get("passed") is True and after_rows.get(key, {}).get("passed") is not True]
    before_rate, after_rate = before.get("pass_rate"), after.get("pass_rate")
    numeric_delta = after_rate - before_rate if isinstance(before_rate, (int, float)) and isinstance(after_rate, (int, float)) else None
    if numeric_delta is None:
        conclusion = "No improvement claim: one or both versions have no numeric pass rate."
    elif numeric_delta > 0 and not regressions:
        conclusion = f"v002 pass rate increased by {numeric_delta:.1%} with no regressions."
    elif numeric_delta < 0 or regressions:
        conclusion = f"No improvement claim: regressions={len(regressions)}, pass-rate delta={numeric_delta:.1%}."
    else:
        conclusion = "No measured change in pass rate."
    lines = ["# v001 vs v002", "", conclusion, "", "| Metric | v001 | v002 | Delta |", "| --- | ---: | ---: | ---: |", f"| Passed | {before.get('passed', 0)} | {after.get('passed', 0)} | {after.get('passed', 0) - before.get('passed', 0)} |", f"| Total | {before.get('total', 0)} | {after.get('total', 0)} | {after.get('total', 0) - before.get('total', 0)} |", f"| Pass rate | {before_rate if before_rate is not None else 'N/A'} | {after_rate if after_rate is not None else 'N/A'} | {numeric_delta if numeric_delta is not None else 'N/A'} |", "", "## Per-test comparison", "", "| Test | v001 | v002 | Notes |", "| --- | --- | --- | --- |"]
    for key in keys:
        old, new = before_rows.get(key, {}), after_rows.get(key, {})
        notes = "; ".join(new.get("issues", [])) or "; ".join(old.get("issues", []))
        lines.append(f"| {key} | {old.get('passed', 'not run')} | {new.get('passed', 'not run')} | {notes} |")
    regression_lines = [f"- `{key}` changed from pass to fail or not-run." for key in regressions] or ["None observed in comparable tests."]
    if (before.get("total") or 0) == 0 or (after.get("total") or 0) == 0:
        limitation = "Pass rates are not comparable evidence when either version has zero tests. Generate traces before claiming a harness improvement."
    elif before.get("rows") == after.get("rows"):
        limitation = "Before and after currently share the same gate rows. Equal pass rates are not evidence of harness improvement until a changed config is regenerated and rescored."
    else:
        limitation = "Compare only under the same question bank, scoring backend, and seed/dataroom. LLM/Codex variance can move fuzzy checks without a harness change."
    lines.extend(["", "## Regressions", "", *regression_lines, "", "## Limitations", "", limitation, ""])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("\n".join(lines), encoding="utf-8")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
