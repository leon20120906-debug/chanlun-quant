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
    let config: ChanConfig = match config_json {
        Some(ref cfg_str) if !cfg_str.trim().is_empty() => {
            serde_json::from_str(cfg_str).unwrap_or_default()
        }
        _ => ChanConfig::default(),
    };

    // 3. Create engine
    let mut engine = ChanEngine::new(config);

    // 4. Feed bars (1-minute frequency default)
    let freq = CFreq::from_kl_type(KLineType::Min1);
    for (idx, bar) in klines.iter().enumerate() {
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
