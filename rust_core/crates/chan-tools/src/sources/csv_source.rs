// CSV 文件数据源
use super::{DataSource, KlineRecord};
use anyhow::{Context, Result};

pub struct CsvSource {
    path: std::path::PathBuf,
    limit: usize,
}

impl CsvSource {
    pub fn new(path: std::path::PathBuf, limit: usize) -> Self {
        Self { path, limit }
    }
}

impl DataSource for CsvSource {
    fn name(&self) -> &str {
        "csv"
    }

    fn read_all(&mut self) -> Result<Vec<KlineRecord>> {
        let mut reader = csv::Reader::from_path(&self.path)
            .with_context(|| format!("无法打开 CSV 文件: {}", self.path.display()))?;

        let mut records = Vec::new();
        for result in reader.records() {
            if self.limit > 0 && records.len() >= self.limit {
                break;
            }
            let record = result?;
            let dt = chrono::NaiveDateTime::parse_from_str(&record[0], "%Y-%m-%d %H:%M:%S")
                .with_context(|| format!("时间格式错误: {}", &record[0]))?
                .and_utc();
            records.push(KlineRecord {
                dt,
                open: record[1].parse::<f64>()?,
                high: record[2].parse::<f64>()?,
                low: record[3].parse::<f64>()?,
                close: record[4].parse::<f64>()?,
                volume: record.get(5).and_then(|v| v.parse().ok()).unwrap_or(0.0),
            });
        }
        Ok(records)
    }

    fn estimated_count(&self) -> Option<usize> {
        if self.limit > 0 {
            Some(self.limit)
        } else {
            None
        }
    }
}
