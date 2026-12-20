from __future__ import annotations

"""Live, read-only interval-nesting hypotheses over a delivered V24 bundle.

The module never mutates the bundle and never promotes a boundary-pending
unit into the formal lane.  Provisional parents and centres are observations
only; execution remains disabled by construction.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from typing import Any, Mapping, Sequence

from . import nested_bsp as _snapshot
from .macd_divergence import compare_leg_macd_divergence
from .l0_terminal import analyze_l0_terminals, l0_terminal_identity


SCHEMA_VERSION = "nested_live_observation_v1"
RULE_VERSION = "nested_live_v2_internal_terminal"
_BUY_KINDS = {"B1", "B2", "B3", "OSC_BUY"}
_LEVELS = ("L0", "L1", "L2", "L3", "L4")


def _finite(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _positive_int(value: Any) -> int | None:
    try:
        result = int(value)
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or row.get("dir") or "").strip().lower()
    if value in {"up", "down"}:
        return value
    p1, p2 = _finite(row.get("p1")), _finite(row.get("p2"))
    if p1 is None or p2 is None or p1 == p2:
        return "unknown"
    return "up" if p2 > p1 else "down"


def _opposite(direction: str) -> str:
    return "down" if direction == "up" else "up" if direction == "down" else "unknown"


def _low(row: Mapping[str, Any]) -> float | None:
    values = [_finite(row.get(key)) for key in ("low", "p1", "p2")]
    finite = [value for value in values if value is not None]
    return min(finite) if finite else None


def _high(row: Mapping[str, Any]) -> float | None:
    values = [_finite(row.get(key)) for key in ("high", "p1", "p2")]
    finite = [value for value in values if value is not None]
    return max(finite) if finite else None


def _parse_time(value: Any, *, assume_utc: bool) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None and assume_utc:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _utc(value: Any, *, default_now: bool = False) -> datetime:
    parsed = _parse_time(value, assume_utc=True)
    if parsed is None:
        if default_now:
            return datetime.now(timezone.utc)
        raise ValueError("observed_at must be an ISO datetime")
    return parsed.astimezone(timezone.utc)


def _iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _confirmed(row: Mapping[str, Any]) -> bool:
    if row.get("is_sure") is not True or row.get("confirmed") is False:
        return False
    if any(row.get(key) is True for key in ("pending", "is_pending", "forming", "is_forming")):
        return False
    blocked = {"pending", "forming", "watch", "unconfirmed", "boundary_pending", "rejected"}
    return all(str(row.get(key) or "").strip().lower() not in blocked
               for key in ("status", "confirmation_status", "confirmation_state", "unit_type"))


def _indices(row: Mapping[str, Any], key: str = "source_level_local_indices") -> list[int]:
    raw = row.get(key)
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return []
    result = [_positive_int(value) for value in raw]
    if any(value is None for value in result) or len(set(result)) != len(result):
        return []
    return [int(value) for value in result]


def _continuous(values: Sequence[int]) -> bool:
    return bool(values) and list(values) == list(range(values[0], values[-1] + 1))


def _formal_rows(bundle: Mapping[str, Any], level: str) -> list[dict[str, Any]]:
    levels = bundle.get("levels")
    payload = levels.get(level) if isinstance(levels, Mapping) else None
    raw = payload.get("segments") if isinstance(payload, Mapping) else None
    rows = [dict(row) for row in (raw or []) if isinstance(row, Mapping) and _positive_int(row.get("idx"))]
    return sorted(rows, key=lambda row: int(row["idx"]))


def _watch_rows(bundle: Mapping[str, Any], level: str) -> list[dict[str, Any]]:
    lanes = bundle.get("watch_segments_by_level")
    raw = lanes.get(level) if isinstance(lanes, Mapping) else None
    if not isinstance(raw, Sequence):
        levels = bundle.get("levels")
        payload = levels.get(level) if isinstance(levels, Mapping) else None
        raw = payload.get("watch_segments") if isinstance(payload, Mapping) else None
    rows = [dict(row) for row in (raw or []) if isinstance(row, Mapping) and _positive_int(row.get("idx"))]
    return sorted(rows, key=lambda row: int(row["idx"]))


def _same_segment_identity(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    if str(left.get("t1") or "") != str(right.get("t1") or ""):
        return False
    if str(left.get("t2") or "") != str(right.get("t2") or ""):
        return False
    return (_direction(left) == _direction(right)
            and _finite(left.get("p1")) == _finite(right.get("p1"))
            and _finite(left.get("p2")) == _finite(right.get("p2")))


def _canonical_match(row: Mapping[str, Any], candidates: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    matches = [dict(item) for item in candidates if _same_segment_identity(row, item)]
    if not matches:
        return None
    # Formal identity wins only when the structural identity is identical; the
    # analysis row still supplies its own lane-local idx/status below.
    matches.sort(key=lambda item: (bool(item.get("provisional")), not _confirmed(item)))
    return matches[0]


def _source_rows(bundle: Mapping[str, Any], level: str) -> list[dict[str, Any]]:
    # The analysis payload owns classification coordinates but has stripped
    # root provenance.  Reattach provenance only by stable structural identity.
    payload = _analysis_payload(bundle, level)
    raw = payload.get("segments") if isinstance(payload, Mapping) else None
    payload_rows = [dict(row) for row in (raw or [])
                    if isinstance(row, Mapping) and _positive_int(row.get("idx"))]
    if not payload_rows:
        return _formal_rows(bundle, level)
    candidates = _formal_rows(bundle, level) + _watch_rows(bundle, level)
    result: list[dict[str, Any]] = []
    for payload_row in payload_rows:
        matched = _canonical_match(payload_row, candidates)
        if matched is None:
            continue
        merged = dict(matched)
        lane_idx = int(payload_row["idx"])
        merged.update(payload_row)
        merged["idx"] = lane_idx
        # These fields are absent from stripped payloads and may only come
        # from the identity-matched physical segment.
        for key in ("source_level_local_indices", "source_root_l0_segment_indices"):
            if key not in payload_row and key in matched:
                merged[key] = list(matched[key])
        result.append(merged)
    return sorted(result, key=lambda row: int(row["idx"]))


def _analysis_payload(bundle: Mapping[str, Any], level: str) -> Mapping[str, Any]:
    report = bundle.get("analysis_report")
    raw = report.get("levels") if isinstance(report, Mapping) else None
    if isinstance(raw, Mapping):
        item = raw.get(level)
        return item.get("payload") if isinstance(item, Mapping) and isinstance(item.get("payload"), Mapping) else {}
    for item in raw or []:
        if isinstance(item, Mapping) and str(item.get("level")) == level:
            return item.get("payload") if isinstance(item.get("payload"), Mapping) else {}
    return {}


def _pending_observation(bundle: Mapping[str, Any], level: str) -> tuple[dict[str, Any] | None, list[str]]:
    payload = _analysis_payload(bundle, level)
    pending = payload.get("final_boundary_pending_units")
    if not isinstance(pending, Sequence) or not pending:
        return None, []
    unit = pending[-1] if isinstance(pending[-1], Mapping) else {}
    ids = [_positive_int(value) for value in (unit.get("segment_indices") or [])]
    if any(value is None for value in ids) or not _continuous([int(value) for value in ids]):
        return None, [f"{level}.pending_indices_invalid"]
    ids = [int(value) for value in ids]
    source = _source_rows(bundle, level)
    by_idx = {int(row["idx"]): row for row in source}
    if not source or ids[-1] != int(source[-1]["idx"]) or any(idx not in by_idx for idx in ids):
        return None, [f"{level}.pending_not_physical_suffix"]
    rows = [by_idx[idx] for idx in ids]
    seen_unconfirmed = False
    for row in rows:
        sure = _confirmed(row)
        if seen_unconfirmed and sure:
            return None, [f"{level}.pending_internal_unconfirmed_atom"]
        seen_unconfirmed = seen_unconfirmed or not sure
    roots: list[int] = []
    for row in rows:
        mapped = _indices(row, "source_root_l0_segment_indices")
        if not mapped or not _continuous(mapped):
            return None, [f"{level}.pending_root_provenance_invalid"]
        roots.extend(mapped)
    if len(set(roots)) != len(roots) or not _continuous(roots):
        return None, [f"{level}.pending_root_provenance_noncontinuous"]
    p1, p2 = _finite(rows[0].get("p1")), _finite(rows[-1].get("p2"))
    if p1 is None or p2 is None:
        return None, [f"{level}.pending_endpoint_invalid"]
    declared = str(unit.get("direction") or "").lower()
    direction = declared if declared in {"up", "down"} else ("up" if p2 > p1 else "down")
    child_number = int(level[1:]) + 1
    same_direction = [row for row in rows if _direction(row) == direction]
    terminal_extreme = same_direction[-1] if same_direction else rows[-1]
    extreme_price = _finite(terminal_extreme.get("p2"))
    return {
        "idx": max((int(row["idx"]) for row in _formal_rows(bundle, f"L{child_number}")), default=0) + 1,
        "level": f"L{child_number}", "source_level": level, "provisional": True,
        "is_sure": False, "direction": direction, "p1": p1, "p2": p2,
        "t1": str(rows[0].get("t1") or ""), "t2": str(rows[-1].get("t2") or ""),
        "source_level_local_indices": ids, "source_root_l0_segment_indices": roots,
        "confirmed_source_prefix_indices": [int(row["idx"]) for row in rows if _confirmed(row)],
        "unconfirmed_source_suffix_indices": [int(row["idx"]) for row in rows if not _confirmed(row)],
        "boundary_pending_unit_id": unit.get("final_unit_id"),
        "developing_extreme": {"time": str(terminal_extreme.get("t2") or ""),
                               "price": extreme_price,
                               "source_idx": int(terminal_extreme["idx"]),
                               "direction": direction},
        "recursive_projection_blocked": True,
    }, []


def _quality_missing(bundle: Mapping[str, Any]) -> list[str]:
    manifest = bundle.get("manifest")
    gate = manifest.get("quality_gate") if isinstance(manifest, Mapping) else None
    if not isinstance(gate, Mapping):
        return ["quality_gate_missing"]
    missing = [f"quality_gate.{field}" for field in
               ("structural_validation_passed", "sidepath_production_ready", "strict_zero_audit_failure")
               if gate.get(field) is not True]
    if int(gate.get("unresolved_failure_count") or 0):
        missing.append("quality_gate.unresolved_failure_count")
    return missing


def _future_source_errors(
    rows: Sequence[Mapping[str, Any]], *, observed: datetime, market_wall: datetime | None,
) -> list[str]:
    errors: list[str] = []
    for row in rows:
        for field in ("t1", "t2"):
            parsed = _parse_time(row.get(field), assume_utc=False)
            if parsed is None:
                continue
            if parsed.tzinfo is not None:
                if parsed.astimezone(timezone.utc) > observed:
                    errors.append(f"future_source:{row.get('idx')}:{field}")
            elif market_wall is not None and parsed > market_wall.replace(tzinfo=None):
                errors.append(f"future_source:{row.get('idx')}:{field}")
    return sorted(set(errors))


def _context(formal: Mapping[str, Sequence[Mapping[str, Any]]], pending: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    levels: dict[str, Any] = {}
    for level in ("L1", "L2", "L3", "L4"):
        complete = [row for row in formal[level] if _confirmed(row)]
        latest = complete[-1] if complete else None
        developing = pending.get(level)
        levels[level] = {
            "completed": ({"direction": _direction(latest), "time": str(latest.get("t2") or ""),
                           "price": _finite(latest.get("p2"))} if latest else None),
            "developing": ({"direction": _direction(developing), "time": str(developing.get("t2") or ""),
                            "price": _finite(developing.get("p2")), "formal_projection": False}
                           if developing else None),
        }
    l2 = levels["L2"]
    main_item = l2.get("developing") or l2.get("completed")
    main_source = "L2.developing" if l2.get("developing") else "L2.completed" if l2.get("completed") else None
    main_direction = str((main_item or {}).get("direction") or "unknown")
    conflicts = []
    if main_direction in {"up", "down"}:
        for level in ("L3", "L4"):
            completed = levels[level].get("completed")
            if isinstance(completed, Mapping) and completed.get("direction") in {"up", "down"}                     and completed.get("direction") != main_direction:
                conflicts.append({"level": level, "direction": completed["direction"], "source": f"{level}.completed"})
    return {"levels": levels, "main_direction": main_direction,
            "main_direction_source": main_source, "conflicts": conflicts,
            "higher_completed_and_developing_are_parallel_observations": True}


def _center_key(center: Mapping[str, Any], rows: Mapping[int, Mapping[str, Any]]) -> str:
    parts: list[Any] = []
    for idx in center["_core_indices"]:
        row = rows[idx]
        parts.extend((str(row.get("t1") or ""), _finite(row.get("p1"))))
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()[:12]


def _validated_centers(
    bundle: Mapping[str, Any], l1_rows: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    canonical = [row for row in l1_rows if _positive_int(row.get("idx"))]
    formal_by_idx = {int(row["idx"]): row for row in canonical if not row.get("provisional")}
    watch_by_idx = {int(row["idx"]): row for row in _watch_rows(bundle, "L1")}
    accepted: list[dict[str, Any]] = []
    rejected: list[str] = []
    for lane, key, local_by_idx in (("formal", "centers_by_level", formal_by_idx),
                                    ("watch", "watch_centers_by_level", watch_by_idx)):
        source = bundle.get(key)
        raw = source.get("L1") if isinstance(source, Mapping) else None
        for pos, value in enumerate(raw or []):
            if not isinstance(value, Mapping):
                rejected.append(f"{lane}[{pos}]:not_mapping")
                continue
            center = dict(value)
            if center.get("watch_reason") == "r4f_common_watch_only":
                continue
            local_members = [_positive_int(item) for item in (center.get("segment_indices") or [])]
            local_core = [_positive_int(item) for item in (center.get("core_segment_indices") or [])]
            if any(item is None for item in local_members + local_core) or len(local_core) < 3 or len(local_members) >= 9:
                rejected.append(f"{lane}[{pos}]:member_or_core_count")
                continue
            local_members = [int(item) for item in local_members]
            local_core = [int(item) for item in local_core]
            if not _continuous(local_members) or not _continuous(local_core) or not set(local_core).issubset(local_members):
                rejected.append(f"{lane}[{pos}]:indices_noncontinuous")
                continue
            local_rows = [local_by_idx.get(idx) for idx in local_members]
            if any(row is None or not _confirmed(row) for row in local_rows):
                rejected.append(f"{lane}[{pos}]:members_not_complete_confirmed")
                continue
            if lane == "watch":
                mapped = [_canonical_match(row, canonical) for row in local_rows]
                if any(row is None for row in mapped):
                    rejected.append(f"{lane}[{pos}]:member_identity_not_in_canonical_l1")
                    continue
                rows = [dict(row) for row in mapped]
                members = [int(row["idx"]) for row in rows]
                core_rows = rows[:len(local_core)] if local_core == local_members[:len(local_core)] else [
                    rows[local_members.index(idx)] for idx in local_core]
                core = [int(row["idx"]) for row in core_rows]
            else:
                rows = [dict(row) for row in local_rows]
                members, core = local_members, local_core
            by_idx = {int(row["idx"]): row for row in rows}
            lows = [_low(by_idx[idx]) for idx in core]
            highs = [_high(by_idx[idx]) for idx in core]
            if any(number is None for number in lows + highs):
                rejected.append(f"{lane}[{pos}]:core_geometry_missing")
                continue
            zd, zg = max(float(number) for number in lows), min(float(number) for number in highs)
            if zd > zg:
                rejected.append(f"{lane}[{pos}]:core_has_no_real_overlap")
                continue
            dd = min(float(_low(by_idx[idx])) for idx in members)
            gg = max(float(_high(by_idx[idx])) for idx in members)
            parent_key = (f"formal:{center.get('parent_segment_idx')}" if lane == "formal" else
                          f"watch:{center.get('parent_scope_fingerprint') or center.get('parent_segment_name')}")
            parent_canonical: list[int] = []
            raw_parent = _indices(center, "parent_source_level_local_indices")
            if lane == "watch" and raw_parent:
                raw_parent_rows = [watch_by_idx.get(idx) for idx in raw_parent]
                mapped_parent = [_canonical_match(row, canonical) if row is not None else None
                                 for row in raw_parent_rows]
                if any(row is None for row in mapped_parent):
                    rejected.append(f"{lane}[{pos}]:parent_domain_identity_not_in_canonical_l1")
                    continue
                parent_canonical = [int(row["idx"]) for row in mapped_parent]
            center.update(_lane=lane, _segment_indices=members, _core_indices=core,
                          _parent_key=parent_key,
                          _parent_source_level_local_indices_raw=raw_parent,
                          _parent_canonical_indices=parent_canonical,
                          _key=_center_key({"_core_indices": core}, by_idx),
                          zd=zd, zg=zg, dd=dd, gg=gg)
            accepted.append(center)
    accepted.sort(key=lambda center: max(center["_core_indices"]))
    return accepted, rejected


def _center_ref(center: Mapping[str, Any]) -> dict[str, Any]:
    return {"key": center["_key"], "lane": center["_lane"],
            "core_segment_indices": list(center["_core_indices"]),
            "segment_indices": list(center["_segment_indices"]),
            "zd": float(center["zd"]), "zg": float(center["zg"]),
            "dd": float(center["dd"]), "gg": float(center["gg"])}


def _causal_klines(klines: Sequence[Mapping[str, Any]], market_wall: datetime | None) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in klines:
        if not isinstance(row, Mapping):
            continue
        parsed = _parse_time(row.get("time") or row.get("time_key"), assume_utc=False)
        if market_wall is None or parsed is None:
            result.append(dict(row))
            continue
        left = parsed.replace(tzinfo=None) if parsed.tzinfo is not None else parsed
        if left <= market_wall.replace(tzinfo=None):
            result.append(dict(row))
    return result


def _macd_store(
    l0: Sequence[Mapping[str, Any]], l1: Sequence[Mapping[str, Any]], klines: Sequence[Mapping[str, Any]],
) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]], list[str]]:
    l0_metrics, l1_metrics, errors = _snapshot._macd_store(l0, l1, klines, (24, 52, 18))
    return l0_metrics, l1_metrics, list(errors)


def _children_by_root(
    parent: Mapping[str, Any], children: Sequence[Mapping[str, Any]],
) -> tuple[list[Mapping[str, Any]], list[str]]:
    """Bind child geometry through root provenance, not a different lane's idx.

    Formal projection may remove a historical left prefix before assigning its
    local child coordinates. Analysis-row coordinates still include that prefix.
    Root membership and both endpoints must agree before changing coordinates.
    """
    local_ids = _indices(parent)
    declared = _indices(parent, "source_root_l0_segment_indices")
    if not _continuous(local_ids) or not _continuous(declared):
        return [], ["source_provenance_missing"]
    root_set = set(declared)
    rows = [row for row in sorted(children, key=lambda row: int(row["idx"]))
            if _continuous(_indices(row, "source_root_l0_segment_indices"))
            and set(_indices(row, "source_root_l0_segment_indices")).issubset(root_set)]
    flattened = [root for row in rows for root in _indices(row, "source_root_l0_segment_indices")]
    if len(rows) != len(local_ids) or flattened != declared:
        return [], ["root_provenance_mismatch"]
    if (str(rows[0].get("t1") or "") != str(parent.get("t1") or "")
            or str(rows[-1].get("t2") or "") != str(parent.get("t2") or "")
            or _finite(rows[0].get("p1")) != _finite(parent.get("p1"))
            or _finite(rows[-1].get("p2")) != _finite(parent.get("p2"))):
        return [], ["source_endpoint_mismatch"]
    return rows, []


def _nested_timing(
    anchor: Mapping[str, Any], *, trend: str, l0_by_idx: Mapping[int, Mapping[str, Any]],
    metrics: Mapping[int, Mapping[str, Any]], klines: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], list[str], bool]:
    declared_ids = _indices(anchor)
    rows, provenance_missing = _children_by_root(anchor, list(l0_by_idx.values()))
    if provenance_missing:
        return {"declared_source_local_indices": declared_ids}, [f"l0_{item}" for item in provenance_missing], False
    ids = [int(row["idx"]) for row in rows]
    confirmed = [row for row in rows if _confirmed(row)]
    if [int(row["idx"]) for row in confirmed] != ids[:len(confirmed)]:
        return {"source_l0_indices": ids}, ["internal_unconfirmed_l0_atom"], False
    # Internal evidence belongs to the actual last same-direction L0, including
    # a growing L0. Never substitute an older, already-confirmed leg.
    if any(row.get("_terminal_source_supplied") for row in rows):
        same_rows = [row for row in rows if _direction(row) == trend]
        if not same_rows:
            return {"source_l0_indices": ids}, ["terminal_l0_direction_missing"], False
        current = same_rows[-1]
        terminal = current.get("_terminal_observation")
        evidence = {"source_l0_indices": ids, "declared_source_local_indices": declared_ids,
                    "current_l0_segment_idx": int(current["idx"]),
                    "confirmed_prefix_indices": [int(row["idx"]) for row in confirmed],
                    "timing_mode": "l0_internal_terminal", "terminal_evidence": terminal,
                    "reverse_successor_confirmed": False}
        if not isinstance(terminal, Mapping):
            return evidence, ["l0_internal_evidence_missing"], False
        ready = terminal.get("timing_ready") is True
        missing = list(terminal.get("missing_evidence") or []) if not ready else []
        if not ready and not missing:
            missing.append("l0_internal_reversal_evidence_missing")
        return evidence, missing, ready
    same = [row for row in confirmed if _direction(row) == trend]
    evidence = {"source_l0_indices": ids,
                "confirmed_prefix_indices": [int(row["idx"]) for row in confirmed]}
    if len(same) < 2:
        return evidence, ["two_same_direction_l0_legs_missing"], False
    previous, current = same[-2], same[-1]
    newer_same = [row for row in rows if int(row["idx"]) > int(current["idx"])
                  and _direction(row) == trend]
    successor = l0_by_idx.get(int(current["idx"]) + 1)
    evidence.update(previous_l0_segment_idx=int(previous["idx"]), current_l0_segment_idx=int(current["idx"]),
                    reverse_successor_l0_segment_idx=_positive_int((successor or {}).get("idx")))
    missing: list[str] = []
    if newer_same:
        missing.append("newer_same_direction_l0_leg_not_confirmed")
    price_break = (_low(current) < _low(previous)) if trend == "down" else (_high(current) > _high(previous))
    if not price_break:
        missing.append("new_same_direction_extreme_missing")
    successor_in_scope = int((successor or {}).get("idx") or 0) in ids
    reverse_confirmed = bool(successor and _confirmed(successor)
                             and _direction(successor) == _opposite(trend)
                             and (successor_in_scope or not anchor.get("provisional")))
    if not reverse_confirmed:
        missing.append("confirmed_reverse_l0_successor_missing")
    ready, metric_missing = _snapshot._metrics_ready([previous, current], metrics, klines, 70)
    comparison: dict[str, Any] = {}
    if not ready:
        missing.extend(f"l0_{item}" for item in metric_missing)
    elif not _confirmed(current):
        missing.append("current_l0_macd_incomplete")
    else:
        comparison = compare_leg_macd_divergence(
            previous_macd=_snapshot._aggregate([previous], metrics, trend),
            current_macd=_snapshot._aggregate([current], metrics, trend), direction=trend)
        if not comparison.get("strict_macd_divergence"):
            missing.append("strict_l0_macd_divergence_missing")
    evidence.update(price_extreme_extended=bool(price_break), reverse_successor_confirmed=reverse_confirmed,
                    terminal_same_direction_leg=not newer_same, macd=comparison)
    return evidence, sorted(set(missing)), not missing


def _policy_passes(side: str, context: Mapping[str, Any], policy: str) -> bool:
    if policy == "annotate_only":
        return True
    wanted = "up" if side == "buy" else "down"
    main = str(context.get("main_direction") or "unknown")
    if policy == "with_trend":
        return main == wanted and not context.get("conflicts")
    # Reversal branches stay visible for engineering review, but are never
    # promoted to operation eligibility by the core observation engine.
    if policy in {"allow_reversal", "reversal_allowed"}:
        return False
    return False


def _hypothesis_id(symbol: str, kind: str, anchor: Mapping[str, Any], centers: Sequence[Mapping[str, Any]], branch: str) -> str:
    payload = {"symbol": symbol, "kind": kind, "branch": branch,
               "anchor": [str(anchor.get("t1") or ""), _finite(anchor.get("p1"))],
               "centers": [center["_key"] for center in centers]}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]
    return f"{RULE_VERSION}:{kind}:{digest}"


def _make_hypothesis(
    *, symbol: str, kind: str, anchor: Mapping[str, Any], centers: Sequence[Mapping[str, Any]], branch: str,
    candidate_price: float, invalidation_price: float, comparison: str,
    structure: Mapping[str, Any], nested: Mapping[str, Any], missing: Sequence[str],
    context: Mapping[str, Any], quality_blocked: bool, structural_trigger: bool = False,
) -> dict[str, Any]:
    side = "buy" if kind in _BUY_KINDS else "sell"
    policy_passed = _policy_passes(side, context, str(context.get("direction_policy")))
    absent = sorted(set(str(item) for item in missing))
    invalidated = ((candidate_price < invalidation_price if comparison == "lt" else
                    candidate_price <= invalidation_price if comparison == "le" else
                    candidate_price > invalidation_price if comparison == "gt" else
                    candidate_price >= invalidation_price))
    if invalidated:
        stage = "setup"
    elif not absent and (structural_trigger or _confirmed(anchor)):
        stage = "confirmed" if _confirmed(anchor) else "triggered"
    elif any("macd" in item or "provenance" in item or "unconfirmed" in item for item in absent):
        stage = "prewatch"
    elif any("successor" in item or "retest" in item for item in absent):
        stage = "armed"
    else:
        stage = "setup"
    operation_eligible = bool(stage in {"triggered", "confirmed"} and policy_passed
                              and not quality_blocked and not invalidated
                              and (nested.get("terminal_evidence") or {}).get("timing_ready") is True)
    developing = anchor.get("developing_extreme")
    developing = dict(developing) if isinstance(developing, Mapping) else {}
    developing_time = str(developing.get("time") or "").strip()
    developing_price = _finite(developing.get("price"))
    if developing_time and developing_price is not None:
        marker_time = developing_time
        marker_price = developing_price
    else:
        marker_time = str(anchor.get("t2") or anchor.get("t1") or "")
        marker_price = _finite(anchor.get("p2"))
        if marker_price is None:
            marker_price = _finite(anchor.get("p1"))
        if marker_price is None:
            marker_price = float(candidate_price)
    return {
        "id": _hypothesis_id(symbol, kind, anchor, centers, branch), "kind": kind, "side": side,
        "stage": stage,
        "anchor": {"time": marker_time,
                   "price": float(marker_price), "extreme": {"price": float(candidate_price)},
                   "level": str(anchor.get("level") or "L1"), "provisional": bool(anchor.get("provisional")),
                   "stable_identity": {"time": str(anchor.get("t1") or ""),
                                       "price": float(_finite(anchor.get("p1")) or candidate_price)}},
        "candidate_price": float(candidate_price),
        "invalidation": {"price": float(invalidation_price), "comparison": comparison,
                         "triggered": bool(invalidated),
                         "active_before_trigger": kind not in {"B1", "S1"},
                         "active": stage in {"triggered", "confirmed"}},
        "missing_evidence": absent, "structure_evidence": dict(structure),
        "nested_evidence": dict(nested), "higher_context": context,
        "policy_passed": bool(policy_passed), "operation_eligible": operation_eligible,
        "execution_enabled": False,
        "operation_blockers": ([] if nested.get("terminal_evidence") else ["l0_internal_evidence_missing"]),
        "projection": {"needs": absent or ["preserve_invalidation_and_wait_for_next_confirmed_source"],
                       "opposite_path_invalidates_at": {"price": float(invalidation_price), "comparison": comparison}},
    }


def _l1_momentum(
    previous: Mapping[str, Any], current: Mapping[str, Any], *, trend: str,
    metrics: Mapping[int, Mapping[str, Any]], klines: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], list[str]]:
    ready, missing = _snapshot._metrics_ready([previous, current], metrics, klines, 70)
    if not ready:
        return {}, [f"l1_{item}" for item in missing]
    comparison = compare_leg_macd_divergence(
        previous_macd=_snapshot._aggregate([previous], metrics, trend),
        current_macd=_snapshot._aggregate([current], metrics, trend), direction=trend)
    if not comparison.get("strict_macd_divergence"):
        return comparison, ["comparable_l1_momentum_not_divergent"]
    return comparison, []


def _first_class(
    *, symbol: str, l1: Sequence[Mapping[str, Any]], l2: Sequence[Mapping[str, Any]],
    centers: Sequence[Mapping[str, Any]], l0_by_idx: Mapping[int, Mapping[str, Any]],
    l0_metrics: Mapping[int, Mapping[str, Any]], l1_metrics: Mapping[int, Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]], context: Mapping[str, Any], quality_blocked: bool,
    current_price: float | None,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    l2_by_idx = {int(row["idx"]): row for row in l2 if _positive_int(row.get("idx"))}
    for previous, current in zip(centers, centers[1:]):
        if previous.get("_parent_key") != current.get("_parent_key"):
            continue
        if float(current["dd"]) > float(previous["gg"]):
            trend, kind = "up", "S1"
        elif float(current["gg"]) < float(previous["dd"]):
            trend, kind = "down", "B1"
        else:
            continue
        if str(current["_parent_key"]).startswith("formal:"):
            parent_idx = _positive_int(current.get("parent_segment_idx"))
            parent = l2_by_idx.get(int(parent_idx or 0))
            parent_children, parent_errors = _children_by_root(parent or {}, l1)
            domain = {int(row["idx"]) for row in parent_children} if not parent_errors else set()
        else:
            domain = set(current.get("_parent_canonical_indices") or [])
        if not domain or not set(previous["_segment_indices"] + current["_segment_indices"]).issubset(domain):
            continue
        parent_rows = [row for row in l1 if int(row["idx"]) in domain]
        connector = [row for row in parent_rows if max(previous["_segment_indices"]) < int(row["idx"])
                     < min(current["_segment_indices"]) and _direction(row) == trend]
        outgoing = [row for row in parent_rows if int(row["idx"]) > max(current["_segment_indices"])
                    and _direction(row) == trend]
        if not connector:
            continue
        previous_extreme = max(float(_high(row)) for row in connector) if trend == "up" else min(float(_low(row)) for row in connector)
        running = previous_extreme
        for anchor in outgoing:
            observed_extreme = (anchor.get("developing_extreme") or {}).get("price")
            structural_price = float(observed_extreme if _finite(observed_extreme) is not None
                                     else (_high(anchor) if trend == "up" else _low(anchor)))
            extended = structural_price > running if trend == "up" else structural_price < running
            if not extended:
                continue
            candidate = structural_price
            if anchor is l1[-1] and current_price is not None:
                candidate = max(candidate, current_price) if trend == "up" else min(candidate, current_price)
            nested, missing, timing_ready = _nested_timing(
                anchor, trend=trend, l0_by_idx=l0_by_idx, metrics=l0_metrics, klines=klines)
            quote_extended = candidate != structural_price
            if quote_extended:
                missing.append("live_quote_extended_unconfirmed_extreme")
                timing_ready = False
            l1_comparison, l1_missing = _l1_momentum(
                connector[-1], anchor, trend=trend, metrics=l1_metrics, klines=klines)
            missing.extend(l1_missing)
            structure = {"branch": "trend_divergence", "trend_direction": trend,
                         "trend_parent": current["_parent_key"],
                         "minimum_two_strictly_separated_centers": True,
                         "center_refs": [_center_ref(previous), _center_ref(current)],
                         "previous_price_extreme": previous_extreme,
                         "structural_price_extreme": structural_price,
                         "candidate_price_projection": candidate,
                         "quote_extended_unconfirmed_extreme": quote_extended,
                         "comparable_l1_momentum": l1_comparison,
                         "parent_completion_required": False,
                         "doctrinal_basis": "lesson_27_trend_has_at_least_two_centers"}
            result.append(_make_hypothesis(
                symbol=symbol, kind=kind, anchor=anchor, centers=[previous, current], branch="trend_divergence",
                candidate_price=candidate, invalidation_price=candidate,
                comparison="gt" if kind == "S1" else "lt", structure=structure, nested=nested,
                missing=missing, context=context, quality_blocked=quality_blocked,
                structural_trigger=timing_ready and not l1_missing))
            running = structural_price
    return result


def _second_from_first(
    *, symbol: str, firsts: Sequence[Mapping[str, Any]], l1: Sequence[Mapping[str, Any]],
    centers: Sequence[Mapping[str, Any]], l0_by_idx: Mapping[int, Mapping[str, Any]],
    l0_metrics: Mapping[int, Mapping[str, Any]], klines: Sequence[Mapping[str, Any]],
    context: Mapping[str, Any], quality_blocked: bool,
) -> list[dict[str, Any]]:
    positions = {id(row): pos for pos, row in enumerate(l1)}
    center_by_key = {center["_key"]: center for center in centers}
    result: list[dict[str, Any]] = []
    for first in firsts:
        if first["stage"] != "confirmed":
            continue
        stable = first["anchor"]["stable_identity"]
        anchor = next((row for row in l1 if str(row.get("t1") or "") == stable["time"]
                       and _finite(row.get("p1")) == stable["price"]), None)
        pos = positions.get(id(anchor)) if anchor is not None else None
        if pos is None or pos + 2 >= len(l1):
            continue
        leave, retest = l1[pos + 1], l1[pos + 2]
        side = first["side"]
        if _direction(leave) != ("up" if side == "buy" else "down") or _direction(retest) != _opposite(_direction(leave)):
            continue
        first_price = float(first["invalidation"]["price"])
        price = float(_low(retest) if side == "buy" else _high(retest))
        preserved = price > first_price if side == "buy" else price < first_price
        refs = [center_by_key[ref["key"]] for ref in first["structure_evidence"]["center_refs"]
                if ref["key"] in center_by_key]
        nested, missing, timing_ready = _nested_timing(
            retest, trend=_direction(retest), l0_by_idx=l0_by_idx, metrics=l0_metrics, klines=klines)
        if not preserved:
            missing.append("first_retest_broke_first_class_anchor")
        result.append(_make_hypothesis(
            symbol=symbol, kind="B2" if side == "buy" else "S2", anchor=retest, centers=refs,
            branch="confirmed_first_class_first_retest", candidate_price=price, invalidation_price=first_price,
            comparison="le" if side == "buy" else "ge",
            structure={"branch": "confirmed_first_class_first_retest", "first_class_hypothesis_id": first["id"],
                       "first_retest_only": True, "anchor_preserved": preserved,
                       "doctrinal_basis": "lesson_68_branch_condition_and_response"},
            nested=nested, missing=missing, context=context, quality_blocked=quality_blocked,
            structural_trigger=preserved and timing_ready))
    return result


def _small_to_large(
    *, symbol: str, l1: Sequence[Mapping[str, Any]], l0_by_idx: Mapping[int, Mapping[str, Any]],
    l0_metrics: Mapping[int, Mapping[str, Any]], klines: Sequence[Mapping[str, Any]],
    context: Mapping[str, Any], quality_blocked: bool,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for a, b, reversal, retest in zip(l1, l1[1:], l1[2:], l1[3:]):
        directions = [_direction(row) for row in (a, b, reversal, retest)]
        if directions == ["up", "down", "up", "down"]:
            kind, broke = "B2", float(_high(reversal)) > float(_high(a))
            preserved, price, invalidation, comparison = (float(_low(retest)) > float(_low(reversal)),
                                                          float(_low(retest)), float(_low(reversal)), "le")
        elif directions == ["down", "up", "down", "up"]:
            kind, broke = "S2", float(_low(reversal)) < float(_low(a))
            preserved, price, invalidation, comparison = (float(_high(retest)) < float(_high(reversal)),
                                                          float(_high(retest)), float(_high(reversal)), "ge")
        else:
            continue
        if not broke:
            continue
        prior_children, prior_missing = _children_by_root(a, list(l0_by_idx.values()))
        reversal_children, reversal_missing = _children_by_root(reversal, list(l0_by_idx.values()))
        side_direction = _direction(reversal)
        prior_same = [row for row in prior_children if _direction(row) == side_direction]
        reversal_same = [row for row in reversal_children if _direction(row) == side_direction]
        explicit = (not prior_missing and not reversal_missing
                    and len(reversal_children) >= 3 and all(_confirmed(row) for row in reversal_children)
                    and all(_direction(left) != _direction(right)
                            for left, right in zip(reversal_children, reversal_children[1:]))
                    and bool(prior_same) and bool(reversal_same))
        lower_break = False
        if explicit and side_direction == "up":
            lower_break = max(float(_high(row)) for row in reversal_same) > max(float(_high(row)) for row in prior_same)
        elif explicit and side_direction == "down":
            lower_break = min(float(_low(row)) for row in reversal_same) < min(float(_low(row)) for row in prior_same)
        nested, missing, timing_ready = _nested_timing(
            retest, trend=_direction(retest), l0_by_idx=l0_by_idx, metrics=l0_metrics, klines=klines)
        if not explicit or not lower_break:
            missing.append("needs_explicit_l0_reversal_break_evidence")
        if not preserved:
            missing.append("first_l1_retest_broke_reversal_origin")
        result.append(_make_hypothesis(
            symbol=symbol, kind=kind, anchor=retest, centers=[], branch="small_to_large",
            candidate_price=price, invalidation_price=invalidation, comparison=comparison,
            structure={"branch": "small_to_large", "l1_reversal_context": True,
                       "explicit_l0_reversal_structure": explicit,
                       "l0_broke_previous_reverse_extreme": lower_break, "first_l1_retest_only": True,
                       "first_l1_retest_preserved_reversal_origin": preserved,
                       "doctrinal_basis": "lesson_53_small_to_large_can_have_second_class_without_same_level_first_class",
                       "classification": "engineering_condition_not_original_text_theorem"},
            nested=nested, missing=missing, context=context, quality_blocked=quality_blocked,
            structural_trigger=explicit and lower_break and preserved and timing_ready))
    return result[-1:]


def _third_class(
    *, symbol: str, l1: Sequence[Mapping[str, Any]], centers: Sequence[Mapping[str, Any]],
    l0_by_idx: Mapping[int, Mapping[str, Any]], l0_metrics: Mapping[int, Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]], context: Mapping[str, Any], quality_blocked: bool,
    current_price: float | None,
) -> list[dict[str, Any]]:
    if not centers:
        return []
    center = centers[-1]
    after = [row for row in l1 if int(row["idx"]) > max(center["_segment_indices"])]
    if len(after) < 2:
        return []
    leave, retest = after[0], after[1]
    if _direction(retest) != _opposite(_direction(leave)):
        return []
    if _direction(leave) == "up" and float(_high(leave)) > float(center["zg"]):
        kind, price, invalidation, comparison = "B3", float(_low(retest)), float(center["zg"]), "le"
        if retest.get("provisional") and current_price is not None:
            price = min(price, current_price)
        outside = price > invalidation
    elif _direction(leave) == "down" and float(_low(leave)) < float(center["zd"]):
        kind, price, invalidation, comparison = "S3", float(_high(retest)), float(center["zd"]), "ge"
        if retest.get("provisional") and current_price is not None:
            price = max(price, current_price)
        outside = price < invalidation
    else:
        return []
    nested, missing, timing_ready = _nested_timing(
        retest, trend=_direction(retest), l0_by_idx=l0_by_idx, metrics=l0_metrics, klines=klines)
    if not outside:
        missing.append("first_retest_touched_or_entered_center_boundary")
    return [_make_hypothesis(
        symbol=symbol, kind=kind, anchor=retest, centers=[center], branch="strict_first_retest_outside_center",
        candidate_price=price, invalidation_price=invalidation, comparison=comparison,
        structure={"actual_leave": True, "first_retest_only": True, "strictly_outside_center": outside,
                   "boundary_touch_fails": True, "center_ref": _center_ref(center),
                   "doctrinal_basis": "lesson_59_and_project_strict_touch_failure"},
        nested=nested, missing=missing, context=context, quality_blocked=quality_blocked,
        structural_trigger=outside and timing_ready)]


def _oscillation(
    *, symbol: str, l1: Sequence[Mapping[str, Any]], centers: Sequence[Mapping[str, Any]],
    thirds: Sequence[Mapping[str, Any]], l0_by_idx: Mapping[int, Mapping[str, Any]],
    l0_metrics: Mapping[int, Mapping[str, Any]], klines: Sequence[Mapping[str, Any]],
    context: Mapping[str, Any], quality_blocked: bool, candidate_price: float | None,
) -> list[dict[str, Any]]:
    if not centers or not l1:
        return []
    center = centers[-1]
    last_member = max(center["_segment_indices"])
    last = l1[-1]
    # An outside first retest currently owns the opportunity. A historical or
    # invalid third-class hypothesis must not suppress an actual center return.
    active_starts = {(str(r.get("t1")), _finite(r.get("p1"))) for r in l1[-2:]}
    if any(h["structure_evidence"].get("strictly_outside_center")
           and (h["anchor"]["stable_identity"]["time"], h["anchor"]["stable_identity"]["price"]) in active_starts
           and not h["invalidation"].get("triggered") for h in thirds):
        return []
    price = candidate_price if candidate_price is not None else (_finite(klines[-1].get("close")) if klines else None)
    if price is None:
        return []
    for anchor in reversed(l1[-2:]):
        if int(anchor["idx"]) not in center["_segment_indices"] and int(anchor["idx"]) != last_member + 1:
            continue
        if anchor is not last and (not last.get("provisional") or _direction(last) == _direction(anchor)):
            continue
        extreme = _finite((anchor.get("developing_extreme") or {}).get("price"))
        trend = _direction(anchor)
        touch_price = extreme if extreme is not None else float(_low(anchor) if trend == "down" else _high(anchor))
        if trend == "down" and touch_price <= float(center["zd"]):
            kind, invalidation, comparison = "OSC_BUY", float(center["dd"]), "lt"
        elif trend == "up" and touch_price >= float(center["zg"]):
            kind, invalidation, comparison = "OSC_SELL", float(center["gg"]), "gt"
        else:
            continue
        nested, missing, timing_ready = _nested_timing(
            anchor, trend=trend, l0_by_idx=l0_by_idx, metrics=l0_metrics, klines=klines)
        terminal = nested.get("terminal_evidence") or {}
        extreme_time = str((terminal.get("candidate_extreme") or {}).get("time")
                           or (anchor.get("developing_extreme") or {}).get("time") or anchor.get("t2") or "")
        extreme_dt = _parse_time(extreme_time, assume_utc=True)
        returns = [bar for bar in klines
                   if _parse_time(bar.get("time"), assume_utc=True) is not None
                   and extreme_dt is not None and _parse_time(bar.get("time"), assume_utc=True) > extreme_dt
                   and float(center["zd"]) < float(bar["close"]) < float(center["zg"])]
        returned = float(center["zd"]) < price < float(center["zg"])
        closed_return = bool(returns and klines and float(center["zd"]) < float(klines[-1]["close"]) < float(center["zg"]))
        if not returned or not closed_return:
            missing.append("center_return_closed_evidence_missing")
        witness_time = None
        if returns:
            witness_time = (_parse_time(returns[0]["time"], assume_utc=False) + timedelta(minutes=1)).isoformat(sep=" ")
        return [_make_hypothesis(
            symbol=symbol, kind=kind, anchor=anchor, centers=[center], branch="center_edge_oscillation",
            candidate_price=touch_price, invalidation_price=invalidation, comparison=comparison,
            structure={"oscillation_only": True, "not_fourth_class": True, "actual_center_edge": True,
                       "closed_return_confirmed": closed_return, "return_evidence_at": witness_time,
                       "return_price": price, "return_target": (float(center["zd"]) + float(center["zg"])) / 2.0,
                       "center_ref": _center_ref(center)}, nested=nested, missing=missing, context=context,
            quality_blocked=quality_blocked, structural_trigger=timing_ready and returned and closed_return)]
    return []


def analyze_nested_live(
    bundle: Mapping[str, Any], *, klines: Sequence[Mapping[str, Any]] = (), observed_at: Any = None,
    market_time: Any = None, current_price: Any = None, direction_policy: str = "with_trend",
    mode: str = "live_observation", source_revision: Any = None,
    terminal_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return non-executing live hypotheses without changing formal V24 state."""
    if not isinstance(bundle, Mapping):
        raise TypeError("bundle must be a mapping")
    observed = _utc(observed_at, default_now=True)
    price = None if current_price is None else _finite(current_price)
    if current_price is not None and price is None:
        raise ValueError("current_price must be finite")
    wall = _parse_time(market_time, assume_utc=False) if market_time is not None else None
    if market_time is not None and wall is None:
        raise ValueError("market_time must be an ISO datetime")

    formal = {level: _formal_rows(bundle, level) for level in _LEVELS}
    pending_by_child: dict[str, dict[str, Any]] = {}
    pending_errors: list[str] = []
    for parent in ("L0", "L1", "L2", "L3"):
        provisional, errors = _pending_observation(bundle, parent)
        pending_errors.extend(errors)
        if provisional:
            pending_by_child[provisional["level"]] = provisional
    all_rows = [row for level in _LEVELS for row in _source_rows(bundle, level)]
    future_errors = _future_source_errors(all_rows, observed=observed, market_wall=wall)
    generated = _parse_time(bundle.get("generated_at"), assume_utc=False)
    if generated is not None and generated.tzinfo is not None and generated.astimezone(timezone.utc) > observed:
        future_errors.append("future_source:bundle.generated_at")
    if future_errors:
        raise ValueError("source contains observations from the future: " + ",".join(future_errors[:3]))

    l1 = list(formal["L1"])
    if "L1" in pending_by_child:
        l1.append(pending_by_child["L1"])
    l1.sort(key=lambda row: int(row["idx"]))
    centers, rejected_centers = _validated_centers(bundle, l1)
    context = _context(formal, pending_by_child)
    context.update(direction_policy=direction_policy, mode=str(mode))
    quality_missing = _quality_missing(bundle)
    quality_blocked = bool(quality_missing or pending_errors)

    causal_klines = _causal_klines(klines, wall)
    l0 = _source_rows(bundle, "L0")
    terminal_result = analyze_l0_terminals(terminal_source, klines=causal_klines,
                                            market_time=market_time, current_price=price)
    terminal_by_identity = terminal_result.get("by_identity", {})
    for row in l0:
        row["_terminal_source_supplied"] = terminal_source is not None
        terminal = terminal_by_identity.get(l0_terminal_identity(row))
        # Stable start identifies a growing segment; full current geometry must
        # still match, otherwise these are stale internals from another revision.
        if isinstance(terminal, Mapping) and _same_segment_identity(row, terminal.get("segment") or {}):
            row["_terminal_observation"] = terminal
    l0_by_idx = {int(row["idx"]): row for row in l0}
    l2 = list(formal["L2"])
    if "L2" in pending_by_child:
        l2.append(pending_by_child["L2"])
    l0_metrics, l1_metrics, macd_errors = _macd_store(l0, l1, causal_klines)
    firsts = _first_class(symbol=str(bundle.get("symbol") or ""), l1=l1, l2=l2, centers=centers,
                          l0_by_idx=l0_by_idx, l0_metrics=l0_metrics, l1_metrics=l1_metrics,
                          klines=causal_klines, context=context, quality_blocked=quality_blocked,
                          current_price=price)
    seconds = _second_from_first(
        symbol=str(bundle.get("symbol") or ""), firsts=firsts, l1=l1, centers=centers,
        l0_by_idx=l0_by_idx, l0_metrics=l0_metrics, klines=causal_klines,
        context=context, quality_blocked=quality_blocked)
    seconds += _small_to_large(
        symbol=str(bundle.get("symbol") or ""), l1=l1, l0_by_idx=l0_by_idx,
        l0_metrics=l0_metrics, klines=causal_klines, context=context,
        quality_blocked=quality_blocked)
    thirds = _third_class(
        symbol=str(bundle.get("symbol") or ""), l1=l1, centers=centers,
        l0_by_idx=l0_by_idx, l0_metrics=l0_metrics, klines=causal_klines,
        context=context, quality_blocked=quality_blocked, current_price=price)
    oscillation = _oscillation(
        symbol=str(bundle.get("symbol") or ""), l1=l1, centers=centers, thirds=thirds,
        l0_by_idx=l0_by_idx, l0_metrics=l0_metrics, klines=causal_klines,
        context=context, quality_blocked=quality_blocked, candidate_price=price)
    hypotheses = firsts + seconds + thirds + oscillation
    hypotheses.sort(key=lambda item: (item["anchor"]["time"], item["kind"], item["id"]))
    current_identity = ({"time": str(l1[-1].get("t1") or ""), "price": _finite(l1[-1].get("p1"))}
                        if l1 else None)
    for item in hypotheses:
        stable = item["anchor"]["stable_identity"]
        is_current = bool(current_identity and stable == current_identity)
        if not is_current and len(l1) > 1 and l1[-1].get("provisional"):
            previous_identity = {"time": str(l1[-2].get("t1") or ""), "price": _finite(l1[-2].get("p1"))}
            is_current = stable == previous_identity and _direction(l1[-1]) != _direction(l1[-2])
        item["temporal_scope"] = "current" if is_current else "historical"
        if not is_current:
            item["operation_eligible"] = False
            item["structure_evidence"]["freshness"] = "historical_observation"
        else:
            item["structure_evidence"]["freshness"] = "current_tail_observation"

    revision = source_revision
    if revision is None:
        manifest = bundle.get("manifest")
        revision = manifest.get("revision") if isinstance(manifest, Mapping) else None
    market_value = (str(market_time) if market_time is not None else
                    str(causal_klines[-1].get("time") or causal_klines[-1].get("time_key") or "")
                    if causal_klines else max((str(row.get("t2") or "") for row in all_rows), default=""))
    for item in hypotheses:
        nested = item.get("nested_evidence", {})
        terminal = nested.get("terminal_evidence") or {}
        internal_ready = terminal.get("timing_ready") is True
        active = item["stage"] in {"triggered", "confirmed"}
        evidence_at = terminal.get("trigger_evidence_at") if internal_ready and active else None
        return_at = item.get("structure_evidence", {}).get("return_evidence_at")
        if evidence_at and return_at:
            evidence_at = max(str(evidence_at), str(return_at))
        item["terminal_phase"] = terminal.get("phase", "unavailable")
        item["l0_formally_ended"] = terminal.get("formal_ended")
        item["local_invalidation"] = terminal.get("local_invalidation")
        item["terminal_candidate_extreme"] = terminal.get("candidate_extreme")
        terminal_extreme = terminal.get("candidate_extreme") or {}
        candidate_identity = {"segment": terminal.get("identity"),
                              "extreme": {"time": terminal_extreme.get("time"), "price": terminal_extreme.get("price")}}
        item["terminal_candidate_key"] = (hashlib.sha256(json.dumps(candidate_identity, sort_keys=True,
            ensure_ascii=False).encode()).hexdigest()[:24] if terminal else None)
        item["trigger_price"] = price if evidence_at else None
        item["evidence_trigger_price"] = terminal.get("trigger_price") if evidence_at else None
        item["trigger_evidence_at"] = evidence_at
        item["trigger_evidence"] = ({"source": "l0_internal_reversal", "segment_identity": terminal.get("identity"),
                                     "available_at": evidence_at, "formal_ended": terminal.get("formal_ended")}
                                    if evidence_at else None)
        if not evidence_at:
            item["operation_eligible"] = False
        # Legacy snapshots may classify completed shapes; their evidence has no
        # internal trigger knowledge time and is never offered as a live entry.
        if not terminal:
            item["operation_blockers"] = ["l0_internal_evidence_missing"]
    return {
        "schema_version": SCHEMA_VERSION, "rule_version": RULE_VERSION,
        "symbol": str(bundle.get("symbol") or ""), "observed_at": _iso_utc(observed),
        "market_time": market_value, "source_revision": revision, "mode": str(mode),
        "current_price": price, "quality_blocked": quality_blocked,
        "hypotheses": hypotheses, "context": context,
        "l0_terminal": {"observations": terminal_result.get("observations", []), "errors": terminal_result.get("errors", [])},
        "diagnostics": {"quality_gate_missing": quality_missing, "pending_errors": pending_errors,
                        "rejected_l1_centers": rejected_centers, "accepted_l1_center_count": len(centers),
                        "formal_counts": {level: len(formal[level]) for level in _LEVELS},
                        "provisional_levels": sorted(pending_by_child), "macd_errors": macd_errors,
                        "future_kline_count_ignored": len(klines) - len(causal_klines),
                        "pending_never_formally_projected": True,
                        "terminal_source_available": terminal_source is not None,
                        "quote_never_confirms_l0": True},
        "chart": {"segments": [
                      {"level": "L1", "idx": int(row["idx"]), "t1": str(row.get("t1") or ""),
                       "t2": str(row.get("t2") or ""), "p1": _finite(row.get("p1")),
                       "p2": _finite(row.get("p2")), "direction": _direction(row),
                       "provisional": bool(row.get("provisional"))} for row in l1],
                  "formal_l1": formal["L1"], "provisional_l1": pending_by_child.get("L1"),
                  "centers": [_center_ref(center) for center in centers],
                  "current_price": price, "current_price_projection": price, "context": context,
                  "invalidation_levels": [{"id": item["id"], **item["invalidation"]} for item in hypotheses]},
    }


__all__ = ["analyze_nested_live", "RULE_VERSION", "SCHEMA_VERSION"]
