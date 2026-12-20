// seg_runner: 缠论 L0 线段计算 CLI —— 支持 one-shot 输出与单进程 prefix journal
#[path = "../sources/mod.rs"]
mod sources;

use anyhow::{Result, ensure};
use chan_core::domain::{AnalysisContext, CKLine, Element};
use chan_core::prelude::*;
use clap::{Parser, Subcommand};
use sha2::{Digest, Sha256};
use sources::{CsvSource, JsonSource, PythonSource, YfinanceSource, run_engine_from_source};
use std::collections::BTreeMap;
use std::io::{BufWriter, Write};
use std::path::PathBuf;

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

/// 公开“完整结束证明”只在主特征序列及实际 case2 反向链逐层闭合时成立。
/// 这只是导出契约门，不参与或重跑 Rust 的原生分段判定。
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

fn terminal_source(
    ctx: &AnalysisContext,
    as_of_bar_time: Option<String>,
    as_of_close_time: Option<String>,
    period_seconds: i64,
) -> Result<serde_json::Value> {
    let strokes = ctx
        .bis
        .iter()
        .map(|bi| {
            let begin_klu = bi.get_begin_klu(ctx)?;
            let end_klu = bi.get_end_klu(ctx)?;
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
        .collect::<Result<Vec<_>>>()?;

    let segments = ctx
        .segs
        .iter()
        .map(|seg| {
            let begin_klu = seg.get_begin_klu(ctx)?;
            let end_klu = seg.get_end_klu(ctx)?;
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
                // A-share 调用方输入已使用收盘标签；这里只绑定当前输入最后一行的原始
                // 时间标签，不能统一平移一个周期，也不能冒充历史首次确认时间。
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
        .collect::<Result<Vec<_>>>()?;

    // CKLine fractals are assigned only after a right-hand included K-line exists. Use the
    // right element's raw END-bar close as the conservative knowledge time; never backfill it
    // to the middle element's extremum time.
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

fn segment_revision(segments: &[BTreeMap<String, serde_json::Value>]) -> Result<String> {
    let payload = serde_json::to_vec(segments)?;
    Ok(format!("sha256:{:x}", Sha256::digest(payload)))
}

fn output_snapshot_json(
    output: &PathBuf,
    bar_count: usize,
    segments: &[BTreeMap<String, serde_json::Value>],
    terminal_source: &serde_json::Value,
) -> Result<()> {
    let output_json = serde_json::json!({
        "bar_count": bar_count,
        "segment_count": segments.len(),
        "segments": segments,
        "terminal_source": terminal_source,
    });
    std::fs::write(output, serde_json::to_vec_pretty(&output_json)?)?;
    Ok(())
}

fn run_records(records: &[sources::KlineRecord], freq: CFreq) -> Result<ChanEngine> {
    let mut engine = ChanEngine::new(version5_config());
    for rec in records {
        let bar = BarData::new(rec.dt, rec.open, rec.high, rec.low, rec.close, rec.volume);
        engine.push_bar(freq, &bar)?;
    }
    Ok(engine)
}

fn run_and_output(
    source: &mut dyn sources::DataSource,
    freq_str: &str,
    output: &PathBuf,
    reconcile_stale_segments: bool,
) -> Result<()> {
    let freq = CFreq::parse(freq_str)?;
    let config = version5_config();
    let (records, mut engine) = run_engine_from_source(source, config, freq)?;
    if reconcile_stale_segments {
        engine.rebuild_one_shot_stale_segment_suffix()?;
    }
    let segments = segment_rows(engine.context());
    let period_seconds = freq.to_seconds() as i64;
    let as_of_bar_time = records.last().map(|rec| fmt_dt(rec.dt));
    let as_of_close_time = records
        .last()
        .map(|rec| fmt_dt(rec.dt + chrono::Duration::seconds(period_seconds)));
    let terminal_source = terminal_source(
        engine.context(),
        as_of_bar_time,
        as_of_close_time,
        period_seconds,
    )?;
    output_snapshot_json(output, records.len(), &segments, &terminal_source)?;
    println!("Done: {} bars → {} segments", records.len(), segments.len());
    Ok(())
}

#[derive(Debug, Clone)]
struct PrefixReplayPlan {
    selected_records: Vec<sources::KlineRecord>,
    prefix_counts: Vec<usize>,
}

fn build_prefix_replay_plan(
    records: &[sources::KlineRecord],
    warmup_bars: usize,
    replay_bars: usize,
    rows_are_proven_closed: bool,
) -> Result<PrefixReplayPlan> {
    let proven_closed = if rows_are_proven_closed {
        ensure!(
            !records.is_empty(),
            "at least one externally proven closed row is required"
        );
        records
    } else {
        ensure!(
            records.len() >= 2,
            "at least two source rows are required to prove one closed bar"
        );
        &records[..records.len() - 1]
    };
    ensure!(
        !proven_closed.is_empty(),
        "no proven closed bars remain after excluding the unproven source tail"
    );

    let requested_window = warmup_bars.saturating_add(replay_bars).max(replay_bars);
    let window = if requested_window == 0 {
        proven_closed.len()
    } else {
        proven_closed.len().min(requested_window)
    };
    let start = proven_closed.len() - window;
    let selected_records = proven_closed[start..].to_vec();
    ensure!(
        !selected_records.is_empty(),
        "selected prefix window is empty"
    );

    let warmup_count = warmup_bars.clamp(1, selected_records.len());
    let replay_end = if replay_bars == 0 {
        selected_records.len()
    } else {
        selected_records
            .len()
            .min(warmup_count.saturating_add(replay_bars))
    };
    let prefix_counts = (warmup_count..=replay_end).collect::<Vec<_>>();
    ensure!(!prefix_counts.is_empty(), "no prefixes selected for replay");

    Ok(PrefixReplayPlan {
        selected_records,
        prefix_counts,
    })
}

fn emit_prefix_journal<W: Write>(
    records: &[sources::KlineRecord],
    freq_str: &str,
    warmup_bars: usize,
    replay_bars: usize,
    rows_are_proven_closed: bool,
    writer: &mut W,
) -> Result<()> {
    let freq = CFreq::parse(freq_str)?;
    let plan = build_prefix_replay_plan(records, warmup_bars, replay_bars, rows_are_proven_closed)?;
    let mut engine = ChanEngine::new(version5_config());
    let period_seconds = freq.to_seconds() as i64;
    let mut next_prefix_index = 0usize;

    for (position, rec) in plan.selected_records.iter().enumerate() {
        let bar = BarData::new(rec.dt, rec.open, rec.high, rec.low, rec.close, rec.volume);
        engine.push_bar(freq, &bar)?;
        let prefix_count = position + 1;
        if next_prefix_index >= plan.prefix_counts.len()
            || prefix_count != plan.prefix_counts[next_prefix_index]
        {
            continue;
        }

        let segments = segment_rows(engine.context());
        let terminal_source = terminal_source(
            engine.context(),
            Some(fmt_dt(rec.dt)),
            Some(fmt_dt(rec.dt + chrono::Duration::seconds(period_seconds))),
            period_seconds,
        )?;
        let row = serde_json::json!({
            "prefix_bar_count": prefix_count,
            "closed_bar_time": fmt_dt(rec.dt + chrono::Duration::seconds(period_seconds)),
            "l0_revision": segment_revision(&segments)?,
            "segment_count": segments.len(),
            "segments": segments,
            "terminal_source": terminal_source,
        });
        serde_json::to_writer(&mut *writer, &row)?;
        writer.write_all(b"\n")?;
        writer.flush()?;
        next_prefix_index += 1;
    }

    ensure!(
        next_prefix_index == plan.prefix_counts.len(),
        "prefix replay journal ended before all selected prefixes were emitted"
    );
    Ok(())
}

fn run_prefix_journal(
    source: &mut dyn sources::DataSource,
    freq_str: &str,
    output: &PathBuf,
    warmup_bars: usize,
    replay_bars: usize,
    rows_are_proven_closed: bool,
) -> Result<()> {
    let records = source.read_all()?;
    if output.as_os_str() == "-" {
        let stdout = std::io::stdout();
        let mut writer = BufWriter::new(stdout.lock());
        emit_prefix_journal(
            &records,
            freq_str,
            warmup_bars,
            replay_bars,
            rows_are_proven_closed,
            &mut writer,
        )?;
    } else {
        let file = std::fs::File::create(output)?;
        let mut writer = BufWriter::new(file);
        emit_prefix_journal(
            &records,
            freq_str,
            warmup_bars,
            replay_bars,
            rows_are_proven_closed,
            &mut writer,
        )?;
    }
    let plan =
        build_prefix_replay_plan(&records, warmup_bars, replay_bars, rows_are_proven_closed)?;
    let message = format!(
        "Done: {} proven closed bars → {} prefix snapshots",
        plan.selected_records.len(),
        plan.prefix_counts.len()
    );
    if output.as_os_str() == "-" {
        eprintln!("{message}");
    } else {
        println!("{message}");
    }
    Ok(())
}

/// Chan-theory L0 segment calculator — supports multiple data sources
#[derive(Debug, Parser)]
#[command(name = "seg-runner", version, about)]
struct Cli {
    /// 输出 JSON 文件路径
    #[arg(short, long, default_value = "segments.json")]
    output: PathBuf,

    /// Reconcile stale internal normal segments against this complete one-shot input.
    #[arg(long, default_value_t = false)]
    reconcile_stale_segments: bool,

    /// K 线周期 (1m, 5m, 15m, 30m, 1h, 4h, 1d)
    #[arg(short, long, default_value = "1m")]
    freq: String,

    #[command(subcommand)]
    source: DataSourceCmd,
}

#[derive(Debug, Subcommand)]
enum DataSourceCmd {
    /// CSV 文件 (列: time, open, high, low, close, [volume])
    Csv {
        #[arg(short, long)]
        file: PathBuf,
        #[arg(long, default_value_t = 0)]
        limit: usize,
    },
    /// JSON 文件或 stdin ("-")
    Json {
        #[arg(short, long)]
        file: String,
    },
    /// JSON prefix journal：一次读入冻结 K 线，逐 bar 输出已闭合 prefix 的 L0 快照 JSONL
    JsonPrefixJournal {
        #[arg(short, long)]
        file: String,
        #[arg(long, default_value_t = 1)]
        warmup_bars: usize,
        #[arg(long, default_value_t = 0)]
        replay_bars: usize,
        /// 调用方已在外部证明输入每一行均已收盘；默认关闭以防未来函数
        #[arg(long, default_value_t = false)]
        rows_are_proven_closed: bool,
    },
    /// 从 stdin 读取 JSON 行 (等价于 json --file -)
    Pipe,
    /// Yahoo Finance 直接下载
    Yfinance {
        #[arg(short, long)]
        symbol: String,
        #[arg(short, long, default_value = "7d")]
        period: String,
        #[arg(short, long, default_value = "1m")]
        interval: String,
    },
    /// 通过 Python 脚本获取数据
    Python {
        #[arg(short, long)]
        script: String,
        #[arg(last = true)]
        args: Vec<String>,
    },
}

fn main() -> Result<()> {
    let cli = Cli::parse();

    match &cli.source {
        DataSourceCmd::Csv { file, limit } => {
            let mut source = CsvSource::new(file.clone(), *limit);
            run_and_output(
                &mut source,
                &cli.freq,
                &cli.output,
                cli.reconcile_stale_segments,
            )?;
        }
        DataSourceCmd::Json { file } => {
            let mut source = JsonSource::new(file)?;
            run_and_output(
                &mut source,
                &cli.freq,
                &cli.output,
                cli.reconcile_stale_segments,
            )?;
        }
        DataSourceCmd::JsonPrefixJournal {
            file,
            warmup_bars,
            replay_bars,
            rows_are_proven_closed,
        } => {
            ensure!(
                !cli.reconcile_stale_segments,
                "--reconcile-stale-segments is not supported for prefix journal"
            );
            let mut source = JsonSource::new(file)?;
            run_prefix_journal(
                &mut source,
                &cli.freq,
                &cli.output,
                *warmup_bars,
                *replay_bars,
                *rows_are_proven_closed,
            )?;
        }
        DataSourceCmd::Pipe => {
            let mut source = JsonSource::new("-")?;
            run_and_output(
                &mut source,
                &cli.freq,
                &cli.output,
                cli.reconcile_stale_segments,
            )?;
        }
        DataSourceCmd::Yfinance {
            symbol,
            period,
            interval,
        } => {
            let mut source = YfinanceSource::new(symbol, period, interval);
            run_and_output(
                &mut source,
                &cli.freq,
                &cli.output,
                cli.reconcile_stale_segments,
            )?;
        }
        DataSourceCmd::Python { script, args } => {
            let mut source = PythonSource::from_file(script, args.clone());
            run_and_output(
                &mut source,
                &cli.freq,
                &cli.output,
                cli.reconcile_stale_segments,
            )?;
        }
    }

    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use anyhow::Result;
    use chrono::{TimeZone, Utc};

    fn sample_records() -> Vec<sources::KlineRecord> {
        let closes = [100.0, 101.0, 99.0, 102.0, 98.0, 103.0, 97.0];
        closes
            .iter()
            .enumerate()
            .map(|(idx, close)| sources::KlineRecord {
                dt: Utc.with_ymd_and_hms(2026, 1, 1, 9, idx as u32, 0).unwrap(),
                open: *close - 0.2,
                high: *close + 0.6,
                low: *close - 0.8,
                close: *close,
                volume: 1.0 + idx as f64,
            })
            .collect()
    }

    fn records_to_json(records: &[sources::KlineRecord]) -> Result<String> {
        Ok(serde_json::to_string(
            &records
                .iter()
                .map(|row| {
                    serde_json::json!({
                        "time": fmt_dt(row.dt),
                        "open": row.open,
                        "high": row.high,
                        "low": row.low,
                        "close": row.close,
                        "volume": row.volume,
                    })
                })
                .collect::<Vec<_>>(),
        )?)
    }

    fn prefix_segments(
        records: &[sources::KlineRecord],
        prefix_count: usize,
    ) -> Result<serde_json::Value> {
        let engine = run_records(&records[..prefix_count], CFreq::parse("1m")?)?;
        Ok(serde_json::to_value(segment_rows(engine.context()))?)
    }

    #[test]
    fn prefix_plan_excludes_unproven_final_source_row() -> Result<()> {
        let plan = build_prefix_replay_plan(&sample_records(), 1, 10, false)?;
        assert_eq!(plan.selected_records.len(), 6);
        assert_eq!(
            plan.selected_records.last().unwrap().dt,
            Utc.with_ymd_and_hms(2026, 1, 1, 9, 5, 0).unwrap()
        );
        assert_eq!(plan.prefix_counts, vec![1, 2, 3, 4, 5, 6]);
        Ok(())
    }

    #[test]
    fn prefix_plan_only_includes_final_row_when_caller_proves_it_closed() -> Result<()> {
        let records = sample_records();
        let plan = build_prefix_replay_plan(&records, 1, 10, true)?;
        assert_eq!(plan.selected_records.len(), records.len());
        assert_eq!(
            plan.selected_records.last().unwrap().dt,
            records.last().unwrap().dt
        );
        assert_eq!(plan.prefix_counts.last().copied(), Some(records.len()));
        Ok(())
    }

    #[test]
    fn prefix_journal_can_stream_one_clean_json_object_per_line() -> Result<()> {
        let records = sample_records();
        let mut output = Vec::new();
        emit_prefix_journal(&records, "1m", 2, 3, false, &mut output)?;
        let text = String::from_utf8(output)?;
        let lines = text.lines().collect::<Vec<_>>();
        assert_eq!(lines.len(), 4);
        assert!(lines.iter().all(|line| {
            serde_json::from_str::<serde_json::Value>(line)
                .map(|value| value.get("segments").is_some())
                .unwrap_or(false)
        }));
        Ok(())
    }

    #[test]
    fn prefix_journal_matches_one_shot_segments_for_each_selected_prefix() -> Result<()> {
        let records = sample_records();
        let plan = build_prefix_replay_plan(&records, 2, 3, false)?;
        let mut source =
            JsonSource::from_reader(std::io::Cursor::new(records_to_json(&records)?), "test");
        let temp = tempfile::NamedTempFile::new()?;
        run_prefix_journal(&mut source, "1m", &temp.path().to_path_buf(), 2, 3, false)?;
        let lines = std::fs::read_to_string(temp.path())?
            .lines()
            .map(serde_json::from_str::<serde_json::Value>)
            .collect::<std::result::Result<Vec<_>, _>>()?;

        assert_eq!(lines.len(), 4);
        for (line, expected_prefix_count) in lines.iter().zip([2usize, 3, 4, 5]) {
            assert_eq!(
                line.get("prefix_bar_count").and_then(|v| v.as_u64()),
                Some(expected_prefix_count as u64)
            );
            assert_eq!(
                line.get("segments"),
                Some(&prefix_segments(
                    &plan.selected_records,
                    expected_prefix_count
                )?)
            );
        }
        Ok(())
    }

    #[test]
    fn prefix_journal_closed_bar_time_uses_bar_close_not_excluded_future_row() -> Result<()> {
        let records = sample_records();
        let mut source =
            JsonSource::from_reader(std::io::Cursor::new(records_to_json(&records)?), "test");
        let temp = tempfile::NamedTempFile::new()?;
        run_prefix_journal(&mut source, "1m", &temp.path().to_path_buf(), 3, 0, false)?;
        let lines = std::fs::read_to_string(temp.path())?
            .lines()
            .map(serde_json::from_str::<serde_json::Value>)
            .collect::<std::result::Result<Vec<_>, _>>()?;
        assert_eq!(lines.len(), 1);
        assert_eq!(
            lines
                .last()
                .and_then(|row| row.get("closed_bar_time"))
                .and_then(|v| v.as_str()),
            Some("2026-01-01 09:06:00")
        );
        Ok(())
    }
}
