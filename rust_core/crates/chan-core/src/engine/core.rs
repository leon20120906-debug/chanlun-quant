use crate::{
    AnalysisContext, CBi, CSegConfig, ChanConfig, Element, ElementProvider, KLineUnit, SegProvider,
    common::{ChanError, ErrCode, Result, SegType},
    pipeline::{BiFinder, CSegListChan, KLineProcessor, ProcessKluResult},
};
use serde::de::DeserializeOwned;

#[derive(Debug, Clone, Copy)]
pub(crate) struct SegIndexWritebackPlan {
    element_pos: usize,
    seg_id: usize,
}

#[derive(Debug, Default)]
pub(crate) struct SegIndexWritebackScratch {
    updates: Vec<SegIndexWritebackPlan>,
}

pub fn get_seglist_instance<T>(seg_config: CSegConfig, _lv: SegType) -> CSegListChan<T>
where
    T: Element + ElementProvider + SegProvider + Clone + DeserializeOwned,
{
    CSegListChan::new(seg_config, _lv)
}

pub struct ChanEngine {
    pub(crate) ctx: AnalysisContext,
    pub config: ChanConfig,
    pub(crate) bi_finder: BiFinder,
    pub seg_list: CSegListChan<CBi>,
    pub kline_processor: KLineProcessor,
    pub step_calculation: bool,
    pub(crate) last_sure_seg_start_bi_idx: i32,
    pub(crate) seg_index_writeback_scratch: SegIndexWritebackScratch,
}

impl ChanEngine {
    pub fn new(config: ChanConfig) -> Self {
        let ctx = AnalysisContext::default();
        let bi_finder = BiFinder::new(config.bi_config.clone());
        let seg_list = get_seglist_instance(config.seg_config.clone(), SegType::Bi);
        let kline_processor = KLineProcessor::new();

        let mut engine = Self {
            ctx,
            config,
            bi_finder,
            seg_list,
            kline_processor,
            step_calculation: false,
            last_sure_seg_start_bi_idx: -1,
            seg_index_writeback_scratch: SegIndexWritebackScratch::default(),
        };

        engine.step_calculation = engine.need_cal_step_by_step();
        engine
    }

    pub fn context(&self) -> &AnalysisContext {
        &self.ctx
    }

    pub fn context_mut(&mut self) -> &mut AnalysisContext {
        &mut self.ctx
    }

    pub fn last_sure_seg_start_bi_idx(&self) -> i32 {
        self.last_sure_seg_start_bi_idx
    }

    pub fn on_bar(&mut self, klu: &KLineUnit) -> Result<()> {
        let process_result = self
            .kline_processor
            .process_klu(&mut self.ctx, klu.clone())?;

        let cal_virtual = self.step_calculation;
        let bi_changed = match process_result {
            ProcessKluResult::NewKlcCreated {
                new_klc_idx,
                confirmed_klc_idx,
            } => self.bi_finder.update_bi(
                &mut self.ctx,
                confirmed_klc_idx,
                new_klc_idx,
                cal_virtual,
            )?,
            ProcessKluResult::Merged { klc_idx } => {
                if cal_virtual {
                    self.bi_finder
                        .try_add_virtual_bi(&mut self.ctx, klc_idx, true)?
                } else {
                    false
                }
            }
            ProcessKluResult::FirstKlc { klc_idx } => {
                self.bi_finder
                    .update_bi(&mut self.ctx, klc_idx, klc_idx, cal_virtual)?
            }
        };

        if bi_changed && self.step_calculation {
            self.cal_seg_and_zs()?;
        }

        Ok(())
    }

    pub fn cal_seg_and_zs(&mut self) -> Result<()> {
        if !self.step_calculation {
            let last_klc_idx = self.ctx.klcs.len() - 1;
            self.bi_finder
                .try_add_virtual_bi(&mut self.ctx, last_klc_idx, false)?;
        }

        let (new_last_sure_seg, _) = Self::cal_seg::<CBi>(
            &mut self.seg_list,
            &mut self.ctx,
            self.last_sure_seg_start_bi_idx,
            0,
            &mut self.seg_index_writeback_scratch,
        )?;
        self.last_sure_seg_start_bi_idx = new_last_sure_seg;

        Ok(())
    }

    /// Rebuild a stale internal normal-segment suffix after a one-shot caller
    /// has supplied its complete current input. Prefix/streaming callers must
    /// not use this because it intentionally does not preserve historical
    /// first-confirmation timing.
    pub fn rebuild_one_shot_stale_segment_suffix(&mut self) -> Result<bool> {
        let Some(dirty_start_idx) = self
            .seg_list
            .rollback_stale_normal_confirmation_suffix(&mut self.ctx)
        else {
            return Ok(false);
        };
        let (new_last_sure_seg, _) = Self::cal_seg::<CBi>(
            &mut self.seg_list,
            &mut self.ctx,
            self.last_sure_seg_start_bi_idx,
            dirty_start_idx,
            &mut self.seg_index_writeback_scratch,
        )?;
        self.last_sure_seg_start_bi_idx = new_last_sure_seg;
        Ok(true)
    }

    fn cal_seg<T>(
        chan_list: &mut CSegListChan<T>,
        ctx: &mut AnalysisContext,
        last_sure_seg_start_bi_idx: i32,
        dirty_start_idx: usize,
        scratch: &mut SegIndexWritebackScratch,
    ) -> Result<(i32, Option<usize>)>
    where
        T: Element + ElementProvider + SegProvider + Clone + DeserializeOwned,
    {
        chan_list.update(ctx)?;

        let segments = T::get_seg_list(ctx);
        if segments.is_empty() {
            let elements_mut = T::get_element_list_mut(ctx);
            for element in elements_mut.iter_mut() {
                element.set_seg_idx(Some(0));
            }
            return Ok((-1, None));
        }

        scratch.updates.clear();
        let mut new_last_sure_seg_start_bi_idx = -1;
        let mut min_touched_seg_idx: Option<usize> = None;

        {
            let elements = T::get_element_list(ctx);

            if elements.is_empty() {
                return Ok((-1, None));
            }

            let mut bi_idx = elements.len() as i32 - 1;
            let mut cur_seg_idx = segments.len() - 1;
            let lower_bound = dirty_start_idx.min(elements.len().saturating_sub(1)) as i32;

            while bi_idx >= lower_bound {
                let bi_idx_usize = bi_idx as usize;
                let bi = &elements[bi_idx_usize];

                if bi.get_seg_idx().is_some() && bi.idx() < last_sure_seg_start_bi_idx {
                    break;
                }

                let cur_seg = &segments[cur_seg_idx];
                let end_bi = &elements[cur_seg.end_element_id];

                if bi.idx() > end_bi.idx() {
                    scratch.updates.push(SegIndexWritebackPlan {
                        element_pos: bi_idx_usize,
                        seg_id: cur_seg.id + 1,
                    });
                    min_touched_seg_idx = Some(match min_touched_seg_idx {
                        Some(existing) => existing.min(cur_seg_idx),
                        None => cur_seg_idx,
                    });
                    bi_idx -= 1;
                    continue;
                }

                let start_bi = &elements[cur_seg.start_element_id];
                if bi.idx() < start_bi.idx() {
                    if cur_seg_idx > 0 {
                        cur_seg_idx -= 1;
                        continue;
                    } else {
                        return Err(ChanError::Logic(
                            ErrCode::CommonError,
                            format!(
                                "element {} is before the first segment {}, cannot find prior segment",
                                bi.idx(),
                                segments[0].id
                            ),
                        ));
                    }
                }

                scratch.updates.push(SegIndexWritebackPlan {
                    element_pos: bi_idx_usize,
                    seg_id: cur_seg.id,
                });
                min_touched_seg_idx = Some(match min_touched_seg_idx {
                    Some(existing) => existing.min(cur_seg_idx),
                    None => cur_seg_idx,
                });
                bi_idx -= 1;
            }

            for seg_idx in (0..segments.len()).rev() {
                let seg = &segments[seg_idx];
                if seg.is_sure() {
                    let start_bi = &elements[seg.start_element_id];
                    new_last_sure_seg_start_bi_idx = start_bi.idx();
                    break;
                }
            }
        }

        let elements_mut = T::get_element_list_mut(ctx);
        for update in &scratch.updates {
            if update.element_pos < elements_mut.len() {
                elements_mut[update.element_pos].set_seg_idx(Some(update.seg_id));
            }
        }

        Ok((new_last_sure_seg_start_bi_idx, min_touched_seg_idx))
    }
}
