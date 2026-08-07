use crate::common::Direction;
use crate::{AnalysisContext, KLineUnit};

use super::ElementEndpointSnapshot;

pub trait Element: Sized + std::fmt::Debug {
    fn idx(&self) -> i32;

    fn dir(&self) -> Direction;

    fn is_sure(&self) -> bool;

    fn get_begin_val(&self, ctx: &AnalysisContext) -> f64;

    fn get_end_val(&self, ctx: &AnalysisContext) -> f64;

    fn get_begin_klu<'ctx>(
        &self,
        ctx: &'ctx AnalysisContext,
    ) -> crate::common::Result<&'ctx KLineUnit>;

    fn get_end_klu<'ctx>(&self, ctx: &'ctx AnalysisContext) -> crate::common::Result<&'ctx KLineUnit>;

    fn high(&self, ctx: &AnalysisContext) -> f64;

    fn low(&self, ctx: &AnalysisContext) -> f64;

    #[inline]
    fn endpoint_snapshot(
        &self,
        ctx: &AnalysisContext,
    ) -> crate::common::Result<ElementEndpointSnapshot> {
        let begin_klu = self.get_begin_klu(ctx)?;
        let end_klu = self.get_end_klu(ctx)?;
        Ok(ElementEndpointSnapshot {
            begin_klu_idx: begin_klu.idx,
            end_klu_idx: end_klu.idx,
            high: self.high(ctx),
            low: self.low(ctx),
        })
    }

    fn is_down(&self) -> bool;

    fn is_up(&self) -> bool;

    fn set_seg_idx(&mut self, idx: Option<usize>);

    fn get_seg_idx(&self) -> Option<usize>;

    fn set_parent_seg_idx(&mut self, idx: Option<usize>);

    fn get_parent_seg_idx(&self) -> Option<usize>;

    fn next_idx(&self) -> Option<usize>;

    fn set_next_idx(&mut self, idx: Option<usize>);

    fn amp(&self, ctx: &AnalysisContext) -> f64;

    fn get_klu_cnt(&self, ctx: &AnalysisContext) -> i32;
}
