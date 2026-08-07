use super::*;

impl ElementProvider for CBi {
    fn get_element_list(ctx: &AnalysisContext) -> &[Self] {
        &ctx.bis
    }

    fn get_element_list_mut(ctx: &mut AnalysisContext) -> &mut Vec<Self> {
        &mut ctx.bis
    }
}

impl SegProvider for CBi {
    fn get_seg_list(ctx: &AnalysisContext) -> &[CSeg<Self>] {
        &ctx.segs
    }

    fn get_seg_list_mut(ctx: &mut AnalysisContext) -> &mut Vec<CSeg<Self>> {
        &mut ctx.segs
    }
}
