// 线段结构定义：集中承载正式字段，不混入构造和校验流程。
use super::{AnalysisContext, Direction, Element, ElementProvider, KLineUnit, PhantomData, Result, SegReason};
use crate::common::{ErrCode, FxType};
use serde::{Deserialize, Serialize};

/// 线段端点事实：保存构段时端点元素给出的稳定端点信息。
///
/// Python 直接保存 `start_bi/end_bi` 对象引用；Rust 不做自引用结构，
/// 因此在线段内保存端点事实，避免后续尾部列表裁剪后再反查元素。
#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub(crate) struct CSegEndpoint {
    /// 端点元素自身的业务索引，对应 Python `idx`。
    pub(crate) element_idx: i32,
    /// 端点元素起始 KLU 索引。
    pub(crate) begin_klu_idx: usize,
    /// 端点元素结束 KLU 索引。
    pub(crate) end_klu_idx: usize,
    /// 端点元素起点值。
    pub(crate) begin_val: f64,
    /// 端点元素终点值。
    pub(crate) end_val: f64,
}

impl CSegEndpoint {
    /// 从正式元素生成端点事实。
    pub(crate) fn from_element<T: Element>(ctx: &AnalysisContext, element: &T) -> Result<Self> {
        let begin_klu_idx = element.get_begin_klu(ctx)?.idx;
        let end_klu_idx = element.get_end_klu(ctx)?.idx;
        Ok(Self {
            element_idx: element.idx(),
            begin_klu_idx,
            end_klu_idx,
            begin_val: element.get_begin_val(ctx),
            end_val: element.get_end_val(ctx),
        })
    }

    /// 读取端点起始 KLU。
    pub(crate) fn begin_klu<'ctx>(&self, ctx: &'ctx AnalysisContext) -> Result<&'ctx KLineUnit> {
        self.read_klu(ctx, self.begin_klu_idx, "begin_klu_idx")
    }

    /// 读取端点结束 KLU。
    pub(crate) fn end_klu<'ctx>(&self, ctx: &'ctx AnalysisContext) -> Result<&'ctx KLineUnit> {
        self.read_klu(ctx, self.end_klu_idx, "end_klu_idx")
    }

    /// 读取 KLU，越界时返回清晰的主路径错误。
    fn read_klu<'ctx>(
        &self,
        ctx: &'ctx AnalysisContext,
        klu_idx: usize,
        label: &str,
    ) -> Result<&'ctx KLineUnit> {
        ctx.klus.get(klu_idx).ok_or_else(|| {
            crate::common::ChanError::Logic(
                ErrCode::ElementIndexOutOfBounds,
                format!(
                    "线段端点{}({})超出了klus长度({})",
                    label,
                    klu_idx,
                    ctx.klus.len()
                ),
            )
        })
    }
}

/// 单个特征序列元素在正式判定当下的不可变快照。
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FeatureSequenceElementEvidence {
    pub start_index: usize,
    pub end_index: usize,
    pub time_begin: usize,
    pub time_end: usize,
    pub high: f64,
    pub low: f64,
    pub fx: FxType,
    pub gap: bool,
}

/// 一次实际特征序列求值的快照。反向 case2 递归证据以有序列表保存，
/// 避免在持久化数据里递归嵌套整个处理器状态。
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FeatureSequenceNodeEvidence {
    pub direction: Direction,
    pub elements: [Option<FeatureSequenceElementEvidence>; 3],
    pub stroke_indices: Vec<usize>,
    pub last_evidence_stroke_idx: Option<usize>,
    pub can_be_end: Option<bool>,
    pub all_strokes_sure: bool,
    pub third_stroke_idx: Option<usize>,
    pub third_stroke_sure: bool,
    pub actual_break_satisfied: bool,
}

/// 线段创建时实际使用的主特征序列及 case2 反向见证。
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SegmentFeatureSequenceEvidence {
    pub direction: Direction,
    pub elements: [Option<FeatureSequenceElementEvidence>; 3],
    pub stroke_indices: Vec<usize>,
    pub last_evidence_stroke_idx: Option<usize>,
    pub can_be_end: Option<bool>,
    pub all_strokes_sure: bool,
    pub third_stroke_idx: Option<usize>,
    pub third_stroke_sure: bool,
    pub actual_break_satisfied: bool,
    pub reversal_evidence: Vec<FeatureSequenceNodeEvidence>,
}

/// 线段数据结构：由元素 T（笔）计算得到的线段。
/// 对应 `pychan/Seg/Seg.py` 的 `CSeg(Generic[LINE_TYPE])`。
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(bound(
    serialize = "T: Element + ElementProvider",
    deserialize = "T: Element + ElementProvider + serde::de::DeserializeOwned"
))]
pub struct CSeg<T: Element + ElementProvider> {
    /// 线段索引（对应 Python 的 idx）。
    pub id: usize,
    /// 起始元素索引（对应 Python 的 start_bi）。
    pub start_element_id: usize,
    /// 结束元素索引（对应 Python 的 end_bi）。
    pub end_element_id: usize,
    /// 起点端点事实，对齐 Python 保存 `start_bi` 引用后的读取语义。
    pub(crate) start_endpoint: CSegEndpoint,
    /// 终点端点事实，对齐 Python 保存 `end_bi` 引用后的读取语义。
    pub(crate) end_endpoint: CSegEndpoint,
    /// 是否为确定线段。
    pub is_sure: bool,
    /// 线段方向。
    pub dir: Direction,
    /// 线段覆盖的元素索引列表（对应 Python `bi_list`）。
    pub element_list: Vec<usize>,
    /// 线段生成原因/类型。
    pub reason: SegReason,
    /// 上级线段索引（线段的线段用 — 保留以兼容泛型）。
    pub seg_idx: Option<usize>,
    /// 父线段索引。
    pub parent_seg_idx: Option<usize>,
    /// 链式 next 索引。
    pub next_idx: Option<usize>,
    /// 线段内部元素是否全部确认。
    pub ele_inside_is_sure: bool,
    /// 特征序列第三元素的结束索引（用于 `do_init` 的最小信息）。
    pub last_eigen_third_element_idx: Option<usize>,
    /// 生成线段时第三元素尾部是否确认（对齐 Python 引用语义）。
    pub last_eigen_third_was_sure: bool,
    /// 生成线段时实际参与 `can_be_end` 的特征序列证据；旧状态缺失时保守为 None。
    #[serde(default)]
    pub feature_sequence_evidence: Option<SegmentFeatureSequenceEvidence>,
    /// 泛型占位，保持 `T` 的类型语义。
    #[serde(skip)]
    pub(super) _phantom: PhantomData<T>,
}

impl<T: Element + ElementProvider> CSeg<T> {
    /// 返回线段编号，对齐 Python `self.idx`。
    #[inline(always)]
    pub fn idx(&self) -> i32 {
        self.id as i32
    }

    /// 返回线段方向。
    #[inline(always)]
    pub fn dir(&self) -> Direction {
        self.dir
    }

    /// 返回线段是否确定。
    #[inline(always)]
    pub fn is_sure(&self) -> bool {
        self.is_sure
    }

    /// 判断线段是否向下。
    #[inline(always)]
    pub fn is_down(&self) -> bool {
        self.dir == Direction::Down
    }

    /// 判断线段是否向上。
    #[inline(always)]
    pub fn is_up(&self) -> bool {
        self.dir == Direction::Up
    }

    /// 写入后继索引。
    #[inline(always)]
    pub fn set_next_idx(&mut self, idx: Option<usize>) {
        self.next_idx = idx;
    }

    /// 返回后继索引。
    #[inline(always)]
    pub fn next_idx(&self) -> Option<usize> {
        self.next_idx
    }

    /// 读取终点元素的起始 KLU，对齐 Python `seg.end_bi.get_begin_klu()`。
    pub(crate) fn end_element_begin_klu<'ctx>(
        &self,
        ctx: &'ctx AnalysisContext,
    ) -> Result<&'ctx KLineUnit> {
        self.end_endpoint.begin_klu(ctx)
    }
}
