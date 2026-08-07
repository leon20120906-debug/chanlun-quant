from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ..chan_core.Common.CEnum import BI_DIR

_COMPLEX_CENTER_MIN_SEG_COUNT = 4


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _ranges_overlap(
    *,
    low_a: float,
    high_a: float,
    low_b: float,
    high_b: float,
) -> bool:
    return min(float(high_a), float(high_b)) >= max(float(low_a), float(low_b))


@dataclass(frozen=True)
class Stage2Center:
    start_seg_idx: int
    end_seg_idx: int
    center_low: float
    center_high: float
    full_low: float
    full_high: float
    segment_count: int
    core_start_seg_idx: int
    core_end_seg_idx: int
    evolution_start_seg_idx: int
    evolution_end_seg_idx: int
    core_segment_count: int
    segment_indices: tuple[int, ...]
    core_segment_indices: tuple[int, ...]

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "Stage2Center":
        segment_indices = tuple(_int(item) for item in list(raw.get("segment_indices") or []))
        core_segment_indices = tuple(
            _int(item)
            for item in list(raw.get("core_segment_indices") or segment_indices[:3] or [])
        )
        start_seg_idx = _int(raw.get("core_start_seg_idx"), _int(raw.get("start_seg_idx")))
        end_seg_idx = _int(raw.get("core_end_seg_idx"), _int(raw.get("end_seg_idx")))
        evolution_start_seg_idx = _int(raw.get("evolution_start_seg_idx"), _int(raw.get("start_seg_idx")))
        evolution_end_seg_idx = _int(raw.get("evolution_end_seg_idx"), _int(raw.get("end_seg_idx")))
        return cls(
            start_seg_idx=start_seg_idx,
            end_seg_idx=end_seg_idx,
            center_low=_float(raw.get("center_low")),
            center_high=_float(raw.get("center_high")),
            full_low=_float(raw.get("full_low"), _float(raw.get("range_low"), _float(raw.get("center_low")))),
            full_high=_float(raw.get("full_high"), _float(raw.get("range_high"), _float(raw.get("center_high")))),
            segment_count=_int(raw.get("segment_count"), len(segment_indices) if segment_indices else 0),
            core_start_seg_idx=start_seg_idx,
            core_end_seg_idx=end_seg_idx,
            evolution_start_seg_idx=evolution_start_seg_idx,
            evolution_end_seg_idx=evolution_end_seg_idx,
            core_segment_count=_int(raw.get("core_segment_count"), len(core_segment_indices) if core_segment_indices else 3),
            segment_indices=segment_indices,
            core_segment_indices=core_segment_indices,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_seg_idx": self.start_seg_idx,
            "end_seg_idx": self.end_seg_idx,
            "center_low": self.center_low,
            "center_high": self.center_high,
            "full_low": self.full_low,
            "full_high": self.full_high,
            "segment_count": self.segment_count,
            "core_start_seg_idx": self.core_start_seg_idx,
            "core_end_seg_idx": self.core_end_seg_idx,
            "evolution_start_seg_idx": self.evolution_start_seg_idx,
            "evolution_end_seg_idx": self.evolution_end_seg_idx,
            "core_segment_count": self.core_segment_count,
            "segment_indices": list(self.segment_indices),
            "core_segment_indices": list(self.core_segment_indices),
        }


@dataclass(frozen=True)
class CompletionSignal:
    reason: str
    completion_seg_idx: int
    boundary_seg_idx: int
    related_center_ranges: tuple[str, ...]
    detail: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "reason": self.reason,
            "completion_seg_idx": self.completion_seg_idx,
            "boundary_seg_idx": self.boundary_seg_idx,
            "related_center_ranges": list(self.related_center_ranges),
            "detail": dict(self.detail),
        }


@dataclass(frozen=True)
class L0TrendBlock:
    start_seg_idx: int
    end_seg_idx: int
    completion_reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_seg_idx": self.start_seg_idx,
            "end_seg_idx": self.end_seg_idx,
            "completion_reason": self.completion_reason,
        }


@dataclass(frozen=True)
class Stage2GroupResult:
    group_label: str
    stage1_decision: str
    stage2_case: str
    stage2_flags: Mapping[str, Any]
    start_seg_idx: int
    end_seg_idx: int
    segment_count: int
    overlap_center_count: int
    blocks: tuple[L0TrendBlock, ...]
    completion_signals: tuple[CompletionSignal, ...]
    remaining_open_block: bool
    centers: tuple[Stage2Center, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_label": self.group_label,
            "stage1_decision": self.stage1_decision,
            "stage2_case": self.stage2_case,
            "stage2_flags": dict(self.stage2_flags),
            "start_seg_idx": self.start_seg_idx,
            "end_seg_idx": self.end_seg_idx,
            "segment_count": self.segment_count,
            "overlap_center_count": self.overlap_center_count,
            "blocks": [item.to_dict() for item in self.blocks],
            "completion_signals": [item.to_dict() for item in self.completion_signals],
            "remaining_open_block": self.remaining_open_block,
            "centers": [item.to_dict() for item in self.centers],
        }


@dataclass(frozen=True)
class OverlapTransition:
    left: Stage2Center
    right: Stage2Center
    overlap_low: float
    overlap_high: float
    leave_confirm_seg_idx: int
    leave_side: str
    balance_confirm_seg_idx: int


class _AdapterKLU:
    def __init__(self, idx: int, high: float, low: float):
        self.idx = idx
        self.high = high
        self.low = low


class _AdapterBi:
    def __init__(self, local_idx: int, source: Mapping[str, Any]):
        direction = str(source.get("dir") or "").upper().strip()
        self.idx = local_idx
        self.source_idx = _int(source.get("idx"))
        self.begin_idx = _int(source.get("begin_idx"))
        self.end_idx = _int(source.get("end_idx"))
        self.dir = BI_DIR.UP if direction == "UP" else BI_DIR.DOWN
        self.p1 = _float(source.get("p1"))
        self.p2 = _float(source.get("p2"))
        self.high = _float(source.get("high"))
        self.low = _float(source.get("low"))
        self.seg_idx = 0
        self.parent_seg = None
        self.bsp = None

    def is_down(self) -> bool:
        return self.dir == BI_DIR.DOWN

    def is_up(self) -> bool:
        return self.dir == BI_DIR.UP

    def _low(self) -> float:
        return self.low

    def _high(self) -> float:
        return self.high

    def get_begin_val(self) -> float:
        return self.p1

    def get_end_val(self) -> float:
        return self.p2

    def amp(self) -> float:
        return abs(self.p2 - self.p1)

    def get_begin_klu(self) -> _AdapterKLU:
        return _AdapterKLU(self.begin_idx, self.high, self.low)

    def get_end_klu(self) -> _AdapterKLU:
        return _AdapterKLU(self.end_idx, self.high, self.low)

    def cal_macd_metric(self, _macd_algo: Any, is_reverse: bool) -> float:
        base = max(self.high if self.is_down() else max(self.low, 1e-7), 1e-7)
        span = max(self.end_idx - self.begin_idx + 1, 1)
        if self.is_down():
            value = (self.high - self.low) / base / span
        else:
            value = (self.high - self.low) / max(self.low, 1e-7) / span
        if is_reverse:
            return value
        return value


class _AdapterZS:
    def __init__(self, center: Stage2Center, bi_list: Sequence[_AdapterBi], local_start: int, local_end: int):
        self.center = center
        self.low = center.center_low
        self.high = center.center_high
        self.bi_lst = list(bi_list[local_start : local_end + 1])
        self.bi_in = self.bi_lst[0]
        self.bi_out = self.bi_lst[-1]
        self.peak_high = max(item._high() for item in self.bi_lst)
        self.peak_low = min(item._low() for item in self.bi_lst)

    def is_one_bi_zs(self) -> bool:
        return len(self.bi_lst) <= 1

    def get_bi_in(self) -> _AdapterBi:
        return self.bi_in

    def get_bi_out(self) -> _AdapterBi:
        return self.bi_out

    def out_bi_is_peak(self, end_bi_idx: int) -> tuple[bool, float | None]:
        peak_rate = float("inf")
        out_bi = self.bi_out
        for bi in self.bi_lst:
            if bi.idx > end_bi_idx:
                break
            if (out_bi.is_down() and bi._low() < out_bi._low()) or (out_bi.is_up() and bi._high() > out_bi._high()):
                return False, None
            rate = abs(bi.get_end_val() - out_bi.get_end_val()) / max(abs(out_bi.get_end_val()), 1e-7)
            peak_rate = min(peak_rate, rate)
        return True, peak_rate

    def is_divergence(self, config: Any, out_bi: _AdapterBi | None = None) -> tuple[bool, float | None]:
        probe = out_bi or self.bi_out
        if probe is None:
            return False, None
        if not ((probe.is_down() and probe._low() < self.low) or (probe.is_up() and probe._high() > self.high)):
            return False, None
        in_metric = self.bi_in.cal_macd_metric(config.macd_algo, is_reverse=False)
        out_metric = probe.cal_macd_metric(config.macd_algo, is_reverse=True)
        if config.divergence_rate > 100:
            return True, out_metric / max(in_metric, 1e-7)
        rate = out_metric / max(in_metric, 1e-7)
        return out_metric <= config.divergence_rate * in_metric, rate


class _AdapterSeg:
    def __init__(self, bi_list: Sequence[_AdapterBi], zs_list: Sequence[_AdapterZS]):
        self.idx = 0
        self.start_bi = bi_list[0]
        self.end_bi = bi_list[-1]
        self.dir = self.end_bi.dir
        self.is_sure = True
        self.zs_lst = list(zs_list)
        self.next = None
        for bi in bi_list:
            bi.parent_seg = self
            bi.seg_idx = self.idx

    def is_down(self) -> bool:
        return self.dir == BI_DIR.DOWN

    def is_up(self) -> bool:
        return self.dir == BI_DIR.UP

    def get_multi_bi_zs_cnt(self) -> int:
        return sum(not item.is_one_bi_zs() for item in self.zs_lst)
