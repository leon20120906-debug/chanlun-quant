// 缠论风格分段实现
use crate::{
    AnalysisContext, CSegConfig, Element, ElementProvider, SegProvider, SegReason,
    common::{Direction, Result, SegType},
    domain::SegmentFeatureSequenceEvidence,
};
use serde::de::DeserializeOwned;
use serde::{Deserialize, Serialize};
use std::cell::{Cell, RefCell};

use super::{CEigenFX, seg_list_comm::CSegListComm};

/// 缠论线段列表结构，用于缠论线段计算
/// 严格对齐Python的CSegListChan类
#[derive(Debug)]
pub struct CSegListChan<T>
where
    T: Element + ElementProvider + SegProvider + Clone,
{
    // Python: class CSegListChan(CSegListComm):
    pub seg_list_comm: CSegListComm<T>,
    /// 向上特征序列处理器（用于检测顶分型）
    pub up_feature_tracker: CEigenFX<T>,
    /// 向下特征序列处理器（用于检测底分型）
    pub down_feature_tracker: CEigenFX<T>,
    confirmed_len_cache: Cell<usize>,
    confirmed_len_dirty: Cell<bool>,
    /// restore 热路径复用的线段范围缓冲，避免按元素构造大号临时 pairs。
    restore_range_scratch: RefCell<Vec<(usize, usize, usize)>>,
}

#[derive(Debug, Serialize, Deserialize)]
#[serde(bound(
    serialize = "T: Element + ElementProvider + SegProvider + Serialize",
    deserialize = "T: Element + ElementProvider + SegProvider + serde::de::DeserializeOwned"
))]
struct CSegListChanSerde<T>
where
    T: Element + ElementProvider + SegProvider + Clone,
{
    seg_list_comm: CSegListComm<T>,
    up_feature_tracker: CEigenFX<T>,
    down_feature_tracker: CEigenFX<T>,
    confirmed_len_cache: usize,
    confirmed_len_dirty: bool,
}

impl<T> Clone for CSegListChan<T>
where
    T: Element + ElementProvider + SegProvider + Clone,
{
    fn clone(&self) -> Self {
        Self {
            seg_list_comm: self.seg_list_comm.clone(),
            up_feature_tracker: self.up_feature_tracker.clone(),
            down_feature_tracker: self.down_feature_tracker.clone(),
            confirmed_len_cache: Cell::new(self.confirmed_len_cache.get()),
            confirmed_len_dirty: Cell::new(self.confirmed_len_dirty.get()),
            restore_range_scratch: RefCell::new(Vec::new()),
        }
    }
}

impl<T> CSegListChan<T>
where
    T: Element + ElementProvider + SegProvider + Clone,
{
    fn rebuild_seg_ids(&self, ctx: &mut AnalysisContext) {
        let segs = T::get_seg_list_mut(ctx);
        for (idx, seg) in segs.iter_mut().enumerate() {
            seg.id = idx;
        }
    }
    /// 创建新的缠论线段列表
    /// Python: def __init__(self, seg_config=CSegConfig(), lv=SEG_TYPE.BI):
    ///         super(CSegListChan, self).__init__(seg_config=seg_config, lv=lv)
    pub fn new(seg_config: CSegConfig, lv: SegType) -> Self {
        let seg_list_comm = CSegListComm::new(seg_config, lv);

        Self {
            seg_list_comm,
            up_feature_tracker: CEigenFX::new(Direction::Up, None, Some(lv as usize)),
            down_feature_tracker: CEigenFX::new(Direction::Down, None, Some(lv as usize)),
            confirmed_len_cache: Cell::new(0),
            confirmed_len_dirty: Cell::new(true),
            restore_range_scratch: RefCell::new(Vec::new()),
        }
    }

    fn mark_confirmed_len_dirty(&self) {
        self.confirmed_len_dirty.set(true);
    }

    fn refresh_confirmed_len_cache(&self, ctx: &AnalysisContext) {
        let segs = T::get_seg_list(ctx);
        let confirmed_len = segs
            .iter()
            .rposition(|seg| seg.is_sure)
            .map_or(0, |idx| idx + 1);
        self.confirmed_len_cache.set(confirmed_len);
        self.confirmed_len_dirty.set(false);
    }

    fn confirmed_len(&self, ctx: &AnalysisContext) -> usize {
        if self.confirmed_len_dirty.get() {
            self.refresh_confirmed_len_cache(ctx);
        }
        self.confirmed_len_cache.get()
    }

    fn recorded_feature_indices_are_sure(
        ctx: &AnalysisContext,
        stroke_indices: &[usize],
        last_evidence_stroke_idx: Option<usize>,
    ) -> bool {
        let Some(last_idx) = last_evidence_stroke_idx else {
            return false;
        };
        !stroke_indices.is_empty()
            && stroke_indices
                .iter()
                .chain(std::iter::once(&last_idx))
                .all(|idx| {
                    T::get_element_list(ctx)
                        .get(*idx)
                        .is_some_and(Element::is_sure)
                })
    }

    /// Roll back the earliest internal normal segment whose original feature
    /// evidence was complete except for then-unconfirmed strokes that are all
    /// confirmed in the current full input. The caller must run the native
    /// segment calculation after this rollback; this method never promotes a
    /// segment by assigning `is_sure` directly.
    pub(crate) fn rollback_stale_normal_confirmation_suffix(
        &mut self,
        ctx: &mut AnalysisContext,
    ) -> Option<usize> {
        let candidate = {
            let segs = T::get_seg_list(ctx);
            segs.iter().enumerate().find_map(|(seg_idx, seg)| {
                if seg_idx == 0
                    || seg_idx + 1 >= segs.len()
                    || seg.reason != SegReason::Normal
                    || seg.is_sure
                    || !segs[seg_idx - 1].is_sure
                    || seg.end_element_id.saturating_sub(seg.start_element_id) < 2
                {
                    return None;
                }
                let evidence = seg.feature_sequence_evidence.as_ref()?;
                if evidence.can_be_end != Some(true)
                    || evidence.all_strokes_sure
                    || !evidence.third_stroke_sure
                    || !evidence.actual_break_satisfied
                    || evidence.third_stroke_idx.is_none()
                    || evidence.elements.iter().any(Option::is_none)
                    || !Self::recorded_feature_indices_are_sure(
                        ctx,
                        &evidence.stroke_indices,
                        evidence.last_evidence_stroke_idx,
                    )
                {
                    return None;
                }
                let reversal_evidence_is_complete = evidence.reversal_evidence.iter().all(|node| {
                    node.can_be_end == Some(true)
                        && node.all_strokes_sure
                        && node.third_stroke_sure
                        && node.actual_break_satisfied
                        && node.third_stroke_idx.is_some()
                        && node.elements.iter().all(Option::is_some)
                        && Self::recorded_feature_indices_are_sure(
                            ctx,
                            &node.stroke_indices,
                            node.last_evidence_stroke_idx,
                        )
                });
                reversal_evidence_is_complete.then_some((seg_idx, seg.start_element_id))
            })
        };
        let (seg_idx, start_element_id) = candidate?;

        for element in T::get_element_list_mut(ctx)
            .iter_mut()
            .skip(start_element_id)
        {
            element.set_seg_idx(None);
            element.set_parent_seg_idx(None);
        }
        let segs = T::get_seg_list_mut(ctx);
        segs.truncate(seg_idx);
        if let Some(last_retained) = segs.last_mut() {
            last_retained.set_next_idx(None);
        }
        self.rebuild_seg_ids(ctx);
        self.mark_confirmed_len_dirty();
        Some(start_element_id)
    }

    /// 初始化缠论线段列表
    /// Python: def do_init(self):
    ///         # 删除末尾不确定的线段
    ///         while len(self) and not self.lst[-1].is_sure:
    ///             _seg = self[-1]
    ///             for bi in _seg.bi_list:
    ///                 bi.parent_seg = None
    ///             if _seg.pre:
    ///                 _seg.pre.next = None
    ///             self.lst.pop()
    ///         if len(self):
    ///             assert self.lst[-1].eigen_fx and self.lst[-1].eigen_fx.ele[-1]
    ///             if not self.lst[-1].eigen_fx.ele[-1].lst[-1].is_sure:
    ///                 # 如果确定线段的分形的第三元素包含不确定笔，也需要重新算，不然线段分形元素的高低点可能不对
    ///                 self.lst.pop()
    pub fn do_init(&mut self, ctx: &mut AnalysisContext) {
        self.mark_confirmed_len_dirty();
        // 删除末尾不确定的线段
        loop {
            // 1. 检查是否有需要删除的线段
            let pending_remove = {
                let segs = T::get_seg_list(ctx);
                if segs.is_empty() || segs.last().unwrap().is_sure {
                    None
                } else {
                    let last_seg_idx = segs.len() - 1;
                    let last_seg = &segs[last_seg_idx];
                    Some((last_seg.start_element_id, last_seg.end_element_id))
                }
            };

            // 如果不需要删除线段，跳出循环
            let Some((start_idx, end_idx)) = pending_remove else {
                break;
            };

            // 2. 清除所有元素的父线段引用
            for element_id in start_idx..=end_idx {
                let elements = T::get_element_list_mut(ctx);
                if element_id < elements.len() {
                    elements[element_id].set_seg_idx(None);
                    elements[element_id].set_parent_seg_idx(None);
                }
            }

            // 3. 删除不确定的线段
            let segs = T::get_seg_list_mut(ctx);
            segs.pop();
        }

        // 检查最后一个线段的特征序列
        let should_pop = {
            let segs = T::get_seg_list(ctx);
            if segs.is_empty() {
                false
            } else {
                let last_seg = &segs[segs.len() - 1];
                if self.seg_list_comm.lv == SegType::Seg {
                    if !last_seg.is_sure {
                        false
                    } else if last_seg.last_eigen_third_element_idx.is_some() {
                        !last_seg.last_eigen_third_was_sure
                    } else {
                        false
                    }
                } else if let Some(third_idx) = last_seg.last_eigen_third_element_idx {
                    third_idx < T::get_element_list(ctx).len()
                        && !T::get_element_list(ctx)[third_idx].is_sure()
                } else {
                    false
                }
            }
        };

        // 根据前面的检查结果决定是否弹出最后一个线段
        if should_pop {
            let segs = T::get_seg_list_mut(ctx);
            if !segs.is_empty() {
                segs.pop();
            }
        }
    }

    /// 更新线段列表
    /// Python: def update(self, bi_lst: CBiList):
    ///         self.do_init()
    ///         if len(self) == 0:
    ///             self.cal_seg_sure(bi_lst, begin_idx=0)
    ///         else:
    ///             self.cal_seg_sure(bi_lst, begin_idx=self[-1].end_bi.idx+1)
    ///         self.collect_left_seg(bi_lst)
    pub fn update(&mut self, ctx: &mut AnalysisContext) -> Result<()> {
        self.mark_confirmed_len_dirty();
        self.do_init(ctx);

        let segs = T::get_seg_list(ctx);
        if segs.is_empty() {
            self.cal_seg_sure(ctx, 0)?;
        } else {
            let last_seg_idx = segs.len() - 1;
            let last_seg = &segs[last_seg_idx];
            let last_seg_end_bi_idx = last_seg.end_element_id;

            // 获取结束元素的idx属性
            let elements = T::get_element_list(ctx);
            if last_seg_end_bi_idx < elements.len() {
                let last_seg_end_bi = &elements[last_seg_end_bi_idx];
                let begin_idx = last_seg_end_bi.idx() as usize + 1;

                self.cal_seg_sure(ctx, begin_idx)?;
            }
        }

        self.seg_list_comm.collect_left_seg(ctx)?;

        self.refresh_confirmed_len_cache(ctx);
        Ok(())
    }

    /// 计算确定线段
    fn cal_seg_sure(&mut self, ctx: &mut AnalysisContext, begin_idx: usize) -> Result<()> {
        self.mark_confirmed_len_dirty();
        // 严格对齐 Python 实现 - 创建新的特征序列处理器
        // 完全重置特征序列跟踪器，避免状态残留
        let lv = self.seg_list_comm.lv as usize;
        self.up_feature_tracker = CEigenFX::new(Direction::Up, None, Some(lv));
        self.down_feature_tracker = CEigenFX::new(Direction::Down, None, Some(lv));

        // 获取最后一个线段的方向 - 对齐 Python: last_seg_dir = None if len(self) == 0 else self[-1].dir
        let mut last_seg_dir = {
            let segs = T::get_seg_list(ctx);
            if segs.is_empty() {
                None
            } else {
                Some(segs.last().unwrap().dir)
            }
        };

        // 使用静态方法获取元素列表长度
        let elements_count = T::get_element_list(ctx).len();

        // 遍历从begin_idx开始的所有元素 - 对齐 Python: for bi in bi_lst[begin_idx:]
        for i in begin_idx..elements_count {
            // 使用静态方法获取元素
            let bi = &T::get_element_list(ctx)[i];
            let bi_direction = bi.dir();

            // 跟踪哪个特征序列形成了分型 - 对齐 Python: fx_eigen = None
            let mut fx_eigen = None;

            // 处理下降笔与上一段线段方向关系 - 对齐 Python: if bi.is_down() and last_seg_dir != BI_DIR.UP
            if bi_direction == Direction::Down && last_seg_dir != Some(Direction::Up) {
                // 尝试添加到上升特征序列 - 对齐 Python: if up_eigen.add(bi)
                if self.up_feature_tracker.add(bi, ctx)? {
                    // 对齐 Python: fx_eigen = up_eigen
                    fx_eigen = Some(Direction::Up);
                }
            }
            // 处理上升笔与上一段线段方向关系 - 对齐 Python: elif bi.is_up() and last_seg_dir != BI_DIR.DOWN
            else if bi_direction == Direction::Up && last_seg_dir != Some(Direction::Down) {
                // 尝试添加到下降特征序列 - 对齐 Python: if down_eigen.add(bi)
                if self.down_feature_tracker.add(bi, ctx)? {
                    // 对齐 Python: fx_eigen = down_eigen
                    fx_eigen = Some(Direction::Down);
                }
            }

            // 关键部分: 处理第一段方向确定逻辑 - 对齐 Python: if len(self) == 0:
            if T::get_seg_list(ctx).is_empty() {
                // 下面是精确匹配 Python 实现的复杂逻辑

                // 对齐 Python: if up_eigen.ele[1] is not None and bi.is_down()
                let up_has_second = self.up_feature_tracker.ele[1].is_some();
                if up_has_second && bi_direction == Direction::Down {
                    // 对齐 Python: last_seg_dir = BI_DIR.DOWN
                    last_seg_dir = Some(Direction::Down);
                    // 对齐 Python: down_eigen.clear()
                    self.down_feature_tracker.clear();
                }
                // 对齐 Python: elif down_eigen.ele[1] is not None and bi.is_up()
                else if self.down_feature_tracker.ele[1].is_some()
                    && bi_direction == Direction::Up
                {
                    // 对齐 Python: up_eigen.clear()
                    self.up_feature_tracker.clear();
                    // 对齐 Python: last_seg_dir = BI_DIR.UP
                    last_seg_dir = Some(Direction::Up);
                }

                // 特殊情况下重置方向 - 对齐 Python:
                // if up_eigen.ele[1] is None and last_seg_dir == BI_DIR.DOWN and bi.dir == BI_DIR.DOWN:
                //     last_seg_dir = None
                let reset_down = !up_has_second
                    && last_seg_dir == Some(Direction::Down)
                    && bi_direction == Direction::Down;
                let reset_up = self.down_feature_tracker.ele[1].is_none()
                    && last_seg_dir == Some(Direction::Up)
                    && bi_direction == Direction::Up;
                if reset_down || reset_up {
                    last_seg_dir = None;
                }
            }

            // 如果有特征序列形成分型 - 对齐 Python: if fx_eigen:
            if let Some(direction) = fx_eigen {
                // 处理特征序列 - 对齐 Python: self.treat_fx_eigen(fx_eigen, bi_lst)
                self.treat_fx_eigen(&direction, ctx)?;
                // 对齐 Python: break
                break;
            }
        }

        Ok(())
    }

    /// 处理特征序列 - 严格对齐Python的treat_fx_eigen方法
    fn treat_fx_eigen(&mut self, direction: &Direction, ctx: &mut AnalysisContext) -> Result<()> {
        // 根据方向选择对应的特征序列处理器
        let (test_option, end_bi_idx, all_bi_sure) = match direction {
            Direction::Up => {
                let test_result = self.up_feature_tracker.can_be_end(ctx)?;
                let idx = self.up_feature_tracker.get_peak_bi_idx(ctx)?;
                let all_sure = self.up_feature_tracker.all_bi_is_sure(ctx);
                (test_result, idx, all_sure)
            }
            Direction::Down => {
                let test_result = self.down_feature_tracker.can_be_end(ctx)?;
                let idx = self.down_feature_tracker.get_peak_bi_idx(ctx)?;
                let all_sure = self.down_feature_tracker.all_bi_is_sure(ctx);
                (test_result, idx, all_sure)
            }
        };

        // 严格对齐Python: if _test in [True, None]
        // Python中，当can_be_end返回True或None时，都会进入这个分支
        // 在Rust中，我们通过检查Option<bool>是None或Some(true)来实现
        if test_option == Some(true) || test_option.is_none() {
            // 对应Python: is_true = _test is not None
            let is_true = test_option.is_some(); // 是否为Some，对应Python的_test is not None

            // 对应Python: is_sure = is_true and fx_eigen.all_bi_is_sure()
            let is_sure = is_true && all_bi_sure;

            // 严格对齐 Python: 无条件 add_new_seg，不跳过 unsure 段
            // Python 中 do_init() 会在下次 update 时统一清理尾部 unsure 段，
            // 提前跳过会导致段序列索引偏移，造成与 ver5 输出不一致。
            let add_success = self.seg_list_comm.add_new_seg(
                ctx,
                end_bi_idx,
                is_sure,
                None,
                true,
                SegReason::Normal,
            )?;

            if !add_success {
                self.cal_seg_sure(ctx, end_bi_idx + 1)?;
                return Ok(());
            }

            // 保存本次 `can_be_end` 实际消费的特征序列快照；不重跑或推导分段判定。
            let tracker = match direction {
                Direction::Up => &self.up_feature_tracker,
                Direction::Down => &self.down_feature_tracker,
            };
            let primary = tracker.evidence_snapshot(ctx, test_option);
            let third_idx = primary.third_stroke_idx;
            let third_is_sure = primary.third_stroke_sure;
            let evidence = SegmentFeatureSequenceEvidence {
                direction: primary.direction,
                elements: primary.elements,
                stroke_indices: primary.stroke_indices,
                last_evidence_stroke_idx: primary.last_evidence_stroke_idx,
                can_be_end: primary.can_be_end,
                all_strokes_sure: primary.all_strokes_sure,
                third_stroke_idx: primary.third_stroke_idx,
                third_stroke_sure: primary.third_stroke_sure,
                actual_break_satisfied: primary.actual_break_satisfied,
                reversal_evidence: tracker.last_reversal_evidence.clone(),
            };

            if let Some(last_seg) = T::get_seg_list_mut(ctx).last_mut() {
                last_seg.last_eigen_third_element_idx = third_idx;
                last_seg.last_eigen_third_was_sure = third_is_sure;
                last_seg.feature_sequence_evidence = Some(evidence);
            }

            // 对应Python: if is_true
            if is_true {
                // 继续处理后续元素
                self.cal_seg_sure(ctx, end_bi_idx + 1)?;
            }
        } else {
            // 对应Python: self.cal_seg_sure(bi_lst, fx_eigen.lst[1].idx)
            // 获取对应特征序列的第二个元素的索引
            let second_element_idx = match direction {
                Direction::Up => {
                    if self.up_feature_tracker.lst.len() > 1 {
                        Some(self.up_feature_tracker.lst[1])
                    } else {
                        None
                    }
                }
                Direction::Down => {
                    if self.down_feature_tracker.lst.len() > 1 {
                        Some(self.down_feature_tracker.lst[1])
                    } else {
                        None
                    }
                }
            };

            if let Some(idx) = second_element_idx {
                self.cal_seg_sure(ctx, idx)?;
            }
        }

        Ok(())
    }
}

impl<T> Serialize for CSegListChan<T>
where
    T: Element + ElementProvider + SegProvider + Clone + DeserializeOwned + Serialize,
{
    fn serialize<S>(&self, serializer: S) -> std::result::Result<S::Ok, S::Error>
    where
        S: serde::Serializer,
    {
        let helper = CSegListChanSerde {
            seg_list_comm: self.seg_list_comm.clone(),
            up_feature_tracker: self.up_feature_tracker.clone(),
            down_feature_tracker: self.down_feature_tracker.clone(),
            confirmed_len_cache: self.confirmed_len_cache.get(),
            confirmed_len_dirty: self.confirmed_len_dirty.get(),
        };
        helper.serialize(serializer)
    }
}

impl<'de, T> Deserialize<'de> for CSegListChan<T>
where
    T: Element + ElementProvider + SegProvider + Clone + DeserializeOwned + Serialize,
{
    fn deserialize<D>(deserializer: D) -> std::result::Result<Self, D::Error>
    where
        D: serde::Deserializer<'de>,
    {
        let helper = CSegListChanSerde::<T>::deserialize(deserializer)?;
        Ok(Self {
            seg_list_comm: helper.seg_list_comm,
            up_feature_tracker: helper.up_feature_tracker,
            down_feature_tracker: helper.down_feature_tracker,
            confirmed_len_cache: Cell::new(helper.confirmed_len_cache),
            confirmed_len_dirty: Cell::new(helper.confirmed_len_dirty),
            restore_range_scratch: RefCell::new(Vec::new()),
        })
    }
}
