/// filter_rows: 按日期范围过滤 K 线 JSON — 替代 Python _parse_dt 循环
use std::fs;
use std::path::PathBuf;

use chrono::NaiveDateTime;
use clap::Parser;
use serde_json::Value;

#[derive(Debug, Parser)]
struct Cli {
    /// 输入 JSON 数组文件 (每行为 {"time": "YYYY-MM-DD HH:MM:SS", ...} 的数组)
    #[arg(short, long)]
    input: PathBuf,
    /// 输出过滤后的 JSON 数组文件
    #[arg(short, long)]
    output: PathBuf,
    /// 保留 time >= since 的行 (格式: "YYYY-MM-DD" 或 "YYYY-MM-DD HH:MM:SS")
    #[arg(short, long)]
    since: String,
}

fn parse_time(text: &str) -> Option<NaiveDateTime> {
    let s = text.trim().replace('T', " ").replace('Z', "");
    // 常见 MT5/ver5/ver6 格式
    let fmts = [
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y.%m.%d %H:%M:%S",
        "%Y.%m.%d %H:%M",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d",
        "%Y.%m.%d",
    ];
    for f in fmts {
        if let Ok(dt) = NaiveDateTime::parse_from_str(&s, f) {
            return Some(dt);
        }
        if let Ok(d) = chrono::NaiveDate::parse_from_str(&s, f) {
            return Some(d.and_hms_opt(0, 0, 0)?);
        }
    }
    None
}

fn main() -> anyhow::Result<()> {
    let cli = Cli::parse();

    let since_dt = parse_time(&cli.since)
        .ok_or_else(|| anyhow::anyhow!("cannot parse --since: {}", cli.since))?;

    let raw = fs::read_to_string(&cli.input)?;
    let arr: Vec<Value> = serde_json::from_str(&raw)?;

    let filtered: Vec<&Value> = arr
        .iter()
        .filter(|row| {
            row.get("time")
                .and_then(|v| v.as_str())
                .and_then(parse_time)
                .map(|dt| dt >= since_dt)
                .unwrap_or(false)
        })
        .collect();

    let out = serde_json::to_vec_pretty(&filtered)?;
    fs::write(&cli.output, &out)?;

    println!("filter_rows: {} → {} rows", arr.len(), filtered.len());
    Ok(())
}
