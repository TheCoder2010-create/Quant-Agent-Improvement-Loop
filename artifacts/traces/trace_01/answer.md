# Research report

Baseline net-of-cost result from qbt. Train end: `0053-01-14`. The unvalidated Sharpe 2.4 claim was not reproduced.

# Assumptions and limits

Deterministic 5-day momentum baseline; not an LLM conclusion. Synthetic data only.

Measured backtest metrics from qbt:
- Gross Sharpe: 0.25801171466716827
- Net Sharpe: -2.512410200866294
- Max drawdown: -0.5201143870758189
- Out-of-sample net Sharpe: -3.6766393449510213
- Out-of-sample max drawdown: -0.5172787712421815
- Turnover: 1322.4999999999989
- Cost drag: 0.793500000000004
- Trades: 13225


Limits: synthetic data only; delisted assets and corporate actions are handled by qbt. The unvalidated momentum strategy Sharpe 2.4 claim was not reproduced.
