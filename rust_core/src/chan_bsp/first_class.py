"""Original-style first-class BSP candidates from official structures.

The completed target-level leg area comparison is the first-class strength
proxy. The current center supplies separate DIF/DEA zero-axis proof.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping, Sequence

from .events import BSP_RULES_REVISION, bsp_event_revision, source_fingerprint, stable_bsp_event_id
from .macd import completed_leg_directional_macd_area_proxy
from .outer_intervals import (
    center_range_violations,
    complete_outer_intervals,
    interval_macd_metrics,
    interval_span,
)
from .semantics import engineering_semantic_mapping


def _rows(payload: Any, key: str) -> list[dict[str, Any]]:
    if isinstance(payload, Mapping):
        payload = payload.get(key) or []
    if not isinstance(payload, Sequence) or isinstance(payload, (str, bytes, bytearray)):
        return []
    return [dict(row) for row in payload if isinstance(row, Mapping)]


def _idx(row: Mapping[str, Any]) -> int:
    try:
        return int(row.get("idx"))
    except (TypeError, ValueError):
        return -1


def _direction(row: Mapping[str, Any]) -> str:
    raw = str(row.get("direction") or row.get("dir") or "").strip().lower()
    return "up" if raw == "up" else "down" if raw == "down" else ""


def _roots(row: Mapping[str, Any]) -> list[int]:
    value = row.get("source_root_l0_segment_indices") or []
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    result: list[int] = []
    for item in value:
        try:
            result.append(int(item))
        except (TypeError, ValueError):
            return []
    return result


def _confirmed(row: Mapping[str, Any]) -> bool:
    return row.get("is_sure") is True and str(row.get("unit_type") or "").lower() != "boundary_pending"


def _contiguous_legs(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    left_roots, right_roots = _roots(left), _roots(right)
    if (
        not left_roots
        or not right_roots
        or max(left_roots) + 1 != min(right_roots)
        or str(left.get("t2") or "") != str(right.get("t1") or "")
    ):
        return False
    try:
        return abs(float(left.get("p2")) - float(right.get("p1"))) <= 1e-10
    except (TypeError, ValueError):
        return False


def _zero_axis_metric_matches_leg(metric: Mapping[str, Any], leg: Mapping[str, Any], *, macd_revision: str) -> bool:
    if not isinstance(metric, Mapping):
        return False
    try:
        bar_count = float(metric.get("bar_count"))
        return (
            bool(macd_revision)
            and metric.get("macd_revision") == macd_revision
            and metric.get("segment_idx") == _idx(leg)
            and list(metric.get("source_root_l0_segment_indices") or []) == _roots(leg)
            and metric.get("segment_t1") == leg.get("t1")
            and metric.get("segment_t2") == leg.get("t2")
            and metric.get("macd_interval_source_complete") is True
            and metric.get("macd_interval_line_values_complete") is True
            and math.isfinite(bar_count) and bar_count > 0
        )
    except (TypeError, ValueError, OverflowError):
        return False


def _low(row: Mapping[str, Any]) -> float:
    values = [float(row.get("p1") or 0.0), float(row.get("p2") or 0.0)]
    if row.get("low") is not None:
        values.append(float(row["low"]))
    return min(values)


def _high(row: Mapping[str, Any]) -> float:
    values = [float(row.get("p1") or 0.0), float(row.get("p2") or 0.0)]
    if row.get("high") is not None:
        values.append(float(row["high"]))
    return max(values)


def _center_relation(previous: Mapping[str, Any], current: Mapping[str, Any]) -> str:
    try:
        previous_zd, previous_zg = float(previous["zd"]), float(previous["zg"])
        current_zd, current_zg = float(current["zd"]), float(current["zg"])
    except (KeyError, TypeError, ValueError):
        return ""
    if current_zd > previous_zg:
        return "up"
    if current_zg < previous_zd:
        return "down"
    return ""


def _center_source_roots(center: Mapping[str, Any], segment_by_idx: Mapping[int, Mapping[str, Any]]) -> list[int]:
    indices = center.get("segment_indices") or center.get("core_segment_indices") or []
    groups = [_roots(segment_by_idx.get(int(idx), {})) for idx in indices]
    if not groups or any(not group for group in groups):
        return []
    if any(max(left) >= min(right) for left, right in zip(groups, groups[1:])):
        return []
    union = [root for group in groups for root in group]
    if len(union) != len(set(union)) or sorted(union) != list(range(min(union), max(union) + 1)):
        return []
    return union


def _confirmed_center_members(
    center: Mapping[str, Any], segment_by_idx: Mapping[int, Mapping[str, Any]]
) -> list[Mapping[str, Any]]:
    try:
        indices = [int(value) for value in (center.get("segment_indices") or [])]
        start_idx = int(center.get("start_seg_idx"))
        end_idx = int(center.get("end_seg_idx"))
    except (TypeError, ValueError):
        return []
    if (
        len(indices) < 3
        or indices != list(range(indices[0], indices[-1] + 1))
        or indices[0] != start_idx
        or indices[-1] != end_idx
    ):
        return []
    members = [segment_by_idx.get(idx) for idx in indices]
    if (
        any(member is None or not _confirmed(member) for member in members)
        or any(_direction(left) == _direction(right) for left, right in zip(members, members[1:]))
    ):
        return []
    return [member for member in members if member is not None]


def _parent_scope(
    center: Mapping[str, Any],
    *,
    target_level: str,
    levels: Mapping[str, Any],
    l0_by_root: Mapping[int, Mapping[str, Any]],
) -> tuple[tuple[str, ...], dict[str, Any]]:
    """Prefer immutable final-parent provenance over rolling trend IDs."""
    try:
        target_number = int(str(target_level).upper()[1:])
    except (TypeError, ValueError):
        target_number = -1
    parent_level = str(center.get("parent_level") or f"L{target_number + 1}").upper()
    try:
        parent_idx = int(center.get("parent_segment_idx"))
    except (TypeError, ValueError):
        parent_idx = -1
    if center.get("parent_pending") is True:
        child_rows = {
            _idx(row): row for row in _rows(levels.get(target_level), "segments")
        }
        final_parent_indices = [
            _idx(row) for row in _rows(levels.get(parent_level), "segments")
        ]
        try:
            child_indices = [
                int(value)
                for value in (
                    center.get("parent_source_level_local_indices") or []
                )
            ]
            declared_roots = [
                int(value)
                for value in (
                    center.get("parent_source_root_l0_segment_indices") or []
                )
            ]
        except (TypeError, ValueError):
            child_indices, declared_roots = [], []
        derived_roots = [
            root
            for child_idx in child_indices
            for root in _roots(child_rows.get(child_idx, {}))
        ]
        parent_direction = str(center.get("parent_direction") or "").lower()
        pending_side = str(center.get("parent_pending_side") or "")
        identity = {
            "source_level": str(center.get("source_level") or ""),
            "parent_level": parent_level,
            "child_indices": child_indices,
            "root_l0_indices": declared_roots,
            "direction": parent_direction,
            "boundary_pending_side": pending_side,
        }
        canonical = json.dumps(
            identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        expected_fingerprint = (
            "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        )
        declared_fingerprint = str(
            center.get("parent_scope_fingerprint") or ""
        )
        expected_next_parent_idx = max(final_parent_indices, default=0) + 1
        valid_pending_scope = (
            str(center.get("scope_rule") or "")
            == "rescan_from_scratch_inside_one_official_boundary_pending_parent"
            and str(center.get("lifecycle_state") or "") == "LIVE_TAIL_OPEN"
            and center.get("eligible_for_leave_based_bsp") is False
            and center.get("parent_is_sure") is False
            and str(center.get("source_level") or "").upper()
            == str(target_level).upper()
            and parent_direction in {"up", "down"}
            and pending_side in {"suffix", "both"}
            and bool(str(center.get("parent_pending_unit_id") or ""))
            and parent_idx == expected_next_parent_idx
            and bool(child_indices)
            and child_indices
            == list(range(child_indices[0], child_indices[-1] + 1))
            and child_indices[-1] == max(child_rows, default=-1)
            and bool(declared_roots)
            and declared_roots == derived_roots
            and len(declared_roots) == len(set(declared_roots))
            and declared_roots
            == list(range(declared_roots[0], declared_roots[-1] + 1))
            and all(root in l0_by_root for root in declared_roots)
            and declared_fingerprint == expected_fingerprint
        )
        if valid_pending_scope:
            return (
                (
                    "official_boundary_pending_parent_provenance",
                    parent_level,
                    declared_fingerprint,
                ),
                {
                    "binding": (
                        "official_boundary_pending_parent_provenance"
                    ),
                    "level": parent_level,
                    "source_fingerprint": declared_fingerprint,
                    "root_l0_segment_indices": declared_roots,
                    "source_level_local_indices": child_indices,
                    "parent_pending": True,
                    "revocable": True,
                },
            )
    parent = next(
        (row for row in _rows(levels.get(parent_level), "segments") if _idx(row) == parent_idx),
        None,
    )
    if parent is not None:
        roots = _roots(parent)
        if roots and all(root in l0_by_root for root in roots):
            fingerprint = source_fingerprint([l0_by_root[root] for root in roots])
            return (
                ("final_parent_provenance", parent_level, fingerprint),
                {
                    "binding": "final_parent_provenance",
                    "level": parent_level,
                    "source_fingerprint": fingerprint,
                    "root_l0_segment_indices": roots,
                },
            )
    legacy = str(center.get("parent_trend_id") or "")
    return (
        ("legacy_parent_trend_id", legacy),
        {
            "binding": "legacy_parent_trend_id",
            "level": parent_level,
            "parent_trend_id": center.get("parent_trend_id"),
        },
    )


def detect_first_class_events(
    *,
    symbol: str,
    base_level: str,
    target_level: str,
    levels: Mapping[str, Any],
    centers_by_level: Mapping[str, Any],
    macd_metrics_by_level: Mapping[str, Mapping[int, Mapping[str, Any]]],
    as_of_root_l0_idx: int,
    input_snapshot_mode: str,
    structure_manifest_revision: str,
    algorithm_revision: str,
    level_revision: str,
    level_revisions: Mapping[str, str] | None = None,
    center_revision: str = "",
    generation_revision: str = "",
    snapshot_revision: str = "",
    macd_revision: str = "",
    require_stable_parent_scope: bool = False,
    enumerate_history: bool = False,
    authority_unit_scope: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Detect first buys/sells from a >=2-center trend and strict MACD divergence.

    Compare the complete V33 role-bound A/C intervals around the current
    center.  Live mode checks only the terminal center pair in each parent;
    explicit history mode checks every adjacent center pair in each parent.
    """
    level = str(target_level).upper()
    segments = sorted(_rows(levels.get(level), "segments"), key=_idx)
    centers = sorted(
        _rows(centers_by_level.get(level), "centers"),
        key=lambda row: int(row.get("start_seg_idx") or -1),
    )
    segment_by_idx = {_idx(row): row for row in segments}
    position_by_idx = {_idx(row): pos for pos, row in enumerate(segments)}
    l0_segments = _rows(levels.get("L0"), "segments")
    l0_by_root = {root: row for row in l0_segments for root in _roots(row)}
    metrics = macd_metrics_by_level.get(level) or {}
    events: list[dict[str, Any]] = []

    centers_by_parent: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    parent_scope_by_key: dict[tuple[str, ...], dict[str, Any]] = {}
    for center in centers:
        # A live-tail center may extend, move, or disappear on the next
        # snapshot.  It is valid chart context, but not a completed first-class
        # BSP trend component.
        if str(center.get("lifecycle_state") or "") == "LIVE_TAIL_OPEN":
            continue
        if authority_unit_scope is not None:
            parent_scope = dict(authority_unit_scope)
            try:
                authority_roots = [
                    int(root) for root in parent_scope["root_l0_segment_indices"]
                ]
            except (KeyError, TypeError, ValueError):
                continue
            if (
                parent_scope.get("binding")
                != "authoritative_v40_unit_role_provenance"
                or not authority_roots
                or authority_roots != list(range(authority_roots[0], authority_roots[-1] + 1))
                or len(authority_roots) != len(set(authority_roots))
                or any(root not in l0_by_root for root in authority_roots)
                or str(parent_scope.get("completion_state") or "") not in {"complete", "forming"}
                or not str(parent_scope.get("source_fingerprint") or "")
            ):
                continue
            parent_key = (
                "authoritative_v40_unit_role_provenance",
                str(parent_scope.get("final_unit_id")),
                str(parent_scope["source_fingerprint"]),
            )
        else:
            parent_key, parent_scope = _parent_scope(
                center,
                target_level=level,
                levels=levels,
                l0_by_root=l0_by_root,
            )
        if (
            require_stable_parent_scope
            and parent_scope.get("binding") not in {
                "final_parent_provenance",
                "authoritative_v40_unit_role_provenance",
            }
        ):
            continue
        centers_by_parent.setdefault(parent_key, []).append(center)
        parent_scope_by_key[parent_key] = parent_scope
    center_pairs = [
        (parent_key, group, pair)
        for parent_key, group in centers_by_parent.items()
        if parent_key[-1] and len(group) >= 2
        for pair in (
            list(zip(group, group[1:]))
            if enumerate_history
            else [tuple(group[-2:])]
        )
    ]
    for parent_key, parent_centers, (previous_center, current_center) in center_pairs:
        if (
            require_stable_parent_scope
            or "connector_global_indices" in current_center
            or "leave_global_indices" in current_center
        ) and center_range_violations(parent_centers, segment_by_idx):
            # DD/GG overlap or contact anywhere inside this authoritative
            # parent invalidates the trend owner; a later clean pair cannot
            # hide an earlier conflicting center.
            continue
        trend_direction = _center_relation(previous_center, current_center)
        parent_direction = str(current_center.get("parent_direction") or "").strip().lower()
        if not trend_direction or parent_direction != trend_direction:
            continue
        try:
            core_start_idx = int(current_center["core_start_seg_idx"])
            center_end_idx = int(current_center["end_seg_idx"])
            previous_end_idx = int(previous_center["end_seg_idx"])
        except (KeyError, TypeError, ValueError):
            continue
        previous_members = _confirmed_center_members(previous_center, segment_by_idx)
        current_members = _confirmed_center_members(current_center, segment_by_idx)
        if not previous_members or not current_members:
            continue
        center_end_pos = position_by_idx.get(center_end_idx)
        if center_end_pos is None:
            continue
        try:
            if (
                not require_stable_parent_scope
                and "connector_global_indices" not in current_center
                and "leave_global_indices" not in current_center
            ):
                leave_idx_raw = current_center.get("leave_seg_idx")
                if (
                    leave_idx_raw is None
                    or (core_start_idx - 1) not in segment_by_idx
                    or int(leave_idx_raw) not in segment_by_idx
                    or core_start_idx - 1 < int(previous_center["end_seg_idx"])
                ):
                    raise ValueError("legacy_outer_interval_missing")
                entry_rows = [segment_by_idx[core_start_idx - 1]]
                exit_rows = [segment_by_idx[int(leave_idx_raw)]]
                if (
                    _direction(entry_rows[-1]) != trend_direction
                    or _direction(exit_rows[-1]) != trend_direction
                ):
                    raise ValueError("legacy_outer_interval_direction_mismatch")
            else:
                entry_rows, exit_rows = complete_outer_intervals(
                    previous_center,
                    current_center,
                    segment_by_idx,
                    direction=trend_direction,
                )
            entry_span = interval_span(entry_rows, direction=trend_direction)
            exit_span = interval_span(exit_rows, direction=trend_direction)
        except (KeyError, TypeError, ValueError):
            continue
        entry_leg = entry_rows[-1]
        exit_leg = exit_rows[-1]
        entry_idx = _idx(entry_leg)
        exit_idx = _idx(exit_leg)
        center_first_leg = segment_by_idx.get(core_start_idx)
        center_end_leg = segment_by_idx.get(center_end_idx)
        current_member_indices = [int(value) for value in (current_center.get("segment_indices") or [])]
        if (
            center_first_leg is None
            or center_end_leg is None
            or any(not _confirmed(row) for row in entry_rows)
            or any(not _confirmed(row) for row in exit_rows)
            or not _confirmed(center_end_leg)
            or _direction(center_end_leg) == trend_direction
            or not current_member_indices
            or center_end_idx != current_member_indices[-1]
            or not _contiguous_legs(entry_leg, center_first_leg)
            or not _contiguous_legs(center_end_leg, exit_rows[0])
        ):
            continue
        previous_extreme = float(entry_span["high"] if trend_direction == "up" else entry_span["low"])
        current_extreme = float(exit_span["high"] if trend_direction == "up" else exit_span["low"])
        terminal_extreme = _high(exit_leg) if trend_direction == "up" else _low(exit_leg)
        if abs(terminal_extreme - current_extreme) > 1e-10:
            # The first-class point belongs to the terminal authoritative C
            # atom.  An earlier C extreme is historical morphology only.
            continue
        price_extreme_break = current_extreme > previous_extreme if trend_direction == "up" else current_extreme < previous_extreme
        try:
            entry_metric = interval_macd_metrics(
                entry_rows, metrics, direction=trend_direction, revision=macd_revision,
            )
            exit_metric = interval_macd_metrics(
                exit_rows, metrics, direction=trend_direction, revision=macd_revision,
            )
        except (KeyError, TypeError, ValueError):
            continue
        current_center_roots = _center_source_roots(current_center, segment_by_idx)
        if (
            not current_center_roots
            or current_center_roots != sorted(current_center_roots)
            or max(current_center_roots) > as_of_root_l0_idx
            or any(not _confirmed(l0_by_root.get(root, {})) for root in current_center_roots)
            or any(not _contiguous_legs(left, right) for left, right in zip(current_members, current_members[1:]))
            or any(
                not _zero_axis_metric_matches_leg(metrics.get(_idx(row)) or {}, row, macd_revision=macd_revision)
                for row in (*entry_rows, *current_members)
            )
        ):
            continue
        center_metrics = [metrics[_idx(member)] for member in current_members]
        macd = completed_leg_directional_macd_area_proxy(
            entry_metric,
            exit_metric,
            direction=trend_direction,
            center_metrics=center_metrics,
        )
        zero_pullback = macd.get("zero_axis_pullback") or {}
        if not price_extreme_break or not macd.get("macd_area_shrink") or zero_pullback.get("passed") is not True:
            continue
        zero_pullback.update({
            "source_binding_verified": True,
            "macd_revision": macd_revision,
            "center_member_segment_indices": current_member_indices,
            "center_member_root_l0_indices": current_center_roots,
            "center_interval_t1": current_members[0]["t1"],
            "center_interval_t2": current_members[-1]["t2"],
            "as_of_root_l0_idx": as_of_root_l0_idx,
        })
        side = "sell" if trend_direction == "up" else "buy"
        roots = _roots(exit_leg)
        entry_roots = list(entry_span["source_root_l0_segment_indices"])
        exit_interval_roots = list(exit_span["source_root_l0_segment_indices"])
        parent_scope_entry = parent_scope_by_key[parent_key]
        if (
            not require_stable_parent_scope
            and parent_scope_entry.get("binding") == "legacy_parent_trend_id"
            and "root_l0_segment_indices" not in parent_scope_entry
        ):
            parent_roots = sorted(l0_by_root)
        else:
            try:
                parent_roots = [
                    int(root) for root in
                    parent_scope_entry["root_l0_segment_indices"]
                ]
            except (KeyError, TypeError, ValueError):
                # Complete A/C evidence is only meaningful inside one immutable
                # authority parent.  Legacy labels are not a source boundary.
                continue
        previous_center_roots = _center_source_roots(previous_center, segment_by_idx)
        previous_core = {
            **dict(previous_center),
            "segment_indices": list(
                previous_center.get("core_segment_indices")
                or previous_center.get("segment_indices")
                or []
            ),
        }
        current_core = {
            **dict(current_center),
            "segment_indices": list(
                current_center.get("core_segment_indices")
                or current_center.get("segment_indices")
                or []
            ),
        }
        reference_context_roots = sorted(
            set(
                _center_source_roots(previous_core, segment_by_idx)
                + _center_source_roots(current_core, segment_by_idx)
            )
        )
        center_roots = previous_center_roots + current_center_roots
        if (
            not roots or not entry_roots or not previous_center_roots or not current_center_roots
            or not reference_context_roots
            or sorted(roots) != list(range(min(roots), max(roots) + 1))
            or sorted(entry_roots) != list(range(min(entry_roots), max(entry_roots) + 1))
            or max(entry_roots) >= min(exit_interval_roots)
            or max(exit_interval_roots) > int(as_of_root_l0_idx)
            or any(root not in l0_by_root for root in set(center_roots + entry_roots + exit_interval_roots))
            or any(
                root not in set(parent_roots)
                for root in set(center_roots + entry_roots + exit_interval_roots)
            )
        ):
            continue
        center_fp = source_fingerprint([l0_by_root[root] for root in sorted(set(center_roots))])
        reference_context_fp = source_fingerprint(
            [l0_by_root[root] for root in reference_context_roots]
        )
        entry_fp = source_fingerprint([l0_by_root[root] for root in entry_roots])
        exit_fp = source_fingerprint([l0_by_root[root] for root in roots])
        exit_interval_fp = source_fingerprint(
            [l0_by_root[root] for root in exit_interval_roots]
        )
        bsp_type = "first_sell" if side == "sell" else "first_buy"
        event_id = stable_bsp_event_id(
            symbol=symbol, base_level=base_level, target_level=level, bsp_type=bsp_type,
            center_source_fingerprint=center_fp, leave_source_fingerprint=entry_fp,
            critical_source_fingerprint=exit_interval_fp,
        )
        snapshot_roots = sorted(l0_by_root)
        verified_snapshot = bool(
            snapshot_roots
            and max(snapshot_roots) <= int(as_of_root_l0_idx)
        )
        analysis_state = "STRUCTURAL_CANDIDATE" if verified_snapshot else "BLOCKED_UNVERIFIED_SNAPSHOT"
        revisions = {str(k).upper(): str(v) for k, v in dict(level_revisions or {}).items()}
        revisions.setdefault(level, str(level_revision))
        observed_at = str(l0_by_root.get(int(as_of_root_l0_idx), {}).get("t2") or exit_leg.get("t2") or "")
        event = {
            "schema_version": "chan_bsp_event_v1",
            "event_id": event_id,
            "event_revision": "",
            "scope": {"symbol": str(symbol).strip().upper(), "base_level": str(base_level).strip().upper()},
            "symbol": str(symbol).strip().upper(),
            "base_level": str(base_level).strip().upper(),
            "target_level": level,
            "locator_level": "L0",
            "bsp_family": "first",
            "bsp_type": bsp_type,
            "bsp_code": "1S" if side == "sell" else "1B",
            "side": side,
            "state": analysis_state,
            "analysis_state": analysis_state,
            "is_backfilled": False,
            "event_time": str(exit_leg.get("t2") or ""),
            "structure_time": str(exit_leg.get("t2") or ""),
            "observed_at": observed_at,
            "event_price": round(current_extreme, 8),
            "critical_leg": {"segment_idx": exit_idx, "direction": trend_direction, "root_l0_segment_indices": roots, "source_fingerprint": exit_fp},
            "structural_candidate": {
                "trend_direction": trend_direction,
                "center_count_minimum": 2,
                "comparison_scope": (
                    "all_adjacent_same_direction_non_overlapping_centers"
                    if enumerate_history
                    else "last_two_same_direction_non_overlapping_centers"
                ),
                "parent_scope": parent_scope_by_key[parent_key],
                "entry_leg": {"segment_idx": entry_idx, "source_fingerprint": entry_fp},
                "exit_leg": {"segment_idx": exit_idx, "source_fingerprint": exit_fp},
                "entry_interval": {
                    **entry_span,
                    "source_fingerprint": entry_fp,
                },
                "exit_interval": {
                    **exit_span,
                    "source_fingerprint": exit_interval_fp,
                },
                "current_center_end_segment_idx": center_end_idx,
                "previous_center_end_segment_idx": previous_end_idx,
                "connecting_gap_segment_count": max(
                    0, entry_idx - previous_end_idx - 1
                ),
                "first_extreme": round(current_extreme, 8),
                "reference_center_source_fingerprint": center_fp,
                "reference_center_context_fingerprint": reference_context_fp,
            },
            "evidence": {
                "trend_definition": "two_same_direction_non_overlapping_official_centers",
                "comparison_direction": trend_direction,
                "comparison_leg_selection": "complete_V33_role_bound_A_C_intervals",
                "entry_leg_segment_idx": entry_idx,
                "exit_leg_segment_idx": exit_idx,
                "entry_interval_segment_indices": [int(row["idx"]) for row in entry_rows],
                "exit_interval_segment_indices": [int(row["idx"]) for row in exit_rows],
                "previous_price_extreme": round(previous_extreme, 8),
                "current_price_extreme": round(current_extreme, 8),
                "price_extreme_break": True,
                **macd,
            },
            "structure_evidence": {
                "status": "MORPHOLOGY_CONFIRMED",
                "rule": "target_level_two_center_trend_complete_A_C_area",
                "price_extreme_break": True,
                "strict_macd_divergence": True,
                "strength_method": "complete_A_C_directional_macd_area",
                "macd_is_auxiliary_evidence": True,
                "comparison_leg_segment_idx": entry_idx,
                "terminal_leg_segment_idx": exit_idx,
            },
            "semantic_mapping": engineering_semantic_mapping(
                [("comparison_leg", entry_leg), ("terminal_leg", exit_leg)],
                target_level=level,
                levels=levels,
                centers_by_level=centers_by_level,
                as_of_root_l0_idx=as_of_root_l0_idx,
            ),
            "interval_nesting": {
                "status": "NOT_EVALUATED",
                "reason": "structural_morphology_detection_does_not_require_interval_nesting",
                "ready_for_confirmation": False,
                "snapshot_as_of_verified": verified_snapshot,
            },
            "confirmation_path": [],
            "readiness": {
                "status": (
                    "MORPHOLOGY_CONFIRMED"
                    if verified_snapshot
                    else "BLOCKED_UNVERIFIED_SNAPSHOT"
                ),
                "blocker": (
                    ""
                    if verified_snapshot
                    else "snapshot_contains_roots_after_as_of_cutoff"
                ),
            },
            "actionability": {"status": "ANALYSIS_ONLY", "reason": "lowest_level_trigger_not_confirmed"},
            "trigger": {"status": "PENDING", "level": "L0", "evidence": {}},
            "delivery": {"status": "PENDING"},
            "invalidation": {"rule": "strict_break_of_first_class_extreme", "price": round(current_extreme, 8), "operator": ">" if side == "sell" else "<"},
            "revisions": {"bsp_rules_revision": BSP_RULES_REVISION, "structure_manifest_revision": str(structure_manifest_revision), "algorithm_revision": str(algorithm_revision), "level_revisions": revisions, "center_revision": str(center_revision), "generation_revision": str(generation_revision), "snapshot_revision": str(snapshot_revision), "macd_revision": str(macd_revision)},
            "as_of": {"root_l0_idx": int(as_of_root_l0_idx), "snapshot_mode": str(input_snapshot_mode), "snapshot_revision": str(snapshot_revision), "verified": verified_snapshot},
            "as_of_root_l0_idx": int(as_of_root_l0_idx),
            "input_snapshot_mode": str(input_snapshot_mode),
        }
        event["event_revision"] = bsp_event_revision(event)
        events.append(event)
    return events


def detect_consolidation_divergence_events(
    *,
    symbol: str,
    base_level: str,
    target_level: str,
    levels: Mapping[str, Any],
    centers_by_level: Mapping[str, Any],
    macd_metrics_by_level: Mapping[str, Mapping[int, Mapping[str, Any]]],
    as_of_root_l0_idx: int,
    input_snapshot_mode: str,
    structure_manifest_revision: str,
    algorithm_revision: str,
    level_revision: str,
    level_revisions: Mapping[str, str] | None = None,
    center_revision: str = "",
    generation_revision: str = "",
    snapshot_revision: str = "",
    macd_revision: str = "",
    require_stable_parent_scope: bool = False,
) -> list[dict[str, Any]]:
    """Detect 1-center consolidation divergence (a + A + b) per Chanlun Lesson 15/24/29.

    Consolidation divergence is explicitly separated from >=2-center trend 1B/1S
    (``bsp_family="consolidation_divergence"``, ``formal_bsp=False``).
    """
    level = str(target_level).upper()
    segments = sorted(_rows(levels.get(level), "segments"), key=_idx)
    centers = sorted(
        _rows(centers_by_level.get(level), "centers"),
        key=lambda row: int(row.get("start_seg_idx") or -1),
    )
    segment_by_idx = {_idx(row): row for row in segments}
    l0_segments = _rows(levels.get("L0"), "segments")
    l0_by_root = {root: row for row in l0_segments for root in _roots(row)}
    metrics = macd_metrics_by_level.get(level) or {}
    events: list[dict[str, Any]] = []

    centers_by_parent: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    parent_scope_by_key: dict[tuple[str, ...], dict[str, Any]] = {}
    for center in centers:
        if str(center.get("lifecycle_state") or "") == "LIVE_TAIL_OPEN":
            continue
        parent_key, parent_scope = _parent_scope(
            center,
            target_level=level,
            levels=levels,
            l0_by_root=l0_by_root,
        )
        if (
            require_stable_parent_scope
            and parent_scope.get("binding") not in {
                "final_parent_provenance",
                "authoritative_v40_unit_role_provenance",
            }
        ):
            continue
        centers_by_parent.setdefault(parent_key, []).append(center)
        parent_scope_by_key[parent_key] = parent_scope

    for parent_key, group in centers_by_parent.items():
        if not parent_key[-1] or len(group) != 1:
            continue
        current_center = group[0]
        parent_scope_entry = parent_scope_by_key[parent_key]
        if "root_l0_segment_indices" in parent_scope_entry:
            try:
                parent_roots = [int(r) for r in parent_scope_entry["root_l0_segment_indices"]]
            except (TypeError, ValueError):
                continue
        elif not require_stable_parent_scope:
            parent_roots = sorted(l0_by_root)
        else:
            continue
        parent_root_set = set(parent_roots)
        try:
            core_start_idx = int(current_center.get("core_start_seg_idx", current_center["start_seg_idx"]))
            center_end_idx = int(current_center["end_seg_idx"])
        except (KeyError, TypeError, ValueError):
            continue
        current_members = _confirmed_center_members(current_center, segment_by_idx)
        center_first_leg = segment_by_idx.get(core_start_idx)
        center_end_leg = segment_by_idx.get(center_end_idx)
        if not current_members or center_first_leg is None or center_end_leg is None:
            continue

        parent_segments = [
            row
            for row in segments
            if _roots(row) and set(_roots(row)).issubset(parent_root_set)
        ]
        if "root_l0_segment_indices" in parent_scope_entry:
            entry_rows = [row for row in parent_segments if _idx(row) < core_start_idx]
        elif (core_start_idx - 1) in segment_by_idx:
            entry_rows = [segment_by_idx[core_start_idx - 1]]
        else:
            entry_rows = []

        if "leave_global_indices" in current_center or "connector_global_indices" in current_center:
            allowed = {
                int(x)
                for x in [
                    *(current_center.get("connector_global_indices") or []),
                    *(current_center.get("leave_global_indices") or []),
                ]
            }
            exit_rows = []
            cursor = center_end_idx + 1
            while cursor in allowed and cursor in segment_by_idx:
                exit_rows.append(segment_by_idx[cursor])
                cursor += 1
        elif current_center.get("leave_seg_idx") is not None and int(current_center["leave_seg_idx"]) in segment_by_idx:
            exit_rows = [segment_by_idx[int(current_center["leave_seg_idx"])]]
        else:
            exit_rows = [row for row in parent_segments if _idx(row) > center_end_idx]

        if (
            not entry_rows
            or not exit_rows
            or len(entry_rows) % 2 != 1
            or len(exit_rows) % 2 != 1
            or any(not _confirmed(row) for row in entry_rows)
            or any(not _confirmed(row) for row in exit_rows)
            or not _confirmed(center_end_leg)
        ):
            continue
        trend_direction = _direction(exit_rows[-1])
        parent_direction = str(current_center.get("parent_direction") or trend_direction).strip().lower()
        if (
            trend_direction not in {"up", "down"}
            or parent_direction != trend_direction
            or _direction(entry_rows[0]) != trend_direction
            or _direction(entry_rows[-1]) != trend_direction
            or _direction(exit_rows[0]) != trend_direction
            or _direction(center_end_leg) == trend_direction
            or any(not _contiguous_legs(l, r) for l, r in zip(entry_rows, entry_rows[1:]))
            or any(not _contiguous_legs(l, r) for l, r in zip(exit_rows, exit_rows[1:]))
            or not _contiguous_legs(entry_rows[-1], center_first_leg)
            or not _contiguous_legs(center_end_leg, exit_rows[0])
        ):
            continue
        try:
            entry_span = interval_span(entry_rows, direction=trend_direction)
            exit_span = interval_span(exit_rows, direction=trend_direction)
            entry_metric = interval_macd_metrics(
                entry_rows, metrics, direction=trend_direction, revision=macd_revision,
            )
            exit_metric = interval_macd_metrics(
                exit_rows, metrics, direction=trend_direction, revision=macd_revision,
            )
        except (KeyError, TypeError, ValueError):
            continue
        entry_leg = entry_rows[-1]
        exit_leg = exit_rows[-1]
        previous_extreme = float(entry_span["high"] if trend_direction == "up" else entry_span["low"])
        current_extreme = float(exit_span["high"] if trend_direction == "up" else exit_span["low"])
        terminal_extreme = _high(exit_leg) if trend_direction == "up" else _low(exit_leg)
        if abs(terminal_extreme - current_extreme) > 1e-10:
            continue
        price_extreme_break = (
            current_extreme > previous_extreme
            if trend_direction == "up"
            else current_extreme < previous_extreme
        )
        center_metrics = [
            metrics[int(member["idx"])]
            for member in current_members
            if int(member["idx"]) in metrics
        ]
        macd = completed_leg_directional_macd_area_proxy(
            entry_metric,
            exit_metric,
            direction=trend_direction,
            center_metrics=center_metrics or None,
        )
        if not price_extreme_break or not macd.get("strict_macd_divergence"):
            continue
        roots = _roots(exit_leg)
        entry_roots = list(entry_span["source_root_l0_segment_indices"])
        exit_interval_roots = list(exit_span["source_root_l0_segment_indices"])
        center_roots = _center_source_roots(current_center, segment_by_idx)
        if (
            not roots
            or not entry_roots
            or not center_roots
            or max(entry_roots) >= min(exit_interval_roots)
            or max(exit_interval_roots) > int(as_of_root_l0_idx)
            or any(root not in l0_by_root for root in set(center_roots + entry_roots + exit_interval_roots))
        ):
            continue
        side = "sell" if trend_direction == "up" else "buy"
        center_fp = source_fingerprint([l0_by_root[root] for root in sorted(set(center_roots))])
        entry_fp = source_fingerprint([l0_by_root[root] for root in entry_roots])
        exit_fp = source_fingerprint([l0_by_root[root] for root in roots])
        exit_interval_fp = source_fingerprint([l0_by_root[root] for root in exit_interval_roots])
        bsp_type = "consolidation_divergence_sell" if side == "sell" else "consolidation_divergence_buy"
        event_id = stable_bsp_event_id(
            symbol=symbol,
            base_level=base_level,
            target_level=level,
            bsp_type=bsp_type,
            center_source_fingerprint=center_fp,
            leave_source_fingerprint=entry_fp,
            critical_source_fingerprint=exit_interval_fp,
        )
        snapshot_roots = sorted(l0_by_root)
        verified_snapshot = bool(snapshot_roots and max(snapshot_roots) <= int(as_of_root_l0_idx))
        analysis_state = "STRUCTURAL_CANDIDATE" if verified_snapshot else "BLOCKED_UNVERIFIED_SNAPSHOT"
        revisions = {str(k).upper(): str(v) for k, v in dict(level_revisions or {}).items()}
        revisions.setdefault(level, str(level_revision))
        observed_at = str(l0_by_root.get(int(as_of_root_l0_idx), {}).get("t2") or exit_leg.get("t2") or "")
        event = {
            "schema_version": "chan_bsp_event_v1",
            "event_id": event_id,
            "event_revision": "",
            "scope": {"symbol": str(symbol).strip().upper(), "base_level": str(base_level).strip().upper()},
            "symbol": str(symbol).strip().upper(),
            "base_level": str(base_level).strip().upper(),
            "target_level": level,
            "locator_level": "L0",
            "bsp_family": "consolidation_divergence",
            "bsp_type": bsp_type,
            "bsp_code": "PZBC_S" if side == "sell" else "PZBC_B",
            "side": side,
            "formal_bsp": False,
            "state": analysis_state,
            "analysis_state": analysis_state,
            "is_backfilled": False,
            "event_time": str(exit_leg.get("t2") or ""),
            "structure_time": str(exit_leg.get("t2") or ""),
            "observed_at": observed_at,
            "event_price": round(current_extreme, 8),
            "critical_leg": {
                "segment_idx": _idx(exit_leg),
                "direction": trend_direction,
                "root_l0_segment_indices": roots,
                "source_fingerprint": exit_fp,
            },
            "structural_candidate": {
                "trend_direction": trend_direction,
                "center_count": 1,
                "parent_scope": parent_scope_entry,
                "entry_leg": {"segment_idx": _idx(entry_leg), "source_fingerprint": entry_fp},
                "exit_leg": {"segment_idx": _idx(exit_leg), "source_fingerprint": exit_fp},
                "entry_interval": {**entry_span, "source_fingerprint": entry_fp},
                "exit_interval": {**exit_span, "source_fingerprint": exit_interval_fp},
                "center_end_segment_idx": center_end_idx,
                "consolidation_extreme": round(current_extreme, 8),
                "reference_center_source_fingerprint": center_fp,
            },
            "evidence": {
                "consolidation_definition": "single_confirmed_official_center_a_A_b",
                "comparison_direction": trend_direction,
                "entry_leg_segment_idx": _idx(entry_leg),
                "exit_leg_segment_idx": _idx(exit_leg),
                "entry_interval_segment_indices": [int(row["idx"]) for row in entry_rows],
                "exit_interval_segment_indices": [int(row["idx"]) for row in exit_rows],
                "previous_price_extreme": round(previous_extreme, 8),
                "current_price_extreme": round(current_extreme, 8),
                "price_extreme_break": True,
                **macd,
            },
            "revisions": {
                "bsp_rules_revision": BSP_RULES_REVISION,
                "structure_manifest_revision": str(structure_manifest_revision),
                "algorithm_revision": str(algorithm_revision),
                "level_revisions": revisions,
                "center_revision": str(center_revision),
                "generation_revision": str(generation_revision),
                "snapshot_revision": str(snapshot_revision),
                "macd_revision": str(macd_revision),
            },
            "as_of": {
                "root_l0_idx": int(as_of_root_l0_idx),
                "snapshot_mode": str(input_snapshot_mode),
                "snapshot_revision": str(snapshot_revision),
                "verified": verified_snapshot,
            },
            "as_of_root_l0_idx": int(as_of_root_l0_idx),
            "input_snapshot_mode": str(input_snapshot_mode),
        }
        event["event_revision"] = bsp_event_revision(event)
        events.append(event)
    return events


__all__ = ["detect_consolidation_divergence_events", "detect_first_class_events"]
