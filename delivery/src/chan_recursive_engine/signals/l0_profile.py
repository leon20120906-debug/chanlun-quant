from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .hierarchy import segment_net_direction
from .l1_profile import L1Center, detect_l1_centers
from .macd_divergence import aggregate_leg_macd_metrics, compare_leg_macd_divergence, leg_macd_value_evidence


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _segment_idx(segment: Mapping[str, Any], *, fallback: int = 0) -> int:
    idx = _as_int(segment.get("idx"), 0)
    if idx:
        return idx
    match = re.search(r"(\d+)$", str(segment.get("name") or ""))
    if match:
        return int(match.group(1))
    return int(fallback)


def _first_class_min_center_count(config: Mapping[str, Any] | None) -> int:
    conf = dict(config or {})
    return int(conf.get("first_class_min_center_count", conf.get("l0_first_class_min_center_count", 0)) or 0)


def _path_direction(segments: Sequence[Mapping[str, Any]]) -> str:
    rows = [dict(item) for item in segments]
    if not rows:
        return "flat"
    start = _as_float(rows[0].get("p1"))
    end = _as_float(rows[-1].get("p2"))
    if end > start:
        return "up"
    if end < start:
        return "down"
    return "flat"


def _last_effective_child_direction(segments: Sequence[Mapping[str, Any]]) -> str:
    for raw in reversed(list(segments)):
        direction = segment_net_direction(raw)
        if direction in {"up", "down"}:
            return direction
    return "flat"


def _expected_for_parent_dir(parent_dir: str) -> tuple[str, str]:
    normalized = str(parent_dir or "").strip().lower()
    if normalized == "down":
        return "buy", "first_buy_divergence"
    if normalized == "up":
        return "sell", "first_sell_divergence"
    return "none", "wait_parent_l1_bias"


def _segment_low_high(segment: Mapping[str, Any]) -> tuple[float, float]:
    p1 = _as_float(segment.get("p1"))
    p2 = _as_float(segment.get("p2"))
    return min(p1, p2), max(p1, p2)


def _leg_price_extreme(
    leg: Sequence[Mapping[str, Any]],
    *,
    direction: str,
) -> tuple[float, Mapping[str, Any] | None, str]:
    rows = [dict(item) for item in leg]
    if not rows:
        return 0.0, None, ""
    if direction == "up":
        best = max(rows, key=lambda item: max(_as_float(item.get("p1")), _as_float(item.get("p2"))))
        p1 = _as_float(best.get("p1"))
        p2 = _as_float(best.get("p2"))
        return ((p1, best, "p1") if p1 >= p2 else (p2, best, "p2"))
    best = min(rows, key=lambda item: min(_as_float(item.get("p1")), _as_float(item.get("p2"))))
    p1 = _as_float(best.get("p1"))
    p2 = _as_float(best.get("p2"))
    return ((p1, best, "p1") if p1 <= p2 else (p2, best, "p2"))


def _split_compare_legs(
    *,
    parent_dir: str,
    rows: Sequence[Mapping[str, Any]],
    centers: Sequence[L1Center],
    min_center_count: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], L1Center | None, str]:
    previous_leg: list[dict[str, Any]] = []
    current_leg: list[dict[str, Any]] = []
    reference_center: L1Center | None = None
    comparison_mode = ""
    ordered_rows = [dict(item) for item in rows]
    if len(centers) >= max(2, int(min_center_count)):
        comparison_mode = "center_expansion"
        previous_center = centers[-2]
        current_center = centers[-1]
        previous_leg = [dict(item) for item in ordered_rows[previous_center.end_pos + 1 : current_center.start_pos]]
        current_leg = [dict(item) for item in ordered_rows[current_center.end_pos + 1 :]]
        reference_center = current_center
    elif int(min_center_count) <= 0:
        comparison_mode = "same_direction_occurrence"
        same_direction_rows = [dict(item) for item in ordered_rows if segment_net_direction(item) == parent_dir]
        if len(same_direction_rows) >= 2:
            previous_leg = [same_direction_rows[-2]]
            current_leg = [same_direction_rows[-1]]
            reference_center = centers[-1] if centers else None
    return previous_leg, current_leg, reference_center, comparison_mode


def _comparison_object_payload(*, comparison_mode: str, parent_dir: str) -> dict[str, str]:
    mode = str(comparison_mode or "")
    direction = str(parent_dir or "")
    if mode == "center_expansion":
        return {
            "divergence_type": "trend_divergence",
            "comparison_scope": "two_or_more_centers",
            "previous_leg_role": "previous_center_exit_leg",
            "current_leg_role": "current_center_exit_leg",
            "comparison_direction": direction,
        }
    if mode == "single_center_consolidation":
        return {
            "divergence_type": "consolidation_divergence",
            "comparison_scope": "single_center",
            "previous_leg_role": "pre_center_same_direction_leg",
            "current_leg_role": "post_center_same_direction_leg",
            "comparison_direction": direction,
        }
    if mode == "same_direction_occurrence":
        return {
            "divergence_type": "same_direction_leg_divergence",
            "comparison_scope": "same_level_same_direction_occurrence",
            "previous_leg_role": "previous_same_direction_leg",
            "current_leg_role": "current_same_direction_leg",
            "comparison_direction": direction,
        }
    return {
        "divergence_type": "unknown_divergence",
        "comparison_scope": "unknown",
        "previous_leg_role": "previous_leg",
        "current_leg_role": "current_leg",
        "comparison_direction": direction,
    }


def build_l0_first_class_compare_payload(
    *,
    parent_segment: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    centers: Sequence[L1Center],
    macd_metrics_by_segment_idx: Mapping[int, Mapping[str, Any]] | None = None,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    parent_dir = segment_net_direction(parent_segment)
    expected_side, bsp_type = _expected_for_parent_dir(parent_dir)
    if expected_side == "none":
        return None
    min_center_count = _first_class_min_center_count(config)
    previous_leg, current_leg, reference_center, comparison_mode = _split_compare_legs(
        parent_dir=parent_dir,
        rows=rows,
        centers=centers,
        min_center_count=min_center_count,
    )
    if not previous_leg or not current_leg:
        return None

    previous_extreme, _, _ = _leg_price_extreme(previous_leg, direction=parent_dir)
    current_extreme, event_segment, endpoint = _leg_price_extreme(current_leg, direction=parent_dir)
    if event_segment is None:
        return None

    if parent_dir == "down":
        price_extreme_break = bool(current_extreme < previous_extreme)
    else:
        price_extreme_break = bool(current_extreme > previous_extreme)

    previous_macd = aggregate_leg_macd_metrics(
        previous_leg,
        direction=parent_dir,
        macd_metrics_by_segment_idx=macd_metrics_by_segment_idx,
    )
    current_macd = aggregate_leg_macd_metrics(
        current_leg,
        direction=parent_dir,
        macd_metrics_by_segment_idx=macd_metrics_by_segment_idx,
    )
    macd_compare = compare_leg_macd_divergence(
        previous_macd=previous_macd,
        current_macd=current_macd,
        direction=parent_dir,
    )
    histogram_area_shrink = bool(macd_compare["histogram_area_shrink"])
    macd_support_count = int(macd_compare["macd_support_count"])
    strict_macd_divergence = bool(macd_compare["strict_macd_divergence"])
    loose_confirm = bool(price_extreme_break and macd_support_count >= 1)
    strict_confirm = bool(price_extreme_break and strict_macd_divergence)
    conf = dict(config or {})
    strict_enabled = bool(dict(conf.get("interval_confirm") or {}).get("strict_macd", conf.get("strict_interval_macd", True)))
    confirmed = strict_confirm if strict_enabled else loose_confirm
    evidence: dict[str, Any] = {
        "comparison_mode": str(comparison_mode),
        **_comparison_object_payload(comparison_mode=comparison_mode, parent_dir=parent_dir),
        "previous_leg_segment_names": [str(item.get("name") or "") for item in previous_leg],
        "current_leg_segment_names": [str(item.get("name") or "") for item in current_leg],
        "previous_leg_price_extreme": round(float(previous_extreme), 8),
        "current_leg_price_extreme": round(float(current_extreme), 8),
        "price_extreme_break": bool(price_extreme_break),
        **macd_compare,
        "loose_confirm": bool(loose_confirm),
        "strict_confirm": bool(strict_confirm),
        "strict_interval_macd": bool(strict_enabled),
        "confirmed": bool(confirmed),
    }
    evidence.update(leg_macd_value_evidence(previous_macd=previous_macd, current_macd=current_macd))
    if len(centers) >= 2:
        evidence["previous_center_idx"] = int(centers[-2].center_idx)
        evidence["current_center_idx"] = int(centers[-1].center_idx)

    event_time = str((event_segment.get("t1") if endpoint == "p1" else event_segment.get("t2")) or "")
    return {
        "side": str(expected_side),
        "bsp_type": str(bsp_type),
        "event_segment": dict(event_segment),
        "event_segment_idx": int(_segment_idx(event_segment)),
        "event_segment_name": str(event_segment.get("name") or ""),
        "endpoint": str(endpoint),
        "event_time": str(event_time),
        "event_price": float(current_extreme),
        "reference_center": reference_center,
        "comparison_mode": str(comparison_mode),
        "price_extreme_break": bool(price_extreme_break),
        "macd_support_count": int(macd_support_count),
        "strict_macd_divergence": bool(strict_macd_divergence),
        "loose_confirm": bool(loose_confirm),
        "strict_confirm": bool(strict_confirm),
        "strict_interval_macd": bool(strict_enabled),
        "confirmed": bool(confirmed),
        "evidence": evidence,
    }


@dataclass
class L0PathProfile:
    parent_l1_segment_idx: int | None
    parent_l1_name: str
    l1_dir: str
    l0_path_dir: str
    l0_current_dir: str
    center_count: int
    center_mode: str
    current_phase: str
    expected_side: str
    expected_bsp_type: str
    status: str
    watch_l0_segment_idx: int | None
    child_l0_segment_count: int
    centers: list[L1Center] = field(default_factory=list)
    reason: str = ""
    latest_l0_price: float = 0.0
    reference_center_idx: int | None = None
    center_edge_position: str = ""
    first_class_min_center_count: int = 0
    same_direction_leg_count: int = 0
    comparison_mode: str = ""
    has_first_class_watch: bool = False
    confirmed: bool = False
    event_segment_idx: int | None = None
    event_segment_name: str = ""
    event_endpoint: str = ""
    event_time: str = ""
    event_price: float = 0.0
    macd_evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "parent_l1_segment_idx": self.parent_l1_segment_idx,
            "parent_l1_name": str(self.parent_l1_name),
            "l1_dir": str(self.l1_dir),
            "l0_path_dir": str(self.l0_path_dir),
            "l0_current_dir": str(self.l0_current_dir),
            "center_count": int(self.center_count),
            "center_mode": str(self.center_mode),
            "current_phase": str(self.current_phase),
            "expected_side": str(self.expected_side),
            "expected_bsp_type": str(self.expected_bsp_type),
            "status": str(self.status),
            "child_l0_segment_count": int(self.child_l0_segment_count),
            "centers": [item.to_dict() for item in self.centers],
            "reason": str(self.reason),
            "latest_l0_price": round(float(self.latest_l0_price), 8),
            "center_edge_position": str(self.center_edge_position),
            "first_class_min_center_count": int(self.first_class_min_center_count),
            "same_direction_leg_count": int(self.same_direction_leg_count),
            "comparison_mode": str(self.comparison_mode),
            "has_first_class_watch": bool(self.has_first_class_watch),
            "confirmed": bool(self.confirmed),
            "macd_evidence": dict(self.macd_evidence),
        }
        if self.reference_center_idx is not None:
            payload["reference_center_idx"] = int(self.reference_center_idx)
        if self.watch_l0_segment_idx is not None:
            payload["watch_l0_segment_idx"] = int(self.watch_l0_segment_idx)
        if self.event_segment_idx is not None:
            payload["event_segment_idx"] = int(self.event_segment_idx)
            payload["event_segment_name"] = str(self.event_segment_name)
            payload["event_endpoint"] = str(self.event_endpoint)
            payload["event_time"] = str(self.event_time)
            payload["event_price"] = round(float(self.event_price), 8)
        return payload


@dataclass
class L0BSPScanStep:
    step_idx: int
    upto_segment_idx: int
    upto_segment_name: str
    profile: L0PathProfile

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_idx": int(self.step_idx),
            "upto_segment_idx": int(self.upto_segment_idx),
            "upto_segment_name": str(self.upto_segment_name),
            "profile": self.profile.to_dict(),
        }


@dataclass
class L0BSPEvent:
    event_idx: int
    parent_l1_segment_idx: int | None
    parent_l1_name: str
    l1_dir: str
    side: str
    bsp_type: str
    phase: str
    segment_idx: int
    segment_name: str
    endpoint: str
    event_time: str
    event_price: float
    reference_center_idx: int | None = None
    center_core_low: float | None = None
    center_core_high: float | None = None
    center_edge_position: str = ""
    divergence_evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "event_idx": int(self.event_idx),
            "parent_l1_segment_idx": self.parent_l1_segment_idx,
            "parent_l1_name": str(self.parent_l1_name),
            "l1_dir": str(self.l1_dir),
            "side": str(self.side),
            "bsp_type": str(self.bsp_type),
            "phase": str(self.phase),
            "segment_idx": int(self.segment_idx),
            "segment_name": str(self.segment_name),
            "endpoint": str(self.endpoint),
            "event_time": str(self.event_time),
            "event_price": round(float(self.event_price), 8),
            "center_edge_position": str(self.center_edge_position),
        }
        if self.reference_center_idx is not None:
            payload["reference_center_idx"] = int(self.reference_center_idx)
        if self.center_core_low is not None and self.center_core_high is not None:
            payload["reference_center_core_range"] = {
                "zd": round(float(self.center_core_low), 8),
                "zg": round(float(self.center_core_high), 8),
            }
        if self.divergence_evidence:
            payload["divergence_evidence"] = dict(self.divergence_evidence)
        return payload


@dataclass
class L0BSPHistory:
    parent_l1_segment_idx: int | None
    parent_l1_name: str
    l1_dir: str
    child_l0_segment_count: int
    steps: list[L0BSPScanStep] = field(default_factory=list)
    events: list[L0BSPEvent] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "parent_l1_segment_idx": self.parent_l1_segment_idx,
            "parent_l1_name": str(self.parent_l1_name),
            "l1_dir": str(self.l1_dir),
            "child_l0_segment_count": int(self.child_l0_segment_count),
            "step_count": int(len(self.steps)),
            "event_count": int(len(self.events)),
            "steps": [item.to_dict() for item in self.steps],
            "events": [item.to_dict() for item in self.events],
        }


def build_l0_path_profile_from_parent(
    *,
    parent_segment: Mapping[str, Any],
    child_segments: Sequence[Mapping[str, Any]],
    reason: str,
    macd_metrics_by_segment_idx: Mapping[int, Mapping[str, Any]] | None = None,
    config: Mapping[str, Any] | None = None,
) -> L0PathProfile:
    parent_dir = segment_net_direction(parent_segment)
    expected_side, expected_bsp_type = _expected_for_parent_dir(parent_dir)
    centers = detect_l1_centers(child_segments, parent_l2_dir=parent_dir)
    latest = child_segments[-1] if child_segments else None
    latest_price = _as_float((latest or {}).get("p2")) if latest else 0.0
    reference_center = centers[-1] if centers else None
    center_edge_position = ""
    if reference_center is not None:
        if latest_price < reference_center.core_low:
            center_edge_position = "below_zd"
        elif latest_price > reference_center.core_high:
            center_edge_position = "above_zg"
        else:
            center_edge_position = "inside_core"

    same_direction_leg_count = int(sum(1 for item in child_segments if segment_net_direction(item) == parent_dir))
    compare_payload = build_l0_first_class_compare_payload(
        parent_segment=parent_segment,
        rows=child_segments,
        centers=centers,
        macd_metrics_by_segment_idx=macd_metrics_by_segment_idx,
        config=config,
    )
    has_first_class_watch = bool(compare_payload and compare_payload.get("price_extreme_break"))
    confirmed = bool(compare_payload and compare_payload.get("confirmed"))
    current_phase = "pre_first_class"
    status = "watching"
    comparison_mode = str((compare_payload or {}).get("comparison_mode") or "")
    profile_reason = "waiting_l0_first_class_structure"
    if has_first_class_watch:
        current_phase = "first_class_watch"
        status = "candidate"
        profile_reason = "l0_first_class_watch_inside_parent_l1"
    if confirmed:
        current_phase = "first_class_divergence_candidate"
        status = "candidate"
        profile_reason = "l0_first_class_divergence_candidate"

    watch_l0_segment_idx = _segment_idx(latest, fallback=len(child_segments) - 1) if latest is not None else None
    event_segment_idx = None
    event_segment_name = ""
    event_endpoint = ""
    event_time = ""
    event_price = 0.0
    if compare_payload is not None:
        watch_l0_segment_idx = int(compare_payload.get("event_segment_idx") or watch_l0_segment_idx or 0)
        event_segment_idx = int(compare_payload.get("event_segment_idx") or 0)
        event_segment_name = str(compare_payload.get("event_segment_name") or "")
        event_endpoint = str(compare_payload.get("endpoint") or "")
        event_time = str(compare_payload.get("event_time") or "")
        event_price = float(compare_payload.get("event_price") or 0.0)
        if compare_payload.get("reference_center") is not None:
            reference_center = compare_payload["reference_center"]

    return L0PathProfile(
        parent_l1_segment_idx=_segment_idx(parent_segment) if parent_segment else None,
        parent_l1_name=str(parent_segment.get("name") or ""),
        l1_dir=str(parent_dir),
        l0_path_dir=_path_direction(child_segments),
        l0_current_dir=_last_effective_child_direction(child_segments),
        center_count=int(len(centers)),
        center_mode=("multi_center" if len(centers) >= 2 else ("single_center" if len(centers) == 1 else "no_center")),
        current_phase=current_phase,
        expected_side=expected_side,
        expected_bsp_type=expected_bsp_type,
        status=status,
        watch_l0_segment_idx=watch_l0_segment_idx,
        child_l0_segment_count=int(len(child_segments)),
        centers=list(centers),
        reason=str(reason or profile_reason),
        latest_l0_price=latest_price,
        reference_center_idx=reference_center.center_idx if reference_center is not None else None,
        center_edge_position=center_edge_position,
        first_class_min_center_count=_first_class_min_center_count(config),
        same_direction_leg_count=same_direction_leg_count,
        comparison_mode=comparison_mode,
        has_first_class_watch=has_first_class_watch,
        confirmed=confirmed,
        event_segment_idx=event_segment_idx,
        event_segment_name=event_segment_name,
        event_endpoint=event_endpoint,
        event_time=event_time,
        event_price=event_price,
        macd_evidence=dict((compare_payload or {}).get("evidence") or {}),
    )


def scan_l0_bsp_history_for_parent(
    *,
    parent_segment: Mapping[str, Any],
    child_segments: Sequence[Mapping[str, Any]],
    macd_metrics_by_segment_idx: Mapping[int, Mapping[str, Any]] | None = None,
    config: Mapping[str, Any] | None = None,
) -> L0BSPHistory:
    rows = [dict(item) for item in child_segments]
    parent_idx = _segment_idx(parent_segment)
    parent_name = str(parent_segment.get("name") or "")
    parent_dir = segment_net_direction(parent_segment)
    steps: list[L0BSPScanStep] = []
    events: list[L0BSPEvent] = []
    first_class_seen: set[str] = set()

    for end_pos in range(len(rows)):
        partial = rows[: end_pos + 1]
        partial_metric_idx = {
            int(key): value
            for key, value in (macd_metrics_by_segment_idx or {}).items()
            if int(key) in {_segment_idx(item, fallback=pos) for pos, item in enumerate(partial)}
        }
        profile = build_l0_path_profile_from_parent(
            parent_segment=parent_segment,
            child_segments=partial,
            reason="",
            macd_metrics_by_segment_idx=partial_metric_idx if partial_metric_idx else None,
            config=config,
        )
        latest_segment = partial[-1]
        latest_idx = _segment_idx(latest_segment, fallback=end_pos)
        steps.append(
            L0BSPScanStep(
                step_idx=int(end_pos + 1),
                upto_segment_idx=int(latest_idx),
                upto_segment_name=str(latest_segment.get("name") or ""),
                profile=profile,
            )
        )

        if not profile.confirmed or profile.event_segment_idx is None:
            continue
        bsp_key = f"{profile.expected_side}:{profile.expected_bsp_type}"
        if bsp_key in first_class_seen:
            continue
        first_class_seen.add(bsp_key)
        reference_center = next(
            (
                center
                for center in profile.centers
                if int(center.center_idx) == int(profile.reference_center_idx or -1)
            ),
            profile.centers[-1] if profile.centers else None,
        )
        events.append(
            L0BSPEvent(
                event_idx=int(len(events) + 1),
                parent_l1_segment_idx=parent_idx,
                parent_l1_name=parent_name,
                l1_dir=parent_dir,
                side=str(profile.expected_side),
                bsp_type=str(profile.expected_bsp_type),
                phase="first_class_divergence",
                segment_idx=int(profile.event_segment_idx),
                segment_name=str(profile.event_segment_name),
                endpoint=str(profile.event_endpoint or "p2"),
                event_time=str(profile.event_time),
                event_price=float(profile.event_price),
                reference_center_idx=reference_center.center_idx if reference_center is not None else None,
                center_core_low=reference_center.core_low if reference_center is not None else None,
                center_core_high=reference_center.core_high if reference_center is not None else None,
                center_edge_position=str(profile.center_edge_position),
                divergence_evidence=dict(profile.macd_evidence),
            )
        )

    return L0BSPHistory(
        parent_l1_segment_idx=parent_idx,
        parent_l1_name=parent_name,
        l1_dir=str(parent_dir),
        child_l0_segment_count=int(len(rows)),
        steps=steps,
        events=events,
    )
