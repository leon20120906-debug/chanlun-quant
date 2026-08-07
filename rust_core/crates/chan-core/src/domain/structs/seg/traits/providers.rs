use super::super::*;

impl ElementProvider for CSeg<CBi> {
    fn get_element_list(ctx: &AnalysisContext) -> &[Self] {
        &ctx.segs
    }

    fn get_element_list_mut(ctx: &mut AnalysisContext) -> &mut Vec<Self> {
        &mut ctx.segs
    }
}
