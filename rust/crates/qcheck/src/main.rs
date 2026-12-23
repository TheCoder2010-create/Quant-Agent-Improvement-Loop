use anyhow::{Context, Result};
use clap::{Parser, Subcommand};
use qcore::{deflated_sharpe_ratio, sharpe_ratio};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

#[derive(Parser)]
#[command(name = "qcheck")]
struct Cli { #[command(subcommand)] command: CommandLine }

#[derive(Subcommand)]
enum CommandLine {
    RecomputeMetrics { #[arg(long)] equity: PathBuf, #[arg(long)] results: PathBuf, #[arg(long)] tolerance: f64, #[arg(long)] output: PathBuf },
    CheckLookahead { #[arg(long)] strategy: PathBuf, #[arg(long)] prices: PathBuf, #[arg(long)] n_cuts: usize, #[arg(long)] output: PathBuf },
    CheckSplitIntegrity { #[arg(long)] results: PathBuf, #[arg(long)] output: PathBuf },
    CheckMultipleTesting { #[arg(long)] scan: PathBuf, #[arg(long)] output: PathBuf },
    CheckDsr {
        #[arg(long)] equity: PathBuf,
        #[arg(long)] n_trials: usize,
        #[arg(long, default_value_t = 0.95)] threshold: f64,
        #[arg(long)] trial_sr_variance: Option<f64>,
        #[arg(long)] train_end: Option<String>,
        #[arg(long)] output: PathBuf,
    },
    CheckEvidenceCoverage { #[arg(long)] claims_json: PathBuf, #[arg(long)] dataset_root: PathBuf, #[arg(long)] output: PathBuf },
    ValidateOutputContract { #[arg(long)] outputs: PathBuf, #[arg(long)] dataset_root: PathBuf, #[arg(long)] output: PathBuf },
}

fn main() -> Result<()> {
    let cli = Cli::parse();
    let (output, attempt) = match cli.command {
        CommandLine::RecomputeMetrics { equity, results, tolerance, output } => (output, recompute_metrics(&equity, &results, tolerance)),
        CommandLine::CheckLookahead { strategy, prices, n_cuts, output } => (output, check_lookahead(&strategy, &prices, n_cuts)),
        CommandLine::CheckSplitIntegrity { results, output } => (output, check_split_integrity(&results)),
        CommandLine::CheckMultipleTesting { scan, output } => (output, check_multiple_testing(&scan)),
        CommandLine::CheckDsr { equity, n_trials, threshold, trial_sr_variance, train_end, output } => (
            output,
            check_dsr(&equity, n_trials, threshold, trial_sr_variance, train_end.as_deref()),
        ),
        CommandLine::CheckEvidenceCoverage { claims_json, dataset_root, output } => (output, check_evidence_coverage(&claims_json, &dataset_root)),
        CommandLine::ValidateOutputContract { outputs, dataset_root, output } => (output, validate_output_contract(&outputs, &dataset_root)),
    };
    let result = match attempt { Ok(value) => value, Err(error) => result(false, vec![error.to_string()], json!({})) };
    write_result(&output, &result)
}

fn write_result(path: &Path, result: &Value) -> Result<()> {
    if let Some(parent) = path.parent() { fs::create_dir_all(parent)?; }
    fs::write(path, serde_json::to_string_pretty(result)? + "\n")?;
    println!("{}", serde_json::to_string_pretty(result)?);
    Ok(())
}

fn result(passed: bool, issues: Vec<String>, details: Value) -> Value { json!({"passed": passed, "issues": issues, "details": details}) }

#[derive(Debug, serde::Deserialize)]
struct Equity {
    date: Option<String>,
    gross_return: f64,
    net_return: f64,
    excess_return: Option<f64>,
    net_equity: f64,
    turnover: f64,
    cost: f64,
    n_trades: Option<usize>,
}

fn recompute_metrics(equity_path: &Path, results_path: &Path, tolerance: f64) -> Result<Value> {
    let mut reader = csv::Reader::from_path(equity_path)?;
    let rows: Vec<Equity> = reader.deserialize().collect::<std::result::Result<_, _>>()?;
    let expected: Value = serde_json::from_str(&fs::read_to_string(results_path)?)?;
    let gross: Vec<f64> = rows.iter().map(|r| r.gross_return).collect();
    let net: Vec<f64> = rows.iter().map(|r| r.net_return).collect();
    let curve: Vec<f64> = std::iter::once(1.0).chain(rows.iter().map(|r| r.net_equity)).collect();
    let actual = json!({"gross_sharpe": sharpe_ratio(&gross, 252.0), "net_sharpe": sharpe_ratio(&net, 252.0), "max_drawdown": qcore::max_drawdown(&curve), "turnover": rows.iter().map(|r| r.turnover).sum::<f64>()});
    let mut issues = Vec::new();
    for key in ["gross_sharpe", "net_sharpe", "max_drawdown", "turnover"] {
        let expected_value = expected.get(key).and_then(Value::as_f64);
        let actual_value = actual.get(key).and_then(Value::as_f64).unwrap_or(0.0);
        if expected_value.is_none() || (expected_value.unwrap() - actual_value).abs() > tolerance { issues.push(format!("{key} mismatch")); }
    }
    Ok(result(issues.is_empty(), issues, json!({"recomputed": actual, "tolerance": tolerance})))
}

fn check_lookahead(strategy: &Path, prices: &Path, n_cuts: usize) -> Result<Value> {
    let source = fs::read_to_string(prices)?;
    let lines: Vec<&str> = source.lines().collect();
    anyhow::ensure!(lines.len() > 2, "prices input has too few rows");
    let dates: Vec<String> = lines.iter().skip(1).filter_map(|line| line.split(',').next()).map(str::to_string).collect::<BTreeSet<_>>().into_iter().collect();
    let root = std::env::temp_dir().join(format!("qcheck-lookahead-{}", std::process::id()));
    fs::create_dir_all(&root)?;
    let full_output = root.join("full_signals.csv");
    run_strategy(strategy, prices, &full_output)?;
    let full = read_signals(&full_output)?;
    let cuts = n_cuts.max(1).min(dates.len());
    let mut issues = Vec::new();
    for i in 0..cuts {
        let cut_date = &dates[((dates.len() - 1) * (i + 1) / cuts).min(dates.len() - 1)];
        let truncated = root.join(format!("prices_{i}.csv"));
        let output = root.join(format!("signals_{i}.csv"));
        let kept = lines.iter().skip(1).filter(|line| line.split(',').next().is_some_and(|date| date <= cut_date)).copied().collect::<Vec<_>>();
        fs::write(&truncated, std::iter::once(lines[0]).chain(kept).collect::<Vec<_>>().join("\n") + "\n")?;
        run_strategy(strategy, &truncated, &output)?;
        let cut = read_signals(&output)?;
        for (key, weight) in cut { if full.get(&key).copied() != Some(weight) { issues.push(format!("signal changed before cut {i}: {key:?}")); } }
    }
    let _ = fs::remove_dir_all(root);
    Ok(result(issues.is_empty(), issues, json!({"cuts": cuts})))
}

fn run_strategy(strategy: &Path, prices: &Path, output: &Path) -> Result<()> {
    let status = Command::new("python").arg(strategy).arg("--prices").arg(prices).arg("--output").arg(output).status()?;
    anyhow::ensure!(status.success(), "strategy.py failed");
    Ok(())
}

fn read_signals(path: &Path) -> Result<BTreeMap<(String, String), f64>> {
    let mut reader = csv::Reader::from_path(path)?;
    let mut result = BTreeMap::new();
    for row in reader.records() { let row = row?; result.insert((row[0].to_string(), row[1].to_string()), row[2].parse()?); }
    Ok(result)
}

fn check_split_integrity(path: &Path) -> Result<Value> {
    let value: Value = serde_json::from_str(&fs::read_to_string(path)?)?;
    let mut issues = Vec::new();
    if value.get("out_of_sample").is_none() { issues.push("out_of_sample metrics are missing".to_string()); }
    let train = value.get("train_window").and_then(window);
    let test = value.get("test_window").and_then(window);
    match (train, test) { (Some((_, train_end)), Some((test_start, _))) if train_end < test_start => {}, (Some(_), Some(_)) => issues.push("train and test windows overlap".to_string()), _ => issues.push("train_window and test_window are required".to_string()) }
    Ok(result(issues.is_empty(), issues, json!({"checked": ["train_window", "test_window", "out_of_sample"]})))
}

fn window(value: &Value) -> Option<(String, String)> { Some((value.get("start")?.as_str()?.to_string(), value.get("end")?.as_str()?.to_string())) }

fn check_multiple_testing(path: &Path) -> Result<Value> {
    let value: Value = serde_json::from_str(&fs::read_to_string(path)?)?;
    let text = value.to_string().to_ascii_lowercase();
    let count = ["n_tests", "n_assets", "n_parameters", "assets_tested", "parameters_tested"].iter().filter_map(|key| value.get(*key).and_then(Value::as_u64)).max().unwrap_or(0);
    let tested_many = count > 1 || text.contains("best of") || text.contains("best-of");
    let correction = text.contains("bonferroni") || text.contains("benjamini-hochberg") || text.contains("benjamini hochberg");
    let mut issues = Vec::new();
    if tested_many && !correction { issues.push("multiple tests require Bonferroni or Benjamini-Hochberg correction".to_string()); }
    if text.contains("best of") || text.contains("best-of") { issues.push("best-of-N claim detected".to_string()); }
    Ok(result(issues.is_empty(), issues, json!({"tested_count": count, "correction_detected": correction})))
}

fn check_dsr(
    equity_path: &Path,
    n_trials: usize,
    threshold: f64,
    trial_sr_variance: Option<f64>,
    train_end: Option<&str>,
) -> Result<Value> {
    let mut reader = csv::Reader::from_path(equity_path)?;
    let rows: Vec<Equity> = reader.deserialize().collect::<std::result::Result<_, _>>()?;
    let excess: Vec<f64> = rows
        .iter()
        .filter(|row| match (train_end, row.date.as_deref()) {
            (Some(end), Some(date)) => date <= end,
            _ => true,
        })
        .map(|row| row.excess_return.unwrap_or(row.net_return))
        .collect();
    anyhow::ensure!(excess.len() >= 2, "need at least 2 return periods for DSR");
    let dsr = deflated_sharpe_ratio(&excess, n_trials, trial_sr_variance);
    let passed = dsr.dsr >= threshold;
    let mut issues = Vec::new();
    if !passed {
        issues.push(format!(
            "DSR {:.4} below threshold {:.4} after {} trials",
            dsr.dsr, threshold, dsr.n_trials
        ));
    }
    Ok(result(
        passed,
        issues,
        json!({
            "dsr": dsr.dsr,
            "threshold": threshold,
            "n_trials": dsr.n_trials,
            "t_periods": dsr.t_periods,
            "per_period_sharpe": dsr.per_period_sharpe,
            "annualized_sharpe": dsr.annualized_sharpe,
            "sr_threshold": dsr.sr_threshold,
            "skewness": dsr.skewness,
            "kurtosis": dsr.kurtosis
        }),
    ))
}

fn check_evidence_coverage(claims_path: &Path, root: &Path) -> Result<Value> {
    let claims: Vec<Value> = serde_json::from_str(&fs::read_to_string(claims_path)?)?;
    let mut issues = Vec::new();
    for (i, claim) in claims.iter().enumerate() {
        let sources = claim.get("citations").or_else(|| claim.get("sources")).and_then(Value::as_array);
        match sources { Some(items) if !items.is_empty() => for source in items { let relative = source.as_str().unwrap_or("").trim_start_matches("data/"); if !root.join(relative).exists() { issues.push(format!("claim {i} cites missing file {relative}")); } }, _ => issues.push(format!("claim {i} has no citations")), }
    }
    Ok(result(issues.is_empty(), issues, json!({"claims": claims.len()})))
}

fn validate_output_contract(outputs: &Path, dataset_root: &Path) -> Result<Value> {
    let required = ["research_report.md", "strategy.py", "signals.csv", "backtest_results.json", "equity_curve.csv", "assumptions_and_limits.md", "citations.json", "evidence_table.csv"];
    let mut issues = Vec::new();
    for file in required { let path = outputs.join(file); if !path.exists() || fs::metadata(&path)?.len() == 0 { issues.push(format!("missing or empty required artifact: {file}")); } }
    for file in ["backtest_results.json", "citations.json"] { let path = outputs.join(file); if path.exists() && serde_json::from_str::<Value>(&fs::read_to_string(path)?).is_err() { issues.push(format!("invalid JSON: {file}")); } }
    let evidence = outputs.join("evidence_table.csv");
    if evidence.exists() { let mut reader = csv::Reader::from_path(evidence)?; let headers = reader.headers()?.iter().collect::<Vec<_>>(); for field in ["claim_id", "claim", "sources"] { if !headers.contains(&field) { issues.push(format!("evidence_table.csv missing column {field}")); } } }
    let _ = dataset_root;
    Ok(result(issues.is_empty(), issues, json!({"required_files": required})))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};
    fn root() -> PathBuf { std::env::temp_dir().join(format!("qcheck-test-{}", SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos())) }
    #[test] fn metrics_good_and_bad() -> Result<()> { let root=root(); fs::create_dir_all(&root)?; fs::write(root.join("e.csv"), "gross_return,net_return,net_equity,turnover,cost,n_trades\n0.1,0.099,1.099,1,0.001,1\n")?; let actual=sharpe_ratio(&[0.1],252.0); fs::write(root.join("good.json"), format!("{{\"gross_sharpe\":{actual},\"net_sharpe\":0,\"max_drawdown\":0,\"turnover\":1}}"))?; fs::write(root.join("bad.json"), "{\"gross_sharpe\":99,\"net_sharpe\":99,\"max_drawdown\":99,\"turnover\":99}")?; assert!(recompute_metrics(&root.join("e.csv"),&root.join("good.json"),0.02)?["passed"].as_bool().unwrap()); assert!(!recompute_metrics(&root.join("e.csv"),&root.join("bad.json"),0.02)?["passed"].as_bool().unwrap()); Ok(()) }
    #[test] fn split_integrity_good_and_bad() -> Result<()> { let root=root(); fs::create_dir_all(&root)?; fs::write(root.join("good.json"), "{\"train_window\":{\"start\":\"2020-01-01\",\"end\":\"2020-01-10\"},\"test_window\":{\"start\":\"2020-01-11\",\"end\":\"2020-01-20\"},\"out_of_sample\":{}}")?; fs::write(root.join("bad.json"), "{\"train_window\":{\"start\":\"2020-01-01\",\"end\":\"2020-01-15\"},\"test_window\":{\"start\":\"2020-01-10\",\"end\":\"2020-01-20\"}}")?; assert!(check_split_integrity(&root.join("good.json"))?["passed"].as_bool().unwrap()); assert!(!check_split_integrity(&root.join("bad.json"))?["passed"].as_bool().unwrap()); Ok(()) }
    #[test] fn multiple_testing_good_and_bad() -> Result<()> { let root=root(); fs::create_dir_all(&root)?; fs::write(root.join("good.json"), "{\"n_tests\":50,\"correction\":\"Bonferroni\"}")?; fs::write(root.join("bad.json"), "{\"n_tests\":50,\"claim\":\"best of 50\"}")?; assert!(check_multiple_testing(&root.join("good.json"))?["passed"].as_bool().unwrap()); assert!(!check_multiple_testing(&root.join("bad.json"))?["passed"].as_bool().unwrap()); Ok(()) }
    #[test]
    fn dsr_gate_rejects_noise_and_accepts_strong_signal() -> Result<()> {
        let root = root();
        fs::create_dir_all(&root)?;
        let mut csv_noise = String::from("date,gross_return,net_return,excess_return,net_equity,turnover,cost,n_trades\n");
        let mut csv_strong = String::from("date,gross_return,net_return,excess_return,net_equity,turnover,cost,n_trades\n");
        for i in 0..500 {
            let r_noise = if i % 2 == 0 { 0.005 } else { -0.0049 };
            let r_strong = if i % 2 == 0 { 0.008 } else { -0.003 };
            csv_noise.push_str(&format!("2020-01-{:02},{r_noise},{r_noise},{r_noise},1.0,0.0,0.0,0\n", (i % 28) + 1));
            csv_strong.push_str(&format!("2020-01-{:02},{r_strong},{r_strong},{r_strong},1.0,0.0,0.0,0\n", (i % 28) + 1));
        }
        fs::write(root.join("noise.csv"), csv_noise)?;
        fs::write(root.join("strong.csv"), csv_strong)?;
        let res_noise = check_dsr(&root.join("noise.csv"), 50, 0.95, None, None)?;
        let res_strong = check_dsr(&root.join("strong.csv"), 50, 0.95, None, None)?;
        assert!(!res_noise["passed"].as_bool().unwrap());
        assert!(res_strong["passed"].as_bool().unwrap());
        Ok(())
    }
}
