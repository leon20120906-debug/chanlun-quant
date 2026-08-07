pub(super) use super::*;

mod endpoint_access;
mod identity;

impl Element for CBi {
    fn idx(&self) -> i32 {
        self.element_idx()
    }

    fn dir(&self) -> Direction {
        self.element_dir()
    }

    fn is_sure(&self) -> bool {
        self.element_is_sure()
    }

    #[inline(always)]
    fn get_begin_val(&self, ctx: &AnalysisContext) -> f64 {
        self.element_get_begin_val(ctx)
    }

    #[inline(always)]
    fn get_end_val(&self, ctx: &AnalysisContext) -> f64 {
        self.element_get_end_val(ctx)
    }

    #[inline(always)]
    fn get_begin_klu<'ctx_lifetime>(
        &self,
        ctx: &'ctx_lifetime AnalysisContext,
    ) -> crate::common::Result<&'ctx_lifetime KLineUnit> {
        self.element_get_begin_klu(ctx)
    }

    #[inline(always)]
    fn endpoint_snapshot(
        &self,
        ctx: &AnalysisContext,
    ) -> crate::common::Result<crate::domain::structs::element::ElementEndpointSnapshot> {
        self.element_endpoint_snapshot(ctx)
    }

    #[inline(always)]
    fn get_end_klu<'ctx_lifetime>(
        &self,
        ctx: &'ctx_lifetime AnalysisContext,
    ) -> crate::common::Result<&'ctx_lifetime KLineUnit> {
        self.element_get_end_klu(ctx)
    }

    #[inline(always)]
    fn high(&self, ctx: &AnalysisContext) -> f64 {
        self.element_high(ctx)
    }

    #[inline(always)]
    fn low(&self, ctx: &AnalysisContext) -> f64 {
        self.element_low(ctx)
    }

    fn is_down(&self) -> bool {
        self.element_is_down()
    }

    fn is_up(&self) -> bool {
        self.element_is_up()
    }

    fn set_seg_idx(&mut self, idx: Option<usize>) {
        self.element_set_seg_idx(idx);
    }

    fn set_parent_seg_idx(&mut self, idx: Option<usize>) {
        self.element_set_parent_seg_idx(idx);
    }

    fn amp(&self, ctx: &AnalysisContext) -> f64 {
        self.element_amp(ctx)
    }

    fn get_klu_cnt(&self, ctx: &AnalysisContext) -> i32 {
        self.element_get_klu_cnt(ctx)
    }

    fn get_seg_idx(&self) -> Option<usize> {
        self.element_seg_idx()
    }

    fn get_parent_seg_idx(&self) -> Option<usize> {
        self.element_parent_seg_idx()
    }

    fn next_idx(&self) -> Option<usize> {
        self.element_next_idx()
    }

    fn set_next_idx(&mut self, idx: Option<usize>) {
        self.element_set_next_idx(idx);
    }
}
