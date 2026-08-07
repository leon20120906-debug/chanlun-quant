use super::*;

impl CBi {
    pub(super) fn element_idx(&self) -> i32 {
        self.idx as i32
    }

    pub(super) fn element_dir(&self) -> Direction {
        self.direction
    }

    pub(super) fn element_is_sure(&self) -> bool {
        self.is_sure
    }

    pub(super) fn element_is_down(&self) -> bool {
        self.direction == Direction::Down
    }

    pub(super) fn element_is_up(&self) -> bool {
        self.direction == Direction::Up
    }

    pub(super) fn element_set_seg_idx(&mut self, idx: Option<usize>) {
        self.seg_idx = idx;
    }

    pub(super) fn element_set_parent_seg_idx(&mut self, idx: Option<usize>) {
        self.parent_seg_idx = idx;
    }

    pub(super) fn element_seg_idx(&self) -> Option<usize> {
        self.seg_idx
    }

    pub(super) fn element_parent_seg_idx(&self) -> Option<usize> {
        self.parent_seg_idx
    }

    pub(super) fn element_next_idx(&self) -> Option<usize> {
        self.next_idx
    }

    pub(super) fn element_set_next_idx(&mut self, idx: Option<usize>) {
        self.next_idx = idx;
        self.detached_next_endpoint = None;
    }
}
