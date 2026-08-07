use std::collections::HashMap;
use serde::{Deserialize, Serialize};

use crate::common::TrendType;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MacdItem {
    pub macd: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct BollItem;

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct KdjItem;

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Metrics {
    pub macd: Option<MacdItem>,
    pub rsi: Option<f64>,
    pub trend: HashMap<TrendType, HashMap<i32, f64>>,
    pub boll: Option<BollItem>,
    pub kdj: Option<KdjItem>,
}
