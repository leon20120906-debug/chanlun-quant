// MACD 指标：集中面积、峰值、半侧面积、差值、斜率与振幅计算。
use super::*;

impl CBi {
    /// 对应 Python `CBi.Cal_MACD_area()`。
    /// 计算 MACD 面积。
    pub fn cal_macd_area(&self, ctx: &AnalysisContext) -> Result<f64> {
        if let Some(cached) = self.metric_cache_snapshot().macd_area {
            return Ok(cached);
        }

        let mut s = 1e-7;
        let begin_klu = self.get_begin_klu(ctx)?;
        let end_klu = self.get_end_klu(ctx)?;

        for klu in &ctx.klus[begin_klu.idx..end_klu.idx + 1] {
            if let Some(macd_item) = &klu.metrics.macd {
                let macd_value = macd_item.macd;
                if (self.is_down() && macd_value < 0.0) || (self.is_up() && macd_value > 0.0) {
                    s += macd_value.abs();
                }
            }
        }

        self.update_metric_cache(|cache| cache.macd_area = Some(s));
        Ok(s)
    }

    /// 对应 Python `CBi.Cal_MACD_peak()`。
    /// 计算 MACD 峰值。
    pub fn cal_macd_peak(&self, ctx: &AnalysisContext) -> Result<f64> {
        if let Some(cached) = self.metric_cache_snapshot().macd_peak {
            return Ok(cached);
        }

        let mut peak = 1e-7;
        let klcs = &ctx.klcs[self.begin_klc_idx..=self.end_klc_idx];

        if self.is_down() {
            for klc in klcs {
                if klc.max_negative_macd_abs > peak {
                    peak = klc.max_negative_macd_abs;
                }
            }
        } else {
            for klc in klcs {
                if klc.max_positive_macd_abs > peak {
                    peak = klc.max_positive_macd_abs;
                }
            }
        }

        self.update_metric_cache(|cache| cache.macd_peak = Some(peak));
        Ok(peak)
    }

    /// 对应 Python `CBi.Cal_MACD_half()`。
    /// 根据 `is_reverse` 决定计算正向还是反向半侧面积。
    pub fn cal_macd_half(&self, ctx: &AnalysisContext, is_reverse: bool) -> Result<f64> {
        if is_reverse {
            self.cal_macd_half_reverse(ctx)
        } else {
            self.cal_macd_half_obverse(ctx)
        }
    }

    /// 对应 Python `CBi.Cal_MACD_half_obverse()`。
    /// 计算 MACD 正向半侧面积。
    pub fn cal_macd_half_obverse(&self, ctx: &AnalysisContext) -> Result<f64> {
        if let Some(cached) = self.metric_cache_snapshot().macd_half_obverse {
            return Ok(cached);
        }

        let mut s = 1e-7;
        let begin_klu = self.get_begin_klu(ctx)?;
        let peak_macd = begin_klu
            .metrics
            .macd
            .as_ref()
            .map(|m| m.macd)
            .unwrap_or(0.0);

        let (_, range_end) = self.metric_klu_range(ctx)?;
        for klu in &ctx.klus[begin_klu.idx..range_end + 1] {
            if let Some(macd_item) = &klu.metrics.macd {
                let macd_value = macd_item.macd;
                if macd_value * peak_macd > 0.0 {
                    s += macd_value.abs();
                } else {
                    break;
                }
            } else {
                break;
            }
        }

        self.update_metric_cache(|cache| cache.macd_half_obverse = Some(s));
        Ok(s)
    }

    /// 对应 Python `CBi.Cal_MACD_half_reverse()`。
    /// 计算 MACD 反向半侧面积。
    pub fn cal_macd_half_reverse(&self, ctx: &AnalysisContext) -> Result<f64> {
        if let Some(cached) = self.metric_cache_snapshot().macd_half_reverse {
            return Ok(cached);
        }

        let mut s = 1e-7;
        let begin_klu = self.get_end_klu(ctx)?;
        let peak_macd = begin_klu
            .metrics
            .macd
            .as_ref()
            .map(|m| m.macd)
            .unwrap_or(0.0);

        let (range_begin, _) = self.metric_klu_range(ctx)?;
        for klu in ctx.klus[range_begin..begin_klu.idx + 1].iter().rev() {
            if let Some(macd_item) = &klu.metrics.macd {
                let macd_value = macd_item.macd;
                if macd_value * peak_macd > 0.0 {
                    s += macd_value.abs();
                } else {
                    break;
                }
            } else {
                break;
            }
        }

        self.update_metric_cache(|cache| cache.macd_half_reverse = Some(s));
        Ok(s)
    }

    /// 对应 Python `CBi.Cal_MACD_diff()`。
    /// 计算 MACD 差值。
    pub fn cal_macd_diff(&self, ctx: &AnalysisContext) -> Result<f64> {
        if let Some(cached) = self.metric_cache_snapshot().macd_diff {
            return Ok(cached);
        }

        let mut max_val = f64::NEG_INFINITY;
        let mut min_val = f64::INFINITY;
        let (start_idx, end_idx) = self.metric_klu_range(ctx)?;

        for klu in &ctx.klus[start_idx..end_idx + 1] {
            if let Some(macd_item) = &klu.metrics.macd {
                let macd_value = macd_item.macd;
                if macd_value > max_val {
                    max_val = macd_value;
                }
                if macd_value < min_val {
                    min_val = macd_value;
                }
            }
        }

        let result = max_val - min_val;
        self.update_metric_cache(|cache| cache.macd_diff = Some(result));
        Ok(result)
    }

    /// 对应 Python `CBi.Cal_MACD_slope()`。
    /// 计算 MACD 斜率。
    pub fn cal_macd_slope(&self, ctx: &AnalysisContext) -> Result<f64> {
        if let Some(cached) = self.metric_cache_snapshot().macd_slope {
            return Ok(cached);
        }

        let begin_klu = self.get_begin_klu(ctx)?;
        let end_klu = self.get_end_klu(ctx)?;

        let result = if self.is_up() {
            if end_klu.high == 0.0 || (end_klu.idx == begin_klu.idx) {
                0.0
            } else {
                (end_klu.high - begin_klu.low)
                    / end_klu.high
                    / ((end_klu.idx - begin_klu.idx + 1) as f64)
            }
        } else if begin_klu.high == 0.0 || (end_klu.idx == begin_klu.idx) {
            0.0
        } else {
            (begin_klu.high - end_klu.low)
                / begin_klu.high
                / ((end_klu.idx - begin_klu.idx + 1) as f64)
        };

        self.update_metric_cache(|cache| cache.macd_slope = Some(result));
        Ok(result)
    }

    /// 对应 Python `CBi.Cal_MACD_amp()`。
    /// 计算 MACD 振幅。
    pub fn cal_macd_amp(&self, ctx: &AnalysisContext) -> Result<f64> {
        if let Some(cached) = self.metric_cache_snapshot().macd_amp {
            return Ok(cached);
        }

        let begin_klu = self.get_begin_klu(ctx)?;
        let end_klu = self.get_end_klu(ctx)?;

        let result = if self.is_down() {
            if begin_klu.high == 0.0 {
                0.0
            } else {
                (begin_klu.high - end_klu.low) / begin_klu.high
            }
        } else if begin_klu.low == 0.0 {
            0.0
        } else {
            (end_klu.high - begin_klu.low) / begin_klu.low
        };

        self.update_metric_cache(|cache| cache.macd_amp = Some(result));
        Ok(result)
    }
}
