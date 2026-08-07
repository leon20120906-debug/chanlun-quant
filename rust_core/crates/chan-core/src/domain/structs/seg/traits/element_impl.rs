use super::super::*;

impl<T: Element + ElementProvider> Element for CSeg<T> {
    fn idx(&self) -> i32 {
        self.id as i32
    }

    fn dir(&self) -> Direction {
        self.dir
    }

    fn is_sure(&self) -> bool {
        self.is_sure
    }

    #[inline(always)]
    fn low(&self, ctx: &AnalysisContext) -> f64 {
        if self.is_down() {
            self.end_endpoint
                .end_klu(ctx)
                .unwrap_or_else(|err| panic!("CSeg({})读取终点低点失败: {}", self.id, err))
                .low
        } else {
            self.start_endpoint
                .begin_klu(ctx)
                .unwrap_or_else(|err| panic!("CSeg({})读取起点低点失败: {}", self.id, err))
                .low
        }
    }

    #[inline(always)]
    fn high(&self, ctx: &AnalysisContext) -> f64 {
        if self.is_up() {
            self.end_endpoint
                .end_klu(ctx)
                .unwrap_or_else(|err| panic!("CSeg({})读取终点高点失败: {}", self.id, err))
                .high
        } else {
            self.start_endpoint
                .begin_klu(ctx)
                .unwrap_or_else(|err| panic!("CSeg({})读取起点高点失败: {}", self.id, err))
                .high
        }
    }

    #[inline(always)]
    fn endpoint_snapshot(
        &self,
        ctx: &AnalysisContext,
    ) -> crate::common::Result<crate::domain::structs::element::ElementEndpointSnapshot> {
        let begin_klu = self.start_endpoint.begin_klu(ctx)?;
        let end_klu = self.end_endpoint.end_klu(ctx)?;
        let (high, low) = if self.is_up() {
            (end_klu.high, begin_klu.low)
        } else {
            (begin_klu.high, end_klu.low)
        };
        Ok(crate::domain::structs::element::ElementEndpointSnapshot {
            begin_klu_idx: begin_klu.idx,
            end_klu_idx: end_klu.idx,
            high,
            low,
        })
    }

    fn is_down(&self) -> bool {
        self.dir == Direction::Down
    }

    fn is_up(&self) -> bool {
        self.dir == Direction::Up
    }

    #[inline(always)]
    fn get_end_val(&self, _ctx: &AnalysisContext) -> f64 {
        self.end_endpoint.end_val
    }

    #[inline(always)]
    fn get_begin_val(&self, _ctx: &AnalysisContext) -> f64 {
        self.start_endpoint.begin_val
    }

    fn amp(&self, ctx: &AnalysisContext) -> f64 {
        (self.get_end_val(ctx) - self.get_begin_val(ctx)).abs()
    }

    #[inline(always)]
    fn get_end_klu<'ctx_lifetime>(
        &self,
        ctx: &'ctx_lifetime AnalysisContext,
    ) -> crate::common::Result<&'ctx_lifetime KLineUnit> {
        self.end_endpoint.end_klu(ctx)
    }

    #[inline(always)]
    fn get_begin_klu<'ctx_lifetime>(
        &self,
        ctx: &'ctx_lifetime AnalysisContext,
    ) -> crate::common::Result<&'ctx_lifetime KLineUnit> {
        self.start_endpoint.begin_klu(ctx)
    }

    fn get_klu_cnt(&self, _ctx: &AnalysisContext) -> i32 {
        let begin_idx = self.start_endpoint.begin_klu_idx;
        let end_idx = self.end_endpoint.end_klu_idx;
        if end_idx < begin_idx {
            0
        } else {
            (end_idx - begin_idx + 1) as i32
        }
    }

    fn set_seg_idx(&mut self, idx: Option<usize>) {
        self.seg_idx = idx;
    }

    fn set_parent_seg_idx(&mut self, idx: Option<usize>) {
        self.parent_seg_idx = idx;
    }

    fn next_idx(&self) -> Option<usize> {
        self.next_idx
    }

    fn set_next_idx(&mut self, idx: Option<usize>) {
        self.next_idx = idx;
    }

    fn get_seg_idx(&self) -> Option<usize> {
        self.seg_idx
    }

    fn get_parent_seg_idx(&self) -> Option<usize> {
        self.parent_seg_idx
    }
}
