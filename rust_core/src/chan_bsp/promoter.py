"""Promote structural BSP candidates with an actual lowest-level end signal."""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any, Mapping, Sequence

from .events import bsp_event_revision, source_fingerprint
from .interval_nesting import build_terminal_interval_nesting_path
from .macd import strict_segment_macd_divergence
from .time_window import select_child_segments_inside_parent


def _rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, Mapping):
        payload = payload.get("segments") or []
    if not isinstance(payload, Sequence) or isinstance(payload, (str, bytes, bytearray)):
        return []
    return [dict(row) for row in payload if isinstance(row, Mapping)]


def _idx(row: Mapping[str, Any]) -> int:
    try:
        return int(row.get("idx"))
    except (TypeError, ValueError):
        return -1


def _roots(row: Mapping[str, Any]) -> list[int]:
    value = row.get("source_root_l0_segment_indices") or []
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    try:
        return [int(item) for item in value]
    except (TypeError, ValueError):
        return []


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or row.get("dir") or "").strip().lower()
    return value if value in {"up", "down"} else ""


def _confirmed(row: Mapping[str, Any]) -> bool:
    # L0 official atoms do not currently carry is_sure; their presence in a
    # committed prefix is the confirmation contract. Higher projections must
    # still be explicitly confirmed.
    source_level = str(row.get("source_level") or "").strip().upper()
    return row.get("is_sure") is True or (
        row.get("is_sure") is None
        and source_level in {"L0", "L0_INPUT"}
        and str(row.get("unit_type") or "").strip().lower() != "boundary_pending"
    )


def _fingerprint(row: Mapping[str, Any], l0_by_root: Mapping[int, Mapping[str, Any]]) -> str:
    roots = _roots(row)
    if not roots or any(root not in l0_by_root for root in roots):
        return ""
    return source_fingerprint([l0_by_root[root] for root in roots])


def _metric_matches_leg(metric: Mapping[str, Any], leg: Mapping[str, Any]) -> bool:
    try:
        return (
            bool(str(metric.get("macd_revision") or ""))
            and int(metric.get("segment_idx")) == _idx(leg)
            and [int(root) for root in (metric.get("source_root_l0_segment_indices") or [])] == _roots(leg)
            and str(metric.get("segment_t1") or "") == str(leg.get("t1") or "")
            and str(metric.get("segment_t2") or "") == str(leg.get("t2") or "")
        )
    except (TypeError, ValueError):
        return False


def _nested_divergence_chain(
    *,
    path: Sequence[Mapping[str, Any]],
    levels: Mapping[str, Any],
    macd_metrics_by_level: Mapping[str, Mapping[int, Mapping[str, Any]]],
    expected_direction: str,
) -> dict[str, Any]:
    """Prove a terminal same-direction divergence inside every parent scope."""
    evidence: list[dict[str, Any]] = []
    terminal_leg: Mapping[str, Any] | None = None
    for parent_step, child_step in zip(path, path[1:]):
        parent_level = str(parent_step.get("level") or "")
        child_level = str(child_step.get("level") or "")
        parent_idx = int(parent_step.get("segment_idx"))
        terminal_idx = int(child_step.get("segment_idx"))
        parent = next(
            (row for row in _rows(levels.get(parent_level)) if _idx(row) == parent_idx),
            None,
        )
        if parent is None:
            return {"confirmed": False, "failure_level": child_level, "reason": "parent_not_found", "evidence": evidence}
        selection = select_child_segments_inside_parent(_rows(levels.get(child_level)), parent)
        children = list(selection.get("segments") or [])
        terminal_pos = next((pos for pos, row in enumerate(children) if _idx(row) == terminal_idx), -1)
        if (
            not selection.get("coverage_complete")
            or terminal_pos != len(children) - 1
            or terminal_pos < 2
        ):
            return {"confirmed": False, "failure_level": child_level, "reason": "no_comparable_terminal_legs", "evidence": evidence}
        previous_leg, middle_leg, terminal_leg = (
            children[terminal_pos - 2], children[terminal_pos - 1], children[terminal_pos]
        )
        if (
            not _confirmed(previous_leg)
            or not _confirmed(middle_leg)
            or not _confirmed(terminal_leg)
            or _direction(previous_leg) != expected_direction
            or _direction(middle_leg) == expected_direction
            or _direction(terminal_leg) != expected_direction
        ):
            return {"confirmed": False, "failure_level": child_level, "reason": "terminal_direction_or_confirmation_mismatch", "evidence": evidence}
        metrics = macd_metrics_by_level.get(child_level) or {}
        previous_metric = metrics.get(_idx(previous_leg), {})
        terminal_metric = metrics.get(_idx(terminal_leg), {})
        metrics_bound = (
            _metric_matches_leg(previous_metric, previous_leg)
            and _metric_matches_leg(terminal_metric, terminal_leg)
            and str(previous_metric.get("macd_revision")) == str(terminal_metric.get("macd_revision"))
        )
        divergence = (
            strict_segment_macd_divergence(previous_metric, terminal_metric, direction=expected_direction)
            if metrics_bound
            else {"available": False, "strict_macd_divergence": False}
        )
        if not divergence.get("strict_macd_divergence"):
            return {"confirmed": False, "failure_level": child_level, "reason": "strict_macd_divergence_missing", "evidence": evidence}
        evidence.append({
            "level": child_level,
            "parent_level": parent_level,
            "parent_segment_idx": parent_idx,
            "previous_leg_segment_idx": _idx(previous_leg),
            "terminal_leg_segment_idx": _idx(terminal_leg),
            "macd_revision": str(terminal_metric.get("macd_revision") or ""),
            "divergence": divergence,
        })
    return {"confirmed": bool(evidence), "failure_level": "", "reason": "", "evidence": evidence, "terminal_leg": terminal_leg}


def _build_stroke_interval_nesting(
    *,
    terminal_leg: Mapping[str, Any],
    terminal_source: Mapping[str, Any],
    side: str,
) -> dict[str, Any]:
    """Inspect constituent strokes (笔) and endpoint fractals inside the terminal L0 leg."""
    t1 = str(terminal_leg.get("t1") or "")
    t2 = str(terminal_leg.get("t2") or "")
    expected_dir = "down" if side == "buy" else "up"
    try:
        p1 = float(terminal_leg.get("p1"))
        p2 = float(terminal_leg.get("p2"))
    except (TypeError, ValueError):
        return {"available": False, "reason": "terminal_leg_price_non_numeric"}
    native_segs = [
        dict(row)
        for row in (terminal_source.get("segments") or [])
        if isinstance(row, Mapping)
    ]
    matched_seg = next(
        (
            row
            for row in native_segs
            if str(row.get("t1") or "") == t1
            and str(row.get("t2") or "") == t2
            and abs(float(row.get("p1") or 0.0) - p1) <= 1e-8
            and abs(float(row.get("p2") or 0.0) - p2) <= 1e-8
        ),
        None,
    )
    strokes_by_idx = {
        int(row["idx"]): dict(row)
        for row in (terminal_source.get("strokes") or [])
        if isinstance(row, Mapping) and "idx" in row
    }
    if matched_seg is None:
        constituent = [
            row
            for row in strokes_by_idx.values()
            if str(row.get("t1") or "") >= t1 and str(row.get("t2") or "") <= t2
        ]
        constituent.sort(key=lambda r: int(r.get("idx", 0)))
    else:
        ids = [int(x) for x in (matched_seg.get("constituent_stroke_indices") or []) if int(x) in strokes_by_idx]
        constituent = [strokes_by_idx[i] for i in ids]
    fractals = [
        dict(row)
        for row in (terminal_source.get("fractals") or [])
        if isinstance(row, Mapping)
    ]
    endpoint_fractal = next(
        (
            row
            for row in fractals
            if str(row.get("time") or row.get("t") or row.get("extreme_time") or "") == t2
        ),
        None,
    )
    if not constituent:
        return {
            "available": False,
            "reason": "constituent_strokes_not_found",
            "endpoint_fractal_present": endpoint_fractal is not None,
        }
    last_stroke = constituent[-1]
    stroke_extreme_break = None
    if len(constituent) >= 3:
        prev_stroke = constituent[-3]
        try:
            stroke_extreme_break = (
                float(last_stroke.get("p2")) < float(prev_stroke.get("p2"))
                if expected_dir == "down"
                else float(last_stroke.get("p2")) > float(prev_stroke.get("p2"))
            )
        except (TypeError, ValueError):
            stroke_extreme_break = None
    return {
        "available": True,
        "nesting_chain": "L1->L0->stroke",
        "stroke_count": len(constituent),
        "terminal_stroke_idx": int(last_stroke.get("idx", -1)),
        "terminal_stroke_direction": _direction(last_stroke),
        "terminal_stroke_matches_expected": _direction(last_stroke) == expected_dir,
        "terminal_stroke_t2": str(last_stroke.get("t2") or ""),
        "terminal_stroke_extreme_break": stroke_extreme_break,
        "endpoint_fractal_confirmed": bool(
            endpoint_fractal is not None and endpoint_fractal.get("is_sure", True) is not False
        ),
    }


def promote_with_locator_confirmation(
    *,
    event: Mapping[str, Any],
    levels: Mapping[str, Any],
    macd_metrics_by_level: Mapping[str, Mapping[int, Mapping[str, Any]]],
    as_of_root_l0_idx: int,
    input_snapshot_mode: str,
    locator_revision: str,
    terminal_source: Mapping[str, Any] | None = None,
    confirmation_known_at: str | None = None,
) -> dict[str, Any]:
    """Return a revised event; never convert nesting readiness directly to a trigger.

    Confirmation requires an alternating same-direction L0 comparison pair
    with strict MACD divergence *inside the critical L1 segment provenance*.
    A later L0 reversal lies outside that BSP leg and must not delay or rewrite
    the confirmation.
    """
    result = deepcopy(dict(event))
    if str(result.get("analysis_state") or "") not in {"STRUCTURAL_CANDIDATE", "BLOCKED_UNVERIFIED_SNAPSHOT"}:
        return result
    side = str(result.get("side") or "").lower()
    if side not in {"buy", "sell"}:
        return result
    target_level = str(result.get("target_level") or "").upper()
    critical_fp = str(dict(result.get("critical_leg") or {}).get("source_fingerprint") or "")
    l0_rows = sorted(_rows(levels.get("L0")), key=lambda row: min(_roots(row), default=10**18))
    l0_by_root = {root: row for row in l0_rows for root in _roots(row)}
    target_matches = [
        row for row in _rows(levels.get(target_level))
        if _fingerprint(row, l0_by_root) == critical_fp
    ]
    if len(target_matches) != 1:
        result["locator_confirmation"] = {"status": "BLOCKED", "reason": "critical_leg_not_uniquely_relocated"}
        result["readiness"] = {
            "status": "BLOCKED",
            "blocker": "critical_leg_not_uniquely_relocated",
        }
        result["event_revision"] = bsp_event_revision(result)
        return result
    nesting = build_terminal_interval_nesting_path(
        levels=levels, target_level=target_level, target_segment_idx=_idx(target_matches[0]), side=side,
        locator_level="L0", as_of_root_l0_idx=as_of_root_l0_idx,
        input_snapshot_mode=input_snapshot_mode,
    )
    result["interval_nesting"] = nesting
    result["confirmation_path"] = list(nesting.get("confirmation_path") or [])
    if not nesting.get("ready_for_confirmation"):
        blocker = str(nesting.get("status") or "")
        result["locator_confirmation"] = {"status": "BLOCKED", "reason": blocker}
        result["readiness"] = {
            "status": "WAIT_INTERVAL_NESTING",
            "blocker": blocker,
        }
        result["event_revision"] = bsp_event_revision(result)
        return result
    path = list(nesting.get("confirmation_path") or [])
    if len(path) < 2 or str(path[-1].get("level")) != "L0":
        result["locator_confirmation"] = {"status": "BLOCKED", "reason": "locator_parent_missing"}
        result["readiness"] = {
            "status": "WAIT_INTERVAL_NESTING",
            "blocker": "locator_parent_missing",
        }
        result["event_revision"] = bsp_event_revision(result)
        return result
    terminal_idx = int(path[-1].get("segment_idx"))
    expected_direction = "down" if side == "buy" else "up"
    nested = _nested_divergence_chain(
        path=path,
        levels=levels,
        macd_metrics_by_level=macd_metrics_by_level,
        expected_direction=expected_direction,
    )
    if not nested.get("confirmed"):
        failure_level = str(nested.get("failure_level") or "unknown")
        result["locator_confirmation"] = {
            "status": "PENDING",
            "reason": f"nested_divergence_not_confirmed_at_{failure_level}",
            "detail": str(nested.get("reason") or ""),
            "nested_divergence_evidence": list(nested.get("evidence") or []),
        }
        result["readiness"] = {
            "status": "WAIT_L0_CONFIRM",
            "blocker": str(result["locator_confirmation"]["reason"]),
        }
        result["event_revision"] = bsp_event_revision(result)
        return result
    terminal_leg = dict(nested.get("terminal_leg") or {})
    nested_evidence = list(nested.get("evidence") or [])
    divergence = dict(nested_evidence[-1].get("divergence") or {})
    critical_parent_roots = _roots(target_matches[0])
    terminal_roots = _roots(terminal_leg)
    evidence_is_internal = bool(
        critical_parent_roots
        and terminal_roots
        and set(terminal_roots).issubset(set(critical_parent_roots))
        and max(terminal_roots) == max(critical_parent_roots)
        and max(terminal_roots) <= int(as_of_root_l0_idx)
    )
    if not divergence.get("strict_macd_divergence") or not evidence_is_internal:
        result["locator_confirmation"] = {
            "status": "PENDING",
            "reason": "critical_l1_internal_l0_divergence_not_confirmed",
            "divergence": divergence,
            "evidence_is_internal": evidence_is_internal,
        }
        result["readiness"] = {
            "status": "WAIT_L0_CONFIRM",
            "blocker": "critical_l1_internal_l0_divergence_not_confirmed",
        }
        result["event_revision"] = bsp_event_revision(result)
        return result
    evidence_complete_root = max(terminal_roots)
    is_current_snapshot_tail = evidence_complete_root == int(as_of_root_l0_idx)
    is_current_observation = bool(
        str(confirmation_known_at or "").strip()
        and not is_current_snapshot_tail
    )
    terminal_fp = _fingerprint(terminal_leg, l0_by_root)
    confirmation_identity = {
        "event_id": str(result.get("event_id") or ""),
        "confirmation_scope": "critical_l1_internal_l0_divergence",
        "critical_parent_roots": critical_parent_roots,
        "terminal": terminal_fp,
        "locator_revision": str(locator_revision),
        "nested_divergence_revisions": [
            {"level": item["level"], "macd_revision": item["macd_revision"]}
            for item in nested_evidence
        ],
    }
    digest = hashlib.sha256(json.dumps(confirmation_identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    result["analysis_state"] = result["state"] = "NESTING_CONFIRMED"
    structural_detected_at = str(terminal_leg.get("t2") or "")
    observed_at = str(
        l0_by_root.get(int(as_of_root_l0_idx), {}).get("t2")
        or structural_detected_at
    )
    detected_at = str(confirmation_known_at or structural_detected_at)
    result["detected_at"] = detected_at
    result["structural_detected_at"] = structural_detected_at
    result["confirmation_known_at"] = detected_at
    result["observed_at"] = observed_at
    result["evidence_complete_at_root_l0_idx"] = evidence_complete_root
    result["locator_confirmation"] = {
        "status": "CONFIRMED", "confirmation_id": f"loc_{digest[:32]}",
        "confirmation_revision": str(locator_revision), "level": "L0",
        "confirmation_scope": "critical_l1_internal_l0_divergence",
        "critical_parent_root_l0_indices": critical_parent_roots,
        "external_reversal_required": False,
        "previous_leg_segment_idx": int(nested_evidence[-1]["previous_leg_segment_idx"]),
        "terminal_leg_segment_idx": terminal_idx,
        "terminal_source_fingerprint": terminal_fp,
        "divergence": divergence,
        "nested_divergence_evidence": nested_evidence,
        "confirmed_at": detected_at,
        "structural_endpoint_at": structural_detected_at,
        "evidence_complete_at_root_l0_idx": evidence_complete_root,
        "is_current_snapshot_tail": is_current_snapshot_tail,
        "is_current_observation": is_current_observation,
        **(
            {
                "stroke_interval_nesting": _build_stroke_interval_nesting(
                    terminal_leg=terminal_leg,
                    terminal_source=terminal_source,
                    side=side,
                )
            }
            if isinstance(terminal_source, Mapping)
            else {}
        ),
    }
    result["readiness"] = {"status": "NESTING_CONFIRMED", "blocker": ""}
    result["actionability"] = (
        {"status": "ANALYSIS_ONLY", "reason": "execution_policy_not_applied"}
        if is_current_snapshot_tail or is_current_observation
        else {"status": "HISTORICAL_ANCHOR_ONLY", "reason": "locator_confirmation_precedes_current_snapshot_tail"}
    )
    result["trigger"] = {"status": "PENDING", "level": "L0", "evidence": {"locator_confirmation_id": result["locator_confirmation"]["confirmation_id"]}}
    result.setdefault("revisions", {})["locator_revision"] = str(locator_revision)
    result["as_of"] = {"root_l0_idx": int(as_of_root_l0_idx), "snapshot_mode": str(input_snapshot_mode), "verified": True}
    result["as_of_root_l0_idx"] = int(as_of_root_l0_idx)
    result["event_revision"] = bsp_event_revision(result)
    return result


__all__ = ["promote_with_locator_confirmation"]
