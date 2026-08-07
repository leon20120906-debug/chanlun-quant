use crate::{AnalysisContext, CSeg};

use super::Element;

pub trait ElementProvider
where
    Self: Element,
{
    fn get_element_list(ctx: &AnalysisContext) -> &[Self];

    fn get_element_list_mut(ctx: &mut AnalysisContext) -> &mut Vec<Self>;
}

pub trait SegProvider
where
    Self: Element + ElementProvider,
{
    fn get_seg_list(ctx: &AnalysisContext) -> &[CSeg<Self>];

    fn get_seg_list_mut(ctx: &mut AnalysisContext) -> &mut Vec<CSeg<Self>>;
}
