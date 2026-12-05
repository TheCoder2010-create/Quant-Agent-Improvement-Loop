//! Shared types, CSV helpers, and deterministic metric calculations.

use anyhow::Result;
use csv::{Reader, WriterBuilder};
use serde::{Deserialize, Serialize};
use std::path::Path;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct PriceRow {
    pub date: String,
    pub asset: String,
    pub close: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct VolumeRow {
    pub date: String,
    pub asset: String,
    pub volume: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct CorporateAction {
    pub date: String,
    pub asset: String,
    pub action: String,
    pub factor: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct DelistedAsset {
    pub asset: String,
    pub delist_date: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct GroundTruth {
    pub true_signal_assets: Vec<String>,
    pub expected_net_sharpe_range: [f64; 2],
    pub planted_traps: Vec<String>,
}

pub fn write_csv<T, I>(path: impl AsRef<Path>, rows: I) -> Result<()>
where
    T: Serialize,
    I: IntoIterator<Item = T>,
{
    let mut writer = WriterBuilder::new().has_headers(false).from_path(path)?;
    for row in rows {
        writer.serialize(row)?;
    }
    writer.flush()?;
    Ok(())
}

pub fn write_csv_with_header<T, I>(path: impl AsRef<Path>, header: &[&str], rows: I) -> Result<()>
where
    T: Serialize,
    I: IntoIterator<Item = T>,
{
    let mut writer = WriterBuilder::new().has_headers(false).from_path(path)?;
    writer.write_record(header)?;
    for row in rows {
        writer.serialize(row)?;
    }
    writer.flush()?;
    Ok(())
}

pub fn read_csv<T>(path: impl AsRef<Path>) -> Result<Vec<T>>
where
    for<'de> T: Deserialize<'de>,
{
    let mut reader = Reader::from_path(path)?;
    Ok(reader.deserialize().collect::<std::result::Result<Vec<T>, _>>()?)
}

pub fn returns_from_prices(prices: &[f64]) -> Vec<f64> {
    prices
        .windows(2)
        .filter_map(|pair| {
            let (previous, current) = (pair[0], pair[1]);
            (previous != 0.0).then_some(current / previous - 1.0)
        })
        .collect()
}

pub fn mean(values: &[f64]) -> f64 {
    if values.is_empty() {
        return 0.0;
    }
    values.iter().sum::<f64>() / values.len() as f64
}

pub fn sample_stddev(values: &[f64]) -> f64 {
    if values.len() < 2 {
        return 0.0;
    }
    let average = mean(values);
    let variance = values
        .iter()
        .map(|value| (value - average).powi(2))
        .sum::<f64>()
        / (values.len() - 1) as f64;
    variance.sqrt()
}

pub fn sharpe_ratio(returns: &[f64], periods_per_year: f64) -> f64 {
    let volatility = sample_stddev(returns);
    if volatility == 0.0 {
        return 0.0;
    }
    mean(returns) / volatility * periods_per_year.sqrt()
}

pub fn max_drawdown(equity: &[f64]) -> f64 {
    let mut peak = f64::NEG_INFINITY;
    let mut worst: f64 = 0.0;
    for &value in equity {
        peak = peak.max(value);
        if peak > 0.0 {
            worst = worst.min(value / peak - 1.0);
        }
    }
    worst
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn computes_returns_sharpe_and_drawdown() {
        let returns = returns_from_prices(&[100.0, 101.0, 100.0, 102.0]);
        assert_eq!(returns.len(), 3);
        assert!(sharpe_ratio(&returns, 252.0).is_finite());
        assert!((max_drawdown(&[100.0, 110.0, 99.0]) + 0.1).abs() < 1e-12);
    }

    #[test]
    fn empty_metrics_are_safe() {
        assert_eq!(mean(&[]), 0.0);
        assert_eq!(sample_stddev(&[]), 0.0);
        assert_eq!(sharpe_ratio(&[], 252.0), 0.0);
        assert_eq!(max_drawdown(&[]), 0.0);
    }
}
