/// cache_filter: read combined_klines JSON, filter rows by date
/// --since: time >= since  |  --before: time < before  |  --summary: output metadata
use std::fs;
use std::path::PathBuf;

use chrono::NaiveDateTime;
use clap::Parser;
use serde_json::Value;

#[derive(Debug, Parser)]
struct Cli {
    #[arg(short, long)]
    input: PathBuf,
    #[arg(short, long)]
    output: PathBuf,
    #[arg(short, long)]
    since: Option<String>,
    #[arg(short, long)]
    before: Option<String>,
    #[arg(long)]
    summary: Option<PathBuf>,
}

fn parse_dt(text: &str) -> Option<NaiveDateTime> {
    let s = text.trim().replace('T', " ").replace('Z', "");
    let fmts = [
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
        "%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d", "%Y.%m.%d",
    ];
    for f in fmts {
        if let Ok(dt) = NaiveDateTime::parse_from_str(&s, f) { return Some(dt); }
        if let Ok(d) = chrono::NaiveDate::parse_from_str(&s, f) {
            return Some(d.and_hms_opt(0, 0, 0)?);
        }
    }
    None
}

fn main() -> anyhow::Result<()> {
    let cli = Cli::parse();
    let since_dt = cli.since.as_deref().and_then(parse_dt);
    let before_dt = cli.before.as_deref().and_then(parse_dt);

    let raw = fs::read_to_string(&cli.input)?;
    let root: Value = serde_json::from_str(&raw)?;

    let rows: &Vec<Value> = if let Some(r) = root.get("rows").and_then(|v| v.as_array()) {
        r
    } else if let Some(r) = root.as_array() {
        r
    } else {
        anyhow::bail!("input is not a JSON array and has no 'rows' array key");
    };

    let total = rows.len();
    let mut latest: Option<NaiveDateTime> = None;
    let mut filtered: Vec<Value> = Vec::with_capacity(rows.len());

    for row in rows {
        let t = row.get("time").and_then(|v| v.as_str()).and_then(parse_dt);
        if let Some(dt) = t {
            latest = Some(latest.map_or(dt, |prev| prev.max(dt)));
        }
        let keep = match (since_dt, before_dt, t) {
            (Some(s), None, Some(dt)) => dt >= s,
            (None, Some(b), Some(dt)) => dt < b,
            (Some(s), Some(b), Some(dt)) => dt >= s && dt < b,
            _ => false,
        };
        if keep {
            filtered.push(row.clone());
        }
    }

    let out = serde_json::to_vec_pretty(&filtered)?;
    fs::write(&cli.output, &out)?;

    if let Some(sp) = cli.summary {
        let s = serde_json::json!({
            "total_rows": total,
            "filtered_rows": filtered.len(),
            "latest_kline_time": latest.map(|d| d.format("%Y-%m-%d %H:%M:%S").to_string()),
        });
        fs::write(sp, serde_json::to_vec_pretty(&s)?)?;
    }

    println!("cache_filter: {} → {} rows", total, filtered.len());
    Ok(())
}
