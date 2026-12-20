from __future__ import annotations

"""Strict, snapshot-only nested BSP analysis for the formal L0-L4 lane.

This module deliberately consumes the delivered hierarchy.  It does not
re-detect centres and it never infers source membership from names or times.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import hashlib
import json
import math
from typing import Any, Mapping, Sequence

from .indicators.macd import compute_macd_rows, parse_time_key
from .macd_divergence import build_segment_macd_metrics_by_idx, compare_leg_macd_divergence


SCHEMA_VERSION = "nested_bsp_result_v1"
RULE_VERSION = "nested_bsp_v1"
_KINDS = {"B1", "S1", "B2", "S2", "B3", "S3", "OSC_BUY", "OSC_SELL"}

# A scoped reader can reuse the actual indicators after the analysis returns.
# A reader never supplies values to either formal calculation.
_macd_capture: ContextVar[dict | None] = ContextVar("nested_macd_capture", default=None)


@contextmanager
def capture_nested_macd():
    capture = {}
    token = _macd_capture.set(capture)
    try:
        yield capture
    finally:
        _macd_capture.reset(token)


def _int(value: Any) -> int | None:
    try:
        result = int(value)
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None


def _float(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _direction(segment: Mapping[str, Any]) -> str:
    value = str(segment.get("direction") or segment.get("dir") or "").strip().lower()
    if value in {"up", "down"}:
        return value
    p1, p2 = _float(segment.get("p1")), _float(segment.get("p2"))
    if p1 is None or p2 is None or p1 == p2:
        return "unknown"
    return "up" if p2 > p1 else "down"


def _opposite(direction: str) -> str:
    return "down" if direction == "up" else "up" if direction == "down" else "unknown"


def _side_direction(side: str) -> str:
    return "down" if side == "buy" else "up"


def _low(segment: Mapping[str, Any]) -> float | None:
    values = [_float(segment.get(key)) for key in ("low", "p1", "p2")]
    finite = [value for value in values if value is not None]
    return min(finite) if finite else None


def _high(segment: Mapping[str, Any]) -> float | None:
    values = [_float(segment.get(key)) for key in ("high", "p1", "p2")]
    finite = [value for value in values if value is not None]
    return max(finite) if finite else None


def _time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            parsed = parse_time_key(text)
            if parsed is None:
                return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _segments(bundle: Mapping[str, Any], level: str) -> list[dict[str, Any]]:
    levels = bundle.get("levels")
    payload = levels.get(level) if isinstance(levels, Mapping) else None
    raw = payload.get("segments") if isinstance(payload, Mapping) else None
    rows = [dict(item) for item in (raw or []) if isinstance(item, Mapping)]
    # The explicit idx is authoritative.  Duplicate/missing indices are kept
    # out instead of being repaired from the display name.
    valid = [item for item in rows if _int(item.get("idx")) is not None]
    return sorted(valid, key=lambda item: int(item["idx"]))


def _formal_sure(segment: Mapping[str, Any]) -> bool:
    if segment.get("is_sure") is not True:
        return False
    if segment.get("confirmed") is False:
        return False
    if any(segment.get(key) is True for key in ("pending", "is_pending", "forming", "is_forming")):
        return False
    rejected = {"pending", "forming", "watch", "unconfirmed", "rejected", "boundary_pending"}
    return all(str(segment.get(key) or "").strip().lower() not in rejected
               for key in ("status", "confirmation_status", "confirmation_state", "unit_type"))


def _index(rows: Sequence[Mapping[str, Any]]) -> dict[int, dict[str, Any]]:
    return {int(item["idx"]): dict(item) for item in rows if _int(item.get("idx")) is not None}


def _source_indices(segment: Mapping[str, Any]) -> list[int]:
    raw = segment.get("source_level_local_indices")
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return []
    values = [_int(value) for value in raw]
    if any(value is None for value in values) or len(set(values)) != len(values):
        return []
    return [int(value) for value in values]


def _root_indices(segment: Mapping[str, Any]) -> list[int]:
    raw = segment.get("source_root_l0_segment_indices")
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return []
    values = [_int(value) for value in raw]
    if any(value is None for value in values) or len(set(values)) != len(values):
        return []
    return [int(value) for value in values]


def _continuous(values: Sequence[int]) -> bool:
    return bool(values) and list(values) == list(range(int(values[0]), int(values[-1]) + 1))


def _same_price(left: Any, right: Any) -> bool:
    a, b = _float(left), _float(right)
    if a is None or b is None:
        return False
    return math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-8)


def _quality_gate(bundle: Mapping[str, Any]) -> tuple[bool, list[str]]:
    manifest = bundle.get("manifest")
    gate = manifest.get("quality_gate") if isinstance(manifest, Mapping) else None
    missing: list[str] = []
    if not isinstance(gate, Mapping):
        return False, ["quality_gate_missing"]
    for field in ("structural_validation_passed", "sidepath_production_ready", "strict_zero_audit_failure"):
        if gate.get(field) is not True:
            missing.append(f"quality_gate.{field}")
    if int(gate.get("unresolved_failure_count") or 0) != 0:
        missing.append("quality_gate.unresolved_failure_count")
    return not missing, missing


def _input_integrity(bundle: Mapping[str, Any]) -> list[str]:
    levels = bundle.get("levels")
    if not isinstance(levels, Mapping):
        return ["levels_missing"]
    errors: list[str] = []
    for level in ("L0", "L1", "L2", "L3", "L4"):
        payload = levels.get(level)
        raw = payload.get("segments") if isinstance(payload, Mapping) else None
        if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
            errors.append(f"{level}.segments_missing")
            continue
        seen: set[int] = set()
        for pos, item in enumerate(raw):
            if not isinstance(item, Mapping):
                errors.append(f"{level}.segment[{pos}]_not_mapping")
                continue
            idx = _int(item.get("idx"))
            if idx is None:
                errors.append(f"{level}.segment[{pos}]_idx_invalid")
            elif idx in seen:
                errors.append(f"{level}.segment_idx_{idx}_duplicate")
            else:
                seen.add(idx)
            if item.get("coordinate_lane") not in (None, "formal"):
                errors.append(f"{level}.segment[{pos}]_not_formal_lane")
            if item.get("source_level_local_indices") is not None and not _source_indices(item):
                errors.append(f"{level}.segment[{pos}]_source_indices_invalid")
            if item.get("source_root_l0_segment_indices") is not None and not _root_indices(item):
                errors.append(f"{level}.segment[{pos}]_root_indices_invalid")
    return sorted(set(errors))


def _formal_centers(bundle: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    by_level = bundle.get("centers_by_level")
    raw = by_level.get("L1") if isinstance(by_level, Mapping) else None
    result: list[dict[str, Any]] = []
    rejected: list[str] = []
    required = ("zd", "zg", "dd", "gg", "core_segment_indices", "segment_indices",
                "leave_global_indices", "parent_segment_idx")
    for pos, item in enumerate(raw or []):
        if not isinstance(item, Mapping):
            rejected.append(f"center[{pos}]:not_mapping")
            continue
        center = dict(item)
        absent = [key for key in required if key not in center]
        if (center.get("coordinate_lane") != "formal" or center.get("is_sure") is not True
                or center.get("parent_is_sure") is not True or absent):
            rejected.append(f"center[{pos}]:not_confirmed_formal_or_missing_fields")
            continue
        numeric = [_float(center.get(key)) for key in ("zd", "zg", "dd", "gg")]
        if any(value is None for value in numeric) or not (_float(center["dd"]) <= _float(center["zd"]) <= _float(center["zg"]) <= _float(center["gg"])):
            rejected.append(f"center[{pos}]:invalid_geometry")
            continue
        segment_indices = [_int(value) for value in center.get("segment_indices") or []]
        core_indices = [_int(value) for value in center.get("core_segment_indices") or []]
        if any(value is None for value in segment_indices + core_indices) or not segment_indices or not core_indices:
            rejected.append(f"center[{pos}]:invalid_indices")
            continue
        center["_segment_indices"] = [int(value) for value in segment_indices]
        center["_core_indices"] = [int(value) for value in core_indices]
        center["_parent_idx"] = _int(center.get("parent_segment_idx"))
        if center["_parent_idx"] is None:
            rejected.append(f"center[{pos}]:parent_segment_idx_invalid")
            continue
        raw_key = center.get("center_id") if center.get("center_id") is not None else center.get("local_center_id")
        center["_key"] = int(raw_key if raw_key is not None else pos)
        center["_ref"] = f"L1:{center['_parent_idx']}:{center['_key']}"
        result.append(center)
    result.sort(key=lambda item: (int(item["_parent_idx"] or 0), min(item["_segment_indices"])))
    return result, rejected


def _center_structure_valid(
    center: Mapping[str, Any], l1_by_idx: Mapping[int, Mapping[str, Any]], *, require_leave: bool,
) -> tuple[bool, str]:
    members = list(center.get("_segment_indices") or [])
    core = list(center.get("_core_indices") or [])
    if not _continuous(members) or len(core) != 3 or not set(core).issubset(members):
        return False, "center_members_or_core_invalid"
    if any(idx not in l1_by_idx or not _formal_sure(l1_by_idx[idx]) for idx in members):
        return False, "center_member_missing_or_unconfirmed"
    leave_raw = center.get("leave_global_indices")
    if not isinstance(leave_raw, Sequence) or isinstance(leave_raw, (str, bytes)):
        return False, "center_leave_indices_invalid"
    leave_ids = [_int(value) for value in leave_raw]
    if any(value is None for value in leave_ids) or len(set(leave_ids)) != len(leave_ids):
        return False, "center_leave_indices_invalid"
    leave_ids = [int(value) for value in leave_ids]
    if not leave_ids:
        return (False, "center_leave_missing") if require_leave else (True, "")
    if leave_ids[0] != max(members) + 1:
        return False, "center_leave_not_adjacent"
    leave = l1_by_idx.get(leave_ids[0])
    if not leave or not _formal_sure(leave):
        return False, "center_leave_missing_or_unconfirmed"
    direction = _direction(leave)
    leave_p1, leave_p2 = _float(leave.get("p1")), _float(leave.get("p2"))
    if leave_p1 is None or leave_p2 is None:
        return False, "center_leave_endpoint_invalid"
    crossed = ((direction == "up" and leave_p1 <= float(center["zg"]) < leave_p2) or
               (direction == "down" and leave_p1 >= float(center["zd"]) > leave_p2))
    if not crossed:
        return False, "center_leave_did_not_cross_boundary"
    return True, ""


def _higher_context(levels: Mapping[str, Sequence[Mapping[str, Any]]]) -> dict[str, Any]:
    directions: dict[str, str] = {}
    refs: dict[str, Any] = {}
    for level in ("L2", "L3", "L4"):
        confirmed = [dict(item) for item in levels[level] if _formal_sure(item)]
        latest = confirmed[-1] if confirmed else None
        direction = _direction(latest or {})
        directions[level] = direction if direction in {"up", "down"} else "unknown"
        refs[level] = ({"segment_idx": int(latest["idx"]), "direction": directions[level],
                        "t2": str(latest.get("t2") or "")} if latest else None)
    main = directions["L2"]
    conflicts = [level for level in ("L3", "L4")
                 if main in {"up", "down"} and directions[level] in {"up", "down"}
                 and directions[level] != main]
    return {"main_level": "L2", "main_direction": main, "directions": directions,
            "conflict_levels": conflicts, "has_conflict": bool(conflicts), "segments": refs}


def _macd_store(
    l0: Sequence[Mapping[str, Any]], l1: Sequence[Mapping[str, Any]], klines: Sequence[Mapping[str, Any]],
    periods: tuple[int, int, int],
) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]], list[str]]:
    if not klines:
        return {}, {}, ["klines_missing"]
    fast, slow, signal = periods
    if min(fast, slow, signal) <= 0 or fast >= slow:
        return {}, {}, ["macd_periods_invalid"]
    parsed: list[tuple[datetime, Mapping[str, Any]]] = []
    for pos, row in enumerate(klines):
        if not isinstance(row, Mapping):
            return {}, {}, [f"kline[{pos}]_invalid"]
        moment = _time(row.get("time") or row.get("time_key"))
        values = [_float(row.get(key)) for key in ("open", "high", "low", "close")]
        if moment is None or any(value is None for value in values):
            return {}, {}, [f"kline[{pos}]_invalid_ohlc_or_time"]
        parsed.append((moment, row))
    parsed.sort(key=lambda item: item[0])
    if any(parsed[pos][0] == parsed[pos - 1][0] for pos in range(1, len(parsed))):
        return {}, {}, ["kline_time_duplicate"]
    rows = [item[1] for item in parsed]
    try:
        macd_rows = compute_macd_rows(rows, fast=fast, slow=slow, signal=signal)
        all_values = [row.get(key) for row in macd_rows for key in ("macd", "dif", "dea")]
        if len(macd_rows) != len(rows) or any(_float(value) is None for value in all_values):
            return {}, {}, ["macd_rows_nonfinite_or_incomplete"]
        result = (
            build_segment_macd_metrics_by_idx(segments=l0, klines=rows, macd_rows=macd_rows),
            build_segment_macd_metrics_by_idx(segments=l1, klines=rows, macd_rows=macd_rows),
            [],
        )
        capture = _macd_capture.get()
        if capture is not None:
            capture.update(periods=periods, rows=macd_rows)
        return result
    except Exception as exc:  # calculation failure must remain fail-closed
        return {}, {}, [f"macd_calculation_failed:{type(exc).__name__}"]


def _metrics_ready(
    segments: Sequence[Mapping[str, Any]], metrics: Mapping[int, Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]], warmup: int,
) -> tuple[bool, list[str]]:
    if not segments:
        return False, ["macd_comparison_segments_missing"]
    missing: list[str] = []
    for item in segments:
        idx = _int(item.get("idx"))
        metric = metrics.get(int(idx or 0))
        if not isinstance(metric, Mapping) or float(metric.get("bar_count") or 0.0) <= 0:
            missing.append(f"macd_segment_{idx or 'unknown'}")
    starts = [_time(item.get("t1")) for item in segments]
    ends = [_time(item.get("t2")) for item in segments]
    if any(value is None for value in starts + ends):
        missing.append("segment_time_invalid")
    elif klines:
        times = sorted(value for value in (_time(row.get("time") or row.get("time_key")) for row in klines) if value)
        start, end = min(starts), max(ends)
        if not times or times[0] > start or times[-1] < end:
            missing.append("ohlc_interval_not_fully_covered")
        if sum(1 for value in times if value <= start) < warmup:
            missing.append("macd_warmup_insufficient")
    return not missing, missing


def _aggregate(segments: Sequence[Mapping[str, Any]], metrics: Mapping[int, Mapping[str, Any]], direction: str) -> dict[str, float] | None:
    rows = [metrics.get(int(item["idx"])) for item in segments]
    if not rows or any(not isinstance(item, Mapping) for item in rows):
        return None
    if direction == "down":
        return {"area": sum(float(item.get("negative_area") or 0.0) for item in rows),
                "peak": max(float(item.get("macd_negative_peak_abs") or 0.0) for item in rows),
                "dif_extreme": min(float(item.get("dif_low") or 0.0) for item in rows),
                "dea_extreme": min(float(item.get("dea_low") or 0.0) for item in rows)}
    return {"area": sum(float(item.get("positive_area") or 0.0) for item in rows),
            "peak": max(float(item.get("macd_positive_peak_abs", item.get("macd_positive_peak", 0.0)) or 0.0) for item in rows),
            "dif_extreme": max(float(item.get("dif_high") or 0.0) for item in rows),
            "dea_extreme": max(float(item.get("dea_high") or 0.0) for item in rows)}


def _nested_timing(
    l1_segment: Mapping[str, Any], *, side: str, l0_by_idx: Mapping[int, Mapping[str, Any]],
    l0_metrics: Mapping[int, Mapping[str, Any]], klines: Sequence[Mapping[str, Any]], warmup: int,
) -> tuple[dict[str, Any], list[str]]:
    missing: list[str] = []
    if str(l1_segment.get("source_level") or "") != "L0":
        missing.append("l1_source_level_is_not_L0")
    source = _source_indices(l1_segment)
    if not _continuous(source):
        return {}, ["l1_source_indices_missing_or_noncontinuous"]
    children = [dict(l0_by_idx[idx]) for idx in source if idx in l0_by_idx]
    if len(children) != len(source):
        return {}, ["l1_source_l0_segment_missing"]
    if any(not _formal_sure(item) for item in children):
        missing.append("l1_source_contains_unconfirmed_l0")
    child_roots = [_root_indices(item) for item in children]
    if any(not _continuous(values) for values in child_roots):
        missing.append("l0_root_mapping_missing_or_noncontinuous")
    flattened = [value for values in child_roots for value in values]
    declared_roots = _root_indices(l1_segment)
    if not _continuous(flattened) or flattened != declared_roots:
        missing.append("l1_root_mapping_mismatch")
    if not _same_price(l1_segment.get("p1"), children[0].get("p1")) or not _same_price(l1_segment.get("p2"), children[-1].get("p2")):
        missing.append("l1_source_endpoint_mismatch")
    target = _side_direction(side)
    same = [item for item in children if _direction(item) == target]
    if len(same) < 2:
        missing.append("two_same_direction_l0_legs_missing")
        return {"source_l0_indices": source}, missing
    previous, current = same[-2], same[-1]
    if current is not children[-1]:
        missing.append("latest_same_direction_l0_not_l1_terminal")
    successor = l0_by_idx.get(source[-1] + 1)
    if not successor or not _formal_sure(successor) or _direction(successor) != _opposite(target):
        missing.append("adjacent_confirmed_reverse_l0_successor_missing")
    ready, metric_missing = _metrics_ready([previous, current], l0_metrics, klines, warmup)
    missing.extend(metric_missing)
    price_break = (_low(current) < _low(previous)) if side == "buy" else (_high(current) > _high(previous))
    if not price_break:
        missing.append("nested_l0_price_extreme_not_extended")
    comparison: dict[str, Any] = {}
    if ready:
        prev_metric = _aggregate([previous], l0_metrics, target)
        curr_metric = _aggregate([current], l0_metrics, target)
        comparison = compare_leg_macd_divergence(previous_macd=prev_metric, current_macd=curr_metric, direction=target)
        if not comparison.get("strict_macd_divergence"):
            missing.append("nested_l0_macd_divergence_missing")
    return {
        "rule": "last_two_same_direction_l0_with_adjacent_confirmed_reverse_successor",
        "source_l0_indices": source,
        "previous_l0_segment_idx": int(previous["idx"]),
        "current_l0_segment_idx": int(current["idx"]),
        "reverse_successor_l0_segment_idx": _int((successor or {}).get("idx")),
        "price_extreme_extended": bool(price_break),
        "macd": comparison,
    }, sorted(set(missing))


def _center_ref(center: Mapping[str, Any]) -> dict[str, Any]:
    return {"ref": str(center["_ref"]), "center_id": int(center["_key"]), "parent_segment_idx": int(center["_parent_idx"] or 0),
            "segment_indices": list(center["_segment_indices"]), "core_segment_indices": list(center["_core_indices"]),
            "zd": float(center["zd"]), "zg": float(center["zg"]), "dd": float(center["dd"]), "gg": float(center["gg"])}


def _signal_id(kind: str, anchor: Mapping[str, Any], centers: Sequence[Mapping[str, Any]]) -> str:
    payload = {"rule": RULE_VERSION, "kind": kind, "idx": _int(anchor.get("idx")),
               "time": str(anchor.get("t2") or ""), "centers": [str(item["_ref"]) for item in centers]}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]
    return f"{RULE_VERSION}:{kind}:{digest}"


def _make_signal(
    kind: str, anchor: Mapping[str, Any], *, price: float, centers: Sequence[Mapping[str, Any]],
    evidence: Mapping[str, Any], nested: Mapping[str, Any], missing: Sequence[str], quality_missing: Sequence[str],
    observed: str,
) -> dict[str, Any]:
    side = "buy" if kind in {"B1", "B2", "B3", "OSC_BUY"} else "sell"
    absent = sorted(set(list(missing) + list(quality_missing)))
    marker_price = _float(anchor.get("p2"))
    if marker_price is None:
        marker_price = float(price)
    return {
        "id": _signal_id(kind, anchor, centers), "kind": kind, "side": side,
        "status": "candidate" if absent else "confirmed",
        "anchor": {"level": "L1", "segment_idx": int(anchor["idx"]), "time": str(anchor.get("t2") or ""),
                   "price": float(marker_price), "direction": _direction(anchor)},
        "qualification_price": float(price),
        "center_refs": [_center_ref(item) for item in centers], "structure_evidence": dict(evidence),
        "nested_evidence": dict(nested), "higher_context": {}, "missing_evidence": absent,
        "invalidation": {}, "observed_at": observed,
        "available_at": {"mode": "snapshot_only", "observed_at": observed, "known_at": None},
        "temporal_scope": "historical", "entry_eligible": False, "exit_reference": False,
        "execution_enabled": False,
    }


def _first_class_signals(
    *, l1: Sequence[Mapping[str, Any]], l2: Sequence[Mapping[str, Any]], centers: Sequence[Mapping[str, Any]],
    l0_by_idx: Mapping[int, Mapping[str, Any]], l0_metrics: Mapping[int, Mapping[str, Any]],
    l1_metrics: Mapping[int, Mapping[str, Any]], klines: Sequence[Mapping[str, Any]], warmup: int,
    quality_missing: Sequence[str], observed: str,
) -> list[dict[str, Any]]:
    l1_by_idx = _index(l1)
    result: list[dict[str, Any]] = []
    for parent in l2:
        if not _formal_sure(parent):
            continue
        parent_idx = int(parent["idx"])
        child_ids = _source_indices(parent)
        if not _continuous(child_ids) or any(idx not in l1_by_idx or not _formal_sure(l1_by_idx[idx]) for idx in child_ids):
            continue
        parent_rows = [l1_by_idx[idx] for idx in child_ids]
        direction = _direction(parent)
        if direction not in {"up", "down"}:
            continue
        owned = [item for item in centers if item["_parent_idx"] == parent_idx and set(item["_segment_indices"]).issubset(child_ids)]
        owned.sort(key=lambda item: min(item["_segment_indices"]))
        if len(owned) < 2 or any(not _center_structure_valid(item, l1_by_idx, require_leave=True)[0] for item in owned):
            continue
        pair_separation = [
            (float(curr["dd"]) > float(prev["gg"])) if direction == "up" else (float(curr["gg"]) < float(prev["dd"]))
            for prev, curr in zip(owned, owned[1:])
        ]
        if not all(pair_separation):
            continue
        previous, current = owned[-2], owned[-1]
        connector = [item for item in parent_rows if max(previous["_segment_indices"]) < int(item["idx"]) < min(current["_segment_indices"]) and _direction(item) == direction]
        outgoing = [item for item in parent_rows if int(item["idx"]) > max(current["_segment_indices"]) and _direction(item) == direction]
        anchor = parent_rows[-1]
        if not connector or not outgoing or anchor is not outgoing[-1] or _direction(anchor) != direction:
            continue
        anchor_price = _float(anchor.get("p2"))
        if anchor_price is None:
            continue
        previous_extreme = max(_high(item) for item in connector) if direction == "up" else min(_low(item) for item in connector)
        outgoing_extreme = max(_high(item) for item in outgoing) if direction == "up" else min(_low(item) for item in outgoing)
        if not _same_price(anchor_price, outgoing_extreme):
            continue
        extreme_break = anchor_price > previous_extreme if direction == "up" else anchor_price < previous_extreme
        if not extreme_break:
            continue
        missing: list[str] = []
        ready, metric_missing = _metrics_ready(connector + outgoing, l1_metrics, klines, warmup)
        missing.extend(metric_missing)
        comparison: dict[str, Any] = {}
        if ready:
            comparison = compare_leg_macd_divergence(
                previous_macd=_aggregate(connector, l1_metrics, direction),
                current_macd=_aggregate(outgoing, l1_metrics, direction), direction=direction)
            if not comparison.get("strict_macd_divergence"):
                missing.append("l1_macd_divergence_missing")
        side = "sell" if direction == "up" else "buy"
        nested, nested_missing = _nested_timing(anchor, side=side, l0_by_idx=l0_by_idx,
                                                 l0_metrics=l0_metrics, klines=klines, warmup=warmup)
        missing.extend(nested_missing)
        kind = "S1" if side == "sell" else "B1"
        result.append(_make_signal(
            kind, anchor, price=float(anchor_price), centers=[previous, current],
            evidence={"parent_l2_segment_idx": parent_idx, "parent_direction": direction,
                      "all_center_pairs_strictly_separated": True,
                      "connector_l1_segment_indices": [int(item["idx"]) for item in connector],
                      "outgoing_l1_segment_indices": [int(item["idx"]) for item in outgoing],
                      "previous_price_extreme": float(previous_extreme), "current_price_extreme": float(anchor_price),
                      "anchor_is_parent_terminal_l1": True, "l1_macd": comparison}, nested=nested, missing=missing,
            quality_missing=quality_missing, observed=observed))
    return result

def _second_class_signals(
    firsts: Sequence[Mapping[str, Any]], *, l1: Sequence[Mapping[str, Any]], l0_by_idx: Mapping[int, Mapping[str, Any]],
    l0_metrics: Mapping[int, Mapping[str, Any]], klines: Sequence[Mapping[str, Any]], warmup: int,
    centers: Sequence[Mapping[str, Any]], quality_missing: Sequence[str], observed: str,
) -> list[dict[str, Any]]:
    rows = list(l1)
    positions = {int(item["idx"]): pos for pos, item in enumerate(rows)}
    center_by_ref = {str(item["_ref"]): item for item in centers}
    result: list[dict[str, Any]] = []
    for first in firsts:
        if first.get("status") != "confirmed" or first.get("kind") not in {"B1", "S1"}:
            continue
        pos = positions.get(int(first["anchor"]["segment_idx"]))
        if pos is None or pos + 2 >= len(rows):
            continue
        leave, retest = rows[pos + 1], rows[pos + 2]
        side = str(first["side"])
        if not _formal_sure(leave) or not _formal_sure(retest):
            continue
        if _direction(leave) != ("up" if side == "buy" else "down") or _direction(retest) != _side_direction(side):
            continue
        first_price = float(first.get("qualification_price", first["anchor"]["price"]))
        retest_price = _low(retest) if side == "buy" else _high(retest)
        if retest_price is None or not (retest_price > first_price if side == "buy" else retest_price < first_price):
            continue
        refs = [center_by_ref[ref["ref"]] for ref in first.get("center_refs") or [] if ref.get("ref") in center_by_ref]
        nested, missing = _nested_timing(retest, side=side, l0_by_idx=l0_by_idx, l0_metrics=l0_metrics,
                                         klines=klines, warmup=warmup)
        result.append(_make_signal(
            "B2" if side == "buy" else "S2", retest, price=float(retest_price), centers=refs,
            evidence={"first_class_signal_id": first["id"], "first_class_anchor_price": first_price,
                      "first_reverse_leave_l1_segment_idx": int(leave["idx"]),
                      "first_retest_l1_segment_idx": int(retest["idx"]),
                      "strict_anchor_preserved": True}, nested=nested, missing=missing,
            quality_missing=quality_missing, observed=observed))
    return result


def _third_class_signal(
    *, l1: Sequence[Mapping[str, Any]], centers: Sequence[Mapping[str, Any]], l0_by_idx: Mapping[int, Mapping[str, Any]],
    l0_metrics: Mapping[int, Mapping[str, Any]], klines: Sequence[Mapping[str, Any]], warmup: int,
    quality_missing: Sequence[str], observed: str,
) -> list[dict[str, Any]]:
    if not centers:
        return []
    center = max(centers, key=lambda item: max(item["_segment_indices"]))
    l1_by_idx = _index(l1)
    valid, _ = _center_structure_valid(center, l1_by_idx, require_leave=True)
    if not valid:
        return []
    leave_ids = [int(_int(value)) for value in center.get("leave_global_indices") or []]
    leave = l1_by_idx[leave_ids[0]]
    retest = l1_by_idx.get(leave_ids[0] + 1)
    if not retest or not _formal_sure(retest) or _direction(retest) != _opposite(_direction(leave)):
        return []
    if _direction(leave) == "up" and _low(retest) is not None and _low(retest) > float(center["zg"]):
        kind, side, price = "B3", "buy", float(_low(retest))
    elif _direction(leave) == "down" and _high(retest) is not None and _high(retest) < float(center["zd"]):
        kind, side, price = "S3", "sell", float(_high(retest))
    else:
        return []
    nested, missing = _nested_timing(retest, side=side, l0_by_idx=l0_by_idx, l0_metrics=l0_metrics,
                                     klines=klines, warmup=warmup)
    return [_make_signal(
        kind, retest, price=price, centers=[center],
        evidence={"leave_l1_segment_idx": int(leave["idx"]), "first_retest_l1_segment_idx": int(retest["idx"]),
                  "retest_range": [float(_low(retest)), float(_high(retest))],
                  "leave_crossed_center_boundary": True, "strictly_outside_center": True,
                  "boundary_touch_rejected": True},
        nested=nested, missing=missing, quality_missing=quality_missing, observed=observed)]

def _oscillation_signal(
    *, l1: Sequence[Mapping[str, Any]], centers: Sequence[Mapping[str, Any]], thirds: Sequence[Mapping[str, Any]],
    l1_metrics: Mapping[int, Mapping[str, Any]], l0_by_idx: Mapping[int, Mapping[str, Any]],
    l0_metrics: Mapping[int, Mapping[str, Any]], klines: Sequence[Mapping[str, Any]], warmup: int,
    quality_missing: Sequence[str], observed: str,
) -> list[dict[str, Any]]:
    if not centers:
        return []
    center = max(centers, key=lambda item: max(item["_segment_indices"]))
    # A structurally valid third-class departure retires the old centre even
    # when its lower-level timing evidence is still incomplete.
    if any(item.get("center_refs", [{}])[0].get("ref") == str(center["_ref"]) for item in thirds):
        return []
    l1_by_idx = _index(l1)
    valid, _ = _center_structure_valid(center, l1_by_idx, require_leave=False)
    if not valid:
        return []
    member_rows = [l1_by_idx[idx] for idx in center["_segment_indices"]]
    anchor = member_rows[-1]
    if int(anchor["idx"]) <= max(center["_core_indices"]):
        return []
    anchor_low, anchor_high = _low(anchor), _high(anchor)
    if anchor_low is None or anchor_high is None or anchor_high < float(center["zd"]) or anchor_low > float(center["zg"]):
        return []
    direction = _direction(anchor)
    same = [item for item in member_rows[:-1] if _direction(item) == direction]
    if not same:
        return []
    previous = same[-1]
    if direction == "down" and anchor_low <= float(center["zd"]):
        kind, side, price = "OSC_BUY", "buy", float(anchor_low)
    elif direction == "up" and anchor_high >= float(center["zg"]):
        kind, side, price = "OSC_SELL", "sell", float(anchor_high)
    else:
        return []
    ready, missing = _metrics_ready([previous, anchor], l1_metrics, klines, warmup)
    comparison: dict[str, Any] = {}
    if ready:
        comparison = compare_leg_macd_divergence(previous_macd=_aggregate([previous], l1_metrics, direction),
                                                 current_macd=_aggregate([anchor], l1_metrics, direction), direction=direction)
        if not comparison.get("strict_macd_divergence"):
            missing.append("l1_oscillation_momentum_not_shrinking")
    nested, nested_missing = _nested_timing(anchor, side=side, l0_by_idx=l0_by_idx,
                                             l0_metrics=l0_metrics, klines=klines, warmup=warmup)
    missing.extend(nested_missing)
    return [_make_signal(
        kind, anchor, price=price, centers=[center],
        evidence={"oscillation_only": True, "not_fourth_class": True, "still_intersects_center": True,
                  "previous_same_direction_l1_segment_idx": int(previous["idx"]), "l1_macd": comparison},
        nested=nested, missing=missing, quality_missing=quality_missing, observed=observed)]

def _apply_lifecycle_and_policy(
    signals: list[dict[str, Any]], *, l0: Sequence[Mapping[str, Any]], l1: Sequence[Mapping[str, Any]],
    higher: Mapping[str, Any], policy: str, source_cutoff: datetime | None, observed_at: datetime,
) -> None:
    l0_by_idx = _index(l0)
    l1_by_idx = _index(l1)
    confirmed_indices = [idx for idx, item in l1_by_idx.items() if _formal_sure(item)]
    latest_idx = max(confirmed_indices, default=0)
    snapshot_lag_seconds = ((observed_at - source_cutoff).total_seconds() if source_cutoff else None)
    for signal in signals:
        anchor_idx = int(signal["anchor"]["segment_idx"])
        side, kind = str(signal["side"]), str(signal["kind"])
        later = [item for idx, item in l1_by_idx.items() if idx > anchor_idx and _formal_sure(item)]
        anchor_l1 = l1_by_idx.get(anchor_idx) or {}
        anchor_roots = _root_indices(anchor_l1)
        last_root_idx = anchor_roots[-1] if anchor_roots else 0
        trailing_l0 = [item for item in l0_by_idx.values() if _formal_sure(item)
                       and any(root_idx > last_root_idx for root_idx in _root_indices(item))]
        invalidation_rows = later + trailing_l0
        price = float(signal.get("qualification_price", signal["anchor"]["price"]))
        invalidated = False
        reason = ""
        if kind in {"B3", "S3"} and signal["center_refs"]:
            center = signal["center_refs"][-1]
            invalidated = any((_low(item) <= float(center["zg"])) if side == "buy" else (_high(item) >= float(center["zd"])) for item in invalidation_rows)
            reason = "returned_to_center_boundary" if invalidated else "strict_center_boundary"
        else:
            invalidated = any((_low(item) < price) if side == "buy" else (_high(item) > price) for item in invalidation_rows)
            reason = "anchor_extreme_broken" if invalidated else "anchor_extreme"
        signal["invalidation"] = {"rule": reason, "price": (float(signal["center_refs"][-1]["zg"] if side == "buy" else signal["center_refs"][-1]["zd"])
                                  if kind in {"B3", "S3"} and signal["center_refs"] else price),
                                  "triggered": bool(invalidated),
                                  "trailing_formal_l0_checked": len(trailing_l0),
                                  "anchor_last_root_l0_segment_idx": last_root_idx}
        if invalidated:
            signal["status"] = "invalidated"
        current = anchor_idx == latest_idx and not invalidated
        signal["temporal_scope"] = "current" if current else "historical"
        signal["higher_context"] = dict(higher)
        main = higher.get("main_direction")
        aligned = (side == "buy" and main == "up") or (side == "sell" and main == "down")
        if policy == "with_trend":
            policy_ok = bool(aligned and not higher.get("has_conflict"))
        elif policy == "allow_reversal":
            policy_ok = bool(kind in {"B1", "S1"} or aligned)
        else:  # annotate_only records that structure passed; it never enables execution.
            policy_ok = True
        structure_policy_eligible = bool(signal["status"] == "confirmed" and current and policy_ok)
        # Bundles contain no historical known_at.  Therefore this API never
        # claims an executable entry, even when the current structure passes.
        signal["structure_policy_eligible"] = structure_policy_eligible
        signal["entry_eligible"] = False
        signal["exit_reference"] = bool(signal["status"] == "confirmed")
        signal["execution_enabled"] = False
        signal["eligibility"] = {"policy_passed": bool(policy_ok),
                                 "structure_policy_eligible": structure_policy_eligible,
                                 "snapshot_lag_seconds": snapshot_lag_seconds,
                                 "snapshot_only": True, "execution_enabled": False,
                                 "entry_block_reason": "historical_known_at_unavailable"}

def analyze_nested_bsp(
    bundle: Mapping[str, Any], *, klines: Sequence[Mapping[str, Any]] = (), observed_at: str | None = None,
    direction_policy: str = "with_trend", macd_periods: tuple[int, int, int] = (24, 52, 18),
) -> dict[str, Any]:
    """Analyze formal L1 BSP structure with strict L0 timing evidence.

    ``available_at`` is intentionally snapshot-only because the delivery
    bundle does not retain the historical ``known_at`` of each source fact.
    Naive market timestamps are compared as one broker wall-clock lane; this
    function does not claim that they are UTC exchange timestamps.
    """
    if direction_policy not in {"with_trend", "allow_reversal", "annotate_only"}:
        raise ValueError("direction_policy must be with_trend, allow_reversal, or annotate_only")
    if len(macd_periods) != 3:
        raise ValueError("macd_periods must contain fast, slow, signal")
    observed_dt = _time(observed_at) if observed_at else datetime.now(timezone.utc)
    if observed_dt is None:
        raise ValueError("observed_at is not a supported timestamp")
    observed = _iso(observed_dt)
    input_errors = _input_integrity(bundle)
    levels = {level: _segments(bundle, level) for level in ("L0", "L1", "L2", "L3", "L4")}
    quality_ok, quality_missing = _quality_gate(bundle)
    centers, rejected_centers = _formal_centers(bundle)

    cutoff_candidates = [_time(item.get("t2")) for rows in levels.values() for item in rows]
    watch_levels = bundle.get("watch_segments_by_level")
    if isinstance(watch_levels, Mapping):
        cutoff_candidates.extend(
            _time(item.get("t2")) for level in ("L0", "L1", "L2", "L3", "L4")
            for item in (watch_levels.get(level) or []) if isinstance(item, Mapping)
        )
    source_cutoff = max((value for value in cutoff_candidates if value is not None), default=None)
    time_errors: list[str] = []
    generated_at = _time(bundle.get("generated_at"))
    if source_cutoff is not None and observed_dt < source_cutoff:
        time_errors.append("observed_at_precedes_structure_cutoff")
    if generated_at is not None and observed_dt < generated_at:
        time_errors.append("observed_at_precedes_bundle_generated_at")

    # Future OHLC rows must not update MACD evidence for an older structure.
    causal_klines: list[Mapping[str, Any]] = []
    for row in klines:
        if not isinstance(row, Mapping):
            causal_klines.append(row)  # type: ignore[arg-type]
            continue
        row_time = _time(row.get("time") or row.get("time_key"))
        if row_time is None or source_cutoff is None or row_time <= source_cutoff:
            causal_klines.append(row)
    l0_by_idx = _index(levels["L0"])
    l0_metrics, l1_metrics, macd_missing = _macd_store(
        levels["L0"], levels["L1"], causal_klines, tuple(int(v) for v in macd_periods))
    warmup = int(macd_periods[1]) + int(macd_periods[2])
    center_errors = [f"formal_center_rejected:{item}" for item in rejected_centers]
    common_missing = sorted(set(list(quality_missing) + input_errors + time_errors + center_errors + list(macd_missing)))
    firsts = _first_class_signals(l1=levels["L1"], l2=levels["L2"], centers=centers,
                                  l0_by_idx=l0_by_idx, l0_metrics=l0_metrics, l1_metrics=l1_metrics,
                                  klines=causal_klines, warmup=warmup, quality_missing=common_missing, observed=observed)
    seconds = _second_class_signals(firsts, l1=levels["L1"], l0_by_idx=l0_by_idx, l0_metrics=l0_metrics,
                                    klines=causal_klines, warmup=warmup, centers=centers,
                                    quality_missing=common_missing, observed=observed)
    thirds = _third_class_signal(l1=levels["L1"], centers=centers, l0_by_idx=l0_by_idx,
                                 l0_metrics=l0_metrics, klines=causal_klines, warmup=warmup,
                                 quality_missing=common_missing, observed=observed)
    oscillation = _oscillation_signal(l1=levels["L1"], centers=centers, thirds=thirds,
                                      l1_metrics=l1_metrics, l0_by_idx=l0_by_idx, l0_metrics=l0_metrics,
                                      klines=causal_klines, warmup=warmup, quality_missing=common_missing, observed=observed)
    signals = firsts + seconds + thirds + oscillation
    higher = _higher_context(levels)
    _apply_lifecycle_and_policy(signals, l0=levels["L0"], l1=levels["L1"], higher=higher,
                                policy=direction_policy, source_cutoff=source_cutoff, observed_at=observed_dt)
    signals.sort(key=lambda item: (int(item["anchor"]["segment_idx"]), item["kind"], item["id"]))
    counts = {kind: sum(1 for item in signals if item["kind"] == kind) for kind in sorted(_KINDS)}
    blocked = bool(common_missing and any(item not in {"klines_missing"} for item in common_missing))
    return {
        "schema_version": SCHEMA_VERSION, "rule_version": RULE_VERSION,
        "symbol": str(bundle.get("symbol") or ""), "observed_at": observed,
        "source_cutoff": _iso(source_cutoff) if source_cutoff else None,
        "availability": {"mode": "snapshot_only", "historical_known_at_available": False,
                         "execution_enabled": False, "timestamp_assumption": "broker_wall_clock_single_lane"},
        "policy": {"direction_policy": direction_policy, "macd_periods": list(macd_periods),
                   "l2_is_main_direction": True, "l3_l4_conflict_blocks_with_trend": True},
        "signals": signals,
        "summary": {"signal_count": len(signals), "counts_by_kind": counts,
                    "confirmed_count": sum(1 for item in signals if item["status"] == "confirmed"),
                    "candidate_count": sum(1 for item in signals if item["status"] == "candidate"),
                    "invalidated_count": sum(1 for item in signals if item["status"] == "invalidated"),
                    "entry_eligible_count": sum(1 for item in signals if item["entry_eligible"]),
                    "structure_policy_eligible_count": sum(1 for item in signals if item.get("structure_policy_eligible")),
                    "quality_blocked": bool(not quality_ok or blocked)},
        "diagnostics": {"quality_gate_passed": quality_ok, "quality_gate_missing": quality_missing,
                        "input_integrity_errors": input_errors, "time_errors": time_errors,
                        "formal_level_counts": {level: len(rows) for level, rows in levels.items()},
                        "formal_l1_center_count": len(centers), "rejected_l1_centers": rejected_centers,
                        "watch_center_count": len(((bundle.get("watch_centers_by_level") or {}).get("L1") or []))
                        if isinstance(bundle.get("watch_centers_by_level") or {}, Mapping) else 0,
                        "macd_missing": macd_missing, "future_kline_count_ignored": len(klines) - len(causal_klines),
                        "higher_context": higher,
                        "snapshot_only_reason": "bundle_has_no_historical_known_at"},
    }


__all__ = ["analyze_nested_bsp", "RULE_VERSION", "SCHEMA_VERSION"]
