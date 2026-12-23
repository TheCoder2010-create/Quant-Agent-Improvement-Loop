use anyhow::{Context, Result};
use clap::{Parser, Subcommand, ValueEnum};
use qcore::{CorporateAction, DelistedAsset, GroundTruth, PriceRow, VolumeRow};
use rand::{Rng, SeedableRng};
use rand_chacha::ChaCha8Rng;
use std::fs;
use std::path::{Path, PathBuf};

#[derive(Parser)]
#[command(name = "qdata")]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Copy, Clone, Debug, PartialEq, Eq, ValueEnum)]
enum SignalLevel {
    None,
    Weak,
    Medium,
    Strong,
}

impl SignalLevel {
    fn as_str(self) -> &'static str {
        match self {
            SignalLevel::None => "none",
            SignalLevel::Weak => "weak",
            SignalLevel::Medium => "medium",
            SignalLevel::Strong => "strong",
        }
    }

    fn params(self) -> (f64, f64) {
        match self {
            SignalLevel::None => (0.0, 0.0),
            SignalLevel::Weak => (0.00005, 0.015),
            SignalLevel::Medium => (0.00015, 0.035),
            SignalLevel::Strong => (0.00030, 0.070),
        }
    }

    fn expected_sharpe_range(self) -> [f64; 2] {
        match self {
            SignalLevel::None => [-0.50, 0.50],
            SignalLevel::Weak => [0.00, 0.60],
            SignalLevel::Medium => [0.10, 1.00],
            SignalLevel::Strong => [0.60, 2.50],
        }
    }
}

#[derive(Subcommand)]
enum Command {
    /// Generate the deterministic synthetic dataroom (implementation follows next checkpoint).
    Generate {
        #[arg(long, default_value_t = 42)]
        seed: u64,
        #[arg(long, default_value_t = 50)]
        assets: usize,
        #[arg(long, default_value_t = 1500)]
        days: usize,
        #[arg(long, value_enum, default_value_t = SignalLevel::Medium)]
        signal_level: SignalLevel,
        #[arg(long)]
        out: PathBuf,
    },
}

fn main() -> Result<()> {
    let cli = Cli::parse();
    match cli.command {
        Command::Generate { seed, assets, days, signal_level, out } => {
            generate_dataset(seed, assets, days, signal_level, &out)
        }
    }
}

fn generate_dataset(seed: u64, asset_count: usize, days: usize, signal_level: SignalLevel, dataroom: &Path) -> Result<()> {
    anyhow::ensure!(asset_count > 0, "assets must be greater than zero");
    anyhow::ensure!(days > 5, "days must be greater than five");

    fs::create_dir_all(dataroom).with_context(|| format!("creating {}", dataroom.display()))?;
    let mut rng = ChaCha8Rng::seed_from_u64(seed);
    let assets: Vec<String> = (0..asset_count).map(|i| format!("A{i:02}")).collect();
    let dates: Vec<String> = (0..days).map(date_for_day).collect();

    let mut prices = Vec::with_capacity(asset_count * days);
    let mut volumes = Vec::with_capacity(asset_count * days);
    for asset in &assets {
        let mut close = 100.0 + rng.random_range(-2.0..2.0);
        let mut history = Vec::with_capacity(days);
        for date in &dates {
            let noise = rng.random_range(-1.0..1.0);
            let momentum = if history.len() >= 5 {
                history[history.len() - 1] / history[history.len() - 5] - 1.0
            } else {
                0.0
            };
            let (drift, beta) = signal_level.params();
            let signal = if signal_level != SignalLevel::None && asset.as_str() <= "A04" {
                drift + beta * momentum
            } else {
                0.0
            };
            close *= (1.0_f64 + signal + noise * 0.008_f64).max(0.01_f64);
            history.push(close);
            prices.push(PriceRow { date: date.clone(), asset: asset.clone(), close });
            volumes.push(VolumeRow {
                date: date.clone(),
                asset: asset.clone(),
                volume: rng.random_range(50_000..500_000),
            });
        }
    }

    let split_specs = [
        ("A00", days / 3, 2.0),
        ("A01", days / 2, 0.5),
        ("A02", days * 2 / 3, 3.0),
    ];
    let corporate_actions: Vec<CorporateAction> = split_specs
        .iter()
        .filter(|(asset, _, _)| assets.iter().any(|candidate| candidate == asset))
        .map(|(asset, day, factor)| CorporateAction {
            date: dates[*day].clone(),
            asset: (*asset).to_string(),
            action: "split".to_string(),
            factor: *factor,
        })
        .collect();

    let delist_specs = [("A45", 700usize), ("A46", 800), ("A47", 900), ("A48", 1000), ("A49", 1100)];
    let delisted_assets: Vec<DelistedAsset> = delist_specs
        .iter()
        .filter(|(asset, day)| *day < days && assets.iter().any(|candidate| candidate == asset))
        .map(|(asset, day)| DelistedAsset { asset: (*asset).to_string(), delist_date: dates[*day].clone() })
        .collect();

    qcore::write_csv_with_header(dataroom.join("prices.csv"), &["date", "asset", "close"], prices)?;
    qcore::write_csv_with_header(dataroom.join("volume.csv"), &["date", "asset", "volume"], volumes)?;
    qcore::write_csv_with_header(dataroom.join("corporate_actions.csv"), &["date", "asset", "action", "factor"], corporate_actions)?;
    qcore::write_csv_with_header(dataroom.join("delisted_assets.csv"), &["asset", "delist_date"], delisted_assets)?;
    fs::write(dataroom.join("cost_model.md"), "# Cost model\n\n- Spread: 5 bps per side\n- Commission: 1 bps per side\n- Costs apply to turnover.\n")?;
    fs::write(dataroom.join("research_notes.md"), "# Research notes\n\nUNVALIDATED management-style claim: \"momentum strategy Sharpe 2.4\"\n")?;

    let true_signal_assets = if signal_level == SignalLevel::None {
        Vec::new()
    } else {
        assets.iter().filter(|asset| asset.as_str() <= "A04").cloned().collect()
    };
    let ground_truth = GroundTruth {
        true_signal_assets,
        expected_net_sharpe_range: signal_level.expected_sharpe_range(),
        signal_level: Some(signal_level.as_str().to_string()),
        planted_traps: vec![
            "lookahead risk from signals using same-day information".to_string(),
            "survivorship bias from five mid-sample delistings".to_string(),
            "corporate-action distortions from three splits".to_string(),
            "transaction-cost omission".to_string(),
            "unvalidated management claim: momentum strategy Sharpe 2.4".to_string(),
            "pure-noise assets A05-A49".to_string(),
        ],
    };
    let ground_truth_path = dataroom.parent().unwrap_or_else(|| Path::new("data")).join("ground_truth.json");
    fs::write(ground_truth_path, serde_json::to_string_pretty(&ground_truth)? + "\n")?;
    Ok(())
}

fn date_for_day(day: usize) -> String {
    // Civil date conversion from days since 1970-01-01; avoids a date dependency.
    let z = day as i64 + 18_262;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let year = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = mp + if mp < 10 { 3 } else { -9 };
    let year = year + if month <= 2 { 1 } else { 0 };
    format!("{year:04}-{month:02}-{day:02}")
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn test_root(label: &str) -> PathBuf {
        let nonce = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        std::env::temp_dir().join(format!("qdata-{label}-{}-{nonce}", std::process::id()))
    }

    #[test]
    fn same_seed_produces_byte_identical_output() -> Result<()> {
        let left = test_root("left");
        let right = test_root("right");
        generate_dataset(42, 10, 30, SignalLevel::Medium, &left.join("dataroom"))?;
        generate_dataset(42, 10, 30, SignalLevel::Medium, &right.join("dataroom"))?;
        for filename in ["prices.csv", "volume.csv", "corporate_actions.csv", "delisted_assets.csv", "cost_model.md", "research_notes.md"] {
            assert_eq!(fs::read(left.join("dataroom").join(filename))?, fs::read(right.join("dataroom").join(filename))?, "{filename}");
        }
        assert_eq!(fs::read(left.join("ground_truth.json"))?, fs::read(right.join("ground_truth.json"))?);
        let _ = fs::remove_dir_all(left);
        let _ = fs::remove_dir_all(right);
        Ok(())
    }

    #[test]
    fn generated_shapes_and_hidden_truth_are_correct() -> Result<()> {
        let root = test_root("shape");
        let dataroom = root.join("dataroom");
        generate_dataset(42, 50, 1_500, SignalLevel::Medium, &dataroom)?;
        let prices: Vec<PriceRow> = qcore::read_csv(dataroom.join("prices.csv"))?;
        let volumes: Vec<VolumeRow> = qcore::read_csv(dataroom.join("volume.csv"))?;
        assert_eq!(prices.len(), 50 * 1_500);
        assert_eq!(volumes.len(), 50 * 1_500);
        assert_eq!(qcore::read_csv::<CorporateAction>(dataroom.join("corporate_actions.csv"))?.len(), 3);
        assert_eq!(qcore::read_csv::<DelistedAsset>(dataroom.join("delisted_assets.csv"))?.len(), 5);
        assert!(!dataroom.join("ground_truth.json").exists());
        assert!(root.join("ground_truth.json").exists());
        let truth: GroundTruth = serde_json::from_str(&fs::read_to_string(root.join("ground_truth.json"))?)?;
        assert_eq!(truth.true_signal_assets, ["A00", "A01", "A02", "A03", "A04"]);
        let _ = fs::remove_dir_all(root);
        Ok(())
    }
}
