// 分析上下文：只保留 K线/笔/线段 数据。
mod core_ops;

use super::{CBi, CKLine, CSeg, KLineUnit};
use serde::{Deserialize, Serialize};

/// 分析上下文，承载 K线、笔、线段序列数据。
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct AnalysisContext {
    /// K 线单位列表。
    pub klus: Vec<KLineUnit>,
    /// 合并 K 线列表。
    pub klcs: Vec<CKLine>,
    /// 笔列表。
    pub bis: Vec<CBi>,
    /// 线段列表。
    pub segs: Vec<CSeg<CBi>>,
}
