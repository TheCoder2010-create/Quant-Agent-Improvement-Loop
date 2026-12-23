use anyhow::{Context, Result};
use clap::{Parser, Subcommand};
use qcore::{sharpe_ratio, CorporateAction, DelistedAsset, PriceRow};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::fs;
use std::path::{Path, PathBuf};

#[derive(Parser)]
#[command(name = "qbt", about = "Deterministic quant backtester")]
struct Cli { #[command(subcommand)] command: Command }

#[derive(Subcommand)]
enum Command {
    Run {
        #[arg(long)] prices: PathBuf,
        #[arg(long)] signals: PathBuf,
        #[arg(long)] costs: PathBuf,
        #[arg(long)] out: PathBuf,
        #[arg(long)] train_end: Option<String>,
        #[arg(long, default_value_t = 0.0)] rf_annual: f64,
    },
}

#[derive(Debug, Clone, Deserialize)]
struct SignalRow { date: String, asset: String, weight: f64 }

#[derive(Debug, Clone, Serialize)]
struct EquityRow {
    date: String,
    gross_return: f64,
    net_return: f64,
    excess_return: f64,
    gross_equity: f64,
    net_equity: f64,
    turnover: f64,
    cost: f64,
    n_trades: usize,
}

#[derive(Debug, Clone, Serialize, Default)]
struct Metrics {
    gross_sharpe: f64,
    net_sharpe: f64,
    max_drawdown: f64,
    turnover: f64,
    cost_drag: f64,
    n_trades: usize,
}

#[derive(Debug, Clone, Serialize)]
struct BacktestResults {
    gross_sharpe: f64,
    net_sharpe: f64,
    max_drawdown: f64,
    turnover: f64,
    cost_drag: f64,
    n_trades: usize,
    spread_bps: f64,
    commission_bps: f64,
    execution_lag: String,
    in_sample: Option<Metrics>,
    out_of_sample: Option<Metrics>,
    train_window: Option<Window>,
    test_window: Option<Window>,
}

#[derive(Debug, Clone, Serialize)]
struct Window { start: String, end: String }

#[derive(Debug, Clone)]
struct CostModel { spread_bps: f64, commission_bps: f64 }

#[derive(Debug, Clone)]
struct BacktestOutput { equity: Vec<EquityRow>, results: BacktestResults }

fn main() -> Result<()> {
    let cli = Cli::parse();
    match cli.command {
        Command::Run { prices, signals, costs, out, train_end, rf_annual } => {
            let result = run_backtest(&prices, &signals, &costs, train_end.as_deref(), rf_annual)?;
            write_outputs(&out, &result)
        }
    }
}

fn run_backtest(prices_path: &Path, signals_path: &Path, costs_path: &Path, train_end: Option<&str>, rf_annual: f64) -> Result<BacktestOutput> {
    let prices: Vec<PriceRow> = qcore::read_csv(prices_path)?;
    let signals: Vec<SignalRow> = read_csv(signals_path)?;
    anyhow::ensure!(prices.len() > 1, "prices.csv must contain at least two rows");
    let dates: Vec<String> = prices.iter().map(|row| row.date.clone()).collect::<BTreeSet<_>>().into_iter().collect();
    anyhow::ensure!(dates.len() > 1, "prices.csv must contain at least two dates");
    let date_index: BTreeMap<String, usize> = dates.iter().cloned().enumerate().map(|(i, date)| (date, i)).collect();
    let assets: Vec<String> = prices.iter().map(|row| row.asset.clone()).collect::<BTreeSet<_>>().into_iter().collect();
    let parent = prices_path.parent().unwrap_or_else(|| Path::new("."));
    let actions: Vec<CorporateAction> = if parent.join("corporate_actions.csv").exists() { qcore::read_csv(parent.join("corporate_actions.csv"))? } else { Vec::new() };
    let delisted: Vec<DelistedAsset> = if parent.join("delisted_assets.csv").exists() { qcore::read_csv(parent.join("delisted_assets.csv"))? } else { Vec::new() };
    let costs = parse_cost_model(costs_path)?;
    let price_map: HashMap<(String, String), f64> = adjusted_prices(&prices, &actions, &date_index).into_iter().collect();
    let signal_map = signal_targets(&signals);
    let delist_dates: HashMap<String, String> = delisted.into_iter().map(|row| (row.asset, row.delist_date)).collect();

    let rf_daily = rf_annual / 252.0;
    let mut previous_weights: BTreeMap<String, f64> = assets.iter().map(|asset| (asset.clone(), 0.0)).collect();
    let mut gross_equity = 1.0;
    let mut net_equity = 1.0;
    let mut equity = Vec::with_capacity(dates.len() - 1);
    for index in 0..dates.len() - 1 {
        let decision_date = &dates[index];
        let return_date = &dates[index + 1];
        let mut target = signal_map.get(decision_date).cloned().unwrap_or_default();
        for asset in &assets {
            target.entry(asset.clone()).or_insert(0.0);
            if delist_dates.get(asset).is_some_and(|date| date <= return_date) { target.insert(asset.clone(), 0.0); }
        }
        let mut gross_return = 0.0;
        let mut turnover = 0.0;
        let mut n_trades = 0usize;
        let mut asset_returns: BTreeMap<String, f64> = BTreeMap::new();
        for asset in &assets {
            let old_weight = *previous_weights.get(asset).unwrap_or(&0.0);
            let new_weight = *target.get(asset).unwrap_or(&0.0);
            let change = (new_weight - old_weight).abs();
            turnover += change;
            if change > 1e-12 { n_trades += 1; }
            let is_delisted = delist_dates.get(asset).is_some_and(|date| date <= return_date);
            if !is_delisted {
                let previous = price_map.get(&(decision_date.clone(), asset.clone())).copied().unwrap_or(0.0);
                let current = price_map.get(&(return_date.clone(), asset.clone())).copied().unwrap_or(previous);
                if previous != 0.0 {
                    let asset_ret = current / previous - 1.0;
                    gross_return += new_weight * asset_ret;
                    asset_returns.insert(asset.clone(), asset_ret);
                }
            }
        }
        let cost = turnover * (costs.spread_bps + costs.commission_bps) / 10_000.0;
        let net_return = gross_return - cost;
        let excess_return = net_return - rf_daily;
        gross_equity *= 1.0 + gross_return;
        net_equity *= 1.0 + net_return;
        equity.push(EquityRow { date: return_date.clone(), gross_return, net_return, excess_return, gross_equity, net_equity, turnover, cost, n_trades });

        let denom = 1.0 + gross_return;
        let mut drifted = BTreeMap::new();
        for asset in &assets {
            let new_weight = *target.get(asset).unwrap_or(&0.0);
            let is_delisted = delist_dates.get(asset).is_some_and(|date| date <= return_date);
            if is_delisted || denom.abs() < 1e-12 {
                drifted.insert(asset.clone(), 0.0);
            } else {
                let asset_ret = *asset_returns.get(asset).unwrap_or(&0.0);
                drifted.insert(asset.clone(), new_weight * (1.0 + asset_ret) / denom);
            }
        }
        previous_weights = drifted;
    }

    let metrics = summarize(&equity);
    let (in_sample, out_of_sample) = train_end.map_or((None, None), |end| {
        (Some(summarize(&equity.iter().filter(|row| row.date.as_str() <= end).cloned().collect::<Vec<_>>())),
         Some(summarize(&equity.iter().filter(|row| row.date.as_str() > end).cloned().collect::<Vec<_>>())))
    });
    let windows = train_end.map(|end| {
        let first = dates.first().cloned().unwrap_or_default();
        let next = dates.iter().find(|date| date.as_str() > end).cloned().unwrap_or_else(|| end.to_string());
        (Some(Window { start: first, end: end.to_string() }), Some(Window { start: next, end: dates.last().cloned().unwrap_or_default() }))
    }).unwrap_or((None, None));
    let results = BacktestResults {
        gross_sharpe: metrics.gross_sharpe,
        net_sharpe: metrics.net_sharpe,
        max_drawdown: metrics.max_drawdown,
        turnover: metrics.turnover,
        cost_drag: metrics.cost_drag,
        n_trades: metrics.n_trades,
        spread_bps: costs.spread_bps,
        commission_bps: costs.commission_bps,
        execution_lag: "weights decided on date t apply to returns from date t+1".to_string(),
        in_sample,
        out_of_sample,
        train_window: windows.0,
        test_window: windows.1,
    };
    Ok(BacktestOutput { equity, results })
}

fn summarize(rows: &[EquityRow]) -> Metrics {
    let gross: Vec<f64> = rows.iter().map(|row| row.gross_return).collect();
    let excess: Vec<f64> = rows.iter().map(|row| row.excess_return).collect();
    let equity: Vec<f64> = std::iter::once(1.0).chain(rows.iter().map(|row| row.net_equity)).collect();
    Metrics { gross_sharpe: sharpe_ratio(&gross, 252.0), net_sharpe: sharpe_ratio(&excess, 252.0), max_drawdown: qcore::max_drawdown(&equity), turnover: rows.iter().map(|row| row.turnover).sum(), cost_drag: rows.iter().map(|row| row.cost).sum(), n_trades: rows.iter().map(|row| row.n_trades).sum() }
}

fn adjusted_prices(prices: &[PriceRow], actions: &[CorporateAction], date_index: &BTreeMap<String, usize>) -> Vec<((String, String), f64)> {
    let mut factors: BTreeMap<String, f64> = BTreeMap::new();
    let action_by_date: BTreeMap<(String, String), f64> = actions.iter().map(|a| ((a.date.clone(), a.asset.clone()), a.factor)).collect();
    let mut output = Vec::with_capacity(prices.len());
    for row in prices {
        let factor = factors.entry(row.asset.clone()).or_insert(1.0);
        if date_index.contains_key(&row.date) { if let Some(split) = action_by_date.get(&(row.date.clone(), row.asset.clone())) { *factor *= *split; } }
        output.push(((row.date.clone(), row.asset.clone()), row.close * *factor));
    }
    output
}

fn signal_targets(signals: &[SignalRow]) -> BTreeMap<String, BTreeMap<String, f64>> {
    let mut result = BTreeMap::new();
    for signal in signals { result.entry(signal.date.clone()).or_insert_with(BTreeMap::new).insert(signal.asset.clone(), signal.weight); }
    result
}

fn parse_cost_model(path: &Path) -> Result<CostModel> {
    let text = fs::read_to_string(path)?;
    let spread_bps = find_cost(&text, "spread").context("cost_model.md is missing spread bps")?;
    let commission_bps = find_cost(&text, "commission").context("cost_model.md is missing commission bps")?;
    Ok(CostModel { spread_bps, commission_bps })
}

fn find_cost(text: &str, label: &str) -> Option<f64> {
    text.lines().find(|line| line.to_ascii_lowercase().contains(label)).and_then(|line| {
        let mut number = String::new();
        for character in line.chars() {
            if character.is_ascii_digit() || character == '.' { number.push(character); } else if !number.is_empty() { break; }
        }
        number.parse().ok()
    })
}

fn read_csv<T>(path: &Path) -> Result<Vec<T>> where for<'de> T: Deserialize<'de> {
    let mut reader = csv::Reader::from_path(path)?;
    Ok(reader.deserialize().collect::<std::result::Result<Vec<T>, _>>()?)
}

fn write_outputs(out: &Path, result: &BacktestOutput) -> Result<()> {
    fs::create_dir_all(out)?;
    let mut writer = csv::WriterBuilder::new().has_headers(false).from_path(out.join("equity_curve.csv"))?;
    writer.write_record(["date", "gross_return", "net_return", "excess_return", "gross_equity", "net_equity", "turnover", "cost", "n_trades"])?;
    for row in &result.equity { writer.serialize(row)?; }
    writer.flush()?;
    fs::write(out.join("backtest_results.json"), serde_json::to_string_pretty(&result.results)? + "\n")?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};
    fn root() -> PathBuf { std::env::temp_dir().join(format!("qbt-test-{}", SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos())) }
    fn fixture() -> Result<(PathBuf, PathBuf, PathBuf)> {
        let root = root(); fs::create_dir_all(root.join("dataroom"))?;
        fs::write(root.join("dataroom/prices.csv"), "date,asset,close\n2020-01-01,A00,100\n2020-01-02,A00,110\n2020-01-03,A00,99\n")?;
        fs::write(root.join("signals.csv"), "date,asset,weight\n2020-01-01,A00,1\n2020-01-02,A00,0\n")?;
        fs::write(root.join("dataroom/cost_model.md"), "spread: 10 bps\ncommission: 0 bps\n")?;
        Ok((root.join("dataroom/prices.csv"), root.join("signals.csv"), root.join("dataroom/cost_model.md")))
    }
    #[test]
    fn execution_lag_and_costs_match_hand_calculation() -> Result<()> {
        let (prices, signals, costs) = fixture()?; let result = run_backtest(&prices, &signals, &costs, None, 0.0)?;
        assert_eq!(result.equity.len(), 2); assert!((result.equity[0].gross_return - 0.10).abs() < 1e-12); assert!((result.equity[0].net_return - 0.099).abs() < 1e-12); assert!(result.equity[1].gross_return.abs() < 1e-12); assert!((result.equity[1].net_return + 0.001).abs() < 1e-12); assert_eq!(result.results.n_trades, 2); Ok(())
    }
    #[test]
    fn split_adjustment_and_delisting_are_enforced() -> Result<()> {
        let (prices, signals, costs) = fixture()?; let parent = prices.parent().unwrap();
        fs::write(parent.join("corporate_actions.csv"), "date,asset,action,factor\n2020-01-02,A00,split,2\n")?;
        fs::write(parent.join("delisted_assets.csv"), "asset,delist_date\nA00,2020-01-03\n")?;
        let result = run_backtest(&prices, &signals, &costs, Some("2020-01-02"), 0.0)?;
        assert!((result.equity[0].gross_return - 1.20).abs() < 1e-12); assert!(result.equity[1].gross_return.abs() < 1e-12); assert!(result.results.in_sample.is_some()); assert!(result.results.out_of_sample.is_some()); Ok(())
    }
}
