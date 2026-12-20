"""Read-only post-assembly audit for accepted same-level L0 walks."""

from __future__ import annotations

import hashlib
import json
import marshal

try:
    from ._candidate_binding import encode as _candidate_encode
except ImportError:
    _candidate_encode = None
import sys
import zlib
from copy import deepcopy
from math import isfinite
from contextlib import contextmanager
from contextvars import Context, ContextVar
from dataclasses import dataclass
from time import perf_counter
from types import BuiltinFunctionType
from typing import Any, Mapping, Sequence

from . import candidate_projection_audit as _projection
from .l0_extreme_seg_guard import (
    INITIAL_EXTREME_OVERLAP_FAILURE, INITIAL_EXTREME_OVERLAP_POLICY,
    initial_extreme_segment_witnesses,
)
from .l0_role_prefix import V9OpenRolePrefixIndex, ROLE_FRONTIER_FAILURE
from .l0_movement_classifier import (
    classify_l0_internal_center_shapes,
    _detect_complete_walk_internal_centers_v2,
    _detect_fixed_overlap_centers_in_rows,
    _walk_structure_violations,
    rescan_l0_centers_within_preliminary_trends,
)
from .l0_third_bsp import L0ThirdBspContext, THIRD_BSP_RETURN_TO_CENTER
from .l1_third_bsp import (
    L1ThirdBspContext,
    L1_THIRD_BSP_REQUIRED_CUT,
    L1_THIRD_BSP_RETURN_TO_CENTER,
)
from .l1_role_reinterpretation import select_l1_complete_walk_roles
from .l0_rule_policy import resolve_endpoint_rule_profile

THIRD_BSP_REQUIRED_CUT_UNSATISFIED = "third_bsp_required_cut_unsatisfied"
FORMING_ORIGIN_FAILURE = "forming_walk_origin_not_directional_p1_p2_extreme"


_AUDIT_REPLAY_CACHE: ContextVar[dict[str, Any] | None] = ContextVar(
    "independent_audit_replay_cache", default=None
)
_AUDIT_REPLAY_CACHE_MAX_GRAPHS = 16
_AUDIT_RAW_CACHE_MAX_GRAPHS = 8
_AUDIT_RAW_CACHE_MAX_BYTES = 64 * 1024 * 1024
_AUDIT_PREPARATION_CACHE_MAX_GRAPHS = 16
_AUDIT_PREPARATION_CACHE_MAX_BYTES = 64 * 1024 * 1024
_AUDIT_COMPLETION_CACHE_MAX_GRAPHS = 16
_AUDIT_COMPLETION_CACHE_MAX_BYTES = 64 * 1024 * 1024
_AUDIT_COMPLETION_CACHE_MAX_UNPACKED_BYTES = 256 * 1024 * 1024
_AUDIT_RECEIPT_CACHE_MAX_ENTRIES = 16
_AUDIT_RECEIPT_CACHE_MAX_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class _IndependentAuditPreparation:
    rows: tuple[Mapping[str, Any], ...]
    context: L0ThirdBspContext
    by_idx: Mapping[int, Mapping[str, Any]]
    proof_cache: Any
    endpoint_policy: str
    directional_head: bool
    allow_single_center_one_sided_directional_endpoint: bool
    raw_graph: bytes
    qualification: bytes
    pre_barrier_snapshot: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class _IndependentAuditCompletionOwner:
    # Only the auditor creates this owner, before any independently built
    # candidate can warm its initially empty endpoint proof table.
    rows: Any
    context: Any
    by_idx: Any
    proof_cache: Any
    base_level: str


def _new_independent_audit_cache(binding, verified_full_rebaseline, share_level_preparation):
    return {
        "binding": binding,
        "verified_full_rebaseline": verified_full_rebaseline,
        "share_level_preparation": share_level_preparation,
        "graphs": {},
        "replay_graph_validations": {},
        "replay_digest_validation_work": {},
        "raw_graphs": {},
        "raw_graph_bytes": 0,
        "preparation_graphs": {},
        "preparation_graph_bytes": 0,
        "preparation_graph_hits": {},
        "preparation_graph_misses": {},
        "preparation_graph_bypasses": {},
        "completion_graphs": {},
        "completion_graph_bytes": 0,
        "completion_graph_work": {},
        "receipts": {},
        "receipt_bytes": 0,
        "receipt_hits": 0,
        "receipt_misses": 0,
        "shared_graph_preparation_hits": 0,
        "v70_bsp_memo": {},
        "v70_anchor_replay_cache": {},
        "v70_verified_unit_audits": {},
        "v70_rebuilt_anchor_additions": {},
        "v70_prefix_contexts": {},
    }


@contextmanager
def use_independent_audit_replay_cache(
    *, binding: str, verified_full_rebaseline: tuple[str, str, str] | None = None,
    share_level_preparation: bool = False,
):
    """Reuse only independently computed graphs within one immutable build."""
    token = _AUDIT_REPLAY_CACHE.set(_new_independent_audit_cache(
        binding, verified_full_rebaseline, share_level_preparation,
    ))
    try:
        yield
    finally:
        _AUDIT_REPLAY_CACHE.reset(token)


@contextmanager
def use_independent_window_audit_cache():
    """Keep bounded upper-window audits from evicting formal-level receipts."""
    formal = _AUDIT_REPLAY_CACHE.get()
    if formal is None:
        yield
        return
    windows = formal.get("window_audit_cache")
    if windows is None:
        windows = _new_independent_audit_cache(
            formal["binding"],
            formal["verified_full_rebaseline"],
            formal["share_level_preparation"],
        )
        formal["window_audit_cache"] = windows
    token = _AUDIT_REPLAY_CACHE.set(windows)
    try:
        yield
    finally:
        _AUDIT_REPLAY_CACHE.reset(token)


def independent_audit_cache_work():
    """Report actual independent builds separately for formal levels and windows."""
    formal = _AUDIT_REPLAY_CACHE.get()
    if formal is None:
        return {}
    return {
        name: {
            "builds": dict(cache.get("builds_by_level") or {}),
            "seconds": {
                level: round(seconds, 6)
                for level, seconds in (cache.get("seconds_by_level") or {}).items()
            },
            "receipt_hits": cache.get("receipt_hits", 0),
            "receipt_misses": cache.get("receipt_misses", 0),
            "preparation_graph_hits": dict(cache.get("preparation_graph_hits") or {}),
            "preparation_graph_misses": dict(cache.get("preparation_graph_misses") or {}),
            "preparation_graph_bypasses": dict(cache.get("preparation_graph_bypasses") or {}),
            "preparation_graph_bytes": cache.get("preparation_graph_bytes", 0),
            "completion_graph_work": dict(cache.get("completion_graph_work") or {}),
            "completion_graph_bytes": cache.get("completion_graph_bytes", 0),
            "replay_digest_validation_work": dict(cache.get("replay_digest_validation_work") or {}),
            "replay_graph_validation_entries": sum(
                value is not None for value in (cache.get("replay_graph_validations") or {}).values()
            ),
        }
        for name, cache in (
            ("formal", formal),
            ("window", formal.get("window_audit_cache") or {}),
        )
    }


def independent_bsp_prefix_matches() -> dict | None:
    cache = _AUDIT_REPLAY_CACHE.get()
    return cache.setdefault("bsp_prefix_matches", {}) if cache is not None else None


def run_in_fresh_context_with_independent_audit_replay_cache(
    callback: Any,
    /,
    *args: Any,
    **kwargs: Any,
) -> Any:
    """Run isolated work while retaining only independent audit graphs.

    Classifier, search, frontier, and proof ContextVars deliberately remain at
    their defaults in the fresh context.  A new graph mapping prevents cache
    hits, misses, and LRU reordering from mutating the caller's cache scope.
    Graph values are independently reconstructed audit facts and receipts are
    immutable byte snapshots.  Fresh mappings prevent inner cache activity
    from mutating either outer cache.
    """
    context = Context()
    cache = _AUDIT_REPLAY_CACHE.get()
    if cache is not None:
        snapshot = {
            "binding": cache["binding"],
            "bsp_prefix_matches": dict(cache.get("bsp_prefix_matches", {})),
            "verified_full_rebaseline": cache.get("verified_full_rebaseline"),
            "share_level_preparation": cache.get("share_level_preparation", False),
            "graphs": dict(cache["graphs"]),
            "replay_graph_validations": dict(cache.get("replay_graph_validations") or {}),
            "replay_digest_validation_work": {},
            "raw_graphs": dict(cache["raw_graphs"]),
            "raw_graph_bytes": int(cache["raw_graph_bytes"]),
            "preparation_graphs": dict(cache.get("preparation_graphs") or {}),
            "preparation_graph_bytes": int(cache.get("preparation_graph_bytes", 0)),
            "preparation_graph_hits": {},
            "preparation_graph_misses": {},
            "preparation_graph_bypasses": {},
            "completion_graphs": dict(cache.get("completion_graphs") or {}),
            "completion_graph_bytes": int(cache.get("completion_graph_bytes", 0)),
            "completion_graph_work": {},
            "receipts": dict(cache["receipts"]),
            "receipt_bytes": int(cache["receipt_bytes"]),
            "receipt_hits": 0,
            "receipt_misses": 0,
            "shared_graph_preparation_hits": 0,
            "v70_bsp_memo": dict(cache.get("v70_bsp_memo") or {}),
            "v70_anchor_replay_cache": dict(cache.get("v70_anchor_replay_cache") or {}),
            "v70_verified_unit_audits": dict(cache.get("v70_verified_unit_audits") or {}),
            "v70_rebuilt_anchor_additions": dict(cache.get("v70_rebuilt_anchor_additions") or {}),
            "v70_prefix_contexts": dict(cache.get("v70_prefix_contexts") or {}),
        }
        context.run(_AUDIT_REPLAY_CACHE.set, snapshot)
    return context.run(callback, *args, **kwargs)


def _build_independent_audit_raw_candidates(
    domain_rows: Sequence[Mapping[str, Any]],
    *,
    endpoint_policy: str,
    third_bsp_context: L0ThirdBspContext,
    start_offsets: Sequence[int] | None,
    end_limits: Mapping[int, int] | None,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    proof_cache: Any,
    candidate_builder: Any,
    physical_segments: Sequence[Mapping[str, Any]],
    base_level: str,
    retained_source_edges: Sequence[Mapping[str, Any]],
    domain_start_seg_idx: int,
    domain_end_seg_idx: int,
    enforce_directional_head: bool,
    allow_single_center_one_sided_directional_endpoint: bool,
) -> tuple[dict[int, list[dict[str, Any]]], dict[str, Any]]:
    """Reuse only a byte-isolated raw graph inside one independent audit scope."""
    cache = _AUDIT_REPLAY_CACHE.get()
    key = None
    if cache is not None and type(third_bsp_context) is L0ThirdBspContext:
        from .l0_whole_priority import RULE_VERSION, _V28EndpointProofCache

        try:
            eligible = bool(
                type(proof_cache) is _V28EndpointProofCache
                and proof_cache.third_bsp_context is third_bsp_context
                and proof_cache.segment_by_idx is segment_by_idx
                and (
                    start_offsets is None
                    or (
                        type(start_offsets) in (list, tuple)
                        and all(type(value) is int for value in start_offsets)
                    )
                )
                and (
                    end_limits is None
                    or (
                        isinstance(end_limits, Mapping)
                        and all(
                            type(start) is int and type(end) is int
                            for start, end in end_limits.items()
                        )
                    )
                )
                and all(
                    row.get("idx") is not None
                    and segment_by_idx.get(int(row["idx"])) is row
                    for row in domain_rows
                )
            )
            if eligible:
                identity = {
                    "binding": cache["binding"],
                    "rule_version": RULE_VERSION,
                    "builder": {
                        "module": getattr(candidate_builder, "__module__", None),
                        "qualname": getattr(candidate_builder, "__qualname__", None),
                        "process_identity": id(candidate_builder),
                    },
                    "endpoint_policy": endpoint_policy,
                    "domain_rows": domain_rows,
                    "physical_segments": physical_segments,
                    "base_level": base_level,
                    "retained_source_edges": retained_source_edges,
                    "domain_start_seg_idx": domain_start_seg_idx,
                    "domain_end_seg_idx": domain_end_seg_idx,
                    "enforce_directional_head": enforce_directional_head,
                    "allow_single_center_one_sided_directional_endpoint": (
                        allow_single_center_one_sided_directional_endpoint
                    ),
                    "third_bsp_rows": third_bsp_context.rows,
                    "third_bsp_protect_origin_prefix": (
                        third_bsp_context.protect_origin_prefix
                    ),
                    "segment_by_idx": sorted(
                        (int(index), row)
                        for index, row in segment_by_idx.items()
                    ),
                    "proof_source_signature": proof_cache.source_signature,
                    "start_offsets": None if start_offsets is None else tuple(start_offsets),
                    "end_limits": (
                        None
                        if end_limits is None
                        else sorted(
                            (int(start), int(end))
                            for start, end in end_limits.items()
                        )
                    ),
                    "fixed_flags": {
                        "use_nine_shortcut": True,
                        "apply_third_bsp_gate": True,
                        "apply_reverse_origin_gate": False,
                    },
                }
                key = hashlib.sha256(json.dumps(
                    identity,
                    sort_keys=True,
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                ).encode("utf-8")).hexdigest()
        except (TypeError, ValueError, KeyError, OverflowError):
            # Unknown or non-canonical audit inputs retain the original call.
            key = None
        if key is not None and key in cache["raw_graphs"]:
            serialized = cache["raw_graphs"].pop(key)
            cache["raw_graphs"][key] = serialized
            try:
                return marshal.loads(serialized)
            except (EOFError, TypeError, ValueError):
                del cache["raw_graphs"][key]
                cache["raw_graph_bytes"] -= len(serialized)

    result = candidate_builder(
        domain_rows,
        endpoint_policy=endpoint_policy,
        third_bsp_context=third_bsp_context,
        use_nine_shortcut=True,
        apply_third_bsp_gate=True,
        _start_offsets=None if start_offsets is None else tuple(start_offsets),
        _end_limits=end_limits,
        _apply_reverse_origin_gate=False,
        _segment_by_idx=segment_by_idx,
        _v28_proof_cache=proof_cache,
        allow_single_center_one_sided_directional_endpoint=(
            allow_single_center_one_sided_directional_endpoint
        ),
    )
    if cache is not None and key is not None:
        try:
            serialized = marshal.dumps(result, 4)
        except (TypeError, ValueError):
            return result
        size = len(serialized)
        if size <= _AUDIT_RAW_CACHE_MAX_BYTES:
            raw_graphs = cache["raw_graphs"]
            while raw_graphs and (
                len(raw_graphs) >= _AUDIT_RAW_CACHE_MAX_GRAPHS
                or int(cache["raw_graph_bytes"]) + size
                > _AUDIT_RAW_CACHE_MAX_BYTES
            ):
                old_key = next(iter(raw_graphs))
                old_serialized = raw_graphs.pop(old_key)
                cache["raw_graph_bytes"] -= len(old_serialized)
            raw_graphs[key] = serialized
            cache["raw_graph_bytes"] += size
    return result


def _high(row: Mapping[str, Any]) -> float:
    return float(row.get("high", max(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))))


def _low(row: Mapping[str, Any]) -> float:
    return float(row.get("low", min(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))))


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("dir") or row.get("direction") or "").lower()
    if value in {"up", "down"}:
        return value
    return "up" if float(row.get("p2", 0.0)) >= float(row.get("p1", 0.0)) else "down"


def _normalize_audit_center_boundaries(
    centers: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Make shared center-boundary leaves unambiguous for the audit.

    The rescan records the first post-center segment as ``leave_seg_idx``.
    When the next center starts on that same segment, the segment is a member
    of the next center, not a display-only leave.  Keep the next-center
    membership authoritative and clear only the conflicting leave metadata so
    the audit, projector, and review page share one disjoint center fact.
    """
    member_union = {
        int(value)
        for center in centers
        for value in center.get("segment_indices") or []
    }
    normalized: list[dict[str, Any]] = []
    for center in centers:
        row = dict(center)
        leave_idx = row.get("leave_seg_idx")
        if leave_idx is not None and int(leave_idx) in member_union:
            row["leave_seg_idx"] = None
            row["leave_reclassified_as_next_center_member"] = True
        leave_values = row.get("leave_segment_indices")
        if isinstance(leave_values, (list, tuple, set)):
            retained = [
                int(value)
                for value in leave_values
                if int(value) not in member_union
            ]
            if len(retained) != len(list(leave_values)):
                row["leave_segment_indices"] = retained
                row["leave_reclassified_as_next_center_member"] = True
        normalized.append(row)
    return normalized


_FORMAL_STRUCTURE_ISSUES = frozenset(
    {
        "walk_segment_indices_not_contiguous",
        "walk_segment_count_lt_3",
        "walk_segment_count_even",
        "center_segment_count_gte_9",
        "entry_contains_complete_center",
        "inter_center_connector_contains_complete_center",
        "terminal_leave_contains_complete_center",
        "connector_only_walk_contains_complete_center",
        "center_dd_gg_overlap",
        INITIAL_EXTREME_OVERLAP_FAILURE,
        "selected_role_witness_mismatch",
        "confirmed_reverse_walk_breaks_origin",
        FORMING_ORIGIN_FAILURE,
        ROLE_FRONTIER_FAILURE,
        "unresolved_upgrade_a_center_gte_9",
        "unresolved_upgrade_b_ggdd_overlap",
        "illegal_segment_count",
        THIRD_BSP_REQUIRED_CUT_UNSATISFIED,
        THIRD_BSP_RETURN_TO_CENTER,
        L1_THIRD_BSP_REQUIRED_CUT,
        L1_THIRD_BSP_RETURN_TO_CENTER,
        "third_bsp_boundary_protection_unverifiable",
    }
)

_ROLE_REPHASE_SOURCE_LAYER = "fallback_conservative_role_rephase"
_ROLE_REPHASE_CENTER_FACTS_FIELD = "l0_role_rephase_center_facts"


def formal_structure_issue_types(unit_audit: Mapping[str, Any]) -> list[str]:
    """Return only the user-defined hard structural failures.

    Endpoint and direction diagnostics remain visible in the audit, but they
    are deliberately not formal L0→L1 blockers.  Keeping this predicate next
    to the audit output prevents the projector and review generator from
    inventing different formal eligibility rules.
    """
    values = [
        *(unit_audit.get("issue_types") or []),
        *(unit_audit.get("structure_violations") or []),
    ]
    return list(
        dict.fromkeys(
            str(value) for value in values if str(value) in _FORMAL_STRUCTURE_ISSUES
        )
    )


def _explicit_role_rephase_centers(
    unit: Mapping[str, Any],
    *,
    indices: list[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[dict[str, Any]] | None:
    """Validate and normalize the narrow explicit-center audit channel."""
    if str(unit.get("source_layer") or "") != _ROLE_REPHASE_SOURCE_LAYER:
        return None
    raw_centers = unit.get(_ROLE_REPHASE_CENTER_FACTS_FIELD)
    if not isinstance(raw_centers, list):
        return None
    if not raw_centers:
        return []
    domain = set(int(value) for value in indices)
    normalized: list[dict[str, Any]] = []
    for position, raw in enumerate(raw_centers):
        if not isinstance(raw, Mapping):
            return None
        center = dict(raw)
        member_values = center.get("member_global_indices") or center.get("segment_indices")
        if not isinstance(member_values, (list, tuple, set)):
            return None
        try:
            members = [int(value) for value in member_values]
        except (TypeError, ValueError):
            return None
        if not members or any(value not in domain or value not in segment_by_idx for value in members):
            return None
        if len(set(members)) != len(members):
            return None
        extensions = center.get("extension_global_indices") or []
        if not isinstance(extensions, (list, tuple, set)):
            return None
        try:
            extension_values = [int(value) for value in extensions]
        except (TypeError, ValueError):
            return None
        if any(value not in domain or value not in segment_by_idx for value in extension_values):
            return None
        center["center_id"] = int(center.get("center_id", position))
        center["segment_indices"] = list(members)
        center["member_global_indices"] = list(members)
        center["extension_global_indices"] = list(extension_values)
        center["segment_count"] = int(len(members))
        center["member_count"] = int(len(members))
        center.setdefault("start_seg_idx", int(members[0]))
        center.setdefault("end_seg_idx", int(members[-1]))
        center.setdefault("start_pos", int(members[0]))
        center.setdefault("end_pos", int(members[-1]))
        normalized.append(center)
    return normalized


def _role_witness_signature(role: Mapping[str, Any]) -> tuple[Any, ...]:
    """Only the chosen roles and geometry, never alternative diagnostics."""
    return (
        tuple((tuple(c.get("core_relative_offsets") or []),
               tuple(c.get("extension_relative_offsets") or []),
               tuple(c.get("member_relative_offsets") or []),
               float(c["zd"]), float(c["zg"]), float(c["dd"]), float(c["gg"]))
              for c in role.get("centers") or []),
        tuple((int(r["relative_offset"]), str(r["role"]), r.get("center_id"))
              for r in role.get("segment_roles") or []),
        tuple(role.get("connector_relative_offsets") or []),
        tuple(role.get("terminal_leave_relative_offsets") or []),
    )


def _v2_complete_walk_centers(
    unit: Mapping[str, Any],
    *,
    indices: list[int],
    rows: list[dict[str, Any]],
    policy: str = "legacy",
    third_bsp_context: L0ThirdBspContext | None = None,
    require_single_center: bool = False,
    preserve_non_extreme_front_members: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
    """Map the production v2 role parse into explicit audit center facts.

    ``None`` means the parser could not establish a complete walk.  A valid
    parser result with ``centers=[]`` is intentionally returned as an empty
    list so downstream validation does not rescan connector prices as a
    center.  The conversion uses only the local unit rows and never mutates
    them.
    """
    try:
        role_payload = (
            third_bsp_context.select_role_interpretation(
                rows,
                require_single_center=require_single_center,
                preserve_non_extreme_front_members=(
                    preserve_non_extreme_front_members
                ),
            )
            if policy == "ver9" and third_bsp_context is not None
            else _detect_complete_walk_internal_centers_v2(
                rows,
                policy=policy,
                preserve_non_extreme_front_members=(
                    preserve_non_extreme_front_members
                ),
            )
        )
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    return _v2_centers_from_selected_roles(
        unit, indices=indices, rows=rows, role_payload=role_payload,
    )


def _v2_centers_from_selected_roles(
    unit: Mapping[str, Any], *, indices: list[int], rows: list[dict[str, Any]],
    role_payload: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
    """Map already selected roles to the actual source rows in this parent."""
    if not bool(role_payload.get("valid")):
        return None
    ordered = sorted((dict(row) for row in rows), key=lambda row: int(row["idx"]))
    ordered_indices = [int(row["idx"]) for row in ordered]
    if ordered_indices != [int(value) for value in indices]:
        return None

    def map_offsets(raw: Any) -> list[int] | None:
        if not isinstance(raw, (list, tuple)):
            return []
        mapped: list[int] = []
        for value in raw:
            try:
                offset = int(value)
            except (TypeError, ValueError):
                return None
            if offset < 0 or offset >= len(ordered_indices):
                return None
            mapped.append(offset)
        return list(dict.fromkeys(mapped))

    connector_offsets = map_offsets(role_payload.get("connector_relative_offsets"))
    leave_offsets = map_offsets(role_payload.get("leave_relative_offsets"))
    terminal_leave_offsets = map_offsets(role_payload.get("terminal_leave_relative_offsets"))
    if connector_offsets is None or leave_offsets is None or terminal_leave_offsets is None:
        return None
    leave_offsets = list(dict.fromkeys([*leave_offsets, *terminal_leave_offsets]))

    centers: list[dict[str, Any]] = []
    for center_position, raw_center in enumerate(role_payload.get("centers") or []):
        if not isinstance(raw_center, Mapping):
            return None
        member_offsets = map_offsets(raw_center.get("member_relative_offsets"))
        core_offsets = map_offsets(raw_center.get("core_relative_offsets"))
        extension_offsets = map_offsets(raw_center.get("extension_relative_offsets"))
        if member_offsets is None or core_offsets is None or extension_offsets is None:
            return None
        if not member_offsets or any(
            offset not in member_offsets for offset in (*core_offsets, *extension_offsets)
        ):
            return None
        member_indices = [ordered_indices[offset] for offset in member_offsets]
        core_indices = [ordered_indices[offset] for offset in core_offsets]
        extension_indices = [ordered_indices[offset] for offset in extension_offsets]
        member_rows = [ordered[offset] for offset in member_offsets]
        try:
            zd = float(raw_center["zd"])
            zg = float(raw_center["zg"])
        except (KeyError, TypeError, ValueError):
            return None
        centers.append(
            {
                "center_id": int(center_position),
                "parent_trend_id": int(unit.get("final_unit_id", -1)),
                "start_pos": int(member_offsets[0]),
                "end_pos": int(member_offsets[-1]),
                "start_seg_idx": int(member_indices[0]),
                "end_seg_idx": int(member_indices[-1]),
                "segment_indices": list(member_indices),
                "core_segment_indices": list(core_indices),
                "member_global_indices": list(member_indices),
                "core_member_global_indices": list(core_indices),
                "extension_global_indices": list(extension_indices),
                "connector_global_indices": [ordered_indices[offset] for offset in connector_offsets],
                "leave_global_indices": [ordered_indices[offset] for offset in leave_offsets],
                "segment_count": int(len(member_indices)),
                "member_count": int(len(member_indices)),
                "zd": zd,
                "zg": zg,
                "dd": float(min(_low(row) for row in member_rows)),
                "gg": float(max(_high(row) for row in member_rows)),
                "center_fact_source": (
                    "forming_walk_open_role_observation_v2"
                    if role_payload.get("evidence_scope") == "open_role_observation_only"
                    else "complete_walk_role_parser_v2"
                ),
            }
        )
    return centers, role_payload


def _endpoint_audit(
    unit: Mapping[str, Any],
    rows: list[dict[str, Any]],
    *,
    use_visual_segment_endpoints: bool = False,
    require_relative_terminal_extreme: bool = False,
    prefix3_old_rules_ok: bool = False,
    post3_single_center_exception_facts: Mapping[str, Any] | None = None,
    single_center_one_sided_endpoint_facts: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    from .l0_whole_priority import _prefix3_origin_extension_facts
    direction = str(unit.get("direction") or "")
    row_low = (lambda row: min(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))) if use_visual_segment_endpoints else _low
    row_high = (lambda row: max(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))) if use_visual_segment_endpoints else _high
    block_low = min(row_low(row) for row in rows)
    block_high = max(row_high(row) for row in rows)
    lowest_indices = [int(row["idx"]) for row in rows if abs(row_low(row) - block_low) <= 1e-10]
    highest_indices = [int(row["idx"]) for row in rows if abs(row_high(row) - block_high) <= 1e-10]
    start_price = float(rows[0].get("p1", 0.0))
    end_price = float(rows[-1].get("p2", 0.0))
    if direction == "up":
        start_ok = abs(start_price - block_low) <= 1e-10
        end_ok = abs(end_price - block_high) <= 1e-10
        suggested_start = min(lowest_indices)
        suggested_end = max(highest_indices)
    else:
        start_ok = abs(start_price - block_high) <= 1e-10
        end_ok = abs(end_price - block_low) <= 1e-10
        suggested_start = min(highest_indices)
        suggested_end = max(lowest_indices)

    first_spans_full_range = bool(
        abs(row_low(rows[0]) - block_low) <= 1e-10
        and abs(row_high(rows[0]) - block_high) <= 1e-10
    )
    last_spans_full_range = bool(
        abs(row_low(rows[-1]) - block_low) <= 1e-10
        and abs(row_high(rows[-1]) - block_high) <= 1e-10
    )
    # Independent recomputation from input geometry, never cached candidate
    # flags. Only same-direction p2 extrema after the spanning first seg are
    # compared; its endpoint is also the second seg's p1 and must not leak in.
    comparison_rows = rows[2::2] if len(rows) >= 5 else []
    comparison_prices = [float(row["p2"]) for row in comparison_rows]
    relative_extreme = ((max(comparison_prices) if direction == "up" else min(comparison_prices))
                        if comparison_prices else None)
    relative_ok = relative_extreme is None or abs(end_price - relative_extreme) <= 1e-10
    relative_required = require_relative_terminal_extreme and len(rows) >= 5
    post3_facts = dict(post3_single_center_exception_facts or {})
    post3_exception_ok = bool(post3_facts.get("passed"))
    one_sided_facts = dict(single_center_one_sided_endpoint_facts or {})
    one_sided_exception_ok = bool(one_sided_facts.get("passed"))
    relative_witness = {
        "required": relative_required,
        "basis": "post_first_same_direction_p2",
        "excluded_first_seg_idx": int(rows[0]["idx"]),
        "comparison_seg_indices": [int(row["idx"]) for row in comparison_rows],
        "comparison_prices": comparison_prices,
        "directional_extreme_price": relative_extreme,
        "extreme_seg_indices": [int(row["idx"]) for row in comparison_rows
                                if abs(float(row["p2"]) - relative_extreme) <= 1e-10],
        "end_is_relative_extreme": relative_ok,
    }
    allowed_first_exception = bool(
        (not relative_required or relative_ok or post3_exception_ok)
        and len(rows) >= 5
        and first_spans_full_range
        and start_ok
        and not end_ok
    )
    allowed_last_exception = bool(
        len(rows) >= 5
        and last_spans_full_range
        and end_ok
        and not start_ok
    )
    allowed_exception = bool(
        allowed_first_exception or allowed_last_exception
        or one_sided_exception_ok
    )
    prefix3_facts = _prefix3_origin_extension_facts(
        rows, 0, len(rows) - 1, base3_old_rules_ok=prefix3_old_rules_ok,
    )
    if len(rows) < 5:
        status = "short_walk_not_required"
    elif start_ok and end_ok:
        status = "strict_both_endpoints"
    elif post3_exception_ok and not relative_ok:
        status = "allowed_post3_single_center_endpoint_exception"
    elif one_sided_exception_ok:
        status = "allowed_single_center_one_sided_directional_endpoint"
    elif allowed_first_exception:
        status = "allowed_first_segment_full_range_exception"
    elif allowed_last_exception:
        status = "allowed_last_segment_full_range_exception"
    elif prefix3_facts["passed"]:
        status = "allowed_prefix3_origin_extension"
    else:
        status = "endpoint_extreme_violation"
    # Preserve the original admission failure as primary diagnostic. The new
    # gate only narrows candidates which previously passed that endpoint gate.
    if (relative_required and not relative_ok and not post3_exception_ok
            and not one_sided_exception_ok
            and (start_ok and end_ok or first_spans_full_range
                 or last_spans_full_range or prefix3_facts["passed"])):
        status = "relative_terminal_extreme_violation"
    endpoint_channel = (
        "strict_both_endpoints"
        if start_ok and end_ok
        else "post3_single_center_endpoint_extension"
        if post3_exception_ok and not relative_ok
        else "single_center_one_sided_directional_endpoint"
        if one_sided_exception_ok
        else "first_segment_full_range"
        if allowed_first_exception
        else "last_segment_full_range"
        if allowed_last_exception
        else "prefix3_origin_extension"
        if prefix3_facts["passed"]
        else "three_segment_old_rules"
        if len(rows) < 5
        else "rejected"
    )
    return {
        "status": status,
        "endpoint_admission_channel": endpoint_channel,
        "prefix3_origin_extension_used": bool(
            endpoint_channel == "prefix3_origin_extension"
        ),
        "prefix3_origin_extension_audit": prefix3_facts,
        "relative_terminal_audit": relative_witness,
        "post3_single_center_endpoint_exception_audit": post3_facts,
        "single_center_one_sided_directional_endpoint_audit": one_sided_facts,
        "first_segment_spans_full_range": first_spans_full_range,
        "last_segment_spans_full_range": last_spans_full_range,
        "start_is_strict_extreme": bool(start_ok),
        "end_is_strict_extreme": bool(end_ok),
        "allowed_exception": bool(allowed_exception),
        "allowed_first_segment_full_range_exception": bool(allowed_first_exception),
        "allowed_last_segment_full_range_exception": bool(allowed_last_exception),
        "block_low": float(block_low),
        "block_high": float(block_high),
        "lowest_segment_indices": lowest_indices,
        "highest_segment_indices": highest_indices,
        "suggested_start_extreme_seg_idx": int(suggested_start),
        "suggested_end_extreme_seg_idx": int(suggested_end),
        "start_shift_segments": int(suggested_start - int(unit["start_seg_idx"])),
        "end_shift_segments": int(suggested_end - int(unit["end_seg_idx"])),
        "extreme_basis": "visual_p1_p2_endpoints" if use_visual_segment_endpoints else "segment_high_low_range",
    }



def _build_v27_completion_audit_replay(
    segments: Sequence[Mapping[str, Any]],
    *,
    replay_start_seg_idx: int,
    replay_end_seg_idx: int | None = None,
    domain_start_seg_idx: int,
    endpoint_policy: str,
    third_bsp_context: L0ThirdBspContext,
    retained_source_edges: Sequence[Mapping[str, Any]],
    base_level: str,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    proof_cache: Any = None,
    enforce_directional_head: bool = True,
    enable_terminal_pending_reverse_confirmation: bool = False,
    allow_single_center_one_sided_directional_endpoint: bool = False,
    preparation: _IndependentAuditPreparation | None = None,
) -> dict[str, Any]:
    arguments = dict(
        replay_start_seg_idx=replay_start_seg_idx,
        replay_end_seg_idx=replay_end_seg_idx,
        domain_start_seg_idx=domain_start_seg_idx,
        endpoint_policy=endpoint_policy,
        third_bsp_context=third_bsp_context,
        retained_source_edges=retained_source_edges,
        base_level=base_level,
        segment_by_idx=segment_by_idx,
        proof_cache=proof_cache,
        enforce_directional_head=enforce_directional_head,
        enable_terminal_pending_reverse_confirmation=(
            enable_terminal_pending_reverse_confirmation
        ),
        allow_single_center_one_sided_directional_endpoint=(
            allow_single_center_one_sided_directional_endpoint
        ),
    )
    cache = _AUDIT_REPLAY_CACHE.get()
    key = None
    validated = None
    if cache is not None and type(third_bsp_context) is L0ThirdBspContext:
        identity = {
            name: value for name, value in arguments.items()
            if name not in {"third_bsp_context", "proof_cache"}
        }
        identity.update(
            binding=cache["binding"],
            segments=segments,
            third_bsp_rows=third_bsp_context.rows,
            third_bsp_protect_origin_prefix=(
                third_bsp_context.protect_origin_prefix
            ),
        )
        # A graph hit still encodes and hashes every current input. Only the
        # discarded second JSON encoding can reuse an earlier successful
        # validation of these same complete typed bytes.
        probe = _independent_replay_validation_probe(identity)
        work = cache["replay_digest_validation_work"]
        if probe is None:
            # An observed encoder/runtime change revokes the old validation,
            # even if its Python attributes are subsequently restored. Keep
            # only the provenance that this graph really was built here.
            revoked = sum(value is not None for value in cache["replay_graph_validations"].values())
            for graph_key in cache["replay_graph_validations"]:
                cache["replay_graph_validations"][graph_key] = None
            work["environment_invalidations"] = work.get("environment_invalidations", 0) + revoked
        prior = cache["replay_graph_validations"].get(probe[0]) if probe is not None else None
        if (probe is not None and probe[0] in cache["graphs"]
                and prior is not None and prior[0] == probe[1]
                and probe[2] <= prior[1]):
            key = probe[0]
            work["hits"] = work.get("hits", 0) + 1
        else:
            if probe is None:
                reason = "probe_bypasses"
            elif prior is not None and prior[0] == probe[1] and probe[2] > prior[1]:
                reason = "deeper_stack_fallbacks"
            else:
                reason = "unverified_or_changed_environment"
            work[reason] = work.get(reason, 0) + 1
            work["helper_calls"] = work.get("helper_calls", 0) + 1
            key = (_independent_audit_replay_digest(identity) if probe is None
                   else _independent_replay_digest_from_encoding(identity, probe[3]))
            after = _independent_replay_validation_environment() if probe is not None else None
            if (probe is not None and probe[0] is not None and key == probe[0] and after is not None
                    and after[0] == probe[1] and after[1] <= probe[2]):
                validated = (probe[1], probe[2])
        if key is not None and key in cache["graphs"]:
            graphs = cache["graphs"]
            replay = graphs.pop(key)
            graphs[key] = replay
            if validated is not None and key in cache["replay_graph_validations"]:
                # This remains an actually built graph. A new successful
                # validation can refresh its environment or deeper-stack proof.
                cache["replay_graph_validations"][key] = validated
            return replay
    if preparation is not None:
        arguments["preparation"] = preparation
    replay = _compute_v27_completion_audit_replay(segments, **arguments)
    if cache is not None and key is not None:
        graphs = cache["graphs"]
        # A joint V53 build revisits unchanged audited graphs across the
        # native, R2 and independent R3 searches.  Four entries caused a
        # deterministic eviction cycle before those identical inputs were
        # revisited.  Keep a small LRU working set while retaining the same
        # immutable-build lifetime and exact content-bound key.
        if len(graphs) >= _AUDIT_REPLAY_CACHE_MAX_GRAPHS:
            evicted = next(iter(graphs))
            del graphs[evicted]
            cache["replay_graph_validations"].pop(evicted, None)
        graphs[key] = replay
        if validated is not None and type(replay) is dict:
            cache["replay_graph_validations"][key] = validated
            work["stored"] = work.get("stored", 0) + 1
    return replay


def _build_v27_audit_candidate_graphs(
    replay_rows: Sequence[Mapping[str, Any]],
    *,
    endpoint_policy: str,
    third_bsp_context: L0ThirdBspContext,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    proof_cache: Any,
    allow_reverse_origin_gate: bool,
    candidate_builder: Any,
    reverse_origin_filter: Any,
    allow_single_center_one_sided_directional_endpoint: bool,
    prepared_raw_graph: dict[int, list[dict[str, Any]]] | None = None,
) -> tuple[dict[int, list[dict[str, Any]]], dict[int, list[dict[str, Any]]]]:
    """Build the complete raw graph once, then derive the gated view."""
    if prepared_raw_graph is None:
        raw_graph, _raw_diagnostics = candidate_builder(
            replay_rows,
            endpoint_policy=endpoint_policy,
            third_bsp_context=third_bsp_context,
            apply_third_bsp_gate=True,
            _apply_reverse_origin_gate=False,
            _segment_by_idx=segment_by_idx,
            _v28_proof_cache=proof_cache,
            allow_single_center_one_sided_directional_endpoint=(
                allow_single_center_one_sided_directional_endpoint
            ),
        )
    else:
        # Head gating changes the outer view, while the independent raw
        # preparation must remain available to both checks.
        raw_graph = dict(prepared_raw_graph)
    if allow_reverse_origin_gate:
        selection_baseline_graph, _origin_rejections = reverse_origin_filter(
            replay_rows, raw_graph
        )
    else:
        # The two views are filtered independently below. Preserve every empty
        # start key and copy candidate dictionaries so strict mode cannot make
        # the raw graph follow a selection-only edit by alias.
        selection_baseline_graph = {
            int(start): [dict(candidate) for candidate in options]
            for start, options in raw_graph.items()
        }
    return selection_baseline_graph, raw_graph


try:
    from ._candidate_binding import plain_audit_input as _native_plain_audit_input
except (ImportError, OSError):
    _native_plain_audit_input = None

_AUDIT_INPUT_PROOF = _native_plain_audit_input
_INDEPENDENT_GRAPH_NATIVE_ISFINITE = isfinite
_INDEPENDENT_GRAPH_NATIVE_ISFINITE_VERIFIED = (
    type(isfinite) is BuiltinFunctionType
    and isfinite.__module__ == "math"
    and isfinite.__name__ == "isfinite"
)


def _plain_independent_graph_cache_value(value: Any, *, json_keys: bool = False) -> bool:
    """Validate every typed value while queueing containers instead of leaves.

    The normal lane consists only of exact builtins. Native finite checks and
    type-identity reads have no user callbacks, so this lane can visit those
    values in batches. Unknown types, non-bool/JSON mode and replaced finite
    helpers retain the original traversal, short-circuit and callback order.
    No value, cache key, graph proof or scope is omitted or memoized here.
    """
    if (json_keys is not False or not _INDEPENDENT_GRAPH_NATIVE_ISFINITE_VERIFIED
            or isfinite is not _INDEPENDENT_GRAPH_NATIVE_ISFINITE):
        return _plain_independent_graph_cache_value_legacy(value, json_keys=json_keys)
    # A positive native proof covers every dict key, value and nested
    # container. Keep legacy handling of callbacks and exceptions on misses.
    # No proof is cached. The exact typed digest is still built separately.
    if (_native_plain_audit_input is not None
            and _native_plain_audit_input is _AUDIT_INPUT_PROOF
            and _native_plain_audit_input(value)):
        return True
    pending = [(value,)]
    visited: set[int] = set()
    invalid_float = False
    while pending:
        for item in pending.pop():
            kind = type(item)
            if item is None or kind is bool or kind is int or kind is str or kind is bytes:
                continue
            if kind is float:
                if not isfinite(item):
                    # Keep scanning for unusual types before returning False.
                    # A legacy metaclass callback elsewhere may affect its own
                    # original short-circuit path; replay that path unchanged.
                    invalid_float = True
                continue
            if kind is not dict and kind is not list and kind is not tuple and kind is not frozenset:
                return _plain_independent_graph_cache_value_legacy(value, json_keys=json_keys)
            identity = id(item)
            if identity in visited:
                continue
            visited.add(identity)
            if kind is dict:
                if not all(type(key) is str for key in item):
                    pending.append(item.keys())
                pending.append(item.values())
            else:
                pending.append(item)
    return not invalid_float


def _plain_independent_graph_cache_value_legacy(value: Any, *, json_keys: bool = False) -> bool:
    """Accept typed builtins, optionally limited to the older JSON-shaped lane."""
    pending = [value]
    visited = set()
    while pending:
        item = pending.pop()
        kind = type(item)
        if item is None or kind in (bool, int, str) or (kind is bytes and not json_keys):
            continue
        if kind is float:
            if not isfinite(item):
                return False
            continue
        if kind not in (dict, list, tuple) and not (kind is frozenset and not json_keys):
            return False
        identity = id(item)
        if identity in visited:
            continue
        visited.add(identity)
        if kind is dict:
            # Exact string keys are already valid in both lanes. Avoid queuing
            # and checking them a second time, while mixed/custom keys retain
            # the original validation and stack order. Non-bool mode flags
            # also keep their original truth-value calls and side effects.
            if type(json_keys) is not bool or not all(type(key) is str for key in item):
                if json_keys and any(
                    key is not None and type(key) not in (bool, int, float, str)
                    for key in item
                ):
                    return False
                pending.extend(item.keys())
            pending.extend(item.values())
        else:
            pending.extend(item)
    return True


def _independent_audit_replay_digest(value: Any) -> str | None:
    """Hash the complete typed value without a Python validation-tree walk.

    The C marshal encoder rejects the old lane's builtin subclasses. The C
    JSON encoder then checks finite numbers and JSON-shaped keys/containers;
    its text is discarded, and the original typed marshal bytes form the key.
    A successful version-2 marshal has already excluded recursive containers,
    so the JSON validation need not track circular references a second time.
    Unsupported values and encoder failures retain the original digest path.
    This key is request-local, never an external source fingerprint.
    """
    try:
        encoded = marshal.dumps(value, 2)
    except (TypeError, ValueError, OverflowError, RecursionError):
        encoded = None
    return _independent_replay_digest_from_encoding(value, encoded)


def _independent_replay_digest_from_encoding(value: Any, encoded: bytes | None) -> str | None:
    # Keeping the one actual encoding lets cache misses preserve side effects
    # of unsupported values instead of serializing them a second time.
    if encoded is not None:
        try:
            json.dumps(
                value, allow_nan=False, check_circular=False, ensure_ascii=False,
                separators=(",", ":"),
            )
        except (TypeError, ValueError, OverflowError, RecursionError):
            pass
        else:
            return "typed-marshal-v2:" + hashlib.sha256(encoded).hexdigest()
    from .classifier_candidate_graph_cache import _fast_canonical_digest

    return _fast_canonical_digest(value)


# Positive validation receipts only apply to this unchanged stdlib encoder
# implementation. Keep strong references so replaced callable IDs cannot be
# recycled into a previously trusted environment.
_AUDIT_REPLAY_VALIDATION_MODULES = (marshal, hashlib, json, json.encoder, sys)
_AUDIT_REPLAY_VALIDATION_COMPONENTS = (
    marshal.dumps, hashlib.sha256, json.dumps, json.JSONEncoder,
    json.JSONEncoder.__init__, json.JSONEncoder.encode,
    json.JSONEncoder.iterencode, json.JSONEncoder.default,
    json.encoder.c_make_encoder, json.encoder.encode_basestring,
    sys.getrecursionlimit, getattr(sys, "get_int_max_str_digits", None), sys._getframe,
)
_AUDIT_REPLAY_VALIDATION_ENCODER_ITEMS = tuple(json.JSONEncoder.__dict__.items())
_AUDIT_REPLAY_VALIDATION_ENCODER_MRO = json.JSONEncoder.__mro__
_AUDIT_REPLAY_VALIDATION_CODES = tuple(
    getattr(component, "__code__", None)
    for component in _AUDIT_REPLAY_VALIDATION_COMPONENTS
)
_AUDIT_REPLAY_VALIDATION_DEFAULTS = marshal.dumps(tuple(
    (getattr(component, "__defaults__", None), getattr(component, "__kwdefaults__", None))
    for component in _AUDIT_REPLAY_VALIDATION_COMPONENTS
), 2)
_AUDIT_REPLAY_VALIDATION_DIGEST = _independent_audit_replay_digest
_AUDIT_REPLAY_VALIDATION_DIGEST_CODE = _independent_audit_replay_digest.__code__
_AUDIT_REPLAY_VALIDATION_FINISH = _independent_replay_digest_from_encoding
_AUDIT_REPLAY_VALIDATION_FINISH_CODE = _independent_replay_digest_from_encoding.__code__


def _independent_replay_validation_environment() -> tuple[Any, int] | None:
    """Bind validation to unchanged encoders, number limits and stack space.

    Only normal Python audit callers use this positive shortcut. Deeper calls
    must successfully run the original validator before gaining their own
    receipt; this is not a claim about arbitrary external C/audit hooks.
    """
    if (any(current is not original for current, original in zip(
            (marshal, hashlib, json, json.encoder, sys), _AUDIT_REPLAY_VALIDATION_MODULES))
            or _independent_audit_replay_digest is not _AUDIT_REPLAY_VALIDATION_DIGEST
            or _independent_audit_replay_digest.__code__ is not _AUDIT_REPLAY_VALIDATION_DIGEST_CODE
            or _independent_replay_digest_from_encoding is not _AUDIT_REPLAY_VALIDATION_FINISH
            or _independent_replay_digest_from_encoding.__code__ is not _AUDIT_REPLAY_VALIDATION_FINISH_CODE
            or json.__dict__.get("JSONEncoder") is not _AUDIT_REPLAY_VALIDATION_COMPONENTS[3]):
        return None
    encoder = _AUDIT_REPLAY_VALIDATION_COMPONENTS[3]
    if (encoder.__mro__ is not _AUDIT_REPLAY_VALIDATION_ENCODER_MRO
            or len(encoder.__dict__) != len(_AUDIT_REPLAY_VALIDATION_ENCODER_ITEMS)
            or any(encoder.__dict__.get(name) is not value
                   for name, value in _AUDIT_REPLAY_VALIDATION_ENCODER_ITEMS)):
        return None
    current = (
        marshal.__dict__.get("dumps"), hashlib.__dict__.get("sha256"),
        json.__dict__.get("dumps"), encoder,
        encoder.__dict__.get("__init__"), encoder.__dict__.get("encode"),
        encoder.__dict__.get("iterencode"), encoder.__dict__.get("default"),
        json.encoder.__dict__.get("c_make_encoder"), json.encoder.__dict__.get("encode_basestring"),
        sys.__dict__.get("getrecursionlimit"), sys.__dict__.get("get_int_max_str_digits"),
        sys.__dict__.get("_getframe"),
    )
    if any(value is not original for value, original in zip(current, _AUDIT_REPLAY_VALIDATION_COMPONENTS)):
        return None
    if any(getattr(value, "__code__", None) is not code
           for value, code in zip(current, _AUDIT_REPLAY_VALIDATION_CODES)):
        return None
    defaults = tuple((getattr(value, "__defaults__", None), getattr(value, "__kwdefaults__", None))
                     for value in current)
    try:
        if (not _plain_independent_graph_cache_value(defaults)
                or marshal.dumps(defaults, 2) != _AUDIT_REPLAY_VALIDATION_DEFAULTS):
            return None
        # Temporarily replacing __new__ can leave a CPython constructor
        # slot changed even after its class dictionary has been restored.
        # Exercise the original fixed-argument constructor without reading
        # any source; its failure must still reach the original fallback.
        encoder(skipkeys=False, ensure_ascii=False, check_circular=False,
                allow_nan=False, sort_keys=False, indent=None,
                separators=(",", ":"), default=None)
        environment = ("stdlib_json_validation_v1", sys.getrecursionlimit(),
                       sys.get_int_max_str_digits() if current[11] is not None else 0)
        frame = sys._getframe()
        depth = 0
        while frame is not None:
            depth += 1
            frame = frame.f_back
        return environment, depth
    except Exception:
        # Environment probing is speculative; the original validator still
        # owns source errors and unsupported runtime behavior.
        return None


def _independent_replay_validation_probe(value: Any) -> tuple[str | None, Any, int, bytes | None] | None:
    environment = _independent_replay_validation_environment()
    if environment is None:
        return None
    try:
        encoded = marshal.dumps(value, 2)
    except (TypeError, ValueError, OverflowError, RecursionError):
        return None, environment[0], environment[1], None
    return ("typed-marshal-v2:" + hashlib.sha256(encoded).hexdigest(),
            environment[0], environment[1], encoded)


def _independent_preparation_graph_key(
    cache: Mapping[str, Any], *, kind: str, replay_rows: Any, raw_graph: Any,
    q0_graph: Any, retained_local_edges: Any, third_bsp_context: Any,
    segment_by_idx: Any, proof_cache: Any, builder: Any,
    policy_identity: Any = None,
) -> str | None:
    """Bind an independently built graph to every source and qualification input.

    The local proof memo is included because it is read by the endpoint gate.
    No classifier receipt, selected path, or final-unit pass flag is reused.
    A live read collector must execute the original function to record reads.
    """
    from dataclasses import asdict
    from .l0_whole_priority import (
        _V28EndpointProofCache, rule_configuration, selected_endpoint_policy,
    )

    if (
        not cache.get("share_level_preparation")
        or type(third_bsp_context) is not L0ThirdBspContext
        or type(proof_cache) is not _V28EndpointProofCache
        or proof_cache.third_bsp_context is not third_bsp_context
        or proof_cache.segment_by_idx is not segment_by_idx
        or type(replay_rows) not in (list, tuple)
        or type(segment_by_idx) is not dict
        or type(raw_graph) is not dict
    ):
        return None
    read_index = getattr(third_bsp_context, "_bsp_reads", None)
    if read_index is not None and getattr(read_index, "collector", None) is not None:
        return None
    if any(
        type(row) is not dict or type(row.get("idx")) is not int
        or segment_by_idx.get(row["idx"]) is not row
        for row in replay_rows
    ):
        return None
    # Resolve runtime configuration outside the serialization fallback: invalid
    # configuration must still raise rather than silently finding an old entry.
    configuration = rule_configuration()
    profile = asdict(resolve_endpoint_rule_profile(selected_endpoint_policy()))
    # Every row in replay_rows has already been verified to be the exact dict
    # object stored at segment_by_idx[row["idx"]], so binding its ordered idx
    # sequence plus segment_by_idx encodes the identical content without
    # validating and marshaling the same row dicts three times.
    replay_row_refs = ("by_idx_refs", tuple(row["idx"] for row in replay_rows))
    context_rows = third_bsp_context.rows
    if (
        type(context_rows) in (list, tuple)
        and all(
            type(row) is dict and type(row.get("idx")) is int
            and segment_by_idx.get(row["idx"]) is row
            for row in context_rows
        )
    ):
        context_rows_identity: Any = (
            "by_idx_refs", tuple(row["idx"] for row in context_rows)
        )
    else:
        context_rows_identity = ("raw_rows", context_rows)
    identity = (
        "independent_audit_preparation_v1", cache["binding"], kind,
        configuration, profile,
        (getattr(builder, "__module__", None),
         getattr(builder, "__qualname__", None), id(builder)),
        replay_row_refs, raw_graph, q0_graph, retained_local_edges,
        policy_identity,
        context_rows_identity, third_bsp_context.protect_origin_prefix,
        third_bsp_context.position_by_idx, segment_by_idx,
        proof_cache.source_signature, proof_cache.proofs,
    )
    if not _plain_independent_graph_cache_value(identity):
        return None
    try:
        # Version 2 preserves builtin value types without encoding sharing of
        # input object identities. Dict order differences can only cause misses.
        return hashlib.sha256(marshal.dumps(identity, 2)).hexdigest()
    except (TypeError, ValueError, OverflowError, RecursionError):
        return None


def _reuse_independent_preparation_graph(
    *, kind: str, replay_rows: Any, raw_graph: Any, q0_graph: Any = None,
    retained_local_edges: Any = frozenset(), third_bsp_context: Any,
    segment_by_idx: Any, proof_cache: Any, builder: Any, build: Any,
    policy_identity: Any = None,
) -> Any:
    """Memoize only independently computed results, with bounded byte storage."""
    cache = _AUDIT_REPLAY_CACHE.get()
    key = None
    if cache is not None:
        key = _independent_preparation_graph_key(
            cache, kind=kind, replay_rows=replay_rows, raw_graph=raw_graph,
            q0_graph=q0_graph, retained_local_edges=retained_local_edges,
            third_bsp_context=third_bsp_context, segment_by_idx=segment_by_idx,
            proof_cache=proof_cache, builder=builder,
            policy_identity=policy_identity,
        )
        if key is not None:
            graphs = cache["preparation_graphs"]
            serialized = graphs.pop(key, None)
            if serialized is not None:
                try:
                    result = marshal.loads(serialized)
                except (EOFError, TypeError, ValueError):
                    cache["preparation_graph_bytes"] -= len(serialized)
                else:
                    graphs[key] = serialized
                    counts = cache["preparation_graph_hits"]
                    counts[kind] = counts.get(kind, 0) + 1
                    return result
        counter = "preparation_graph_misses" if key is not None else "preparation_graph_bypasses"
        counts = cache[counter]
        counts[kind] = counts.get(kind, 0) + 1
    # Exceptions propagate, and unsuccessful calls never enter the cache.
    result = build()
    if cache is not None and key is not None:
        try:
            serialized = marshal.dumps(result, 4)
        except (TypeError, ValueError, OverflowError, RecursionError):
            return result
        size = len(serialized)
        if size <= _AUDIT_PREPARATION_CACHE_MAX_BYTES:
            graphs = cache["preparation_graphs"]
            while graphs and (
                len(graphs) >= _AUDIT_PREPARATION_CACHE_MAX_GRAPHS
                or cache["preparation_graph_bytes"] + size > _AUDIT_PREPARATION_CACHE_MAX_BYTES
            ):
                evicted = graphs.pop(next(iter(graphs)))
                cache["preparation_graph_bytes"] -= len(evicted)
            graphs[key] = serialized
            cache["preparation_graph_bytes"] += size
    return result


def _independent_completion_proofs_subset(current: Any, verified: Any) -> bool:
    """Compare complete typed proof values, never just their passed flags."""
    if type(current) is not dict or type(verified) is not dict:
        return False
    if not current:
        return True
    try:
        current_values = []
        verified_values = []
        for key, value in current.items():
            if (type(key) is not tuple or len(key) != 4
                    or type(key[0]) is not int or type(key[1]) is not int
                    or type(key[2]) is not str or type(key[3]) is not bool
                    or key not in verified):
                return False
            current_values.append(value)
            verified_values.append(verified[key])
        if not _plain_independent_graph_cache_value(current_values):
            return False
        return marshal.dumps(current_values, 2) == marshal.dumps(verified_values, 2)
    except (TypeError, ValueError, OverflowError, RecursionError):
        return False


def _independent_completion_graph_key(
    cache, domain, graph, *, owner, cache_allowed, terminal_context,
    terminal_before, boundary_before, candidate_builder, arguments,
):
    from dataclasses import asdict
    from . import l0_whole_priority as whole
    from . import l1_window_dependencies as dependencies
    from . import seeded_candidate_rebuild as seeded

    if (not cache_allowed or not cache.get("share_level_preparation")
            or type(owner) is not _IndependentAuditCompletionOwner
            or type(owner.context) is not L0ThirdBspContext
            or type(owner.proof_cache) is not whole._V28EndpointProofCache
            or type(owner.rows) is not list or type(owner.by_idx) is not dict
            or owner.context is not arguments.get("third_bsp_context")
            or owner.by_idx is not arguments.get("segment_by_idx")
            or owner.proof_cache is not arguments.get("proof_cache")
            or owner.proof_cache.third_bsp_context is not owner.context
            or owner.proof_cache.segment_by_idx is not owner.by_idx
            or type(owner.proof_cache.proofs) is not dict
            or owner.context.protect_origin_prefix is not True
            or arguments.get("retained_complete_edges")
            or seeded._PASS.get() is not None or seeded._RESUME.get() is not None):
        return None
    read_index = getattr(owner.context, "_bsp_reads", None)
    if read_index is not None and getattr(read_index, "collector", None) is not None:
        return None
    bank = dependencies.active_l1_role_bank()
    dependency_scope = dependencies._SCOPE.get()
    if bank is not None and (
            dependency_scope is None
            or dependency_scope.level_banks.get(owner.base_level, {}).get("audit") is not bank):
        return None
    configuration = whole.rule_configuration()
    profile = asdict(resolve_endpoint_rule_profile(whole.selected_endpoint_policy()))
    if configuration["ruleset"] != "ver9" or configuration["endpoint_policy"] != "legacy_compatible":
        return None
    if (type(domain) not in (list, tuple) or not domain
            or type(terminal_context) is not dict or type(terminal_before) is not dict
            or type(boundary_before) is not dict
            or any(type(row) is not dict or type(row.get("idx")) is not int
                   or owner.by_idx.get(row["idx"]) is not row for row in owner.rows)
            or any(type(row) is not dict or type(row.get("idx")) is not int
                   or owner.by_idx.get(row["idx"]) is not row for row in domain)):
        return None
    # Endpoint proofs also read candidate.segment_indices.  Only canonical
    # independently constructed contiguous candidates can share cold/warm
    # endpoint states; arbitrary externally supplied candidates cannot.
    domain_indices = [row["idx"] for row in domain]
    for candidates in (graph, arguments.get("raw_structure_graph"),
                       arguments.get("strict_confirmation_graph")):
        if candidates is None:
            continue
        if type(candidates) is not dict:
            return None
        for start, options in candidates.items():
            if type(start) is not int or type(options) not in (list, tuple):
                return None
            for candidate in options:
                if type(candidate) is not dict:
                    return None
                end = candidate.get("end_offset")
                indices = candidate.get("segment_indices")
                if (type(end) is not int or not 0 <= start <= end < len(domain)
                        or type(candidate.get("start_offset")) is not int
                        or candidate["start_offset"] != start
                        or type(indices) is not list
                        or any(type(index) is not int for index in indices)
                        or indices != domain_indices[start:end + 1]):
                    return None
    terminal = arguments.get("terminal_pending_allowed")
    if terminal is None or getattr(terminal, "__code__", None) is None:
        return None
    input_arguments = {key: value for key, value in arguments.items() if key not in {
        "terminal_pending_allowed", "third_bsp_context", "segment_by_idx", "proof_cache"}}
    owner_row_refs = ("by_idx_refs", tuple(row["idx"] for row in owner.rows))
    domain_row_refs = ("by_idx_refs", tuple(domain_indices))
    context_rows = owner.context.rows
    if (
        type(context_rows) in (list, tuple)
        and all(
            type(row) is dict and type(row.get("idx")) is int
            and owner.by_idx.get(row["idx"]) is row
            for row in context_rows
        )
    ):
        context_rows_identity: Any = (
            "by_idx_refs", tuple(row["idx"] for row in context_rows)
        )
    else:
        context_rows_identity = ("raw_rows", context_rows)
    identity = (
        "independent_v66_priority_completion_v1", cache["binding"],
        cache.get("verified_full_rebaseline"), configuration, profile,
        (getattr(candidate_builder, "__module__", None),
         getattr(candidate_builder, "__qualname__", None), id(candidate_builder)),
        id(_compute_final_same_level_walks_audit), id(terminal.__code__),
        owner.base_level, owner_row_refs, domain_row_refs, graph, input_arguments,
        terminal_context, terminal_before, boundary_before,
        context_rows_identity, owner.context.position_by_idx,
        owner.context.protect_origin_prefix, owner.by_idx,
        owner.proof_cache.source_signature,
        ((id(dependency_scope), id(bank), dependencies.active_l1_edit_roots())
         if bank is not None else None),
    )
    try:
        if (not _plain_independent_graph_cache_value(identity)
                or not _plain_independent_graph_cache_value(owner.proof_cache.proofs)):
            return None
        return hashlib.sha256(marshal.dumps(identity, 2)).hexdigest()
    except (TypeError, ValueError, OverflowError, RecursionError):
        return None


def _build_independent_audit_completion_graph(
    domain, graph, *, owner, cache_allowed, terminal_context, terminal_memo,
    member_overlap_boundary_sink, candidate_builder,
    _pre_barrier_snapshot_sink=None,
    _pre_barrier_snapshot=None,
    _v70_frozen_aux=None,
    **arguments,
):
    """Reuse the auditor's own full completion graph and its mutable outputs.

    Every endpoint proof originates in this auditor's fresh source owner.
    The sole endpoint writer only fills missing keys, and canonical source
    ranges plus the complete source/configuration determine each proof. A
    current subset of a verified after-state is therefore the same computation
    at a colder memo state. Conflicting or additional proofs retain the real
    computation and cannot replace the existing independently computed entry.
    """
    cache = _AUDIT_REPLAY_CACHE.get()
    key = None
    store_allowed = True
    before = None
    if cache is not None:
        work = cache["completion_graph_work"]
        key = _independent_completion_graph_key(
            cache, domain, graph, owner=owner, cache_allowed=cache_allowed,
            terminal_context=terminal_context, terminal_before=terminal_memo,
            boundary_before=member_overlap_boundary_sink,
            candidate_builder=candidate_builder, arguments=arguments,
        )
        if key is not None:
            packed = cache["completion_graphs"].get(key)
            if packed is not None:
                try:
                    result, proofs_before, proofs_after, terminal_after, boundaries = marshal.loads(zlib.decompress(packed))
                except (EOFError, TypeError, ValueError, zlib.error):
                    cache["completion_graphs"].pop(key)
                    cache["completion_graph_bytes"] -= len(packed)
                else:
                    if _independent_completion_proofs_subset(owner.proof_cache.proofs, proofs_after):
                        owner.proof_cache.proofs.clear()
                        owner.proof_cache.proofs.update(proofs_after)
                        terminal_memo.clear()
                        terminal_memo.update(terminal_after)
                        member_overlap_boundary_sink.clear()
                        member_overlap_boundary_sink.update(boundaries)
                        cache["completion_graphs"].pop(key)
                        cache["completion_graphs"][key] = packed
                        work["hits"] = work.get("hits", 0) + 1
                        return result
                    store_allowed = False
                    work["proof_mismatches"] = work.get("proof_mismatches", 0) + 1
            before = marshal.dumps((owner.proof_cache.proofs, terminal_memo, member_overlap_boundary_sink), 4)
        label = "misses" if key is not None else "bypasses"
        work[label] = work.get(label, 0) + 1
    extra_kwargs: dict[str, Any] = {}
    if _pre_barrier_snapshot_sink is not None:
        extra_kwargs["_pre_barrier_snapshot_sink"] = _pre_barrier_snapshot_sink
    if _pre_barrier_snapshot is not None:
        extra_kwargs["_pre_barrier_snapshot"] = _pre_barrier_snapshot
    if _v70_frozen_aux is not None:
        extra_kwargs["v70_frozen_aux"] = _v70_frozen_aux
    result = candidate_builder(domain, graph,
        member_overlap_boundary_sink=member_overlap_boundary_sink, **extra_kwargs, **arguments)
    if cache is None or key is None or not store_allowed:
        return result
    proofs_before, terminal_before, boundary_before = marshal.loads(before)
    if (not _independent_completion_proofs_subset(proofs_before, owner.proof_cache.proofs)
            or key != _independent_completion_graph_key(
                cache, domain, graph, owner=owner, cache_allowed=cache_allowed,
                terminal_context=terminal_context, terminal_before=terminal_before,
                boundary_before=boundary_before, candidate_builder=candidate_builder,
                arguments=arguments)):
        work["mutated_inputs"] = work.get("mutated_inputs", 0) + 1
        return result
    payload = (result, proofs_before, owner.proof_cache.proofs,
               terminal_memo, member_overlap_boundary_sink)
    try:
        if not _plain_independent_graph_cache_value(payload):
            return result
        serialized = marshal.dumps(payload, 4)
    except (TypeError, ValueError, OverflowError, RecursionError):
        return result
    work["max_unpacked_bytes"] = max(work.get("max_unpacked_bytes", 0), len(serialized))
    if len(serialized) > _AUDIT_COMPLETION_CACHE_MAX_UNPACKED_BYTES:
        work["oversized"] = work.get("oversized", 0) + 1
        return result
    packed = zlib.compress(serialized, 1)
    work["max_packed_bytes"] = max(work.get("max_packed_bytes", 0), len(packed))
    if len(packed) > _AUDIT_COMPLETION_CACHE_MAX_BYTES:
        work["oversized"] = work.get("oversized", 0) + 1
        return result
    graphs = cache["completion_graphs"]
    while graphs and (len(graphs) >= _AUDIT_COMPLETION_CACHE_MAX_GRAPHS
            or cache["completion_graph_bytes"] + len(packed) > _AUDIT_COMPLETION_CACHE_MAX_BYTES):
        cache["completion_graph_bytes"] -= len(graphs.pop(next(iter(graphs))))
    graphs[key] = packed
    cache["completion_graph_bytes"] += len(packed)
    work["stored"] = work.get("stored", 0) + 1
    return result


def _build_independent_audit_q0_graph(
    replay_rows: Sequence[Mapping[str, Any]],
    raw_graph: Mapping[int, Sequence[Mapping[str, Any]]], *,
    third_bsp_context: L0ThirdBspContext,
    segment_by_idx: Mapping[int, Mapping[str, Any]], proof_cache: Any,
    graph_filter: Any,
    allow_single_center_one_sided_directional_endpoint: bool,
) -> tuple[Any, Any]:
    return _reuse_independent_preparation_graph(
        kind="q0", replay_rows=replay_rows, raw_graph=raw_graph,
        third_bsp_context=third_bsp_context, segment_by_idx=segment_by_idx,
        proof_cache=proof_cache, builder=graph_filter,
        policy_identity=allow_single_center_one_sided_directional_endpoint,
        build=lambda: graph_filter(
            replay_rows, raw_graph, third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx, proof_cache=proof_cache,
            allow_single_center_one_sided_directional_endpoint=(
                allow_single_center_one_sided_directional_endpoint
            ),
        ),
    )


def _build_v30_audit_qualified_graphs(
    replay_rows: Sequence[Mapping[str, Any]],
    raw_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    q0_graph: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    retained_local_edges: frozenset[tuple[int, int]],
    third_bsp_context: L0ThirdBspContext,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    proof_cache: Any,
    qualifier: Any,
    allow_single_center_one_sided_directional_endpoint: bool,
) -> tuple[tuple[Any, Any, Any], tuple[Any, Any, Any]]:
    """Reuse natural qualification unless retained cuts change its inputs."""
    natural = _reuse_independent_preparation_graph(
        kind="natural", replay_rows=replay_rows, raw_graph=raw_graph,
        q0_graph=q0_graph, third_bsp_context=third_bsp_context,
        segment_by_idx=segment_by_idx, proof_cache=proof_cache, builder=qualifier,
        policy_identity=allow_single_center_one_sided_directional_endpoint,
        build=lambda: qualifier(
            replay_rows, raw_graph, q0_graph,
            third_bsp_context=third_bsp_context, segment_by_idx=segment_by_idx,
            proof_cache=proof_cache,
            allow_single_center_one_sided_directional_endpoint=(
                allow_single_center_one_sided_directional_endpoint
            ),
        ),
    )
    if retained_local_edges:
        qualified = _reuse_independent_preparation_graph(
            kind="retained", replay_rows=replay_rows, raw_graph=raw_graph,
            q0_graph=q0_graph, retained_local_edges=retained_local_edges,
            third_bsp_context=third_bsp_context, segment_by_idx=segment_by_idx,
            proof_cache=proof_cache, builder=qualifier,
            policy_identity=allow_single_center_one_sided_directional_endpoint,
            build=lambda: qualifier(
                replay_rows, raw_graph, q0_graph,
                retained_complete_edges=retained_local_edges,
                third_bsp_context=third_bsp_context, segment_by_idx=segment_by_idx,
                proof_cache=proof_cache,
                allow_single_center_one_sided_directional_endpoint=(
                    allow_single_center_one_sided_directional_endpoint
                ),
            ),
        )
    else:
        qualified = natural
    return natural, qualified


def _compute_v27_completion_audit_replay(
    segments: Sequence[Mapping[str, Any]],
    *,
    replay_start_seg_idx: int,
    replay_end_seg_idx: int | None = None,
    domain_start_seg_idx: int,
    endpoint_policy: str,
    third_bsp_context: L0ThirdBspContext,
    retained_source_edges: Sequence[Mapping[str, Any]],
    base_level: str,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    proof_cache: Any = None,
    enforce_directional_head: bool = True,
    enable_terminal_pending_reverse_confirmation: bool = False,
    allow_single_center_one_sided_directional_endpoint: bool = False,
    preparation: _IndependentAuditPreparation | None = None,
) -> dict[str, Any]:
    """Build one independent completion graph shared by all later tail units."""
    from .l0_whole_priority import (
        _candidate_start_is_directional_p1_p2_extreme,
        _filter_reverse_origin_candidates,
        _left_start_extreme_facts,
        _forming_tail_third_bsp_facts,
        _v27_completed_candidate_graph,
        _v27_extreme_reverse_filtered_graph,
        _v30_q0_survivor_graph,
        _v30_three_seg_strict_successor_qualified_graph,
        build_candidates,
        recompute_v27_reverse_origin_witness,
        selected_l0_ruleset,
        stable_terminal_unabsorbable_ddgg_witness,
        V9NineRoleFeasibilityIndex,
    )
    from .l0_movement_classifier import (
        _detect_complete_walk_internal_centers_v2,
        _l0_v2_hard_structure_violations,
    )
    from .v26_tail_scope import retained_source_edge_matches

    rule_profile = resolve_endpoint_rule_profile(endpoint_policy)
    source_positions = {
        int(row["idx"]): position for position, row in enumerate(segments)
    }
    replay_source_offset = source_positions[int(replay_start_seg_idx)]
    replay_end_offset = (
        source_positions[int(replay_end_seg_idx)] + 1
        if replay_end_seg_idx is not None
        else len(segments)
    )
    if replay_end_offset <= replay_source_offset:
        raise ValueError("completion replay end must follow replay start")
    replay_rows = list(segments[replay_source_offset:replay_end_offset])
    if preparation is not None and not (
        not retained_source_edges
        and preparation.context is third_bsp_context
        and preparation.by_idx is segment_by_idx
        and preparation.proof_cache is proof_cache
        and preparation.endpoint_policy == endpoint_policy
        and preparation.allow_single_center_one_sided_directional_endpoint
        == allow_single_center_one_sided_directional_endpoint
        and preparation.directional_head == (
            enforce_directional_head and replay_start_seg_idx == domain_start_seg_idx
        )
        and len(preparation.rows) == len(replay_rows)
        and all(saved is row for saved, row in zip(preparation.rows, replay_rows))
    ):
        preparation = None
    replay_positions = {
        int(row["idx"]): position for position, row in enumerate(replay_rows)
    }
    audit_v70_ctx = None
    audit_v70_span = None
    if preparation is None and not retained_source_edges:
        from .v70_incremental_prefix import active_v70_prefix_context

        candidate_ctx = active_v70_prefix_context()
        if (
            candidate_ctx is not None
            and candidate_ctx.policy == endpoint_policy
            and candidate_ctx.protect_origin_prefix
            == third_bsp_context.protect_origin_prefix
        ):
            span = candidate_ctx.match_sub_domain(replay_rows)
            if span is not None:
                audit_v70_ctx = candidate_ctx
                audit_v70_span = span
    prepared_raw_arg = (
        marshal.loads(preparation.raw_graph)
        if preparation is not None
        else (
            audit_v70_ctx.slice_raw_graph(
                audit_v70_span[0], audit_v70_span[1]
            )[0]
            if audit_v70_ctx is not None and audit_v70_span is not None
            else None
        )
    )
    selection_baseline_graph, raw_graph = _build_v27_audit_candidate_graphs(
        replay_rows,
        endpoint_policy=endpoint_policy,
        third_bsp_context=third_bsp_context,
        segment_by_idx=segment_by_idx,
        proof_cache=proof_cache,
        allow_reverse_origin_gate=rule_profile.allow_reverse_origin_gate,
        candidate_builder=build_candidates,
        reverse_origin_filter=_filter_reverse_origin_candidates,
        allow_single_center_one_sided_directional_endpoint=(
            allow_single_center_one_sided_directional_endpoint
        ),
        prepared_raw_graph=prepared_raw_arg,
    )
    from .l1_window_dependencies import active_local_audit_counts

    # Head gating changes which edges may start the whole replay. A local
    # proof is bound to the independent raw graph before that whole-head gate.
    local_raw = dict(raw_graph) if active_local_audit_counts() is not None else None
    if enforce_directional_head and int(replay_start_seg_idx) == int(domain_start_seg_idx):
        selection_baseline_graph[0] = [
            candidate
            for candidate in selection_baseline_graph.get(0, ())
            if _left_start_extreme_facts(
                replay_rows, 0, int(candidate["end_offset"])
            )["start_is_directional_extreme"]
        ]
        raw_graph[0] = [
            candidate
            for candidate in raw_graph.get(0, ())
            if _left_start_extreme_facts(
                replay_rows, 0, int(candidate["end_offset"])
            )["start_is_directional_extreme"]
        ]

    unconfirmed_prefix = [0]
    for row in replay_rows:
        unconfirmed_prefix.append(
            unconfirmed_prefix[-1] + int(row.get("is_sure") is False)
        )
    selection_baseline_graph = {
        int(start): [
            candidate
            for candidate in options
            if unconfirmed_prefix[int(candidate["end_offset"]) + 1]
            == unconfirmed_prefix[int(start)]
            and (
                int(candidate["end_offset"]) + 1 == len(replay_rows)
                or replay_rows[int(candidate["end_offset"]) + 1].get("is_sure")
                is not False
            )
        ]
        for start, options in selection_baseline_graph.items()
    }
    if rule_profile.use_legacy_endpoint_rules:
        selection_baseline_graph = {
            int(start): [
                candidate
                for candidate in options
                if int(candidate["end_offset"]) + 1 < len(replay_rows)
                and str(replay_rows[int(candidate["end_offset"]) + 1]["direction"])
                != str(candidate["direction"])
            ]
            for start, options in selection_baseline_graph.items()
        }

    retained_local_edges: set[tuple[int, int]] = set()
    for retained in retained_source_edges:
        if not retained_source_edge_matches(segments, retained, base_level):
            continue
        retained_start = replay_positions.get(
            int(retained.get("start_seg_idx") or -1)
        )
        retained_end = replay_positions.get(
            int(retained.get("end_seg_idx") or -1)
        )
        if retained_start is None or retained_end is None:
            continue
        retained_end_exclusive = retained_end + 1
        if any(
            int(candidate["end_offset"]) + 1 == retained_end_exclusive
            and str(candidate["direction"])
            == str(retained.get("direction") or "")
            for candidate in selection_baseline_graph.get(retained_start, ())
        ):
            retained_local_edges.add((retained_start, retained_end_exclusive))

    if preparation is not None:
        q0_graph, natural_qualification = marshal.loads(preparation.qualification)
        retained_qualification = natural_qualification
        cache = _AUDIT_REPLAY_CACHE.get()
        if cache is not None:
            cache["shared_graph_preparation_hits"] += 1
    elif (
        audit_v70_ctx is not None
        and audit_v70_span is not None
        and not (
            audit_v70_span[0] == 0
            and not (
                enforce_directional_head
                and int(replay_start_seg_idx) == int(domain_start_seg_idx)
            )
            and audit_v70_ctx.head_start_filtered
        )
    ):
        q0_graph, v70_qual_graph, v70_qual_witnesses = (
            audit_v70_ctx.slice_qualification(
                audit_v70_span[0], audit_v70_span[1]
            )
        )
        natural_qualification = (v70_qual_graph, [], v70_qual_witnesses)
        retained_qualification = natural_qualification
    else:
        q0_graph, _q0_reverse_rejections = _build_independent_audit_q0_graph(
            replay_rows, raw_graph, third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx, proof_cache=proof_cache,
            graph_filter=_v27_extreme_reverse_filtered_graph,
            allow_single_center_one_sided_directional_endpoint=(
                allow_single_center_one_sided_directional_endpoint
            ),
        )
        natural_qualification, retained_qualification = _build_v30_audit_qualified_graphs(
            replay_rows, raw_graph, q0_graph,
            retained_local_edges=frozenset(retained_local_edges),
            third_bsp_context=third_bsp_context, segment_by_idx=segment_by_idx,
            proof_cache=proof_cache, qualifier=_v30_three_seg_strict_successor_qualified_graph,
            allow_single_center_one_sided_directional_endpoint=(
                allow_single_center_one_sided_directional_endpoint
            ),
        )
    (
        natural_qualified_graph,
        _natural_reverse_rejections,
        _natural_qualification_witnesses,
    ) = natural_qualification
    natural_qualified_edges = frozenset(
        (int(start), int(candidate["end_offset"]) + 1)
        for start, options in natural_qualified_graph.items()
        for candidate in options
    )
    qualified_graph, reverse_rejections, qualification_witnesses = (
        retained_qualification
    )
    strict_seed_graph = _v30_q0_survivor_graph(q0_graph, qualified_graph)
    terminal_pending_cache: dict[int, bool] = {}
    # These are auditor-owned immutable rows.  Reuse the confirmation prefix
    # already built above and one geometry index; do not rescan the whole tail
    # for every candidate start.  Unusual Mapping implementations keep the
    # literal path, including their conversion and exception behaviour.
    terminal_source_ranges = all(type(row) is dict for row in replay_rows)
    terminal_open_index = None
    terminal_open_ranges = terminal_source_ranges and len(replay_rows) >= 128 and all(
        all(type(key) is str for key in row)
        and type(row.get("idx")) is int
        and type(row.get("direction")) is str
        and row["direction"] in {"up", "down"}
        and (row.get("dir") is None or type(row["dir"]) is str)
        and all(
            row.get(name) is None or (
                type(row[name]) in (list, tuple)
                and all(type(value) is str for value in row[name])
            )
            for name in (
                "_v60_observation_explicit_source_fields",
                "_v65_failed_breakout_missing_source_fields",
            )
        )
        and all(
            type(row.get(name)) is float and isfinite(row[name])
            for name in ("p1", "p2", "low", "high")
        )
        for row in replay_rows
    )
    require_forming_origin = (
        selected_l0_ruleset() == "ver9"
        and third_bsp_context.protect_origin_prefix
        and rule_profile.require_extreme_forming_origin
    )

    def terminal_pending_allowed(start: int) -> bool:
        nonlocal terminal_open_index
        if start in terminal_pending_cache:
            return terminal_pending_cache[start]
        use_source_ranges = (
            terminal_source_ranges and type(start) is int
            and 0 <= start < len(replay_rows)
        )
        if use_source_ranges:
            if unconfirmed_prefix[-1] != unconfirmed_prefix[start]:
                terminal_pending_cache[start] = False
                return False
            # The complete suffix is still checked, including p1 and p2 of
            # every source row.  Passing its offsets lets the existing proof
            # cache answer that same query without rebuilding a sliced index.
            if require_forming_origin and not _candidate_start_is_directional_p1_p2_extreme(
                replay_rows,
                {
                    "start_offset": start,
                    "end_offset": len(replay_rows) - 1,
                    "direction": str(replay_rows[start].get("direction") or ""),
                },
                proof_cache=proof_cache,
            ):
                terminal_pending_cache[start] = False
                return False
            physical_tail = replay_rows[start:]
        else:
            physical_tail = replay_rows[start:]
            if not physical_tail or any(
                row.get("is_sure") is False for row in physical_tail
            ):
                terminal_pending_cache[start] = False
                return False
            # Preserve the literal route for noncanonical input and offsets.
            if require_forming_origin and not _candidate_start_is_directional_p1_p2_extreme(
                physical_tail,
                {
                    "start_offset": 0,
                    "end_offset": len(physical_tail) - 1,
                    "direction": str(physical_tail[0].get("direction") or ""),
                },
            ):
                terminal_pending_cache[start] = False
                return False
        if recompute_v27_reverse_origin_witness(
            physical_tail,
            third_bsp_context=third_bsp_context,
            endpoint_policy=endpoint_policy,
            include_break_at_end=True,
        ) is not None:
            terminal_pending_cache[start] = False
            return terminal_pending_cache[start]
        if use_source_ranges and terminal_open_ranges and (
            terminal_open_index is not None or len(physical_tail) >= 128
        ):
            if terminal_open_index is None:
                terminal_open_index = V9OpenRolePrefixIndex(
                    replay_rows, preserve_non_extreme_front_members=True,
                )
            open_witness = terminal_open_index.witness(start, len(replay_rows) - 1)
        else:
            open_witness = V9OpenRolePrefixIndex(
                physical_tail, preserve_non_extreme_front_members=True,
            ).witness()
        if open_witness is not None:
            terminal_pending_cache[start] = False
            return terminal_pending_cache[start]
        if stable_terminal_unabsorbable_ddgg_witness(
            physical_tail, allow_failed_breakout_return=True,
        ) is not None:
            terminal_pending_cache[start] = False
            return terminal_pending_cache[start]
        if endpoint_policy != "legacy_compatible" and len(physical_tail) >= 5 and len(physical_tail) % 2:
            if not V9NineRoleFeasibilityIndex(
                physical_tail, allow_failed_breakout_return=True,
            ).has_nine_clean_role_interpretation(0, len(physical_tail) - 1):
                terminal_pending_cache[start] = False
                return terminal_pending_cache[start]
            roles = _detect_complete_walk_internal_centers_v2(
                physical_tail,
                policy="ver9",
                preserve_non_extreme_front_members=True,
                _open_role_observation=True,
            )
            if roles.get("valid") and _l0_v2_hard_structure_violations(
                {"segment_indices": [int(row["idx"]) for row in physical_tail]},
                segment_by_idx=segment_by_idx,
                policy="ver9",
                role_payload=roles,
                _open_role_observation=True,
            ):
                terminal_pending_cache[start] = False
                return terminal_pending_cache[start]
        terminal_pending_cache[start] = bool(
            _forming_tail_third_bsp_facts(
                physical_tail,
                third_bsp_context=third_bsp_context,
                preserve_non_extreme_front_members=True,
            )["passed"]
        )
        return terminal_pending_cache[start]

    member_overlap_boundaries: dict[tuple[int, int], dict[str, Any]] = {}
    audit_v70_frozen_edges = None
    audit_v70_frozen_v47 = None
    audit_v70_frozen_aux = None
    if (
        audit_v70_ctx is not None
        and audit_v70_span is not None
        and not retained_local_edges
    ):
        if third_bsp_context._bsp_reads is None:
            third_bsp_context._formal_center_bounded_role_memo = (
                audit_v70_ctx.shared_bounded_role_memo
            )
        from .v70_incremental_prefix import v70_frozen_completions_enabled

        if v70_frozen_completions_enabled():
            audit_v70_frozen_edges, audit_v70_frozen_v47, audit_v70_frozen_aux = (
                audit_v70_ctx.build_frozen_completions_with_aux(
                    audit_v70_span[0], audit_v70_span[1]
                )
            )
        else:
            audit_v70_frozen_aux = {
                "shared_span_reasons_cache": audit_v70_ctx.shared_span_reasons_cache,
                "shared_full_tail_reasons_cache": audit_v70_ctx.shared_full_tail_reasons_cache,
            }

    allow_replay_terminal_pending = bool(
        rule_profile.allow_terminal_pending_reverse_confirmation
        and enable_terminal_pending_reverse_confirmation
        and replay_end_offset == len(segments)
    )
    local_pre_barrier_snapshot: dict[str, Any] = {}
    prepared_pre_barrier_snapshot = (
        preparation.pre_barrier_snapshot
        if (
            preparation is not None
            and preparation.pre_barrier_snapshot is not None
            and preparation.pre_barrier_snapshot.get("ready") is True
            and not allow_replay_terminal_pending
        )
        else None
    )

    def build_completion_graph(completion_barriers=()):
        use_snapshot = (
            prepared_pre_barrier_snapshot
            if prepared_pre_barrier_snapshot is not None
            else (
                local_pre_barrier_snapshot
                if completion_barriers and local_pre_barrier_snapshot.get("ready") is True
                else None
            )
        )
        use_frozen = (
            use_snapshot is None
            and audit_v70_frozen_edges is not None
        )
        return _v27_completed_candidate_graph(
            replay_rows,
            qualified_graph,
            retained_complete_edges=frozenset(retained_local_edges),
            allow_strict_successor_confirmation=(
                rule_profile.allow_strict_successor_confirmation
            ),
            delayed_reverse_eligible_edges=natural_qualified_edges,
            strict_confirmation_graph=strict_seed_graph,
            strict_successor_qualification_witnesses=(
                qualification_witnesses
            ),
            allow_legal_reverse_origin_break_confirmation=(
                rule_profile.allow_legal_reverse_origin_break_confirmation
            ),
            allow_reverse_third_bsp_completion=(
                rule_profile.allow_reverse_third_bsp_completion
            ),
            allow_same_direction_third_bsp_return_completion=(
                rule_profile.allow_same_direction_third_bsp_return_completion
            ),
            allow_origin_prefix_member_overlap_completion=(
                rule_profile.allow_origin_prefix_member_overlap_completion
            ),
            allow_terminal_pending_reverse_confirmation=allow_replay_terminal_pending,
            raw_structure_graph=raw_graph,
            terminal_physical_end_offset=len(replay_rows) - 1,
            terminal_pending_allowed=terminal_pending_allowed,
            third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx,
            proof_cache=proof_cache,
            member_overlap_boundary_sink=member_overlap_boundaries,
            reuse_nonterminal_suffix=preparation is not None,
            completion_barriers=completion_barriers,
            v70_frozen_edges=audit_v70_frozen_edges if use_frozen else None,
            v70_frozen_v47=audit_v70_frozen_v47 if use_frozen else None,
            v70_frozen_aux=audit_v70_frozen_aux,
            _pre_barrier_snapshot_sink=(
                local_pre_barrier_snapshot
                if use_snapshot is None and not completion_barriers
                else None
            ),
            _pre_barrier_snapshot=use_snapshot,
        )

    completed_graph, confirmations = build_completion_graph()
    if (
        selected_l0_ruleset() == "ver9"
        and third_bsp_context.protect_origin_prefix
        and rule_profile.allow_reverse_third_bsp_completion
        and not retained_local_edges
    ):
        from .confirmed_reverse_bsp_boundary import (
            completed_without_crossing,
            confirmed_reverse_bsp_cuts,
            protected_cuts_are_reachable,
        )

        confirmed_cuts = confirmed_reverse_bsp_cuts(
            replay_rows,
            completed_graph,
            window_start=0,
            level=base_level,
            cold_scope=(
                replay_start_seg_idx == domain_start_seg_idx
            ),
            has_physical_suffix=replay_end_offset < len(segments),
            independent_replay=True,
            allow_single_center_one_sided_directional_endpoint=(
                allow_single_center_one_sided_directional_endpoint
            ),
        )
        if confirmed_cuts:
            completed_edges = {
                (int(start), int(candidate["end_offset"]) + 1)
                for start, options in completed_graph.items()
                for candidate in options
            }
            constrained = completed_without_crossing(
                completed_graph, confirmed_cuts
            )
            mandatory_edges = frozenset(
                (int(edge[0]), int(edge[1]))
                for edge, witness in member_overlap_boundaries.items()
                if edge in completed_edges
                and str(witness.get("confirmation_channel") or "")
                == "entry_tail_reference_third_bsp"
                and str(witness.get("hard_cut_kind") or "")
                == "reached_legal_entry_tail_reference"
            )
            if not protected_cuts_are_reachable(
                constrained,
                confirmed_cuts,
                mandatory_edges,
                domain=replay_rows,
                terminal_pending_allowed=terminal_pending_allowed,
            ):
                completed_graph, confirmations = build_completion_graph(
                    confirmed_cuts
                )
            else:
                completed_graph = constrained
                available_edges = {
                    (int(start), int(candidate["end_offset"]) + 1)
                    for start, options in completed_graph.items()
                    for candidate in options
                }
                confirmations = {
                    edge: witness
                    for edge, witness in confirmations.items()
                    if edge in available_edges
                }
    selection_graph: dict[int, list[dict[str, Any]]] = {
        int(start): [dict(candidate) for candidate in options]
        for start, options in selection_baseline_graph.items()
    }
    for start, options in qualified_graph.items():
        known_end_offsets = {
            int(candidate["end_offset"])
            for candidate in selection_graph.get(int(start), ())
        }
        for candidate in options:
            if int(candidate["end_offset"]) not in known_end_offsets:
                selection_graph.setdefault(int(start), []).append(dict(candidate))
    return {
        "positions": replay_positions,
        "source_rows": replay_rows,
        "local_raw_source": replay_rows if local_raw is not None else None,
        "local_raw_graph": local_raw,
        "selection_graph": selection_graph,
        "selection_reverse_rejections": reverse_rejections,
        "strict_successor_qualification_witnesses": qualification_witnesses,
        "completed_graph": completed_graph,
        "confirmations": confirmations,
        "member_overlap_boundaries": member_overlap_boundaries,
    }


def _independent_raw_window(
    replay: Mapping[str, Any] | None, rows: Sequence[Mapping[str, Any]],
) -> tuple[Mapping[int, Sequence[Mapping[str, Any]]], int] | None:
    if not rows or replay is None:
        return None
    raw = replay.get("local_raw_graph")
    source = replay.get("local_raw_source")
    if raw is None or source is None:
        return None
    offset = replay["positions"].get(int(rows[0]["idx"]))
    if offset is None or list(rows) != source[offset:offset + len(rows)]:
        return None
    return raw, offset


def _audit_reverse_origin_with_local_raw(
    rows: Sequence[Mapping[str, Any]],
    *,
    replay: Mapping[str, Any] | None,
    base_level: str,
    third_bsp_context: L0ThirdBspContext | None,
    endpoint_policy: str,
) -> dict[str, Any] | None:
    from .l0_whole_priority import (
        _possible_reverse_origin_break, _v27_reverse_origin_from_local_raw,
        recompute_v27_reverse_origin_witness,
    )
    from .l1_window_dependencies import active_local_audit_counts

    counts = active_local_audit_counts()
    if counts is None or endpoint_policy != "legacy_compatible" or not rows:
        return recompute_v27_reverse_origin_witness(
            rows, third_bsp_context=third_bsp_context, endpoint_policy=endpoint_policy,
        )
    if not _possible_reverse_origin_break(rows, 0, len(rows) - 1):
        return None
    previous = _independent_raw_window(replay, rows)
    if previous is None:
        counts[f"{base_level}.origin_fallback"] += 1
        return recompute_v27_reverse_origin_witness(
            rows, third_bsp_context=third_bsp_context, endpoint_policy=endpoint_policy,
        )
    raw, offset = previous
    stop = offset + len(rows)
    local = {}
    for position in range(offset, stop):
        options = [
            dict(edge, start_offset=position - offset, end_offset=int(edge["end_offset"]) - offset)
            for edge in raw.get(position, ())
            if int(edge["end_offset"]) < stop
        ]
        if options:
            local[position - offset] = options
    counts[f"{base_level}.origin_reused"] += 1
    return _v27_reverse_origin_from_local_raw(rows, local, third_bsp_context=third_bsp_context)


def _lookup_v27_completion_audit_replay(
    replay: Mapping[str, Any],
    start_seg_idx: int,
    end_seg_idx: int,
) -> tuple[bool, dict[str, Any] | None]:
    positions = replay["positions"]
    start = positions.get(int(start_seg_idx))
    end_offset = positions.get(int(end_seg_idx))
    if start is None or end_offset is None or end_offset < start:
        return False, None
    end = int(end_offset) + 1
    candidate_present = any(
        int(candidate["end_offset"]) + 1 == end
        for candidate in replay["completed_graph"].get(start, ())
    )
    witness = replay["confirmations"].get((start, end))
    return bool(candidate_present), (
        dict(witness) if witness is not None else None
    )


def _lookup_v30_qualification_audit_replay(
    replay: Mapping[str, Any] | None,
    start_seg_idx: int,
    end_seg_idx: int,
) -> dict[str, Any] | None:
    if not isinstance(replay, Mapping):
        return None
    positions = replay.get("positions")
    qualification_witnesses = replay.get(
        "strict_successor_qualification_witnesses"
    )
    if not isinstance(positions, Mapping) or not isinstance(
        qualification_witnesses, Mapping
    ):
        return None
    start = positions.get(int(start_seg_idx))
    end_offset = positions.get(int(end_seg_idx))
    if start is None or end_offset is None or end_offset < start:
        return None
    witness = qualification_witnesses.get(
        (int(start), int(end_offset) + 1)
    )
    return dict(witness) if isinstance(witness, Mapping) else None


def _lookup_v30_bsp_cut_after_indices(
    replay: Mapping[str, Any],
    source_start_seg_idx: int,
    leave_seg_idx: int,
    *,
    position_index: list | None = None,
) -> list[int]:
    """Read legal pre-leave cuts from one full-domain selection replay."""
    positions = replay["positions"]
    start = positions.get(int(source_start_seg_idx))
    if start is None:
        return []
    # A single independent domain replay owns this map for the duration
    # of this protection loop. No caller-supplied index is taken from payload.
    # Selection and leave tests still run for every protection, even on hits.
    if (position_index is not None and position_index
            and position_index[0] is positions):
        seg_idx_by_position = position_index[1]
    else:
        seg_idx_by_position = {
            int(position): int(seg_idx) for seg_idx, position in positions.items()
        }
        if (position_index is not None and type(positions) is dict
                and len(positions) <= 131072
                and all(type(i) is int and type(j) is int for i, j in positions.items())):
            position_index[:] = [positions, seg_idx_by_position]
    return sorted(
        {
            seg_idx_by_position[int(candidate["end_offset"])]
            for candidate in replay["selection_graph"].get(int(start), ())
            if int(candidate["end_offset"]) in seg_idx_by_position
            and seg_idx_by_position[int(candidate["end_offset"])]
            < int(leave_seg_idx)
        }
    )


def _cross_boundary_reference_declaration_matches_source(
    unit: Mapping[str, Any],
    witness: Mapping[str, Any],
    replay: Mapping[str, Any] | None,
) -> bool:
    """Independently rebuild a boundary reference from current source rows."""
    if not isinstance(replay, Mapping):
        return False
    if unit.get("qualified_by_strict_successor") is True:
        return False
    source = replay.get("source_rows")
    positions = replay.get("positions")
    if not isinstance(source, Sequence) or not isinstance(positions, Mapping):
        return False
    try:
        start = int(positions[int(unit["start_seg_idx"])])
        end = int(positions[int(unit["end_seg_idx"])])
    except (KeyError, TypeError, ValueError):
        return False
    try:
        declared_member_indices = [
            int(value) for value in witness["reference_source_indices"]
        ]
    except (KeyError, TypeError, ValueError):
        return False
    member_count = len(declared_member_indices)
    tail_aligned = witness.get("reference_alignment") == "candidate_tail"
    member_start = end - member_count + 1 if tail_aligned else end
    if (
        start < 0
        or end < start
        or member_count not in {3, 5, 7}
        or member_start < start
        or (
            end + 2 >= len(source)
            if tail_aligned
            else end + member_count + 1 >= len(source)
        )
    ):
        return False
    candidate_rows = list(source[start : end + 1])
    member_rows = list(source[member_start : member_start + member_count])
    leave_offset = end + 1 if tail_aligned else end + member_count
    leave = source[leave_offset]
    retrace = source[leave_offset + 1]
    read_rows = list(source[start : leave_offset + 2])
    from .fixed_core_member_continuity import (
        bridge_source_fields_were_explicit,
        fixed_core_pair_facts,
    )

    if any(
        row.get("is_sure") is not True
        or not bridge_source_fields_were_explicit(row)
        or any(row.get(key) is None for key in ("idx", "p1", "p2", "low", "high", "t1", "t2"))
        for row in read_rows
    ):
        return False
    if tail_aligned:
        from .l0_movement_classifier import (
            _detect_complete_walk_internal_centers_v2,
        )

        role_payload = _detect_complete_walk_internal_centers_v2(
            candidate_rows,
            policy="ver9",
            preserve_non_extreme_front_members=True,
        )
        if (
            role_payload.get("valid") is not True
            or (role_payload.get("centers") or [])
        ):
            return False

    def direction(row: Mapping[str, Any]) -> str:
        value = str(row.get("direction") or row.get("dir") or "").lower()
        if value in {"up", "down"}:
            return value
        p1, p2 = float(row["p1"]), float(row["p2"])
        return "up" if p2 > p1 else "down" if p2 < p1 else ""

    def roots(row: Mapping[str, Any]) -> list[int]:
        values = row.get("source_root_l0_segment_indices") or [row["idx"]]
        return [int(value) for value in values]

    try:
        walk_direction = str(unit["direction"]).lower()
        if walk_direction not in {"up", "down"}:
            return False
        opposite = "down" if walk_direction == "up" else "up"
        boundary_rows = member_rows + [leave, retrace]
        indices = [int(row["idx"]) for row in boundary_rows]
        expected_directions = [
            walk_direction if offset % 2 == 0 else opposite
            for offset in range(member_count + 2)
        ]
        if (
            [direction(row) for row in boundary_rows] != expected_directions
            or indices
            != list(range(indices[0], indices[0] + member_count + 2))
        ):
            return False
        same_direction_prices = [
            float(row["p2"])
            for row in candidate_rows
            if direction(row) == walk_direction
        ]
        start_price = float(candidate_rows[0]["p1"])
        candidate_prices = [
            float(row[key])
            for row in candidate_rows
            for key in ("p1", "p2")
        ]
        start_is_extreme = bool(
            candidate_prices
            and (
                start_price <= min(candidate_prices)
                if walk_direction == "up"
                else start_price >= max(candidate_prices)
            )
        )
        terminal_price = float(candidate_rows[-1]["p2"])
        terminal_is_extreme = bool(
            same_direction_prices
            and (
                terminal_price >= max(same_direction_prices)
                if walk_direction == "up"
                else terminal_price <= min(same_direction_prices)
            )
        )
        core_rows = member_rows[:3]
        zd = max(float(row["low"]) for row in core_rows)
        zg = min(float(row["high"]) for row in core_rows)
        member_dd = min(float(row["low"]) for row in core_rows)
        member_gg = max(float(row["high"]) for row in core_rows)
        extension_pairs: list[dict[str, Any]] = []
        for pair_start in range(3, member_count, 2):
            pair = member_rows[pair_start : pair_start + 2]
            facts = fixed_core_pair_facts(
                pair[0],
                pair[1],
                zd=zd,
                zg=zg,
                member_dd=member_dd,
                member_gg=member_gg,
                walk_direction=opposite,
                allow_failed_breakout_return=True,
            )
            if not facts["accepted"]:
                return False
            extension_pairs.append(
                {
                    "segment_indices": [int(row["idx"]) for row in pair],
                    "pair_kind": str(facts["pair_kind"]),
                    "pre_pair_member_dd": float(facts["pre_pair_member_dd"]),
                    "pre_pair_member_gg": float(facts["pre_pair_member_gg"]),
                    "post_pair_member_dd": float(facts["post_pair_member_dd"]),
                    "post_pair_member_gg": float(facts["post_pair_member_gg"]),
                }
            )
            member_dd = float(facts["post_pair_member_dd"])
            member_gg = float(facts["post_pair_member_gg"])
        if member_count == 7 and not tail_aligned:
            ninth_pair = fixed_core_pair_facts(
                leave,
                retrace,
                zd=zd,
                zg=zg,
                member_dd=member_dd,
                member_gg=member_gg,
                walk_direction=opposite,
                allow_failed_breakout_return=True,
            )
            if ninth_pair["accepted"]:
                return False
        right_prices = [
            float(row[key])
            for row in boundary_rows[1:]
            for key in ("p1", "p2")
        ]
        right_preserves_extreme = (
            all(value <= terminal_price for value in right_prices)
            if walk_direction == "up"
            else all(value >= terminal_price for value in right_prices)
        )
        if walk_direction == "down":
            event_type = "third_buy"
            leave_passed = float(leave["p2"]) > zg and float(leave["high"]) > zg
            strict_observed = float(retrace["low"])
            strict_boundary = zg
            strict_test = "retrace_low_strictly_above_zg"
            retrace_passed = strict_observed > strict_boundary
        else:
            event_type = "third_sell"
            leave_passed = float(leave["p2"]) < zd and float(leave["low"]) < zd
            strict_observed = float(retrace["high"])
            strict_boundary = zd
            strict_test = "retrace_high_strictly_below_zd"
            retrace_passed = strict_observed < strict_boundary
    except (KeyError, TypeError, ValueError):
        return False
    if (
        (tail_aligned and not start_is_extreme)
        or not terminal_is_extreme
        or not right_preserves_extreme
        or zd > zg
        or not leave_passed
        or not retrace_passed
    ):
        return False
    confirmation_idx = indices[-1]
    expected = {
        "completed_candidate_range": [
            int(candidate_rows[0]["idx"]),
            int(candidate_rows[-1]["idx"]) if tail_aligned else indices[0],
        ],
        "completed_candidate_terminal_is_directional_extreme": True,
        "right_side_did_not_break_candidate_terminal_extreme": True,
        "source_atoms_all_confirmed": True,
        "reference_is_formal_center": False,
        "reference_must_not_enter_center_membership": True,
        "reference_source_indices": indices[:member_count],
        "reference_root_l0_segment_indices": [
            value for row in member_rows for value in roots(row)
        ],
        "reference_left_owned_indices": (
            indices[:member_count] if tail_aligned else [indices[0]]
        ),
        "reference_right_owned_indices": (
            [] if tail_aligned else indices[1:member_count]
        ),
        "reference_member_count": member_count,
        "reference_extension_pairs": extension_pairs,
        "reference_zd": float(zd),
        "reference_zg": float(zg),
        "reference_member_dd": float(member_dd),
        "reference_member_gg": float(member_gg),
        "leave_seg_idx": indices[member_count],
        "leave_root_l0_segment_indices": roots(leave),
        "confirm_seg_idx": confirmation_idx,
        "confirm_root_l0_segment_indices": roots(retrace),
        "confirm_source_t2": str(retrace["t2"]),
        "third_bsp_type": event_type,
        "strict_boundary_test": strict_test,
        "strict_observed_value": strict_observed,
        "strict_boundary_value": strict_boundary,
        "strict_margin": abs(strict_observed - strict_boundary),
        "absorbed_direct_reverse_range": (
            [indices[member_count], indices[member_count]]
            if tail_aligned
            else [indices[1], indices[member_count]]
        ),
        "confirmation_effective_seg_idx": confirmation_idx,
        "boundary_decision_asof_seg_idx": confirmation_idx,
        "evidence_confirmation_asof_seg_idx": confirmation_idx,
    }
    if tail_aligned:
        expected.update({
            "reference_alignment": "candidate_tail",
            "hard_cut_kind": "reached_legal_entry_tail_reference",
            "completed_candidate_start_is_directional_extreme": True,
        })
    return bool(
        [int(value) for value in unit.get("segment_indices") or []]
        == [int(row["idx"]) for row in candidate_rows]
        and unit.get("completion_evidence")
        == (
            "entry_tail_reference_third_bsp_completion"
            if tail_aligned
            else "cross_boundary_reference_third_bsp_completion"
        )
        and int(unit.get("completion_confirming_seg_idx") or -1)
        == confirmation_idx
        and all(witness.get(key) == value for key, value in expected.items())
    )


def _v29_completion_declaration_matches_replay(
    unit: Mapping[str, Any],
    recomputed_witness: Mapping[str, Any] | None,
    recomputed_qualification_witness: Mapping[str, Any] | None = None,
    *,
    unified_completion_policy: bool = False,
    completion_replay: Mapping[str, Any] | None = None,
) -> bool:
    declared_witness = unit.get("completion_confirmation_witness")
    if not isinstance(declared_witness, Mapping) or recomputed_witness is None:
        return False
    confirmation_channel = str(
        recomputed_witness.get("confirmation_channel") or ""
    )
    if unified_completion_policy and confirmation_channel in {
        "completed_successor_chain",
        "delayed_strict_successor_confirmation",
    }:
        return False
    qualified_by_strict_successor = bool(
        recomputed_witness.get("qualified_by_strict_successor")
    )
    expected_completion_evidence = (
        "three_segment_strict_successor_completion"
        if qualified_by_strict_successor and not unified_completion_policy
        else confirmation_channel
        if confirmation_channel in {
            "confirmed_reverse_atom_origin_break",
            "same_direction_third_bsp_member_contact",
            "formal_center_opposite_core_crossing_completion",
            "formal_center_member_overlap_bridge_completion",
            "formal_center_nine_member_upgrade_completion",
            "unabsorbable_continuation_successor_completion",
        }
        else "origin_prefix_third_bsp_member_overlap_completion"
        if confirmation_channel
        == "origin_prefix_third_bsp_member_overlap_completion"
        else "same_direction_third_bsp_return_completion"
        if confirmation_channel == "same_direction_third_bsp_return_completion"
        else "reverse_third_bsp_completion"
        if confirmation_channel == "reverse_third_bsp_completion"
        else "cross_boundary_reference_third_bsp_completion"
        if confirmation_channel == "cross_boundary_reference_third_bsp"
        else "entry_tail_reference_third_bsp_completion"
        if confirmation_channel == "entry_tail_reference_third_bsp"
        else "terminal_reverse_third_bsp_pending"
        if confirmation_channel == "terminal_reverse_third_bsp_pending"
        else "terminal_pending_reverse_no_extreme"
        if confirmation_channel == "terminal_pending_reverse_no_extreme"
        else "terminal_short_reverse_origin_break"
        if confirmation_channel == "terminal_short_reverse_origin_break"
        else "confirmed_legal_reverse_origin_break"
        if confirmation_channel == "confirmed_legal_reverse_origin_break"
        else "opposite_same_level_acyclic_successor_completion_chain"
        if confirmation_channel == "completed_successor_chain"
        else "opposite_same_level_strict_successor_confirmed_reverse"
        if confirmation_channel == "delayed_strict_successor_confirmation"
        else "opposite_same_level_formed_structure"
    )
    expected_confirming_seg_idx = int(
        recomputed_witness.get("confirmation_effective_seg_idx")
        or recomputed_witness.get("reverse_structure_range", [-1])[-1]
    )
    cross_boundary_source_replay_matches = True
    if confirmation_channel in {
        "cross_boundary_reference_third_bsp",
        "entry_tail_reference_third_bsp",
    }:
        cross_boundary_source_replay_matches = (
            _cross_boundary_reference_declaration_matches_source(
                unit,
                recomputed_witness,
                completion_replay,
            )
        )
    return bool(
        dict(declared_witness) == dict(recomputed_witness)
        and unit.get("completion_evidence") == expected_completion_evidence
        and int(unit.get("completion_confirming_seg_idx") or -1)
        == expected_confirming_seg_idx
        and cross_boundary_source_replay_matches
        and (
            not qualified_by_strict_successor
            or (
                unit.get("qualified_by_strict_successor") is True
                and isinstance(
                    unit.get(
                        "three_seg_strict_successor_qualification_witness"
                    ),
                    Mapping,
                )
                and (
                    (
                        isinstance(recomputed_qualification_witness, Mapping)
                        and dict(
                            unit[
                                "three_seg_strict_successor_qualification_witness"
                            ]
                        )
                        == dict(recomputed_qualification_witness)
                    )
                    if unified_completion_policy
                    else dict(
                        unit[
                            "three_seg_strict_successor_qualification_witness"
                        ]
                    )
                    == dict(recomputed_witness)
                )
            )
        )
    )

def _canonical_independent_audit_source_rows_original(
    rows: list[dict[str, Any]], *, _receipt_source_view: bool = False,
) -> list[dict[str, Any]] | None:
    """Unify only an independently verified empty source-missing marker.

    The classifier records an empty missing-fields list while the projector
    passes the original complete sources.  Their audit computation can share
    the same source identity only after both the actual fields and the explicit
    declaration prove that empty state.  Invalid, unknown or nonempty evidence
    retains the original path.  The caller keeps the original source echo.

    A private receipt view validates even unmarked rows, returns None on any
    unsupported or unverified input, and may omit a redundant declaration only
    when it exactly lists every remaining actual source field. Partial explicit
    declarations (including valid root dir aliases) remain bound unchanged.
    """
    from .source_segment_contract import (
        SOURCE_FIELDS, SOURCE_REJECTIONS, checked_source_rows,
    )

    marker = "_v65_failed_breakout_missing_source_fields"
    explicit = "_v60_observation_explicit_source_fields"
    marked = False
    for row in rows:
        # Check key types before any lookup: unknown collision keys can execute
        # user equality hooks even inside an otherwise ordinary dictionary.
        if type(row) is not dict or any(type(key) is not str for key in row):
            return None if _receipt_source_view else rows
        if marker in row:
            if type(row[marker]) is not list or row[marker]:
                return None if _receipt_source_view else rows
            marked = True
    if not marked and not _receipt_source_view:
        return rows
    if not _plain_independent_graph_cache_value(rows, json_keys=True):
        return None if _receipt_source_view else rows
    required = set(SOURCE_FIELDS)
    for row in rows:
        if (
            not required.issubset(row)
            or type(row["idx"]) is not int
            or type(row["is_sure"]) is not bool
            or any(type(row[field]) not in (int, float) for field in ("p1", "p2", "low", "high"))
            or any(type(row[field]) is not str for field in ("direction", "t1", "t2"))
        ):
            return None if _receipt_source_view else rows
        if row["direction"] not in {"up", "down"} or row["low"] > row["high"]:
            return None if _receipt_source_view else rows
        if "dir" in row and (
            type(row["dir"]) is not str
            or row["dir"].lower() != row["direction"]
        ):
            return None if _receipt_source_view else rows
        if explicit in row:
            declared = row[explicit]
            if type(declared) not in (list, tuple) or any(type(key) is not str for key in declared):
                return None if _receipt_source_view else rows
            declared_fields = set(declared)
        else:
            declared_fields = set(row)
        if "dir" in declared_fields and row.get("dir", "").lower() in {"up", "down"}:
            declared_fields.add("direction")
        if not required.issubset(declared_fields):
            return None if _receipt_source_view else rows
    try:
        checked_source_rows(rows)
    except ValueError as error:
        if error.args and error.args[0] in SOURCE_REJECTIONS:
            return None if _receipt_source_view else rows
        raise
    except OverflowError:
        # Extremely large builtin numbers retain their original audit path.
        return None if _receipt_source_view else rows
    normalized = [
        {key: value for key, value in row.items() if key != marker}
        for row in rows
    ]
    if _receipt_source_view:
        for row in normalized:
            declared = row.get(explicit)
            if type(declared) is list and declared == sorted(
                key for key in row if key != explicit
            ):
                row.pop(explicit)
    return normalized



# Successful source-contract proofs, local to the independent audit owner.
# Exact typed bytes bind every field in order. Store only an action mask:
# never retain mutable sources, an audit decision, or generation evidence.
from . import source_segment_contract as _source_contract
try:
    from ._candidate_binding import plain as _source_plain
except (ImportError, OSError):
    _source_plain = None
_SOURCE_VALIDATORS = tuple(
    (fn, fn.__code__) for fn in (
        _source_contract.checked_source_rows, _plain_independent_graph_cache_value,
        _plain_independent_graph_cache_value_legacy, _canonical_independent_audit_source_rows_original,
    )
)
_SOURCE_FIELDS_NATIVE = _source_contract.SOURCE_FIELDS
_SOURCE_REJECTIONS_NATIVE = _source_contract.SOURCE_REJECTIONS
_SOURCE_LIMIT = 32 * 1024 * 1024
_MISSING = "_v65_failed_breakout_missing_source_fields"
_EXPLICIT = "_v60_observation_explicit_source_fields"


def _audit_rows_key(rows):
    from .search_runtime import current_search_runtime

    if (_source_plain is None or type(rows) is not list or not 64 <= len(rows) <= 16384
            or not _INDEPENDENT_GRAPH_NATIVE_ISFINITE_VERIFIED
            or isfinite is not _INDEPENDENT_GRAPH_NATIVE_ISFINITE
            or _source_contract.math.isfinite is not _INDEPENDENT_GRAPH_NATIVE_ISFINITE
            or _source_contract.SOURCE_FIELDS is not _SOURCE_FIELDS_NATIVE
            or _source_contract.SOURCE_REJECTIONS is not _SOURCE_REJECTIONS_NATIVE
            or type(_source_contract._EPSILON) is not float or _source_contract._EPSILON != 1e-10
            or current_search_runtime() is not None):
        return None
    for fn, (native, code) in zip((
            _source_contract.checked_source_rows, _plain_independent_graph_cache_value,
            _plain_independent_graph_cache_value_legacy,
            _canonical_independent_audit_source_rows_original), _SOURCE_VALIDATORS):
        if fn is not native or fn.__code__ is not code:
            return None
    # Validate *before* marshal: a custom value or key may run callbacks.
    if not _source_plain(rows):
        return None
    try:
        frozen = marshal.dumps(rows, 2)
    except (TypeError, ValueError, OverflowError, RecursionError):
        return None
    return frozen if len(frozen) <= _SOURCE_LIMIT else None


def _canonical_independent_audit_source_rows(rows, *, _receipt_source_view=False):
    original = _canonical_independent_audit_source_rows_original
    owner = _AUDIT_REPLAY_CACHE.get()
    if type(owner) is not dict or type(_receipt_source_view) is not bool:
        return original(rows, _receipt_source_view=_receipt_source_view)
    key = _audit_rows_key(rows)
    if key is None:
        return original(rows, _receipt_source_view=_receipt_source_view)
    book = owner.get("_source_normalization_proofs", ())
    for prior, marked, stripped in book:
        if key != prior:
            continue
        if not _receipt_source_view and not marked:
            return rows
        # Match the original shallow copy and preserve the current caller's
        # nested objects. A cache hit never hands out a previous row.
        result = []
        for row, strip in zip(rows, stripped):
            item = row.copy()
            item.pop(_MISSING, None)
            if _receipt_source_view and strip:
                item.pop(_EXPLICIT, None)
            result.append(item)
        return result
    result = original(rows, _receipt_source_view=_receipt_source_view)
    # Only a validated private receipt view checked ALL fields, even on
    # unmarked rows. An unsuccessful result or changed input is not proof.
    if (_receipt_source_view and result is not None and result is not rows
            and len(result) == len(rows) and _audit_rows_key(rows) == key):
        stripped = bytes(_EXPLICIT in raw and _EXPLICIT not in norm
                         for raw, norm in zip(rows, result))
        charged = len(key) + len(stripped) + 128
        if charged <= _SOURCE_LIMIT:
            while book and (len(book) >= 4 or
                    sum(len(b) + len(mask) + 128 for b, _, mask in book) + charged > _SOURCE_LIMIT):
                book = book[1:]
            owner["_source_normalization_proofs"] = book + (
                (key, any(_MISSING in row for row in rows), stripped),
            )
    return result


def _local_check_digest(value):
    """Bind exact typed inputs. Unsupported data takes the original path."""
    if _plain_independent_graph_cache_value(value):
        try:
            return hashlib.sha256(marshal.dumps(value, 2)).digest()
        except (TypeError, ValueError, OverflowError, RecursionError):
            pass
    return None


class _LocalWalkChecks:
    """Per-request independent walk results, never a full-path receipt.

    Source admission is the auditor's own validated replay-graph lookup.
    The path, window, BSP protections and pending tail are still checked on
    every call. An ordinary walk can depend on the outcome of those checks,
    even when its source coordinates have not moved.
    """
    _MAX_BYTES = 32 * 1024 * 1024
    _MAX_ENTRIES = 4096

    def __init__(self, cache, replay, scope):
        self.entries = cache.setdefault("local_walk_checks", {})
        self.stats = cache["local_walk_work"]
        # Only graphs admitted by the complete independent source digest can
        # be used. No classifier result or caller-provided proof is trusted.
        graph_key = next((k for k, v in cache["graphs"].items() if v is replay), None)
        self.scope = _local_check_digest((graph_key, scope)) if graph_key is not None else None

    def key(self, unit, previous, following, *, relocatable=False):
        if self.scope is None or type(unit) is not dict:
            return None
        # Projection-only annotations are outputs of a previous check. The
        # actual confirmation flag, completion/qualification witnesses, source
        # indices, role declaration and every other unit field remain bound.
        facts = unit.copy()
        for name in ("recursive_projection_blocked", "recursive_projection_block_reason",
                     "recursive_projection_block_issue_types", "recursive_projection_block_side"):
            facts.pop(name, None)
        if relocatable:
            # Only a sequential display ordinal is movable. All evidence,
            # including segment identities, roles and witness frontiers,
            # stays in the independently source-bound, typed comparison.
            facts.pop("final_unit_id")
        value = (self.scope, relocatable, facts, previous, following)
        if (_candidate_encode is not None and _INDEPENDENT_GRAPH_NATIVE_ISFINITE_VERIFIED
                and isfinite is _INDEPENDENT_GRAPH_NATIVE_ISFINITE):
            # Only this local identity uses the optional typed comparison.
            # Keep the full independent source and priority graph keys intact.
            encoded = _candidate_encode(value, 8 * 1024 * 1024)
            if encoded is not None:
                return hashlib.sha256(encoded).digest()
        return _local_check_digest(value)

    def lookup(self, key, *, unit_id=None):
        if key is None:
            self.stats["bypasses"] += 1
            return None
        body = self.entries.get(key)
        if body is not None:
            result = marshal.loads(body)
            old = result["final_unit_id"]
            if unit_id is not None and old != unit_id:
                # A V2 parse numbers centers locally, and derives
                # exactly two display fields from the parent ordinal. Other
                # parsers, local failures and ordered certificates run again.
                # A global window failure is checked afresh above this loop
                # and lives in scope. Preserve that failure verbatim.
                clean = result.get("status") == "pass" and not result.get("issue_types")
                window_failed = (result.get("status") == "fail"
                    and result.get("issue_types") in (
                        ["tail3_window_diagnostic_contract_invalid"],
                        ["tail3_window_diagnostic_contract_invalid",
                         "unconfirmed_unit_must_not_be_a_completed_walk"],
                    ))
                if (not (clean or window_failed)
                        or result.get("center_source") != "complete_walk_role_parser_v2"
                        or result.get("earlier_extreme_completion_audit", {}).get("required")
                        or any(c.get("parent_trend_id") != old
                               for c in result["centers"])):
                    self.stats["misses"] += 1
                    return None
                result["final_unit_id"] = unit_id
                for center in result["centers"]:
                    center["parent_trend_id"] = unit_id
                self.stats["renumbered"] = self.stats.get("renumbered", 0) + 1
            self.stats["hits"] += 1
            return result
        self.stats["misses"] += 1
        return None

    def store(self, key, row):
        # Detach nested witnesses from the mutable report and from later reads.
        try:
            encoded = marshal.dumps(row, 4)
        except (TypeError, ValueError, OverflowError, RecursionError):
            return
        if len(encoded) > self._MAX_BYTES or key in self.entries:
            return
        while self.entries and (len(self.entries) >= self._MAX_ENTRIES
                                or self.stats["bytes"] + len(encoded) > self._MAX_BYTES):
            self.stats["bytes"] -= len(self.entries.pop(next(iter(self.entries))))
        self.entries[key] = encoded
        self.stats["bytes"] += len(encoded)


def _compute_final_same_level_walks_audit(
    same_level_payload: Mapping[str, Any],
    *, _targeted_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Audit final walks without changing any accepted boundary.

    The final units are treated as independent frozen parent groups.  Complete
    L0 walks are parsed with the production v2 role rule; incomplete/unknown
    parses retain the legacy detector as an explicit fallback.
    """
    segments = [dict(row) for row in same_level_payload.get("segments") or []]
    base_level = str(same_level_payload.get("base_level") or "L0").upper()
    from .l0_whole_priority import (
        COLD_SHORT_PENDING_POLICY,
        COLD_SHORT_PENDING_STATUS,
        FORMING_ORIGIN_FAILURE,
        LEFT_BOUNDARY_POLICY,
        LEGACY_AUDIT_RULE_VERSIONS,
        SINGLE_CENTER_DIRECTIONAL_RULE_VERSIONS,
        V68_RULE_VERSION,
        RULE_VERSION,
        _candidate_start_is_directional_p1_p2_extreme,
        _candidate_terminal_is_directional_p1_p2_extreme,
        _candidate_terminal_is_v28_qualified,
        _extreme_waiting_evidence,
        _fixed_origin_break_wait,
        _formed_live_shape_ends,
        _formed_live_waiting_tail_evidence,
        _waiting_tail_anchor_offsets,
        _forming_tail_third_bsp_facts,
        _left_start_extreme_facts,
        _select_left_extreme_anchor,
        _single_center_one_sided_directional_endpoint_facts,
        _new_v28_endpoint_proof_cache,
        _post3_single_center_endpoint_exception_facts,
        _reverse_origin_witness_from_graph,
        _v27_completed_candidate_graph,
        _v27_extreme_reverse_filtered_graph,
        _v27_reverse_structure_confirmation_witness,
        _v30_q0_survivor_graph,
        _v30_three_seg_strict_successor_qualified_graph,
        _v26_structural_completion_path,
        _validated_deferred_selection_offsets,
        build_candidates,
        classify_l0_whole_priority,
        is_uniform_whole_priority,
        same_level_geometry_rows,
        selected_l0_ruleset,
        stable_terminal_unabsorbable_ddgg_witness,
        V9NineRoleFeasibilityIndex,
        recompute_reverse_origin_witness,
        recompute_v27_reverse_origin_witness,
        REVERSE_ORIGIN_FAILURE,
        REVERSE_ORIGIN_POLICY,
    )
    from .v26_tail_scope import (
        retained_source_edge_matches,
        use_cold_full_initialization,
    )
    from .deferred_completion_selection import unpartitioned_full_history_scope
    uniform_rules = bool(
        is_uniform_whole_priority(same_level_payload)
        or same_level_payload.get("rule_version") in LEGACY_AUDIT_RULE_VERSIONS
    )
    root_structure_rules = base_level == "L0" or uniform_rules
    rules = same_level_payload.get("rules") or {}
    endpoint_policy = str(rules.get("endpoint_policy") or "legacy_compatible")
    audited_rule_version = same_level_payload.get("rule_version")
    allow_single_center_one_sided_directional_endpoint = bool(
        audited_rule_version in SINGLE_CENTER_DIRECTIONAL_RULE_VERSIONS
        and RULE_VERSION in SINGLE_CENTER_DIRECTIONAL_RULE_VERSIONS
        and endpoint_policy == "legacy_compatible"
    )
    supported_receipt_rule_version = (
        (audited_rule_version == RULE_VERSION or audited_rule_version in LEGACY_AUDIT_RULE_VERSIONS)
        and rules.get("engine") == audited_rule_version
    )
    formed_live_tail_mode = "whole_only"
    if (
        uniform_rules and selected_l0_ruleset() == "ver9"
        and supported_receipt_rule_version and endpoint_policy == "legacy_compatible"
    ):
        formed_live_tail_mode = "structural"
    rule_profile = resolve_endpoint_rule_profile(endpoint_policy)
    if uniform_rules:
        segments = same_level_geometry_rows(
            segments, base_level=base_level, endpoint_policy=endpoint_policy,
        )
    reported_segments = segments
    # Full callers have different source representations. Targeted requests
    # already share their product's source and need no extra whole-source scan.
    if (
        _targeted_context is None and uniform_rules
        and selected_l0_ruleset() == "ver9" and endpoint_policy == "legacy_compatible"
    ):
        segments = _canonical_independent_audit_source_rows(segments)
    delta = _projection._CURRENT.get()
    if delta is not None and _targeted_context is None:
        rechecked = delta.recheck(same_level_payload, reported_segments)
        if rechecked is not None:
            return rechecked
    paired_l1_members = bool(
        not uniform_rules and base_level == "L1" and selected_l0_ruleset() == "ver9"
    )
    v2_policy = "ver9" if uniform_rules else "legacy"
    third_bsp_context = (
        L0ThirdBspContext(
            segments,
            protect_origin_prefix=rule_profile.protect_origin_prefix,
        )
        if uniform_rules
        else None
    )
    v60_unified_completion_policy = bool(
        uniform_rules
        and selected_l0_ruleset() == "ver9"
        and endpoint_policy == "legacy_compatible"
        and third_bsp_context is not None
        and third_bsp_context.protect_origin_prefix
    )
    # V68 introduced source-replayed confirmed-BSP boundary protection. V69
    # retains that protection while adding a separate endpoint admission
    # channel. A stored V68 receipt therefore still needs the V68 recheck,
    # even though it must not gain the new V69 endpoint qualification.
    protect_confirmed_bsp = bool(
        v60_unified_completion_policy
        and (audited_rule_version == V68_RULE_VERSION or audited_rule_version in SINGLE_CENTER_DIRECTIONAL_RULE_VERSIONS)
    )

    def recheck_formed_live_shape(
        rows: Sequence[Mapping[str, Any]],
        start: int,
        candidate: Mapping[str, Any],
        shape_ends: tuple[int, ...],
    ) -> tuple[bool, dict[str, Any] | None]:
        end = int(candidate.get("end_offset", -1))
        if end not in shape_ends:
            return False, None
        if end + 1 == len(rows):
            return True, None
        hold = _formed_live_waiting_tail_evidence(
            rows, start, candidate, third_bsp_context=third_bsp_context,
            allow_multiple_waiting=formed_live_tail_mode == "structural",
        )
        return hold is not None, hold

    l1_third_bsp_context = (
        L1ThirdBspContext(segments) if paired_l1_members else None
    )
    use_visual_segment_endpoints = base_level != "L0"
    segment_by_idx = {int(row["idx"]): row for row in segments if row.get("idx") is not None}
    # Audit owns a fresh proof cache.  It is scoped to this immutable,
    # normalized source list and never trusts classifier candidate flags.
    v28_endpoint_proof_cache = (
        _new_v28_endpoint_proof_cache(
            segments,
            third_bsp_context=third_bsp_context,
            segment_by_idx=segment_by_idx,
        )
        if third_bsp_context is not None
        else None
    )
    completion_owner = _IndependentAuditCompletionOwner(
        segments, third_bsp_context, segment_by_idx, v28_endpoint_proof_cache, base_level,
    )
    source_positions = {int(row["idx"]): position for position, row in enumerate(segments)}
    min_input_idx = min(segment_by_idx, default=0)
    max_input_idx = max(segment_by_idx, default=0)
    final_units = [dict(row) for row in same_level_payload.get("final_units") or []]
    final_units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))
    # Declared only by full classifier output, not candidate-only audit fixtures.
    # Independently recalculate the selected head's price evidence below.
    first_walk_start = min(
        (int(unit["start_seg_idx"]) for unit in final_units
         if unit.get("unit_type") == "walk"), default=None,
    )
    targeted_context = _targeted_context or {}
    targeted_path = list(targeted_context.get("selected_path") or [])
    requested_range = list(targeted_context.get("requested_range") or [])
    targeted_context_valid = bool(
        len(requested_range) == 2
        and len(final_units) >= 1
        and any(
            int(unit.get("start_seg_idx", -1)) == int(requested_range[0])
            and int(unit.get("end_seg_idx", -1)) == int(requested_range[1])
            and int(unit.get("final_unit_id", -1))
            == int(targeted_context.get("requested_final_unit_id", -2))
            for unit in final_units
        )
        and any(
            int(edge.get("start_seg_idx", -1)) == int(requested_range[0])
            and int(edge.get("end_seg_idx", -1)) == int(requested_range[1])
            for edge in targeted_path
        )
        and targeted_context.get("selected_first_walk_start_seg_idx") is not None
    )
    if targeted_context_valid:
        first_walk_start = int(
            targeted_context["selected_first_walk_start_seg_idx"]
        )
    enforce_left_anchor = bool(
        uniform_rules and (same_level_payload.get("rules") or {}).get("left_boundary_policy")
        == LEFT_BOUNDARY_POLICY
    )
    prefer_long_forming_tail = bool(
        uniform_rules and rule_profile.prefer_long_forming_tail
    )
    terminal_pending_reverse_experiment = bool(
        same_level_payload.get(
            "experimental_pending_reverse_no_extreme_enabled"
        ) is True
        and uniform_rules
        and rule_profile.allow_terminal_pending_reverse_confirmation
    )
    left_anchor = dict(
        (same_level_payload.get("whole_priority_diagnostics") or {}).get(
            "left_boundary_anchor"
        ) or {}
    )
    enforce_directional_head = not (
        uniform_rules
        and endpoint_policy == "legacy_compatible"
        and (same_level_payload.get("rules") or {}).get("left_boundary_policy")
        == "pending_only_frozen_frontier_head"
        and left_anchor.get("policy") == "pending_only_frozen_frontier_head"
        and left_anchor.get("fixed_classification_head") is True
    )
    tail_window = dict(
        (same_level_payload.get("whole_priority_diagnostics") or {}).get(
            "tail_window_optimization"
        )
        or {}
    )
    retained_source_edges = [
        dict(edge) for edge in tail_window.get("retained_source_edges") or []
    ]
    retained_source_identity_valid = all(
        retained_source_edge_matches(segments, edge, base_level)
        for edge in retained_source_edges
    )
    tail_window_evidence_required = bool(
        uniform_rules and rule_profile.prefer_long_forming_tail
    )
    has_confirmed_input_atom = any(
        row.get("is_sure") is not False for row in segments
    )
    required_tail_window_fields = {
        "status",
        "baseline_path_edges",
        "selected_path_edges",
        "classification_domain_start_seg_idx",
        "classification_domain_end_seg_idx",
        "window_unit_limit",
        "window_count_basis",
        "completion_policy",
        "window_expanded_left",
        "physical_suffix_hard_gate_checked_before_selection",
        "selected_terminal_kind",
    }
    tail_window_schema_complete = bool(
        not tail_window_evidence_required
        or not has_confirmed_input_atom
        or (
            required_tail_window_fields.issubset(tail_window)
            and bool(tail_window.get("baseline_path_edges"))
            and bool(tail_window.get("selected_path_edges"))
        )
    )
    tail_window_evidence_missing = bool(
        tail_window_evidence_required
        and (not tail_window or not tail_window_schema_complete)
    )
    baseline_path_edges = list(tail_window.get("baseline_path_edges") or [])
    baseline_window_edges = list(tail_window.get("baseline_window_edges") or [])
    dependency_window_count = len(baseline_window_edges)
    derived_baseline_window_edges = (
        baseline_path_edges[-dependency_window_count:]
        if dependency_window_count else []
    )
    derived_baseline_prefix_edges = (
        baseline_path_edges[:-dependency_window_count]
        if dependency_window_count else baseline_path_edges
    )
    tail_window_declares_enforced = bool(
        tail_window_evidence_required
        and tail_window.get("status") in {"applied", "unchanged"}
        and baseline_path_edges
    )
    selected_window_edges = list(tail_window.get("selected_window_edges") or [])
    selected_path_edges = list(tail_window.get("selected_path_edges") or [])

    def edge_identity(row: Mapping[str, Any]) -> tuple[int, int, str]:
        return (
            int(row.get("start_seg_idx") or -1),
            int(row.get("end_seg_idx") or -1),
            str(row.get("unit_type") or ""),
        )

    domain_start_seg_idx = int(
        tail_window.get("classification_domain_start_seg_idx") or 0
    )
    retained_candidate_graph_valid = True
    if retained_source_edges and domain_start_seg_idx > 0:
        try:
            audit_domain_rows = [
                row for row in segments
                if domain_start_seg_idx <= int(row["idx"]) <= int(
                    tail_window.get("classification_domain_end_seg_idx") or max_input_idx
                )
            ]
            audit_domain_positions = {
                int(row["idx"]): position
                for position, row in enumerate(audit_domain_rows)
            }
            retained_starts = tuple(sorted({
                audit_domain_positions[int(edge["start_seg_idx"])]
                for edge in retained_source_edges
            }))
            # Recompute every retained edge independently, including all of
            # its shorter dependencies. Longer endings cannot establish the
            # exact edge being audited and need not be enumerated.
            retained_end_limits: dict[int, int] = {}
            for edge in retained_source_edges:
                start = audit_domain_positions[int(edge["start_seg_idx"])]
                end = audit_domain_positions[int(edge["end_seg_idx"])]
                retained_end_limits[start] = max(retained_end_limits.get(start, end), end)
            retained_graph, _retained_diagnostics = build_candidates(
                audit_domain_rows,
                endpoint_policy=endpoint_policy,
                third_bsp_context=third_bsp_context,
                apply_third_bsp_gate=True,
                _start_offsets=retained_starts,
                _end_limits=retained_end_limits,
                _segment_by_idx=segment_by_idx,
                _v28_proof_cache=v28_endpoint_proof_cache,
                allow_single_center_one_sided_directional_endpoint=(
                    allow_single_center_one_sided_directional_endpoint
                ),
            )
            for edge in retained_source_edges:
                start = audit_domain_positions[int(edge["start_seg_idx"])]
                end = audit_domain_positions[int(edge["end_seg_idx"])] + 1
                shape_present = any(
                    int(candidate["end_offset"]) + 1 == end
                    and str(candidate["direction"]) == str(edge["direction"])
                    for candidate in retained_graph.get(start, ())
                )
                successor_confirmed = bool(
                    end < len(audit_domain_rows)
                    and audit_domain_rows[end].get("is_sure") is not False
                    and str(audit_domain_rows[end]["direction"])
                    != str(edge["direction"])
                )
                if not shape_present or not successor_confirmed:
                    retained_candidate_graph_valid = False
                    break
        except (KeyError, TypeError, ValueError, IndexError):
            retained_candidate_graph_valid = False
    actual_path_edges = [
        {
            "start_seg_idx": int(unit.get("start_seg_idx") or -1),
            "end_seg_idx": int(unit.get("end_seg_idx") or -1),
            "unit_type": (
                "walk"
                if str(unit.get("unit_type") or "") == "walk"
                else "boundary_pending"
            ),
        }
        for unit in final_units
        if int(unit.get("start_seg_idx") or -1) >= domain_start_seg_idx > 0
    ]
    formal_extreme_certificate = same_level_payload.get("formal_extreme_pending") or {}
    if formal_extreme_certificate.get("status") == "applied":
        parent_unit = formal_extreme_certificate.get("parent_unit") or {}
        parent_start = int(parent_unit.get("start_seg_idx") or -1)
        actual_path_edges = [
            row
            for row in actual_path_edges
            if int(row.get("start_seg_idx") or -1) < parent_start
        ] + [
            {
                "start_seg_idx": parent_start,
                "end_seg_idx": int(parent_unit.get("end_seg_idx") or -1),
                "unit_type": "boundary_pending",
            }
        ]
    actual_terminal_kind = ""
    if final_units and str(final_units[-1].get("unit_type") or "") == "boundary_pending":
        actual_terminal_kind = str(
            final_units[-1].get("forming_kind") or "raw_pending"
        )
    if formal_extreme_certificate.get("status") == "applied":
        actual_terminal_kind = str(
            (formal_extreme_certificate.get("parent_unit") or {}).get(
                "forming_kind"
            )
            or "raw_pending"
        )
    elif (
        final_units
        and str(final_units[-1].get("unit_type") or "") == "residual"
        and str(final_units[-1].get("forming_kind") or "") == "blocked_suffix"
    ):
        actual_terminal_kind = "blocked_suffix"
    actual_terminal_signature = None
    if actual_terminal_kind in {"formed_live", "raw_pending"} and final_units:
        actual_terminal_unit = (
            formal_extreme_certificate.get("parent_unit")
            if formal_extreme_certificate.get("status") == "applied"
            else final_units[-1]
        )
        actual_terminal_signature = (
            int(actual_terminal_unit.get("start_seg_idx") or -1),
            int(actual_terminal_unit.get("end_seg_idx") or -1),
            actual_terminal_kind,
            (
                str(actual_terminal_unit.get("direction") or "")
                if actual_terminal_kind == "formed_live"
                else ""
            ),
        )
    cold_short_claim = bool(
        str(left_anchor.get("status") or "") == COLD_SHORT_PENDING_STATUS
        or any(
            isinstance(unit.get("cold_short_pending_initialization"), Mapping)
            for unit in final_units
        )
        or isinstance(
            tail_window.get("cold_short_pending_initialization"), Mapping
        )
        and (
            tail_window.get("cold_short_pending_initialization") or {}
        ).get("activated")
        is True
    )
    cold_short_terminal = final_units[-1] if final_units else None
    # Derive the exception from the audited sources, never from the wait flag.
    fixed_origin_wait = (
        _fixed_origin_break_wait(segments)
        if not enforce_directional_head and selected_l0_ruleset() == "ver9"
        and audited_rule_version == RULE_VERSION and supported_receipt_rule_version
        and base_level in {"L0", "L1", "L2", "L3"} and not cold_short_claim
        and len(final_units) == 1 and actual_terminal_kind == "raw_pending"
        and tail_window.get("baseline_path_source") == "current_unfrozen_classifier_input"
        else None
    )
    raw_cold_short_shape = bool(
        uniform_rules
        and endpoint_policy == "legacy_compatible"
        and any(row.get("is_sure") is not False for row in segments)
        and isinstance(cold_short_terminal, Mapping)
        and str(cold_short_terminal.get("unit_type") or "")
        == "boundary_pending"
        and 1
        <= len(cold_short_terminal.get("segment_indices") or [])
        <= 2
        and all(
            str(unit.get("unit_type") or "")
            == "historical_prefix_residual"
            for unit in final_units[:-1]
        )
        and len(final_units) <= 2
    )
    pre_v52_partition_reconstruction: dict[str, Any] = {
        "attempted": False,
        "matched_actual_partition": False,
        "actual_signature": [],
        "reconstructed_signature": [],
        "reconstructed_signatures_by_cold_context": {},
        "reconstructed_left_anchors_by_cold_context": {},
        "error": None,
        "errors_by_cold_context": {},
    }
    if raw_cold_short_shape:
        def _partition_signature(units: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
            return [
                {
                    "unit_type": str(unit.get("unit_type") or ""),
                    "start_seg_idx": int(unit.get("start_seg_idx") or -1),
                    "end_seg_idx": int(unit.get("end_seg_idx") or -1),
                    "segment_count": int(unit.get("segment_count") or 0),
                    "segment_indices": [
                        int(value) for value in unit.get("segment_indices") or []
                    ],
                    "direction": str(unit.get("direction") or ""),
                    "start_price": float(unit.get("start_price") or 0.0),
                    "end_price": float(unit.get("end_price") or 0.0),
                    "forming_kind": str(unit.get("forming_kind") or ""),
                    "completion_state": str(unit.get("completion_state") or ""),
                    "is_sure": unit.get("is_sure"),
                    "source_atoms_all_confirmed": unit.get(
                        "source_atoms_all_confirmed"
                    ),
                    "full_source_range_retained": unit.get(
                        "full_source_range_retained"
                    ),
                    "recursive_projection_blocked": unit.get(
                        "recursive_projection_blocked"
                    ),
                    "forbidden_qualification_fields_present": sorted(
                        key
                        for key in (
                            "completion_confirmation_witness",
                            "completion_evidence",
                            "formed_live_structure_evidence",
                            "strict_root_eligible",
                            "soft_three_eligible",
                            "root_qualification",
                            "recursive_qualification_source",
                        )
                        if key in unit
                    ),
                }
                for unit in units
            ]

        pre_v52_partition_reconstruction["attempted"] = True
        pre_v52_partition_reconstruction["actual_signature"] = (
            _partition_signature(final_units)
        )
        def _reconstruct_pre_v52(cold_enabled: bool) -> dict[str, Any]:
            with use_cold_full_initialization(enabled=cold_enabled):
                return classify_l0_whole_priority(
                    segments,
                    symbol=str(same_level_payload.get("symbol") or ""),
                    base_level=base_level,
                    endpoint_policy=endpoint_policy,
                    fixed_classification_head=bool(
                        left_anchor.get("fixed_classification_head") is True
                    ),
                    _allow_cold_short_pending_initialization=False,
                    _emit_completion_frontier=False,
                    _honor_completion_selection_prefix=False,
                )

        for cold_enabled in (False, True):
            context_label = "cold_true" if cold_enabled else "cold_false"
            # A fresh Context is deliberate: audit replay must not inherit
            # capture sinks, deferred selection prefixes, or a tail plan.
            # Replay inputs are already normalized internal source; any
            # exception here is a program failure and must propagate.
            pre_v52_payload = Context().run(
                _reconstruct_pre_v52, cold_enabled
            )
            reconstructed_signature = _partition_signature(
                pre_v52_payload.get("final_units") or []
            )
            pre_v52_partition_reconstruction[
                "reconstructed_signatures_by_cold_context"
            ][context_label] = reconstructed_signature
            pre_v52_partition_reconstruction[
                "reconstructed_left_anchors_by_cold_context"
            ][context_label] = dict(
                (pre_v52_payload.get("whole_priority_diagnostics") or {}).get(
                    "left_boundary_anchor"
                ) or {}
            )
            if not pre_v52_partition_reconstruction[
                "reconstructed_signature"
            ]:
                pre_v52_partition_reconstruction[
                    "reconstructed_signature"
                ] = reconstructed_signature
            if (
                reconstructed_signature
                == pre_v52_partition_reconstruction["actual_signature"]
            ):
                pre_v52_partition_reconstruction[
                    "matched_actual_partition"
                ] = True
    cold_short_shape = bool(
        raw_cold_short_shape
        and not pre_v52_partition_reconstruction["matched_actual_partition"]
    )
    cold_short_required = bool(cold_short_claim or cold_short_shape)
    cold_short_pending_audit: dict[str, Any] = {
        "required": cold_short_required,
        "triggered_by_claim": cold_short_claim,
        "triggered_by_actual_short_partition_shape": cold_short_shape,
        "actual_short_partition_shape_present": raw_cold_short_shape,
        "pre_v52_partition_reconstruction": pre_v52_partition_reconstruction,
        "completed": False,
        "passed": None,
        "issue_types": [],
        "policy": COLD_SHORT_PENDING_POLICY,
        "original_head_status": None,
        "no_legal_history_head_recomputed": None,
        "expected_historical_prefix_segment_indices": [],
        "expected_pending_segment_indices": [],
        "expected_source_geometry": [],
        "expected_pending_unit_geometry": {},
        "actual_pending_unit_geometry": {},
        "hard_gate_checks": {},
    }
    if cold_short_required:
        cold_short_issues: list[str] = []
        scope_evidence = dict(tail_window.get("scope_evidence") or {})
        if not (
            endpoint_policy == "legacy_compatible"
            and selected_l0_ruleset() == "ver9"
            and scope_evidence.get("cold_full_initialization") is True
            and scope_evidence.get("new_level") is True
            and scope_evidence.get("rule_change_rebaseline") is not True
            and int(scope_evidence.get("retained_source_edge_count") or 0) == 0
            and not tail_window.get("retained_source_edges")
            and int(tail_window.get("retained_source_edge_count") or 0) == 0
            and int(tail_window.get("prefix_edge_count") or 0) == 0
            and str(tail_window.get("baseline_path_source") or "")
            == "cold_current_input_unpartitioned_domain"
        ):
            cold_short_issues.append("cold_short_pending_scope_not_verified")
        if str(left_anchor.get("status") or "") != COLD_SHORT_PENDING_STATUS:
            cold_short_issues.append("cold_short_pending_left_anchor_status_invalid")
        if (
            left_anchor.get("head_anchor_original") is not None
            or left_anchor.get("head_anchor_relocated") is not None
            or left_anchor.get("head_anchor_relocation_witness")
            or int(left_anchor.get("relocation_count") or 0) != 0
        ):
            cold_short_issues.append("cold_short_pending_existing_head_or_relocation")

        physical_left = 0
        while (
            physical_left < len(segments)
            and segments[physical_left].get("is_sure") is False
        ):
            physical_left += 1
        confirmed_right = len(segments)
        while (
            confirmed_right > physical_left
            and segments[confirmed_right - 1].get("is_sure") is False
        ):
            confirmed_right -= 1
        original_confirmed_domain = segments[physical_left:confirmed_right]
        complete_physical_domain = segments[physical_left:]
        first_false = next(
            (
                position
                for position, row in enumerate(complete_physical_domain)
                if row.get("is_sure") is False
            ),
            len(complete_physical_domain),
        )
        physical_confirmation_suffix_valid = not any(
            row.get("is_sure") is not False
            for row in complete_physical_domain[first_false:]
        )
        if not original_confirmed_domain or not complete_physical_domain:
            cold_short_issues.append("cold_short_pending_empty_confirmed_domain")
        if not physical_confirmation_suffix_valid:
            cold_short_issues.append(
                "cold_short_pending_unconfirmed_source_not_physical_suffix"
            )

        original_head_status = ""
        original_no_head = False
        if original_confirmed_domain:
            try:
                original_graph, _original_diagnostics = build_candidates(
                    original_confirmed_domain,
                    endpoint_policy=endpoint_policy,
                    third_bsp_context=third_bsp_context,
                    apply_third_bsp_gate=True,
                    _segment_by_idx=segment_by_idx,
                    _v28_proof_cache=v28_endpoint_proof_cache,
                    allow_single_center_one_sided_directional_endpoint=(
                        allow_single_center_one_sided_directional_endpoint
                    ),
                )
                original_start, original_heads, original_anchor = (
                    _select_left_extreme_anchor(
                        original_confirmed_domain, original_graph
                    )
                )
                original_head_status = str(original_anchor.get("status") or "")
                original_no_head = bool(
                    original_start == 0
                    and not original_heads
                    and original_head_status
                    == "no_source_confirmed_extreme_anchor_yet"
                    and int(
                        original_anchor.get("eligible_first_candidate_count") or 0
                    )
                    == 0
                )
            except (KeyError, TypeError, ValueError, IndexError):
                cold_short_issues.append(
                    "cold_short_pending_original_head_reconstruction_failed"
                )
        if not original_no_head:
            cold_short_issues.append(
                "cold_short_pending_original_domain_has_legal_history_head"
            )

        selected_local_start: int | None = None
        if complete_physical_domain and physical_confirmation_suffix_valid:
            for start in range(
                max(0, len(complete_physical_domain) - 2),
                len(complete_physical_domain),
            ):
                if any(
                    row.get("is_sure") is False
                    for row in complete_physical_domain[:start]
                ):
                    continue
                facts = _left_start_extreme_facts(
                    complete_physical_domain,
                    start,
                    len(complete_physical_domain) - 1,
                )
                if facts["start_is_directional_extreme"]:
                    selected_local_start = start
                    break
        if selected_local_start is None:
            cold_short_issues.append(
                "cold_short_pending_complete_physical_tail_has_no_short_origin"
            )
            expected_start = len(segments)
            expected_pending_rows: list[dict[str, Any]] = []
        else:
            expected_start = physical_left + selected_local_start
            expected_pending_rows = segments[expected_start:]
        expected_prefix_rows = segments[:expected_start]
        expected_prefix_indices = [int(row["idx"]) for row in expected_prefix_rows]
        expected_pending_indices = [
            int(row["idx"]) for row in expected_pending_rows
        ]
        expected_geometry = [
            {
                "idx": int(row["idx"]),
                "t1": str(row.get("t1") or ""),
                "p1": float(row["p1"]),
                "t2": str(row.get("t2") or ""),
                "p2": float(row["p2"]),
                "direction": str(row.get("direction") or ""),
                "is_sure": row.get("is_sure") is not False,
            }
            for row in expected_pending_rows
        ]
        expected_types = (
            ["historical_prefix_residual", "boundary_pending"]
            if expected_prefix_indices
            else ["boundary_pending"]
        )
        actual_types = [str(unit.get("unit_type") or "") for unit in final_units]
        if actual_types != expected_types:
            cold_short_issues.append("cold_short_pending_final_unit_shape_mismatch")
        prefix_unit = final_units[0] if expected_prefix_indices and final_units else None
        pending_unit = final_units[-1] if final_units else None
        expected_prefix_direction = (
            "up"
            if expected_prefix_rows
            and float(expected_prefix_rows[-1]["p2"])
            > float(expected_prefix_rows[0]["p1"])
            else "down"
        )
        if expected_prefix_indices and (
            not isinstance(prefix_unit, Mapping)
            or [int(value) for value in prefix_unit.get("segment_indices") or []]
            != expected_prefix_indices
            or int(prefix_unit.get("start_seg_idx") or -1)
            != expected_prefix_indices[0]
            or int(prefix_unit.get("end_seg_idx") or -1)
            != expected_prefix_indices[-1]
            or int(prefix_unit.get("segment_count") or 0)
            != len(expected_prefix_indices)
            or str(prefix_unit.get("direction") or "")
            != expected_prefix_direction
            or prefix_unit.get("start_price")
            != float(expected_prefix_rows[0]["p1"])
            or prefix_unit.get("end_price")
            != float(expected_prefix_rows[-1]["p2"])
            or prefix_unit.get("historical_prefix_excluded") is not True
        ):
            cold_short_issues.append("cold_short_pending_historical_prefix_mismatch")
        expected_pending_direction = (
            "up"
            if expected_pending_rows
            and float(expected_pending_rows[-1]["p2"])
            > float(expected_pending_rows[0]["p1"])
            else "down"
        )
        expected_pending_all_confirmed = bool(
            expected_pending_rows
            and all(
                row.get("is_sure") is not False
                for row in expected_pending_rows
            )
        )
        if (
            not 1 <= len(expected_pending_indices) <= 2
            or not isinstance(pending_unit, Mapping)
            or str(pending_unit.get("unit_type") or "") != "boundary_pending"
            or [int(value) for value in pending_unit.get("segment_indices") or []]
            != expected_pending_indices
            or int(pending_unit.get("start_seg_idx") or -1)
            != expected_pending_indices[0]
            or int(pending_unit.get("end_seg_idx") or -1)
            != expected_pending_indices[-1]
            or int(pending_unit.get("segment_count") or 0)
            != len(expected_pending_indices)
            or str(pending_unit.get("direction") or "")
            != expected_pending_direction
            or pending_unit.get("start_price")
            != float(expected_pending_rows[0]["p1"])
            or pending_unit.get("end_price")
            != float(expected_pending_rows[-1]["p2"])
            or str(pending_unit.get("forming_kind") or "") != "raw_pending"
            or str(pending_unit.get("completion_state") or "") != "forming"
            or pending_unit.get("source_atoms_all_confirmed")
            is not expected_pending_all_confirmed
            or pending_unit.get("full_source_range_retained") is not True
            or pending_unit.get("recursive_projection_blocked") is not True
            or pending_unit.get("is_sure") is not False
        ):
            cold_short_issues.append("cold_short_pending_terminal_unit_mismatch")
        stored_initialization = (
            dict(pending_unit.get("cold_short_pending_initialization") or {})
            if isinstance(pending_unit, Mapping)
            else {}
        )
        if not (
            stored_initialization.get("activated") is True
            and stored_initialization.get("policy")
            == COLD_SHORT_PENDING_POLICY
            and [
                int(value)
                for value in stored_initialization.get("selected_segment_indices")
                or []
            ]
            == expected_pending_indices
            and list(stored_initialization.get("selected_source_geometry") or [])
            == expected_geometry
            and stored_initialization.get("formal_completion") is False
            and stored_initialization.get("strict_root_eligible") is False
            and stored_initialization.get("soft_three_eligible") is False
            and stored_initialization.get("recursive_projection_blocked") is True
        ):
            cold_short_issues.append("cold_short_pending_evidence_mismatch")
        covered = [
            int(value)
            for unit in final_units
            for value in unit.get("segment_indices") or []
        ]
        expected_coverage = [int(row["idx"]) for row in segments]
        if covered != expected_coverage or len(set(covered)) != len(covered):
            cold_short_issues.append("cold_short_pending_exact_once_mismatch")
        forbidden_terminal_fields = {
            "completion_confirmation_witness",
            "completion_evidence",
            "formed_live_structure_evidence",
            "strict_root_eligible",
            "soft_three_eligible",
            "root_qualification",
            "recursive_qualification_source",
        }
        if isinstance(pending_unit, Mapping) and any(
            key in pending_unit for key in forbidden_terminal_fields
        ):
            cold_short_issues.append(
                "cold_short_pending_received_completion_or_root_qualification"
            )
        if (
            any(str(unit.get("unit_type") or "") == "walk" for unit in final_units)
            or same_level_payload.get("confirmed_l1_segments")
            or same_level_payload.get("candidate_l1_segments")
        ):
            cold_short_issues.append(
                "cold_short_pending_created_formal_projection_or_walk"
            )

        origin_ok = bool(
            expected_pending_rows
            and _left_start_extreme_facts(
                expected_pending_rows, 0, len(expected_pending_rows) - 1
            )["start_is_directional_extreme"]
        )
        reverse_origin_ok = bool(
            expected_pending_rows
            and recompute_v27_reverse_origin_witness(
                expected_pending_rows,
                third_bsp_context=third_bsp_context,
                endpoint_policy=endpoint_policy,
                include_break_at_end=True,
            )
            is None
        )
        frontier_ok = bool(
            expected_pending_rows
            and V9OpenRolePrefixIndex(
                expected_pending_rows,
                preserve_non_extreme_front_members=True,
            ).witness()
            is None
        )
        ddgg_ok = bool(
            expected_pending_rows
            and stable_terminal_unabsorbable_ddgg_witness(
                expected_pending_rows
            )
            is None
        )
        bsp_facts = (
            _forming_tail_third_bsp_facts(
                expected_pending_rows,
                third_bsp_context=third_bsp_context,
                preserve_non_extreme_front_members=True,
            )
            if expected_pending_rows
            else {"passed": False}
        )
        if not origin_ok:
            cold_short_issues.append("cold_short_pending_origin_not_directional_extreme")
        if not reverse_origin_ok:
            cold_short_issues.append("cold_short_pending_reverse_origin_gate_failed")
        if not frontier_ok:
            cold_short_issues.append("cold_short_pending_role_frontier_gate_failed")
        if not ddgg_ok:
            cold_short_issues.append("cold_short_pending_ddgg_gate_failed")
        if bsp_facts.get("passed") is not True:
            cold_short_issues.append("cold_short_pending_bsp_gate_failed")
        cold_short_pending_audit.update(
            completed=True,
            passed=not cold_short_issues,
            issue_types=sorted(set(cold_short_issues)),
            original_head_status=original_head_status,
            no_legal_history_head_recomputed=original_no_head,
            expected_historical_prefix_segment_indices=expected_prefix_indices,
            expected_pending_segment_indices=expected_pending_indices,
            expected_source_geometry=expected_geometry,
            expected_pending_unit_geometry=(
                {
                    "start_seg_idx": expected_pending_indices[0],
                    "end_seg_idx": expected_pending_indices[-1],
                    "segment_count": len(expected_pending_indices),
                    "segment_indices": expected_pending_indices,
                    "direction": expected_pending_direction,
                    "start_price": float(expected_pending_rows[0]["p1"]),
                    "end_price": float(expected_pending_rows[-1]["p2"]),
                    "forming_kind": "raw_pending",
                    "completion_state": "forming",
                    "is_sure": False,
                    "recursive_projection_blocked": True,
                }
                if expected_pending_rows
                else {}
            ),
            actual_pending_unit_geometry=(
                {
                    key: pending_unit.get(key)
                    for key in (
                        "start_seg_idx",
                        "end_seg_idx",
                        "segment_count",
                        "segment_indices",
                        "direction",
                        "start_price",
                        "end_price",
                        "forming_kind",
                        "completion_state",
                        "is_sure",
                        "recursive_projection_blocked",
                    )
                }
                if isinstance(pending_unit, Mapping)
                else {}
            ),
            hard_gate_checks={
                "source_confirmation_is_physical_suffix": (
                    physical_confirmation_suffix_valid
                ),
                "origin_directional_p1_p2_extreme": origin_ok,
                "reverse_origin": reverse_origin_ok,
                "role_frontier": frontier_ok,
                "ddgg": ddgg_ok,
                "third_bsp": bsp_facts.get("passed") is True,
            },
        )
    derived_window_start_seg_idx = int(
        tail_window.get("window_start_seg_idx") or 0
    )
    actual_prefix_edges = [
        row
        for row in actual_path_edges
        if int(row["end_seg_idx"]) < derived_window_start_seg_idx
    ]
    classification_units = [
        unit
        for unit in final_units
        if domain_start_seg_idx
        <= int(unit.get("start_seg_idx") or -1)
        <= int(unit.get("end_seg_idx") or -1)
        <= int(tail_window.get("classification_domain_end_seg_idx") or -1)
    ]
    scope_evidence = dict(tail_window.get("scope_evidence") or {})
    history_start_checks = {
        "current_rule_version": supported_receipt_rule_version,
        "legacy_compatible_endpoint_policy": endpoint_policy == "legacy_compatible",
        "verified_unpartitioned_full_history_scope": bool(
            unpartitioned_full_history_scope(scope_evidence)
        ),
        "scope_resolved_without_errors": bool(
            tail_window.get("scope_status") == "resolved"
            and not (tail_window.get("scope_errors") or [])
        ),
        "window_starts_at_classification_domain_head": bool(
            derived_window_start_seg_idx == domain_start_seg_idx
        ),
        "legal_left_anchor_matches_classification_domain": bool(
            enforce_left_anchor
            and left_anchor.get("policy") == LEFT_BOUNDARY_POLICY
            and int(left_anchor.get("anchor_start_seg_idx") or -1)
            == domain_start_seg_idx
        ),
        "no_declared_or_actual_fixed_prefix": bool(
            int(tail_window.get("prefix_edge_count") or 0) == 0
            and not derived_baseline_prefix_edges
            and not actual_prefix_edges
        ),
        "no_declared_or_actual_frozen_units": bool(
            not (same_level_payload.get("frozen_boundaries") or [])
            and not any(unit.get("frozen") is True for unit in classification_units)
        ),
        "no_declared_or_actual_retained_edges": bool(
            not retained_source_edges
            and int(tail_window.get("retained_source_edge_count") or 0) == 0
            and not any(
                unit.get("retained_historical_cut") is True
                for unit in classification_units
            )
        ),
        "actual_classification_cover_starts_at_domain_head": bool(
            (targeted_path if targeted_context_valid else classification_units)
            and int((targeted_path if targeted_context_valid else classification_units)[0].get("start_seg_idx") or -1)
            == domain_start_seg_idx
        ),
    }
    # An open physical tail limits the endpoint optimizer. A BSP confirmed
    # earlier still replays from the same independently verified history head.
    bsp_replay_from_history_start = all(history_start_checks.values())
    v52_audit_policy_checks = {
        **history_start_checks,
        "classification_domain_reaches_physical_tail": (
            int(tail_window.get("classification_domain_end_seg_idx") or -1) == max_input_idx
        ),
    }
    v52_audit_policy_eligible = all(v52_audit_policy_checks.values())
    audit_preparation = None
    audit_cache = _AUDIT_REPLAY_CACHE.get()
    share_audit_preparation = bool(
        # An unconfirmed tail still belongs to the audit cache identity. It
        # prevents endpoint optimization, but does not change an identical
        # independent graph built from the same physical and confirmed rows.
        (v52_audit_policy_eligible or (protect_confirmed_bsp and bsp_replay_from_history_start))
        and base_level in {"L0", "L1", "L2", "L3"}
        and audit_cache is not None
        and audit_cache.get("share_level_preparation")
    )
    deferred_selection_prefix = tail_window.get(
        "deferred_completion_selection_prefix"
    )
    deferred_selection_prefix_present = deferred_selection_prefix is not None
    deferred_selection_applied = (
        tail_window.get("deferred_completion_selection_applied") is True
    )
    unresolved_local_recheck: dict[str, Any] = {
        "required": tail_window.get("status") == "window_unresolved",
        "completed": False,
        "solution_exists": None,
        "error": "",
    }
    v47_formed_live_priority_recheck: dict[str, Any] = {
        "required": bool(
            (
                (
                    rule_profile.allow_same_direction_third_bsp_return_completion
                    and actual_terminal_kind == "formed_live"
                )
                or (
                    formed_live_tail_mode != "whole_only"
                    and actual_terminal_kind == "raw_pending"
                    and segments
                    and (segments[-1].get("is_sure") is True or fixed_origin_wait is not None)
                )
            )
            and tail_window.get("status") in {"applied", "unchanged"}
        ),
        "completed": False,
        "selected_terminal_kind": None,
        "selected_terminal_signature": None,
        "priority_preserved": None,
        "v52_path_origin_quality_first": v52_audit_policy_eligible,
        "v52_policy_checks": dict(v52_audit_policy_checks),
        "validated_selection_prefix": [],
        "deferred_selection_presence_consistent": bool(
            deferred_selection_prefix_present == deferred_selection_applied
        ),
        "native_selection_prefix_validated": False,
        "actual_selection_prefix_bound": False,
        "error": "",
    }
    priority_preverified_v70_audits: dict[int, dict[str, Any]] = {}
    priority_verified_v70_bindings: list[dict[str, Any]] = []
    active_audit_cache = _AUDIT_REPLAY_CACHE.get()
    audit_v70_ctx: Any = None
    audit_v70_bsp_memo: dict[Any, tuple[tuple[int, int], ...]] = (
        active_audit_cache.setdefault("bsp_prefix_matches", {})
        if active_audit_cache is not None
        else {}
    )
    # Both independent_replay=True and False inside this auditor are strictly
    # audit-owned and never share state with the production classifier.
    audit_independent_bsp_memo = audit_v70_bsp_memo
    audit_anchor_replay_cache: dict[Any, Any] = (
        active_audit_cache.setdefault("v70_anchor_replay_cache", {})
        if active_audit_cache is not None
        else {}
    )
    audit_v70_unit_cache: dict[Any, dict[str, Any]] | None = (
        active_audit_cache.setdefault("v70_verified_unit_audits", {})
        if active_audit_cache is not None
        else None
    )
    audit_v70_rebuilt_cache: dict[Any, list[dict[str, Any]]] | None = (
        active_audit_cache.setdefault("v70_rebuilt_anchor_additions", {})
        if active_audit_cache is not None
        else None
    )
    audit_v70_ctx_cache: dict[Any, Any] | None = (
        active_audit_cache.setdefault("v70_prefix_contexts", {})
        if active_audit_cache is not None
        else None
    )

    def _build_domain_v27_completion_replay(replay_end: int) -> dict[str, Any]:
        from .confirmed_reverse_bsp_boundary import (
            use_audit_independent_bsp_memo,
        )
        from .v70_incremental_prefix import use_v70_prefix_context

        kwargs = dict(
            replay_start_seg_idx=domain_start_seg_idx,
            replay_end_seg_idx=replay_end,
            domain_start_seg_idx=domain_start_seg_idx,
            endpoint_policy=endpoint_policy,
            third_bsp_context=third_bsp_context,
            retained_source_edges=retained_source_edges,
            base_level=base_level,
            segment_by_idx=segment_by_idx,
            proof_cache=v28_endpoint_proof_cache,
            enforce_directional_head=enforce_directional_head,
            enable_terminal_pending_reverse_confirmation=(
                terminal_pending_reverse_experiment
            ),
            allow_single_center_one_sided_directional_endpoint=(
                allow_single_center_one_sided_directional_endpoint
            ),
            preparation=audit_preparation,
        )
        if audit_v70_ctx is not None:
            with (
                use_audit_independent_bsp_memo(audit_independent_bsp_memo),
                use_v70_prefix_context(
                    audit_v70_ctx,
                    use_frozen_completions=True,
                    allow_full_native=True,
                ),
            ):
                return _build_v27_completion_audit_replay(segments, **kwargs)
        with use_audit_independent_bsp_memo(audit_independent_bsp_memo):
            return _build_v27_completion_audit_replay(segments, **kwargs)

    def classify_native_for_v70_audit(
        audit_rows,
        fixed_classification_head,
        *,
        prior_anchor_snapshot=(),
        preparation=None,
    ):
        from .earlier_extreme_boundary import (
            disable_earlier_extreme_boundary,
            use_verified_earlier_extreme_anchors,
        )
        from .deferred_completion_selection import (
            suspend_completion_selection_controls,
        )
        from .v26_tail_scope import use_cold_full_initialization

        audit_rows = [dict(row) for row in audit_rows]
        audit_start = int(audit_rows[0]["idx"])
        audit_end = int(audit_rows[-1]["idx"])
        applicable = [
            deepcopy(binding["anchor"])
            for binding in prior_anchor_snapshot
            if (
                not fixed_classification_head
                and audit_start <= int(
                    binding["anchor"]["native_pair_range"][0]
                )
                and int(binding["anchor"]["native_pair_range"][1])
                <= audit_end
            )
        ]
        from . import audit_native_stage
        with suspend_completion_selection_controls(base_level):
            with disable_earlier_extreme_boundary():
                with use_verified_earlier_extreme_anchors(applicable):
                    with (use_cold_full_initialization(enabled=True),
                          audit_native_stage.request(audit_rows)):
                        native = classify_l0_whole_priority(
                            audit_rows,
                            base_level=base_level,
                            endpoint_policy=endpoint_policy,
                            fixed_classification_head=bool(
                                fixed_classification_head
                            ),
                            _single_best_only=True,
                        )
                        if not fixed_classification_head and not prior_anchor_snapshot:
                            audit_native_stage.remember_first(audit_rows, native)
        bundle = {
            "payload": native,
            "completed_edges": [],
            "confirmation_witnesses": {},
        }
        if fixed_classification_head:
            return bundle
        local_context = L0ThirdBspContext(
            audit_rows, protect_origin_prefix=True,
        )
        local_by_idx = {int(row["idx"]): row for row in audit_rows}
        local_cache = _new_v28_endpoint_proof_cache(
            audit_rows,
            third_bsp_context=local_context,
            segment_by_idx=local_by_idx,
        )
        local_replay = _build_v27_completion_audit_replay(
            audit_rows,
            replay_start_seg_idx=int(audit_rows[0]["idx"]),
            replay_end_seg_idx=int(audit_rows[-1]["idx"]),
            domain_start_seg_idx=int(audit_rows[0]["idx"]),
            endpoint_policy=endpoint_policy,
            third_bsp_context=local_context,
            retained_source_edges=(),
            base_level=base_level,
            segment_by_idx=local_by_idx,
            proof_cache=local_cache,
            enforce_directional_head=True,
            enable_terminal_pending_reverse_confirmation=(
                terminal_pending_reverse_experiment
            ),
            allow_single_center_one_sided_directional_endpoint=(
                allow_single_center_one_sided_directional_endpoint
            ),
            preparation=preparation,
        )
        local_rows = local_replay["source_rows"]
        bundle["confirmation_witnesses"] = {
            (
                int(local_rows[int(edge[0])]["idx"]),
                int(local_rows[int(edge[1]) - 1]["idx"]),
            ): dict(witness)
            for edge, witness in (
                local_replay.get("confirmations") or {}
            ).items()
        }
        bundle["completed_edges"] = [
            [
                int(local_rows[int(start)]["idx"]),
                int(local_rows[int(candidate["end_offset"])]["idx"]),
            ]
            for start, options in (
                local_replay.get("completed_graph") or {}
            ).items()
            for candidate in options
        ]
        return bundle
    require_confirmed_bsp_recheck = bool(
        protect_confirmed_bsp and tail_window.get("status") in {"applied", "unchanged"}
        and derived_window_start_seg_idx
    )
    confirmed_bsp_boundaries_preserved = False
    priority_recheck_required = (
        unresolved_local_recheck["required"]
        or v47_formed_live_priority_recheck["required"]
        or require_confirmed_bsp_recheck
    ) and bool(derived_window_start_seg_idx)
    local_audit = (
        base_level == "L0" and _targeted_context is None and share_audit_preparation
        and v60_unified_completion_policy and bsp_replay_from_history_start
        and audited_rule_version == RULE_VERSION and not retained_source_edges
        and not same_level_payload.get("fixed_boundaries")
        and not any(u.get("fixed") or u.get("frozen") or u.get("unit_type") == "unresolved_prefix"
                    for u in final_units)
        and _compute_final_same_level_walks_audit is _AUDIT_RECEIPT_BUILDER
        and getattr(getattr(third_bsp_context, "_bsp_reads", None), "collector", None) is None
    )
    # With an open physical tail the original scope gate below must reject
    # deferred selection. No mutable selection graph can be consumed there.
    # For this case only, the auditor's existing prefix context suffices.
    # Bind every source and configuration input to graph construction. The
    # current V70 claims, cut protections and scope are still checked below.
    priority_key = None
    saved_context = None
    prepared_without_anchors = False
    if local_audit:
        audit_cache.setdefault("local_walk_work", {
            "hits": 0, "misses": 0, "bypasses": 0, "bytes": 0, "graph_hits": 0,
        })
    if (priority_recheck_required and local_audit and deferred_selection_applied
            and deferred_selection_prefix_present and not v52_audit_policy_eligible):
        priority_key = _local_check_digest((
            audit_cache["binding"], base_level, audited_rule_version, rules,
            segments, tail_window.get("classification_domain_start_seg_idx"),
            tail_window.get("classification_domain_end_seg_idx"), derived_window_start_seg_idx,
            left_anchor, scope_evidence, v52_audit_policy_checks, dict(vars(rule_profile)),
            enforce_directional_head, prefer_long_forming_tail, formed_live_tail_mode,
            terminal_pending_reverse_experiment, allow_single_center_one_sided_directional_endpoint,
            third_bsp_context.protect_origin_prefix,
        ))
        prior = audit_cache.get("local_priority_context")
        if (priority_key is not None and prior is not None and priority_key == prior[0]
                and audit_v70_ctx_cache.get(prior[1]) is prior[2]):
            saved_context = prior[2]
            audit_cache["local_walk_work"]["graph_hits"] += 1

    def priority_error(exc):
        error = f"{type(exc).__name__}: {exc}"
        unresolved_local_recheck["error"] = error
        v47_formed_live_priority_recheck["error"] = error

    if priority_recheck_required:
        try:
            domain_start = int(tail_window["classification_domain_start_seg_idx"])
            domain_end = int(tail_window["classification_domain_end_seg_idx"])
            domain_rows = [
                row for row in segments
                if domain_start <= int(row["idx"]) <= domain_end
            ]
            start_by_idx = {
                int(row["idx"]): position
                for position, row in enumerate(domain_rows)
            }
            window_start_offset = start_by_idx[derived_window_start_seg_idx]
            share_preparation = share_audit_preparation and window_start_offset == 0
            v70_priority_units = [
                unit for unit in classification_units
                if str(unit.get("completion_evidence") or "")
                == "earlier_extreme_completed_pair"
                or str(
                    (unit.get("completion_confirmation_witness") or {}).get(
                        "confirmation_channel"
                    )
                    or ""
                ) == "earlier_extreme_completed_pair"
            ]
            # No V70 claim needs a prefix context. Once the independent
            # source preparation has succeeded, the same scope rejection
            # still runs below, without rematerializing an unused graph.
            if (priority_key is not None and share_preparation and not v70_priority_units
                    and saved_context is None
                    and audit_cache.get("prepared_unanchored_scope") == priority_key):
                prepared_without_anchors = True
                audit_cache["local_walk_work"]["graph_hits"] += 1
        except Exception as exc:
            priority_error(exc)
            priority_recheck_required = False
    upper_key = upper_facts = None
    if (priority_recheck_required and targeted_context_valid and base_level == "L1"
            and share_preparation and v52_audit_policy_eligible and protect_confirmed_bsp
            and v60_unified_completion_policy and not retained_source_edges
            and not deferred_selection_applied and not deferred_selection_prefix_present
            and not v70_priority_units and not actual_terminal_kind
            and actual_terminal_signature is None
            and not unresolved_local_recheck["required"] and not cold_short_required
            and len(final_units) == 1 and final_units[0].get("unit_type") == "walk"
            and final_units[0].get("completion_state") == "complete"
            and not final_units[0].get("fixed") and not final_units[0].get("frozen")):
        from . import upper_priority_reuse as _upper
        upper_key, upper_facts = _upper.lookup(
            audit_cache, same_level_payload, third_bsp_context, segments,
            targeted_path, first_walk_start, (
                domain_start, domain_end, window_start_offset, derived_window_start_seg_idx,
                endpoint_policy, dict(vars(rule_profile)), left_anchor, scope_evidence,
                v52_audit_policy_checks, bsp_replay_from_history_start,
                enforce_directional_head, prefer_long_forming_tail, formed_live_tail_mode,
                allow_single_center_one_sided_directional_endpoint, terminal_pending_reverse_experiment,
                third_bsp_context.protect_origin_prefix,
            ),
        )
    if upper_facts is not None:
        # Re-evaluate the original path tests against this call. Only a solved
        # source path can enter the store. There is no supplied pending terminal
        # or stored endpoint hold in the single-complete-walk lane.
        cuts, kind, signature, hold = upper_facts
        actual_walks = {(edge["start_seg_idx"], edge["end_seg_idx"])
                        for edge in targeted_path if edge.get("is_walk") is True}
        confirmed_bsp_boundaries_preserved = all(cut in actual_walks for cut in cuts)
        unresolved_local_recheck.update(
            completed=True, solution_exists=True, selected_terminal_kind=kind,
        )
        v47_formed_live_priority_recheck.update(
            completed=True, selected_terminal_kind=kind, selected_terminal_signature=signature,
            selected_endpoint_hold_evidence=hold, endpoint_hold_evidence_matches=hold is None,
            priority_preserved=signature == actual_terminal_signature and hold is None,
        )
    if (priority_recheck_required and upper_facts is None
            and saved_context is None and not prepared_without_anchors):
        try:
            recheck_candidates, _unused_diagnostics = (
                _build_independent_audit_raw_candidates(
                    domain_rows,
                    endpoint_policy=endpoint_policy,
                    third_bsp_context=third_bsp_context,
                    start_offsets=None if share_preparation else tuple(range(
                        window_start_offset,
                        max(window_start_offset, len(domain_rows) - 2),
                    )),
                    end_limits=None,
                    segment_by_idx=segment_by_idx,
                    proof_cache=v28_endpoint_proof_cache,
                    candidate_builder=build_candidates,
                    physical_segments=segments,
                    base_level=base_level,
                    retained_source_edges=retained_source_edges,
                    domain_start_seg_idx=domain_start,
                    domain_end_seg_idx=domain_end,
                    enforce_directional_head=enforce_directional_head,
                    allow_single_center_one_sided_directional_endpoint=(
                        allow_single_center_one_sided_directional_endpoint
                    ),
                )
            )
            raw_before_head = marshal.dumps(recheck_candidates, 4) if share_preparation else None
            raw_unfiltered_candidates = {
                int(start): [dict(candidate) for candidate in options]
                for start, options in recheck_candidates.items()
            }
            if enforce_directional_head and window_start_offset == 0:
                recheck_candidates[0] = [
                    candidate
                    for candidate in recheck_candidates.get(0, ())
                    if _left_start_extreme_facts(
                        domain_rows, 0, int(candidate["end_offset"])
                    )["start_is_directional_extreme"]
                ]
            structure_candidates = {
                int(start): [dict(candidate) for candidate in options]
                for start, options in recheck_candidates.items()
            }
            raw_structure_candidates = {
                int(start): [dict(candidate) for candidate in options]
                for start, options in structure_candidates.items()
            }
            retained_complete_edges: set[tuple[int, int]] = set()
            for retained in retained_source_edges:
                if not retained_source_edge_matches(segments, retained, base_level):
                    continue
                retained_start = start_by_idx.get(int(retained["start_seg_idx"]))
                retained_end_offset = start_by_idx.get(int(retained["end_seg_idx"]))
                if retained_start is None or retained_end_offset is None:
                    continue
                retained_end = retained_end_offset + 1
                if any(
                    int(candidate["end_offset"]) + 1 == retained_end
                    and str(candidate["direction"]) == str(retained["direction"])
                    for candidate in structure_candidates.get(retained_start, ())
                ):
                    retained_complete_edges.add((retained_start, retained_end))
            q0_structure_candidates, _unused_q0_rejections = (
                _build_independent_audit_q0_graph(
                    domain_rows,
                    structure_candidates,
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=segment_by_idx,
                    proof_cache=v28_endpoint_proof_cache,
                    graph_filter=_v27_extreme_reverse_filtered_graph,
                    allow_single_center_one_sided_directional_endpoint=(
                        allow_single_center_one_sided_directional_endpoint
                    ),
                )
            )
            natural_qualification, recheck_qualification = _build_v30_audit_qualified_graphs(
                domain_rows,
                structure_candidates,
                q0_structure_candidates,
                retained_local_edges=frozenset(retained_complete_edges),
                third_bsp_context=third_bsp_context,
                segment_by_idx=segment_by_idx,
                proof_cache=v28_endpoint_proof_cache,
                qualifier=_v30_three_seg_strict_successor_qualified_graph,
                allow_single_center_one_sided_directional_endpoint=(
                    allow_single_center_one_sided_directional_endpoint
                ),
            )
            natural_structure_candidates = natural_qualification[0]
            natural_structure_edges = frozenset(
                (int(start), int(candidate["end_offset"]) + 1)
                for start, options in natural_structure_candidates.items()
                for candidate in options
            )
            (
                structure_candidates,
                _recheck_reverse_rejections,
                recheck_qualification_witnesses,
            ) = recheck_qualification
            if raw_before_head is not None and not retained_complete_edges:
                audit_preparation = _IndependentAuditPreparation(
                    tuple(domain_rows), third_bsp_context, segment_by_idx,
                    v28_endpoint_proof_cache, endpoint_policy, enforce_directional_head,
                    allow_single_center_one_sided_directional_endpoint,
                    raw_before_head, marshal.dumps((q0_structure_candidates, natural_qualification), 4),
                )
            recheck_strict_seed_graph = _v30_q0_survivor_graph(
                q0_structure_candidates, structure_candidates
            )
            recheck_member_overlap_boundaries: dict[
                tuple[int, int], dict[str, Any]
            ] = {}
            recheck_open_index = V9OpenRolePrefixIndex(
                domain_rows,
                preserve_non_extreme_front_members=(
                    rule_profile.preserve_non_extreme_front_members
                ),
            )
            recheck_nine_index = V9NineRoleFeasibilityIndex(
                domain_rows,
                allow_failed_breakout_return=(
                    rule_profile.preserve_non_extreme_front_members
                ),
            )
            domain_source_start = source_positions[domain_start]
            domain_reaches_physical_tail = (
                source_positions[domain_end] == len(segments) - 1
            )
            terminal_cache: dict[int, bool] = {}
            waiting_tail_evidence: dict[tuple[int, int], dict[str, Any]] = {}
            domain_waiting_anchors = (
                _waiting_tail_anchor_offsets(domain_rows)
                if formed_live_tail_mode == "structural" else ()
            )

            from .l0_whole_priority import _rejected_terminal_origins
            rejected_origins = (
                _rejected_terminal_origins(domain_rows, _candidate_start_is_directional_p1_p2_extreme)
                if rule_profile.require_extreme_forming_origin else None
            )

            def audit_terminal_allowed(start: int, *, observe_break: bool = False) -> bool:
                if not observe_break and start in terminal_cache:
                    return terminal_cache[start]
                if (rejected_origins is not None and type(start) is int
                        and 0 <= start < len(rejected_origins) and rejected_origins[start]
                        and not observe_break):
                    terminal_cache[start] = False
                    return False
                known = domain_rows[start:]
                physical_tail = segments[domain_source_start + start :]
                allowed = bool(known) and not any(
                    row.get("is_sure") is False for row in known
                )
                origin_check_rows = (
                    known
                    if (known and (start > 0 or len(known) >= 3))
                    else physical_tail
                )
                if (
                    allowed
                    and rule_profile.require_extreme_forming_origin
                    and origin_check_rows
                    and not observe_break
                    and not _candidate_start_is_directional_p1_p2_extreme(
                        origin_check_rows,
                        {
                            "start_offset": 0,
                            "end_offset": len(origin_check_rows) - 1,
                            "direction": str(
                                origin_check_rows[0].get("direction") or ""
                            ),
                        },
                    )
                ):
                    allowed = False
                if allowed and _reverse_origin_witness_from_graph(
                    domain_rows,
                    structure_candidates,
                    start,
                    len(domain_rows) - 1,
                    include_break_at_end=True,
                ) is not None:
                    allowed = False
                if allowed and recheck_open_index.witness(
                    start, len(domain_rows) - 1
                ) is not None:
                    allowed = False
                if allowed and stable_terminal_unabsorbable_ddgg_witness(
                    known,
                    allow_failed_breakout_return=(
                        rule_profile.preserve_non_extreme_front_members
                    ),
                ) is not None:
                    allowed = False
                if allowed and endpoint_policy != "legacy_compatible" and len(known) >= 5 and len(known) % 2:
                    from .l0_movement_classifier import (
                        _l0_v2_hard_structure_violations,
                    )
                    if not recheck_nine_index.has_nine_clean_role_interpretation(
                        start, len(domain_rows) - 1
                    ):
                        allowed = False
                    else:
                        known_roles = _detect_complete_walk_internal_centers_v2(
                            known,
                            policy="ver9",
                            preserve_non_extreme_front_members=(
                                rule_profile.preserve_non_extreme_front_members
                            ),
                            _open_role_observation=True,
                        )
                        if known_roles.get("valid") and _l0_v2_hard_structure_violations(
                            {"segment_indices": [int(row["idx"]) for row in known]},
                            segment_by_idx=segment_by_idx,
                            policy="ver9",
                            role_payload=known_roles,
                            _open_role_observation=True,
                        ):
                            allowed = False
                if allowed and recompute_v27_reverse_origin_witness(
                    physical_tail,
                    third_bsp_context=third_bsp_context,
                    endpoint_policy=endpoint_policy,
                    include_break_at_end=True,
                ) is not None:
                    allowed = False
                if allowed and V9OpenRolePrefixIndex(
                    physical_tail,
                    preserve_non_extreme_front_members=(
                        rule_profile.preserve_non_extreme_front_members
                    ),
                ).witness() is not None:
                    allowed = False
                if (
                    allowed
                    and known
                    and stable_terminal_unabsorbable_ddgg_witness(
                        known,
                        allow_failed_breakout_return=(
                            rule_profile.preserve_non_extreme_front_members
                        ),
                    )
                    is not None
                ):
                    allowed = False
                if (
                    allowed
                    and endpoint_policy != "legacy_compatible"
                    and all(row.get("is_sure") is not False for row in physical_tail)
                    and len(physical_tail) >= 5
                    and len(physical_tail) % 2
                ):
                    from .l0_movement_classifier import (
                        _l0_v2_hard_structure_violations,
                    )
                    roles = _detect_complete_walk_internal_centers_v2(
                        physical_tail,
                        policy="ver9",
                        preserve_non_extreme_front_members=(
                            rule_profile.preserve_non_extreme_front_members
                        ),
                        _open_role_observation=True,
                    )
                    if roles.get("valid") and _l0_v2_hard_structure_violations(
                        {"segment_indices": [int(row["idx"]) for row in physical_tail]},
                        segment_by_idx=segment_by_idx,
                        policy="ver9",
                        role_payload=roles,
                        _open_role_observation=True,
                    ):
                        allowed = False
                if (
                    allowed
                    and prefer_long_forming_tail
                    and not _forming_tail_third_bsp_facts(
                        physical_tail,
                        third_bsp_context=third_bsp_context,
                        preserve_non_extreme_front_members=True,
                    )["passed"]
                ):
                    allowed = False
                if not observe_break:
                    terminal_cache[start] = bool(allowed)
                return bool(allowed)

            def audit_formed_live_allowed(
                start: int,
                candidate: Mapping[str, Any],
            ) -> bool:
                if not domain_reaches_physical_tail or not audit_terminal_allowed(start):
                    return False
                anchor = domain_waiting_anchors[start] if domain_waiting_anchors else -1
                allowed, hold = recheck_formed_live_shape(
                    domain_rows, start, candidate,
                    _formed_live_shape_ends(len(domain_rows), formed_live_tail_mode, anchor),
                )
                if hold is not None:
                    waiting_tail_evidence[(start, int(candidate["end_offset"]))] = dict(hold)
                return allowed

            allow_recheck_terminal_pending = bool(
                rule_profile.allow_terminal_pending_reverse_confirmation
                and terminal_pending_reverse_experiment
                and domain_reaches_physical_tail
            )
            recheck_pre_barrier_snapshot: dict[str, Any] = {}
            audit_shared_span_reasons_cache: dict[tuple[int, int, int], list[str]] = {}
            audit_shared_full_tail_reasons_cache: dict[
                tuple[int, int, int, int, int, int], list[str]
            ] = {}
            audit_reason_caches_aux = {
                "shared_span_reasons_cache": audit_shared_span_reasons_cache,
                "shared_full_tail_reasons_cache": audit_shared_full_tail_reasons_cache,
            }
            recheck_candidates, recheck_confirmations = (
                _build_independent_audit_completion_graph(
                    domain_rows,
                    structure_candidates,
                    owner=completion_owner,
                    cache_allowed=bool(share_preparation and v60_unified_completion_policy),
                    terminal_context={
                        "callback": "audit_priority_terminal_v1",
                        "endpoint_policy": endpoint_policy,
                        "prefer_long_forming_tail": prefer_long_forming_tail,
                        "rule_profile": dict(vars(rule_profile)),
                        "domain_source_start": domain_source_start,
                        "domain_reaches_physical_tail": domain_reaches_physical_tail,
                        "scope_evidence": scope_evidence,
                        "policy_checks": v52_audit_policy_checks,
                        "enforce_directional_head": enforce_directional_head,
                        "base_level": base_level,
                    },
                    terminal_memo=terminal_cache,
                    candidate_builder=_v27_completed_candidate_graph,
                    _pre_barrier_snapshot_sink=recheck_pre_barrier_snapshot,
                    _v70_frozen_aux=audit_reason_caches_aux,
                    retained_complete_edges=frozenset(
                        retained_complete_edges
                    ),
                    allow_strict_successor_confirmation=(
                        rule_profile.allow_strict_successor_confirmation
                    ),
                    delayed_reverse_eligible_edges=natural_structure_edges,
                    strict_confirmation_graph=recheck_strict_seed_graph,
                    strict_successor_qualification_witnesses=(
                        recheck_qualification_witnesses
                    ),
                    allow_legal_reverse_origin_break_confirmation=(
                        rule_profile.allow_legal_reverse_origin_break_confirmation
                    ),
                    allow_reverse_third_bsp_completion=(
                        rule_profile.allow_reverse_third_bsp_completion
                    ),
                    allow_same_direction_third_bsp_return_completion=(
                        rule_profile.allow_same_direction_third_bsp_return_completion
                    ),
                    allow_origin_prefix_member_overlap_completion=(
                        rule_profile.allow_origin_prefix_member_overlap_completion
                    ),
                    allow_terminal_pending_reverse_confirmation=allow_recheck_terminal_pending,
                    raw_structure_graph=raw_structure_candidates,
                    terminal_physical_end_offset=len(domain_rows) - 1,
                    terminal_pending_allowed=audit_terminal_allowed,
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=segment_by_idx,
                    proof_cache=v28_endpoint_proof_cache,
                    member_overlap_boundary_sink=(
                        recheck_member_overlap_boundaries
                    ),
                    reuse_nonterminal_suffix=v52_audit_policy_eligible,
                )
            )
            if (
                audit_preparation is not None
                and recheck_pre_barrier_snapshot.get("ready") is True
                and not allow_recheck_terminal_pending
            ):
                audit_preparation = _IndependentAuditPreparation(
                    audit_preparation.rows,
                    audit_preparation.context,
                    audit_preparation.by_idx,
                    audit_preparation.proof_cache,
                    audit_preparation.endpoint_policy,
                    audit_preparation.directional_head,
                    audit_preparation.allow_single_center_one_sided_directional_endpoint,
                    audit_preparation.raw_graph,
                    audit_preparation.qualification,
                    pre_barrier_snapshot=recheck_pre_barrier_snapshot,
                )
        except Exception as exc:
            priority_error(exc)
            priority_recheck_required = False
    if priority_recheck_required and upper_facts is None:
        try:
            rebuilt_anchor_additions: list[dict[str, Any]] = []
            if (
                base_level == "L0"
                and uniform_rules
                and endpoint_policy == "legacy_compatible"
                and v70_priority_units
            ):
                from .confirmed_reverse_bsp_boundary import (
                    use_audit_independent_bsp_memo,
                    use_v70_bsp_prefix_memo,
                )
                from .earlier_extreme_boundary import (
                    rebuild_verified_anchor_additions,
                    use_audit_anchor_replay_cache,
                    use_verified_earlier_extreme_anchors,
                )
                from .earlier_extreme_completion_audit import (
                    audit_earlier_extreme_completion,
                    source_domain_contract_issue,
                    verified_prior_anchor_from_audit,
                )
                from .deferred_completion_selection import (
                    suspend_completion_selection_controls,
                )
                from .v26_tail_scope import use_cold_full_initialization
                from .v70_incremental_prefix import (
                    V70PrefixContext,
                    use_v70_prefix_context,
                )

                # Built exclusively from the auditor's own independently
                # recomputed graphs above; never shares production state.
                v70_domain_digest = hashlib.sha256(
                    marshal.dumps(
                        [
                            (
                                int(row["idx"]),
                                row.get("t1"),
                                row.get("t2"),
                                row.get("p1"),
                                row.get("p2"),
                                row.get("low"),
                                row.get("high"),
                                row.get("direction"),
                                row.get("is_sure"),
                            )
                            for row in domain_rows
                        ],
                        2,
                    )
                ).hexdigest()
                v70_ctx_key = (
                    v70_domain_digest,
                    endpoint_policy,
                    bool(third_bsp_context.protect_origin_prefix),
                    bool(rule_profile.preserve_non_extreme_front_members),
                    bool(enforce_directional_head and window_start_offset == 0),
                    bool(allow_single_center_one_sided_directional_endpoint),
                )
                fresh_priority_context = False
                if saved_context is not None:
                    audit_v70_ctx = saved_context
                elif audit_v70_ctx_cache is not None and v70_ctx_key in audit_v70_ctx_cache:
                    audit_v70_ctx = audit_v70_ctx_cache[v70_ctx_key]
                else:
                    fresh_priority_context = True
                    audit_v70_ctx = V70PrefixContext(
                        domain=domain_rows,
                        raw_candidates=raw_unfiltered_candidates,
                        raw_diagnostics={},
                        q0_candidates=q0_structure_candidates,
                        qualified_candidates=structure_candidates,
                        v30_witnesses=recheck_qualification_witnesses,
                        v47_boundaries=recheck_member_overlap_boundaries,
                        completed_candidates=recheck_candidates,
                        completion_confirmations=recheck_confirmations,
                        policy=endpoint_policy,
                        protect_origin_prefix=bool(
                            third_bsp_context.protect_origin_prefix
                        ),
                        preserve_non_extreme_front_members=bool(
                            rule_profile.preserve_non_extreme_front_members
                        ),
                        head_start_filtered=bool(
                            enforce_directional_head and window_start_offset == 0
                        ),
                        allow_single_center_one_sided=bool(
                            allow_single_center_one_sided_directional_endpoint
                        ),
                        pre_barrier_snapshot=(
                            recheck_pre_barrier_snapshot
                            if recheck_pre_barrier_snapshot.get("ready") is True
                            else None
                        ),
                        shared_span_reasons_cache=audit_shared_span_reasons_cache,
                        shared_full_tail_reasons_cache=audit_shared_full_tail_reasons_cache,
                    )
                    if audit_v70_ctx_cache is not None:
                        if len(audit_v70_ctx_cache) >= 2:
                            audit_v70_ctx_cache.pop(next(iter(audit_v70_ctx_cache)))
                        audit_v70_ctx_cache[v70_ctx_key] = audit_v70_ctx

                protected_cut_list = list(
                    tail_window.get("confirmed_reverse_bsp_cut_ranges") or []
                )
                protected_cut_key = tuple(
                    (int(item[0]), int(item[1]))
                    for item in protected_cut_list
                    if isinstance(item, (list, tuple)) and len(item) == 2
                )

                from . import audit_native_stage
                with (
                    audit_native_stage.pass_scope(
                        audit_v70_ctx if fresh_priority_context else None,
                        audit_anchor_replay_cache, audit_independent_bsp_memo,
                    ) as audit_queries,
                    use_audit_anchor_replay_cache(audit_anchor_replay_cache),
                    use_v70_bsp_prefix_memo(audit_v70_bsp_memo),
                    use_audit_independent_bsp_memo(audit_independent_bsp_memo),
                    use_v70_prefix_context(
                        audit_v70_ctx,
                        use_frozen_completions=True,
                        allow_full_native=True,
                    ),
                ):
                    audit_queries.repeat_hint = audit_native_stage.same_instant(v70_priority_units)
                    for v70_unit in v70_priority_units:
                        source_issue = source_domain_contract_issue(
                            v70_unit, domain_rows,
                        )
                        if source_issue is not None:
                            raise RuntimeError(
                                f"V70 priority anchor source invalid: {source_issue}"
                            )
                        declared_v70 = v70_unit.get(
                            "completion_confirmation_witness"
                        ) or {}
                        current_pair = list(
                            declared_v70.get("native_pair_range") or []
                        )
                        current_decision = int(
                            declared_v70.get(
                                "boundary_decision_asof_seg_idx", -1
                            )
                        )
                        prior_snapshot = tuple(
                            deepcopy(binding)
                            for binding in priority_verified_v70_bindings
                            if (
                                len(current_pair) == 2
                                and int(
                                    binding["anchor"][
                                        "boundary_decision_asof_seg_idx"
                                    ]
                                ) < current_decision
                                and int(
                                    binding["anchor"]["native_pair_range"][1]
                                ) < int(current_pair[0])
                            )
                        )
                        unit_cache_key = (
                            v70_domain_digest,
                            int(v70_unit.get("start_seg_idx", -1)),
                            int(v70_unit.get("end_seg_idx", -1)),
                            str(v70_unit.get("direction") or ""),
                            str(v70_unit.get("completion_evidence") or ""),
                            v70_unit.get("completion_confirming_seg_idx"),
                            json.dumps(declared_v70, sort_keys=True, default=str),
                            tuple(
                                str(binding.get("anchor_revision") or "")
                                for binding in prior_snapshot
                            ),
                            protected_cut_key,
                            bool(allow_single_center_one_sided_directional_endpoint),
                            bool(terminal_pending_reverse_experiment),
                        )
                        if (
                            audit_v70_unit_cache is not None
                            and unit_cache_key in audit_v70_unit_cache
                        ):
                            rebuilt_audit = deepcopy(
                                audit_v70_unit_cache[unit_cache_key]
                            )
                        else:
                            rebuilt_audit = audit_earlier_extreme_completion(
                                v70_unit,
                                domain_rows,
                                classify_native=lambda rows, fixed, snapshot=prior_snapshot: (
                                    classify_native_for_v70_audit(
                                        rows,
                                        fixed,
                                        prior_anchor_snapshot=snapshot,
                                    )
                                ),
                                external_protected_ranges=protected_cut_list,
                                verified_prior_anchors=prior_snapshot,
                            )
                            if (
                                audit_v70_unit_cache is not None
                                and rebuilt_audit.get("passed") is True
                            ):
                                audit_v70_unit_cache[unit_cache_key] = deepcopy(
                                    rebuilt_audit
                                )
                        if rebuilt_audit.get("passed") is not True:
                            raise RuntimeError(
                                "V70 priority anchor independent replay failed: "
                                f"{rebuilt_audit.get('reason')}"
                            )
                        v70_unit_id = int(v70_unit.get("final_unit_id", -1))
                        priority_preverified_v70_audits[v70_unit_id] = (
                            deepcopy(rebuilt_audit)
                        )
                        priority_verified_v70_bindings.append(
                            verified_prior_anchor_from_audit(
                                v70_unit_id, rebuilt_audit, domain_rows,
                            )
                        )
                        audit_native_stage.approve(
                            audit_queries, priority_verified_v70_bindings[-1], rebuilt_audit,
                        )

                    # This private cold mode only reconstructs anchors whose
                    # decision slice and certificate were independently verified
                    # above.  It grants no caller permission to initialize,
                    # rebaseline, migrate, freeze, or publish.  Requiring the
                    # caller's current V52 scope here would incorrectly reject a
                    # valid historical decision after an excluded history head, an
                    # unconfirmed physical suffix, or a verified rule-change
                    # rebaseline.
                    fixed_head_flag = bool(
                        left_anchor.get("fixed_classification_head") is True
                    )
                    rebuilt_cache_key = (
                        v70_domain_digest,
                        tuple(
                            str(binding.get("anchor_revision") or "")
                            for binding in priority_verified_v70_bindings
                        ),
                        protected_cut_key,
                        fixed_head_flag,
                    )
                    if (
                        audit_v70_rebuilt_cache is not None
                        and rebuilt_cache_key in audit_v70_rebuilt_cache
                    ):
                        rebuilt_anchor_additions = deepcopy(
                            audit_v70_rebuilt_cache[rebuilt_cache_key]
                        )
                    else:
                        with use_cold_full_initialization(enabled=True):
                            with suspend_completion_selection_controls(base_level):
                                with use_verified_earlier_extreme_anchors([
                                    binding["anchor"]
                                    for binding in priority_verified_v70_bindings
                                ]):
                                    rebuilt_anchor_additions = (
                                        rebuild_verified_anchor_additions(
                                            physical_rows=domain_rows,
                                            domain=domain_rows,
                                            protected_ranges=protected_cut_list,
                                            fixed_classification_head=fixed_head_flag,
                                        )
                                    )
                        if audit_v70_rebuilt_cache is not None:
                            audit_v70_rebuilt_cache[rebuilt_cache_key] = deepcopy(
                                rebuilt_anchor_additions
                            )
                v47_formed_live_priority_recheck[
                    "private_verified_anchor_cold_replay"
                ] = True

            if rebuilt_anchor_additions and saved_context is None:
                # A caller-supplied completion prefix may contain a previously
                # verified V70 pair.  Add both independently rebuilt sides
                # before validating that prefix; otherwise the validator sees
                # only the unanchored native graph and rejects the real edge.
                for addition in rebuilt_anchor_additions:
                    for edge_name, candidate_name, witness_name in (
                        ("left_edge", "left_candidate", "witness"),
                        ("right_edge", "right_candidate", "right_witness"),
                    ):
                        edge_start, edge_end = addition[edge_name]
                        candidate = dict(addition[candidate_name])
                        recheck_candidates.setdefault(int(edge_start), [])
                        recheck_candidates[int(edge_start)] = [
                            current
                            for current in recheck_candidates[int(edge_start)]
                            if int(current.get("end_offset", -1)) + 1
                            != int(edge_end)
                        ] + [candidate]
                        recheck_confirmations[
                            (int(edge_start), int(edge_end))
                        ] = deepcopy(dict(addition[witness_name]))

            audit_selection_prefix: tuple[tuple[int, int], ...] = ()
            if deferred_selection_prefix_present != deferred_selection_applied:
                raise RuntimeError(
                    "deferred audit selection prefix/applied declaration mismatch"
                )
            if deferred_selection_prefix is not None:
                if not v52_audit_policy_eligible:
                    if (priority_key is not None and share_preparation and not v70_priority_units
                            and saved_context is None and not prepared_without_anchors):
                        audit_cache["prepared_unanchored_scope"] = priority_key
                    if (priority_key is not None and audit_v70_ctx is not None
                            and saved_context is None and share_preparation
                            and audit_v70_ctx_cache.get(v70_ctx_key) is audit_v70_ctx):
                        # Store only the prepared context, never a decision,
                        # a failure, or permission to bypass the scope check.
                        audit_cache["local_priority_context"] = (
                            priority_key, v70_ctx_key, audit_v70_ctx,
                        )
                    raise RuntimeError(
                        "deferred audit selection requires independently verified "
                        "unfrozen full-history scope"
                    )
                audit_selection_prefix = _validated_deferred_selection_offsets(
                    deferred_selection_prefix,
                    domain=domain_rows,
                    completed_candidates=recheck_candidates,
                    completion_confirmations=recheck_confirmations,
                )
                v47_formed_live_priority_recheck[
                    "native_selection_prefix_validated"
                ] = True
                v47_formed_live_priority_recheck[
                    "validated_selection_prefix"
                ] = [list(edge) for edge in audit_selection_prefix]
                for position, (prefix_start, prefix_end) in enumerate(
                    audit_selection_prefix
                ):
                    if position >= len(classification_units):
                        raise RuntimeError(
                            "deferred audit selection prefix exceeds materialized units"
                        )
                    actual_unit = classification_units[position]
                    matching_directions = {
                        str(candidate.get("direction") or "")
                        for candidate in recheck_candidates.get(prefix_start, ())
                        if int(candidate.get("end_offset", -1)) + 1 == prefix_end
                    }
                    expected_start = int(domain_rows[prefix_start]["idx"])
                    expected_end = int(domain_rows[prefix_end - 1]["idx"])
                    if (
                        str(actual_unit.get("unit_type") or "") != "walk"
                        or int(actual_unit.get("start_seg_idx") or -1)
                        != expected_start
                        or int(actual_unit.get("end_seg_idx") or -1)
                        != expected_end
                        or len(matching_directions) != 1
                        or str(actual_unit.get("direction") or "")
                        != next(iter(matching_directions), "")
                    ):
                        raise RuntimeError(
                            "deferred audit selection prefix does not match the "
                            "materialized completed path"
                        )
                v47_formed_live_priority_recheck[
                    "actual_selection_prefix_bound"
                ] = True

            if rebuilt_anchor_additions:
                last_addition = rebuilt_anchor_additions[-1]
                forced_edges = [
                    (int(start), int(end))
                    for start, end, is_walk in (
                        last_addition.get("predecessor_edges") or ()
                    )
                    if bool(is_walk) and int(start) >= window_start_offset
                ]
                forced_edges.extend([
                    tuple(int(value) for value in last_addition["left_edge"]),
                    tuple(int(value) for value in last_addition["right_edge"]),
                ])
                verified_prefix = tuple(forced_edges)
                expected_start = window_start_offset
                for start, end in verified_prefix:
                    if start != expected_start or not start < end:
                        raise RuntimeError(
                            "independently rebuilt V70 selection prefix is "
                            "not contiguous from the audit window"
                        )
                    expected_start = end
                materialized_prefix = [
                    (
                        start_by_idx[int(unit["start_seg_idx"])],
                        start_by_idx[int(unit["end_seg_idx"])] + 1,
                    )
                    for unit in classification_units
                    if (
                        str(unit.get("unit_type") or "") == "walk"
                        and int(unit.get("start_seg_idx", -1))
                        in start_by_idx
                        and int(unit.get("end_seg_idx", -1))
                        in start_by_idx
                        and window_start_offset
                        <= start_by_idx[int(unit["start_seg_idx"])]
                        < expected_start
                    )
                ]
                if materialized_prefix != list(verified_prefix):
                    raise RuntimeError(
                        "independently rebuilt V70 selection prefix does not "
                        "match the materialized completed path"
                    )
                if audit_selection_prefix:
                    shared = min(
                        len(audit_selection_prefix), len(verified_prefix)
                    )
                    if (
                        audit_selection_prefix[:shared]
                        != verified_prefix[:shared]
                    ):
                        raise RuntimeError(
                            "deferred and V70 audit selection prefixes conflict"
                        )
                    audit_selection_prefix = (
                        audit_selection_prefix
                        if len(audit_selection_prefix) >= len(verified_prefix)
                        else verified_prefix
                    )
                else:
                    audit_selection_prefix = verified_prefix
                v47_formed_live_priority_recheck.update(
                    verified_v70_anchor_count=len(
                        priority_verified_v70_bindings
                    ),
                    verified_v70_selection_prefix=[
                        list(edge) for edge in verified_prefix
                    ],
                    native_selection_prefix_validated=True,
                    actual_selection_prefix_bound=True,
                )

            recheck_mandatory_edges = frozenset(
                (int(edge[0]), int(edge[1]))
                for edge, witness in recheck_member_overlap_boundaries.items()
                if str(witness.get("confirmation_channel") or "")
                == "entry_tail_reference_third_bsp"
                and str(witness.get("hard_cut_kind") or "")
                == "reached_legal_entry_tail_reference"
            )

            def rebuild_confirmed_bsp_audit_graph(barriers):
                nonlocal recheck_candidates
                nonlocal recheck_confirmations
                recheck_candidates, recheck_confirmations = (
                    _build_independent_audit_completion_graph(
                        domain_rows,
                        structure_candidates,
                        owner=completion_owner,
                        cache_allowed=bool(
                            share_preparation and v60_unified_completion_policy
                        ),
                        terminal_context={
                            "callback": "audit_confirmed_bsp_constrained_v1",
                            "endpoint_policy": endpoint_policy,
                            "prefer_long_forming_tail": (
                                prefer_long_forming_tail
                            ),
                            "rule_profile": dict(vars(rule_profile)),
                            "domain_source_start": domain_source_start,
                            "domain_reaches_physical_tail": (
                                domain_reaches_physical_tail
                            ),
                            "scope_evidence": scope_evidence,
                            "policy_checks": v52_audit_policy_checks,
                            "enforce_directional_head": (
                                enforce_directional_head
                            ),
                            "base_level": base_level,
                        },
                        terminal_memo=terminal_cache,
                        candidate_builder=_v27_completed_candidate_graph,
                        _pre_barrier_snapshot=(
                            recheck_pre_barrier_snapshot
                            if recheck_pre_barrier_snapshot.get("ready") is True
                            else None
                        ),
                        _v70_frozen_aux=audit_reason_caches_aux,
                        retained_complete_edges=frozenset(
                            retained_complete_edges
                        ),
                        allow_strict_successor_confirmation=(
                            rule_profile.allow_strict_successor_confirmation
                        ),
                        delayed_reverse_eligible_edges=(
                            natural_structure_edges
                        ),
                        strict_confirmation_graph=recheck_strict_seed_graph,
                        strict_successor_qualification_witnesses=(
                            recheck_qualification_witnesses
                        ),
                        allow_legal_reverse_origin_break_confirmation=(
                            rule_profile.allow_legal_reverse_origin_break_confirmation
                        ),
                        allow_reverse_third_bsp_completion=(
                            rule_profile.allow_reverse_third_bsp_completion
                        ),
                        allow_same_direction_third_bsp_return_completion=(
                            rule_profile.allow_same_direction_third_bsp_return_completion
                        ),
                        allow_origin_prefix_member_overlap_completion=(
                            rule_profile.allow_origin_prefix_member_overlap_completion
                        ),
                        allow_terminal_pending_reverse_confirmation=bool(
                            rule_profile.allow_terminal_pending_reverse_confirmation
                            and terminal_pending_reverse_experiment
                            and domain_reaches_physical_tail
                        ),
                        raw_structure_graph=raw_structure_candidates,
                        terminal_physical_end_offset=(
                            len(domain_rows) - 1
                        ),
                        terminal_pending_allowed=audit_terminal_allowed,
                        third_bsp_context=third_bsp_context,
                        segment_by_idx=segment_by_idx,
                        proof_cache=v28_endpoint_proof_cache,
                        member_overlap_boundary_sink=(
                            recheck_member_overlap_boundaries
                        ),
                        reuse_nonterminal_suffix=(
                            v52_audit_policy_eligible
                        ),
                        completion_barriers=barriers,
                    )
                )
                if rebuilt_anchor_additions:
                    barrier_set = {
                        (int(b_start), int(b_end)) for b_start, b_end in barriers
                    }
                    for addition in rebuilt_anchor_additions:
                        left_e = (
                            int(addition["left_edge"][0]),
                            int(addition["left_edge"][1]),
                        )
                        right_e = (
                            int(addition["right_edge"][0]),
                            int(addition["right_edge"][1]),
                        )
                        if any(
                            (left_e[0] < b_end and b_start < right_e[1])
                            and (b_start, b_end) not in {left_e, right_e}
                            for b_start, b_end in barrier_set
                        ):
                            continue
                        for edge_name, candidate_name, witness_name in (
                            ("left_edge", "left_candidate", "witness"),
                            ("right_edge", "right_candidate", "right_witness"),
                        ):
                            edge_start, edge_end = addition[edge_name]
                            candidate = dict(addition[candidate_name])
                            recheck_candidates.setdefault(int(edge_start), [])
                            recheck_candidates[int(edge_start)] = [
                                current
                                for current in recheck_candidates[int(edge_start)]
                                if int(current.get("end_offset", -1)) + 1
                                != int(edge_end)
                            ] + [candidate]
                            recheck_confirmations[
                                (int(edge_start), int(edge_end))
                            ] = deepcopy(dict(addition[witness_name]))
                return recheck_candidates, recheck_confirmations

            from contextlib import nullcontext
            from .confirmed_reverse_bsp_boundary import (
                use_audit_independent_bsp_memo,
            )
            from .v70_incremental_prefix import use_v70_prefix_context

            recheck_v70_cm = (
                use_v70_prefix_context(
                    audit_v70_ctx,
                    use_frozen_completions=True,
                    allow_full_native=True,
                )
                if audit_v70_ctx is not None
                else nullcontext()
            )
            def audit_raw_frontier(start: int) -> bool:
                observe = start == 0 and fixed_origin_wait is not None and not recheck_candidates.get(0)
                return audit_terminal_allowed(start, observe_break=observe)

            with use_audit_independent_bsp_memo(audit_independent_bsp_memo), recheck_v70_cm:
                rechecked_path, _recheck_counts = _v26_structural_completion_path(
                    len(domain_rows),
                    recheck_candidates,
                    structure_candidates=structure_candidates,
                    domain=domain_rows,
                    window_start=window_start_offset,
                    prior_direction=str(
                        tail_window.get("window_left_predecessor_direction") or ""
                    ),
                    formed_live_allowed=audit_formed_live_allowed,
                    raw_pending_allowed=(audit_raw_frontier if fixed_origin_wait is not None
                                         else audit_terminal_allowed),
                    retained_complete_edges=frozenset(retained_complete_edges),
                    member_overlap_completed_edges=frozenset(
                        recheck_member_overlap_boundaries
                    ),
                    mandatory_completed_edges=recheck_mandatory_edges,
                    confirmed_bsp_level=base_level if protect_confirmed_bsp else None,
                    independent_bsp_replay=True,
                    bsp_replay_from_history_start=bsp_replay_from_history_start,
                    allow_single_center_one_sided_directional_endpoint=(
                        allow_single_center_one_sided_directional_endpoint
                    ),
                    confirmed_bsp_graph_rebuild=(
                        rebuild_confirmed_bsp_audit_graph
                        if protect_confirmed_bsp
                        else None
                    ),
                    completion_confirmation_sink=recheck_confirmations,
                    third_bsp_context=third_bsp_context,
                    segment_by_idx=segment_by_idx,
                    proof_cache=v28_endpoint_proof_cache,
                    candidates_already_endpoint_qualified=True,
                    structure_domain_reaches_physical_tail=domain_reaches_physical_tail,
                    prefer_long_forming_tail=prefer_long_forming_tail,
                    selection_prefix=audit_selection_prefix,
                    path_origin_quality_first=v52_audit_policy_eligible,
                    formed_live_tail_mode=formed_live_tail_mode,
                )
            unresolved_local_recheck.update(
                completed=True,
                solution_exists=rechecked_path is not None,
                selected_terminal_kind=str(
                    _recheck_counts.get("selected_terminal_kind") or ""
                ),
            )
            if targeted_context_valid:
                walk_rows = (edge for edge in targeted_path if edge.get("is_walk") is True)
            else:
                walk_rows = (unit for unit in classification_units if unit.get("unit_type") == "walk")
            actual_walks = {(row["start_seg_idx"], row["end_seg_idx"]) for row in walk_rows}
            confirmed_bsp_boundaries_preserved = all(
                tuple(cut) in actual_walks
                for cut in _recheck_counts.get("confirmed_reverse_bsp_cut_ranges", ())
            )
            recomputed_terminal_kind = str(
                _recheck_counts.get("selected_terminal_kind") or ""
            )
            rechecked_terminal_edges = (
                [edge for edge in rechecked_path.edges if not edge[2]]
                if rechecked_path is not None
                else []
            )
            recomputed_terminal_signature = None
            recomputed_endpoint_hold_evidence = None
            if rechecked_terminal_edges:
                terminal_start, terminal_end, _is_walk = (
                    rechecked_terminal_edges[-1]
                )
                # The decision uses only confirmed atoms. The observation also
                # covers the contiguous unconfirmed suffix, checked separately.
                terminal_end_idx = int(domain_rows[int(terminal_end) - 1]["idx"])
                if (fixed_origin_wait is not None and recomputed_terminal_kind == "raw_pending"
                        and terminal_start == 0 and terminal_end == len(domain_rows)
                        and terminal_end_idx == fixed_origin_wait["confirmed_frontier_seg_idx"]):
                    terminal_end_idx = fixed_origin_wait["physical_read_frontier_seg_idx"]
                recomputed_terminal_signature = (
                    int(domain_rows[int(terminal_start)]["idx"]),
                    terminal_end_idx,
                    recomputed_terminal_kind,
                    (
                        str(
                            domain_rows[int(terminal_start)].get("direction")
                            or ""
                        )
                        if recomputed_terminal_kind == "formed_live"
                        else ""
                    ),
                )
                if recomputed_terminal_kind == "formed_live":
                    selected_formed_candidates = [
                        candidate
                        for candidate in structure_candidates.get(
                            int(terminal_start), ()
                        )
                        if str(candidate.get("direction") or "")
                        == recomputed_terminal_signature[3]
                        and audit_formed_live_allowed(
                            int(terminal_start), candidate
                        )
                    ]
                    if selected_formed_candidates:
                        selected_formed = selected_formed_candidates[0]
                        recomputed_endpoint_hold_evidence = (
                            waiting_tail_evidence.get(
                                (
                                    int(terminal_start),
                                    int(selected_formed.get("end_offset", -1)),
                                )
                            )
                        )
            stored_endpoint_hold_evidence = (
                final_units[-1].get("endpoint_hold_evidence")
                if final_units
                and actual_terminal_kind == "formed_live"
                else None
            )
            endpoint_hold_evidence_matches = bool(
                (
                    stored_endpoint_hold_evidence is None
                    and recomputed_endpoint_hold_evidence is None
                )
                or (
                    isinstance(stored_endpoint_hold_evidence, Mapping)
                    and recomputed_endpoint_hold_evidence is not None
                    and dict(stored_endpoint_hold_evidence)
                    == recomputed_endpoint_hold_evidence
                )
            )
            v47_formed_live_priority_recheck.update(
                completed=True,
                selected_terminal_kind=recomputed_terminal_kind,
                selected_terminal_signature=recomputed_terminal_signature,
                selected_endpoint_hold_evidence=(
                    recomputed_endpoint_hold_evidence
                ),
                endpoint_hold_evidence_matches=(
                    endpoint_hold_evidence_matches
                ),
                priority_preserved=bool(
                    rechecked_path is not None
                    and recomputed_terminal_signature
                    == actual_terminal_signature
                    and endpoint_hold_evidence_matches
                ),
            )
            if upper_key is not None and rechecked_path is not None and confirmed_bsp_boundaries_preserved:
                _upper.remember(
                    audit_cache, upper_key, _recheck_counts.get("confirmed_reverse_bsp_cut_ranges", ()),
                    recomputed_terminal_kind, recomputed_terminal_signature,
                    recomputed_endpoint_hold_evidence,
                )
        except Exception as exc:
            priority_error(exc)
    # A provisional cut made from this classifier input is not a frozen
    # historical edge. Reconstruct the new input-only window independently;
    # this declaration never grants cold/full-history or rebaseline authority.
    native_input_basis = "current_unfrozen_classifier_input"
    native_input_scope = dict(tail_window.get("scope_evidence") or {})
    native_input_claim = bool(
        tail_window.get("baseline_path_source") == native_input_basis
        or native_input_scope.get(native_input_basis)
        or any(edge.get("basis") == native_input_basis for edge in baseline_path_edges)
    )
    native_input_indices = [
        int(row["idx"]) for row in segments
        if int(row["idx"]) >= domain_start_seg_idx
    ]
    native_input_baseline = [{
        "start_seg_idx": domain_start_seg_idx,
        "end_seg_idx": max_input_idx,
        "unit_type": "boundary_pending",
        "direction": "",
        "basis": native_input_basis,
    }]
    # Short inputs must agree in both isolated replays. An extended observation
    # instead needs an independent priority decision over its confirmed domain.
    ordinary_short_scope: dict[str, Any] = {"checked": False, "passed": False}
    origin_wait_scope: dict[str, Any] = {"checked": False, "passed": False}
    if native_input_claim and len(final_units) == 1 and (
        1 <= len(segments) <= 2 or fixed_origin_wait is not None
    ):
        from .source_segment_contract import checked_source_rows

        raw_sources = list(same_level_payload.get("segments") or [])
        source_contract_valid = bool(
            raw_sources and raw_sources[0].get("is_sure") is True
            and all(
                type(row.get("idx")) is int
                and type(row.get("is_sure")) is bool
                and row.get("direction") in {"up", "down"}
                and all(type(row.get(key)) is str and row[key] for key in ("t1", "t2"))
                and all(
                    type(row.get(key)) in (int, float) and isfinite(row[key])
                    for key in ("p1", "p2", "low", "high")
                )
                for row in raw_sources
            )
        )
        if source_contract_valid:
            try:
                checked_source_rows(raw_sources)
                source_contract_valid = all(
                    left["direction"] != right["direction"]
                    for left, right in zip(raw_sources, raw_sources[1:])
                )
            except ValueError as exc:
                if not str(exc).startswith("observation_source_"):
                    raise
                source_contract_valid = False
        actual_indices = [int(row["idx"]) for row in segments]
        pending = final_units[0]
        replay = pre_v52_partition_reconstruction
        replay_anchors = replay["reconstructed_left_anchors_by_cold_context"]
        independent_heads = [left_anchor, *replay_anchors.values()]
        ordinary_head_verified = bool(
            len(replay_anchors) == 2
            and all(
                anchor.get("status") == "no_source_confirmed_extreme_anchor_yet"
                and anchor.get("anchor_start_seg_idx") is None
                and anchor.get("head_anchor_original") is None
                and anchor.get("head_anchor_relocated") is None
                and not anchor.get("fixed_classification_head")
                and not anchor.get("historical_prefix_range")
                and not anchor.get("relocation_count")
                for anchor in independent_heads
            )
        )
        fixed_frontier_verified = bool(
            not enforce_directional_head
            and len(replay_anchors) == 2
            and all(
                anchor.get("policy") == "pending_only_frozen_frontier_head"
                and anchor.get("fixed_classification_head") is True
                and anchor.get("head_anchor_original") == actual_indices[0]
                and anchor.get("head_anchor_relocated") is False
                and anchor.get("anchor_start_seg_idx") is None
                and not anchor.get("head_anchor_relocation_witness")
                and not anchor.get("historical_prefix_range")
                for anchor in independent_heads
            )
        )
        forbidden_qualification = {
            "completion_confirmation_witness", "completion_evidence",
            "completion_effective_seg_idx", "confirmation_effective_seg_idx",
            "completion_confirming_seg_idx", "formed_live_structure_evidence",
            "strict_root_eligible", "soft_three_eligible", "root_qualification",
            "recursive_qualification_source", "cold_short_pending_initialization",
        }
        if fixed_origin_wait is not None:
            forbidden_qualification.update({
                "qualified_by_strict_successor", "strict_successor_qualification_witness",
                "natural_q0", "eligible_for_rooted_completion", "terminal_endpoint_qualified",
                "terminal_is_directional_p1_p2_extreme", "endpoint_hold_evidence",
                "qualification_effective_seg_idx", "boundary_decision_asof_seg_idx",
                "evidence_confirmation_asof_seg_idx",
            })
        if len(segments) > 2:
            fixed_frontier_verified = bool(
                not enforce_directional_head and left_anchor.get("head_anchor_original") == actual_indices[0]
                and left_anchor.get("head_anchor_relocated") is False
                and not left_anchor.get("historical_prefix_range")
                and not left_anchor.get("head_anchor_relocation_witness")
                and left_anchor.get("anchor_start_seg_idx") is None
            )
        short_checks = {
            "actual_source_contract_valid": source_contract_valid,
            "complete_physical_input_exact_once": bool(
                len(set(actual_indices)) == len(actual_indices)
                and domain_start_seg_idx == actual_indices[0]
                and tail_window.get("classification_domain_end_seg_idx") == (
                    fixed_origin_wait["confirmed_frontier_seg_idx"]
                    if fixed_origin_wait is not None else actual_indices[-1]
                )
                and pending.get("segment_indices") == actual_indices
                and pending.get("start_seg_idx") == actual_indices[0]
                and pending.get("end_seg_idx") == actual_indices[-1]
                and pending.get("segment_count") == len(actual_indices)
            ),
            "classification_head_independently_rebuilt": bool(
                ordinary_head_verified or fixed_frontier_verified
            ),
            "no_completion_freeze_or_qualification": bool(
                pending.get("unit_type") == "boundary_pending"
                and pending.get("forming_kind") == "raw_pending"
                and pending.get("completion_state") == "forming"
                and pending.get("is_sure") is False
                and pending.get("frozen") is False
                and pending.get("full_source_range_retained") is True
                and pending.get("recursive_projection_blocked") is True
                and not forbidden_qualification.intersection(pending)
                and not any(pending.get(key) for key in (
                    "fixed", "retained_historical_cut", "freeze_eligible",
                    "formal_completion", "formal_projection",
                ))
            ),
            "no_actual_fixed_prefix_or_projection": not any(
                same_level_payload.get(key) for key in (
                    "frozen_boundaries", "fixed_boundaries", "retained_source_edges",
                    "confirmed_l1_segments", "candidate_l1_segments",
                    "formal_next_segments", "candidate_next_segments",
                )
            ),
        }
        if len(segments) <= 2:
            short_checks["ordinary_pending_rebuilt_in_both_contexts"] = bool(
                not cold_short_required
                and set(replay_anchors) == {"cold_false", "cold_true"}
                and all(
                    replay["reconstructed_signatures_by_cold_context"].get(key)
                    == replay["actual_signature"]
                    for key in ("cold_false", "cold_true")
                )
            )
        else:
            short_checks["fixed_observation_priority_rebuilt"] = bool(
                not cold_short_required and v47_formed_live_priority_recheck["completed"]
                and v47_formed_live_priority_recheck["priority_preserved"] is True
                and pending.get("source_atoms_all_confirmed") is all(r["is_sure"] for r in segments)
                and pending.get("start_price") == segments[0]["p1"]
                and pending.get("end_price") == segments[-1]["p2"]
            )
        checked_scope = {
            "checked": True, "passed": all(short_checks.values()),
            "source_segment_indices": actual_indices, "checks": short_checks,
            "classification_head_kind": (
                "ordinary_unanchored" if ordinary_head_verified
                else "fixed_frontier" if fixed_frontier_verified else "unverified"
            ),
        }
        if len(segments) <= 2:
            ordinary_short_scope = checked_scope
        if fixed_origin_wait is not None:
            origin_wait_scope = checked_scope
    native_input_head_verified = bool(
        int(left_anchor.get(
            "head_anchor_original" if left_anchor.get("fixed_classification_head") is True
            else "anchor_start_seg_idx",
        ) or -1) == domain_start_seg_idx
    )
    if native_input_claim and 1 <= len(segments) <= 2:
        # A forged completed-anchor declaration cannot substitute for the
        # source proof when the actual input is too short to have that head.
        native_input_head_verified = ordinary_short_scope["passed"]
    native_input_scope_valid = bool(
        not native_input_claim
        or (
            uniform_rules and endpoint_policy == "legacy_compatible"
            and selected_l0_ruleset() == "ver9"
            and base_level in {"L0", "L1", "L2", "L3"}
            and tail_window.get("baseline_path_source") == native_input_basis
            and native_input_scope.get(native_input_basis) is True
            and native_input_scope.get("source_closure") is True
            and native_input_indices
            and native_input_head_verified
            and native_input_scope.get("current_source_segment_indices") == native_input_indices
            and baseline_path_edges == native_input_baseline
            and baseline_window_edges == native_input_baseline
            and not derived_baseline_prefix_edges
            and not retained_source_edges
            and int(tail_window.get("prefix_edge_count") or 0) == 0
            and int(native_input_scope.get("retained_source_edge_count") or 0) == 0
            and native_input_scope.get("original_tail_completed_walk_count") == 0
            and native_input_scope.get("original_tail_pending_count") == 1
            and not any(native_input_scope.get(key) for key in (
                "cold_full_initialization", "new_level", "rule_change_rebaseline",
                "all_current_source", "old_partition_reused",
            ))
            and not unpartitioned_full_history_scope(native_input_scope)
        )
    )
    tail_window_contract_checks = {
        "current_unfrozen_input_scope_independently_reconstructed": native_input_scope_valid,
        "required_schema_complete": tail_window_schema_complete,
        "target_window_completed_walk_count_between_zero_and_three": bool(
            0 <= int(
                (tail_window.get("scope_evidence") or {}).get(
                    "original_tail_completed_walk_count",
                    sum(
                        str(edge.get("unit_type") or "") == "walk"
                        for edge in derived_baseline_window_edges
                    ),
                )
            ) <= 3
        ),
        "target_window_has_at_most_one_following_pending": bool(
            0 <= int(
                (tail_window.get("scope_evidence") or {}).get(
                    "original_tail_pending_count",
                    sum(
                        str(edge.get("unit_type") or "")
                        == "boundary_pending"
                        for edge in derived_baseline_window_edges
                    ),
                )
            ) <= 1
        ),
        "window_limit_is_three": tail_window.get("window_unit_limit") == 3,
        "window_count_basis_is_completed_plus_pending": (
            tail_window.get("window_count_basis")
            == "last_three_completed_walks_plus_following_pending"
        ),
        "completion_policy_is_reverse_formed_structure": (
            tail_window.get("completion_policy")
            == (
                "earliest_legal_completion_evidence_including_third_bsp_and_confirmed_return"
                if endpoint_policy == "legacy_compatible"
                else "opposite_same_level_formed_structure_or_strict_successor_confirmed_reverse_with_three_seg_strict_successor_qualification"
            )
        ),
        "window_did_not_expand_left": tail_window.get("window_expanded_left") is False,
        "prefix_declared_unchanged": tail_window.get("prefix_unchanged") is True,
        "physical_suffix_prechecked": (
            tail_window.get("physical_suffix_hard_gate_checked_before_selection")
            is True
        ),
        "retained_source_edges_independently_verified": (
            retained_source_identity_valid
            and retained_candidate_graph_valid
            and int(tail_window.get("retained_source_edge_count") or 0)
            == len(retained_source_edges)
        ),
        "baseline_prefix_count_consistent": (
            int(tail_window.get("baseline_unit_count") or 0)
            - len(derived_baseline_window_edges)
            == int(tail_window.get("prefix_edge_count") or 0)
        ),
        "stored_window_matches_last_three_baseline_units": (
            [edge_identity(row) for row in baseline_window_edges]
            == [edge_identity(row) for row in derived_baseline_window_edges]
        ),
        "actual_prefix_matches_v24_baseline_edge_for_edge": (
            [edge_identity(row) for row in actual_prefix_edges]
            == [edge_identity(row) for row in derived_baseline_prefix_edges]
        ),
        "window_left_predecessor_direction_preserved": (
            str(tail_window.get("window_left_predecessor_direction") or "")
            == (
                str(derived_baseline_prefix_edges[-1].get("direction") or "")
                if derived_baseline_prefix_edges
                else ""
            )
        ),
        "actual_path_matches_selected_path_evidence": (
            [edge_identity(row) for row in actual_path_edges]
            == [edge_identity(row) for row in selected_path_edges]
        ),
        "selected_terminal_kind_matches_materialized_tail": (
            str(tail_window.get("selected_terminal_kind") or "")
            == actual_terminal_kind
        ),
        "window_unresolved_keeps_v24_path_edge_for_edge": bool(
            tail_window.get("status") not in {"window_unresolved", "scope_unresolved"}
            or (
                tail_window.get("status") == "scope_unresolved"
                and not tail_window_declares_enforced
            )
            or (
                [edge_identity(row) for row in actual_path_edges]
                == [edge_identity(row) for row in baseline_path_edges]
            )
        ),
        "baseline_window_starts_at_declared_boundary": bool(
            derived_baseline_window_edges
            and int(derived_baseline_window_edges[0].get("start_seg_idx") or -1)
            == int(tail_window.get("window_start_seg_idx") or -2)
        ),
        "selected_window_starts_at_declared_boundary": bool(
            selected_window_edges
            and int(selected_window_edges[0].get("start_seg_idx") or -1)
            == int(tail_window.get("window_start_seg_idx") or -2)
        ),
        "window_reaches_physical_tail": bool(
            selected_window_edges
            and int(selected_window_edges[-1].get("end_seg_idx") or -1)
            == max_input_idx
            and actual_path_edges
            and int(actual_path_edges[-1].get("end_seg_idx") or -1)
            == max_input_idx
            and int(tail_window.get("window_end_seg_idx") or -1) == max_input_idx
        ),
        "window_unresolved_independently_rechecked": bool(
            not unresolved_local_recheck["required"]
            or (
                unresolved_local_recheck["completed"]
                and unresolved_local_recheck["solution_exists"] is False
            )
        ),
        "established_reverse_bsp_boundaries_preserved": (
            not require_confirmed_bsp_recheck or confirmed_bsp_boundaries_preserved
        ),
        "v47_formed_live_priority_independently_rechecked": bool(
            not v47_formed_live_priority_recheck["required"]
            or (
                v47_formed_live_priority_recheck["completed"]
                and v47_formed_live_priority_recheck["priority_preserved"]
                is True
            )
        ),
    }
    from .l0_whole_priority import (
        _fixed_head_confirmed_prefix_third_bsp_follow_facts,
    )
    contract_confirmed_right = len(segments)
    while (
        contract_confirmed_right
        and segments[contract_confirmed_right - 1].get("is_sure") is False
    ):
        contract_confirmed_right -= 1
    contract_fixed_head_prefix_bsp = (
        _fixed_head_confirmed_prefix_third_bsp_follow_facts(
            segments,
            segments[:contract_confirmed_right],
            {},
            fixed_classification_head=bool(
                left_anchor.get("fixed_classification_head") is True
            ),
            policy=endpoint_policy,
        )
    )
    if (
        contract_fixed_head_prefix_bsp is not None
        and contract_fixed_head_prefix_bsp.get("status") == "wait"
    ):
        tail_window_contract_checks[
            "v47_formed_live_priority_independently_rechecked"
        ] = True
    tail_window_metadata_valid = bool(
        all(tail_window_contract_checks.values())
    )
    tail_window_gate_active = bool(
        tail_window_declares_enforced and tail_window_metadata_valid
    )
    tail_window_contract_issue = bool(
        tail_window_evidence_missing
        or (
            tail_window_evidence_required
            and has_confirmed_input_atom
            and not tail_window_metadata_valid
        )
        or (tail_window_declares_enforced and not tail_window_metadata_valid)
        or (
            tail_window_evidence_required
            and tail_window
            and tail_window.get("status")
            not in {"applied", "unchanged", "window_unresolved", "scope_unresolved"}
        )
        or (
            tail_window_evidence_required
            and tail_window.get("status") == "window_unresolved"
            and not tail_window_contract_checks[
                "window_unresolved_independently_rechecked"
            ]
        )
    )
    tail_window_start_seg_idx = int(
        derived_window_start_seg_idx
    )
    final_walk_end_indices = {
        int(row["end_seg_idx"])
        for row in final_units
        if str(row.get("unit_type") or "") == "walk"
    }
    recomputed_protection_cuts: set[int] = set()
    protection_audits: list[dict[str, Any]] = []
    from .earlier_extreme_completion_audit import (
        CHANNEL as EARLIER_EXTREME_COMPLETION_CHANNEL,
        source_domain_contract_issue,
    )

    v70_source_contract_issues = {
        int(unit.get("final_unit_id", -1)): issue
        for unit in final_units
        if (
            str(unit.get("completion_evidence") or "")
            == EARLIER_EXTREME_COMPLETION_CHANNEL
            or str(
                (unit.get("completion_confirmation_witness") or {}).get(
                    "confirmation_channel"
                )
            ) == EARLIER_EXTREME_COMPLETION_CHANNEL
        )
        for issue in [source_domain_contract_issue(unit, segments)]
        if issue is not None
    }
    v27_completion_replay: dict[str, Any] | None = None
    v27_completion_replay_failed = bool(v70_source_contract_issues)
    legal_cut_cache: dict[
        tuple[int, int, str, int, tuple[tuple[int, int], ...]], list[int]
    ] = {}
    verified_retained_global_edges = frozenset(
        (int(edge["start_seg_idx"]), int(edge["end_seg_idx"]))
        for edge in retained_source_edges
        if retained_source_identity_valid and retained_candidate_graph_valid
    )
    # _build_domain_v27_completion_replay creates the private, read-only
    # positions table. Keep at most one inverse, never beyond this audit.
    protection_index = [] if local_audit else None
    for raw_protection in same_level_payload.get("third_bsp_boundary_protections") or []:
        protection = dict(raw_protection) if isinstance(raw_protection, Mapping) else {}
        try:
            source_indices = [
                int(value)
                for value in protection.get("source_candidate_global_indices") or []
            ]
        except (TypeError, ValueError):
            source_indices = []
        source_rows = [
            segment_by_idx[value]
            for value in source_indices
            if value in segment_by_idx
        ]
        recomputed_events: list[dict[str, Any]] = []
        if (
            third_bsp_context is not None
            and source_indices
            and len(source_rows) == len(source_indices)
            and source_indices == list(range(source_indices[0], source_indices[-1] + 1))
        ):
            try:
                source_roles = third_bsp_context.select_role_interpretation(
                    source_rows,
                    preserve_non_extreme_front_members=(
                        rule_profile.preserve_non_extreme_front_members
                    ),
                )
                recomputed_events = third_bsp_context.events_for_role_payload(
                    candidate_rows=source_rows,
                    role_payload=source_roles,
                )
            except (KeyError, TypeError, ValueError, IndexError):
                recomputed_events = []
        expected_event = protection.get("event") or {}
        expected_core = tuple(
            int(value)
            for value in protection.get("source_center_core_global_indices") or []
        )
        expected_type = str(expected_event.get("event_type") or "")
        expected_a = expected_event.get("cut_extreme_global_idx")
        expected_leave = expected_event.get("leave_global_idx")
        expected_confirm = expected_event.get("confirm_global_idx")
        expected_zd = protection.get("source_center_zd")
        expected_zg = protection.get("source_center_zg")
        matching = [
            event
            for event in recomputed_events
            if bool(event.get("requires_split"))
            and tuple(int(value) for value in event.get("center_core_global_indices") or [])
            == expected_core
            and str(event.get("event_type") or "") == expected_type
            and expected_a is not None
            and int(event.get("cut_extreme_global_idx")) == int(expected_a)
            and expected_leave is not None
            and int(event.get("leave_global_idx")) == int(expected_leave)
            and expected_confirm is not None
            and int(event.get("confirm_global_idx")) == int(expected_confirm)
            and expected_zd is not None
            and float(event.get("center_zd")) == float(expected_zd)
            and expected_zg is not None
            and float(event.get("center_zg")) == float(expected_zg)
        ]
        try:
            expected_allowed = sorted(
                {int(value) for value in protection.get("allowed_cut_after_global_indices") or []}
            )
            expected_selected = protection.get("selected_cut_after_global_idx")
            expected_selected = (
                int(expected_selected) if expected_selected is not None else None
            )
        except (TypeError, ValueError):
            expected_allowed = []
            expected_selected = None
        recomputed_allowed: list[int] = []
        if matching and third_bsp_context is not None and expected_leave is not None:
            try:
                if endpoint_policy == "legacy_compatible":
                    if (
                        v27_completion_replay is None
                        and not v27_completion_replay_failed
                    ):
                        domain_end_seg_idx = int(
                            tail_window.get("classification_domain_end_seg_idx")
                            or max_input_idx
                        )
                        v27_completion_replay = _build_domain_v27_completion_replay(
                            domain_end_seg_idx
                        )
                    if v27_completion_replay is None:
                        raise ValueError("BSP selection replay unavailable")
                    recomputed_allowed = _lookup_v30_bsp_cut_after_indices(
                        v27_completion_replay,
                        int(source_indices[0]),
                        int(expected_leave),
                        position_index=protection_index,
                    )
                else:
                    from .l0_whole_priority import legal_third_bsp_cut_after_indices
                    cache_key = (
                        int(source_indices[0]),
                        int(expected_leave),
                        endpoint_policy,
                        int(domain_start_seg_idx),
                        tuple(sorted(verified_retained_global_edges)),
                    )
                    if cache_key not in legal_cut_cache:
                        legal_cut_cache[cache_key] = legal_third_bsp_cut_after_indices(
                            segments,
                            source_start_global_idx=cache_key[0],
                            leave_global_idx=cache_key[1],
                            endpoint_policy=cache_key[2],
                            third_bsp_context=third_bsp_context,
                            classification_domain_start_global_idx=(
                                cache_key[3] if cache_key[3] > 0 else None
                            ),
                            retained_complete_global_edges=frozenset(cache_key[4]),
                        )
                    recomputed_allowed = list(legal_cut_cache[cache_key])
            except (KeyError, TypeError, ValueError, IndexError):
                if endpoint_policy == "legacy_compatible":
                    v27_completion_replay_failed = True
                recomputed_allowed = []
        evidence_verified = bool(matching) and expected_allowed == recomputed_allowed
        requirement_satisfied = bool(
            evidence_verified
            and expected_selected in recomputed_allowed
            and expected_selected in final_walk_end_indices
        )
        verified = bool(evidence_verified and requirement_satisfied)
        if evidence_verified:
            recomputed_protection_cuts.update(recomputed_allowed)
        protection_audits.append(
            {
                "verified": verified,
                "source_candidate_global_indices": source_indices,
                "expected_center_core_global_indices": list(expected_core),
                "expected_event_type": expected_type,
                "expected_a_global_idx": expected_a,
                "expected_leave_global_idx": expected_leave,
                "expected_confirm_global_idx": expected_confirm,
                "expected_center_zd": expected_zd,
                "expected_center_zg": expected_zg,
                "expected_allowed_cut_after_global_indices": expected_allowed,
                "recomputed_allowed_cut_after_global_indices": recomputed_allowed,
                "expected_selected_cut_after_global_idx": expected_selected,
                "evidence_verified": evidence_verified,
                "requirement_satisfied": requirement_satisfied,
                "recomputed_events": recomputed_events,
            }
        )
    protection_unverifiable = any(
        not bool(row["evidence_verified"]) for row in protection_audits
    )
    protection_unsatisfied = any(
        bool(row["evidence_verified"]) and not bool(row["requirement_satisfied"])
        for row in protection_audits
    )
    if (
        uniform_rules
        and endpoint_policy == "legacy_compatible"
        and rule_profile.allow_same_direction_third_bsp_return_completion
        and v27_completion_replay is None
        and not v27_completion_replay_failed
    ):
        try:
            v27_completion_replay = _build_domain_v27_completion_replay(
                int(
                    tail_window.get("classification_domain_end_seg_idx")
                    or max_input_idx
                )
            )
        except (KeyError, TypeError, ValueError, IndexError):
            v27_completion_replay_failed = True

    parents = [
        {
            "normalized_trend_id": int(row.get("final_unit_id", position)),
            "trend_id": int(row.get("final_unit_id", position)),
            "direction": str(row.get("direction") or ""),
            "start_seg_idx": int(row["start_seg_idx"]),
            "end_seg_idx": int(row["end_seg_idx"]),
        }
        for position, row in enumerate(final_units)
        if str(row.get("unit_type") or "") == "walk"
    ]
    rescanned = rescan_l0_centers_within_preliminary_trends(
        segments,
        parents,
        core_segment_count=3,
        paired_extension_members=paired_l1_members,
        allow_failed_breakout_return=bool(
            paired_l1_members and endpoint_policy == "legacy_compatible"
        ),
    )
    shapes = classify_l0_internal_center_shapes(rescanned)
    centers_by_parent: dict[int, list[dict[str, Any]]] = {}
    centers_by_parent_raw: dict[int, list[dict[str, Any]]] = {}
    for center in shapes.get("centers") or []:
        centers_by_parent_raw.setdefault(int(center["parent_trend_id"]), []).append(dict(center))
    for parent_id, parent_centers in centers_by_parent_raw.items():
        centers_by_parent[parent_id] = (
            _normalize_audit_center_boundaries(parent_centers)
            if root_structure_rules
            else parent_centers
        )
    b_groups_by_parent: dict[int, list[dict[str, Any]]] = {}
    for group in shapes.get("upgrade_b_groups") or []:
        b_groups_by_parent.setdefault(int(group["parent_trend_id"]), []).append(dict(group))

    audits: list[dict[str, Any]] = []
    formal_extreme_pending_audit = None
    if any(
        str(row.get("unit_type") or "") == "unresolved_prefix"
        for row in final_units
    ):
        from .formal_extreme_pending import audit_formal_extreme_pending

        formal_extreme_pending_audit = audit_formal_extreme_pending(
            same_level_payload, segments
        )
    confirmed_right = len(segments)
    while confirmed_right and segments[confirmed_right - 1].get("is_sure") is False:
        confirmed_right -= 1
    from .l0_whole_priority import (
        _confirmed_prefix_third_bsp_follow_witness,
        _fixed_head_confirmed_prefix_third_bsp_follow_facts,
    )
    fixed_head_prefix_bsp = _fixed_head_confirmed_prefix_third_bsp_follow_facts(
        segments,
        segments[:confirmed_right],
        {},
        fixed_classification_head=bool(
            left_anchor.get("fixed_classification_head") is True
        ),
        policy=endpoint_policy,
    )
    verified_v70_prior_anchors: list[dict[str, Any]] = []
    local_checks = None
    # Do not normalize duplicates, noninteger IDs or externally shifted chains.
    move_ordinals = bool(local_audit and root_structure_rules and all(
        type(u.get("final_unit_id")) is int and u["final_unit_id"] == pos
        for pos, u in enumerate(final_units)
    ))
    if local_audit and not v27_completion_replay_failed and v27_completion_replay is not None:
        local_checks = _LocalWalkChecks(audit_cache, v27_completion_replay, (
            audited_rule_version, rules, scope_evidence, enforce_left_anchor, first_walk_start,
            tail_window_contract_issue, tail_window_gate_active, tail_window_start_seg_idx,
            protection_unverifiable, protection_unsatisfied, fixed_head_prefix_bsp,
            tuple((u.get("start_seg_idx"), u.get("end_seg_idx")) for u in final_units
                  if u.get("unit_type") == "boundary_pending"),
        ))

    for unit_pos, unit in enumerate(final_units):
        unit_id = int(unit.get("final_unit_id", -1))
        unit_type = str(unit.get("unit_type") or "")
        start_seg_idx = int(unit.get("start_seg_idx", -1))
        end_seg_idx = int(unit.get("end_seg_idx", -1))
        if unit_type == "unresolved_prefix":
            verified = bool(
                formal_extreme_pending_audit
                and formal_extreme_pending_audit.get("fail_count") == 0
                and formal_extreme_pending_audit.get("status") == "pass"
            )
            audits.append(
                {
                    "final_unit_id": unit_id,
                    "label": str(unit.get("label") or ""),
                    "source_layer": str(unit.get("source_layer") or ""),
                    "status": "unresolved" if verified else "fail",
                    "issue_types": (
                        ["formal_extreme_pending_unresolved_prefix_verified"]
                        if verified
                        else list(
                            (formal_extreme_pending_audit or {}).get("issues")
                            or ["formal_extreme_pending_unresolved_prefix_invalid"]
                        )
                    ),
                    "start_seg_idx": start_seg_idx,
                    "end_seg_idx": end_seg_idx,
                    "segment_count": int(unit.get("segment_count") or 0),
                    "formal_extreme_pending_audit": formal_extreme_pending_audit,
                }
            )
            continue
        if unit_type == "historical_prefix_residual":
            if cold_short_pending_audit["required"]:
                expected_prefix = [
                    int(value)
                    for value in cold_short_pending_audit.get(
                        "expected_historical_prefix_segment_indices"
                    )
                    or []
                ]
                actual_prefix = [
                    int(value) for value in unit.get("segment_indices") or []
                ]
                verified = bool(
                    cold_short_pending_audit.get("passed") is True
                    and expected_prefix
                    and actual_prefix == expected_prefix
                )
                audits.append(
                    {
                        "final_unit_id": unit_id,
                        "label": str(unit.get("label") or ""),
                        "source_layer": str(unit.get("source_layer") or ""),
                        "status": "excluded" if verified else "fail",
                        "issue_types": (
                            ["cold_short_pending_historical_prefix_verified"]
                            if verified
                            else sorted(
                                set(
                                    cold_short_pending_audit.get("issue_types")
                                    or [
                                        "cold_short_pending_historical_prefix_invalid"
                                    ]
                                )
                            )
                        ),
                        "start_seg_idx": start_seg_idx,
                        "end_seg_idx": end_seg_idx,
                        "segment_count": int(unit.get("segment_count") or 0),
                    }
                )
                continue
            if (
                bool(unit.get("historical_prefix_excluded"))
                and start_seg_idx == min_input_idx
                and end_seg_idx < max_input_idx
            ):
                audits.append(
                    {
                        "final_unit_id": unit_id,
                        "label": str(unit.get("label") or ""),
                        "source_layer": str(unit.get("source_layer") or ""),
                        "status": "excluded",
                        "issue_types": ["historical_prefix_outside_classification_domain"],
                        "start_seg_idx": start_seg_idx,
                        "end_seg_idx": end_seg_idx,
                        "segment_count": int(unit.get("segment_count") or 0),
                    }
                )
                continue
            audits.append(
                {
                    "final_unit_id": unit_id,
                    "label": str(unit.get("label") or ""),
                    "source_layer": str(unit.get("source_layer") or ""),
                    "status": "fail",
                    "issue_types": ["historical_prefix_residual_outside_physical_prefix"],
                    "start_seg_idx": start_seg_idx,
                    "end_seg_idx": end_seg_idx,
                    "segment_count": int(unit.get("segment_count") or 0),
                }
            )
            continue
        indices = [int(value) for value in unit.get("segment_indices") or [] if int(value) in segment_by_idx]
        rows = [segment_by_idx[value] for value in indices]
        confirmed_prefix_follow_completion = bool(
            fixed_head_prefix_bsp is not None
            and fixed_head_prefix_bsp.get("status") == "ready"
            and [
                int(value)
                for value in fixed_head_prefix_bsp["reference_source_indices"]
            ]
            == indices
        )
        if uniform_rules and unit_type not in {"walk", "historical_prefix_residual"}:
            valid_tail = (unit_type == "boundary_pending" and unit is final_units[-1]
                          and end_seg_idx == max_input_idx)
            physical_right_tail = (
                unit is final_units[-1]
                and end_seg_idx == max_input_idx
                and unit_type in {"boundary_pending", "residual"}
            )
            tail_issues = [] if valid_tail else [
                "unfinished_unit_outside_physical_right" if unit_type == "boundary_pending"
                else "unresolved_atoms_are_not_a_forming_walk"
            ]
            confirmed_tail_rows = [
                r for r in rows if r.get("is_sure") is not False
            ]
            has_prior_walk = any(
                str(u.get("unit_type") or "") == "walk"
                for u in final_units[:-1]
            )
            origin_tail_rows = (
                confirmed_tail_rows
                if (
                    confirmed_tail_rows
                    and not cold_short_pending_audit["required"]
                    and (has_prior_walk or len(confirmed_tail_rows) >= 3)
                )
                else rows
            )
            forming_origin_extreme = bool(
                physical_right_tail
                and origin_tail_rows
                and _candidate_start_is_directional_p1_p2_extreme(
                    origin_tail_rows,
                    {
                        "start_offset": 0,
                        "end_offset": len(origin_tail_rows) - 1,
                        "direction": str(origin_tail_rows[0].get("direction") or ""),
                    },
                )
            )
            verified_wait = bool(
                fixed_origin_wait is not None and valid_tail
                and origin_wait_scope["passed"] and native_input_scope_valid
                and fixed_head_prefix_bsp is None
                and unit.get("fixed_origin_break_wait") == fixed_origin_wait
                and unit.get("boundary_pending_reason") == "fixed_origin_break_wait"
                and unit.get("unresolved_reason") == "fixed_origin_break_wait"
                and unit.get("boundary_pending_side") == "suffix"
                and unit.get("direction") == fixed_origin_wait["direction"]
            )
            if "fixed_origin_break_wait" in unit and not verified_wait:
                tail_issues.append("fixed_origin_break_wait_evidence_mismatch")
            if (
                physical_right_tail
                and rule_profile.require_extreme_forming_origin
                and not forming_origin_extreme and not verified_wait
            ):
                tail_issues.append(FORMING_ORIGIN_FAILURE)
            if tail_window_contract_issue:
                tail_issues.append("tail3_window_diagnostic_contract_invalid")
            if valid_tail and uniform_rules and endpoint_policy == "legacy_compatible":
                try:
                    if (
                        v27_completion_replay is None
                        and not v27_completion_replay_failed
                    ):
                        v27_completion_replay = _build_domain_v27_completion_replay(
                            int(
                                tail_window.get("classification_domain_end_seg_idx")
                                or max_input_idx
                            )
                        )
                    if v27_completion_replay is not None:
                        replay_source_rows = v27_completion_replay["source_rows"]
                        active_boundaries = (
                            v27_completion_replay.get("member_overlap_boundaries")
                            or {}
                        )
                        if any(
                            str(witness.get("confirmation_channel") or "")
                            == "entry_tail_reference_third_bsp"
                            and str(witness.get("hard_cut_kind") or "")
                            == "reached_legal_entry_tail_reference"
                            and int(replay_source_rows[int(edge[0])]["idx"])
                            == start_seg_idx
                            and end_seg_idx
                            > int(replay_source_rows[int(edge[1]) - 1]["idx"])
                            for edge, witness in active_boundaries.items()
                        ):
                            tail_issues.append(
                                "pending_tail_crosses_mandatory_entry_boundary"
                            )
                except (KeyError, TypeError, ValueError, IndexError):
                    v27_completion_replay_failed = True
                    tail_issues.append(
                        "mandatory_entry_boundary_source_replay_failed"
                    )
            if (
                cold_short_pending_audit["required"]
                and cold_short_pending_audit.get("passed") is not True
            ):
                tail_issues.extend(
                    str(value)
                    for value in cold_short_pending_audit.get("issue_types")
                    or ["cold_short_pending_independent_recheck_failed"]
                )
            tail_issues.extend(str(value) for value in unit.get("hard_structure_violations") or [])
            ddgg_witness = (
                stable_terminal_unabsorbable_ddgg_witness(
                    confirmed_tail_rows,
                    allow_failed_breakout_return=(
                        endpoint_policy == "legacy_compatible"
                    ),
                )
                if valid_tail and confirmed_tail_rows
                else None
            )
            if ddgg_witness is not None:
                tail_issues.append("center_dd_gg_overlap_unabsorbable_pair_proof")
            origin_tail_witness = (recompute_v27_reverse_origin_witness(
                rows, third_bsp_context=third_bsp_context, endpoint_policy=endpoint_policy,
                include_break_at_end=True,
            ) if valid_tail and rows else None)
            if origin_tail_witness is not None:
                tail_issues.append(REVERSE_ORIGIN_FAILURE)
            frontier_witness = (
                V9OpenRolePrefixIndex(
                    rows,
                    preserve_non_extreme_front_members=(
                        endpoint_policy == "legacy_compatible"
                    ),
                ).witness()
                if valid_tail and rows
                else None
            )
            if frontier_witness is not None:
                tail_issues.append(ROLE_FRONTIER_FAILURE)
            forming_tail_third_bsp = (
                _forming_tail_third_bsp_facts(
                    rows,
                    third_bsp_context=third_bsp_context,
                    preserve_non_extreme_front_members=True,
                )
                if valid_tail and rows and prefer_long_forming_tail
                else {
                    "applied": False,
                    "passed": True,
                    "checked_frontier_ranges": [],
                    "violations": [],
                    "violation_evidence": [],
                }
            )
            stored_prefix_wait = unit.get(
                "confirmed_prefix_third_bsp_follow_wait"
            )
            independently_verified_prefix_wait = bool(
                fixed_head_prefix_bsp is not None
                and fixed_head_prefix_bsp.get("status") == "wait"
                and indices == [int(row["idx"]) for row in segments]
                and isinstance(stored_prefix_wait, Mapping)
                and all(
                    stored_prefix_wait.get(key) == value
                    for key, value in fixed_head_prefix_bsp.items()
                    if key != "candidate"
                )
                and stored_prefix_wait.get("formal_completion") is False
                and stored_prefix_wait.get("recursive_projection_blocked") is True
                and stored_prefix_wait.get("retained_complete_edge") is False
                and set(
                    str(value)
                    for value in forming_tail_third_bsp["violations"]
                )
                <= {"third_bsp_reverse_boundary_overrun"}
            )
            if not independently_verified_prefix_wait:
                tail_issues.extend(
                    str(value) for value in forming_tail_third_bsp["violations"]
                )
            forming_kind = str(unit.get("forming_kind") or "raw_pending")
            formed_live_recheck: dict[str, Any] = {
                "required": forming_kind == "formed_live",
                "legal_shape_present": None,
                "terminal_is_directional_extreme": None,
                "terminal_endpoint_qualified": None,
                "origin_is_directional_p1_p2_extreme": forming_origin_extreme,
            }
            endpoint_hold_audit: dict[str, Any] = {
                "required": isinstance(
                    unit.get("endpoint_hold_evidence"), Mapping
                ),
                "independently_passed": False,
                "stored_matches_recomputed": None,
                "recomputed": None,
                "classification_domain_segment_indices": [],
                "physical_unconfirmed_suffix_segment_indices": [],
            }
            if forming_kind not in {
                "raw_pending", "formed_live", "formal_extreme_pending"
            }:
                tail_issues.append("unknown_forming_kind")
            elif forming_kind == "formed_live":
                legal_shape_present = False
                terminal_extreme = False
                terminal_qualified = False
                selected_shape: Mapping[str, Any] | None = None
                recomputed_hold: dict[str, Any] | None = None
                try:
                    raw_shape_graph, _shape_diagnostics = build_candidates(
                        rows,
                        endpoint_policy=endpoint_policy,
                        third_bsp_context=third_bsp_context,
                        apply_third_bsp_gate=True,
                        _apply_reverse_origin_gate=False,
                        _segment_by_idx=segment_by_idx,
                        _v28_proof_cache=v28_endpoint_proof_cache,
                        allow_single_center_one_sided_directional_endpoint=(
                            allow_single_center_one_sided_directional_endpoint
                        ),
                    )
                    if endpoint_policy == "legacy_compatible":
                        shape_graph, _shape_reverse_rejections = (
                            _v27_extreme_reverse_filtered_graph(
                                rows,
                                raw_shape_graph,
                                third_bsp_context=third_bsp_context,
                                segment_by_idx=segment_by_idx,
                                proof_cache=v28_endpoint_proof_cache,
                                allow_single_center_one_sided_directional_endpoint=(
                                    allow_single_center_one_sided_directional_endpoint
                                ),
                            )
                        )
                        if (
                            formed_live_tail_mode == "structural"
                            or (
                                formed_live_tail_mode == "single_return"
                                and len(rows) % 2 == 0
                            )
                        ):
                            shape_graph, _unused_rejections, _unused_witnesses = (
                                _v30_three_seg_strict_successor_qualified_graph(
                                    rows,
                                    raw_shape_graph,
                                    shape_graph,
                                    third_bsp_context=third_bsp_context,
                                    segment_by_idx=segment_by_idx,
                                    proof_cache=v28_endpoint_proof_cache,
                                    allow_single_center_one_sided_directional_endpoint=(
                                        allow_single_center_one_sided_directional_endpoint
                                    ),
                                )
                            )
                    else:
                        shape_graph = raw_shape_graph
                    anchor = (
                        _waiting_tail_anchor_offsets(rows)[0]
                        if formed_live_tail_mode == "structural" and rows else -1
                    )
                    shape_ends = _formed_live_shape_ends(len(rows), formed_live_tail_mode, anchor)
                    for candidate in shape_graph.get(0, ()):
                        if not _candidate_terminal_is_v28_qualified(
                            rows, candidate,
                            third_bsp_context=third_bsp_context,
                            segment_by_idx=segment_by_idx,
                            proof_cache=v28_endpoint_proof_cache,
                            allow_single_center_one_sided_directional_endpoint=(
                                allow_single_center_one_sided_directional_endpoint
                            ),
                        ):
                            continue
                        allowed, candidate_hold = recheck_formed_live_shape(
                            rows, 0, candidate, shape_ends,
                        )
                        if not allowed:
                            continue
                        selected_shape = candidate
                        recomputed_hold = (
                            dict(candidate_hold)
                            if candidate_hold is not None else None
                        )
                        break
                    legal_shape_present = selected_shape is not None
                    terminal_extreme = bool(
                        selected_shape is not None
                        and _candidate_terminal_is_directional_p1_p2_extreme(
                            rows, selected_shape
                        )
                    )
                    terminal_qualified = selected_shape is not None
                except (KeyError, TypeError, ValueError, IndexError):
                    legal_shape_present = False
                    terminal_extreme = False
                    terminal_qualified = False
                    selected_shape = None
                    recomputed_hold = None
                stored_hold = unit.get("endpoint_hold_evidence")
                hold_matches = bool(
                    (
                        stored_hold is None
                        and recomputed_hold is None
                    )
                    or (
                        isinstance(stored_hold, Mapping)
                        and recomputed_hold is not None
                        and dict(stored_hold) == recomputed_hold
                    )
                )
                endpoint_hold_audit.update(
                    required=bool(
                        recomputed_hold is not None
                        or isinstance(stored_hold, Mapping)
                    ),
                    independently_passed=recomputed_hold is not None,
                    stored_matches_recomputed=hold_matches,
                    recomputed=recomputed_hold,
                    classification_domain_segment_indices=[
                        int(row["idx"])
                        for row in (
                            rows[: int(selected_shape["end_offset"]) + 1]
                            if selected_shape is not None else []
                        )
                    ],
                    physical_unconfirmed_suffix_segment_indices=[],
                )
                formed_live_recheck.update(
                    legal_shape_present=legal_shape_present,
                    terminal_is_directional_extreme=terminal_extreme,
                    terminal_endpoint_qualified=terminal_qualified,
                    waiting_tail=recomputed_hold is not None,
                    selected_shape_range=(
                        [
                            int(rows[0]["idx"]),
                            int(rows[int(selected_shape["end_offset"])]["idx"]),
                        ]
                        if selected_shape is not None else None
                    ),
                    selected_shape_segment_count=(
                        int(selected_shape.get("segment_count") or 0)
                        if selected_shape is not None else None
                    ),
                    selected_shape_direction=(
                        str(selected_shape.get("direction") or "")
                        if selected_shape is not None else None
                    ),
                )
                if not legal_shape_present:
                    tail_issues.append("formed_live_missing_legal_whole_shape")
                if not terminal_qualified:
                    tail_issues.append("formed_live_terminal_endpoint_not_qualified")
                if any(row.get("is_sure") is False for row in rows):
                    tail_issues.append("formed_live_contains_unconfirmed_source_atom")
                if unit.get("is_sure") is not False:
                    tail_issues.append("formed_live_must_remain_unconfirmed")
                if unit.get("recursive_projection_blocked") is not True:
                    tail_issues.append("formed_live_must_not_project")
                evidence = unit.get("formed_live_structure_evidence")
                if not isinstance(evidence, Mapping):
                    tail_issues.append("formed_live_structure_evidence_missing")
                elif (
                    evidence.get("hard_structure_gate") != "pass"
                    or evidence.get("formal_completion") is not False
                    or evidence.get("completion_successor") is not None
                    or evidence.get("terminal_is_directional_p1_p2_extreme")
                    is not terminal_extreme
                    or evidence.get("terminal_endpoint_qualified") is not True
                ):
                    tail_issues.append("formed_live_structure_evidence_mismatch")
                if recomputed_hold is not None and selected_shape is not None:
                    expected_range = [
                        int(rows[0]["idx"]),
                        int(rows[int(selected_shape["end_offset"])]["idx"]),
                    ]
                    if not isinstance(stored_hold, Mapping) or not hold_matches:
                        tail_issues.append(
                            "formed_live_waiting_tail_evidence_mismatch"
                        )
                    if (
                        not isinstance(evidence, Mapping)
                        or evidence.get("range") != expected_range
                        or evidence.get("candidate_segment_count")
                        != int(selected_shape.get("segment_count") or 0)
                        or str(evidence.get("endpoint_admission_channel") or "")
                        != str(
                            selected_shape.get("endpoint_admission_channel") or ""
                        )
                        or str(unit.get("direction") or "")
                        != str(selected_shape.get("direction") or "")
                    ):
                        tail_issues.append(
                            "formed_live_waiting_tail_structure_evidence_mismatch"
                        )
                elif isinstance(stored_hold, Mapping):
                    tail_issues.append(
                        "formed_live_waiting_tail_evidence_mismatch"
                    )
            elif valid_tail and rows:
                first_unconfirmed = next(
                    (
                        position
                        for position, row in enumerate(rows)
                        if row.get("is_sure") is False
                    ),
                    len(rows),
                )
                classification_rows = rows[:first_unconfirmed]
                physical_unconfirmed_suffix = rows[first_unconfirmed:]
                endpoint_hold_audit.update(
                    classification_domain_segment_indices=[
                        int(row["idx"]) for row in classification_rows
                    ],
                    physical_unconfirmed_suffix_segment_indices=[
                        int(row["idx"]) for row in physical_unconfirmed_suffix
                    ],
                )
                if any(
                    row.get("is_sure") is not False
                    for row in physical_unconfirmed_suffix
                ):
                    tail_issues.append(
                        "raw_pending_unconfirmed_atoms_not_physical_suffix"
                    )
                try:
                    raw_graph, _raw_diagnostics = build_candidates(
                        classification_rows,
                        endpoint_policy=endpoint_policy,
                        third_bsp_context=third_bsp_context,
                        apply_third_bsp_gate=True,
                        _apply_reverse_origin_gate=False,
                        _segment_by_idx=segment_by_idx,
                        _v28_proof_cache=v28_endpoint_proof_cache,
                        allow_single_center_one_sided_directional_endpoint=(
                            allow_single_center_one_sided_directional_endpoint
                        ),
                    )
                    if endpoint_policy == "legacy_compatible":
                        pending_positions = {
                            int(row["idx"]): position
                            for position, row in enumerate(classification_rows)
                        }
                        retained_pending_edges: set[
                            tuple[int, int]
                        ] = set()
                        for retained in retained_source_edges:
                            if not retained_source_edge_matches(
                                segments, retained, base_level
                            ):
                                continue
                            retained_start = pending_positions.get(
                                int(retained.get("start_seg_idx") or -1)
                            )
                            retained_end = pending_positions.get(
                                int(retained.get("end_seg_idx") or -1)
                            )
                            if retained_start is None or retained_end is None:
                                continue
                            retained_pending_edges.add(
                                (retained_start, retained_end + 1)
                            )
                        q0_qualified_graph, _unused_q0_rejections = (
                            _v27_extreme_reverse_filtered_graph(
                                classification_rows,
                                raw_graph,
                                third_bsp_context=third_bsp_context,
                                segment_by_idx=segment_by_idx,
                                proof_cache=v28_endpoint_proof_cache,
                                allow_single_center_one_sided_directional_endpoint=(
                                    allow_single_center_one_sided_directional_endpoint
                                ),
                            )
                        )
                        (
                            natural_qualified_graph,
                            _unused_natural_rejections,
                            _unused_natural_qualification_witnesses,
                        ) = _v30_three_seg_strict_successor_qualified_graph(
                            classification_rows,
                            raw_graph,
                            q0_qualified_graph,
                            third_bsp_context=third_bsp_context,
                            segment_by_idx=segment_by_idx,
                            proof_cache=v28_endpoint_proof_cache,
                            allow_single_center_one_sided_directional_endpoint=(
                                allow_single_center_one_sided_directional_endpoint
                            ),
                        )
                        natural_qualified_edges = frozenset(
                            (int(start), int(candidate["end_offset"]) + 1)
                            for start, options in natural_qualified_graph.items()
                            for candidate in options
                        )
                        (
                            qualified_graph,
                            _reverse_rejections,
                            qualification_witnesses,
                        ) = _v30_three_seg_strict_successor_qualified_graph(
                                classification_rows,
                                raw_graph,
                                q0_qualified_graph,
                                retained_complete_edges=frozenset(
                                    retained_pending_edges
                                ),
                                third_bsp_context=third_bsp_context,
                                segment_by_idx=segment_by_idx,
                                proof_cache=v28_endpoint_proof_cache,
                                allow_single_center_one_sided_directional_endpoint=(
                                    allow_single_center_one_sided_directional_endpoint
                                ),
                        )
                        strict_seed_graph = _v30_q0_survivor_graph(
                            q0_qualified_graph, qualified_graph
                        )
                        completed_graph, _confirmation_witnesses = (
                            _v27_completed_candidate_graph(
                                classification_rows,
                                qualified_graph,
                                retained_complete_edges=frozenset(
                                    retained_pending_edges
                                ),
                                allow_strict_successor_confirmation=True,
                                delayed_reverse_eligible_edges=(
                                    natural_qualified_edges
                                ),
                                strict_confirmation_graph=strict_seed_graph,
                                strict_successor_qualification_witnesses=(
                                    qualification_witnesses
                                ),
                                allow_legal_reverse_origin_break_confirmation=True,
                                allow_reverse_third_bsp_completion=True,
                                allow_same_direction_third_bsp_return_completion=(
                                    rule_profile.allow_same_direction_third_bsp_return_completion
                                ),
                                allow_origin_prefix_member_overlap_completion=(
                                    rule_profile.allow_origin_prefix_member_overlap_completion
                                ),
                                raw_structure_graph=raw_graph,
                                third_bsp_context=third_bsp_context,
                                segment_by_idx=segment_by_idx,
                                proof_cache=v28_endpoint_proof_cache,
                            )
                        )
                    else:
                        qualified_graph = raw_graph
                        completed_graph = {}
                    recomputed_hold = _extreme_waiting_evidence(
                        classification_rows, 0, qualified_graph
                    )
                    stored_hold = unit.get("endpoint_hold_evidence")
                    hold_verified = bool(
                        isinstance(stored_hold, Mapping)
                        and recomputed_hold is not None
                        and dict(stored_hold) == recomputed_hold
                    )
                    endpoint_hold_audit.update(
                        independently_passed=recomputed_hold is not None,
                        stored_matches_recomputed=(
                            dict(stored_hold) == recomputed_hold
                            if isinstance(stored_hold, Mapping) else None
                        ),
                        recomputed=recomputed_hold,
                    )
                    if isinstance(stored_hold, Mapping) and not hold_verified:
                        tail_issues.append("raw_pending_endpoint_hold_evidence_mismatch")
                    qualified_complete_inside_raw = False
                    whole_formed_live_inside_raw = False
                    for candidate in qualified_graph.get(0, ()):
                        end = int(candidate["end_offset"])
                        if (
                            enforce_directional_head
                            and int(classification_rows[0]["idx"])
                            == domain_start_seg_idx
                            and not _left_start_extreme_facts(
                                classification_rows, 0, end
                            )[
                                "start_is_directional_extreme"
                            ]
                        ):
                            continue
                        terminal_qualified = (
                            _candidate_terminal_is_v28_qualified(
                                classification_rows,
                                candidate,
                                third_bsp_context=third_bsp_context,
                                segment_by_idx=segment_by_idx,
                                proof_cache=v28_endpoint_proof_cache,
                                allow_single_center_one_sided_directional_endpoint=(
                                    allow_single_center_one_sided_directional_endpoint
                                ),
                            )
                        )
                        retained_match = any(
                            int(edge.get("start_seg_idx", -1))
                            == int(classification_rows[0]["idx"])
                            and int(edge.get("end_seg_idx", -1))
                            == int(classification_rows[end]["idx"])
                            and str(edge.get("direction") or "")
                            == str(candidate.get("direction") or "")
                            and retained_source_edge_matches(
                                segments, edge, base_level
                            )
                            for edge in retained_source_edges
                        )
                        if end + 1 < len(classification_rows):
                            if endpoint_policy == "legacy_compatible":
                                if any(
                                    int(value["end_offset"]) == end
                                    for value in completed_graph.get(0, ())
                                ):
                                    qualified_complete_inside_raw = True
                            else:
                                successor = classification_rows[end + 1]
                                if (
                                    all(
                                        row.get("is_sure") is not False
                                        for row in classification_rows[: end + 1]
                                    )
                                    and successor.get("is_sure") is not False
                                    and str(successor["direction"])
                                    != str(candidate["direction"])
                                    and (terminal_qualified or retained_match)
                                ):
                                    qualified_complete_inside_raw = True
                        elif (
                            terminal_qualified
                            and not physical_unconfirmed_suffix
                            and all(
                                row.get("is_sure") is not False
                                for row in classification_rows
                            )
                        ):
                            whole_formed_live_inside_raw = True
                    if (
                        qualified_complete_inside_raw
                        and not prefer_long_forming_tail
                    ):
                        tail_issues.append(
                            "raw_pending_swallowed_qualified_complete_walk"
                        )
                    if whole_formed_live_inside_raw and not (verified_wait and not forming_origin_extreme):
                        tail_issues.append(
                            "raw_pending_should_be_formed_live_whole_shape"
                        )
                except (KeyError, TypeError, ValueError, IndexError):
                    tail_issues.append("raw_pending_structure_recheck_failed")
            audits.append({
                "final_unit_id": unit_id, "label": str(unit.get("label") or ""),
                "unit_type": unit_type, "status": "fail" if tail_issues else "pending",
                "issue_types": sorted(set(tail_issues)) or [
                    "fixed_origin_break_wait" if verified_wait else "rightmost_walk_still_forming"
                ],
                **({"fixed_origin_break_wait": fixed_origin_wait} if verified_wait else {}),
                "start_seg_idx": start_seg_idx, "end_seg_idx": end_seg_idx,
                "segment_count": int(unit.get("segment_count") or 0),
                "forming_center_observations": unit.get("forming_center_observations") or [],
                "forming_unabsorbable_ddgg_witness": ddgg_witness,
                "forming_role_frontier_witness": frontier_witness,
                "reverse_origin_witness": origin_tail_witness,
                "forming_kind": forming_kind,
                "forming_tail_third_bsp_audit": forming_tail_third_bsp,
                "formed_live_recheck": formed_live_recheck,
                "endpoint_hold_audit": endpoint_hold_audit,
            })
            continue
        if unit_type != "walk" or not rows:
            audits.append(
                {
                    "final_unit_id": unit_id,
                    "label": str(unit.get("label") or ""),
                    "status": "pending",
                    "issue_types": ["non_walk_boundary_or_unresolved"],
                    "start_seg_idx": int(unit.get("start_seg_idx", -1)),
                    "end_seg_idx": int(unit.get("end_seg_idx", -1)),
                    "segment_count": int(unit.get("segment_count") or 0),
                }
            )
            continue

        # V70 anchors build an ordered chain. Always check them and the
        # following certificate against the actual history frontier. The last
        # walk and the pending suffix retain their adjacent-source checks.
        local_key = None
        if (local_checks is not None and not v27_completion_replay_failed
                and not confirmed_prefix_follow_completion
                and unit.get("completion_evidence") != EARLIER_EXTREME_COMPLETION_CHANNEL
                and (unit.get("completion_confirmation_witness") or {}).get("confirmation_channel")
                    != EARLIER_EXTREME_COMPLETION_CHANNEL
                and 0 < unit_pos < len(final_units) - 1
                and final_units[unit_pos - 1].get("unit_type") == "walk"
                and final_units[unit_pos + 1].get("unit_type") == "walk"
                and not any(list(b["anchor"]["later_range"]) == [start_seg_idx, end_seg_idx]
                            for b in verified_v70_prior_anchors)):
            local_key = local_checks.key(
                unit, edge_identity(final_units[unit_pos - 1]), edge_identity(final_units[unit_pos + 1]),
                relocatable=move_ordinals,
            )
            previous_check = local_checks.lookup(local_key, unit_id=unit_id)
            if previous_check is not None:
                audits.append(previous_check)
                continue

        center_source = "parent_rescan"
        protected_structure_violations: list[str] = []
        initial_extreme_witnesses: list[dict[str, Any]] = []
        third_bsp_events: list[dict[str, Any]] = []
        third_bsp_return_events: list[dict[str, Any]] = []
        l1_role_facts: dict[str, Any] | None = None
        endpoint_candidate = {
            "start_offset": 0,
            "end_offset": len(rows) - 1,
            "direction": str(unit.get("direction") or _direction(rows[0])),
            "segment_indices": [int(row["idx"]) for row in rows],
        }
        prefix3_old_rules_ok = False
        if (
            uniform_rules
            and endpoint_policy == "legacy_compatible"
            and len(rows) >= 5
            and third_bsp_context is not None
        ):
            prefix_rows = rows[:3]
            from .l1_window_dependencies import active_local_audit_counts

            local_counts = active_local_audit_counts()
            previous_raw = (
                _independent_raw_window(v27_completion_replay, prefix_rows)
                if local_counts is not None else None
            )
            if previous_raw is not None:
                prefix3_graph, prefix_offset = previous_raw
                local_counts[f"{base_level}.prefix3_reused"] += 1
            else:
                prefix3_graph, _ = build_candidates(
                    prefix_rows,
                    endpoint_policy="legacy_compatible",
                    third_bsp_context=third_bsp_context,
                    apply_third_bsp_gate=True,
                    _start_offsets=(0,),
                    _apply_reverse_origin_gate=False,
                    _segment_by_idx=segment_by_idx,
                    _v28_proof_cache=v28_endpoint_proof_cache,
                    allow_single_center_one_sided_directional_endpoint=False,
                )
                prefix_offset = 0
                if local_counts is not None:
                    local_counts[f"{base_level}.prefix3_fallback"] += 1
            prefix3_old_rules_ok = any(
                int(candidate["end_offset"]) == prefix_offset + 2
                for candidate in prefix3_graph.get(prefix_offset, ())
            )
        old_endpoint_audit = _endpoint_audit(
            unit,
            rows,
            use_visual_segment_endpoints=(
                use_visual_segment_endpoints
                or (
                    uniform_rules
                    and endpoint_policy == "legacy_compatible"
                    and len(rows) >= 5
                )
            ),
            require_relative_terminal_extreme=(
                uniform_rules and endpoint_policy == "legacy_compatible"
            ),
            prefix3_old_rules_ok=prefix3_old_rules_ok,
        )
        old_endpoint_channel_passed = bool(
            old_endpoint_audit["status"]
            not in {
                "endpoint_extreme_violation",
                "relative_terminal_extreme_violation",
            }
        )
        endpoint_strict_tail_extreme = (
            _candidate_terminal_is_directional_p1_p2_extreme(
                rows, endpoint_candidate
            )
        )
        post3_exception_facts_with_role = (
            _post3_single_center_endpoint_exception_facts(
                rows,
                endpoint_candidate,
                third_bsp_context=third_bsp_context,
                segment_by_idx=segment_by_idx,
                proof_cache=v28_endpoint_proof_cache,
            )
            if (
                uniform_rules
                and endpoint_policy == "legacy_compatible"
                and len(rows) >= 5
            )
            else {"applied": False, "passed": False}
        )
        one_sided_endpoint_facts_with_role = (
            _single_center_one_sided_directional_endpoint_facts(
                rows,
                endpoint_candidate,
                third_bsp_context=third_bsp_context,
                segment_by_idx=segment_by_idx,
            )
            if (
                allow_single_center_one_sided_directional_endpoint
                and uniform_rules
                and len(rows) >= 5
                and not old_endpoint_channel_passed
                and not post3_exception_facts_with_role.get("passed")
            )
            else {"applied": False, "passed": False}
        )
        require_single_center_role = bool(
            (
                not endpoint_strict_tail_extreme
                and post3_exception_facts_with_role.get("passed")
            )
            or one_sided_endpoint_facts_with_role.get("passed")
        )
        post3_exception_facts = {
            key: value
            for key, value in post3_exception_facts_with_role.items()
            if key != "_selected_role_payload"
        }
        one_sided_endpoint_facts = {
            key: value
            for key, value in one_sided_endpoint_facts_with_role.items()
            if key != "_selected_role_payload"
        }
        if root_structure_rules:
            # Completed L0 walks use the production role parser first.  Its
            # empty center list is authoritative for connector-only walks;
            # only an unavailable/invalid parse falls back to an explicit
            # legacy role fact or the generic detector.
            v2_result = _v2_complete_walk_centers(
                unit,
                indices=indices,
                rows=rows,
                policy=v2_policy,
                third_bsp_context=third_bsp_context,
                require_single_center=require_single_center_role,
                preserve_non_extreme_front_members=(
                    uniform_rules
                    and rule_profile.preserve_non_extreme_front_members
                ),
            )
            center_source = "complete_walk_role_parser_v2"
            if v2_result is not None:
                centers, role_payload = v2_result
                protected_structure_violations = [
                    str(item)
                    for item in role_payload.get("protected_structure_violations") or []
                ]
                # Recompute the additional relationship directly from original
                # prices and freshly selected members, never cached dd/gg flags.
                if uniform_rules:
                    initial_extreme_witnesses = initial_extreme_segment_witnesses(
                        rows, list(role_payload.get("centers") or []),
                    )
                    if (initial_extreme_witnesses and
                            INITIAL_EXTREME_OVERLAP_FAILURE not in protected_structure_violations):
                        protected_structure_violations.append(INITIAL_EXTREME_OVERLAP_FAILURE)
                # Check the shipped witness against a fresh source/context
                # recomputation, not just its cached "passed" flag. Candidate-
                # only audit callers may legitimately omit a stored witness.
                stored_roles = unit.get("l0_whole_priority_role_facts")
                if uniform_rules and stored_roles is not None:
                    try:
                        witness_matches = (
                            isinstance(stored_roles, Mapping)
                            and _role_witness_signature(stored_roles)
                            == _role_witness_signature(role_payload)
                        )
                    except (KeyError, TypeError, ValueError, IndexError):
                        witness_matches = False
                    if not witness_matches:
                        protected_structure_violations.append("selected_role_witness_mismatch")
                if third_bsp_context is not None:
                    third_bsp_events = third_bsp_context.events_for_role_payload(
                        candidate_rows=rows,
                        role_payload=role_payload,
                    )
                    # Recompute from source rows and the selected V2 roles.
                    # Stored candidate proof fields are deliberately ignored.
                    third_bsp_return_events = (
                        third_bsp_context.return_events_for_role_payload(
                            candidate_rows=rows,
                            role_payload=role_payload,
                        )
                    )
            else:
                explicit_centers = _explicit_role_rephase_centers(
                    unit,
                    indices=indices,
                    segment_by_idx=segment_by_idx,
                )
                if explicit_centers is not None:
                    centers = explicit_centers
                    center_source = "explicit_role_rephase_facts"
                else:
                    centers = _detect_fixed_overlap_centers_in_rows(
                        rows,
                        honor_connectors=True,
                    )
                    center_source = "fixed_overlap_fallback"
        else:
            preferred_centers = sorted(
                centers_by_parent.get(unit_id, []),
                key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"])),
            )
            if paired_l1_members:
                l1_role_facts = select_l1_complete_walk_roles(
                    rows,
                    preferred_centers=preferred_centers,
                    confirmation_rows=segments,
                    bsp_context=l1_third_bsp_context,
                )
                centers = [dict(row) for row in l1_role_facts["centers"]]
                center_source = str(l1_role_facts["strategy"])
                l1_bsp = dict(l1_role_facts["third_bsp"])
                third_bsp_events = [dict(row) for row in l1_bsp["events"]]
                third_bsp_return_events = [
                    dict(row) for row in l1_bsp["return_events"]
                ]
                protected_structure_violations.extend(
                    str(value)
                    for value in l1_role_facts["protected_structure_violations"]
                )
            else:
                centers = preferred_centers
        # Reuse the exact centers discovered for this parent when applying the
        # hard L0 structure predicate.  A second center scan can choose a
        # different boundary at a connector and allow a formal projection to
        # disagree with this audit (the real unit20 DD/GG overlap exposed that
        # drift).
        structure_violations = (
            _walk_structure_violations(
                indices,
                segment_by_idx,
                source_centers=centers,
            )
            if root_structure_rules
            else []
        )
        for violation in protected_structure_violations:
            if violation not in structure_violations:
                structure_violations.append(violation)
        if third_bsp_context is not None:
            if (
                third_bsp_return_events
                and THIRD_BSP_RETURN_TO_CENTER not in structure_violations
            ):
                structure_violations.append(THIRD_BSP_RETURN_TO_CENTER)
            if (
                any(
                    bool(event.get("requires_split"))
                    and end_seg_idx >= int(event["leave_global_idx"])
                    for event in third_bsp_events
                )
                and THIRD_BSP_REQUIRED_CUT_UNSATISFIED not in structure_violations
            ):
                structure_violations.append(THIRD_BSP_REQUIRED_CUT_UNSATISFIED)
            if (
                protection_unsatisfied
                and THIRD_BSP_REQUIRED_CUT_UNSATISFIED not in structure_violations
            ):
                structure_violations.append(THIRD_BSP_REQUIRED_CUT_UNSATISFIED)
            if (
                protection_unverifiable
                and "third_bsp_boundary_protection_unverifiable"
                not in structure_violations
            ):
                structure_violations.append(
                    "third_bsp_boundary_protection_unverifiable"
                )
        upgrade_a = [row for row in centers if int(row.get("segment_count") or 0) >= 9]
        if root_structure_rules or paired_l1_members:
            # Keep the diagnostic B-group output on the same candidate-local
            # center fact as the hard structure predicate.  Parent-wide shape
            # groups can include a connector/leave range outside this walk.
            local_centers = []
            for local_center_id, center in enumerate(centers):
                local_center = dict(center)
                if paired_l1_members:
                    local_center["parent_trend_id"] = int(unit_id)
                    local_center["center_id"] = int(local_center_id)
                local_center.setdefault(
                    "start_pos",
                    int(local_center.get("start_seg_idx", 0)),
                )
                local_center.setdefault(
                    "end_pos",
                    int(local_center.get("end_seg_idx", 0)),
                )
                local_centers.append(local_center)
            local_shapes = classify_l0_internal_center_shapes(
                {
                    "segments": rows,
                    "centers": local_centers,
                    "parent_trend_centers": [
                        {
                            "parent_trend_id": int(unit_id),
                            "center_ids": [int(center["center_id"]) for center in local_centers],
                        }
                    ],
                }
            )
            upgrade_b = [
                dict(group)
                for group in local_shapes.get("upgrade_b_groups") or []
            ]
        else:
            upgrade_b = b_groups_by_parent.get(unit_id, [])
        endpoint = _endpoint_audit(
            unit,
            rows,
            use_visual_segment_endpoints=(
                use_visual_segment_endpoints
                or (uniform_rules and endpoint_policy == "legacy_compatible" and len(rows) >= 5)
            ),
            require_relative_terminal_extreme=(uniform_rules and endpoint_policy == "legacy_compatible"),
            prefix3_old_rules_ok=prefix3_old_rules_ok,
            post3_single_center_exception_facts=post3_exception_facts,
            single_center_one_sided_endpoint_facts=one_sided_endpoint_facts,
        )
        matching_retained_edges = [
            edge for edge in retained_source_edges
            if int(edge.get("start_seg_idx", -1)) == start_seg_idx
            and int(edge.get("end_seg_idx", -1)) == end_seg_idx
            and str(edge.get("direction") or "")
            == str(unit.get("direction") or "")
        ]
        retained_historical_cut_valid = bool(
            unit.get("retained_historical_cut") is True
            and len(matching_retained_edges) == 1
            and isinstance(unit.get("retained_historical_cut_evidence"), Mapping)
            and dict(unit["retained_historical_cut_evidence"])
            == dict(matching_retained_edges[0])
            and retained_source_edge_matches(
                segments, matching_retained_edges[0], base_level
            )
            and retained_candidate_graph_valid
        )
        tail_window_terminal_required = bool(
            tail_window_gate_active
            and start_seg_idx >= tail_window_start_seg_idx
            and not retained_historical_cut_valid
        )
        p1_p2_prices = [
            float(value)
            for row in rows
            for value in (row.get("p1", 0.0), row.get("p2", 0.0))
        ]
        tail_window_expected_terminal = (
            max(p1_p2_prices)
            if str(unit.get("direction") or "") == "up"
            else min(p1_p2_prices)
        )
        tail_window_terminal_strict = bool(
            p1_p2_prices
            and abs(
                float(rows[-1].get("p2", 0.0))
                - tail_window_expected_terminal
            )
            <= 1e-10
        )
        tail_window_terminal_ok = bool(
            tail_window_terminal_strict
            or post3_exception_facts.get("passed")
            or one_sided_endpoint_facts.get("passed")
            or confirmed_prefix_follow_completion
        )
        endpoint["tail3_window_completion_audit"] = {
            "required": tail_window_terminal_required,
            "price_basis": "same_level_p1_p2",
            "window_start_seg_idx": (
                tail_window_start_seg_idx if tail_window_gate_active else None
            ),
            "terminal_price": float(rows[-1].get("p2", 0.0)),
            "directional_extreme_price": float(tail_window_expected_terminal),
            "terminal_is_directional_extreme": tail_window_terminal_strict,
            "post3_single_center_exception": post3_exception_facts,
            "single_center_one_sided_directional_endpoint": (
                one_sided_endpoint_facts
            ),
            "terminal_endpoint_qualified": tail_window_terminal_ok,
        }
        root_v9_endpoint_profile = uniform_rules
        if root_v9_endpoint_profile:
            start_strict = bool(endpoint["start_is_strict_extreme"])
            end_strict = bool(endpoint["end_is_strict_extreme"])
            if endpoint_policy == "strict":
                endpoint["status"] = (
                    "strict_both_endpoints"
                    if start_strict and end_strict
                    else "endpoint_extreme_violation"
                )
            elif len(rows) >= 5:
                endpoint["status"] = (
                    "allowed_post3_single_center_endpoint_exception"
                    if (
                        endpoint["post3_single_center_endpoint_exception_audit"].get(
                            "passed"
                        )
                        and not endpoint["relative_terminal_audit"][
                            "end_is_relative_extreme"
                        ]
                    )
                    else "allowed_single_center_one_sided_directional_endpoint"
                    if endpoint[
                        "single_center_one_sided_directional_endpoint_audit"
                    ].get("passed")
                    else "relative_terminal_extreme_violation"
                    if (not endpoint["relative_terminal_audit"]["end_is_relative_extreme"]
                        and (start_strict and end_strict
                             or endpoint["first_segment_spans_full_range"]
                             or endpoint["last_segment_spans_full_range"]
                             or endpoint["prefix3_origin_extension_used"]))
                    else "strict_both_endpoints"
                    if start_strict and end_strict
                    else "allowed_first_segment_full_range_exception"
                    if endpoint["allowed_first_segment_full_range_exception"]
                    else "allowed_last_segment_full_range_exception"
                    if endpoint["allowed_last_segment_full_range_exception"]
                    else "allowed_prefix3_origin_extension"
                    if endpoint["prefix3_origin_extension_used"]
                    else "endpoint_extreme_violation"
                )
            elif not start_strict or not end_strict:
                endpoint["status"] = (
                    "both_endpoint_extremes_soft_rank_only"
                    if not start_strict and not end_strict
                    else "start_extreme_soft_rank_only"
                    if not start_strict
                    else "terminal_extreme_soft_rank_only"
                )
        first_last_same = _direction(rows[0]) == _direction(rows[-1])
        geometric_direction = "up" if float(rows[-1].get("p2", 0.0)) >= float(rows[0].get("p1", 0.0)) else "down"
        from .earlier_extreme_completion_audit import (
            CHANNEL as EARLIER_EXTREME_COMPLETION_CHANNEL,
        )

        declared_completion_witness = unit.get(
            "completion_confirmation_witness"
        )
        earlier_extreme_required = bool(
            str(unit.get("completion_evidence") or "")
            == EARLIER_EXTREME_COMPLETION_CHANNEL
            or (
                isinstance(declared_completion_witness, Mapping)
                and str(
                    declared_completion_witness.get("confirmation_channel")
                    or ""
                ) == EARLIER_EXTREME_COMPLETION_CHANNEL
            )
        )
        earlier_extreme_source_issue = v70_source_contract_issues.get(
            int(unit.get("final_unit_id", -1))
        )
        earlier_extreme_completion_audit: dict[str, Any] = {
            "required": earlier_extreme_required,
            "passed": (
                False if earlier_extreme_source_issue is not None else None
            ),
            "reason": (
                earlier_extreme_source_issue or "not_required"
            ),
            "declared_witness": (
                dict(declared_completion_witness)
                if isinstance(declared_completion_witness, Mapping)
                else None
            ),
            "recomputed_witness": None,
        }
        preserved_v70_later_binding = next(
            (
                binding
                for binding in reversed(verified_v70_prior_anchors)
                if list(binding["anchor"]["later_range"])
                == [start_seg_idx, end_seg_idx]
            ),
            None,
        )
        unit_completion_replay = v27_completion_replay
        v27_completion_audit: dict[str, Any] = {
            "required": bool(
                uniform_rules
                and endpoint_policy == "legacy_compatible"
                and not retained_historical_cut_valid
            ),
            "independently_recomputed": False,
            "candidate_present": None,
            "confirmation_witness": None,
            "crosses_mandatory_same_start_boundary": None,
        }
        if v27_completion_audit["required"]:
            try:
                if (
                    v27_completion_replay is None
                    and not v27_completion_replay_failed
                ):
                    v27_completion_replay = _build_domain_v27_completion_replay(
                        int(
                            tail_window.get(
                                "classification_domain_end_seg_idx"
                            )
                            or max_input_idx
                        )
                    )
                if v27_completion_replay is None:
                    raise ValueError("completion replay unavailable")
                unit_completion_replay = v27_completion_replay
                if (
                    preserved_v70_later_binding is not None
                    and isinstance(declared_completion_witness, Mapping)
                ):
                    original_frontiers = [
                        int(value)
                        for value in (
                            declared_completion_witness.get(
                                "confirmation_effective_seg_idx"
                            ),
                            declared_completion_witness.get(
                                "boundary_decision_asof_seg_idx"
                            ),
                            declared_completion_witness.get(
                                "evidence_confirmation_asof_seg_idx"
                            ),
                        )
                        if value is not None
                    ]
                    if not original_frontiers:
                        raise ValueError(
                            "preserved V70 later certificate frontier missing"
                        )
                    original_decision_asof = max(original_frontiers)
                    if original_decision_asof > int(
                        preserved_v70_later_binding["anchor"][
                            "boundary_decision_asof_seg_idx"
                        ]
                    ):
                        raise ValueError(
                            "preserved V70 later certificate frontier invalid"
                        )
                    unit_completion_replay = _build_domain_v27_completion_replay(
                        original_decision_asof
                    )
                    v27_completion_audit[
                        "v70_preserved_later_certificate_replay"
                    ] = {
                        "required": True,
                        "original_decision_asof_seg_idx": (
                            original_decision_asof
                        ),
                        "prior_anchor_revision": (
                            preserved_v70_later_binding["anchor_revision"]
                        ),
                    }
                replay_positions = unit_completion_replay["positions"]
                if (
                    int(rows[0]["idx"]) != start_seg_idx
                    or int(rows[-1]["idx"]) != end_seg_idx
                    or replay_positions[end_seg_idx]
                    - replay_positions[start_seg_idx] + 1 != len(rows)
                ):
                    raise ValueError("completion audit unit/source span mismatch")
                candidate_present, completion_witness = (
                    _lookup_v27_completion_audit_replay(
                        unit_completion_replay,
                        start_seg_idx,
                        end_seg_idx,
                    )
                )
                v27_completion_audit.update(
                    independently_recomputed=True,
                    candidate_present=candidate_present,
                    confirmation_witness=completion_witness,
                )
                mandatory_boundaries = (
                    unit_completion_replay.get("member_overlap_boundaries") or {}
                )
                replay_source_rows = unit_completion_replay["source_rows"]
                v27_completion_audit[
                    "crosses_mandatory_same_start_boundary"
                ] = any(
                    str(witness.get("confirmation_channel") or "")
                    == "entry_tail_reference_third_bsp"
                    and str(witness.get("hard_cut_kind") or "")
                    == "reached_legal_entry_tail_reference"
                    and int(replay_source_rows[int(edge[0])]["idx"])
                    == start_seg_idx
                    and end_seg_idx
                    > int(replay_source_rows[int(edge[1]) - 1]["idx"])
                    for edge, witness in mandatory_boundaries.items()
                )
                if (
                    earlier_extreme_required
                    and unit_id in priority_preverified_v70_audits
                ):
                    earlier_extreme_completion_audit = deepcopy(
                        priority_preverified_v70_audits[unit_id]
                    )
                    v27_completion_audit.update(
                        independently_recomputed=True,
                        candidate_present=True,
                        confirmation_witness=(
                            earlier_extreme_completion_audit.get(
                                "recomputed_witness"
                            )
                        ),
                    )
                if (
                    earlier_extreme_required
                    and unit_id not in priority_preverified_v70_audits
                ):
                    from .earlier_extreme_completion_audit import (
                        audit_earlier_extreme_completion,
                    )

                    current_witness = unit.get(
                        "completion_confirmation_witness"
                    )
                    current_native_pair = (
                        list(current_witness.get("native_pair_range") or [])
                        if isinstance(current_witness, Mapping) else []
                    )
                    current_decision_asof = (
                        int(
                            current_witness.get(
                                "boundary_decision_asof_seg_idx"
                            )
                        )
                        if isinstance(current_witness, Mapping)
                        and current_witness.get(
                            "boundary_decision_asof_seg_idx"
                        ) is not None
                        else -1
                    )
                    prior_anchor_snapshot = tuple(
                        deepcopy(binding)
                        for binding in verified_v70_prior_anchors
                        if (
                            len(current_native_pair) == 2
                            and int(
                                binding["anchor"][
                                    "boundary_decision_asof_seg_idx"
                                ]
                            ) < current_decision_asof
                            and int(
                                binding["anchor"]["native_pair_range"][1]
                            ) < int(current_native_pair[0])
                        )
                    )

                    from .confirmed_reverse_bsp_boundary import (
                        use_audit_independent_bsp_memo,
                        use_v70_bsp_prefix_memo,
                    )
                    from .earlier_extreme_boundary import (
                        use_audit_anchor_replay_cache,
                    )

                    external_protected_ranges = list(
                        tail_window.get("confirmed_reverse_bsp_cut_ranges")
                        or []
                    )
                    with (
                        use_audit_anchor_replay_cache(audit_anchor_replay_cache),
                        use_v70_bsp_prefix_memo(audit_v70_bsp_memo),
                        use_audit_independent_bsp_memo(
                            audit_independent_bsp_memo
                        ),
                    ):
                        earlier_extreme_completion_audit = (
                            audit_earlier_extreme_completion(
                                unit,
                                replay_source_rows,
                                classify_native=lambda rows, fixed, snapshot=prior_anchor_snapshot: (
                                    classify_native_for_v70_audit(
                                        rows,
                                        fixed,
                                        prior_anchor_snapshot=snapshot,
                                        preparation=audit_preparation,
                                    )
                                ),
                                external_protected_ranges=(
                                    external_protected_ranges
                                ),
                                verified_prior_anchors=prior_anchor_snapshot,
                            )
                        )
                    v27_completion_audit.update(
                        independently_recomputed=True,
                        candidate_present=bool(
                            earlier_extreme_completion_audit.get("passed")
                        ),
                        confirmation_witness=(
                            earlier_extreme_completion_audit.get(
                                "recomputed_witness"
                            )
                        ),
                    )
            except (KeyError, TypeError, ValueError, IndexError):
                v27_completion_replay_failed = True
                v27_completion_audit.update(
                    independently_recomputed=True,
                    candidate_present=False,
                )
        confirmed_prefix_follow_completion = bool(
            fixed_head_prefix_bsp is not None
            and fixed_head_prefix_bsp.get("status") == "ready"
            and [int(value) for value in fixed_head_prefix_bsp["reference_source_indices"]]
            == indices
        )
        if confirmed_prefix_follow_completion:
            independently_rebuilt_prefix_witness = (
                _confirmed_prefix_third_bsp_follow_witness(
                    fixed_head_prefix_bsp, segments
                )
            )
            v27_completion_audit.update(
                independently_recomputed=True,
                candidate_present=True,
                confirmation_witness=independently_rebuilt_prefix_witness,
            )
        origin_witness = (
            _audit_reverse_origin_with_local_raw(
                rows,
                replay=unit_completion_replay,
                base_level=base_level,
                third_bsp_context=third_bsp_context,
                endpoint_policy=endpoint_policy,
            )
            if v27_completion_audit["required"]
            else recompute_reverse_origin_witness(
                rows,
                third_bsp_context=third_bsp_context,
                endpoint_policy=endpoint_policy,
            )
            if uniform_rules else None
        )
        issue_types: list[str] = []
        if tail_window_contract_issue:
            issue_types.append("tail3_window_diagnostic_contract_invalid")
        if (
            v27_completion_audit.get(
                "crosses_mandatory_same_start_boundary"
            )
            and not earlier_extreme_required
        ):
            issue_types.append("completed_walk_crosses_mandatory_entry_boundary")
        if unit.get("retained_historical_cut") is True and not retained_historical_cut_valid:
            issue_types.append("retained_historical_cut_evidence_invalid")
        if INITIAL_EXTREME_OVERLAP_FAILURE in structure_violations:
            issue_types.append(INITIAL_EXTREME_OVERLAP_FAILURE)
        if origin_witness is not None:
            issue_types.append(REVERSE_ORIGIN_FAILURE)
        if "selected_role_witness_mismatch" in structure_violations:
            issue_types.append("selected_role_witness_mismatch")
        if enforce_left_anchor and start_seg_idx == first_walk_start:
            head_endpoint = _endpoint_audit(unit, rows, use_visual_segment_endpoints=True)
            endpoint["left_boundary_start_audit"] = {
                "required": True,
                "price_basis": "same_level_p1_p2",
                "start_is_directional_extreme": head_endpoint["start_is_strict_extreme"],
                "block_low": head_endpoint["block_low"],
                "block_high": head_endpoint["block_high"],
            }
            if not head_endpoint["start_is_strict_extreme"]:
                issue_types.append("left_boundary_start_not_directional_extreme")
        if uniform_rules:
            _projection.check_confirmation(issue_types, unit)
        if uniform_rules and endpoint_policy == "legacy_compatible":
            if v27_completion_audit["required"]:
                if not v27_completion_audit["candidate_present"]:
                    issue_types.append(
                        "completed_walk_without_formed_reverse_structure"
                    )
                recomputed_witness = v27_completion_audit.get(
                    "confirmation_witness"
                )
                declared_witness = unit.get(
                    "completion_confirmation_witness"
                )
                recomputed_qualification_witness = (
                    _lookup_v30_qualification_audit_replay(
                        unit_completion_replay,
                        start_seg_idx,
                        end_seg_idx,
                    )
                    if v60_unified_completion_policy
                    else None
                )
                evidence_matches = (
                    bool(earlier_extreme_completion_audit.get("passed"))
                    if earlier_extreme_required
                    else (
                        isinstance(declared_witness, Mapping)
                        and dict(declared_witness) == dict(recomputed_witness)
                        and str(unit.get("completion_evidence") or "")
                        == "confirmed_prefix_third_bsp_follow_completion"
                        if confirmed_prefix_follow_completion
                        else _v29_completion_declaration_matches_replay(
                            unit,
                            recomputed_witness,
                            recomputed_qualification_witness,
                            unified_completion_policy=(
                                v60_unified_completion_policy
                            ),
                            completion_replay=unit_completion_replay,
                        )
                    )
                )
                v27_completion_audit.update(
                    declared_witness=(
                        dict(declared_witness)
                        if isinstance(declared_witness, Mapping) else None
                    ),
                    declared_evidence_matches_recomputation=evidence_matches,
                )
                if not evidence_matches:
                    issue_types.append(
                        "completion_confirmation_evidence_mismatch"
                    )
                    if earlier_extreme_required:
                        issue_types.append(
                            "earlier_extreme_completion_evidence_invalid"
                        )
                if (
                    isinstance(recomputed_witness, Mapping)
                    and recomputed_witness.get("confirmation_channel") in {
                        "terminal_pending_reverse_no_extreme",
                        "terminal_reverse_third_bsp_pending",
                        "terminal_short_reverse_origin_break",
                    }
                ):
                    adjacent_pending = [
                        candidate_unit
                        for candidate_unit in final_units
                        if candidate_unit.get("unit_type") == "boundary_pending"
                        and int(candidate_unit.get("start_seg_idx", -1))
                        == end_seg_idx + 1
                        and int(candidate_unit.get("end_seg_idx", -1))
                        == max_input_idx
                    ]
                    if len(adjacent_pending) != 1:
                        issue_types.append(
                            "terminal_pending_reverse_confirmation_without_exact_pending_suffix"
                        )
            else:
                position = source_positions.get(end_seg_idx, len(segments))
                successor = (
                    segments[position + 1]
                    if position + 1 < len(segments) else None
                )
                successor_reverses = False
                if successor is not None:
                    move = float(successor["p2"]) - float(successor["p1"])
                    successor_reverses = (
                        move < 0 if geometric_direction == "up" else move > 0
                    )
                if (
                    successor is None
                    or successor.get("is_sure") is False
                    or not successor_reverses
                ):
                    issue_types.append(
                        "completed_walk_without_confirmed_reverse_successor"
                    )
            if any(row.get("is_sure") is False for row in rows):
                issue_types.append("completed_walk_contains_unconfirmed_source")
        v30_three_seg_qualified = bool(
            isinstance(
                v27_completion_audit.get("confirmation_witness"), Mapping
            )
            and v27_completion_audit["confirmation_witness"].get(
                "qualified_by_strict_successor"
            )
            is True
            and v27_completion_audit.get("candidate_present") is True
        )
        endpoint["tail3_window_completion_audit"][
            "qualified_by_strict_successor"
        ] = v30_three_seg_qualified
        if root_structure_rules:
            unresolved_a = any(
                int(center.get("segment_count") or 0) >= 9
                for center in upgrade_a
            ) or "center_segment_count_gte_9" in structure_violations
            if unresolved_a:
                issue_types.append("unresolved_upgrade_a_center_gte_9")
            if upgrade_b or "center_dd_gg_overlap" in structure_violations:
                issue_types.append("unresolved_upgrade_b_ggdd_overlap")
            if "entry_contains_complete_center" in structure_violations:
                issue_types.append("entry_contains_complete_center")
            if (
                "inter_center_connector_contains_complete_center"
                in structure_violations
            ):
                issue_types.append(
                    "inter_center_connector_contains_complete_center"
                )
            if THIRD_BSP_REQUIRED_CUT_UNSATISFIED in structure_violations:
                issue_types.append(THIRD_BSP_REQUIRED_CUT_UNSATISFIED)
            if THIRD_BSP_RETURN_TO_CENTER in structure_violations:
                issue_types.append(THIRD_BSP_RETURN_TO_CENTER)
            if "third_bsp_boundary_protection_unverifiable" in structure_violations:
                issue_types.append("third_bsp_boundary_protection_unverifiable")
        else:
            if upgrade_a or "center_segment_count_gte_9" in structure_violations:
                issue_types.append("unresolved_upgrade_a_center_gte_9")
            if upgrade_b or "center_dd_gg_overlap" in structure_violations:
                issue_types.append("unresolved_upgrade_b_ggdd_overlap")
            for role_issue in (
                "entry_contains_complete_center",
                "inter_center_connector_contains_complete_center",
                "terminal_leave_contains_complete_center",
                "connector_only_walk_contains_complete_center",
            ):
                if role_issue in structure_violations:
                    issue_types.append(role_issue)
            if L1_THIRD_BSP_REQUIRED_CUT in structure_violations:
                issue_types.append(L1_THIRD_BSP_REQUIRED_CUT)
            if L1_THIRD_BSP_RETURN_TO_CENTER in structure_violations:
                issue_types.append(L1_THIRD_BSP_RETURN_TO_CENTER)
        if endpoint["status"] == "endpoint_extreme_violation":
            issue_types.append("endpoint_not_at_required_extremes")
        if endpoint["status"] == "relative_terminal_extreme_violation":
            issue_types.append("endpoint_not_at_relative_terminal_extreme")
        replayed_completion = v27_completion_audit.get("confirmation_witness")
        reverse_prefix_endpoint_qualified = bool(
            v27_completion_audit.get("candidate_present") is True
            and isinstance(replayed_completion, Mapping)
            and replayed_completion.get("confirmation_channel") == "confirmed_reverse_atom_origin_break"
            and replayed_completion.get("completed_candidate_terminal_is_directional_extreme") is False
        )
        if (
            tail_window_terminal_required
            and not tail_window_terminal_ok
            and not v30_three_seg_qualified
            and not reverse_prefix_endpoint_qualified
        ):
            issue_types.append(
                "tail3_window_completed_walk_terminal_not_directional_extreme"
            )
        if str(unit.get("direction") or "") != geometric_direction:
            issue_types.append("net_direction_mismatch")
        if root_structure_rules:
            allowed_singleton = False
        else:
            allowed_singleton = bool(
                len(rows) == 1
                and (
                    (
                        unit.get("ggdd_single_segment_turn")
                        and str(unit.get("source_layer") or "") == "fallback_structural_a_b_split"
                    )
                    or (
                        unit.get("endpoint_single_segment_turn")
                        and str(unit.get("source_layer") or "") == "fallback_endpoint_singleton_repartition"
                    )
                )
            )
        if (len(rows) < 3 or len(rows) % 2 == 0) and not allowed_singleton:
            issue_types.append("illegal_segment_count")
        if not first_last_same:
            issue_types.append("first_last_segment_direction_mismatch")

        if earlier_extreme_required and not issue_types:
            from .earlier_extreme_completion_audit import (
                verified_prior_anchor_from_audit,
            )

            verified_v70_prior_anchors.append(
                verified_prior_anchor_from_audit(
                    unit_id,
                    earlier_extreme_completion_audit,
                    replay_source_rows,
                )
            )

        audits.append(
            {
                "final_unit_id": unit_id,
                "label": str(unit.get("label") or ""),
                "source_layer": str(unit.get("source_layer") or ""),
                "status": "fail" if issue_types else "pass",
                "issue_types": issue_types,
                "start_seg_idx": int(unit["start_seg_idx"]),
                "end_seg_idx": int(unit["end_seg_idx"]),
                "segment_count": int(unit.get("segment_count") or len(rows)),
                "direction": str(unit.get("direction") or ""),
                "geometric_direction": geometric_direction,
                "center_count": int(len(centers)),
                "center_source": center_source,
                "structure_violations": [str(item) for item in structure_violations],
                "centers": centers,
                "third_bsp_events": third_bsp_events,
                "third_bsp_return_events": third_bsp_return_events,
                "l1_complete_walk_role_facts": l1_role_facts,
                "upgrade_a_center_ids": [int(row["center_id"]) for row in upgrade_a],
                "upgrade_b_group_ids": [int(row["upgrade_b_group_id"]) for row in upgrade_b],
                "endpoint_audit": endpoint,
                "retained_historical_cut_audit": {
                    "declared": unit.get("retained_historical_cut") is True,
                    "passed": retained_historical_cut_valid,
                    "matching_evidence_count": len(matching_retained_edges),
                },
                "initial_extreme_segment_audit": {
                    "rule": INITIAL_EXTREME_OVERLAP_POLICY,
                    "applied": uniform_rules,
                    "passed": not initial_extreme_witnesses,
                    "witnesses": initial_extreme_witnesses,
                },
                "reverse_origin_audit": {
                    "rule": REVERSE_ORIGIN_POLICY,
                    "applied": uniform_rules and endpoint_policy == "legacy_compatible" and len(rows) >= 7,
                    "passed": origin_witness is None,
                    "witness": origin_witness,
                },
                "v27_completion_confirmation_audit": v27_completion_audit,
                "earlier_extreme_completion_audit": (
                    earlier_extreme_completion_audit
                ),
                "first_last_segment_direction_same": bool(first_last_same),
                "allowed_ggdd_single_segment_turn": bool(allowed_singleton),
                "allowed_single_segment_turn": bool(allowed_singleton),
            }
        )
        if local_key is not None and not v27_completion_replay_failed:
            local_checks.store(local_key, audits[-1])

    fail_rows = [row for row in audits if row["status"] == "fail"]
    excluded_rows = [row for row in audits if row["status"] == "excluded"]
    issue_counts = _projection.count_issues(audits)
    if root_structure_rules and v2_policy == "ver9":
        endpoint_rule = (
            "all_walks_require_strict_directional_start_and_end_extremes"
            if endpoint_policy == "strict"
            else (
                "three_segment_old_rules_outside_tail3_window;walks_ge5_keep_existing_endpoint_channels_or_prefix3_origin_extension_or_single_fixed_center_one_sided_directional_endpoint;terminal_must_be_post_first_same_direction_p2_extreme_unless_an_independently_rebuilt_endpoint_exception_passes;tail3_window_complete_walks_require_terminal_directional_p1_p2_extreme_or_an_independently_rebuilt_endpoint_exception"
                if allow_single_center_one_sided_directional_endpoint
                else "three_segment_old_rules_outside_tail3_window;walks_ge5_keep_existing_endpoint_channels_or_prefix3_origin_extension;terminal_must_be_post_first_same_direction_p2_extreme;tail3_window_complete_walks_require_terminal_directional_p1_p2_extreme"
            )
        )
    else:
        endpoint_rule = "legacy_level_specific_endpoint_audit"
    return {
        "schema_version": "final_same_level_walk_audit_v1",
        "rules": {
            "read_only": True,
            "center_rescan": "completed_walk_v2_role_parser_then_explicit_or_fixed_overlap_fallback",
            "l1_extension_membership": (
                "complete_consecutive_two_segment_pair_both_touch_fixed_zd_zg"
                if paired_l1_members
                else "legacy_individual_overlap"
            ),
            "l0_role_parser": "reverse_three_segment_core_plus_paired_fixed_zd_zg_extensions_with_explicit_zero_center",
            "upgrade_a": "any_internal_center_segment_count_gte_9_is_unresolved",
            "upgrade_b": "any_internal_centers_have_full_member_dd_gg_overlap_including_boundary_contact",
            "connector": "actual_inter_center_connector_cannot_contain_enter_reverse_three_member_core_and_leave",
            "endpoint": endpoint_rule,
            "tail3_window_completion": {
                "evidence_required": tail_window_evidence_required,
                "evidence_missing": tail_window_evidence_missing,
                "declares_enforced": tail_window_declares_enforced,
                "metadata_valid": tail_window_metadata_valid,
                "contract_checks": tail_window_contract_checks,
                "ordinary_short_native_input_scope": ordinary_short_scope,
                **({"fixed_origin_break_wait_scope": origin_wait_scope}
                   if fixed_origin_wait is not None else {}),
                "window_unresolved_local_recheck": unresolved_local_recheck,
                "v47_formed_live_priority_recheck": (
                    v47_formed_live_priority_recheck
                ),
                "window_start_seg_idx": (
                    tail_window_start_seg_idx
                    if tail_window_declares_enforced
                    else None
                ),
            },
            "cold_short_pending_initialization": cold_short_pending_audit,
            "reverse_origin": REVERSE_ORIGIN_POLICY if uniform_rules and endpoint_policy == "legacy_compatible" else "not_applied",
            "net_direction": "walk_direction_must_equal_p1_to_p2_geometric_direction_at_every_length",
        },
        "final_unit_count": int(len(final_units)),
        "audited_walk_count": int(sum(row["status"] in {"pass", "fail"} for row in audits)),
        "pass_count": int(sum(row["status"] == "pass" for row in audits)),
        "fail_count": int(len(fail_rows)),
        "pending_count": int(sum(row["status"] == "pending" for row in audits)),
        "unresolved_count": int(
            sum(row["status"] == "unresolved" for row in audits)
        ),
        "excluded_count": int(len(excluded_rows)),
        "excluded_ranges": [
            [int(row.get("start_seg_idx", -1)), int(row.get("end_seg_idx", -1))]
            for row in excluded_rows
        ],
        "issue_counts": issue_counts,
        "unit_audits": audits,
        "failed_units": fail_rows,
        "center_shapes": {
            "center_count": int(shapes.get("center_count") or 0),
            "upgrade_a_center_count": int(shapes.get("upgrade_a_center_count") or 0),
            "upgrade_b_group_count": int(shapes.get("upgrade_b_group_count") or 0),
        },
        "third_bsp_protection_audit": {
            "protection_count": int(len(protection_audits)),
            "verified_count": int(
                sum(bool(row["verified"]) for row in protection_audits)
            ),
            "recomputed_cut_after_global_indices": sorted(recomputed_protection_cuts),
            "protections": protection_audits,
        },
        "segments": reported_segments,
    }


_AUDIT_RECEIPT_BUILDER = _compute_final_same_level_walks_audit
_UPPER_AUDIT_NATIVE = tuple(
    (fn.__name__, fn, fn.__code__) for fn in (
        _compute_final_same_level_walks_audit, _build_independent_audit_raw_candidates,
        _build_independent_audit_q0_graph, _build_v30_audit_qualified_graphs,
        _build_independent_audit_completion_graph, resolve_endpoint_rule_profile,
    )
)


def _verified_rebaseline_audit_view(
    payload: dict[str, Any], rules: Mapping[str, Any],
    diagnostics: Mapping[str, Any], tail_window: Mapping[str, Any],
    final_units: Sequence[Mapping[str, Any]],
) -> tuple[Any, ...] | None:
    """Bind the independent auditor's inputs across its different callers."""
    from .l0_whole_priority import COLD_SHORT_PENDING_STATUS, same_level_geometry_rows

    level = str(payload.get("base_level") or "L0").upper()
    left_anchor = diagnostics.get("left_boundary_anchor") or {}
    short_tail = tail_window.get("cold_short_pending_initialization")
    sources = payload.get("segments")
    if (
        level not in {"L0", "L1", "L2", "L3"}
        or type(rules) is not dict or type(tail_window) is not dict
        or type(left_anchor) is not dict or type(sources) not in (list, tuple)
        or any(type(row) is not dict for row in sources)
        or any(
            type(row.get("is_sure")) is not bool
            or any(
                type(row.get(field)) not in (int, float) or not isfinite(row[field])
                for field in ("p1", "p2", "low", "high")
            )
            for row in sources
        )
        or any(type(unit) is not dict for unit in final_units)
        or not any(unit.get("unit_type") == "walk" for unit in final_units)
        or left_anchor.get("fixed_classification_head") is True
        or left_anchor.get("status") == COLD_SHORT_PENDING_STATUS
        or (
            short_tail is not None
            and (type(short_tail) is not dict or short_tail.get("activated") is not False)
        )
        or any("cold_short_pending_initialization" in unit for unit in final_units)
    ):
        return None

    # A real walk and no short initialization claim exclude the two branches
    # which read the symbol and pre-projection confirmation lists.
    return (
        level,
        payload["rule_version"],
        rules,
        same_level_geometry_rows(sources, base_level=level, endpoint_policy="legacy_compatible"),
        list(final_units),
        left_anchor,
        tail_window,
        payload.get("experimental_pending_reverse_no_extreme_enabled") is True,
        list(payload.get("third_bsp_boundary_protections") or []),
        list(payload.get("frozen_boundaries") or []),
    )


def _final_same_level_audit_receipt_key(
    same_level_payload: Mapping[str, Any],
    *,
    cache: Mapping[str, Any],
    audit_builder: Any,
    _delta=None,
) -> str | None:
    """Bind a passing receipt to the complete payload and active rule context."""
    from .deferred_completion_selection import unpartitioned_full_history_scope
    from .l0_whole_priority import (
        PREVIOUS_RULE_VERSION,
        RULE_VERSION,
        rule_configuration,
        selected_l0_ruleset,
    )

    rules = same_level_payload.get("rules")
    diagnostics = same_level_payload.get("whole_priority_diagnostics")
    if not isinstance(rules, Mapping) or not isinstance(diagnostics, Mapping):
        return None
    tail_window = diagnostics.get("tail_window_optimization")
    if not isinstance(tail_window, Mapping):
        return None
    scope_evidence = tail_window.get("scope_evidence")
    final_units = same_level_payload.get("final_units")
    if not isinstance(scope_evidence, Mapping) or not isinstance(final_units, Sequence):
        return None

    selected_ruleset = selected_l0_ruleset()
    authorization = cache.get("verified_full_rebaseline")
    rebaseline_receipts_allowed = bool(
        authorization is not None
        and scope_evidence.get("rule_change_rebaseline") is True
        and authorization == (
            scope_evidence.get("scope_revision"),
            scope_evidence.get("baseline_manifest_revision"),
            scope_evidence.get("baseline_algorithm_revision"),
        )
        and cache["binding"].endswith(":" + authorization[0])
    )
    cold_receipts_allowed = (
        scope_evidence.get("cold_full_initialization") is True
        and scope_evidence.get("rule_change_rebaseline") is not True
    )
    eligible = bool(
        selected_ruleset == "ver9"
        and same_level_payload.get("rule_version") == RULE_VERSION
        and rules.get("engine") == RULE_VERSION
        and rules.get("endpoint_policy") == "legacy_compatible"
        and (cold_receipts_allowed or rebaseline_receipts_allowed)
        and unpartitioned_full_history_scope(scope_evidence)
        and tail_window.get("scope_status") == "resolved"
        and not (tail_window.get("scope_errors") or [])
        and tail_window.get("retained_source_edge_count") == 0
        and not (tail_window.get("retained_source_edges") or [])
        and tail_window.get("prefix_edge_count") == 0
        and not (same_level_payload.get("retained_source_edges") or [])
        and not (same_level_payload.get("frozen_boundaries") or [])
        and not (same_level_payload.get("fixed_boundaries") or [])
        and all(
            isinstance(unit, Mapping)
            and unit.get("frozen") is not True
            and unit.get("fixed") is not True
            and unit.get("retained_historical_cut") is not True
            for unit in final_units
        )
    )
    if not eligible:
        return None

    proof_payload = same_level_payload
    if (
        (cold_receipts_allowed or rebaseline_receipts_allowed)
        and audit_builder is _AUDIT_RECEIPT_BUILDER
        and type(same_level_payload) is dict
        and type(diagnostics) is dict
    ):
        view = _verified_rebaseline_audit_view(
            same_level_payload, rules, diagnostics, tail_window, final_units,
        )
        if view is not None:
            source_view = _canonical_independent_audit_source_rows(
                view[3], _receipt_source_view=True,
            )
            prefix = "verified_view:"
            runtime_configuration = None
            if source_view is not None:
                runtime_configuration = rule_configuration()
                if runtime_configuration.get("endpoint_policy") != "legacy_compatible":
                    source_view = None
            if source_view is not None:
                # This changes only a private receipt key. Every source value,
                # unit, rule and scope still binds the independently built body;
                # the original source echo is reconstructed for each caller.
                view = (*view[:3], source_view, *view[4:])
                prefix = "verified_view:source_echo:"
            identity = (
                cache["binding"], id(audit_builder), selected_ruleset,
                PREVIOUS_RULE_VERSION, view,
            )
            if source_view is not None:
                identity += (runtime_configuration,)
            encoded = marshal.dumps(identity, 2)
            if _delta is not None and source_view is not None:
                _delta.bind(cache, same_level_payload, identity, _candidate_encode, audit_builder)
            return prefix + hashlib.sha256(encoded).hexdigest()
        # This audit reads neither these report attachments nor the solver timer.
        # Keep every source, unit, witness and scope field in the typed key.
        proof_payload = dict(same_level_payload)
        for key in ("fallback_repair", "pre_fallback_final_units", "reference_partition"):
            proof_payload.pop(key, None)
        proof_payload["whole_priority_diagnostics"] = dict(diagnostics)
        proof_payload["whole_priority_diagnostics"].pop("elapsed_ms", None)

    identity = {
        "binding": cache["binding"],
        "rule_version": RULE_VERSION,
        "previous_rule_version": PREVIOUS_RULE_VERSION,
        "selected_l0_ruleset": selected_ruleset,
        "audit_builder": {
            "module": getattr(audit_builder, "__module__", None),
            "qualname": getattr(audit_builder, "__qualname__", None),
            "process_identity": id(audit_builder),
        },
        "actual_mode": {
            "base_level": str(same_level_payload.get("base_level") or "L0").upper(),
            "uniform_current_rule": True,
            "endpoint_policy": rules.get("endpoint_policy"),
            "left_boundary_policy": rules.get("left_boundary_policy"),
            "experimental_pending_reverse_no_extreme_enabled": (
                same_level_payload.get(
                    "experimental_pending_reverse_no_extreme_enabled"
                )
                is True
            ),
            "deferred_completion_selection_applied": (
                tail_window.get("deferred_completion_selection_applied") is True
            ),
            "deferred_completion_selection_prefix_present": (
                tail_window.get("deferred_completion_selection_prefix") is not None
            ),
        },
        "same_level_payload": proof_payload,
    }
    encoded = json.dumps(
        identity,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")
    # JSON verifies the complete canonical data, while marshal also binds
    # Python container/key types and shared references without flattening them.
    # A private round-trip removes external reference-count influence while
    # preserving payload values, Python types and internal shared references.
    typed_payload = marshal.dumps(
        marshal.loads(marshal.dumps(proof_payload, 4)), 4
    )
    digest = hashlib.sha256()
    digest.update(len(encoded).to_bytes(8, "big"))
    digest.update(encoded)
    digest.update(len(typed_payload).to_bytes(8, "big"))
    digest.update(typed_payload)
    return digest.hexdigest()


def audit_final_same_level_walks(
    same_level_payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Return an independently computed audit or an exact passing receipt."""
    from .._release import R4F_ENABLED, R4F_RULE
    if R4F_ENABLED and same_level_payload.get("rule_version") == R4F_RULE:
        from .r4f.production import audit
        return audit(same_level_payload)
    cache = _AUDIT_REPLAY_CACHE.get()
    key = None
    delta = _projection._CURRENT.get()
    if cache is not None:
        try:
            key = _final_same_level_audit_receipt_key(
                same_level_payload,
                cache=cache,
                audit_builder=_compute_final_same_level_walks_audit,
                _delta=delta,
            )
        except (TypeError, ValueError, KeyError, OverflowError):
            # Non-canonical inputs keep the original full audit path.
            key = None
        if key is not None and key in cache["receipts"]:
            receipts = cache["receipts"]
            serialized = receipts.pop(key)
            receipts[key] = serialized
            try:
                restored = marshal.loads(serialized)
            except (EOFError, TypeError, ValueError):
                del receipts[key]
                cache["receipt_bytes"] -= len(serialized)
            else:
                cache["receipt_hits"] += 1
                if key.startswith("verified_view:"):
                    cache["verified_view_receipt_hits"] = cache.get("verified_view_receipt_hits", 0) + 1
                if key.startswith("verified_view:source_echo:"):
                    from .l0_whole_priority import same_level_geometry_rows

                    # Private receipt bodies never echo another caller's raw
                    # source representation. Detach nested source containers too,
                    # preserving the existing receipt mutation isolation.
                    echo = same_level_geometry_rows(
                        same_level_payload["segments"],
                        base_level=str(same_level_payload.get("base_level") or "L0"),
                        endpoint_policy="legacy_compatible",
                    )
                    restored["segments"] = marshal.loads(marshal.dumps(echo, 4))
                return restored
        if key is not None:
            cache["receipt_misses"] += 1

    # Keep real audit exceptions and all rule behavior outside key handling.
    from .l1_window_dependencies import use_l1_role_lane

    level = str(same_level_payload.get("base_level") or "L0")
    started = perf_counter()
    with use_l1_role_lane(level, "audit"):
        result = _compute_final_same_level_walks_audit(same_level_payload)
    if delta is not None:
        delta.remember(same_level_payload, result)
    if cache is not None:
        cache["independent_audit_computes"] = cache.get("independent_audit_computes", 0) + 1
        builds = cache.setdefault("builds_by_level", {})
        seconds = cache.setdefault("seconds_by_level", {})
        builds[level] = builds.get(level, 0) + 1
        seconds[level] = seconds.get(level, 0.0) + perf_counter() - started
    if (
        cache is not None
        and key is not None
        and type(result.get("fail_count")) is int
        and result["fail_count"] == 0
    ):
        try:
            receipt_body = (
                {name: value for name, value in result.items() if name != "segments"}
                if key.startswith("verified_view:source_echo:") else result
            )
            serialized = marshal.dumps(receipt_body, 4)
        except (TypeError, ValueError):
            return result
        size = len(serialized)
        if size <= _AUDIT_RECEIPT_CACHE_MAX_BYTES:
            receipts = cache["receipts"]
            while receipts and (
                len(receipts) >= _AUDIT_RECEIPT_CACHE_MAX_ENTRIES
                or int(cache["receipt_bytes"]) + size
                > _AUDIT_RECEIPT_CACHE_MAX_BYTES
            ):
                old_key = next(iter(receipts))
                old_serialized = receipts.pop(old_key)
                cache["receipt_bytes"] -= len(old_serialized)
            receipts[key] = serialized
            cache["receipt_bytes"] += size
    return result


def audit_targeted_final_same_level_walk(
    same_level_payload: Mapping[str, Any], *, final_unit_id: int,
    compact_receipt: bool = False,
) -> dict[str, Any]:
    """Independently audit one real unit without claiming a full-path receipt.

    The same production recomputation is used.  Only the tail-window diagnostic
    contract is deferred because that contract compares the complete selected
    path and cannot be established from a deliberately partial unit set.  All
    unit-local structure, endpoint, completion, confirmation, BSP and source
    failures remain blocking.
    """
    context = dict(same_level_payload.get("targeted_audit_context") or {})
    try:
        path = list(context["selected_path"])
        requested = tuple(int(value) for value in context["requested_range"])
        requested_units = [unit for unit in same_level_payload.get("final_units") or []
                           if int(unit.get("final_unit_id", -1)) == int(final_unit_id)]
        if len(requested_units) != 1:
            raise ValueError("requested unit identity is not unique")
        requested_is_walk = requested_units[0].get("unit_type") == "walk"
        rows = list(same_level_payload.get("segments") or [])
        indices = [int(row["idx"]) for row in rows]
        positions = {value: position for position, value in enumerate(indices)}
        diagnostics = same_level_payload.get("whole_priority_diagnostics") or {}
        tail = diagnostics.get("tail_window_optimization") or diagnostics.get("tail3_window_completion") or {}
        # Source domain is independently recorded by the native solver.
        domain_start = int(tail["classification_domain_start_seg_idx"])
        domain_end = int(tail["classification_domain_end_seg_idx"])
        cursor = positions[domain_start]
        requested_positions = []
        for position, edge in enumerate(path):
            first, last = int(edge["start_seg_idx"]), int(edge["end_seg_idx"])
            if positions[first] != cursor or positions[last] < cursor:
                raise ValueError("noncontiguous selected path")
            cursor = positions[last] + 1
            if (first, last) == requested and bool(edge.get("is_walk")) == requested_is_walk:
                requested_positions.append(position)
        if cursor != positions[domain_end] + 1 or len(requested_positions) != 1:
            raise ValueError("selected path does not bind request and domain")
        first_walk = next((int(edge["start_seg_idx"]) for edge in path if edge.get("is_walk") is True), None)
        declared_first_walk = context.get("selected_first_walk_start_seg_idx")
        if first_walk != (int(declared_first_walk) if declared_first_walk is not None else None):
            raise ValueError("selected head declaration does not match path")
        request_position = requested_positions[0]
        predecessor = path[request_position - 1] if request_position else None
        if context.get("requested_predecessor") != predecessor:
            raise ValueError("requested predecessor does not match path")
        matching_units = [unit for unit in same_level_payload.get("final_units") or []
                          if int(unit.get("final_unit_id", -1)) == int(final_unit_id)]
        if len(matching_units) != 1 or (
            int(matching_units[0]["start_seg_idx"]), int(matching_units[0]["end_seg_idx"])
        ) != requested or int(context["requested_final_unit_id"]) != int(final_unit_id):
            raise ValueError("requested real unit does not match path")
    except (KeyError, TypeError, ValueError, IndexError, StopIteration) as exc:
        return {"schema_version": "targeted_final_same_level_walk_audit_v1",
                "status": "fail", "reason": "invalid_source_bound_targeted_context",
                "final_unit_id": int(final_unit_id), "unit_audit": None,
                "blocking_issue_types": ["invalid_source_bound_targeted_context"],
                "detail": str(exc)}
    # Partial receipts never enter the public complete-audit receipt cache.
    # Targeted recomputation owns the same independent proof lane as the
    # public auditor; it must not inherit a surrounding classifier bank.
    from .l1_window_dependencies import use_l1_role_lane

    level = str(same_level_payload.get("base_level") or "L0")
    from . import upper_priority_reuse as _upper
    with use_l1_role_lane(level, "audit"), _upper.checking() as pending_proof:
        audit = _compute_final_same_level_walks_audit(same_level_payload, _targeted_context=context)
    matches = [
        dict(row)
        for row in audit.get("unit_audits") or []
        if int(row.get("final_unit_id", -1)) == int(final_unit_id)
    ]
    if len(matches) != 1:
        return {
            "schema_version": "targeted_final_same_level_walk_audit_v1",
            "status": "fail",
            "reason": "independent_audit_did_not_return_one_requested_unit",
            "final_unit_id": int(final_unit_id),
            "unit_audit": None,
            "full_recomputation": audit,
        }
    unit_audit = matches[0]
    tail_contract = (
        ((audit.get("rules") or {}).get("tail3_window_completion") or {})
    )
    contract_checks = dict(tail_contract.get("contract_checks") or {})
    failed_contract_checks = sorted(
        str(name) for name, passed in contract_checks.items()
        if passed is not True
    )
    sparse_only_contract_checks = {
        "actual_prefix_matches_v24_baseline_edge_for_edge",
        "actual_path_matches_selected_path_evidence",
        "selected_terminal_kind_matches_materialized_tail",
        "window_reaches_physical_tail",
    }
    targeted_context = same_level_payload.get("targeted_audit_context") or {}
    tail_contract_deferable = bool(
        targeted_context
        and failed_contract_checks
        and set(failed_contract_checks).issubset(sparse_only_contract_checks)
    )
    deferred = (
        {"tail3_window_diagnostic_contract_invalid"}
        if tail_contract_deferable else set()
    )
    blocking = sorted(
        str(value)
        for value in unit_audit.get("issue_types") or []
        if str(value) not in deferred
    )
    deferred_present = sorted(
        str(value)
        for value in unit_audit.get("issue_types") or []
        if str(value) in deferred
    )
    global_blocking: set[str] = set()
    for failed_unit in audit.get("failed_units") or []:
        for value in failed_unit.get("issue_types") or []:
            issue = str(value)
            if issue == "tail3_window_diagnostic_contract_invalid" and tail_contract_deferable:
                continue
            global_blocking.add(issue)
    blocking = sorted(set(blocking).union(global_blocking))
    result = {
        "schema_version": "targeted_final_same_level_walk_audit_v1",
        "status": "pass" if not blocking else "fail",
        "reason": "" if not blocking else "targeted_walk_independent_audit_failed",
        "final_unit_id": int(final_unit_id),
        "blocking_issue_types": blocking,
        "deferred_full_path_issue_types": deferred_present,
        "deferred_full_path_contract_checks": (
            failed_contract_checks if tail_contract_deferable else []
        ),
        "blocking_full_path_contract_checks": (
            [] if tail_contract_deferable else failed_contract_checks
        ),
        "full_path_audit_required_at_formal_materialization": True,
        "unit_audit": unit_audit,
        "full_recomputation": audit,
    }
    if compact_receipt:
        result["unit_audit"] = {
            key: unit_audit.get(key)
            for key in ("final_unit_id", "start_seg_idx", "end_seg_idx", "unit_type", "direction", "status", "issue_types")
        }
        result["full_recomputation"] = {
            "pass_count": audit.get("pass_count"),
            "fail_count": audit.get("fail_count"),
            "pending_count": audit.get("pending_count"),
            "issue_counts": dict(audit.get("issue_counts") or {}),
            "contract_checks": contract_checks,
            "detail_omitted_from_compact_receipt": True,
        }
        result["receipt_scope"] = "same_independent_checks_compact_diagnostic_only"
    if not blocking:
        _upper.approve(pending_proof)
    return result


def classify_final_walk_issue_severity(
    unit_audit: Mapping[str, Any],
    *,
    input_segment_count: int,
    base_level: str = "",
) -> str:
    """Classify an audit issue as edge, minor, or severe.

    A single endpoint displaced by only one segment is retained as a visible
    minor deviation instead of forcing another broad repartition.  Reversed
    extrema, both endpoints wrong, structural-center failures, and larger
    middle displacements remain severe. L1 long walks accept only the
    endpoint audit's strict or full-range cases; other endpoint failures
    require repair regardless of displacement or physical-edge position.
    """
    if str(unit_audit.get("status") or "") in {"pass", "excluded"}:
        return "none"
    issues = list(unit_audit.get("issue_types") or [])
    hard_failures = {
        "confirmed_reverse_walk_breaks_origin",
        FORMING_ORIGIN_FAILURE,
        "left_boundary_start_not_directional_extreme",
        "unresolved_upgrade_a_center_gte_9",
        "unresolved_upgrade_b_ggdd_overlap",
        "net_direction_mismatch",
        "illegal_segment_count",
        "first_last_segment_direction_mismatch",
        THIRD_BSP_REQUIRED_CUT_UNSATISFIED,
        THIRD_BSP_RETURN_TO_CENTER,
        L1_THIRD_BSP_REQUIRED_CUT,
        L1_THIRD_BSP_RETURN_TO_CENTER,
        "third_bsp_boundary_protection_unverifiable",
    }
    if hard_failures.intersection(issues):
        return "severe"
    if (
        str(base_level).upper() == "L1"
        and int(unit_audit.get("segment_count") or 0) >= 5
        and "endpoint_not_at_required_extremes" in issues
    ):
        return "severe"
    start = int(unit_audit.get("start_seg_idx", -1))
    end = int(unit_audit.get("end_seg_idx", -1))
    if start == 1 or end == int(input_segment_count):
        return "edge_unconfirmed"
    if issues == ["endpoint_not_at_required_extremes"]:
        endpoint = unit_audit.get("endpoint_audit") or {}
        start_ok = bool(endpoint.get("start_is_strict_extreme"))
        end_ok = bool(endpoint.get("end_is_strict_extreme"))
        if start_ok != end_ok:
            shift = int(endpoint.get("end_shift_segments") if start_ok else endpoint.get("start_shift_segments"))
            if abs(shift) <= 1:
                return "minor_endpoint_deviation"
    return "severe"


__all__ = [
    "audit_final_same_level_walks",
    "audit_targeted_final_same_level_walk",
    "classify_final_walk_issue_severity",
]
