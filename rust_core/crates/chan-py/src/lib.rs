use chan_core::common::{CFreq, KLineType, Timestamp};
use chan_core::config::ChanConfig;
use chan_core::domain::{AnalysisContext, CKLine, Element, KLineUnit};
use chan_core::prelude::BarData;
use chan_core::ChanEngine;
use chrono::NaiveDateTime;
use pyo3::prelude::*;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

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

fn round8(value: f64) -> f64 {
    (value * 100_000_000.0).round() / 100_000_000.0
}

fn dir_text(dir: chan_core::common::Direction) -> &'static str {
    match dir {
        chan_core::common::Direction::Up => "UP",
        chan_core::common::Direction::Down => "DOWN",
    }
}

fn terminal_dir_text(dir: chan_core::common::Direction) -> &'static str {
    match dir {
        chan_core::common::Direction::Up => "up",
        chan_core::common::Direction::Down => "down",
    }
}

fn fx_text(fx: chan_core::common::FxType) -> &'static str {
    match fx {
        chan_core::common::FxType::Top => "top",
        chan_core::common::FxType::Bottom => "bottom",
        chan_core::common::FxType::Unknown => "unknown",
    }
}

fn bi_type_text(typ: chan_core::common::BiType) -> &'static str {
    match typ {
        chan_core::common::BiType::Unknown => "unknown",
        chan_core::common::BiType::Strict => "strict",
        chan_core::common::BiType::SubValue => "sub_value",
        chan_core::common::BiType::TiaokongThred => "tiaokong_thred",
        chan_core::common::BiType::Dacheng => "dacheng",
        chan_core::common::BiType::TuiBi => "tui_bi",
        chan_core::common::BiType::Unstrict => "unstrict",
        chan_core::common::BiType::TiaokongValue => "tiaokong_value",
    }
}

fn feature_element_json(
    element: &chan_core::domain::FeatureSequenceElementEvidence,
) -> serde_json::Value {
    serde_json::json!({
        "start_index": element.start_index,
        "end_index": element.end_index,
        "time_begin": element.time_begin,
        "time_end": element.time_end,
        "high": round8(element.high),
        "low": round8(element.low),
        "fx": fx_text(element.fx),
        "gap": element.gap,
    })
}

fn feature_node_json(
    evidence: &chan_core::domain::FeatureSequenceNodeEvidence,
) -> serde_json::Value {
    serde_json::json!({
        "direction": terminal_dir_text(evidence.direction),
        "elements": evidence.elements.iter().map(|element| {
            element.as_ref().map(feature_element_json)
        }).collect::<Vec<_>>(),
        "stroke_indices": evidence.stroke_indices,
        "last_evidence_stroke_idx": evidence.last_evidence_stroke_idx,
        "can_be_end": evidence.can_be_end,
        "all_strokes_sure": evidence.all_strokes_sure,
        "third_stroke_idx": evidence.third_stroke_idx,
        "third_stroke_sure": evidence.third_stroke_sure,
        "actual_break_satisfied": evidence.actual_break_satisfied,
    })
}

fn feature_sequence_json(
    evidence: &chan_core::domain::SegmentFeatureSequenceEvidence,
) -> serde_json::Value {
    serde_json::json!({
        "direction": terminal_dir_text(evidence.direction),
        "elements": evidence.elements.iter().map(|element| {
            element.as_ref().map(feature_element_json)
        }).collect::<Vec<_>>(),
        "stroke_indices": evidence.stroke_indices,
        "last_evidence_stroke_idx": evidence.last_evidence_stroke_idx,
        "can_be_end": evidence.can_be_end,
        "all_strokes_sure": evidence.all_strokes_sure,
        "third_stroke_idx": evidence.third_stroke_idx,
        "third_stroke_sure": evidence.third_stroke_sure,
        "actual_break_satisfied": evidence.actual_break_satisfied,
        "reversal_evidence": evidence.reversal_evidence.iter()
            .map(feature_node_json).collect::<Vec<_>>(),
        "evidence_truncated": false,
    })
}

fn feature_node_is_fully_confirmed(
    evidence: &chan_core::domain::FeatureSequenceNodeEvidence,
) -> bool {
    evidence.can_be_end == Some(true)
        && evidence.all_strokes_sure
        && evidence.third_stroke_sure
        && evidence.actual_break_satisfied
        && evidence.elements.iter().all(Option::is_some)
}

fn feature_sequence_is_fully_confirmed(
    evidence: &chan_core::domain::SegmentFeatureSequenceEvidence,
) -> bool {
    let primary_complete = evidence.can_be_end == Some(true)
        && evidence.all_strokes_sure
        && evidence.third_stroke_sure
        && evidence.actual_break_satisfied
        && evidence.elements.iter().all(Option::is_some);
    if !primary_complete {
        return false;
    }
    let primary_has_gap = evidence.elements[1]
        .as_ref()
        .is_some_and(|element| element.gap);
    if !primary_has_gap {
        return evidence.reversal_evidence.is_empty();
    }
    if evidence.reversal_evidence.is_empty() {
        return false;
    }
    evidence
        .reversal_evidence
        .iter()
        .enumerate()
        .all(|(idx, node)| {
            if !feature_node_is_fully_confirmed(node) {
                return false;
            }
            let node_has_gap = node.elements[1]
                .as_ref()
                .is_some_and(|element| element.gap);
            let has_successor = idx + 1 < evidence.reversal_evidence.len();
            node_has_gap == has_successor
        })
}

fn fmt_time_ms(timestamp_ms: i64) -> String {
    chrono::DateTime::from_timestamp_millis(timestamp_ms)
        .expect("valid timestamp")
        .naive_utc()
        .format("%Y-%m-%d %H:%M:%S")
        .to_string()
}

fn fmt_dt(dt: chrono::DateTime<chrono::Utc>) -> String {
    dt.naive_utc().format("%Y-%m-%d %H:%M:%S").to_string()
}

fn close_time_from_klu(timestamp_ms: i64, period_seconds: i64) -> String {
    fmt_time_ms(timestamp_ms + period_seconds * 1_000)
}

fn version5_config() -> ChanConfig {
    let mut config = ChanConfig::default();
    config.global_config.trigger_step = true;
    config.global_config.kl_data_check = false;
    config.global_config.print_warning = false;
    config.global_config.print_err_time = false;
    config.bi_config.bi_fx_check = chan_core::common::FxCheckMethod::Loose;
    config.bi_config.gap_as_kl = true;
    config.bi_config.bi_end_is_peak = false;
    config.bi_config.bi_allow_sub_peak = false;
    config
}

fn segment_rows(ctx: &AnalysisContext) -> Vec<BTreeMap<String, serde_json::Value>> {
    ctx.segs
        .iter()
        .map(|seg| {
            let begin_klu = seg.get_begin_klu(ctx).unwrap();
            let end_klu = seg.get_end_klu(ctx).unwrap();
            BTreeMap::from([
                ("begin_idx".to_string(), serde_json::json!(begin_klu.idx)),
                ("dir".to_string(), serde_json::json!(dir_text(seg.dir()))),
                ("end_idx".to_string(), serde_json::json!(end_klu.idx)),
                ("high".to_string(), serde_json::json!(round8(seg.high(ctx)))),
                ("idx".to_string(), serde_json::json!(seg.idx())),
                ("is_sure".to_string(), serde_json::json!(seg.is_sure())),
                ("low".to_string(), serde_json::json!(round8(seg.low(ctx)))),
                (
                    "name".to_string(),
                    serde_json::json!(format!("seg{}", seg.idx() + 1)),
                ),
                (
                    "p1".to_string(),
                    serde_json::json!(round8(seg.get_begin_val(ctx))),
                ),
                (
                    "p2".to_string(),
                    serde_json::json!(round8(seg.get_end_val(ctx))),
                ),
                (
                    "t1".to_string(),
                    serde_json::json!(fmt_time_ms(begin_klu.time)),
                ),
                (
                    "t2".to_string(),
                    serde_json::json!(fmt_time_ms(end_klu.time)),
                ),
            ])
        })
        .collect()
}

fn terminal_klc_row(klc: &CKLine) -> serde_json::Value {
    serde_json::json!({
        "klc_idx": klc.idx,
        "raw_begin_bar_idx": klc.klu_start_idx,
        "raw_end_bar_idx": klc.klu_end_idx,
        "time_begin": fmt_time_ms(klc.time_begin),
        "time_end": fmt_time_ms(klc.time_end),
        "high": round8(klc.high),
        "low": round8(klc.low),
    })
}

fn build_terminal_source(
    ctx: &AnalysisContext,
    as_of_bar_time: Option<String>,
    as_of_close_time: Option<String>,
    period_seconds: i64,
) -> Result<serde_json::Value, String> {
    let strokes = ctx
        .bis
        .iter()
        .map(|bi| {
            let begin_klu = bi.get_begin_klu(ctx).map_err(|e| e.to_string())?;
            let end_klu = bi.get_end_klu(ctx).map_err(|e| e.to_string())?;
            Ok(serde_json::json!({
                "idx": bi.idx,
                "t1": fmt_time_ms(begin_klu.time),
                "t2": fmt_time_ms(end_klu.time),
                "p1": round8(bi.get_begin_val(ctx)),
                "p2": round8(bi.get_end_val(ctx)),
                "direction": terminal_dir_text(bi.direction),
                "is_sure": bi.is_sure,
                "is_virtual": !bi.is_sure,
                "begin_bar_idx": begin_klu.idx,
                "end_bar_idx": end_klu.idx,
                "begin_klc_idx": bi.begin_klc_idx,
                "end_klc_idx": bi.end_klc_idx,
                "bi_type": bi_type_text(bi.typ),
            }))
        })
        .collect::<Result<Vec<_>, String>>()?;

    let segments = ctx
        .segs
        .iter()
        .map(|seg| {
            let begin_klu = seg.get_begin_klu(ctx).map_err(|e| e.to_string())?;
            let end_klu = seg.get_end_klu(ctx).map_err(|e| e.to_string())?;
            let all_constituent_strokes_sure = seg
                .element_list
                .iter()
                .all(|idx| ctx.bis.get(*idx).is_some_and(|bi| bi.is_sure));
            let feature_sequence_evidence = seg
                .feature_sequence_evidence
                .as_ref()
                .map(feature_sequence_json);
            let feature_middle = seg
                .feature_sequence_evidence
                .as_ref()
                .and_then(|evidence| evidence.elements[1].as_ref());
            let native_end_knowledge_available = seg.is_sure
                && seg.feature_sequence_evidence.as_ref().is_some_and(|evidence| {
                    feature_sequence_is_fully_confirmed(evidence)
                });
            let native_end_knowledge_bar_idx = native_end_knowledge_available
                .then(|| ctx.klus.last().map(|klu| klu.idx))
                .flatten();
            let native_end_known_at = native_end_knowledge_available
                .then(|| as_of_bar_time.clone())
                .flatten();
            let rust_is_sure_observed_at = seg
                .is_sure
                .then(|| as_of_bar_time.clone())
                .flatten();
            Ok(serde_json::json!({
                "idx": seg.id,
                "t1": fmt_time_ms(begin_klu.time),
                "t2": fmt_time_ms(end_klu.time),
                "p1": round8(seg.get_begin_val(ctx)),
                "p2": round8(seg.get_end_val(ctx)),
                "direction": terminal_dir_text(seg.dir),
                "is_sure": seg.is_sure,
                "begin_bar_idx": begin_klu.idx,
                "end_bar_idx": end_klu.idx,
                "constituent_stroke_indices": seg.element_list,
                "termination": {
                    "native_reason": seg.reason.as_str(),
                    "all_constituent_strokes_sure": all_constituent_strokes_sure,
                    "element_inside_is_sure": seg.ele_inside_is_sure,
                    "feature_sequence_fractal_available": feature_middle
                        .is_some_and(|element| element.fx != chan_core::common::FxType::Unknown),
                    "feature_sequence_fractal_type": feature_middle
                        .filter(|element| element.fx != chan_core::common::FxType::Unknown)
                        .map(|element| fx_text(element.fx)),
                    "feature_sequence_gap_available": feature_middle.is_some(),
                    "feature_sequence_gap": feature_middle.map(|element| element.gap),
                    "feature_sequence_evidence": feature_sequence_evidence,
                    "retained_eigen_third_stroke_idx": seg.last_eigen_third_element_idx,
                    "retained_eigen_third_was_sure": seg.last_eigen_third_was_sure,
                    "native_end_knowledge_time_available": native_end_knowledge_available,
                    "native_end_known_at": native_end_known_at,
                    "native_end_knowledge_bar_idx": native_end_knowledge_bar_idx,
                    "native_end_knowledge_time_basis": "current_processed_prefix_last_closed_bar_not_historical_first_confirmation",
                    "rust_is_sure_observed_at": rust_is_sure_observed_at,
                },
            }))
        })
        .collect::<Result<Vec<_>, String>>()?;

    let fractals = ctx
        .klcs
        .iter()
        .filter_map(|middle| {
            let fractal_type = match middle.fx_type {
                chan_core::common::FxType::Top => "top",
                chan_core::common::FxType::Bottom => "bottom",
                chan_core::common::FxType::Unknown => return None,
            };
            let left = middle
                .idx
                .checked_sub(1)
                .and_then(|idx| ctx.klcs.get(idx))?;
            let right = ctx.klcs.get(middle.idx + 1)?;
            Some(serde_json::json!({
                "idx": middle.idx,
                "type": fractal_type,
                "confirmed": true,
                "left": terminal_klc_row(left),
                "middle": terminal_klc_row(middle),
                "right": terminal_klc_row(right),
                "formed_at_bar_idx": right.klu_end_idx,
                "formed_at_time": close_time_from_klu(right.time_end, period_seconds),
            }))
        })
        .collect::<Vec<_>>();

    Ok(serde_json::json!({
        "schema_version": 1,
        "as_of_bar_time": as_of_bar_time,
        "as_of_close_time": as_of_close_time,
        "strokes": strokes,
        "segments": segments,
        "fractals": fractals,
    }))
}

fn parse_required_f64(val: Option<&serde_json::Value>, field: &str) -> Result<f64, String> {
    match val {
        Some(serde_json::Value::Number(n)) => n
            .as_f64()
            .ok_or_else(|| format!("Invalid numeric value for {}", field)),
        Some(serde_json::Value::String(s)) => s
            .parse::<f64>()
            .map_err(|e| format!("Invalid float '{}' for {}: {}", s, field, e)),
        None => Ok(0.0),
        Some(other) => Err(format!("Unexpected value {:?} for {}", other, field)),
    }
}

fn parse_optional_volume(val: Option<&serde_json::Value>) -> f64 {
    match val {
        Some(serde_json::Value::Number(n)) => n.as_f64().unwrap_or(0.0),
        Some(serde_json::Value::String(s)) => s.parse::<f64>().unwrap_or(0.0),
        _ => 0.0,
    }
}

fn parse_fast_utc(text: &str) -> Result<chrono::DateTime<chrono::Utc>, String> {
    let b = text.as_bytes();
    if b.len() == 19
        && b[4] == b'-'
        && b[7] == b'-'
        && b[10] == b' '
        && b[13] == b':'
        && b[16] == b':'
    {
        if let (Ok(y), Ok(m), Ok(d), Ok(hh), Ok(mm), Ok(ss)) = (
            text[0..4].parse::<i32>(),
            text[5..7].parse::<u32>(),
            text[8..10].parse::<u32>(),
            text[11..13].parse::<u32>(),
            text[14..16].parse::<u32>(),
            text[17..19].parse::<u32>(),
        ) {
            if let Some(date) = chrono::NaiveDate::from_ymd_opt(y, m, d) {
                if let Some(dt) = date.and_hms_opt(hh, mm, ss) {
                    return Ok(dt.and_utc());
                }
            }
        }
    }
    NaiveDateTime::parse_from_str(text, "%Y-%m-%d %H:%M:%S")
        .map(|dt| dt.and_utc())
        .map_err(|e| format!("Invalid time '{}': {}", text, e))
}

fn parse_time_val(val: Option<&serde_json::Value>) -> Result<chrono::DateTime<chrono::Utc>, String> {
    let text = match val {
        Some(serde_json::Value::String(s)) => s.as_str(),
        _ => return Err("Missing or non-string time field".to_string()),
    };
    parse_fast_utc(text)
}

fn run_l0_snapshot_inner(
    klines_json: &str,
    freq_str: &str,
    reconcile_stale_segments: bool,
) -> Result<String, String> {
    let freq = CFreq::parse(freq_str).map_err(|e| e.to_string())?;
    let mut engine = ChanEngine::new(version5_config());
    let mut last_dt: Option<chrono::DateTime<chrono::Utc>> = None;
    let bar_count: usize;

    if let Ok(fast_rows) = serde_json::from_str::<Vec<(String, f64, f64, f64, f64, f64)>>(klines_json) {
        bar_count = fast_rows.len();
        for (t_str, open, high, low, close, volume) in &fast_rows {
            let dt = parse_fast_utc(t_str)?;
            let bar = BarData::new(dt, *open, *high, *low, *close, *volume);
            engine.push_bar(freq, &bar).map_err(|e| e.to_string())?;
            last_dt = Some(dt);
        }
    } else {
        let rows: Vec<serde_json::Value> =
            serde_json::from_str(klines_json).map_err(|e| format!("Invalid klines JSON: {}", e))?;
        bar_count = rows.len();
        for row in &rows {
            let (dt, open, high, low, close, volume) = match row {
                serde_json::Value::Array(arr) => {
                    if arr.len() < 5 {
                        return Err("Array row must have at least 5 elements".to_string());
                    }
                    (
                        parse_time_val(arr.first())?,
                        parse_required_f64(arr.get(1), "open")?,
                        parse_required_f64(arr.get(2), "high")?,
                        parse_required_f64(arr.get(3), "low")?,
                        parse_required_f64(arr.get(4), "close")?,
                        parse_optional_volume(arr.get(5)),
                    )
                }
                serde_json::Value::Object(map) => (
                    parse_time_val(map.get("time"))?,
                    parse_required_f64(map.get("open"), "open")?,
                    parse_required_f64(map.get("high"), "high")?,
                    parse_required_f64(map.get("low"), "low")?,
                    parse_required_f64(map.get("close"), "close")?,
                    parse_optional_volume(map.get("volume")),
                ),
                _ => return Err("Each kline row must be a JSON array or object".to_string()),
            };
            let bar = BarData::new(dt, open, high, low, close, volume);
            engine.push_bar(freq, &bar).map_err(|e| e.to_string())?;
            last_dt = Some(dt);
        }
    }

    if reconcile_stale_segments {
        engine
            .rebuild_one_shot_stale_segment_suffix()
            .map_err(|e| e.to_string())?;
    }

    let segments = segment_rows(engine.context());
    let period_seconds = freq.to_seconds() as i64;
    let as_of_bar_time = last_dt.map(fmt_dt);
    let as_of_close_time =
        last_dt.map(|dt| fmt_dt(dt + chrono::Duration::seconds(period_seconds)));
    let terminal_source = build_terminal_source(
        engine.context(),
        as_of_bar_time,
        as_of_close_time,
        period_seconds,
    )?;
    let output_json = serde_json::json!({
        "bar_count": bar_count,
        "segment_count": segments.len(),
        "segments": segments,
        "terminal_source": terminal_source,
    });
    serde_json::to_string(&output_json).map_err(|e| e.to_string())
}

/// In-process exact replica of `seg_runner.exe` snapshot computation.
#[pyfunction]
#[pyo3(signature = (klines_json, freq="1m", reconcile_stale_segments=false))]
fn run_l0_snapshot_json(
    py: Python<'_>,
    klines_json: String,
    freq: &str,
    reconcile_stale_segments: bool,
) -> PyResult<String> {
    let freq_owned = freq.to_string();
    py.allow_threads(move || run_l0_snapshot_inner(&klines_json, &freq_owned, reconcile_stale_segments))
        .map_err(PyErr::new::<pyo3::exceptions::PyRuntimeError, _>)
}

/// Python module entry point.
#[pymodule]
fn chan_py(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(compute_level0, m)?)?;
    m.add_function(wrap_pyfunction!(run_l0_snapshot_json, m)?)?;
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
