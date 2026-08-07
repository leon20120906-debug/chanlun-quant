use super::super::*;

impl<T: Element + ElementProvider> CSeg<T> {
    pub fn update_element_list(
        &mut self,
        ctx: &mut AnalysisContext,
        element_idx1: usize,
        element_idx2: usize,
    ) {
        self.element_list.clear();
        self.attach_parent_seg_to_elements(ctx, element_idx1, element_idx2);
        self.rebuild_element_index_list(ctx, element_idx1, element_idx2);
    }

    fn attach_parent_seg_to_elements(
        &self,
        ctx: &mut AnalysisContext,
        element_idx1: usize,
        element_idx2: usize,
    ) {
        let element_list = T::get_element_list_mut(ctx);
        for element_idx in element_idx1..=element_idx2 {
            if element_idx < element_list.len() {
                element_list[element_idx].set_parent_seg_idx(Some(self.id));
            }
        }
    }

    fn rebuild_element_index_list(
        &mut self,
        ctx: &AnalysisContext,
        element_idx1: usize,
        element_idx2: usize,
    ) {
        let element_list = T::get_element_list(ctx);
        for element_idx in element_idx1..=element_idx2 {
            if element_idx < element_list.len() {
                self.element_list.push(element_idx);
            }
        }
    }
}
