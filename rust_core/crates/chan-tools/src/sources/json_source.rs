// JSON 数据源：支持文件或 stdin（"-"），每行一个 JSON 对象。
// 格式: {"time":"2024-01-01 09:30:00","open":100.0,"high":101.0,"low":99.0,"close":100.5,"volume":1000}
use super::{DataSource, KlineRecord};
use anyhow::{Context, Result};
use std::io::{BufRead, BufReader, Read};

pub struct JsonSource {
    reader: Box<dyn BufRead + Send>,
    name: String,
}

impl JsonSource {
    /// 从文件路径创建（"-" 表示 stdin）
    pub fn new(path: &str) -> Result<Self> {
        if path == "-" {
            Ok(Self {
                reader: Box::new(BufReader::new(std::io::stdin())),
                name: "stdin".to_string(),
            })
        } else {
            let file = std::fs::File::open(path)
                .with_context(|| format!("无法打开 JSON 文件: {}", path))?;
            Ok(Self {
                reader: Box::new(BufReader::new(file)),
                name: format!("json:{}", path),
            })
        }
    }

    /// 从任意 Read 创建（用于管道测试）
    pub fn from_reader<R: Read + Send + 'static>(reader: R, label: &str) -> Self {
        Self {
            reader: Box::new(BufReader::new(reader)),
            name: label.to_string(),
        }
    }
}

fn parse_time(s: &str) -> Result<chrono::DateTime<chrono::Utc>> {
    // 尝试多种时间格式
    let s = s.trim();
    let formats = [
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
    ];
    for fmt in &formats {
        if let Ok(dt) = chrono::NaiveDateTime::parse_from_str(s, fmt) {
            return Ok(dt.and_utc());
        }
    }
    // 尝试 ISO8601
    if let Ok(dt) = chrono::DateTime::parse_from_rfc3339(s) {
        return Ok(dt.with_timezone(&chrono::Utc));
    }
    anyhow::bail!("无法解析时间: {}", s)
}

impl DataSource for JsonSource {
    fn name(&self) -> &str {
        &self.name
    }

    fn read_all(&mut self) -> Result<Vec<KlineRecord>> {
        let mut records = Vec::new();
        for line_result in self.reader.by_ref().lines() {
            let line = line_result?;
            let line = line.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }

            // 支持两种格式：
            // 1. 单行 JSON 数组: [{"time":...}, ...]
            // 2. 逐行 JSON 对象: {"time":...}

            if line.starts_with('[') {
                // 整个文件是 JSON 数组
                let items: Vec<serde_json::Value> = serde_json::from_str(&line)?;
                for item in items {
                    records.push(parse_record(&item)?);
                }
                // 数组在一行内，读完就结束
                break;
            } else {
                let item: serde_json::Value = serde_json::from_str(line)?;
                records.push(parse_record(&item)?);
            }
        }
        Ok(records)
    }
}

fn parse_record(item: &serde_json::Value) -> Result<KlineRecord> {
    let time = item
        .get("time")
        .or_else(|| item.get("datetime"))
        .or_else(|| item.get("t"))
        .and_then(|v| v.as_str())
        .context("缺少 time/datetime/t 字段")?;

    let dt = parse_time(time)?;

    Ok(KlineRecord {
        dt,
        open: item.get("open").and_then(|v| v.as_f64()).unwrap_or(0.0),
        high: item.get("high").and_then(|v| v.as_f64()).unwrap_or(0.0),
        low: item.get("low").and_then(|v| v.as_f64()).unwrap_or(0.0),
        close: item.get("close").and_then(|v| v.as_f64()).unwrap_or(0.0),
        volume: item
            .get("volume")
            .or_else(|| item.get("vol"))
            .and_then(|v| v.as_f64())
            .unwrap_or(0.0),
    })
}
