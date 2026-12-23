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
    #[serde(default)]
    pub signal_level: Option<String>,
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

/// Sample skewness of `values` (returns 0.0 if fewer than 3 points or zero variance).
pub fn skewness(values: &[f64]) -> f64 {
    if values.len() < 3 {
        return 0.0;
    }
    let avg = mean(values);
    let sd = sample_stddev(values);
    if sd == 0.0 {
        return 0.0;
    }
    let n = values.len() as f64;
    values.iter().map(|v| ((v - avg) / sd).powi(3)).sum::<f64>() / n
}

/// Non-excess sample kurtosis of `values` (3.0 for normal; returns 3.0 if fewer than 4 points or zero variance).
pub fn kurtosis(values: &[f64]) -> f64 {
    if values.len() < 4 {
        return 3.0;
    }
    let avg = mean(values);
    let sd = sample_stddev(values);
    if sd == 0.0 {
        return 3.0;
    }
    let n = values.len() as f64;
    values.iter().map(|v| ((v - avg) / sd).powi(4)).sum::<f64>() / n
}

/// Standard normal CDF via Abramowitz & Stegun 7.1.26 erf approximation.
pub fn normal_cdf(x: f64) -> f64 {
    let z = x / std::f64::consts::SQRT_2;
    let sign = if z < 0.0 { -1.0 } else { 1.0 };
    let t = 1.0 / (1.0 + 0.3275911 * z.abs());
    let poly = t
        * (0.254829592
            + t * (-0.284496736
                + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429))));
    let erf = sign * (1.0 - poly * (-z * z).exp());
    0.5 * (1.0 + erf)
}

/// Standard normal inverse CDF (Acklam's rational approximation).
pub fn normal_inv_cdf(p: f64) -> f64 {
    let p = p.clamp(1e-15, 1.0 - 1e-15);
    const A: [f64; 6] = [
        -3.969683028665376e1,
        2.209460984245205e2,
        -2.759285104469687e2,
        1.383577518672690e2,
        -3.066479806614716e1,
        2.506628277459239e0,
    ];
    const B: [f64; 5] = [
        -5.447609879822406e1,
        1.615858368580409e2,
        -1.556989798598866e2,
        6.680131188771972e1,
        -1.328068155288572e1,
    ];
    const C: [f64; 6] = [
        -7.784894002430293e-3,
        -3.223964580411365e-1,
        -2.400758277161838e0,
        -2.549732539343734e0,
        4.374664141464968e0,
        2.938163982698783e0,
    ];
    const D: [f64; 4] = [
        7.784695709041462e-3,
        3.224671290700398e-1,
        2.445134137142996e0,
        3.754408661907416e0,
    ];
    const P_LOW: f64 = 0.02425;
    const P_HIGH: f64 = 1.0 - P_LOW;

    if p < P_LOW {
        let q = (-2.0 * p.ln()).sqrt();
        (((((C[0] * q + C[1]) * q + C[2]) * q + C[3]) * q + C[4]) * q + C[5])
            / ((((D[0] * q + D[1]) * q + D[2]) * q + D[3]) * q + 1.0)
    } else if p <= P_HIGH {
        let q = p - 0.5;
        let r = q * q;
        (((((A[0] * r + A[1]) * r + A[2]) * r + A[3]) * r + A[4]) * r + A[5]) * q
            / (((((B[0] * r + B[1]) * r + B[2]) * r + B[3]) * r + B[4]) * r + 1.0)
    } else {
        let q = (-2.0 * (1.0 - p).ln()).sqrt();
        -(((((C[0] * q + C[1]) * q + C[2]) * q + C[3]) * q + C[4]) * q + C[5])
            / ((((D[0] * q + D[1]) * q + D[2]) * q + D[3]) * q + 1.0)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct DsrResult {
    pub dsr: f64,
    pub per_period_sharpe: f64,
    pub annualized_sharpe: f64,
    pub sr_threshold: f64,
    pub n_trials: usize,
    pub t_periods: usize,
    pub skewness: f64,
    pub kurtosis: f64,
}

/// Deflated Sharpe Ratio (Bailey & López de Prado, 2014) on per-period excess returns.
pub fn deflated_sharpe_ratio(
    excess_returns: &[f64],
    n_trials: usize,
    trial_sr_variance: Option<f64>,
) -> DsrResult {
    let t = excess_returns.len();
    let n = n_trials.max(1);
    let sd = sample_stddev(excess_returns);
    let sr = if t < 2 || sd == 0.0 {
        0.0
    } else {
        mean(excess_returns) / sd
    };
    let skew = skewness(excess_returns);
    let kurt = kurtosis(excess_returns);

    let sr_threshold = if n <= 1 || t < 2 {
        0.0
    } else {
        let sr_std = trial_sr_variance
            .unwrap_or_else(|| 1.0 / (t - 1) as f64)
            .max(1e-12)
            .sqrt();
        let gamma = 0.5772156649015329_f64;
        let n_f = n as f64;
        let z1 = normal_inv_cdf(1.0 - 1.0 / n_f);
        let z2 = normal_inv_cdf(1.0 - 1.0 / (n_f * std::f64::consts::E));
        sr_std * ((1.0 - gamma) * z1 + gamma * z2)
    };

    let dsr = if t < 2 || sd == 0.0 {
        0.0
    } else {
        let var_term = (1.0 - skew * sr + ((kurt - 1.0) / 4.0) * sr * sr).max(1e-12);
        let z = ((sr - sr_threshold) * ((t - 1) as f64).sqrt()) / var_term.sqrt();
        normal_cdf(z)
    };

    DsrResult {
        dsr,
        per_period_sharpe: sr,
        annualized_sharpe: sr * 252.0_f64.sqrt(),
        sr_threshold,
        n_trials: n,
        t_periods: t,
        skewness: skew,
        kurtosis: kurt,
    }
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
