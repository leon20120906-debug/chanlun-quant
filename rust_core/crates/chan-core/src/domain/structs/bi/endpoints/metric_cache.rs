// 指标缓存接口：集中指标扫描区间、缓存快照读写和重置逻辑。
use super::*;

impl CBi {
    /// 获取指标扫描所需的连续 KLU 区间。
    #[inline(always)]
    pub(crate) fn metric_klu_range(&self, ctx: &AnalysisContext) -> Result<(usize, usize)> {
        if let (Some(begin_idx), Some(end_idx)) = (
            self.endpoint_cache.metric_begin_klu_idx,
            self.endpoint_cache.metric_end_klu_idx,
        ) {
            return Ok((begin_idx, end_idx));
        }

        let begin_klc = ctx.get_kline(self.begin_klc_idx)?;
        let end_klc = ctx.get_kline(self.end_klc_idx)?;
        Ok((begin_klc.klu_start_idx, end_klc.klu_end_idx))
    }

    /// 获取当前笔级指标缓存快照。
    #[inline(always)]
    pub(in crate::domain::structs::bi) fn metric_cache_snapshot(&self) -> BiMetricCache {
        self.metric_cache.get()
    }

    /// 原地更新笔级指标缓存快照。
    #[inline(always)]
    pub(in crate::domain::structs::bi) fn update_metric_cache(
        &self,
        updater: impl FnOnce(&mut BiMetricCache),
    ) {
        let mut cache = self.metric_cache.get();
        updater(&mut cache);
        self.metric_cache.set(cache);
    }

    /// 重置笔级指标缓存。
    pub(in crate::domain::structs::bi) fn reset_metric_cache(&self) {
        self.metric_cache.set(BiMetricCache::default());
    }
}
