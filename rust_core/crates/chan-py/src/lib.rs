use chan_core::common::{CFreq, KLineType, Timestamp};
use chan_core::config::ChanConfig;
use chan_core::domain::{AnalysisContext, KLineUnit};
use chan_core::ChanEngine;
use chrono::NaiveDateTime;
use pyo3::prelude::*;
use serde::{Deserialize, Serialize};

/// Input K-line row from Python JSON.
#[derive(Deserialize)]
struct KlineInput {
    time: String,
    open: f64,
    high: f64,
    low: f64,
    close: f64,
    volume: f64,
}

/// Top-level output envelope.
#[derive(Serialize)]
struct Level0Output {
    klus: Vec<serde_json::Value>,
    klcs: Vec<serde_json::Value>,
    bis: Vec<serde_json::Value>,
    segs: Vec<serde_json::Value>,
}

/// Parse a "YYYY-MM-DD HH:MM:SS" string into a Unix-millisecond timestamp.
fn parse_time(time_str: &str) -> PyResult<Timestamp> {
    NaiveDateTime::parse_from_str(time_str, "%Y-%m-%d %H:%M:%S")
        .map(|dt| dt.and_utc().timestamp_millis())
        .map_err(|e| {
            PyErr::new::<pyo3::exceptions::PyValueError, _>(format!(
                "Invalid time format '{}': {}",
                time_str, e
            ))
        })
}

fn parse_config(config_json: Option<&str>) -> Result<ChanConfig, String> {
    let mut config = match config_json {
        Some(cfg_str) if !cfg_str.trim().is_empty() => serde_json::from_str(cfg_str)
            .map_err(|e| format!("Failed to parse config JSON: {}", e))?,
        _ => ChanConfig::default(),
    };
    config
        .apply_flat_bs_types()
        .map_err(|e| format!("Invalid config: {}", e))?;
    config
        .validate()
        .map_err(|e| format!("Invalid config: {}", e))?;
    Ok(config)
}

fn validate_bar(idx: usize, bar: &KlineInput) -> Result<(), String> {
    let prices = [bar.open, bar.high, bar.low, bar.close];
    if prices.iter().any(|value| !value.is_finite()) || !bar.volume.is_finite() {
        return Err(format!(
            "Invalid K-line at idx {}: non-finite OHLCV value",
            idx
        ));
    }
    if bar.high < bar.low
        || bar.high < bar.open
        || bar.high < bar.close
        || bar.low > bar.open
        || bar.low > bar.close
    {
        return Err(format!(
            "Invalid K-line at idx {}: expected low <= open/close <= high, got O={} H={} L={} C={}",
            idx, bar.open, bar.high, bar.low, bar.close
        ));
    }
    Ok(())
}

/// Compute chanlun Level-0 results from K-line data.
///
/// * `klines_json` – JSON string: `[{"time": "2024-01-01 09:30:00", "open": 1.0, ...}, ...]`
/// * `config_json`  – optional JSON config, defaults to `ChanConfig::default()`
///
/// Returns a JSON string with keys `klus`, `klcs`, `bis`, `segs`.
#[pyfunction]
#[pyo3(signature = (klines_json, config_json=None))]
fn compute_level0(klines_json: String, config_json: Option<String>) -> PyResult<String> {
    // 1. Parse klines
    let klines: Vec<KlineInput> = serde_json::from_str(&klines_json).map_err(|e| {
        PyErr::new::<pyo3::exceptions::PyValueError, _>(format!(
            "Failed to parse klines JSON: {}",
            e
        ))
    })?;

    // 2. Build config
    let config = parse_config(config_json.as_deref())
        .map_err(|message| PyErr::new::<pyo3::exceptions::PyValueError, _>(message))?;

    // 3. Create engine
    let mut engine = ChanEngine::new(config);

    // 4. Feed bars (1-minute frequency default)
    let freq = CFreq::from_kl_type(KLineType::Min1);
    for (idx, bar) in klines.iter().enumerate() {
        validate_bar(idx, bar)
            .map_err(|message| PyErr::new::<pyo3::exceptions::PyValueError, _>(message))?;
        let time = parse_time(&bar.time)?;
        let klu = KLineUnit::from_valid_bar(idx, freq, time, bar.open, bar.high, bar.low, bar.close, bar.volume);
        engine.on_bar(&klu).map_err(|e| {
            PyErr::new::<pyo3::exceptions::PyRuntimeError, _>(format!(
                "on_bar error at idx {}: {}",
                idx, e
            ))
        })?;
    }

    // 5. Finalize segments
    engine.cal_seg_and_zs().map_err(|e| {
        PyErr::new::<pyo3::exceptions::PyRuntimeError, _>(format!(
            "cal_seg_and_zs error: {}",
            e
        ))
    })?;

    // 6. Extract results
    let ctx: &AnalysisContext = engine.context();

    let klus: Vec<serde_json::Value> = ctx.klus.iter().map(|v| serde_json::to_value(v).unwrap()).collect();
    let klcs: Vec<serde_json::Value> = ctx.klcs.iter().map(|v| serde_json::to_value(v).unwrap()).collect();
    let bis: Vec<serde_json::Value> = ctx.bis.iter().map(|v| serde_json::to_value(v).unwrap()).collect();
    let segs: Vec<serde_json::Value> = ctx.segs.iter().map(|v| serde_json::to_value(v).unwrap()).collect();

    let output = Level0Output { klus, klcs, bis, segs };
    serde_json::to_string(&output).map_err(|e| {
        PyErr::new::<pyo3::exceptions::PyRuntimeError, _>(format!(
            "Failed to serialize output: {}",
            e
        ))
    })
}

/// Python module entry point.
#[pymodule]
fn chan_py(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(compute_level0, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::{parse_config, validate_bar, KlineInput};

    #[test]
    fn config_parse_and_validation_errors_are_not_defaulted() {
        assert!(parse_config(Some("{broken")).is_err());
        assert!(parse_config(Some(r#"{"bi_config":false}"#)).is_err());
        assert!(parse_config(Some(
            r#"{"zs_config":{"need_combine":true,"zs_combine_mode":"Peak","one_bi_zs":true,"zs_algo":"OverSeg"}}"#
        ))
        .is_err());
    }

    #[test]
    fn external_ohlc_must_be_finite_and_ordered() {
        let invalid = KlineInput {
            time: "2026-10-01 09:30:00".to_string(),
            open: 100.0,
            high: 1.0,
            low: 2.0,
            close: 100.0,
            volume: 1.0,
        };
        assert!(validate_bar(0, &invalid).is_err());

        let valid = KlineInput {
            time: "2026-10-01 09:30:00".to_string(),
            open: 100.0,
            high: 101.0,
            low: 99.0,
            close: 100.5,
            volume: 1.0,
        };
        assert!(validate_bar(0, &valid).is_ok());
    }
}
