// 统一数据源抽象：所有数据源实现此 trait，引擎与具体来源解耦。
use anyhow::Result;
use chan_core::prelude::*;

mod csv_source;
mod json_source;
mod python_source;
mod yfinance_source;

pub use csv_source::CsvSource;
pub use json_source::JsonSource;
pub use python_source::PythonSource;
pub use yfinance_source::YfinanceSource;

/// 单根 K 线记录（数据源无关的中间表示）
#[derive(Debug, Clone)]
pub struct KlineRecord {
    pub dt: chrono::DateTime<chrono::Utc>,
    pub open: f64,
    pub high: f64,
    pub low: f64,
    pub close: f64,
    pub volume: f64,
}

/// 数据源 trait：迭代产出 K 线记录
pub trait DataSource: Send {
    /// 数据源名称（用于日志/错误信息）
    fn name(&self) -> &str;

    /// 返回数据源中的 K 线总数（如果已知），否则 None
    fn estimated_count(&self) -> Option<usize> {
        None
    }

    /// 迭代所有 K 线记录
    fn read_all(&mut self) -> Result<Vec<KlineRecord>>;
}

/// 从数据源加载并驱动引擎
pub fn run_engine_from_source(
    source: &mut dyn DataSource,
    config: ChanConfig,
    freq: CFreq,
) -> Result<(Vec<KlineRecord>, ChanEngine)> {
    let records = source.read_all()?;
    let mut engine = ChanEngine::new(config);

    for rec in &records {
        let bar = BarData::new(rec.dt, rec.open, rec.high, rec.low, rec.close, rec.volume);
        engine.push_bar(freq, &bar)?;
    }

    Ok((records, engine))
}
