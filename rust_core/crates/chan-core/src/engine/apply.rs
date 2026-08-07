use super::ChanEngine;
use crate::common::Result;
use crate::pipeline::bar_generator::BarData;
use crate::{CFreq, KLineUnit, TradeInfo};

impl ChanEngine {
    pub fn need_cal_step_by_step(&self) -> bool {
        self.config.global_config.trigger_step
    }

    pub fn apply_bar(&mut self, freq: &CFreq, generated_bar: &BarData) -> Result<()> {
        let klu_idx = self.ctx.kline_units_len();
        let mut trade_info = TradeInfo::new();
        trade_info.set_metric("volume", generated_bar.volume);

        let klu = KLineUnit::new(
            klu_idx,
            *freq,
            generated_bar.dt.timestamp_millis(),
            generated_bar.open,
            generated_bar.high,
            generated_bar.low,
            generated_bar.close,
            Some(trade_info),
            true,
        )?;

        self.on_bar(&klu)
    }

    pub fn push_bar(&mut self, freq: CFreq, generated_bar: &BarData) -> Result<()> {
        self.apply_bar(&freq, generated_bar)
    }
}
