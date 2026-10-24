from __future__ import annotations

from typing import Any, Mapping, Sequence

from .hierarchy import segment_net_direction
from .l1_centers import _segment_idx
from .l1_divergence_evidence import _l0_sub_level_divergence_confirmed
from .l1_first_class_events import _leg_price_extreme
from .l1_profile_models import L1BSPEvent


def _event_segment_position(rows: Sequence[Mapping[str, Any]], *, segment_idx: int) -> int | None:
    for pos, raw_segment in enumerate(rows):
        if _segment_idx(raw_segment, fallback=pos) == int(segment_idx):
            return int(pos)
    return None

_SECOND_BUY_ANCHOR_TYPES = {
    "first_buy_divergence",
}

_SECOND_SELL_ANCHOR_TYPES = {
    "first_sell_divergence",
}

def _second_class_anchor_key(anchor_event: L1BSPEvent) -> tuple[str, int, str]:
    return (
        str(anchor_event.bsp_type or ""),
        int(anchor_event.segment_idx),
        str(anchor_event.event_time or ""),
    )

def _second_class_event_from_anchor(
    *,
    parent_segment: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    anchor_event: L1BSPEvent,
    l0_segments: Sequence[Mapping[str, Any]] = (),
    l0_macd_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    klines: Sequence[Mapping[str, Any]] = (),
) -> L1BSPEvent | None:
    anchor_type = str(anchor_event.bsp_type or "")
    if anchor_type not in (_SECOND_BUY_ANCHOR_TYPES | _SECOND_SELL_ANCHOR_TYPES):
        return None
    anchor_pos = _event_segment_position(rows, segment_idx=anchor_event.segment_idx)
    if anchor_pos is None:
        return None
    if anchor_pos + 3 > len(rows):
        return None

    parent_idx = _segment_idx(parent_segment)
    after_anchor = [dict(item) for item in rows[anchor_pos + 1 :]]
    if anchor_type in _SECOND_BUY_ANCHOR_TYPES:
        leave_pos = next(
            (pos for pos, item in enumerate(after_anchor) if segment_net_direction(item) == "up"),
            None,
        )
        if leave_pos is None or leave_pos + 2 > len(after_anchor):
            return None
        pullback_pos = leave_pos + 1
        pullback = after_anchor[pullback_pos]
        confirm = after_anchor[pullback_pos + 1] if pullback_pos + 1 < len(after_anchor) else None
        if segment_net_direction(pullback) != "down" or confirm is None or segment_net_direction(confirm) != "up":
            return None
        pullback_low, event_segment, endpoint = _leg_price_extreme([pullback], direction="down")
        anchor_extreme = float(
            dict(anchor_event.divergence_evidence or {}).get(
                "current_leg_price_extreme", anchor_event.event_price
            )
        )
        if pullback_low <= anchor_extreme:
            return None
        evidence = {
            "anchor_event_idx": int(anchor_event.event_idx),
            "anchor_event_type": str(anchor_event.bsp_type),
            "anchor_event_segment_name": str(anchor_event.segment_name),
            "anchor_event_price": round(float(anchor_event.event_price), 8),
            "first_event_idx": int(anchor_event.event_idx),
            "first_event_type": str(anchor_event.bsp_type),
            "first_event_segment_name": str(anchor_event.segment_name),
            "first_event_price": round(float(anchor_event.event_price), 8),
            "leave_segment_name": str(after_anchor[leave_pos].get("name") or ""),
            "pullback_segment_name": str(event_segment.get("name") or ""),
            "confirm_segment_name": str(confirm.get("name") or ""),
            "pullback_low": round(float(pullback_low), 8),
            "anchor_qualification_extreme": round(anchor_extreme, 8),
            "higher_low": True,
            "first_leave_first_pullback_only": True,
        }
        if l0_segments and l0_macd_by_idx:
            if not _l0_sub_level_divergence_confirmed(
                l1_segment=event_segment,
                l0_segments=l0_segments,
                l0_macd_by_idx=l0_macd_by_idx,
                klines=klines,
                side="buy",
            ):
                return None
        return L1BSPEvent(
            event_idx=0,
            parent_l2_segment_idx=parent_idx,
            parent_l2_name=str(parent_segment.get("name") or ""),
            l2_dir=segment_net_direction(parent_segment),
            side="buy",
            bsp_type="second_buy",
            phase="post_equivalent_first_buy_first_pullback_higher_low",
            segment_idx=_segment_idx(event_segment),
            segment_name=str(event_segment.get("name") or ""),
            endpoint=endpoint,
            event_time=str((event_segment.get("t1") if endpoint == "p1" else event_segment.get("t2")) or ""),
            event_price=float(event_segment.get(endpoint) or 0.0),
            reference_center_idx=anchor_event.reference_center_idx,
            center_core_low=anchor_event.center_core_low,
            center_core_high=anchor_event.center_core_high,
            center_edge_position="higher_low_after_equivalent_first_buy",
            structure_evidence=evidence,
        )

    if anchor_type in _SECOND_SELL_ANCHOR_TYPES:
        leave_pos = next(
            (pos for pos, item in enumerate(after_anchor) if segment_net_direction(item) == "down"),
            None,
        )
        if leave_pos is None or leave_pos + 2 > len(after_anchor):
            return None
        rebound_pos = leave_pos + 1
        rebound = after_anchor[rebound_pos]
        confirm = after_anchor[rebound_pos + 1] if rebound_pos + 1 < len(after_anchor) else None
        if segment_net_direction(rebound) != "up" or confirm is None or segment_net_direction(confirm) != "down":
            return None
        rebound_high, event_segment, endpoint = _leg_price_extreme([rebound], direction="up")
        anchor_extreme = float(
            dict(anchor_event.divergence_evidence or {}).get(
                "current_leg_price_extreme", anchor_event.event_price
            )
        )
        if rebound_high >= anchor_extreme:
            return None
        evidence = {
            "anchor_event_idx": int(anchor_event.event_idx),
            "anchor_event_type": str(anchor_event.bsp_type),
            "anchor_event_segment_name": str(anchor_event.segment_name),
            "anchor_event_price": round(float(anchor_event.event_price), 8),
            "first_event_idx": int(anchor_event.event_idx),
            "first_event_type": str(anchor_event.bsp_type),
            "first_event_segment_name": str(anchor_event.segment_name),
            "first_event_price": round(float(anchor_event.event_price), 8),
            "leave_segment_name": str(after_anchor[leave_pos].get("name") or ""),
            "rebound_segment_name": str(event_segment.get("name") or ""),
            "confirm_segment_name": str(confirm.get("name") or ""),
            "rebound_high": round(float(rebound_high), 8),
            "anchor_qualification_extreme": round(anchor_extreme, 8),
            "lower_high": True,
            "first_leave_first_rebound_only": True,
        }
        if l0_segments and l0_macd_by_idx:
            if not _l0_sub_level_divergence_confirmed(
                l1_segment=event_segment,
                l0_segments=l0_segments,
                l0_macd_by_idx=l0_macd_by_idx,
                klines=klines,
                side="sell",
            ):
                return None
        return L1BSPEvent(
            event_idx=0,
            parent_l2_segment_idx=parent_idx,
            parent_l2_name=str(parent_segment.get("name") or ""),
            l2_dir=segment_net_direction(parent_segment),
            side="sell",
            bsp_type="second_sell",
            phase="post_equivalent_first_sell_first_rebound_lower_high",
            segment_idx=_segment_idx(event_segment),
            segment_name=str(event_segment.get("name") or ""),
            endpoint=endpoint,
            event_time=str((event_segment.get("t1") if endpoint == "p1" else event_segment.get("t2")) or ""),
            event_price=float(event_segment.get(endpoint) or 0.0),
            reference_center_idx=anchor_event.reference_center_idx,
            center_core_low=anchor_event.center_core_low,
            center_core_high=anchor_event.center_core_high,
            center_edge_position="lower_high_after_equivalent_first_sell",
            structure_evidence=evidence,
        )

    return None
