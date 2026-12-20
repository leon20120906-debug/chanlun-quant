"""Stable side-path delivery bundle for recursive L0→L4 analysis."""

from __future__ import annotations

from copy import deepcopy

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from .same_level_recursive import (
    ANALYSIS_CHAIN,
    MT5_L2_CENTER_LEVELS,
    MT5_L2_SEGMENT_LEVELS,
    _OBSERVATION_INTERNAL_SOURCE_TOKEN,
    _STATE_EPHEMERAL_BINDING_KEYS,
    _allow_internal_observation_source,
    _reject_external_observation_marker,
    _revision as _state_revision,
    canonicalize_root_l0_segments,
    classify_l0_to_l4,
    classify_same_level_authoritative,
    output_scope_max_level,
    _strip_internal_state_provenance,
)
from .v26_tail_scope import geometry as _tail_scope_geometry
from .v26_tail_scope import (
    make_rule_change_rebaseline_plan,
    make_tail_scope_plan,
    rule_change_rebaseline_enabled,
    use_tail_scope,
)
from .final_walk_audit import (
    audit_final_same_level_walks, classify_final_walk_issue_severity,
    use_independent_audit_replay_cache,
)
from .l0_movement_classifier import (
    classify_l0_internal_center_shapes,
    rescan_l0_centers_within_preliminary_trends,
)
from .frozen_pending_incremental import (
    PENDING_ONLY_POLICY,
    configured_pending_only_enabled,
    migrate_successful_bundle_state,
    pending_only_enabled,
)
from .pending_segment_preview import (
    pending_segment_preview,
    mt5_segment_display_revision_core,
)
from .classifier_candidate_graph_cache import (
    use_classifier_candidate_graph_cache,
)
from .full_analysis_runtime import full_analysis_runtime, use_full_analysis_runtime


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


def _sidepath_rule_digest(*, output_scope: str | None = None):
    """Return the source/rule digest before runtime processing policy is added."""
    pipeline_root = Path(__file__).resolve().parent
    package_root = pipeline_root.parent
    paths = [
        path
        for path in pipeline_root.rglob("*.py")
        if "__pycache__" not in path.parts and "tests" not in path.parts
    ]
    # V54's production selector consumes this deterministic diagnostic to
    # choose local repair scopes. Its source therefore belongs to the rule
    # fingerprint just like the classifier and selection gates.
    paths.extend((package_root / "diagnostics").rglob("*.py"))
    paths.append(package_root / "production_api.py")
    from .._release import R4F_ENABLED
    if R4F_ENABLED:
        paths.extend((package_root / "_release.py", package_root / "__init__.py"))
    digest = hashlib.sha256()
    for path in sorted(set(paths), key=lambda item: item.relative_to(package_root).as_posix()):
        relative = path.relative_to(package_root).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(path.read_bytes())
    from .l0_whole_priority import rule_configuration
    digest.update(json.dumps(rule_configuration(), sort_keys=True, separators=(",", ":")).encode("utf-8"))
    if output_scope is not None:
        digest.update(_canonical_json({
            "output_scope": output_scope,
            "projection_target": output_scope_max_level(output_scope),
            "mt5_segment_levels": MT5_L2_SEGMENT_LEVELS,
            "mt5_center_levels": MT5_L2_CENTER_LEVELS,
        }).encode("utf-8"))
    return digest


def sidepath_rule_revision(*, output_scope: str | None = None) -> str:
    """Hash rule source and output scope, without the pending window policy."""
    return "sha256:" + _sidepath_rule_digest(output_scope=output_scope).hexdigest()


def sidepath_algorithm_revision(*, output_scope: str | None = None) -> str:
    """Hash rule source plus configured production processing policy."""
    digest = _sidepath_rule_digest(output_scope=output_scope)
    if configured_pending_only_enabled():
        try:
            l2_window_count = int(
                os.environ.get("CHAN_PENDING_WINDOW_L2_COUNT") or "2"
            )
        except ValueError:
            l2_window_count = -1
        processing_policy = {
            "incremental_scope": "pending_only",
            "processing_policy": PENDING_ONLY_POLICY,
            "common_window_source": "most_recent_l2_segments",
            "l2_segment_count": l2_window_count,
            "structural_warmup_days": 0,
        }
        digest.update(
            json.dumps(
                processing_policy,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        )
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


_COORDINATE_UNIT_FIELDS = (
    "final_unit_id",
    "final_unit_label",
    "unit_type",
    "direction",
    "segment_indices",
    "boundary_pending_side",
    "is_sure",
)


def _compact_coordinate_units(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    for raw in payload.get("final_units") or []:
        if not isinstance(raw, Mapping):
            continue
        unit = {key: raw.get(key) for key in _COORDINATE_UNIT_FIELDS if key in raw}
        unit["segment_indices"] = [int(value) for value in raw.get("segment_indices") or []]
        unit_type = str(raw.get("unit_type") or "")
        unit["confirmation_status"] = (
            "confirmed" if unit_type == "walk" else "pending"
            if unit_type == "boundary_pending" else "non_formal"
        )
        units.append(unit)
    return units


def _single_chain_formal_payload(
    payload: Mapping[str, Any],
    *,
    level: str,
    source_index_map: Mapping[int, int],
) -> dict[str, Any]:
    """Project authoritative units into formal coordinates without solving again."""

    source_indices = sorted(int(value) for value in source_index_map)
    if source_indices and source_indices != list(
        range(source_indices[0], source_indices[-1] + 1)
    ):
        raise RuntimeError(f"single_chain_formal_source_internal_gap:{level}")
    source_min = min(source_indices, default=None)
    source_max = max(source_indices, default=None)
    projected_units: list[dict[str, Any]] = []
    for raw_unit in payload.get("final_units") or []:
        if not isinstance(raw_unit, Mapping):
            raise RuntimeError(f"single_chain_invalid_authoritative_unit:{level}")
        try:
            unit_indices = [
                int(value) for value in raw_unit.get("segment_indices") or []
            ]
        except (TypeError, ValueError) as exc:
            raise RuntimeError(
                f"single_chain_invalid_authoritative_unit_indices:{level}"
            ) from exc
        if not unit_indices or unit_indices != list(
            range(unit_indices[0], unit_indices[-1] + 1)
        ):
            raise RuntimeError(
                f"single_chain_noncontiguous_authoritative_unit:{level}"
            )
        missing = [value for value in unit_indices if value not in source_index_map]
        unit_type = str(raw_unit.get("unit_type") or "")
        if missing and unit_type == "walk":
            raise RuntimeError(
                f"single_chain_formal_walk_source_missing:{level}:"
                f"{raw_unit.get('final_unit_id')}"
            )
        if missing and source_min is not None and source_max is not None and any(
            source_min <= value <= source_max for value in missing
        ):
            raise RuntimeError(
                f"single_chain_nonformal_internal_unit_gap:{level}:"
                f"{raw_unit.get('final_unit_id')}"
            )
        retained = [value for value in unit_indices if value in source_index_map]
        if not retained:
            # A residual/pending unit wholly outside the formal edge is a
            # diagnostic view only.  It remains present in the WATCH context.
            continue
        mapped = [int(source_index_map[value]) for value in retained]
        if mapped != list(range(mapped[0], mapped[-1] + 1)):
            raise RuntimeError(
                f"single_chain_projected_unit_internal_gap:{level}:"
                f"{raw_unit.get('final_unit_id')}"
            )
        unit = dict(raw_unit)
        unit["segment_indices"] = mapped
        projected_units.append(unit)

    classified = [
        int(value)
        for unit in projected_units
        for value in unit.get("segment_indices") or []
    ]
    expected = list(range(1, len(source_indices) + 1))
    if classified != expected:
        raise RuntimeError(f"single_chain_formal_unit_coverage_mismatch:{level}")
    projected = dict(payload)
    projected["final_units"] = projected_units
    return projected


def _single_chain_formal_segments(
    rows: Sequence[Mapping[str, Any]],
    *,
    level: str,
    source_index_map: Mapping[int, int],
) -> tuple[list[dict[str, Any]], dict[int, int]]:
    """Remap one report projection to its deterministic publication coordinates."""

    projected: list[dict[str, Any]] = []
    output_index_map: dict[int, int] = {}
    for position, raw in enumerate(rows, start=1):
        if raw.get("is_sure") is False:
            raise RuntimeError(f"single_chain_formal_output_is_unconfirmed:{level}")
        try:
            original_idx = int(raw.get("idx"))
            declared_sources = [
                int(value)
                for value in raw.get("source_level_local_indices") or []
            ]
        except (TypeError, ValueError) as exc:
            raise RuntimeError(
                f"single_chain_invalid_formal_output_identity:{level}"
            ) from exc
        if original_idx in output_index_map:
            raise RuntimeError(f"single_chain_duplicate_formal_output_idx:{level}")
        missing_sources = [
            value for value in declared_sources if value not in source_index_map
        ]
        if missing_sources:
            raise RuntimeError(
                f"single_chain_formal_walk_source_missing:{level}:"
                f"{raw.get('source_final_unit_id')}"
            )
        mapped_sources = [int(source_index_map[value]) for value in declared_sources]
        if not mapped_sources or mapped_sources != list(
            range(mapped_sources[0], mapped_sources[-1] + 1)
        ):
            raise RuntimeError(
                f"single_chain_formal_output_source_gap:{level}:"
                f"{raw.get('source_final_unit_id')}"
            )
        row = _compact_segment(raw)
        row["idx"] = position
        row["name"] = f"seg{position}"
        row["source_level_local_indices"] = mapped_sources
        row["segment_count"] = len(mapped_sources)
        projected.append(row)
        output_index_map[original_idx] = position
    return projected, output_index_map


def _coordinate_source_identity_revision(rows: Sequence[Mapping[str, Any]]) -> str:
    identity_fields = (
        "idx", "name", "t1", "p1", "t2", "p2", "is_sure",
        "source_level", "source_level_local_indices",
        "source_root_l0_segment_indices",
    )
    identity = [
        {key: row.get(key) for key in identity_fields if key in row}
        for row in rows
    ]
    return _revision(identity)


def _coordinate_lane_context(
    segments_by_level: Mapping[str, Sequence[Mapping[str, Any]]],
    payload_by_level: Mapping[str, Mapping[str, Any]],
    *,
    source: str,
    terminal_level: str = "L4",
) -> dict[str, Any]:
    levels: dict[str, Any] = {}
    for level in ("L0", "L1", "L2", "L3", "L4"):
        rows = list(segments_by_level.get(level) or [])
        payload = payload_by_level.get(level)
        if isinstance(payload, Mapping):
            execution_status = "executed"
        elif level == terminal_level:
            execution_status = "terminal_output"
        elif not rows:
            execution_status = "not_executed_no_input"
        else:
            execution_status = "evidence_unavailable"
        final_units = _compact_coordinate_units(payload or {})
        classified_indices = [
            int(value)
            for unit in final_units
            for value in unit.get("segment_indices") or []
        ]
        classified_index_set = set(classified_indices)
        rows_by_idx = {int(row.get("idx", -1)): row for row in rows}
        classified_rows = [
            rows_by_idx[idx] for idx in classified_indices if idx in rows_by_idx
        ]
        unclassified_indices = [
            int(row.get("idx", -1)) for row in rows
            if int(row.get("idx", -1)) not in classified_index_set
        ]
        unclassified_rows = [
            rows_by_idx[idx] for idx in unclassified_indices if idx in rows_by_idx
        ]
        levels[level] = {
            "source": source,
            "execution_status": execution_status,
            "segment_count": len(rows),
            "segment_revision": _revision(rows),
            "source_identity_revision": _coordinate_source_identity_revision(rows),
            "classified_segment_indices": classified_indices,
            "classified_segment_revision": _revision(classified_rows),
            "classified_source_identity_revision": (
                _coordinate_source_identity_revision(classified_rows)
            ),
            "unclassified_segment_indices": unclassified_indices,
            "unclassified_segment_revision": _revision(unclassified_rows),
            "unclassified_source_identity_revision": (
                _coordinate_source_identity_revision(unclassified_rows)
            ),
            "final_units": final_units,
        }
    return {"levels": levels}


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


def _mt5_segment_payload(
    rows: Sequence[Mapping[str, Any]], *, color: str, generated_at: str,
    preview_segments: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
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
    payload = {
        "combined_date": generated_at,
        "segment_count": len(segments),
        "preview_segment_count": len(preview_segments),
        "segments": segments,
        "preview_segments": [dict(row) for row in preview_segments],
    }
    return {"revision": _revision(mt5_segment_display_revision_core(payload)), **payload}


def _root_l0_pending_preview(
    *,
    formal_rows: Sequence[Mapping[str, Any]],
    watch_rows: Sequence[Mapping[str, Any]],
    color: str,
) -> list[dict[str, Any]]:
    """Project only the connected, explicitly unconfirmed root suffix for display."""
    rows = list(watch_rows)
    if not formal_rows or not rows or rows[-1].get("is_sure") is not False:
        return []
    suffix_start = len(rows) - 1
    while suffix_start > 0 and rows[suffix_start - 1].get("is_sure") is False:
        suffix_start -= 1
    if suffix_start == 0 or rows[suffix_start - 1].get("is_sure") is not True:
        return []
    def preview_time(value: Any) -> str:
        return _mt5_time(value).replace("T", " ")

    anchor = formal_rows[-1]
    previous = rows[suffix_start - 1]
    if (
        preview_time(anchor.get("t2")) != preview_time(previous.get("t2"))
        or abs(float(anchor["p2"]) - float(previous["p2"])) > 1e-8
    ):
        return []
    preview: list[dict[str, Any]] = []
    for row in rows[suffix_start:]:
        start_time = preview_time(row.get("t1"))
        end_time = preview_time(row.get("t2"))
        start_price = round(float(row["p1"]), 8)
        end_price = round(float(row["p2"]), 8)
        if (
            preview_time(previous.get("t2")) != start_time
            or abs(float(previous["p2"]) - start_price) > 1e-8
            or not start_time
            or not end_time
            or start_time >= end_time
            or start_price == end_price
        ):
            return []
        source_idx = int(row["idx"])
        preview.append({
            "name": f"pending_L0_{source_idx}",
            "t1": start_time,
            "p1": start_price,
            "t2": end_time,
            "p2": end_price,
            "color": color,
            "is_sure": False,
            "display_only": True,
            "line_style": "dash",
            "direction": "up" if end_price > start_price else "down",
            "source_level": "L0",
            "source_lane": "watch",
            "source_start_segment_idx": source_idx,
            "endpoint_basis": "canonical_root_l0_unconfirmed_suffix",
        })
        previous = row
    return preview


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
    preview_centers: Sequence[Mapping[str, Any]],
    level: str,
    symbol: str,
    base_level: str,
    level_segments: Sequence[Mapping[str, Any]],
    watch_level_segments: Sequence[Mapping[str, Any]],
    generated_at: str,
) -> dict[str, Any]:
    formal_by_idx = {int(row.get("idx", -1)): row for row in level_segments}
    watch_by_idx = {int(row.get("idx", -1)): row for row in watch_level_segments}

    def display_row(
        raw: Mapping[str, Any],
        *,
        pos: int,
        name_prefix: str,
        coordinate_map: Mapping[int, Mapping[str, Any]],
        preview: bool,
    ) -> dict[str, Any]:
        center = dict(raw)
        start_idx, end_idx = int(center["start_seg_idx"]), int(center["end_seg_idx"])
        start_segment = coordinate_map.get(start_idx, {})
        end_segment = coordinate_map.get(end_idx, {})
        row = {
            "name": f"{level}{name_prefix}_{pos}",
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
            "is_sure": False if preview else bool(center.get("is_sure", True)),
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
        if preview:
            row.update(
                {
                    "watch_only": True,
                    "watch_reason": str(center.get("watch_reason") or ""),
                    "coordinate_lane": str(center.get("coordinate_lane") or "watch"),
                }
            )
        return row

    rows = [
        display_row(
            raw,
            pos=pos,
            name_prefix="C",
            coordinate_map=formal_by_idx,
            preview=False,
        )
        for pos, raw in enumerate(centers, start=1)
    ]
    preview_rows: list[dict[str, Any]] = []
    for raw in preview_centers:
        if not _drawable_watch_center(raw):
            continue
        coordinate_lane = str(raw.get("coordinate_lane") or "watch")
        coordinate_map = formal_by_idx if coordinate_lane == "formal" else watch_by_idx
        preview_rows.append(
            display_row(
                raw,
                pos=len(preview_rows) + 1,
                name_prefix="PC",
                coordinate_map=coordinate_map,
                preview=True,
            )
        )
    revision_core = {"centers": rows, "preview_centers": preview_rows}
    return {
        "schema_version": "mt5_centers_v1",
        "revision": _revision(revision_core),
        "generated_at": generated_at.replace("-", "."),
        "symbol": symbol,
        "base_level": base_level,
        "level": level,
        "center_count": len(rows),
        "preview_center_count": len(preview_rows),
        "centers": rows,
        "preview_centers": preview_rows,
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


def _drawable_watch_center(center: Mapping[str, Any]) -> bool:
    """Return true only for a real three-or-more-member watch center."""
    if not bool(center.get("watch_only")) or _explicit_sure(center) is not False:
        return False
    indices = [value for value in center.get("segment_indices") or [] if value is not None]
    try:
        segment_count = int(center.get("segment_count") or len(indices))
    except (TypeError, ValueError):
        segment_count = len(indices)
    return len(indices) >= 3 and segment_count >= 3


def _watch_center(
    center: Mapping[str, Any],
    *,
    reason: str,
    coordinate_lane: str = "watch",
) -> dict[str, Any]:
    """Mark a rejected candidate as a display/watch-only probe in one lane."""
    row = dict(center)
    row["watch_only"] = True
    row["watch_reason"] = str(row.get("watch_reason") or reason)
    row["is_sure"] = False
    row["coordinate_lane"] = str(coordinate_lane)
    return row


def _formal_rejected_watch_center(
    center: Mapping[str, Any],
    *,
    parent_segments: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Bind a downgraded formal candidate to its actual formal parent source."""
    row = dict(center)
    parent_idx = int(row.get("parent_segment_idx") or -1)
    parent = next(
        (
            value for value in parent_segments
            if int(value.get("idx", -1)) == parent_idx
        ),
        None,
    )
    if parent is not None:
        row["parent_source_level_local_indices"] = [
            int(value)
            for value in parent.get("source_level_local_indices") or []
        ]
        row["parent_source_root_l0_segment_indices"] = [
            int(value)
            for value in parent.get("source_root_l0_segment_indices") or []
        ]
    return _watch_center(
        row,
        reason="formal_center_requires_three_confirmed_children",
        coordinate_lane="formal",
    )


def _center_lifecycle_metadata(
    *,
    center: Mapping[str, Any],
    parent: Mapping[str, Any],
    source_segments: Sequence[Mapping[str, Any]],
    parent_is_global_last: bool,
    parent_is_confirmed: bool | None = None,
) -> dict[str, Any]:
    """Classify a center without prematurely finalizing the mutable tail.

    Shared with the contract validator.  Formal centers must pass the formal
    child coordinate stream, not the watch stream.
    """
    from .same_level_sidepath_contracts import derive_center_lifecycle_metadata

    return derive_center_lifecycle_metadata(
        center=center,
        parent=parent,
        source_segments=source_segments,
        parent_is_global_last=parent_is_global_last,
        parent_is_confirmed=parent_is_confirmed,
    )


def _parent_role_center(
    center: Mapping[str, Any], *, direction: str, last_child_idx: int
) -> dict[str, Any]:
    """Keep box bounds on the selected core and its extension members."""
    member_end = int(center["end_seg_idx"])
    return {
        **center,
        "local_center_id": center["center_id"],
        "core_start_seg_idx": center["core_segment_indices"][0],
        "core_end_seg_idx": center["core_segment_indices"][-1],
        "extension_segment_indices": list(center["extension_global_indices"]),
        "range_low": center["dd"],
        "range_high": center["gg"],
        "parent_direction": direction,
        "leave_seg_idx": member_end + 1 if member_end < last_child_idx else None,
    }


def _rescan_centers_within_final_parent_segments(
    *,
    source_level: str,
    parent_level: str,
    source_segments: Sequence[Mapping[str, Any]],
    parent_segments: Sequence[Mapping[str, Any]],
    parent_level_payload: Mapping[str, Any] | None = None,
    source_level_payload: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Rebuild centers inside immutable final parent-segment boundaries.

    Recursive classification needs preliminary centers before the next level
    exists.  Those preliminary centers are not authoritative for delivery:
    once final parent segments exist, every published child-level center is
    rescanned from scratch inside exactly one parent segment.  The containing
    parent segment's explicit ``is_sure`` value is authoritative for this
    child center.  ``parent_level_payload`` remains an API-compatibility input;
    its final units describe whether those parent segments form the next level
    and must not downgrade an already confirmed direct parent.
    """
    from .l0_whole_priority import is_uniform_whole_priority, same_level_geometry_rows
    uniform_rules = is_uniform_whole_priority(source_level_payload or {})
    source_endpoint_policy = str(
        ((source_level_payload or {}).get("rules") or {}).get("endpoint_policy")
        or "legacy_compatible"
    )
    if uniform_rules:
        source_segments = same_level_geometry_rows(
            source_segments,
            base_level=source_level,
            endpoint_policy=source_endpoint_policy,
        )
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
    from .l0_whole_priority import selected_l0_ruleset
    rescanned = rescan_l0_centers_within_preliminary_trends(
        source_segments,
        parent_rows,
        paired_extension_members=bool(
            str(source_level).upper() == "L1"
            and selected_l0_ruleset() == "ver9"
        ),
        allow_failed_breakout_return=bool(
            source_endpoint_policy == "legacy_compatible"
            and selected_l0_ruleset() == "ver9"
        ),
    )
    if uniform_rules:
        from .final_walk_audit import _v2_complete_walk_centers, _v2_centers_from_selected_roles
        from .._release import R4F_RULE
        use_r4f_roles = (source_level_payload or {}).get("rule_version") == R4F_RULE
        chosen = {u["final_unit_id"]: u for u in (source_level_payload or {}).get("final_units", [])
                  if u["unit_type"] == "walk"} if use_r4f_roles else {}
        source_by_idx = {int(row["idx"]): dict(row) for row in source_segments}
        selected_centers = []
        for parent in parent_rows:
            parent_idx = int(parent["normalized_trend_id"])
            indices = list(range(int(parent["start_seg_idx"]), int(parent["end_seg_idx"]) + 1))
            child_rows = [source_by_idx[index] for index in indices]
            if use_r4f_roles:
                selected = chosen[parent_by_idx[parent_idx]["source_final_unit_id"]]
                if selected["segment_indices"] != indices:
                    raise ValueError("r4f_parent_source_mismatch")
                parsed = _v2_centers_from_selected_roles(
                    {"final_unit_id": parent_idx}, indices=indices, rows=child_rows,
                    role_payload=selected["l0_whole_priority_role_facts"],
                )
            else:
                parsed = _v2_complete_walk_centers(
                    {"final_unit_id": parent_idx}, indices=indices, rows=child_rows,
                    policy="ver9", preserve_non_extreme_front_members=(
                        source_endpoint_policy == "legacy_compatible"
                    ),
                )
            if parsed is None:
                raise ValueError(f"Invalid formal {source_level} role parse inside {parent_level}.{parent_idx}")
            for center in parsed[0]:
                selected = _parent_role_center(
                    center, direction=parent["direction"], last_child_idx=indices[-1]
                )
                selected["center_id"] = len(selected_centers)
                selected_centers.append(selected)
        rescanned = {**dict(rescanned), "centers": selected_centers}
    elif str(source_level).upper() == "L1" and selected_l0_ruleset() == "ver9":
        from .l1_role_reinterpretation import select_l1_complete_walk_roles

        source_by_idx = {
            int(row["idx"]): dict(row)
            for row in source_segments
            if row.get("idx") is not None
        }
        preferred_by_parent: dict[int, list[dict[str, Any]]] = {}
        for center in classify_l0_internal_center_shapes(rescanned).get("centers") or []:
            preferred_by_parent.setdefault(
                int(center.get("parent_trend_id", -1)), []
            ).append(dict(center))
        selected_centers: list[dict[str, Any]] = []
        for parent in parent_rows:
            parent_idx = int(parent["normalized_trend_id"])
            child_rows = [
                source_by_idx[index]
                for index in range(
                    int(parent["start_seg_idx"]), int(parent["end_seg_idx"]) + 1
                )
                if index in source_by_idx
            ]
            if not child_rows:
                continue
            role_facts = select_l1_complete_walk_roles(
                child_rows,
                preferred_centers=preferred_by_parent.get(parent_idx, []),
                confirmation_rows=source_segments,
            )
            if not role_facts["valid"]:
                continue
            for center in role_facts["centers"]:
                selected = dict(center)
                selected["parent_trend_id"] = parent_idx
                selected["local_center_id"] = int(
                    selected.get("center_id", len(selected_centers))
                )
                selected_centers.append(selected)
        for center_id, center in enumerate(selected_centers):
            center["center_id"] = int(center_id)
        rescanned = {**dict(rescanned), "centers": selected_centers}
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
                parent_is_confirmed=_explicit_sure(parent),
            )
        )
        centers.append(center)
    centers.sort(key=lambda row: (int(row.get("start_seg_idx", -1)), int(row.get("end_seg_idx", -1))))
    return centers


def _open_l1_centers_in_pending_l2(
    *, indices: list[int], source_by_idx: Mapping[int, dict[str, Any]],
    parent_idx: int, direction: str,
) -> list[dict[str, Any]]:
    """Read only the current L2 owner's confirmed L1 prefix, including its last swing."""
    from .final_walk_audit import _v2_centers_from_selected_roles
    from .provisional_extreme_observation import _legal_roles

    rows = [source_by_idx[idx] for idx in indices]
    if rows[0].get("direction") != direction:
        return []
    roles, failures = _legal_roles(rows, open_roles=True)
    if failures:
        return []
    parsed = _v2_centers_from_selected_roles(
        {"final_unit_id": parent_idx}, indices=indices, rows=rows, role_payload=roles,
    )
    if parsed is None:
        return []
    return [
        {
            **_parent_role_center(center, direction=direction, last_child_idx=indices[-1]),
            "watch_only": True,
            "watch_reason": "confirmed_l1_members_inside_forming_l2",
        }
        for center in parsed[0]
    ]


def _pending_centers_from_selected_roles(
    *,
    unit: Mapping[str, Any],
    child_indices: list[int],
    source_by_idx: Mapping[int, dict[str, Any]],
    parent_idx: int,
    direction: str,
    observe_open_l2: bool = False,
) -> list[dict[str, Any]]:
    """Project selected center members within this single pending parent."""
    from .final_walk_audit import _v2_complete_walk_centers
    from .l0_third_bsp import L0ThirdBspContext

    if len(child_indices) < (4 if observe_open_l2 else 5) or any(
        _explicit_sure(source_by_idx[idx]) is not True for idx in child_indices
    ):
        return []

    formed = {}
    if unit.get("forming_kind") == "formed_live":
        formed = unit.get("formed_live_structure_evidence") or {}
        formed_range = list(formed.get("range") or [])
        if (
            formed.get("hard_structure_gate") != "pass"
            or len(formed_range) != 2
            or formed_range[0] != child_indices[0]
            or formed_range[1] not in child_indices
        ):
            return []
        end_idx = formed_range[1]
    elif observe_open_l2:
        # A displayed extreme may precede an entire new L1 center. The pending
        # unit still owns the confirmed rows to its right until the next cut.
        return _open_l1_centers_in_pending_l2(
            indices=child_indices, source_by_idx=source_by_idx,
            parent_idx=parent_idx, direction=direction,
        )
    else:
        # A raw pending parent has a fixed start and a revisable directional leg.
        # Use its current confirmed endpoints, keeping the following swing out.
        sign = 1 if direction == "up" else -1
        end_idx = max(
            (
                idx for idx in child_indices
                if str(source_by_idx[idx].get("direction") or "").lower() == direction
            ),
            key=lambda idx: (sign * float(source_by_idx[idx]["p2"]), idx),
            default=child_indices[0],
        )
    indices = child_indices[:child_indices.index(end_idx) + 1]
    if len(indices) < (3 if observe_open_l2 else 5):
        return []
    rows = [source_by_idx[idx] for idx in indices]
    parsed = _v2_complete_walk_centers(
        {"final_unit_id": parent_idx},
        indices=indices,
        rows=rows,
        policy="ver9",
        third_bsp_context=L0ThirdBspContext(rows, protect_origin_prefix=True),
        require_single_center=bool(
            (formed.get("post3_single_center_endpoint_exception") or {}).get("passed")
        ),
        preserve_non_extreme_front_members=True,
    )
    if parsed is None or parsed[1].get("protected_structure_violations"):
        return []
    selected = [
        _parent_role_center(center, direction=direction, last_child_idx=end_idx)
        for center in parsed[0]
    ]
    if not observe_open_l2 or end_idx == child_indices[-1]:
        return selected

    # A qualified shape inside a still-forming parent fixes the roles on
    # that part of the path. Accept a longer reading only if it preserves
    # those cores and every previously assigned member, connector and leave.
    observed = _open_l1_centers_in_pending_l2(
        indices=child_indices, source_by_idx=source_by_idx,
        parent_idx=parent_idx, direction=direction,
    )
    if not selected:
        # A short legal shape can have no center yet. Its trailing rows may
        # become the first members of a core that only exists on this update.
        return observed if all(c["core_end_seg_idx"] > end_idx for c in observed) else []
    established = [
        (center["core_segment_indices"], center["segment_indices"])
        for center in selected
    ]
    observed_prefix = [
        (center["core_segment_indices"], [i for i in center["segment_indices"] if i <= end_idx])
        for center in observed if center["start_seg_idx"] <= end_idx
    ]
    return observed if observed_prefix == established else selected


def _rescan_centers_within_official_boundary_pending_parent(
    *,
    source_level: str,
    parent_level: str,
    source_segments: Sequence[Mapping[str, Any]],
    final_parent_segments: Sequence[Mapping[str, Any]],
    level_payload: Mapping[str, Any],
    center_id_offset: int,
    l1_observation: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Expose the current official suffix-parent as revocable center evidence.

    Recursive projection intentionally excludes ``boundary_pending`` units from
    the next level.  That is correct for formal parent segments, but without
    this lane a valid center already visible inside the current suffix cannot
    enter online WATCH until a later atom rewrites the suffix into a final
    parent. The scope below comes from the current prefix's official
    ``final_units``. Uniform compatible rules use the parent direction's
    selected core and extension roles.

    These rows remain in the official ``centers_by_level`` source, but are
    forced to ``LIVE_TAIL_OPEN`` even when an in-scope leave is already
    visible.  Therefore they can be drawn and observed, never used by a formal
    leave-based BSP gate.
    """
    from .l0_whole_priority import (
        RULE_VERSION,
        is_uniform_whole_priority,
        same_level_geometry_rows,
        selected_endpoint_policy,
        selected_l0_ruleset,
    )
    pending_units = [
        dict(row)
        for row in level_payload.get("final_units") or []
        if str(row.get("unit_type") or "") == "boundary_pending"
        and str(row.get("boundary_pending_side") or "") in {"suffix", "both"}
    ]
    uniform_rules = is_uniform_whole_priority(level_payload) or any(
        unit.get("partition_profile") == RULE_VERSION for unit in pending_units
    )
    endpoint_policy = (
        (level_payload.get("rules") or {}).get("endpoint_policy")
        or selected_endpoint_policy()
    )
    use_selected_roles = (
        uniform_rules and selected_l0_ruleset() == "ver9"
        and endpoint_policy == "legacy_compatible"
    )
    if uniform_rules:
        source_segments = same_level_geometry_rows(
            source_segments,
            base_level=source_level,
            endpoint_policy=endpoint_policy,
        )
    source_by_idx = {
        int(row.get("idx", -1)): dict(row)
        for row in source_segments
        if row.get("idx") is not None
    }
    source_tail_idx = max(source_by_idx, default=-1)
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
    if use_selected_roles:
        raw_centers = _pending_centers_from_selected_roles(
            unit=unit,
            child_indices=child_indices,
            source_by_idx=source_by_idx,
            parent_idx=next_parent_idx,
            direction=parent_direction,
            observe_open_l2=(source_level == "L1" and parent_level == "L2"),
        )
        if (not raw_centers and source_level == "L1" and parent_level == "L2"
                and unit.get("r4f_tail_status") == "waiting"
                and unit.get("forming_kind") == "raw_pending" and not explicit_pending_frontier):
            from .r4f.l1_watch import observe_pending_l1

            common = observe_pending_l1(
                level_payload, child_indices, source_by_idx, next_parent_idx,
                l1_observation if l1_observation is not None else {},
            )
            raw_centers = [
                _parent_role_center(c, direction=parent_direction, last_child_idx=c["end_seg_idx"])
                for c in common
            ]
    else:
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
            paired_extension_members=bool(
                uniform_rules or (str(source_level).upper() == "L1"
                and selected_l0_ruleset() == "ver9")
            ),
            allow_failed_breakout_return=bool(
                str((level_payload.get("rules") or {}).get("endpoint_policy") or "")
                == "legacy_compatible"
                and selected_l0_ruleset() == "ver9"
            ),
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
        if (
            not use_selected_roles and source_level == "L1"
            and not bool(center.get("watch_only")) and leave_idx is not None
        ):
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
    formal_report_override: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a compact, versioned delivery contract without touching MT5 files."""
    _reject_external_observation_marker(l0_segments)
    if formal_report_override is not None:
        raise RuntimeError(
            "single_chain_formal_report_override_is_forbidden"
        )
    # Canonicalize the complete root stream before any confirmed/pending
    # projection.  The canonical rows are the only source of publication
    # coordinates: a zero-based Rust capture and a one-based MT5 capture must
    # therefore produce the same watch/root identity.
    canonical_l0 = canonicalize_root_l0_segments(l0_segments)
    canonical_l0_by_local_idx = {int(row["idx"]): row for row in canonical_l0}
    if isinstance(report, Mapping):
        report = dict(report)
    else:
        from contextlib import ExitStack
        from .classifier_candidate_graph_cache import classifier_candidate_graph_cache_active
        from .final_walk_audit import _AUDIT_REPLAY_CACHE

        delivery_binding = f"{sidepath_algorithm_revision()}:delivery:{symbol}:{base_level}"
        with ExitStack() as delivery_cache_stack:
            delivery_cache_stack.enter_context(use_full_analysis_runtime())
            if not classifier_candidate_graph_cache_active():
                delivery_cache_stack.enter_context(
                    use_classifier_candidate_graph_cache(
                        binding=delivery_binding,
                        metadata={
                            "base_level": base_level,
                            "symbol": symbol,
                            "scope_status": "cold",
                        },
                    )
                )
            if _AUDIT_REPLAY_CACHE.get() is None:
                delivery_cache_stack.enter_context(
                    use_independent_audit_replay_cache(
                        binding=delivery_binding,
                        share_level_preparation=True,
                    )
                )
            report = classify_l0_to_l4(l0_segments, symbol=symbol)
    report_chain = str((report.get("rules") or {}).get("analysis_chain") or "")
    if report_chain != ANALYSIS_CHAIN:
        raise RuntimeError("single_chain_authoritative_report_required")
    output_scope = report.get("output_scope")
    target_level = output_scope_max_level(output_scope)
    terminal_level = f"L{target_level}"
    mt5_segment_levels = MT5_L2_SEGMENT_LEVELS if output_scope is not None else ("L0", "L1", "L2", "L3", "L4")
    mt5_center_levels = MT5_L2_CENTER_LEVELS if output_scope is not None else mt5_segment_levels
    if output_scope is not None and report.get("requested_max_level") != target_level:
        raise RuntimeError("single_chain_report_output_scope_mismatch")
    revision_scope = {"output_scope": output_scope} if output_scope is not None else {}
    algorithm_revision = sidepath_algorithm_revision(**revision_scope)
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
    formal_l0_rows: list[dict[str, Any]] = []
    formal_index_maps: dict[str, dict[int, int]] = {"L0": {}}
    for row in all_l0_rows:
        if row.get("is_sure") is False:
            continue
        original_idx = int(row["idx"])
        formal_idx = len(formal_l0_rows) + 1
        formal_row = dict(row)
        formal_row["idx"] = formal_idx
        formal_row["name"] = f"seg{formal_idx}"
        formal_l0_rows.append(formal_row)
        formal_index_maps["L0"][original_idx] = formal_idx
    kept_l0_indices = sorted(formal_index_maps["L0"])
    if kept_l0_indices and kept_l0_indices != list(
        range(kept_l0_indices[0], kept_l0_indices[-1] + 1)
    ):
        raise RuntimeError("single_chain_formal_source_internal_gap:L0")
    level_segments: dict[str, list[dict[str, Any]]] = {"L0": formal_l0_rows}
    level_centers: dict[str, list[dict[str, Any]]] = {}
    watch_centers: dict[str, list[dict[str, Any]]] = {}
    # Both views are deterministic projections of the same report.  WATCH
    # retains ``next_segments`` while formal publication consumes that
    # report's ``formal_next_segments``; neither view invokes a classifier.
    watch_level_segments: dict[str, list[dict[str, Any]]] = {"L0": list(all_l0_rows)}
    level_runs: list[dict[str, Any]] = []
    provenance: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []
    payload_by_level: dict[str, dict[str, Any]] = {}
    watch_payload_by_level: dict[str, dict[str, Any]] = {}
    for raw_entry in report.get("levels") or []:
        if not isinstance(raw_entry, Mapping):
            raise RuntimeError("single_chain_authoritative_report_entry_invalid")
        entry = dict(raw_entry)
        level = str(entry["level"])
        next_level = str(entry["next_level"])
        if output_scope is not None and (
            len(level_runs) >= target_level
            or level != f"L{len(level_runs)}"
            or next_level != f"L{len(level_runs) + 1}"
        ):
            raise RuntimeError(f"single_chain_report_output_scope_mismatch:{level}:{next_level}")
        if level not in formal_index_maps:
            raise RuntimeError(f"single_chain_formal_source_map_missing:{level}")
        payload = dict(entry.get("payload") or {})
        watch_payload_by_level[level] = payload
        payload_by_level[level] = _single_chain_formal_payload(
            payload,
            level=level,
            source_index_map=formal_index_maps[level],
        )
        next_rows = [
            _compact_segment(row)
            for row in entry.get("next_segments") or []
            if isinstance(row, Mapping)
        ]
        if "formal_next_segments" not in entry:
            raise RuntimeError(
                f"single_chain_formal_next_segments_missing:{level}"
            )
        formal_rows, next_index_map = _single_chain_formal_segments(
            [
                row
                for row in entry.get("formal_next_segments") or []
                if isinstance(row, Mapping)
            ],
            level=next_level,
            source_index_map=formal_index_maps[level],
        )
        formal_index_maps[next_level] = next_index_map
        level_segments[next_level] = formal_rows
        watch_level_segments[next_level] = next_rows
        level_centers[level] = [
            center
            for center in _flatten_centers(payload_by_level[level])
            if _formal_center(center)
        ]
        watch_centers[level] = [
            _watch_center(center, reason="classifier_preliminary_watch")
            for center in _flatten_centers(payload)
            if not _formal_center(center)
        ]
        if pending_only_enabled() and entry["payload"].get("pending_only_incremental"):
            # Completed units were audited before they became frozen.  The
            # pending-only classifier audits only the live slice and stores a
            # composite result.  Re-running this function over the complete
            # history would defeat the selected mode and could reinterpret a
            # frozen V30 boundary.
            level_audit = dict(
                (entry["payload"].get("fallback_repair") or {}).get("after_audit")
                or {}
            )
            if str(level_audit.get("schema_version") or "") != (
                "pending_only_composite_audit_v1"
            ):
                raise RuntimeError(
                    f"pending_only_composite_audit_missing:{level}"
                )
        else:
            level_audit = audit_final_same_level_walks(
                {
                    "base_level": level,
                    "rule_version": entry["payload"].get("rule_version"),
                    "rules": dict(entry["payload"].get("rules") or {}),
                    "experimental_pending_reverse_no_extreme_enabled": bool(
                        entry["payload"].get(
                            "experimental_pending_reverse_no_extreme_enabled"
                        ) is True
                    ),
                    # Incremental tail stitching keeps a compact identity view in
                    # ``segments``.  When available, audit the complete enriched
                    # classifier frontier from this run so center roles/probes
                    # remain evidence rather than being silently dropped.
                    "segments": entry["payload"].get("classifier_segments")
                    or entry["payload"].get("segments")
                    or [],
                    "final_units": entry["payload"].get("final_units") or [],
                    "whole_priority_diagnostics": dict(
                        entry["payload"].get("whole_priority_diagnostics") or {}
                    ),
                    "third_bsp_boundary_protections": (
                        entry["payload"].get("third_bsp_boundary_protections") or []
                    ),
                    "formal_extreme_pending": deepcopy(
                        entry["payload"].get("formal_extreme_pending") or {}
                    ),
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
            severity = classify_final_walk_issue_severity(unit, input_segment_count=input_count, base_level=level)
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
                "pending_only": dict(
                    payload.get("pending_only_incremental") or {}
                ),
                "formal_pending_only": dict(
                    payload.get("pending_only_incremental") or {}
                ),
                "tail_window_optimization": dict(
                    (entry["payload"].get("whole_priority_diagnostics") or {}).get(
                        "tail_window_optimization"
                    )
                    or {}
                ),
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
        watch_level_segments.setdefault(level, [])
    live_center_counts: dict[str, int] = {}
    l1_observation: dict[str, Any] = {}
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
            source_level_payload=payload_by_level.get(source_level) or {},
        )
        formal_centers = [
            {**center, "coordinate_lane": "formal"}
            for center in rescanned_formal_candidates
            if _formal_center(center)
        ]
        rejected_centers = [
            _formal_rejected_watch_center(
                center,
                parent_segments=level_segments[parent_level],
            )
            for center in rescanned_formal_candidates
            if not _formal_center(center)
        ]
        live_centers = _rescan_centers_within_official_boundary_pending_parent(
            source_level=source_level,
            parent_level=parent_level,
            source_segments=watch_level_segments[source_level],
            final_parent_segments=level_segments[parent_level],
            level_payload=watch_payload_by_level.get(source_level) or {},
            l1_observation=l1_observation,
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
            coordinate_lane = str(center.get("coordinate_lane") or "watch")
            coordinate_rows = (
                level_segments[source_level]
                if coordinate_lane == "formal"
                else watch_level_segments[source_level]
            )
            coordinate_map = {
                int(row.get("idx", -1)): row for row in coordinate_rows
            }
            member_roots = tuple(
                int(root)
                for member_idx in center.get("segment_indices") or []
                for root in (
                    coordinate_map.get(int(member_idx), {}).get(
                        "source_root_l0_segment_indices"
                    )
                    or []
                )
            )
            key = (
                coordinate_lane,
                member_roots,
                center.get("parent_level"),
                tuple(center.get("parent_source_root_l0_segment_indices") or []),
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
    coordinate_context_core = {
        "schema_version": "same_level_coordinate_context_v1",
        "formal": _coordinate_lane_context(
            level_segments,
            payload_by_level,
            source="single_authoritative_report_formal_projection",
            terminal_level=terminal_level,
        ),
        "watch": _coordinate_lane_context(
            watch_level_segments,
            watch_payload_by_level,
            source="single_authoritative_report_complete_frontier",
            terminal_level=terminal_level,
        ),
    }
    coordinate_context = {
        **coordinate_context_core,
        "revision": _revision(coordinate_context_core),
    }
    compact_levels = {
        level: {
            "schema_version": "same_level_sidepath_segments_v1",
            "symbol": str(symbol),
            "base_level": str(base_level),
            "level": level,
            "segment_count": len(rows),
            "segments": rows,
            "watch_segment_count": len(watch_level_segments[level]),
            "watch_segments": list(watch_level_segments[level]),
            "watch_segment_revision": _revision(watch_level_segments[level]),
            "revision": _structural_revision(rows),
        }
        for level, rows in level_segments.items()
    }
    if l1_observation:
        compact_levels["L1"]["r4f_center_observation"] = l1_observation
    display_generated_at = generated_at.replace("T", " ")[:19]
    colors = {"L0": "red", "L1": "blue", "L2": "green", "L3": "orange", "L4": "purple"}
    preview_segments_by_level: dict[str, list[dict[str, Any]]] = {
        level: [] for level in compact_levels
    }
    if "L0" in mt5_segment_levels:
        preview_segments_by_level["L0"] = _root_l0_pending_preview(
            formal_rows=level_segments["L0"],
            watch_rows=watch_level_segments["L0"],
            color=colors["L0"],
        )
    for source_level, parent_level in STRICT_CENTER_PARENT_LEVELS:
        if parent_level not in mt5_segment_levels:
            continue
        preview_segments_by_level[parent_level] = pending_segment_preview(
            source_level=source_level,
            parent_level=parent_level,
            formal_rows=level_segments[source_level],
            watch_rows=watch_level_segments[source_level],
            parent_rows=level_segments[parent_level],
            root_rows=watch_level_segments["L0"],
            coordinate_context=coordinate_context,
            color=colors[parent_level],
        )
    mt5_segments_by_level = {
        level: _mt5_segment_payload(
            value["segments"] if level in mt5_segment_levels else [],
            color=colors[level], generated_at=display_generated_at,
            preview_segments=preview_segments_by_level[level],
        )
        for level, value in compact_levels.items()
    }
    from .l0_whole_priority import RULE_VERSION
    from .same_level_sidepath_contracts import mt5_parent_role_levels, project_mt5_formal_centers

    mt5_formal_centers = dict(level_centers)
    mt5_role_levels = [
        level for level in mt5_parent_role_levels(watch_payload_by_level, RULE_VERSION)
        if level in mt5_center_levels
    ]
    for source_level, parent_level in STRICT_CENTER_PARENT_LEVELS:
        if source_level not in mt5_role_levels:
            continue
        # The analytical center stream still feeds the signal engine. Only
        # the MT5 rectangle uses the selected, confirmed parent roles here.
        mt5_formal_centers[source_level] = project_mt5_formal_centers(
            source_level=source_level,
            parent_level=parent_level,
            source_segments=level_segments[source_level],
            parent_segments=level_segments[parent_level],
            final_units=watch_payload_by_level[source_level]["final_units"],
            formal_coordinate_units=coordinate_context["formal"]["levels"][source_level]["final_units"],
        )
    mt5_centers_by_level = {
        level: _mt5_center_payload(
            mt5_formal_centers[level] if level in mt5_center_levels else [],
            preview_centers=watch_centers[level] if level in mt5_center_levels else [],
            level=level,
            symbol=str(symbol),
            base_level=str(base_level),
            level_segments=level_segments[level],
            watch_level_segments=watch_level_segments[level],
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
    displayed_preview_centers = {
        level: payload["preview_centers"][-display_limits["centers"] :]
        for level, payload in mt5_centers_by_level.items()
    }
    displayed_watch_centers = {
        level: list(watch_centers[level])[-display_limits["centers"] :] if level in mt5_center_levels else []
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
            **{f"{level}_preview_segments": len(rows) for level, rows in preview_segments_by_level.items()},
            **{f"{level}_centers": len(rows) for level, rows in displayed_centers.items()},
            **{
                f"{level}_preview_centers": len(rows)
                for level, rows in displayed_preview_centers.items()
            },
            **{
                f"{level}_watch_centers": len(rows)
                for level, rows in displayed_watch_centers.items()
            },
        },
        "segments": displayed_segments,
        "preview_segments": preview_segments_by_level,
        "centers": displayed_centers,
        "preview_centers": displayed_preview_centers,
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
    # Persist the authoritative report through the current per-level audit
    # files.  Incremental cache recovery deliberately does not read the old
    # retained full bundle, so each current level must carry enough evidence
    # to reconstruct and independently validate the one analysis chain.
    public_report = _strip_internal_state_provenance(report)
    public_levels: list[dict[str, Any]] = []
    for raw_entry in report.get("levels") or []:
        entry = dict(raw_entry)
        payload = dict(entry.get("payload") or {})
        payload.pop("classifier_segments", None)
        entry["payload"] = payload
        public_levels.append(entry)
    public_report["levels"] = public_levels
    public_entries = {
        str(entry.get("level") or ""): entry
        for entry in public_levels
        if isinstance(entry, Mapping)
    }
    analysis_chain_evidence_revisions: dict[str, str] = {}
    for level in ("L0", "L1", "L2", "L3", "L4"):
        evidence_core = {
            "schema_version": "same_level_authoritative_chain_evidence_v1",
            "analysis_chain": ANALYSIS_CHAIN,
            "report_schema_version": str(public_report.get("schema_version") or ""),
            "report_symbol": str(public_report.get("symbol") or symbol),
            "report_rules": dict(public_report.get("rules") or {}),
            "requested_max_level": public_report.get("requested_max_level"),
            **revision_scope,
            "highest_materialized_level": public_report.get(
                "highest_materialized_level"
            ),
            "level": level,
            "entry": public_entries.get(level),
        }
        evidence = {**evidence_core, "revision": _revision(evidence_core)}
        compact_levels[level]["authoritative_chain_evidence"] = evidence
        analysis_chain_evidence_revisions[level] = evidence["revision"]
    manifest_core = {
        "schema_version": "same_level_l0_to_l4_sidepath_manifest_v1",
        "symbol": str(symbol),
        "base_level": str(base_level),
        "supported_levels": ["L0", "L1", "L2", "L3", "L4"],
        "analysis_chain": ANALYSIS_CHAIN,
        "analysis_chain_evidence_revisions": analysis_chain_evidence_revisions,
        "algorithm_revision": algorithm_revision,
        "mt5_l0_preview_contract": "root_l0_unconfirmed_suffix_v1",
        **revision_scope,
        "coordinate_context": coordinate_context,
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
    if mt5_role_levels:
        manifest_core["mt5_formal_center_role_version"] = RULE_VERSION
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
    # ``classifier_segments`` remains private state; ``public_report`` above
    # is the manifest-bound report reconstructed from current level files.
    public_payload_by_level = {
        str(entry.get("level") or ""): dict(entry.get("payload") or {})
        for entry in public_levels
        if isinstance(entry, Mapping)
    }
    for level, level_payload in compact_levels.items():
        analysis_payload = public_payload_by_level.get(level) or {}
        pending_units: list[dict[str, Any]] = []
        for raw_unit in analysis_payload.get("final_boundary_pending_units") or []:
            if not isinstance(raw_unit, Mapping):
                continue
            pending_units.append(
                {
                    "final_unit_id": raw_unit.get("final_unit_id"),
                    "unit_type": str(raw_unit.get("unit_type") or ""),
                    "segment_indices": [
                        int(value) for value in raw_unit.get("segment_indices") or []
                    ],
                    "direction": str(raw_unit.get("direction") or "").lower(),
                    "boundary_pending_side": str(
                        raw_unit.get("boundary_pending_side") or ""
                    ),
                    "is_sure": raw_unit.get("is_sure"),
                    "recursive_projection_blocked": raw_unit.get(
                        "recursive_projection_blocked"
                    ),
                }
            )
        pending_core = {
            "schema_version": "same_level_pending_analysis_evidence_v1",
            "level": level,
            "source_segment_indices": [
                int(row.get("idx"))
                for row in analysis_payload.get("segments") or []
                if isinstance(row, Mapping) and row.get("idx") is not None
            ],
            "watch_segment_revision": str(
                level_payload.get("watch_segment_revision") or ""
            ),
            "final_boundary_pending_units": pending_units,
        }
        level_payload["pending_analysis_evidence"] = {
            **pending_core,
            "revision": _revision(pending_core),
        }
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


@full_analysis_runtime
def build_authoritative_l0_to_l4_outcome(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "1M",
    previous_state: Mapping[str, Any] | None = None,
    force_full: bool = False,
    tail_scope_baseline: Mapping[str, Any] | None = None,
    incremental_window_start: str | None = None,
    frozen_baseline_proof: Mapping[str, Any] | None = None,
    unpublished_baseline_proof: Any | None = None,
    unpublished_baseline_input_rows: Sequence[Mapping[str, Any]] | None = None,
    builder=None,
    output_scope: str | None = None,
) -> dict[str, Any]:
    """Shared authoritative entry used by production and batch adapters.

    The recursive module owns dependency closure and state.  This function
    turns that report into the complete current in-memory bundle consumed by
    signal/online/MT5 code while preserving the original full API.
    """
    _reject_external_observation_marker(l0_segments)
    target_level = output_scope_max_level(output_scope)
    revision_scope = {"output_scope": output_scope} if output_scope is not None else {}
    algorithm_revision = sidepath_algorithm_revision(**revision_scope)
    expected_revision = str(os.environ.get("CHAN_EXPECTED_ALGORITHM_REVISION") or "")
    if expected_revision and expected_revision != algorithm_revision:
        raise RuntimeError(
            "sidepath source revision does not match launcher preflight: "
            f"expected {expected_revision}, loaded {algorithm_revision}"
        )

    scope_plan: dict[str, Any] | None = None
    unpublished_proof_consumed = False
    pending_mode = pending_only_enabled()
    rebaseline_mode = rule_change_rebaseline_enabled()
    if rebaseline_mode and tail_scope_baseline is None:
        raise RuntimeError(
            "rule_change_rebaseline_requires_verified_full_baseline"
        )
    effective_previous_state = None if rebaseline_mode else previous_state
    if tail_scope_baseline is not None:
        if not isinstance(tail_scope_baseline, Mapping):
            raise ValueError("V26 tail scope baseline must be one full sidepath bundle")
        baseline_manifest = tail_scope_baseline.get("manifest")
        baseline_levels = tail_scope_baseline.get("levels")
        if not isinstance(baseline_manifest, Mapping) or not isinstance(baseline_levels, Mapping):
            raise ValueError("V26 tail scope baseline is missing manifest or levels")
        if not rebaseline_mode and baseline_manifest.get("output_scope") != output_scope:
            raise RuntimeError("tail_scope_baseline_output_scope_requires_full_rebaseline")
        if not str(baseline_manifest.get("revision") or ""):
            raise ValueError("V26 tail scope baseline manifest revision is missing")
        if not str(baseline_manifest.get("algorithm_revision") or ""):
            raise ValueError("V26 tail scope baseline algorithm revision is missing")
        coordinate_context = baseline_manifest.get("coordinate_context")
        if not isinstance(coordinate_context, Mapping):
            raise ValueError("V26 tail scope baseline coordinate context is missing")
        coordinate_revision = str(coordinate_context.get("revision") or "")
        coordinate_core = {
            key: value for key, value in coordinate_context.items() if key != "revision"
        }
        if not coordinate_revision or coordinate_revision != _revision(coordinate_core):
            raise ValueError("V26 tail scope baseline coordinate context revision is invalid")
        formal_context = coordinate_context.get("formal")
        formal_levels = (
            formal_context.get("levels")
            if isinstance(formal_context, Mapping)
            else None
        )
        if not isinstance(formal_levels, Mapping):
            raise ValueError("V26 tail scope baseline formal coordinate levels are missing")
        watch_context = coordinate_context.get("watch")
        watch_levels = (
            watch_context.get("levels")
            if isinstance(watch_context, Mapping)
            else None
        )
        baseline_watch_segments = tail_scope_baseline.get(
            "watch_segments_by_level"
        )
        if not isinstance(watch_levels, Mapping) or not isinstance(
            baseline_watch_segments, Mapping
        ):
            raise ValueError(
                "V26 tail scope baseline watch coordinate evidence is missing"
            )
        level_segments: dict[str, list[dict[str, Any]]] = {}
        projection_watch_segments: dict[str, list[dict[str, Any]]] = {}
        manifest_level_revisions = baseline_manifest.get("level_revisions") or {}
        if not isinstance(manifest_level_revisions, Mapping):
            raise ValueError("V26 tail scope baseline level revisions are missing")
        for level in ("L0", "L1", "L2", "L3", "L4"):
            level_payload = baseline_levels.get(level)
            if not isinstance(level_payload, Mapping):
                raise ValueError(f"V26 tail scope baseline is missing {level}")
            rows = level_payload.get("segments")
            if not isinstance(rows, list):
                raise ValueError(f"V26 tail scope baseline {level} segments are invalid")
            actual_revision = _structural_revision(rows)
            embedded_revision = str(level_payload.get("revision") or "")
            manifest_revision = str(manifest_level_revisions.get(level) or "")
            if not embedded_revision or embedded_revision != manifest_revision:
                raise ValueError(
                    f"V26 tail scope baseline {level} level revision does not match manifest"
                )
            if actual_revision != embedded_revision:
                raise ValueError(
                    f"V26 tail scope baseline {level} segment revision is invalid"
                )
            level_segments[level] = [dict(row) for row in rows if isinstance(row, Mapping)]
            if len(level_segments[level]) != len(rows):
                raise ValueError(f"V26 tail scope baseline {level} contains invalid rows")
            formal_level = formal_levels.get(level)
            if not isinstance(formal_level, Mapping):
                raise ValueError(
                    f"V26 tail scope baseline formal coordinate {level} is missing"
                )
            if int(formal_level.get("segment_count") or 0) != len(rows):
                raise ValueError(
                    f"V26 tail scope baseline formal coordinate {level} count is invalid"
                )
            if str(formal_level.get("segment_revision") or "") != _revision(rows):
                raise ValueError(
                    f"V26 tail scope baseline formal coordinate {level} segment revision is invalid"
                )
            if str(formal_level.get("source_identity_revision") or "") != (
                _coordinate_source_identity_revision(rows)
            ):
                raise ValueError(
                    f"V26 tail scope baseline formal coordinate {level} source identity is invalid"
                )
            watch_rows = baseline_watch_segments.get(level)
            watch_level = watch_levels.get(level)
            if not isinstance(watch_rows, list) or not isinstance(
                watch_level, Mapping
            ):
                raise ValueError(
                    f"V26 tail scope baseline watch coordinate {level} is invalid"
                )
            projection_watch_segments[level] = [
                dict(row) for row in watch_rows if isinstance(row, Mapping)
            ]
            if len(projection_watch_segments[level]) != len(watch_rows):
                raise ValueError(
                    f"V26 tail scope baseline watch {level} contains invalid rows"
                )
            if int(watch_level.get("segment_count") or 0) != len(watch_rows):
                raise ValueError(
                    f"V26 tail scope baseline watch coordinate {level} count is invalid"
                )
            if str(watch_level.get("segment_revision") or "") != _revision(
                watch_rows
            ):
                raise ValueError(
                    f"V26 tail scope baseline watch coordinate {level} segment revision is invalid"
                )
            if str(watch_level.get("source_identity_revision") or "") != (
                _coordinate_source_identity_revision(watch_rows)
            ):
                raise ValueError(
                    f"V26 tail scope baseline watch coordinate {level} source identity is invalid"
                )
        previous_policy = str(
            (effective_previous_state or {}).get("processing_policy") or ""
        )
        if pending_mode and previous_policy != PENDING_ONLY_POLICY:
            # The full bundle has already passed manifest, formal/watch
            # coordinate and source-identity checks above.  Adopt its exact
            # completed partition as the first frozen state.  A shifted
            # current window does not need to contain the historical head.
            if unpublished_baseline_proof is not None:
                from .frozen_pending_incremental import (
                    migrate_unpublished_bundle_state,
                )
                if not isinstance(effective_previous_state, Mapping):
                    raise RuntimeError("unpublished_baseline_state_required")
                if not isinstance(unpublished_baseline_input_rows, Sequence):
                    raise RuntimeError("unpublished_baseline_input_rows_required")
                effective_previous_state = migrate_unpublished_bundle_state(
                    tail_scope_baseline,
                    effective_previous_state,
                    unpublished_baseline_input_rows,
                    symbol=symbol,
                    base_level=base_level,
                    algorithm_revision=algorithm_revision,
                    proof=unpublished_baseline_proof,
                )
                unpublished_proof_consumed = True
            else:
                effective_previous_state = migrate_successful_bundle_state(
                    tail_scope_baseline,
                    symbol=symbol,
                    base_level=base_level,
                    algorithm_revision=algorithm_revision,
                    frozen_baseline_proof=frozen_baseline_proof,
                    previous_state_revision=str(
                        (effective_previous_state or {}).get("revision") or ""
                    ),
                )
        elif pending_mode and unpublished_baseline_proof is not None:
            from .frozen_pending_incremental import (
                validate_unpublished_bundle_state,
            )

            if not isinstance(effective_previous_state, Mapping):
                raise RuntimeError("unpublished_baseline_state_required")
            if not isinstance(unpublished_baseline_input_rows, Sequence):
                raise RuntimeError("unpublished_baseline_input_rows_required")
            validate_unpublished_bundle_state(
                tail_scope_baseline,
                effective_previous_state,
                unpublished_baseline_input_rows,
                symbol=symbol,
                base_level=base_level,
                algorithm_revision=algorithm_revision,
                proof=unpublished_baseline_proof,
            )
            unpublished_proof_consumed = True
        elif not pending_mode:
            root_l0_index_offset = 0
            baseline_l0 = level_segments["L0"]
            if rebaseline_mode:
                current_l0 = canonicalize_root_l0_segments(l0_segments)
                current_root_head = list(
                    (current_l0[0] if current_l0 else {}).get(
                        "source_root_l0_segment_indices"
                    ) or []
                )
                if current_l0 and current_root_head != [1]:
                    raise ValueError(
                        "rule_change_rebaseline_requires_complete_root_domain"
                    )
                if baseline_l0:
                    baseline_roots = list(
                        baseline_l0[0].get("source_root_l0_segment_indices") or []
                    )
                    if len(baseline_roots) != 1 or int(baseline_roots[0]) < 1:
                        raise ValueError(
                            "rule_change_rebaseline_baseline_root_identity_invalid"
                        )
                    root_l0_index_offset = int(baseline_roots[0]) - 1
                scope_plan = make_rule_change_rebaseline_plan(
                    baseline_manifest,
                    level_segments,
                    root_l0_index_offset=root_l0_index_offset,
                    projection_watch_segments=projection_watch_segments,
                )
            elif baseline_l0:
                current_l0 = canonicalize_root_l0_segments(l0_segments)
                baseline_head = baseline_l0[0]
                matching_heads = [
                    row for row in current_l0
                    if _tail_scope_geometry(row) == _tail_scope_geometry(baseline_head)
                ]
                if len(matching_heads) != 1:
                    raise ValueError(
                        "V26 tail scope baseline formal L0 head is not uniquely "
                        "present in current canonical input"
                    )
                root_values = list(
                    matching_heads[0].get("source_root_l0_segment_indices") or []
                )
                if len(root_values) != 1:
                    raise ValueError(
                        "V26 tail scope current canonical L0 head root identity is invalid"
                    )
                root_l0_index_offset = int(root_values[0]) - 1
                if root_l0_index_offset < 0:
                    raise ValueError(
                        "V26 tail scope current canonical L0 head root identity is invalid"
                    )
            if not rebaseline_mode:
                scope_plan = make_tail_scope_plan(
                    baseline_manifest,
                    level_segments,
                    root_l0_index_offset=root_l0_index_offset,
                    projection_watch_segments=projection_watch_segments,
                )

    def assemble_scoped_outcome() -> tuple[dict[str, Any], dict[str, Any]]:
        scoped_outcome = classify_same_level_authoritative(
            l0_segments,
            symbol=symbol,
            base_level=base_level,
            previous_state=effective_previous_state,
            algorithm_revision=algorithm_revision,
            # V26 source-closure scope owns the mutable seam.  The historical
            # incremental stitcher cannot prove that seam, so it is disabled.
            force_full=bool(force_full or scope_plan is not None),
            incremental_window_start=incremental_window_start,
            output_scope=output_scope,
        )
        effective_l0_segments = (
            scoped_outcome.get("effective_l0_segments") or l0_segments
        )
        bundle_builder = builder or build_l0_to_l4_delivery
        try:
            with _allow_internal_observation_source(
                effective_l0_segments,
                authority=_OBSERVATION_INTERNAL_SOURCE_TOKEN,
            ):
                scoped_bundle = bundle_builder(
                    effective_l0_segments,
                    symbol=symbol,
                    base_level=base_level,
                    report=scoped_outcome["report"],
                )
            if output_scope is not None and (
                (scoped_bundle.get("manifest") or {}).get("output_scope") != output_scope
            ):
                raise RuntimeError("single_chain_bundle_output_scope_mismatch")
        except TypeError as exc:
            if "report" not in str(exc):
                raise
            # A builder that cannot consume the already computed report would
            # trigger a second solve if called again without it.  Reject that
            # legacy adapter explicitly; publication must remain single-chain.
            raise RuntimeError(
                "single_chain_builder_must_accept_precomputed_report"
            ) from exc
        return scoped_outcome, scoped_bundle

    def build_scoped_outcome() -> tuple[dict[str, Any], dict[str, Any]]:
        binding = algorithm_revision + ":" + str((scope_plan or {}).get("scope_revision") or "cold")
        scope_evidence = (scope_plan or {}).get("scope_evidence") or {}
        cache_metadata = {
            "base_level": base_level,
            "symbol": symbol,
            "scope_revision": str((scope_plan or {}).get("scope_revision") or "cold"),
            "scope_status": str((scope_plan or {}).get("status") or "cold"),
            "cold_full_initialization": bool(
                scope_evidence.get("cold_full_initialization")
            ),
            "rule_change_rebaseline": bool(
                scope_evidence.get("rule_change_rebaseline")
            ),
        }
        with use_classifier_candidate_graph_cache(
            binding=binding,
            metadata=cache_metadata,
            verified_full_rebaseline=(
                rebaseline_mode
                and (scope_plan or {}).get("rule_change_rebaseline") is True
            ),
        ):
            authorization = None
            if rebaseline_mode and (scope_plan or {}).get("rule_change_rebaseline") is True:
                authorization = (
                    str(scope_plan["scope_revision"]),
                    str(scope_plan["baseline_manifest_revision"]),
                    str(scope_plan["baseline_algorithm_revision"]),
                )
            with use_independent_audit_replay_cache(
                binding=binding,
                verified_full_rebaseline=authorization,
                share_level_preparation=True,
            ):
                return assemble_scoped_outcome()

    scope_state: dict[str, Any] | None = None
    if scope_plan is None:
        outcome, bundle = build_scoped_outcome()
    else:
        with use_tail_scope(scope_plan) as active_scope:
            outcome, bundle = build_scoped_outcome()
            scope_state = dict(active_scope)

    if unpublished_baseline_proof is not None:
        if not unpublished_proof_consumed:
            raise RuntimeError("unpublished_baseline_proof_not_consumed")
        # The old snapshot was fully reclassified and independently audited,
        # then the current source was appended through the frozen pending
        # classifier in this same authoritative call. The resulting current
        # bundle is therefore eligible for a new full audit, but still has no
        # publication authority until the outer transaction validates and
        # commits it normally.
        from .frozen_pending_incremental import unpublished_baseline_authorization

        outcome["requires_full_audit"] = True
        next_state = outcome.get("next_state")
        if not isinstance(next_state, dict):
            raise RuntimeError("unpublished_baseline_next_state_missing")
        next_state["unpublished_baseline_binding"] = unpublished_baseline_authorization(
            unpublished_baseline_proof
        )
        state_core = {
            key: value for key, value in next_state.items() if key != "revision"
        }
        next_state["revision"] = _revision(state_core)
        diagnostics = dict(outcome.get("diagnostics") or {})
        diagnostics["unpublished_baseline_append"] = {
            "authorized": True,
            "proof_type": type(unpublished_baseline_proof).__name__,
            "current_full_audit_required": True,
        }
        outcome["diagnostics"] = diagnostics

    scope_binding: dict[str, Any] | None = None
    if scope_plan is not None:
        resolutions = dict((scope_state or {}).get("resolutions") or {})
        execution_levels = tuple(f"L{number}" for number in range(target_level))
        executed_with_input = {
            run["level"] for run in bundle["manifest"]["level_runs"]
            if run.get("input_segment_count")
        } if output_scope is not None else set()
        current_level_has_input = {
            level: level in executed_with_input
            or bool(((bundle.get("levels") or {}).get(level) or {}).get("segments"))
            for level in execution_levels
        }
        missing_resolutions = [
            level
            for level in execution_levels
            if current_level_has_input[level] and level not in resolutions
        ]
        if missing_resolutions:
            raise RuntimeError(
                "V26 tail scope did not resolve every execution level: "
                + ",".join(missing_resolutions)
            )
        scope_binding = {
            "schema_version": "v26_runtime_tail_scope_binding_v1",
            "rule_change_rebaseline": bool(
                scope_plan.get("rule_change_rebaseline")
            ),
            "scope_revision": str(scope_plan.get("scope_revision") or ""),
            "baseline_manifest_revision": str(
                scope_plan.get("baseline_manifest_revision") or ""
            ),
            "baseline_algorithm_revision": str(
                scope_plan.get("baseline_algorithm_revision") or ""
            ),
            "level_status": {
                level: (
                    str((resolutions.get(level) or {}).get("status") or "missing")
                    if current_level_has_input[level]
                    else "not_applicable_empty"
                )
                for level in execution_levels
            },
            "scope_errors": {
                level: list((resolutions.get(level) or {}).get("errors") or [])
                for level in execution_levels
                if (resolutions.get(level) or {}).get("errors")
            },
        }
        diagnostics = dict(outcome.get("diagnostics") or {})
        diagnostics["tail_scope_binding"] = dict(scope_binding)
        if rebaseline_mode:
            diagnostics["rule_change_rebaseline"] = {
                "enabled": True,
                "old_partition_reused": False,
                "all_current_source": True,
            }
        outcome["diagnostics"] = diagnostics
        next_state = dict(outcome.get("next_state") or {})
        next_state["tail_scope_binding"] = dict(scope_binding)
        state_core = {
            key: value
            for key, value in next_state.items()
            if key != "revision" and key not in _STATE_EPHEMERAL_BINDING_KEYS
        }
        next_state["revision"] = _state_revision(state_core)
        outcome["next_state"] = next_state
    manifest = dict(bundle.get("manifest") or {})
    manifest_diagnostics = {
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
        "pending_only_slices": [
            dict(row)
            for row in (outcome.get("diagnostics") or {}).get("levels") or []
            if isinstance(row, Mapping)
            and str(row.get("mode") or "") == "pending_only"
        ],
    }
    if scope_binding is not None:
        manifest_diagnostics["tail_scope_binding"] = dict(scope_binding)
    manifest["diagnostics"] = manifest_diagnostics
    bundle["manifest"] = manifest
    bundle["authoritative_outcome"] = {
        "update_mode": outcome["update_mode"],
        "requires_full_audit": bool(outcome["requires_full_audit"]),
        "diagnostics": dict(outcome.get("diagnostics") or {}),
    }
    current_revision = sidepath_algorithm_revision(**revision_scope)
    if current_revision != algorithm_revision:
        raise RuntimeError(
            "sidepath source changed during authoritative build: "
            f"started {algorithm_revision}, ended {current_revision}"
        )
    return {
        **outcome,
        "bundle": bundle,
        "algorithm_revision": algorithm_revision,
    }


def _atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    if isinstance(value, Mapping) and value.get("schema_version") == "same_level_l0_to_l4_sidepath_bundle_v1":
        from .streamed_receipt_json import text_chunks
        with temp.open("w", encoding="utf-8") as stream:
            for part in text_chunks(value, canonical=False):
                stream.write(part)
    else:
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
        watch_centers = bundle["watch_centers_by_level"].get(level) or []
        _atomic_write_json(
            paths[center_key],
            {
                "schema_version": "same_level_sidepath_centers_v1",
                "symbol": bundle.get("symbol"),
                "base_level": bundle.get("base_level"),
                "level": level,
                "center_count": len(centers),
                "centers": centers,
                "watch_center_count": len(watch_centers),
                "watch_centers": watch_centers,
                "watch_center_revision": _revision(watch_centers),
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
    "sidepath_rule_revision",
    "audit_lifecycle_metadata",
    "write_l0_to_l4_delivery",
]
