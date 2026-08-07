// Yahoo Finance 数据源：通过 HTTP API 直接下载历史 K 线。
// 支持股票代码如 0700.HK, AAPL, 000001.SZ 等。
use super::{DataSource, KlineRecord};
use anyhow::{Context, Result};

pub struct YfinanceSource {
    symbol: String,
    period: String,   // 1d, 5d, 1mo, 3mo, 6mo, 1y, 2y, 5y, 10y, ytd, max
    interval: String, // 1m, 5m, 15m, 30m, 60m, 1h, 1d, 1wk, 1mo
}

impl YfinanceSource {
    pub fn new(symbol: &str, period: &str, interval: &str) -> Self {
        Self {
            symbol: symbol.to_string(),
            period: period.to_string(),
            interval: interval.to_string(),
        }
    }
}

impl DataSource for YfinanceSource {
    fn name(&self) -> &str {
        "yfinance"
    }

    fn read_all(&mut self) -> Result<Vec<KlineRecord>> {
        let url = format!(
            "https://query1.finance.yahoo.com/v8/finance/chart/{}?period1=0&period2=9999999999&interval={}&range={}",
            self.symbol, self.interval, self.period
        );

        let client = reqwest::blocking::Client::builder()
            .user_agent("Mozilla/5.0")
            .build()?;

        let resp = client.get(&url).send()?;
        let body = resp.text()?;

        let data: serde_json::Value =
            serde_json::from_str(&body).context("Yahoo Finance 返回数据解析失败")?;

        let result = data["chart"]["result"][0]
            .as_object()
            .context("Yahoo Finance 返回数据为空（可能股票代码不存在或无数据）")?;

        let timestamps = result["timestamp"]
            .as_array()
            .context("缺少 timestamp 字段")?;

        let quote = result["indicators"]["quote"][0]
            .as_object()
            .context("缺少 quote 字段")?;

        let opens = quote["open"].as_array();
        let highs = quote["high"].as_array();
        let lows = quote["low"].as_array();
        let closes = quote["close"].as_array();
        let volumes = quote["volume"].as_array();

        let mut records = Vec::with_capacity(timestamps.len());

        for i in 0..timestamps.len() {
            let ts = timestamps[i].as_i64().unwrap_or(0);
            let dt = chrono::DateTime::from_timestamp(ts, 0)
                .unwrap_or_default();

            let open = opens.and_then(|a| a[i].as_f64()).unwrap_or(0.0);
            let high = highs.and_then(|a| a[i].as_f64()).unwrap_or(0.0);
            let low = lows.and_then(|a| a[i].as_f64()).unwrap_or(0.0);
            let close = closes.and_then(|a| a[i].as_f64()).unwrap_or(0.0);
            let volume = volumes.and_then(|a| a[i].as_f64()).unwrap_or(0.0);

            // 跳过空行
            if open == 0.0 && high == 0.0 && low == 0.0 && close == 0.0 {
                continue;
            }

            records.push(KlineRecord {
                dt,
                open,
                high,
                low,
                close,
                volume,
            });
        }

        if records.is_empty() {
            anyhow::bail!("未获取到 {} 的有效 K 线数据 (period={} interval={})", self.symbol, self.period, self.interval);
        }

        Ok(records)
    }
}
