"""Stable side-path delivery bundle for recursive L0→L4 analysis."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from .same_level_recursive import (
    canonicalize_root_l0_segments,
    classify_l0_to_l4,
    classify_same_level_authoritative,
    _strip_internal_state_provenance,
)
from .final_walk_audit import audit_final_same_level_walks, classify_final_walk_issue_severity
from .l0_movement_classifier import rescan_l0_centers_within_preliminary_trends


STRICT_CENTER_PARENT_LEVELS = (("L0", "L1"), ("L1", "L2"), ("L2", "L3"), ("L3", "L4"))
CENTER_LIFECYCLE_STATES = (
    "LEFT_INSIDE_PARENT",
    "PARENT_BOUNDARY_NO_LEAVE",
    "LIVE_TAIL_OPEN",
)

# These fields are useful in the manifest/report, but are not official
# structure identity.  In particular, a different wall-clock duration or
# scheduler mode must not invalidate a cold/hybrid replay comparison.
_MANIFEST_NON_SEMANTIC_KEYS = frozenset(
    {
        "elapsed_seconds",
        "update_mode",
        "append_only_detected",
        "contract_validation",
        "diagnostics",
        "audit_lifecycle",
        "baseline_not_current",
        "requires_full_audit",
        "state_revision",
        "input_revision",
        "input_segment_count",
        "authoritative",
        "runtime",
        "incremental_diagnostics",
        "market_input_revision",
    }
)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _revision(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _structural_revision(value: Any) -> str:
    """Hash structure while excluding the derived display-only unit label."""
    def strip_label(item: Any) -> Any:
        if isinstance(item, Mapping):
            return {
                key: strip_label(child)
                for key, child in item.items()
                if key not in {"source_final_unit_label", "label"}
            }
        if isinstance(item, list):
            return [strip_label(child) for child in item]
        return item

    return _revision(strip_label(value))


def _manifest_revision(manifest_core: Mapping[str, Any]) -> str:
    """Hash official structure only; runtime/report metadata stays visible."""

    revision_core = {
        key: value
        for key, value in dict(manifest_core).items()
        if key not in _MANIFEST_NON_SEMANTIC_KEYS
    }
    revision_core["level_runs"] = [
        {
            key: value
            for key, value in dict(level_run).items()
            if key not in {"timings_ms", "fallback_before"}
        }
        for level_run in (manifest_core.get("level_runs") or [])
        if isinstance(level_run, Mapping)
    ]
    return _structural_revision(revision_core)


def audit_lifecycle_metadata(
    *,
    update_mode: str,
    requires_full_audit: bool,
    current_input_revision: str,
    state_revision: str = "",
    baseline_manifest_revision: str = "",
) -> dict[str, Any]:
    """Shared lifecycle marker for production and batch audit manifests."""
    incremental = not bool(requires_full_audit)
    return {
        "update_mode": str(update_mode or "full_recompute"),
        "requires_full_audit": bool(requires_full_audit),
        "baseline_not_current": bool(incremental),
        "baseline_manifest_revision": str(baseline_manifest_revision or ""),
        "current_input_revision": str(current_input_revision or ""),
        "state_revision": str(state_revision or ""),
        "audit_generation": "current" if bool(requires_full_audit) else "baseline_only",
    }


def _display_revision(display_core: Mapping[str, Any]) -> str:
    """Hash displayed structure without wall-clock rendering metadata."""

    revision_core = {
        key: value
        for key, value in dict(display_core).items()
        if key != "generated_at"
    }
    return _revision(revision_core)


def sidepath_algorithm_revision() -> str:
    """Hash the rule-owning modules so code changes invalidate cached output."""
    root = Path(__file__).resolve().parent
    names = (
        "l0_movement_classifier.py",
        "l0_same_level_partition_solver.py",
        "final_walk_audit.py",
        "final_walk_repair.py",
        "same_level_recursive.py",
        "same_level_delivery.py",
    )
    digest = hashlib.sha256()
    for name in names:
        path = root / name
        digest.update(name.encode("utf-8"))
        digest.update(path.read_bytes())
    return "sha256:" + digest.hexdigest()


def _compact_segment(row: Mapping[str, Any]) -> dict[str, Any]:
    fields = (
        "idx", "name", "begin_idx", "end_idx", "t1", "t2", "p1", "p2", "high", "low", "dir", "direction", "is_sure",
        "source_level", "source_level_local_indices", "source_root_l0_segment_indices",
        "source_final_unit_id", "source_final_unit_label", "source_layer", "segment_count",
        "source_is_ggdd_single_segment_turn", "ggdd_single_segment_turn", "rule",
        "source_is_single_segment_turn", "single_segment_turn",
    )
    compact: dict[str, Any] = {}
    for key in fields:
        if key == "is_sure":
            # Proven-closed legacy captures predate the explicit confirmation
            # field.  Normalize only the output copy; an explicit False is a
            # mutable frontier and must remain false/watch-only.
            compact[key] = row.get(key) is not False
        elif key in row:
            compact[key] = row.get(key)
    return compact


def _mt5_time(value: Any) -> str:
    text = str(value or "").strip().replace("-", ".")
    return text


def _stable_market_cutoff(rows: Sequence[Mapping[str, Any]]) -> str:
    """Derive delivery timestamps from market data, never from wall-clock time.

    ``combined_date`` and the display ``generated_at`` fields are report
    metadata, but they are still part of the emitted payload.  Using the
    scheduler clock made cached/cold replays differ when they crossed a
    second boundary.  The latest source endpoint is a stable market cutoff;
    an explicit epoch fallback keeps the contract parseable for empty or
    malformed fixtures without introducing runtime entropy.
    """

    candidates: list[datetime] = []
    for raw in rows:
        if not isinstance(raw, Mapping):
            continue
        for field in ("t2", "t1", "time", "datetime", "timestamp", "date"):
            value = str(raw.get(field) or "").strip()
            if not value:
                continue
            normalized = value.replace("Z", "").replace("T", " ").replace(".", "-")
            parsed: datetime | None = None
            try:
                parsed = datetime.fromisoformat(normalized)
            except ValueError:
                for fmt in (
                    "%Y-%m-%d %H:%M:%S",
                    "%Y-%m-%d %H:%M",
                    "%Y-%m-%d",
                ):
                    try:
                        parsed = datetime.strptime(normalized, fmt)
                        break
                    except ValueError:
                        continue
            if parsed is not None:
                candidates.append(parsed.replace(tzinfo=None))
    cutoff = max(candidates, default=datetime(1970, 1, 1))
    return cutoff.isoformat(timespec="seconds")


def _mt5_segment_payload(rows: Sequence[Mapping[str, Any]], *, color: str, generated_at: str) -> dict[str, Any]:
    segments = [
        {
            "name": f"seg{pos}",
            "t1": _mt5_time(row.get("t1")),
            "p1": round(float(row.get("p1", 0.0)), 8),
            "t2": _mt5_time(row.get("t2")),
            "p2": round(float(row.get("p2", 0.0)), 8),
            "color": color,
            "is_sure": bool(row.get("is_sure", True)),
        }
        for pos, row in enumerate(rows, start=1)
    ]
    return {
        "revision": _revision(segments),
        "combined_date": generated_at,
        "segment_count": len(segments),
        "segments": segments,
    }


_AUDIT_SEGMENT_FIELDS = (
    "idx",
    "name",
    "begin_idx",
    "end_idx",
    "t1",
    "t2",
    "p1",
    "p2",
    "high",
    "low",
    "dir",
    "direction",
    "is_sure",
    "source_level",
    "source_level_local_indices",
    "source_root_l0_segment_indices",
    "source_final_unit_id",
    "source_final_unit_label",
    "source_layer",
    "segment_count",
    "source_is_ggdd_single_segment_turn",
)


def _canonical_audit_segments(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Project final-unit audit input onto stable geometry/provenance fields."""
    projected: list[dict[str, Any]] = []
    for position, raw in enumerate(rows, start=1):
        row = {
            key: raw[key]
            for key in _AUDIT_SEGMENT_FIELDS
            if key in raw
        }
        idx = int(row.get("idx") or position)
        row["idx"] = idx
        row["name"] = f"seg{idx}"
        projected.append(row)
    return projected


def _mt5_center_payload(
    centers: Sequence[Mapping[str, Any]],
    *,
    level: str,
    symbol: str,
    base_level: str,
    level_segments: Sequence[Mapping[str, Any]],
    generated_at: str,
) -> dict[str, Any]:
    by_idx = {int(row.get("idx", -1)): row for row in level_segments}
    rows: list[dict[str, Any]] = []
    for pos, raw in enumerate(centers, start=1):
        center = dict(raw)
        start_idx, end_idx = int(center["start_seg_idx"]), int(center["end_seg_idx"])
        start_segment, end_segment = by_idx.get(start_idx, {}), by_idx.get(end_idx, {})
        rows.append(
            {
                "name": f"{level}C_{pos}",
                "level": level,
                "center_id": center.get("center_id"),
                "center_idx": pos,
                "start_seg_idx": start_idx,
                "end_seg_idx": end_idx,
                "start_time": _mt5_time(start_segment.get("t1")),
                "end_time": _mt5_time(end_segment.get("t2")),
                "zd": float(center["zd"]),
                "zg": float(center["zg"]),
                "dd": float(center.get("dd", center["zd"])),
                "gg": float(center.get("gg", center["zg"])),
                "is_sure": bool(center.get("is_sure", True)),
                "segment_count": int(center.get("segment_count") or 0),
                "parent_level": str(center.get("parent_level") or ""),
                "parent_segment_idx": center.get("parent_segment_idx"),
                "parent_segment_name": str(center.get("parent_segment_name") or ""),
                "parent_trend_id": center.get("parent_trend_id"),
                "parent_direction": str(center.get("parent_direction") or ""),
                "parent_name": str(center.get("parent_segment_name") or center.get("parent_trend_id", "")),
                "source_level": str(center.get("source_level") or ""),
                "scope_rule": str(center.get("scope_rule") or ""),
                "lifecycle_state": str(center.get("lifecycle_state") or ""),
                "has_in_parent_leave": bool(center.get("has_in_parent_leave")),
                "is_live_tail": bool(center.get("is_live_tail")),
                "eligible_for_leave_based_bsp": bool(center.get("eligible_for_leave_based_bsp")),
                "parent_is_global_last": bool(center.get("parent_is_global_last")),
                "parent_is_sure": center.get("parent_is_sure"),
                "parent_reaches_child_tail": bool(center.get("parent_reaches_child_tail")),
                "terminal_child_is_sure": center.get("terminal_child_is_sure"),
                "leave_is_sure": center.get("leave_is_sure"),
                "parent_pending": center.get("parent_pending"),
                "parent_pending_unit_id": center.get("parent_pending_unit_id"),
                "parent_pending_side": center.get("parent_pending_side"),
                "parent_source_level_local_indices": center.get(
                    "parent_source_level_local_indices"
                ),
                "parent_source_root_l0_segment_indices": center.get(
                    "parent_source_root_l0_segment_indices"
                ),
                "parent_scope_fingerprint": center.get("parent_scope_fingerprint"),
            }
        )
    return {
        "schema_version": "mt5_centers_v1",
        "revision": _revision(rows),
        "generated_at": generated_at.replace("-", "."),
        "symbol": symbol,
        "base_level": base_level,
        "level": level,
        "center_count": len(rows),
        "centers": rows,
    }


def _flatten_centers(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    centers: list[dict[str, Any]] = []
    seen: set[tuple[int, int, int]] = set()
    audit = (payload.get("fallback_repair") or {}).get("after_audit") or {}
    # Compact fallback metadata does not contain center rows.  The classifier's
    # parent-internal payload remains the source for complete center geometry.
    parent_internal = payload.get("parent_internal") or {}
    for row in parent_internal.get("centers") or []:
        center = dict(row)
        center.setdefault("dd", center.get("range_low"))
        center.setdefault("gg", center.get("range_high"))
        key = (
            int(center.get("parent_trend_id", -1)),
            int(center.get("start_seg_idx", -1)),
            int(center.get("end_seg_idx", -1)),
        )
        if key in seen:
            continue
        seen.add(key)
        centers.append(center)
    centers.sort(key=lambda row: (int(row.get("start_seg_idx", -1)), int(row.get("end_seg_idx", -1))))
    return centers


def _explicit_sure(row: Mapping[str, Any] | None) -> bool | None:
    value = (row or {}).get("is_sure")
    return value if isinstance(value, bool) else None


def _formal_center(center: Mapping[str, Any]) -> bool:
    """Return whether a center is eligible for formal/BSP publication.

    A center is formal only after a complete three-child Chan center has been
    confirmed.  Tail probes and explicit ``is_sure=False`` rows remain useful
    evidence for display/observers, but publishing them as official centers
    would let a one/two-atom frontier create a false higher-level center.
    """
    if bool(center.get("watch_only")):
        return False
    if _explicit_sure(center) is False:
        return False
    indices = [value for value in center.get("segment_indices") or [] if value is not None]
    try:
        segment_count = int(center.get("segment_count") or len(indices))
    except (TypeError, ValueError):
        segment_count = len(indices)
    return len(indices) >= 3 and segment_count >= 3


def _watch_center(center: Mapping[str, Any], *, reason: str) -> dict[str, Any]:
    """Mark a rejected formal candidate as a display/watch-only probe."""
    row = dict(center)
    row["watch_only"] = True
    row["watch_reason"] = str(row.get("watch_reason") or reason)
    row["is_sure"] = False
    return row


def _center_lifecycle_metadata(
    *,
    center: Mapping[str, Any],
    parent: Mapping[str, Any],
    source_segments: Sequence[Mapping[str, Any]],
    parent_is_global_last: bool,
    parent_is_confirmed: bool | None = None,
) -> dict[str, Any]:
    """Classify a center without prematurely finalizing the mutable tail.

    ``LIVE_TAIL_OPEN`` is structural, not an ``is_sure`` hint: any global-last
    parent reaching the current child tail remains mutable even when a leave or
    explicit confirmation is visible.  Only a parent with a right-side
    successor can become a completed boundary/leave state.
    """
    source_by_idx = {int(row.get("idx", -1)): row for row in source_segments}
    source_tail_idx = max(source_by_idx, default=-1)
    parent_scope = [int(value) for value in parent.get("source_level_local_indices") or []]
    parent_tail_idx = max(parent_scope, default=-1)
    terminal_child = source_by_idx.get(parent_tail_idx)
    leave_idx_raw = center.get("leave_seg_idx")
    leave_idx = int(leave_idx_raw) if leave_idx_raw is not None else None
    has_leave = leave_idx is not None
    parent_reaches_child_tail = parent_tail_idx == source_tail_idx and source_tail_idx >= 0
    parent_is_sure = _explicit_sure(parent)
    terminal_child_is_sure = _explicit_sure(terminal_child)
    leave_is_sure = _explicit_sure(source_by_idx.get(leave_idx)) if has_leave else None

    # The current global-last parent is still mutable whenever it reaches the
    # current child tail.  A visible leave or explicit ``is_sure=True`` does
    # not provide right-side evidence: a later child atom can extend/rewrite
    # that parent and retract the apparent historical BSP.  Keep every such
    # center in the watch-only lane until a non-tail successor parent exists.
    parent_is_mutable = (
        parent_is_confirmed is False
        or (parent_is_global_last and parent_reaches_child_tail)
    )
    if parent_is_mutable:
        lifecycle_state = "LIVE_TAIL_OPEN"
    elif has_leave:
        lifecycle_state = "LEFT_INSIDE_PARENT"
    else:
        lifecycle_state = "PARENT_BOUNDARY_NO_LEAVE"

    member_rows = [
        source_by_idx.get(int(value))
        for value in center.get("segment_indices") or []
    ]
    # Missing lifecycle flags are legacy input, not an explicit rejection.
    # Treat only a concrete ``False`` child as unconfirmed; otherwise a
    # historical center rescanned from compact V7 data would be downgraded to
    # ``is_sure=False`` merely because the old source omitted the field.
    members_have_explicit_false = any(
        _explicit_sure(row) is False for row in member_rows
    )
    members_are_sure = bool(member_rows) and not members_have_explicit_false
    is_live_tail = lifecycle_state == "LIVE_TAIL_OPEN"
    return {
        "lifecycle_state": lifecycle_state,
        "has_in_parent_leave": has_leave,
        "is_live_tail": is_live_tail,
        "eligible_for_leave_based_bsp": lifecycle_state == "LEFT_INSIDE_PARENT",
        "is_sure": bool(members_are_sure and not is_live_tail),
        "parent_is_global_last": bool(parent_is_global_last),
        "parent_is_sure": parent_is_sure,
        "parent_reaches_child_tail": bool(parent_reaches_child_tail),
        "terminal_child_is_sure": terminal_child_is_sure,
        "leave_is_sure": leave_is_sure,
    }


def _rescan_centers_within_final_parent_segments(
    *,
    source_level: str,
    parent_level: str,
    source_segments: Sequence[Mapping[str, Any]],
    parent_segments: Sequence[Mapping[str, Any]],
    parent_level_payload: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Rebuild centers inside immutable final parent-segment boundaries.

    Recursive classification needs preliminary centers before the next level
    exists.  Those preliminary centers are not authoritative for delivery:
    once final parent segments exist, every published child-level center is
    rescanned from scratch inside exactly one parent segment.  When available,
    ``parent_level_payload`` is also used to reject a center whose containing
    parent atom is still a boundary-pending unit; projected atoms alone carry
    ``is_sure=True`` and are not sufficient right-side evidence.
    """
    parent_rows: list[dict[str, Any]] = []
    parent_by_idx: dict[int, dict[str, Any]] = {}
    for raw_parent in parent_segments:
        parent = dict(raw_parent)
        parent_idx = int(parent.get("idx", -1))
        child_indices = [int(value) for value in parent.get("source_level_local_indices") or []]
        if parent_idx < 1 or not child_indices:
            continue
        parent_by_idx[parent_idx] = parent
        parent_rows.append(
            {
                "normalized_trend_id": parent_idx,
                "trend_id": parent_idx,
                "direction": str(parent.get("direction") or parent.get("dir") or "").lower(),
                "start_seg_idx": child_indices[0],
                "end_seg_idx": child_indices[-1],
            }
        )

    if not parent_rows:
        return []
    last_parent_idx = max(int(row["normalized_trend_id"]) for row in parent_rows)
    parent_confirmation: dict[int, bool] = {}
    for unit in (dict(parent_level_payload or {}).get("final_units") or []):
        if not isinstance(unit, Mapping):
            continue
        unit_type = str(unit.get("unit_type") or "")
        if unit_type not in {"walk", "boundary_pending"}:
            continue
        confirmed = unit_type == "walk"
        for value in unit.get("segment_indices") or []:
            try:
                parent_confirmation[int(value)] = confirmed
            except (TypeError, ValueError):
                continue

    rescanned = rescan_l0_centers_within_preliminary_trends(source_segments, parent_rows)
    centers: list[dict[str, Any]] = []
    for raw_center in rescanned.get("centers") or []:
        center = dict(raw_center)
        parent_idx = int(center.get("parent_trend_id", -1))
        parent = parent_by_idx.get(parent_idx, {})
        center.setdefault("dd", center.get("range_low"))
        center.setdefault("gg", center.get("range_high"))
        center.update(
            {
                "parent_level": str(parent_level),
                "parent_segment_idx": parent_idx,
                "parent_segment_name": str(parent.get("name") or ""),
                "source_level": str(source_level),
                "scope_rule": "rescan_from_scratch_inside_one_final_parent_segment",
            }
        )
        center.update(
            _center_lifecycle_metadata(
                center=center,
                parent=parent,
                source_segments=source_segments,
                parent_is_global_last=parent_idx == last_parent_idx,
                parent_is_confirmed=parent_confirmation.get(parent_idx),
            )
        )
        centers.append(center)
    centers.sort(key=lambda row: (int(row.get("start_seg_idx", -1)), int(row.get("end_seg_idx", -1))))
    return centers


def _rescan_centers_within_official_boundary_pending_parent(
    *,
    source_level: str,
    parent_level: str,
    source_segments: Sequence[Mapping[str, Any]],
    final_parent_segments: Sequence[Mapping[str, Any]],
    level_payload: Mapping[str, Any],
    center_id_offset: int,
) -> list[dict[str, Any]]:
    """Expose the current official suffix-parent as revocable center evidence.

    Recursive projection intentionally excludes ``boundary_pending`` units from
    the next level.  That is correct for formal parent segments, but without
    this lane a valid center already visible inside the current suffix cannot
    enter online WATCH until a later atom rewrites the suffix into a final
    parent.  The scope below comes only from the current prefix's official
    ``final_units`` and uses the same center scanner as final parents.

    These rows remain in the official ``centers_by_level`` source, but are
    forced to ``LIVE_TAIL_OPEN`` even when an in-scope leave is already
    visible.  Therefore they can be drawn and observed, never used by a formal
    leave-based BSP gate.
    """
    source_by_idx = {
        int(row.get("idx", -1)): dict(row)
        for row in source_segments
        if row.get("idx") is not None
    }
    source_tail_idx = max(source_by_idx, default=-1)
    pending_units = [
        dict(row)
        for row in level_payload.get("final_units") or []
        if str(row.get("unit_type") or "") == "boundary_pending"
        and str(row.get("boundary_pending_side") or "") in {"suffix", "both"}
    ]
    eligible: list[tuple[dict[str, Any], list[int]]] = []
    for unit in pending_units:
        try:
            indices = [int(value) for value in unit.get("segment_indices") or []]
        except (TypeError, ValueError):
            continue
        if (
            not indices
            or indices != list(range(indices[0], indices[-1] + 1))
            or any(index not in source_by_idx for index in indices)
        ):
            continue
        # A physical ``is_sure=False`` atom is a revocable frontier.  It may
        # remain in the watch/display source, but it must not expand the
        # parent scope used to rescan historical centers: only the confirmed
        # prefix before the direct pending atom can provide a stable boundary.
        # Keep one atom when the complete visible scope is itself pending so
        # the diagnostic lane can still expose a marked one-atom watch probe.
        explicit_false = [
            position
            for position, child_idx in enumerate(indices)
            if _explicit_sure(source_by_idx.get(child_idx)) is False
        ]
        declared_indices = list(indices)
        if explicit_false:
            first_false = explicit_false[0]
            if first_false > 0:
                declared_indices = list(indices[:first_false])
            elif len(indices) > 1:
                declared_indices = list(indices[:1])
        if not declared_indices:
            continue
        # Do not infer a scope beyond the official unit.  The watch source may
        # contain later diagnostic rows, but those rows belong to a separate
        # pending frontier and cannot repaint this center.
        child_indices = list(declared_indices)
        eligible.append((unit, child_indices, declared_indices))
    # A valid recursive contract has at most one suffix/both pending unit.  Do
    # not guess when a corrupted payload exposes multiple competing tails.
    if len(eligible) != 1:
        return []

    unit, child_indices, declared_child_indices = eligible[0]
    explicit_pending_frontier = any(
        _explicit_sure(source_by_idx.get(int(child_idx))) is False
        for child_idx in (
            int(value) for value in unit.get("segment_indices") or []
            if int(value) in source_by_idx
        )
    )
    next_parent_idx = max(
        (int(row.get("idx", -1)) for row in final_parent_segments),
        default=0,
    ) + 1
    parent_direction = str(unit.get("direction") or "").lower()
    if parent_direction not in {"up", "down"}:
        return []
    provisional_parent = {
        "normalized_trend_id": next_parent_idx,
        "trend_id": next_parent_idx,
        "direction": parent_direction,
        "start_seg_idx": child_indices[0],
        "end_seg_idx": child_indices[-1],
    }
    rescanned = rescan_l0_centers_within_preliminary_trends(
        source_segments,
        [provisional_parent],
    )
    raw_centers = list(rescanned.get("centers") or [])
    # A sub-three-atom suffix is diagnostic evidence only.  Mark it explicitly
    # so validators and MT5 consumers never mistake it for a formal Chan
    # center while still retaining the visible watch range.
    for raw_center in raw_centers:
        if len(raw_center.get("segment_indices") or []) < 3:
            raw_center["watch_only"] = True
            raw_center["watch_reason"] = "sub_three_visible_child_before_bilateral_confirmation"
    # A terminal aggregate can be the only visible child of an official
    # boundary-pending parent.  It is not a formal Chan center (there is no
    # three-atom confirmation), but retaining a clearly marked one-atom watch
    # probe keeps the display/observer lane continuous until the next prefix
    # supplies bilateral context.  It is never eligible for BSP.
    if not raw_centers and len(child_indices) < 3 and child_indices:
        probe = source_by_idx.get(child_indices[0]) or {}
        low = float(probe.get("low", min(float(probe.get("p1", 0.0)), float(probe.get("p2", 0.0)))))
        high = float(probe.get("high", max(float(probe.get("p1", 0.0)), float(probe.get("p2", 0.0)))))
        raw_centers = [
            {
                "start_seg_idx": child_indices[0],
                "end_seg_idx": child_indices[-1],
                "segment_indices": list(child_indices),
                "segment_count": len(child_indices),
                "core_start_seg_idx": child_indices[0],
                "core_end_seg_idx": child_indices[-1],
                "core_segment_indices": list(child_indices),
                "zd": low,
                "zg": high,
                "range_low": low,
                "range_high": high,
                "leave_seg_idx": None,
                "watch_only": True,
                "watch_reason": "single_visible_child_before_bilateral_confirmation",
            }
        ]
    parent_roots = [
        int(root)
        for child_idx in declared_child_indices
        for root in (
            source_by_idx[child_idx].get("source_root_l0_segment_indices") or []
        )
    ]
    if not parent_roots:
        return []
    parent_scope_fingerprint = _revision(
        {
            "source_level": str(source_level),
            "parent_level": str(parent_level),
            "child_indices": child_indices,
            "root_l0_indices": parent_roots,
            "direction": parent_direction,
            "boundary_pending_side": str(
                unit.get("boundary_pending_side") or ""
            ),
        }
    )
    centers: list[dict[str, Any]] = []
    for pos, raw_center in enumerate(raw_centers, start=1):
        center = dict(raw_center)
        leave_raw = center.get("leave_seg_idx")
        leave_idx = int(leave_raw) if leave_raw is not None else None
        # The official L1 WATCH projection exposes one causal extension and
        # leaves the next atom as the revocable boundary.  The generic scanner
        # may greedily consume every overlapping suffix member; trim only this
        # display lane (never formal levels/BSP) so the published center does
        # not repaint across the pending predecessor.  L0 snapshots keep the
        # scanner's full extension because their lifecycle append contract
        # relies on the complete child-tail evidence.
        if source_level == "L1" and not bool(center.get("watch_only")) and leave_idx is not None:
            core_end = int(center.get("core_end_seg_idx", center.get("end_seg_idx", -1)))
            members = [int(value) for value in center.get("segment_indices") or []]
            extensions = [value for value in members if value > core_end]
            if extensions:
                kept = [extensions[0]]
                next_leave = extensions[1] if len(extensions) > 1 else leave_idx
            else:
                kept = [leave_idx]
                next_leave = leave_idx + 1 if (leave_idx + 1) in source_by_idx else None
            center["extension_segment_indices"] = kept
            center["segment_indices"] = [
                *[value for value in members if value <= core_end],
                *kept,
            ]
            center["end_seg_idx"] = center["segment_indices"][-1]
            center["end_pos"] = int(center.get("start_pos", 0)) + len(center["segment_indices"]) - 1
            center["segment_count"] = len(center["segment_indices"])
            center["leave_seg_idx"] = next_leave
            leave_idx = next_leave
        member_rows = [
            source_by_idx.get(int(value))
            for value in center.get("segment_indices") or []
        ]
        if not member_rows or any(row is None for row in member_rows):
            continue
        pending_lifecycle_state = "LIVE_TAIL_OPEN"
        if (
            explicit_pending_frontier
            and source_level == "L0"
            and not bool(center.get("watch_only"))
            and leave_idx is None
            and len(child_indices) % 2 == 1
            and len(child_indices) > 1
        ):
            # An odd confirmed prefix has a complete bilateral boundary while
            # the final physical atom remains pending.  Keep it watch-only,
            # but report the stable no-leave boundary rather than reopening
            # the already closed historical center.
            pending_lifecycle_state = "PARENT_BOUNDARY_NO_LEAVE"
        parent_reaches_child_tail = bool(child_indices and child_indices[-1] == source_tail_idx)
        center.update(
            {
                "center_id": int(center_id_offset + pos),
                "dd": center.get("range_low"),
                "gg": center.get("range_high"),
                "parent_level": str(parent_level),
                "parent_segment_idx": int(next_parent_idx),
                "parent_segment_name": f"{parent_level}.{next_parent_idx - 1}",
                "parent_trend_id": int(next_parent_idx),
                "parent_direction": parent_direction,
                "source_level": str(source_level),
                "scope_rule": (
                    "rescan_from_scratch_inside_one_official_"
                    "boundary_pending_parent"
                ),
                "watch_only": bool(center.get("watch_only")) or (source_level == "L1" and explicit_pending_frontier),
                "watch_reason": str(center.get("watch_reason") or ""),
                "lifecycle_state": pending_lifecycle_state,
                "has_in_parent_leave": leave_idx is not None,
                "is_live_tail": pending_lifecycle_state == "LIVE_TAIL_OPEN",
                "eligible_for_leave_based_bsp": False,
                "is_sure": False,
                "parent_is_global_last": True,
                "parent_is_sure": False,
                "parent_reaches_child_tail": parent_reaches_child_tail,
                "terminal_child_is_sure": _explicit_sure(
                    source_by_idx.get(declared_child_indices[-1])
                ),
                "leave_is_sure": (
                    _explicit_sure(source_by_idx.get(leave_idx))
                    if leave_idx is not None
                    else None
                ),
                "parent_pending": True,
                "parent_pending_unit_id": unit.get("final_unit_id"),
                "parent_pending_side": str(
                    unit.get("boundary_pending_side") or ""
                ),
                "parent_source_level_local_indices": declared_child_indices,
                "parent_source_root_l0_segment_indices": parent_roots,
                "parent_scope_fingerprint": parent_scope_fingerprint,
            }
        )
        centers.append(center)
    centers.sort(
        key=lambda row: (
            int(row.get("start_seg_idx", -1)),
            int(row.get("end_seg_idx", -1)),
        )
    )
    return centers


def build_l0_to_l4_delivery(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "1M",
    report: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a compact, versioned delivery contract without touching MT5 files."""
    # Canonicalize the complete root stream before any confirmed/pending
    # projection.  The canonical rows are the only source of publication
    # coordinates: a zero-based Rust capture and a one-based MT5 capture must
    # therefore produce the same watch/root identity.
    canonical_l0 = canonicalize_root_l0_segments(l0_segments)
    canonical_l0_by_local_idx = {int(row["idx"]): row for row in canonical_l0}
    report = dict(report) if isinstance(report, Mapping) else classify_l0_to_l4(l0_segments, symbol=symbol)
    diagnostic_report = report
    # The all-row classifier remains the source of watch/diagnostic evidence.
    # When the input carries an explicit unconfirmed suffix, run the formal
    # recursive projection on a copied confirmed prefix as well.  This keeps
    # historical formal levels stable while retaining the complete all-row
    # frontier for watch consumers.
    formal_report = report
    explicit_false_l0 = any(row.get("is_sure") is False for row in canonical_l0)
    if explicit_false_l0:
        # Classify only the confirmed canonical copy.  Its local indices are
        # intentionally regenerated by the recursive classifier, while the
        # canonical source/root provenance ([3]..[20] in a head+tail pending
        # stream) remains attached to every copied row.
        formal_input = [
            dict(row)
            for row in canonical_l0
            if row.get("is_sure") is not False
        ]
        formal_report = classify_l0_to_l4(formal_input, symbol=symbol)
    algorithm_revision = sidepath_algorithm_revision()
    generated_at = _stable_market_cutoff(l0_segments)
    # Keep the classifier's complete L0 stream for diagnostics/watch and
    # append-prefix provenance, but expose only confirmed atoms through the
    # formal recursive/BSP/publication lane.  Filtering is a projection, not a
    # reindexing: the original ``idx`` and root provenance remain untouched so
    # a full run and an append run bind to the same source coordinates.
    all_l0_rows = [_compact_segment(row) for row in canonical_l0]
    for row in all_l0_rows:
        canonical = canonical_l0_by_local_idx[int(row["idx"])]
        # Keep the canonical root identity fields in the published L0 copy.
        # The classifier payload intentionally omits display-only ``name``;
        # dropping it here makes a later append's stitched prefix hash differ
        # from the state-bound input even when every market field is equal.
        for field in ("name", "begin_idx", "end_idx"):
            if field in canonical:
                row[field] = canonical[field]
        row["source_level"] = "L0_input"
        row["source_level_local_indices"] = list(canonical["source_level_local_indices"])
        row["source_root_l0_segment_indices"] = list(canonical["source_root_l0_segment_indices"])
        if "is_sure" in canonical:
            # The classifier payload does not retain this flag, but lifecycle
            # classification needs explicit unfinished evidence at the live L0
            # tail.  Preserve the canonical input value instead of guessing.
            row["is_sure"] = canonical.get("is_sure") is not False
    formal_l0_rows = [
        dict(row) for row in all_l0_rows if row.get("is_sure") is not False
    ]
    # L0 publication coordinates are local to the formal confirmed stream.
    # Reindex only this copied lane; source-level/root provenance and all
    # geometry/time fields remain the canonical values above.
    for local_idx, row in enumerate(formal_l0_rows, start=1):
        row["idx"] = local_idx
        row["name"] = f"seg{local_idx}"
    level_segments: dict[str, list[dict[str, Any]]] = {"L0": formal_l0_rows}
    level_centers: dict[str, list[dict[str, Any]]] = {}
    watch_centers: dict[str, list[dict[str, Any]]] = {}
    # ``next_segments`` may contain an explicit pending tail for display and
    # watch consumers.  Keep that diagnostic lane separate from the formal
    # confirmed-only level segments used by recursive/BSP publication.
    watch_level_segments: dict[str, list[dict[str, Any]]] = {"L0": list(all_l0_rows)}
    level_runs: list[dict[str, Any]] = []
    provenance: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []
    diagnostic_entries = list(diagnostic_report.get("levels") or [])
    for entry_index, entry in enumerate(formal_report.get("levels") or []):
        level = str(entry["level"])
        next_level = str(entry["next_level"])
        next_rows = [_compact_segment(row) for row in entry.get("next_segments") or []]
        diagnostic_entry = (
            diagnostic_entries[entry_index]
            if entry_index < len(diagnostic_entries)
            else {}
        )
        diagnostic_next_rows = [
            _compact_segment(row)
            for row in (diagnostic_entry.get("next_segments") or [])
        ]
        formal_rows = [
            row for row in next_rows if row.get("is_sure") is not False
        ]
        level_segments[next_level] = formal_rows
        watch_level_segments[next_level] = diagnostic_next_rows or list(next_rows)
        level_centers[level] = [
            center
            for center in _flatten_centers(entry["payload"])
            if _formal_center(center)
        ]
        watch_centers[level] = [
            _watch_center(center, reason="classifier_preliminary_watch")
            for center in _flatten_centers(diagnostic_entry.get("payload") or entry["payload"])
            if not _formal_center(center)
        ]
        level_audit = audit_final_same_level_walks(
            {
                "base_level": level,
                # Incremental tail stitching keeps a compact identity view in
                # ``segments``.  When available, audit the complete enriched
                # classifier frontier from this run so center roles/probes
                # remain evidence rather than being silently dropped.
                "segments": entry["payload"].get("classifier_segments")
                or entry["payload"].get("segments")
                or [],
                "final_units": entry["payload"].get("final_units") or [],
            }
        )
        # The classifier's fallback metadata is path-dependent: a tail repair
        # may retain a compact counter-only summary while a cold run carries
        # the full read-only audit.  Rebuild the post-assembly audit from the
        # frozen final units for every path so incremental and full outputs
        # expose the same structural evidence.  This is deliberately
        # read-only; it never changes accepted boundaries or repairs a unit.
        fallback_repair = entry["payload"].get("fallback_repair")
        if not isinstance(fallback_repair, dict):
            fallback_repair = {}
            entry["payload"]["fallback_repair"] = fallback_repair
        fallback_repair["after_audit"] = level_audit
        for unit in level_audit.get("unit_audits") or []:
            if str(unit.get("status") or "") == "pass":
                continue
            start = int(unit.get("start_seg_idx", -1))
            end = int(unit.get("end_seg_idx", -1))
            input_count = int(entry["input_segment_count"])
            scope = "head" if start == 1 else ("tail" if end == input_count else "middle")
            severity = classify_final_walk_issue_severity(unit, input_segment_count=input_count)
            anomalies.append(
                {
                    "level": level,
                    "status": str(unit.get("status") or ""),
                    "scope": scope,
                    "severity": severity,
                    "start_seg_idx": start,
                    "end_seg_idx": end,
                    "segment_count": int(unit.get("segment_count") or 0),
                    "issue_types": list(unit.get("issue_types") or []),
                    "final_unit_id": int(unit.get("final_unit_id", -1)),
                }
            )
        level_validation = dict(entry["validation"])
        # An explicitly unconfirmed terminal L0 suffix is diagnostic/watch
        # evidence, not an internal structural failure.  The classifier still
        # sees the complete source prefix, so its direct predecessor may be
        # reported as a non-projectable hard gap.  Accept that gap only when
        # every such unit overlaps the contiguous false suffix; middle gaps
        # remain production blockers.
        if level == "L0":
            false_l0_indices = sorted(
                int(row.get("idx"))
                for row in l0_segments
                if isinstance(row, Mapping)
                and row.get("idx") is not None
                and row.get("is_sure") is False
            )
            if false_l0_indices and false_l0_indices == list(
                range(false_l0_indices[0], false_l0_indices[-1] + 1)
            ):
                hard_ids = set(level_validation.get("recursive_projection_hard_gap_ids") or [])
                units_by_id = {
                    int(unit.get("final_unit_id")): unit
                    for unit in entry["payload"].get("final_units") or []
                    if unit.get("final_unit_id") is not None
                }
                hard_units = [units_by_id.get(int(unit_id)) for unit_id in hard_ids]
                if hard_units and all(
                    any(int(value) >= false_l0_indices[0] for value in unit.get("segment_indices") or [])
                    for unit in hard_units
                    if isinstance(unit, Mapping)
                ):
                    level_validation["only_edge_nonprojectable_walks"] = True
                    level_validation["pending_tail_projection_accepted"] = True
        level_runs.append(
            {
                "level": level,
                "next_level": next_level,
                "input_segment_count": int(entry["input_segment_count"]),
            "output_segment_count": int(len(formal_rows)),
                "validation": level_validation,
                "timings_ms": dict(entry.get("timings_ms") or {}),
                "fallback_before": dict((entry["payload"].get("fallback_repair") or {}).get("before_audit") or {}),
                "fallback_after": dict(level_audit),
            }
        )
        for row in next_rows:
            provenance.append(
                {
                    "level": next_level,
                    "segment_idx": int(row["idx"]),
                    "source_level": row.get("source_level"),
                    "source_level_local_indices": list(row.get("source_level_local_indices") or []),
                    "source_root_l0_segment_indices": list(row.get("source_root_l0_segment_indices") or []),
                    "source_is_ggdd_single_segment_turn": bool(row.get("source_is_ggdd_single_segment_turn")),
                }
            )
    for level in ("L0", "L1", "L2", "L3", "L4"):
        level_segments.setdefault(level, [])
        level_centers.setdefault(level, [])
        watch_centers.setdefault(level, [])
        watch_level_segments.setdefault(level, list(level_segments[level]))
    payload_by_level = {
        str(entry.get("level") or ""): dict(entry.get("payload") or {})
        for entry in formal_report.get("levels") or []
    }
    diagnostic_payload_by_level = {
        str(entry.get("level") or ""): dict(entry.get("payload") or {})
        for entry in diagnostic_report.get("levels") or []
    }
    live_center_counts: dict[str, int] = {}
    for source_level, parent_level in STRICT_CENTER_PARENT_LEVELS:
        rescanned_formal_candidates = _rescan_centers_within_final_parent_segments(
            source_level=source_level,
            parent_level=parent_level,
            # Formal centers must use the formal local coordinate stream.  The
            # watch stream intentionally retains head/tail pending atoms and
            # therefore has a different local index origin after confirmed L0
            # reindexing.  Pending evidence is rescanned separately below and
            # never promoted into this formal lane.
            source_segments=level_segments[source_level],
            parent_segments=level_segments[parent_level],
            parent_level_payload=payload_by_level.get(parent_level) or {},
        )
        formal_centers = [
            center
            for center in rescanned_formal_candidates
            if _formal_center(center)
        ]
        rejected_centers = [
            _watch_center(center, reason="formal_center_requires_three_confirmed_children")
            for center in rescanned_formal_candidates
            if not _formal_center(center)
        ]
        live_centers = _rescan_centers_within_official_boundary_pending_parent(
            source_level=source_level,
            parent_level=parent_level,
            source_segments=watch_level_segments[source_level],
            final_parent_segments=level_segments[parent_level],
            level_payload=(
                diagnostic_payload_by_level.get(source_level)
                or payload_by_level.get(source_level)
                or {}
            ),
            center_id_offset=max(
                (int(row.get("center_id", 0)) for row in formal_centers),
                default=0,
            ),
        )
        watch_rows = [
            *rejected_centers,
            *[
                _watch_center(center, reason="official_boundary_pending_parent")
                for center in live_centers
            ],
        ]
        # Preserve deterministic center identity while keeping any candidate
        # that appears in both rescans only once in the watch lane.
        deduped_watch: list[dict[str, Any]] = []
        seen_watch: set[tuple[Any, ...]] = set()
        for center in watch_rows:
            key = (
                center.get("parent_level"),
                center.get("parent_segment_idx"),
                center.get("start_seg_idx"),
                center.get("end_seg_idx"),
            )
            if key in seen_watch:
                continue
            seen_watch.add(key)
            deduped_watch.append(center)
        watch_centers[source_level] = sorted(
            [*watch_centers.get(source_level, []), *deduped_watch],
            key=lambda row: (
                int(row.get("start_seg_idx", -1)),
                int(row.get("end_seg_idx", -1)),
            ),
        )
        live_center_counts[source_level] = sum(
            str(center.get("scope_rule") or "")
            == (
                "rescan_from_scratch_inside_one_official_"
                "boundary_pending_parent"
            )
            for center in deduped_watch
        )
        level_centers[source_level] = sorted(
            formal_centers,
            key=lambda row: (
                int(row.get("start_seg_idx", -1)),
                int(row.get("end_seg_idx", -1)),
            ),
        )
    compact_levels = {
        level: {
            "schema_version": "same_level_sidepath_segments_v1",
            "symbol": str(symbol),
            "base_level": str(base_level),
            "level": level,
            "segment_count": len(rows),
            "segments": rows,
            "revision": _structural_revision(rows),
        }
        for level, rows in level_segments.items()
    }
    display_generated_at = generated_at.replace("T", " ")[:19]
    colors = {"L0": "red", "L1": "blue", "L2": "green", "L3": "orange", "L4": "purple"}
    mt5_segments_by_level = {
        level: _mt5_segment_payload(value["segments"], color=colors[level], generated_at=display_generated_at)
        for level, value in compact_levels.items()
    }
    mt5_centers_by_level = {
        level: _mt5_center_payload(
            level_centers[level],
            level=level,
            symbol=str(symbol),
            base_level=str(base_level),
            level_segments=level_segments[level],
            generated_at=display_generated_at,
        )
        for level in ("L0", "L1", "L2", "L3", "L4")
    }
    display_limits = {"L0": 500, "L1": 300, "L2": 100, "L3": 50, "L4": 20, "centers": 20}
    displayed_segments = {
        level: payload["segments"][-display_limits[level] :]
        for level, payload in mt5_segments_by_level.items()
    }
    displayed_centers = {
        level: payload["centers"][-display_limits["centers"] :]
        for level, payload in mt5_centers_by_level.items()
    }
    displayed_watch_centers = {
        level: list(watch_centers.get(level) or [])[-display_limits["centers"] :]
        for level in ("L0", "L1", "L2", "L3", "L4")
    }
    combined_core = {
        "schema_version": "mt5_sidepath_display_v1",
        "generated_at": display_generated_at.replace("-", "."),
        "symbol": str(symbol),
        "base_level": str(base_level),
        "limits": display_limits,
        "counts": {
            **{level: len(rows) for level, rows in displayed_segments.items()},
            **{f"{level}_centers": len(rows) for level, rows in displayed_centers.items()},
            **{
                f"{level}_watch_centers": len(rows)
                for level, rows in displayed_watch_centers.items()
            },
        },
        "segments": displayed_segments,
        "centers": displayed_centers,
        "watch_centers": displayed_watch_centers,
    }
    mt5_combined_display = {
        **combined_core,
        "revision": _display_revision(combined_core),
    }
    # Quality counts are derived from the normalized final units above, not
    # from the pre-normalization fallback audit.  Edge failures that were
    # quarantined as boundary_pending remain visible, but they must not block
    # a structurally valid delivery; only a severe *middle* anomaly is a
    # production blocker.
    unresolved_failure_count = sum(row["status"] == "fail" for row in anomalies)
    middle_failure_count = sum(row["status"] == "fail" and row["scope"] == "middle" for row in anomalies)
    middle_severe_failure_count = sum(
        row["status"] == "fail"
        and row["scope"] == "middle"
        and row["severity"] == "severe"
        for row in anomalies
    )
    middle_minor_failure_count = sum(
        row["status"] == "fail"
        and row["scope"] == "middle"
        and row["severity"] == "minor_endpoint_deviation"
        for row in anomalies
    )
    edge_failure_count = sum(row["status"] == "fail" and row["scope"] in {"head", "tail"} for row in anomalies)
    boundary_pending_count = sum(row["status"] == "pending" for row in anomalies)
    structural_validation_passed = all(
        bool(row["validation"].get("no_internal_residual"))
        and bool(row["validation"].get("boundary_pending_only_at_edges"))
        and bool(row["validation"].get("no_internal_pending_gap"))
        and bool(row["validation"].get("confirmed_plus_pending_exactly_covers_input"))
        and bool(row["validation"].get("no_even_confirmed_unit"))
        and bool(row["validation"].get("no_same_direction_adjacent_walk"))
        and bool(row["validation"].get("l1_projection_sequence_valid"))
        and bool(row["validation"].get("projected_count_matches_final_walks"))
        and bool(row["validation"].get("projected_direction_matches_source_walk"))
        and bool(row["validation"].get("only_edge_nonprojectable_walks"))
        for row in level_runs
    )
    severe_anomaly_count = int(middle_severe_failure_count + (0 if structural_validation_passed else 1))
    # Confirmed boundary insufficiency and a one-segment endpoint displacement
    # are visible audit states accepted by the sidepath rules.  They must not
    # downgrade an otherwise structurally valid production result.
    delivery_status = "ok" if severe_anomaly_count == 0 else "degraded"
    manifest_core = {
        "schema_version": "same_level_l0_to_l4_sidepath_manifest_v1",
        "symbol": str(symbol),
        "base_level": str(base_level),
        "supported_levels": ["L0", "L1", "L2", "L3", "L4"],
        "algorithm_revision": algorithm_revision,
        "highest_materialized_level": report.get("highest_materialized_level"),
        "level_runs": level_runs,
        "level_revisions": {level: value["revision"] for level, value in compact_levels.items()},
        "center_level_revisions": {
            level: _revision(level_centers[level])
            for level in ("L0", "L1", "L2", "L3", "L4")
        },
        "watch_center_level_revisions": {
            level: _revision(watch_centers[level])
            for level in ("L0", "L1", "L2", "L3", "L4")
        },
        "mt5_level_revisions": {level: value["revision"] for level, value in mt5_segments_by_level.items()},
        "center_scope_rules": {
            "L0": "rescan_from_scratch_inside_one_final_L1_segment",
            "L1": "rescan_from_scratch_inside_one_final_L2_segment",
            "L2": "rescan_from_scratch_inside_one_final_L3_segment",
            "L3": "rescan_from_scratch_inside_one_final_L4_segment",
            "L4": "unsupported_without_L5",
        },
        "center_scope_status": {
            child_level: (
                "strict_parent_scoped"
                if (level_segments[parent_level] or watch_level_segments[parent_level])
                else f"no_final_{parent_level}_parent"
            )
            for child_level, parent_level in STRICT_CENTER_PARENT_LEVELS
        } | {"L4": "unsupported_without_L5"},
        "live_center_scope_rules": {
            child_level: (
                "watch_only_rescan_inside_current_official_"
                "boundary_pending_parent"
            )
            for child_level, _parent_level in STRICT_CENTER_PARENT_LEVELS
        } | {"L4": "unsupported_without_L5"},
        "live_center_scope_status": {
            child_level: (
                "official_boundary_pending_tail_scoped"
                if live_center_counts.get(child_level)
                else "no_live_tail_center"
            )
            for child_level, _parent_level in STRICT_CENTER_PARENT_LEVELS
        } | {"L4": "unsupported_without_L5"},
        "center_lifecycle_counts": {
            level: {
                state: sum(
                    center.get("lifecycle_state") == state
                    for center in level_centers[level]
                )
                for state in CENTER_LIFECYCLE_STATES
            }
            for level in ("L0", "L1", "L2", "L3")
        },
        "watch_center_counts": {
            level: len(watch_centers[level])
            for level in ("L0", "L1", "L2", "L3", "L4")
        },
        "status": delivery_status,
        "quality_gate": {
            # The sidepath owns its rule semantics.  Main-flow output is not a
            # correctness oracle and must never be used to accept/reject it.
            "business_baseline": "sidepath_accepted_rules",
            "structural_validation_passed": bool(structural_validation_passed),
            "unresolved_failure_count": int(unresolved_failure_count),
            "sidepath_production_ready": severe_anomaly_count == 0,
            "strict_zero_audit_failure": unresolved_failure_count == 0,
            "middle_failure_count": int(middle_failure_count),
            "middle_severe_failure_count": int(middle_severe_failure_count),
            "middle_minor_failure_count": int(middle_minor_failure_count),
            "edge_failure_count": int(edge_failure_count),
            "boundary_pending_count": int(boundary_pending_count),
            "severe_anomaly_count": severe_anomaly_count,
            "sidepath_core_stable": severe_anomaly_count == 0,
            "main_flow_result_comparison_used_as_gate": False,
        },
    }
    # ``level_runs.timings_ms`` remain in the published manifest for display
    # and profiling, but are deliberately excluded from its official
    # structure revision.  Runtime elapsed values must not invalidate a
    # causal replay cache or make cold/hybrid runs disagree.
    manifest = {**manifest_core, "revision": _manifest_revision(manifest_core)}
    generation_core = {
        "schema_version": "sidepath_mt5_generation_v1",
        "symbol": str(symbol),
        "base_level": str(base_level),
        "manifest_revision": manifest["revision"],
        "segment_level_revisions": {
            level: value["revision"] for level, value in mt5_segments_by_level.items()
        },
        "center_level_revisions": {
            level: value["revision"] for level, value in mt5_centers_by_level.items()
        },
        "combined_display_revision": mt5_combined_display["revision"],
    }
    mt5_generation = {**generation_core, "revision": _revision(generation_core)}
    # ``classifier_segments`` is an incremental seam diagnostic retained in
    # private state for the next append.  It is not part of the public bundle;
    # the published report already contains the canonical stitched segments
    # and the complete read-only after-audit above.
    public_report = _strip_internal_state_provenance(report)
    public_levels: list[dict[str, Any]] = []
    for raw_entry in report.get("levels") or []:
        entry = dict(raw_entry)
        payload = dict(entry.get("payload") or {})
        payload.pop("classifier_segments", None)
        entry["payload"] = payload
        public_levels.append(entry)
    public_report["levels"] = public_levels
    return {
        "schema_version": "same_level_l0_to_l4_sidepath_bundle_v1",
        "generated_at": generated_at,
        "symbol": str(symbol),
        "base_level": str(base_level),
        "status": delivery_status,
        "manifest": manifest,
        "levels": compact_levels,
        "watch_segments_by_level": {
            level: list(rows) for level, rows in watch_level_segments.items()
        },
        "centers_by_level": level_centers,
        "watch_centers_by_level": watch_centers,
        "mt5_segments_by_level": mt5_segments_by_level,
        "mt5_centers_by_level": mt5_centers_by_level,
        "mt5_combined_display": mt5_combined_display,
        "mt5_generation": mt5_generation,
        "provenance": provenance,
        "anomalies": anomalies,
        "analysis_report": public_report,
    }


def build_authoritative_l0_to_l4_outcome(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "1M",
    previous_state: Mapping[str, Any] | None = None,
    force_full: bool = False,
    builder=None,
) -> dict[str, Any]:
    """Shared authoritative entry used by production and batch adapters.

    The recursive module owns dependency closure and state.  This function
    turns that report into the complete current in-memory bundle consumed by
    signal/online/MT5 code while preserving the original full API.
    """
    algorithm_revision = sidepath_algorithm_revision()
    outcome = classify_same_level_authoritative(
        l0_segments,
        symbol=symbol,
        base_level=base_level,
        previous_state=previous_state,
        algorithm_revision=algorithm_revision,
        force_full=force_full,
    )
    bundle_builder = builder or build_l0_to_l4_delivery
    try:
        bundle = bundle_builder(
            l0_segments,
            symbol=symbol,
            base_level=base_level,
            report=outcome["report"],
        )
    except TypeError as exc:
        # Keep compatibility with narrow test/embedding builders that expose
        # the historical full API but not the optional report keyword.
        if "report" not in str(exc):
            raise
        bundle = bundle_builder(l0_segments, symbol=symbol, base_level=base_level)
    manifest = dict(bundle.get("manifest") or {})
    manifest["diagnostics"] = {
        "allowed_metadata_differences": ["source_final_unit_label"],
        "level_update_modes": [
            {
                "level": str(row.get("level") or ""),
                "mode": str(row.get("mode") or ""),
                "reason": str(row.get("reason") or ""),
            }
            for row in (outcome.get("diagnostics") or {}).get("levels") or []
            if isinstance(row, Mapping)
        ],
    }
    bundle["manifest"] = manifest
    bundle["authoritative_outcome"] = {
        "update_mode": outcome["update_mode"],
        "requires_full_audit": bool(outcome["requires_full_audit"]),
        "diagnostics": dict(outcome.get("diagnostics") or {}),
    }
    return {
        **outcome,
        "bundle": bundle,
        "algorithm_revision": algorithm_revision,
    }


def _atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def write_l0_to_l4_delivery(
    bundle: Mapping[str, Any],
    *,
    output_dir: Path,
    stub: str,
    write_full: bool = True,
) -> dict[str, str]:
    """Atomically write additive side-path files; never overwrite main outputs."""
    output_dir = Path(output_dir)
    paths: dict[str, Path] = {}
    for level in ("L0", "L1", "L2", "L3", "L4"):
        paths[level] = output_dir / f"{stub}_{level}_sidepath.json"
        _atomic_write_json(paths[level], bundle["levels"][level])
        center_key = f"{level}_centers"
        paths[center_key] = output_dir / f"{stub}_{level}_centers_sidepath.json"
        centers = bundle["centers_by_level"].get(level) or []
        _atomic_write_json(
            paths[center_key],
            {
                "schema_version": "same_level_sidepath_centers_v1",
                "symbol": bundle.get("symbol"),
                "base_level": bundle.get("base_level"),
                "level": level,
                "center_count": len(centers),
                "centers": centers,
                "revision": _revision(centers),
            },
        )
        # The sidepath publication profile is intentionally flat and plain:
        # one level payload plus one center payload per L0-L4 level.  Keep
        # the richer local ``*_sidepath.json`` files above for audit/recovery,
        # but never make their historical ``*_sidepath_mt5`` names a second
        # MT5 authority.
        mt5_key = f"{level}_mt5"
        paths[mt5_key] = output_dir / f"{stub}_{level}.json"
        _atomic_write_json(paths[mt5_key], bundle["mt5_segments_by_level"][level])
        mt5_center_key = f"{level}_centers_mt5"
        paths[mt5_center_key] = output_dir / f"{stub}_{level}_centers.json"
        _atomic_write_json(paths[mt5_center_key], bundle["mt5_centers_by_level"][level])
    paths["manifest"] = output_dir / f"{stub}_L0_to_L4_sidepath_manifest.json"
    paths["provenance"] = output_dir / f"{stub}_L0_to_L4_sidepath_provenance.json"
    paths["anomalies"] = output_dir / f"{stub}_L0_to_L4_sidepath_anomalies.json"
    if write_full:
        paths["full"] = output_dir / f"{stub}_L0_to_L4_sidepath_full.json"
    paths["mt5_display"] = output_dir / f"{stub}_mt5_display.json"
    paths["mt5_generation"] = output_dir / f"{stub}_generation.json"
    _atomic_write_json(paths["manifest"], bundle["manifest"])
    _atomic_write_json(paths["provenance"], {"schema_version": "same_level_sidepath_provenance_v1", "rows": bundle["provenance"]})
    _atomic_write_json(paths["anomalies"], {"schema_version": "same_level_sidepath_anomalies_v1", "rows": bundle["anomalies"]})
    if write_full:
        _atomic_write_json(paths["full"], bundle)
    _atomic_write_json(paths["mt5_display"], bundle["mt5_combined_display"])
    # Generation marker is the commit record and must always be written last.
    _atomic_write_json(paths["mt5_generation"], bundle["mt5_generation"])
    return {key: str(path) for key, path in paths.items()}


__all__ = [
    "build_l0_to_l4_delivery",
    "build_authoritative_l0_to_l4_outcome",
    "sidepath_algorithm_revision",
    "audit_lifecycle_metadata",
    "write_l0_to_l4_delivery",
]
