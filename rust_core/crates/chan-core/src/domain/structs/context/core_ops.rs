// AnalysisContext 核心数据读写：KLC/笔 基础访问。
use super::{AnalysisContext, CKLine};
use crate::common::{ChanError, ErrCode, Result};
use crate::CBi;

impl AnalysisContext {
    /// 获取指定索引的合并 K 线（越界时抛出逻辑错误）。
    pub fn get_kline(&self, idx: usize) -> Result<&CKLine> {
        self.klcs.get(idx).ok_or_else(|| {
            ChanError::Logic(
                ErrCode::CommonError,
                format!(
                    "K线索引越界: {} (klcs_len={}, bis_len={}, segs_len={})",
                    idx,
                    self.klcs.len(),
                    self.bis.len(),
                    self.segs.len()
                ),
            )
        })
    }

    /// 获取笔列表长度。
    pub fn bis_len(&self) -> usize {
        self.bis.len()
    }

    /// 添加一个笔。
    pub fn add_bi(&mut self, bi: CBi) {
        self.bis.push(bi);
    }

    /// 获取 K 线单位列表长度。
    pub fn kline_units_len(&self) -> usize {
        self.klus.len()
    }
}
