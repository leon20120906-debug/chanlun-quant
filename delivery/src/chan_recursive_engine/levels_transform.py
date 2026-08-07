from __future__ import annotations

from typing import Any, Mapping

from .io.models import BSPRecord, SegmentRecord, ZSRecord
from .levels_time import normalize_time_text


def _segment_to_record(seg) -> SegmentRecord:
    begin_klu = seg.start_bi.get_begin_klu()
    end_klu = seg.end_bi.get_end_klu()
    return SegmentRecord(
        idx=int(seg.idx),
        begin_idx=int(begin_klu.idx),
        end_idx=int(end_klu.idx),
        t1=normalize_time_text(begin_klu.time),
        t2=normalize_time_text(end_klu.time),
        p1=float(seg.get_begin_val()),
        p2=float(seg.get_end_val()),
        high=float(seg._high()),
        low=float(seg._low()),
        dir=getattr(seg.dir, "name", str(seg.dir)),
        is_sure=bool(seg.is_sure),
    )


def _segment_record_from_mapping(raw: Mapping[str, Any]) -> SegmentRecord:
    return SegmentRecord(
        idx=int(raw.get("idx", 0)),
        begin_idx=int(raw.get("begin_idx", 0)),
        end_idx=int(raw.get("end_idx", 0)),
        t1=str(raw.get("t1", "")),
        t2=str(raw.get("t2", "")),
        p1=float(raw.get("p1", 0.0)),
        p2=float(raw.get("p2", 0.0)),
        high=float(raw.get("high", 0.0)),
        low=float(raw.get("low", 0.0)),
        dir=str(raw.get("dir", "")),
        is_sure=bool(raw.get("is_sure", False)),
        source_begin_idx=(
            None if raw.get("source_begin_idx") is None else int(raw.get("source_begin_idx"))
        ),
        source_end_idx=(
            None if raw.get("source_end_idx") is None else int(raw.get("source_end_idx"))
        ),
        anchor_zs_idx=(
            None if raw.get("anchor_zs_idx") is None else int(raw.get("anchor_zs_idx"))
        ),
        movement_type=(
            None if raw.get("movement_type") is None else str(raw.get("movement_type"))
        ),
        movement_direction=(
            None if raw.get("movement_direction") is None else str(raw.get("movement_direction"))
        ),
        movement_zs_count=(
            None if raw.get("movement_zs_count") is None else int(raw.get("movement_zs_count"))
        ),
        end_reason=None if raw.get("end_reason") is None else str(raw.get("end_reason")),
        end_bsp_type=None if raw.get("end_bsp_type") is None else str(raw.get("end_bsp_type")),
        structure_type=(
            None if raw.get("structure_type") is None else str(raw.get("structure_type"))
        ),
        structure_owner_zs_idx=(
            None
            if raw.get("structure_owner_zs_idx") is None
            else int(raw.get("structure_owner_zs_idx"))
        ),
        strict_structure_type=(
            None if raw.get("strict_structure_type") is None else str(raw.get("strict_structure_type"))
        ),
        strict_structure_owner_zs_idx=(
            None
            if raw.get("strict_structure_owner_zs_idx") is None
            else int(raw.get("strict_structure_owner_zs_idx"))
        ),
    )


def _zs_to_record(idx: int, zs) -> ZSRecord:
    return ZSRecord(
        idx=int(idx),
        begin_idx=int(zs.begin.idx),
        end_idx=int(zs.end.idx),
        t1=normalize_time_text(zs.begin.time),
        t2=normalize_time_text(zs.end.time),
        zg=float(zs.high),
        zd=float(zs.low),
        gg=float(zs.peak_high),
        dd=float(zs.peak_low),
        is_sure=bool(zs.is_sure),
        start_segment_idx=int(zs.begin_bi.idx),
        end_segment_idx=int(zs.end_bi.idx),
        segment_count=int(zs.end_bi.idx - zs.begin_bi.idx + 1),
        bi_in_idx=int(zs.bi_in.idx) if getattr(zs, "bi_in", None) is not None else None,
        bi_out_idx=int(zs.bi_out.idx) if getattr(zs, "bi_out", None) is not None else None,
        is_one_bi_zs=bool(zs.is_one_bi_zs()),
    )


def _center_zs_to_record(
    idx: int,
    zs,
    *,
    segment_records: Mapping[int, SegmentRecord],
) -> ZSRecord:
    indices = [
        seg_idx
        for seg_idx in range(int(zs.start_seg_index), int(zs.end_seg_index) + 1)
        if int(seg_idx) in segment_records
    ]
    if not indices:
        raise ValueError(
            f"center zs has no backing segments: {int(zs.start_seg_index)}..{int(zs.end_seg_index)}"
        )

    first = segment_records[int(indices[0])]
    last = segment_records[int(indices[-1])]
    return ZSRecord(
        idx=int(idx),
        begin_idx=int(first.begin_idx),
        end_idx=int(last.end_idx),
        t1=str(first.t1),
        t2=str(last.t2),
        zg=float(zs.zg),
        zd=float(zs.zd),
        gg=float(zs.gg),
        dd=float(zs.dd),
        is_sure=all(bool(segment_records[int(seg_idx)].is_sure) for seg_idx in indices),
        start_segment_idx=int(zs.start_seg_index),
        end_segment_idx=int(zs.end_seg_index),
        segment_count=int(zs.segment_count),
        is_one_bi_zs=bool(int(zs.segment_count) <= 1),
    )


def _format_bsp_type(raw_type: str, is_buy: bool) -> str:
    text = str(raw_type or "").strip()
    if not text:
        return "b" if is_buy else "s"
    if text.startswith(("b", "s")):
        return text
    prefix = "b" if is_buy else "s"
    parts = [part.strip() for part in text.split(",") if part.strip()]
    return ",".join(f"{prefix}{part}" for part in parts) if parts else prefix


def _seg_bsp_to_record(idx: int, bsp) -> BSPRecord:
    is_buy = bool(bsp.is_buy)
    relate_bsp1 = getattr(bsp, "relate_bsp1", None)
    raw_type = str(getattr(bsp, "type2str", lambda: "")())
    return BSPRecord(
        idx=int(idx),
        segment_idx=int(bsp.bi.idx),
        bar_idx=int(bsp.klu.idx),
        t=normalize_time_text(bsp.klu.time),
        p=float(bsp.klu.low if is_buy else bsp.klu.high),
        type=_format_bsp_type(raw_type, is_buy=is_buy),
        is_buy=is_buy,
        is_seg=True,
        is_sure=bool(getattr(bsp.bi, "is_sure", False)),
        relate_bsp1_segment_idx=int(relate_bsp1.bi.idx) if relate_bsp1 else None,
        relate_bsp1_bar_idx=int(relate_bsp1.klu.idx) if relate_bsp1 else None,
        relate_bsp1_time=normalize_time_text(relate_bsp1.klu.time) if relate_bsp1 else "",
        relate_bsp1_type=_format_bsp_type(str(getattr(relate_bsp1, "type2str", lambda: "")()), is_buy=is_buy) if relate_bsp1 else "",
        features=dict(bsp.features.items()) if getattr(bsp, "features", None) else {},
    )
