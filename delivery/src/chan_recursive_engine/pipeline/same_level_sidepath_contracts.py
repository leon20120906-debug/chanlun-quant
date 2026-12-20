"""Contract validation for additive L0→L4 side-path delivery bundles."""

from __future__ import annotations

import hashlib
import json
import marshal
import math
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from .pending_segment_preview import mt5_segment_display_revision_core
from .streamed_receipt_json import canonical_revision, typed_content_revision
from .fixed_core_member_continuity import (
    bridge_source_fields_were_explicit, fixed_core_pair_facts,
)
from .same_level_recursive import (
    MT5_L2_CENTER_LEVELS,
    MT5_L2_OUTPUT_SCOPE,
    MT5_L2_SEGMENT_LEVELS,
)


STRICT_CENTER_PARENT_LEVELS = (("L0", "L1"), ("L1", "L2"), ("L2", "L3"), ("L3", "L4"))
CENTER_LIFECYCLE_STATES = {
    "LEFT_INSIDE_PARENT",
    "PARENT_BOUNDARY_NO_LEAVE",
    "LIVE_TAIL_OPEN",
}
SINGLE_AUTHORITATIVE_CHAIN = "single_authoritative_chain_v1"
_COORDINATE_UNIT_FIELDS = (
    "final_unit_id",
    "final_unit_label",
    "unit_type",
    "direction",
    "segment_indices",
    "boundary_pending_side",
    "is_sure",
)
_SINGLE_CHAIN_SEGMENT_FIELDS = (
    "idx", "name", "begin_idx", "end_idx", "t1", "t2", "p1", "p2",
    "high", "low", "dir", "direction", "is_sure", "source_level",
    "source_level_local_indices", "source_root_l0_segment_indices",
    "source_final_unit_id", "source_final_unit_label", "source_layer",
    "segment_count", "source_is_ggdd_single_segment_turn",
    "ggdd_single_segment_turn", "rule", "source_is_single_segment_turn",
    "single_segment_turn",
)

# Keep producer/validator revisions aligned: these fields are report or
# scheduler metadata, not official L0-L4 structure identity.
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
    }
)


def _revision(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _structural_revision(value: Any) -> str:
    """Mirror the producer's revision for structure, not derived labels."""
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
    """Mirror the producer's structure-only manifest revision hash."""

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


def _contract_structural_binding(
    bundle: Mapping[str, Any],
) -> tuple[
    str,
    str,
    tuple[tuple[str, str], ...],
    tuple[tuple[str, str, str], ...],
    str,
]:
    """Return the cheap structural identity used by a process-local proof.

    The full contract validator remains the authority.  Downstream signal and
    publication stages only need to prove that they still reference the exact
    validated object and that its revision envelopes have not changed.  Source
    center revisions are recomputed because the producer stores them in the
    manifest rather than alongside ``centers_by_level``.
    """

    manifest = dict(bundle.get("manifest") or {})
    manifest_revision = "|".join(
        (
            str(manifest.get("revision") or ""),
            _manifest_revision(
                {key: value for key, value in manifest.items() if key != "revision"}
            ),
        )
    )
    generation = dict(bundle.get("mt5_generation") or {})
    generation_revision = "|".join(
        (
            str(generation.get("revision") or ""),
            _revision(
                {key: value for key, value in generation.items() if key != "revision"}
            ),
        )
    )

    levels = bundle.get("levels") or {}
    mt5_segments = bundle.get("mt5_segments_by_level") or {}
    level_revisions = tuple(
        (f"levels:{level}", str((levels.get(level) or {}).get("revision") or ""))
        for level in sorted(levels)
    ) + tuple(
        (
            f"mt5_segments:{level}",
            str((mt5_segments.get(level) or {}).get("revision") or ""),
        )
        for level in sorted(mt5_segments)
    )

    centers_by_level = bundle.get("centers_by_level") or {}
    mt5_centers = bundle.get("mt5_centers_by_level") or {}
    center_revisions = tuple(
        (
            level,
            _revision(list(centers_by_level.get(level) or [])),
            str((mt5_centers.get(level) or {}).get("revision") or ""),
        )
        for level in sorted(set(centers_by_level) | set(mt5_centers))
    )
    # Bind the proof to the complete prepared/published payload, not merely
    # the files handed to the transaction.  Local builders, watch diagnostics,
    # provenance, anomalies and the analysis report are all downstream inputs
    # and must invalidate a proof when nested in-place mutation changes them.
    publication_payload = {
        str(key): value
        for key, value in dict(bundle).items()
        if str(key) not in {"contract_proof", "validated_contract_proof"}
    }
    try:
        publication_payload_digest = typed_content_revision(publication_payload)
    except (TypeError, ValueError, OverflowError, RecursionError):
        publication_payload_digest = _revision(publication_payload)
    return (
        manifest_revision,
        generation_revision,
        level_revisions,
        center_revisions,
        publication_payload_digest,
    )


@dataclass(frozen=True)
class ValidatedSidepathContractProof:
    """Process-local proof that one prepared bundle passed strict validation.

    This object is deliberately not serializable/persisted.  Object identity
    prevents a shallow/deep copy from inheriting a proof, while the structural
    revision tuple detects in-place mutation of the prepared bundle before a
    downstream consumer can reuse the validation result.
    """

    bundle_identity: int
    bundle_revision: str
    manifest_revision: str
    generation_revision: str
    level_revisions: tuple[tuple[str, str], ...]
    center_revisions: tuple[tuple[str, str, str], ...]
    publication_payload_digest: str
    validation: Mapping[str, Any]

    @classmethod
    def from_validation(
        cls,
        bundle: Mapping[str, Any],
        validation: Mapping[str, Any],
    ) -> "ValidatedSidepathContractProof":
        if not bool(validation.get("passed")):
            raise ValueError("cannot create a proof for a failed sidepath validation")
        (
            manifest_revision,
            generation_revision,
            level_revisions,
            center_revisions,
            publication_payload_digest,
        ) = _contract_structural_binding(bundle)
        return cls(
            bundle_identity=id(bundle),
            bundle_revision=str(validation.get("bundle_revision") or ""),
            manifest_revision=manifest_revision,
            generation_revision=generation_revision,
            level_revisions=level_revisions,
            center_revisions=center_revisions,
            publication_payload_digest=publication_payload_digest,
            validation=MappingProxyType(dict(validation)),
        )

    def matches(self, bundle: Mapping[str, Any]) -> bool:
        if id(bundle) != self.bundle_identity:
            return False
        (
            manifest_revision,
            generation_revision,
            level_revisions,
            center_revisions,
            publication_payload_digest,
        ) = _contract_structural_binding(bundle)
        return (
            manifest_revision == self.manifest_revision
            and generation_revision == self.generation_revision
            and level_revisions == self.level_revisions
            and center_revisions == self.center_revisions
            and publication_payload_digest == self.publication_payload_digest
        )

    def validation_for(self, bundle: Mapping[str, Any]) -> dict[str, Any]:
        if not self.matches(bundle):
            raise RuntimeError(
                "validated sidepath contract proof was invalidated by "
                "bundle identity or structural revision change"
            )
        return dict(self.validation)


def _display_revision(display_core: Mapping[str, Any]) -> str:
    """Mirror the display producer's structure-only revision hash."""

    return _revision(
        {
            key: value
            for key, value in dict(display_core).items()
            if key != "generated_at"
        }
    )


def _finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _strict_contiguous(values: list[int]) -> bool:
    return bool(values) and values == list(range(values[0], values[-1] + 1))


def _explicit_sure(row: Mapping[str, Any] | None) -> bool | None:
    value = (row or {}).get("is_sure")
    return value if isinstance(value, bool) else None


def derive_center_lifecycle_metadata(
    *,
    center: Mapping[str, Any],
    parent: Mapping[str, Any],
    source_segments: Sequence[Mapping[str, Any]],
    parent_is_global_last: bool,
    parent_is_confirmed: bool | None = None,
) -> dict[str, Any]:
    """Derive every formal-center lifecycle field from one reconstructed context.

    Producer and contract must call this with the same child universe.  Formal
    centers use the formal child coordinate stream: a later formal child walk
    outside this parent is right-side evidence, even if the watch stream omits
    it.  An explicit ``parent_is_confirmed`` value takes precedence over the
    direct parent's ``is_sure`` value; when both are unknown, only a global
    last parent that reaches the child tail is conservatively treated as live.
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
    effective_parent_confirmation = (
        parent_is_confirmed
        if parent_is_confirmed is not None
        else parent_is_sure
    )
    parent_is_mutable = (
        effective_parent_confirmation is False
        or (
            effective_parent_confirmation is None
            and parent_is_global_last
            and parent_reaches_child_tail
        )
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


def _coordinate_source_identity_revision(rows: list[Mapping[str, Any]]) -> str:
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


def _coordinate_units(
    coordinate_context: Mapping[str, Any],
    lane: str,
    level: str,
) -> list[Mapping[str, Any]]:
    lane_payload = coordinate_context.get(lane) or {}
    level_payload = (lane_payload.get("levels") or {}).get(level) or {}
    return [
        unit for unit in level_payload.get("final_units") or []
        if isinstance(unit, Mapping)
    ]


def mt5_parent_role_levels(
    payloads: Mapping[str, Mapping[str, Any]], rule_version: str,
) -> list[str]:
    return [
        level for level, _parent in STRICT_CENTER_PARENT_LEVELS
        if payloads.get(level, {}).get("rule_version") == rule_version
        and isinstance(payloads[level].get("rules"), Mapping)
        and payloads[level]["rules"].get("endpoint_policy") == "legacy_compatible"
    ]


def project_mt5_formal_centers(
    *,
    source_level: str,
    parent_level: str,
    source_segments: Sequence[Mapping[str, Any]],
    parent_segments: Sequence[Mapping[str, Any]],
    final_units: Sequence[Mapping[str, Any]],
    formal_coordinate_units: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Use the confirmed parent's selected roles for drawing, in formal coordinates."""
    if not parent_segments:
        return []
    source_by_idx = {int(row["idx"]): row for row in source_segments}
    last_child = source_by_idx[max(source_by_idx)]
    last_parent_idx = max(int(row["idx"]) for row in parent_segments)
    walks = {unit["final_unit_id"]: unit for unit in final_units if unit.get("unit_type") == "walk"}
    formal_walks = {
        unit["final_unit_id"]: unit
        for unit in formal_coordinate_units
        if unit.get("unit_type") == "walk"
    }

    def envelope(row: Mapping[str, Any]) -> tuple[float, float]:
        p1, p2 = float(row["p1"]), float(row["p2"])
        low = float(row["low"]) if _finite(row.get("low")) else min(p1, p2)
        high = float(row["high"]) if _finite(row.get("high")) else max(p1, p2)
        return min(low, p1, p2), max(high, p1, p2)

    centers: list[dict[str, Any]] = []
    for parent in parent_segments:
        indices = list(parent["source_level_local_indices"])
        if len(indices) == 1:
            continue  # A single-segment turn cannot contain a center.
        parent_idx = int(parent["idx"])
        unit_id = parent["source_final_unit_id"]
        walk = walks.get(unit_id)
        formal_walk = formal_walks.get(unit_id)
        direction = str(parent.get("direction") or parent.get("dir") or "").lower()
        if (
            walk is None
            or formal_walk is None
            or list(formal_walk["segment_indices"]) != indices
            or len(walk["segment_indices"]) != len(indices)
            or walk.get("direction") != direction
            or parent.get("is_sure") is not True
        ):
            raise ValueError(f"{parent_level}.{parent_idx}: formal center parent identity mismatch")

        roles = walk.get("l0_whole_priority_role_facts")
        if (
            not isinstance(roles, Mapping)
            or roles.get("valid") is not True
            or roles.get("protected_structure_violations")
            or not isinstance(roles.get("centers"), list)
        ):
            raise ValueError(f"{parent_level}.{parent_idx}: confirmed center roles are missing or invalid")
        if not roles["centers"]:
            continue
        excluded = {
            offset
            for key in ("connector_relative_offsets", "leave_relative_offsets", "terminal_leave_relative_offsets")
            for offset in roles.get(key) or []
        }
        child_rows = [source_by_idx[index] for index in indices]
        # Lifecycle uses this parent's children and the global child tail.
        lifecycle_sources = [*child_rows, last_child]
        previous_member_end = 0
        for selected in roles["centers"]:
            core = list(selected["core_relative_offsets"])
            members = list(selected["member_relative_offsets"])
            extension = list(selected["extension_relative_offsets"])
            if (
                len(core) != 3
                or members != core + extension
                or not _strict_contiguous(members)
                or members[0] <= previous_member_end
                or members[-1] >= len(indices)
                or excluded.intersection(members)
            ):
                raise ValueError(f"{parent_level}.{parent_idx}: invalid selected center membership")
            previous_member_end = members[-1]
            member_rows = [child_rows[offset] for offset in members]
            if any(row.get("is_sure") is not True for row in member_rows):
                raise ValueError(f"{parent_level}.{parent_idx}: unconfirmed selected center member")
            lows, highs = zip(*(envelope(row) for row in member_rows))
            zd, zg = float(selected["zd"]), float(selected["zg"])
            if zd > zg or zd != max(lows[:3]) or zg != min(highs[:3]):
                raise ValueError(f"{parent_level}.{parent_idx}: selected center bounds disagree with its core")

            member_indices = [indices[offset] for offset in members]
            end_idx = member_indices[-1]
            center = {
                "center_id": len(centers),
                "start_seg_idx": member_indices[0],
                "end_seg_idx": end_idx,
                "segment_indices": member_indices,
                "segment_count": len(member_indices),
                "zd": zd,
                "zg": zg,
                "dd": min(lows),
                "gg": max(highs),
                "parent_level": parent_level,
                "parent_segment_idx": parent_idx,
                "parent_segment_name": str(parent.get("name") or ""),
                "parent_trend_id": parent_idx,
                "parent_direction": direction,
                "source_level": source_level,
                "scope_rule": "confirmed_parent_center_members",
                "leave_seg_idx": end_idx + 1 if end_idx < indices[-1] else None,
            }
            center.update(derive_center_lifecycle_metadata(
                center=center, parent=parent, source_segments=lifecycle_sources,
                parent_is_global_last=parent_idx == last_parent_idx,
            ))
            centers.append(center)
    return centers


def _single_chain_compact_segment(row: Mapping[str, Any]) -> dict[str, Any]:
    compact: dict[str, Any] = {}
    for key in _SINGLE_CHAIN_SEGMENT_FIELDS:
        if key == "is_sure":
            compact[key] = row.get(key) is not False
        elif key in row:
            compact[key] = row.get(key)
    return compact


def _single_chain_compact_units(
    payload: Mapping[str, Any],
    *,
    level: str,
    source_index_map: Mapping[int, int] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Independently derive the written coordinate units from the report."""

    errors: list[str] = []
    mapped_units: list[dict[str, Any]] = []
    index_map = (
        {int(key): int(value) for key, value in source_index_map.items()}
        if source_index_map is not None
        else None
    )
    source_indices = sorted(index_map or {})
    source_min = min(source_indices, default=None)
    source_max = max(source_indices, default=None)
    if source_indices and source_indices != list(
        range(source_indices[0], source_indices[-1] + 1)
    ):
        errors.append(f"single authoritative {level}: formal source has internal gap")
    for position, raw in enumerate(payload.get("final_units") or []):
        if not isinstance(raw, Mapping):
            errors.append(
                f"single authoritative {level}: report unit {position} is invalid"
            )
            continue
        try:
            original = [int(value) for value in raw.get("segment_indices") or []]
        except (TypeError, ValueError):
            original = []
        if not _strict_contiguous(original):
            errors.append(
                f"single authoritative {level}: report unit {position} is not contiguous"
            )
            continue
        retained = list(original)
        if index_map is not None:
            missing = [value for value in original if value not in index_map]
            unit_type = str(raw.get("unit_type") or "")
            if missing and unit_type == "walk":
                errors.append(
                    f"single authoritative {level}: completed walk {raw.get('final_unit_id')} "
                    "loses a formal source"
                )
                continue
            if (
                missing
                and source_min is not None
                and source_max is not None
                and any(source_min <= value <= source_max for value in missing)
            ):
                errors.append(
                    f"single authoritative {level}: unit {raw.get('final_unit_id')} "
                    "has an internal formal gap"
                )
                continue
            retained = [value for value in original if value in index_map]
            if not retained:
                continue
            retained = [index_map[value] for value in retained]
            if not _strict_contiguous(retained):
                errors.append(
                    f"single authoritative {level}: projected unit "
                    f"{raw.get('final_unit_id')} is not contiguous"
                )
                continue
        unit = {
            key: raw.get(key)
            for key in _COORDINATE_UNIT_FIELDS
            if key in raw
        }
        unit["segment_indices"] = retained
        unit_type = str(raw.get("unit_type") or "")
        unit["confirmation_status"] = (
            "confirmed" if unit_type == "walk" else "pending"
            if unit_type == "boundary_pending" else "non_formal"
        )
        mapped_units.append(unit)
    if index_map is not None:
        flattened = [
            int(value)
            for unit in mapped_units
            for value in unit.get("segment_indices") or []
        ]
        if flattened != list(range(1, len(source_indices) + 1)):
            errors.append(
                f"single authoritative {level}: formal unit coverage mismatch"
            )
    return mapped_units, errors


def _single_authoritative_chain_errors(
    bundle: Mapping[str, Any],
    *,
    segments_by_level: Mapping[str, list[Mapping[str, Any]]],
    watch_segments_by_level: Mapping[str, list[Mapping[str, Any]]],
    coordinate_context: Mapping[str, Any],
) -> list[str]:
    """Cross-check every derived view against the one authoritative report."""

    errors: list[str] = []
    manifest = bundle.get("manifest") or {}
    scoped = manifest.get("output_scope") == MT5_L2_OUTPUT_SCOPE
    execution_levels = MT5_L2_SEGMENT_LEVELS if scoped else ("L0", "L1", "L2", "L3")
    terminal = "L3" if scoped else "L4"
    evidence_revisions = manifest.get("analysis_chain_evidence_revisions") or {}
    levels_payload = bundle.get("levels") or {}
    if not isinstance(evidence_revisions, Mapping):
        errors.append(
            "single authoritative chain: manifest evidence revisions are invalid"
        )
        evidence_revisions = {}
    for level in ("L0", "L1", "L2", "L3", "L4"):
        evidence = (levels_payload.get(level) or {}).get(
            "authoritative_chain_evidence"
        )
        if not isinstance(evidence, Mapping):
            errors.append(
                f"single authoritative chain: {level} evidence is missing"
            )
            continue
        evidence_core = {
            key: value for key, value in evidence.items() if key != "revision"
        }
        evidence_revision = str(evidence.get("revision") or "")
        if evidence_revision != _revision(evidence_core):
            errors.append(
                f"single authoritative chain: {level} evidence revision mismatch"
            )
        if evidence_revision != str(evidence_revisions.get(level) or ""):
            errors.append(
                f"single authoritative chain: {level} evidence is not manifest-bound"
            )
    report = bundle.get("analysis_report") or {}
    if not isinstance(report, Mapping):
        return ["single authoritative chain: analysis_report is missing"]
    if str((report.get("rules") or {}).get("analysis_chain") or "") != (
        SINGLE_AUTHORITATIVE_CHAIN
    ):
        errors.append(
            "single authoritative chain: analysis_report marker is missing"
        )
    if report.get("output_scope") != manifest.get("output_scope"):
        errors.append("single authoritative chain: report output scope disagrees with manifest")
    report_entries = [entry for entry in report.get("levels") or [] if isinstance(entry, Mapping)]
    entries = {
        str(entry.get("level") or ""): entry
        for entry in report_entries
    }
    if scoped:
        if report.get("requested_max_level") != len(execution_levels):
            errors.append("MT5 output scope: invalid report projection target")
        actual_levels = tuple(entry.get("level") for entry in report_entries)
        runs = manifest.get("level_runs") or []
        if (
            actual_levels != execution_levels[:len(actual_levels)]
            or tuple(run.get("level") for run in runs) != actual_levels
        ):
            errors.append("MT5 output scope: only actual L0-L2 execution may be recorded")
        for number, (entry, run) in enumerate(zip(report_entries, runs)):
            if (
                entry.get("next_level") != f"L{number + 1}"
                or run.get("next_level") != entry.get("next_level")
                or run.get("input_segment_count") != entry.get("input_segment_count")
                or run.get("output_segment_count") != len(segments_by_level.get(f"L{number + 1}") or [])
            ):
                errors.append(f"MT5 output scope: {entry.get('level')} execution summary mismatch")
        for level in (*execution_levels, terminal, "L4"):
            evidence = (levels_payload.get(level) or {}).get("authoritative_chain_evidence") or {}
            if not isinstance(evidence, Mapping):
                continue  # Missing/invalid evidence was rejected above.
            if (
                evidence.get("entry") != entries.get(level)
                or evidence.get("output_scope") != MT5_L2_OUTPUT_SCOPE
                or evidence.get("requested_max_level") != len(execution_levels)
            ):
                errors.append(f"MT5 output scope: {level} evidence disagrees with report")
            expected_status = (
                "executed" if level in entries else "terminal_output" if level == terminal
                else "not_executed_no_input"
            )
            for lane in ("formal", "watch"):
                context = ((coordinate_context.get(lane) or {}).get("levels") or {}).get(level) or {}
                if context.get("execution_status") != expected_status:
                    errors.append(f"MT5 output scope: {lane} {level} execution status mismatch")

    l0_map: dict[int, int] = {}
    expected_l0: list[dict[str, Any]] = []
    for raw in watch_segments_by_level.get("L0") or []:
        if raw.get("is_sure") is False:
            continue
        original_idx = int(raw.get("idx", -1))
        position = len(expected_l0) + 1
        row = _single_chain_compact_segment(raw)
        row["idx"] = position
        row["name"] = f"seg{position}"
        expected_l0.append(row)
        l0_map[original_idx] = position
    if expected_l0 != list(segments_by_level.get("L0") or []):
        errors.append(
            "single authoritative chain: formal L0 is not the deterministic "
            "projection of WATCH L0"
        )
    formal_maps: dict[str, dict[int, int]] = {"L0": l0_map}

    for level_number, level in enumerate(execution_levels):
        next_level = f"L{level_number + 1}"
        entry = entries.get(level)
        if not isinstance(entry, Mapping):
            if segments_by_level.get(level):
                errors.append(
                    f"single authoritative chain: report entry {level} is missing"
                )
            break
        payload = entry.get("payload") or {}
        if not isinstance(payload, Mapping):
            errors.append(
                f"single authoritative chain: report payload {level} is invalid"
            )
            continue
        source_map = formal_maps.get(level)
        if source_map is None:
            errors.append(
                f"single authoritative chain: formal source map {level} is missing"
            )
            continue
        expected_formal_units, unit_errors = _single_chain_compact_units(
            payload,
            level=level,
            source_index_map=source_map,
        )
        errors.extend(unit_errors)
        actual_formal_units = _coordinate_units(
            coordinate_context, "formal", level
        )
        if expected_formal_units != actual_formal_units:
            errors.append(
                f"single authoritative chain: formal {level} final_units "
                "disagree with the authoritative report"
            )
        expected_watch_units, watch_unit_errors = _single_chain_compact_units(
            payload,
            level=level,
        )
        errors.extend(watch_unit_errors)
        if expected_watch_units != _coordinate_units(
            coordinate_context, "watch", level
        ):
            errors.append(
                f"single authoritative chain: WATCH {level} final_units "
                "disagree with the authoritative report"
            )

        expected_watch = [
            _single_chain_compact_segment(row)
            for row in entry.get("next_segments") or []
            if isinstance(row, Mapping)
        ]
        if expected_watch != list(watch_segments_by_level.get(next_level) or []):
            errors.append(
                f"single authoritative chain: WATCH {next_level} is not the "
                f"{level} report frontier"
            )
        if "formal_next_segments" not in entry:
            errors.append(
                f"single authoritative chain: {level} formal_next_segments is missing"
            )
            continue
        expected_formal: list[dict[str, Any]] = []
        next_map: dict[int, int] = {}
        for position, raw in enumerate(
            [
                row for row in entry.get("formal_next_segments") or []
                if isinstance(row, Mapping)
            ],
            start=1,
        ):
            try:
                original_idx = int(raw.get("idx"))
                sources = [
                    int(value)
                    for value in raw.get("source_level_local_indices") or []
                ]
            except (TypeError, ValueError):
                errors.append(
                    f"single authoritative chain: invalid {next_level} output identity"
                )
                continue
            if any(value not in source_map for value in sources):
                errors.append(
                    f"single authoritative chain: {next_level} completed walk "
                    "loses a formal source"
                )
                continue
            mapped_sources = [source_map[value] for value in sources]
            row = _single_chain_compact_segment(raw)
            row["idx"] = position
            row["name"] = f"seg{position}"
            row["source_level_local_indices"] = mapped_sources
            row["segment_count"] = len(mapped_sources)
            expected_formal.append(row)
            next_map[original_idx] = position
        if expected_formal != list(segments_by_level.get(next_level) or []):
            errors.append(
                f"single authoritative chain: formal {next_level} is not the "
                f"deterministic {level} report projection"
            )
        formal_maps[next_level] = next_map

    terminal_formal = _coordinate_units(coordinate_context, "formal", terminal)
    terminal_watch = _coordinate_units(coordinate_context, "watch", terminal)
    if terminal_formal or terminal_watch:
        errors.append(
            f"single authoritative chain: terminal {terminal} cannot contain execution units"
        )
    return errors


def _expected_mt5_segment(row: Mapping[str, Any], position: int) -> dict[str, Any]:
    return {
        "name": f"seg{position}",
        "t1": str(row.get("t1") or "").strip().replace("-", "."),
        "p1": round(float(row.get("p1", 0.0)), 8),
        "t2": str(row.get("t2") or "").strip().replace("-", "."),
        "p2": round(float(row.get("p2", 0.0)), 8),
        "is_sure": bool(row.get("is_sure", True)),
    }


def _expected_pending_preview(
    parent_level: str,
    segments: Mapping[str, list[Mapping[str, Any]]],
    watch: Mapping[str, list[Mapping[str, Any]]],
    coordinate: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Independently bind the preview to a live cut and actual root endpoint extreme."""
    if parent_level == "L0":
        rows = list(watch.get("L0") or [])
        formal = list(segments.get("L0") or [])
        if not formal or not rows or rows[-1].get("is_sure") is not False:
            return []
        suffix_start = len(rows) - 1
        while suffix_start > 0 and rows[suffix_start - 1].get("is_sure") is False:
            suffix_start -= 1
        if suffix_start == 0 or rows[suffix_start - 1].get("is_sure") is not True:
            return []
        def normalize_time(value: Any) -> str:
            return str(value or "").strip().replace("T", " ").replace("-", ".")
        anchor = formal[-1]
        previous = rows[suffix_start - 1]
        if (
            normalize_time(anchor.get("t2")) != normalize_time(previous.get("t2"))
            or abs(float(anchor["p2"]) - float(previous["p2"])) > 1e-8
        ):
            return []
        preview = []
        for row in rows[suffix_start:]:
            start_time = normalize_time(row.get("t1"))
            end_time = normalize_time(row.get("t2"))
            start_price = round(float(row["p1"]), 8)
            end_price = round(float(row["p2"]), 8)
            if (
                normalize_time(previous.get("t2")) != start_time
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
                "t1": start_time, "p1": start_price,
                "t2": end_time, "p2": end_price,
                "color": "red", "is_sure": False, "display_only": True,
                "line_style": "dash",
                "direction": "up" if end_price > start_price else "down",
                "source_level": "L0", "source_lane": "watch",
                "source_start_segment_idx": source_idx,
                "endpoint_basis": "canonical_root_l0_unconfirmed_suffix",
            })
            previous = row
        return preview
    source_level = f"L{int(parent_level[1:]) - 1}"
    def normalize_time(value: Any) -> str:
        return str(value or "").replace("T", " ").replace("-", ".")
    for lane, lane_rows in (("formal", segments), ("watch", watch)):
        pending = [
            unit for unit in _coordinate_units(coordinate, lane, source_level)
            if unit.get("unit_type") == "boundary_pending"
            and unit.get("boundary_pending_side") in {"suffix", "both"}
        ]
        if len(pending) != 1:
            continue
        unit = pending[0]
        ids = list(unit.get("segment_indices") or [])
        first = next((row for row in lane_rows[source_level] if ids and int(row["idx"]) == int(ids[0])), None)
        if first is None:
            continue
        start = (normalize_time(first.get("t1")), float(first["p1"]))
        source_end_price = float(first["p2"])
        if source_end_price == start[1]:
            continue
        direction = "up" if source_end_price > start[1] else "down"
        if segments[parent_level]:
            last = segments[parent_level][-1]
            if normalize_time(last.get("t2")) != start[0] or abs(float(last["p2"]) - start[1]) > 1e-8:
                continue
            parent_start_price = float(last["p1"])
            if (direction == "up" and parent_start_price <= start[1]) or (direction == "down" and parent_start_price >= start[1]):
                continue
        root_ids = first.get("source_root_l0_segment_indices") or []
        if not root_ids:
            continue
        points = [start] + [
            (normalize_time(row.get(f"t{point}")), float(row[f"p{point}"]))
            for row in watch["L0"]
            if int((row.get("source_root_l0_segment_indices") or [row["idx"]])[-1]) >= int(root_ids[0])
            for point in (1, 2) if normalize_time(row.get(f"t{point}")) >= start[0]
        ]
        extreme = (max if direction == "up" else min)(price for _, price in points)
        end = next(point for point in points if point[1] == extreme)
        if end[0] <= start[0] or end[1] == start[1]:
            return []
        colors = {"L1": "blue", "L2": "green", "L3": "orange", "L4": "purple"}
        preview = [{
            "name": f"pending_{parent_level}",
            "t1": start[0], "p1": round(start[1], 8),
            "t2": end[0], "p2": round(end[1], 8),
            "color": colors[parent_level], "is_sure": False, "display_only": True,
            "line_style": "dash", "direction": direction,
            "source_level": source_level, "source_lane": lane,
            "source_final_unit_id": unit.get("final_unit_id"),
            "source_start_segment_idx": int(ids[0]),
            "endpoint_basis": "current_root_l0_endpoints",
        }]
        counter_points = [
            point for point in points
            if point[0] > end[0]
            and ((direction == "up" and point[1] < end[1])
                 or (direction == "down" and point[1] > end[1]))
        ]
        if counter_points:
            counter_price = (min if direction == "up" else max)(price for _, price in counter_points)
            counter_end = next(point for point in counter_points if point[1] == counter_price)
        else:
            counter_end = end
            counter_price = end[1]
        observation_break = bool(
            counter_end[0] > end[0]
            and (
                counter_price < start[1]
                if direction == "up" else counter_price > start[1]
            )
        )
        hold = unit.get("endpoint_hold_evidence")
        preview[0].update({
            "waiting_for_new_structure": True,
            "waiting_point_count": sum(time > end[0] for time, _price in points),
            "waiting_price_range": [
                round(min((price for _time, price in points), default=start[1]), 8),
                round(max((price for _time, price in points), default=start[1]), 8),
            ],
            "observation_break_origin_side": observation_break,
            "endpoint_hold_evidence_present": isinstance(hold, Mapping),
            "confirmed_source_extreme": (
                dict(hold.get("own_source_extreme") or {})
                if isinstance(hold, Mapping) else None
            ),
        })
        if observation_break:
            preview.append({
                **preview[0],
                "name": f"pending_{parent_level}_countermove",
                "t1": end[0], "p1": round(end[1], 8),
                "t2": counter_end[0], "p2": round(counter_end[1], 8),
                "direction": "down" if direction == "up" else "up",
                "preview_role": "countermove_breaks_pending_origin_observation_only",
                "anchor_preview_name": preview[0]["name"],
                "endpoint_basis": "root_counter_extreme_after_pending_extreme",
                "observation_break_origin_side": True,
            })
        return preview
    return []


def _malformed_container_errors(bundle: Any) -> list[str]:
    """Reject damaged JSON container shapes before the detailed validator runs."""

    if not isinstance(bundle, Mapping):
        return ["bundle must be an object"]

    errors: list[str] = []
    expected_levels = ("L0", "L1", "L2", "L3", "L4")

    def require_mapping(parent: Mapping[str, Any], key: str, path: str) -> Mapping[str, Any] | None:
        if key not in parent:
            return None
        value = parent.get(key)
        if not isinstance(value, Mapping):
            errors.append(f"{path} must be an object")
            return None
        return value

    def require_mapping_rows(value: Any, path: str) -> None:
        if not isinstance(value, list):
            errors.append(f"{path} must be an array")
        elif any(not isinstance(row, Mapping) for row in value):
            errors.append(f"{path} entries must be objects")

    levels = require_mapping(bundle, "levels", "levels")
    if levels is not None:
        for level in expected_levels:
            payload = require_mapping(levels, level, f"levels.{level}")
            if payload is not None and "segments" in payload:
                require_mapping_rows(payload.get("segments"), f"levels.{level}.segments")

    for field in ("watch_segments_by_level", "centers_by_level", "watch_centers_by_level"):
        rows_by_level = require_mapping(bundle, field, field)
        if rows_by_level is not None:
            for level in expected_levels:
                if level in rows_by_level:
                    require_mapping_rows(rows_by_level.get(level), f"{field}.{level}")

    manifest = require_mapping(bundle, "manifest", "manifest")
    if manifest is not None:
        coordinate = require_mapping(manifest, "coordinate_context", "manifest.coordinate_context")
        if coordinate is not None:
            for lane in ("formal", "watch"):
                lane_payload = require_mapping(
                    coordinate, lane, f"manifest.coordinate_context.{lane}"
                )
                if lane_payload is None:
                    continue
                context_levels = require_mapping(
                    lane_payload,
                    "levels",
                    f"manifest.coordinate_context.{lane}.levels",
                )
                if context_levels is None:
                    continue
                for level in expected_levels:
                    context_level = require_mapping(
                        context_levels,
                        level,
                        f"manifest.coordinate_context.{lane}.levels.{level}",
                    )
                    if context_level is not None and "final_units" in context_level:
                        require_mapping_rows(
                            context_level.get("final_units"),
                            f"manifest.coordinate_context.{lane}.levels.{level}.final_units",
                        )
        if "level_runs" in manifest:
            require_mapping_rows(manifest.get("level_runs"), "manifest.level_runs")
        for field in (
            "center_lifecycle_counts",
            "center_level_revisions",
            "watch_center_level_revisions",
            "watch_center_counts",
            "center_scope_rules",
            "center_scope_status",
            "live_center_scope_rules",
            "live_center_scope_status",
            "quality_gate",
        ):
            require_mapping(manifest, field, f"manifest.{field}")

    for field, rows_key in (
        ("mt5_segments_by_level", "segments"),
        ("mt5_centers_by_level", "centers"),
    ):
        payloads = require_mapping(bundle, field, field)
        if payloads is not None:
            for level in expected_levels:
                payload = require_mapping(payloads, level, f"{field}.{level}")
                if payload is not None and rows_key in payload:
                    require_mapping_rows(payload.get(rows_key), f"{field}.{level}.{rows_key}")
                if payload is not None and "preview_segments" in payload:
                    require_mapping_rows(payload.get("preview_segments"), f"{field}.{level}.preview_segments")

    combined = require_mapping(bundle, "mt5_combined_display", "mt5_combined_display")
    if combined is not None:
        for field in ("limits", "counts", "segments", "preview_segments", "centers", "watch_centers"):
            require_mapping(combined, field, f"mt5_combined_display.{field}")

    generation = require_mapping(bundle, "mt5_generation", "mt5_generation")
    if generation is not None:
        for field in ("segment_level_revisions", "center_level_revisions"):
            require_mapping(generation, field, f"mt5_generation.{field}")
    return errors


def _contract_validation_result(
    bundle: Any, errors: list[str], warnings: list[str]
) -> dict[str, Any]:
    return {
        "schema_version": "same_level_sidepath_contract_validation_v1",
        "passed": not errors,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "bundle_revision": canonical_revision(bundle),
    }


def _v65_fixed_core_member_sequence_valid(
    center: Mapping[str, Any],
    members: Sequence[Mapping[str, Any]],
    level_payload: Mapping[str, Any],
    report_payload: Mapping[str, Any],
) -> bool:
    """Rebuild the V65 exception to per-row fixed-core overlap, read-only.

    Only the persisted, manifest-bound authoritative rule profile can grant
    this exception.  The caller still validates that evidence and the real
    parent scope/direction.  A pair is judged against the member envelope
    frozen *before* it; rejected or incomplete pairs cannot be skipped.
    """
    evidence = level_payload.get("authoritative_chain_evidence") or {}
    if not isinstance(evidence, Mapping):
        return False
    entry = evidence.get("entry") or {}
    if not isinstance(entry, Mapping):
        return False
    payload = entry.get("payload") or {}
    if not isinstance(payload, Mapping):
        return False
    rules = payload.get("rules") or {}
    if not isinstance(rules, Mapping):
        return False
    rule_version = payload.get("rule_version")
    if not isinstance(rule_version, str) or not isinstance(report_payload, Mapping):
        return False
    report_rules = report_payload.get("rules") or {}
    if not isinstance(report_rules, Mapping):
        return False
    if (
        evidence.get("analysis_chain") != SINGLE_AUTHORITATIVE_CHAIN
        or rule_version not in {
            "ver9_legal_whole_priority_v65_failed_breakout_member_continuity",
            "ver9_legal_whole_priority_v66_completeness_and_nine_member_upgrade",
            "ver9_legal_whole_priority_v67_independent_short_reverse_completion",
            "ver9_legal_whole_priority_v68_confirmed_reverse_bsp_boundary",
            "ver9_legal_whole_priority_v69_single_center_directional_endpoint",
            "ver9_legal_whole_priority_v70_earlier_extreme_boundary",
            "ver9_v71_r4f_guarded_chronological",
        }
        or rules.get("engine") != rule_version
        or rules.get("endpoint_policy") != "legacy_compatible"
        or report_payload.get("rule_version") != rule_version
        or report_rules.get("engine") != rule_version
        or report_rules.get("endpoint_policy") != "legacy_compatible"
    ):
        return False
    # This exception cannot legitimize an un-upgraded nine-member center.
    # Ordinary all-overlap centers continue through the historical check.
    if len(members) not in {5, 7}:
        return False
    try:
        indices = [int(row["idx"]) for row in members]
        core_indices = [int(value) for value in center.get("core_segment_indices") or []]
        direction = str(center.get("parent_direction") or "").lower()
        if (
            direction not in {"up", "down"}
            or indices != list(range(indices[0], indices[-1] + 1))
            or core_indices != indices[:3]
            or any(row.get("is_sure") is not True for row in members)
            or any(not bridge_source_fields_were_explicit(row) for row in members)
        ):
            return False
        lows = [float(row["low"]) for row in members]
        highs = [float(row["high"]) for row in members]
        zd, zg = float(center["zd"]), float(center["zg"])
        if (
            not all(math.isfinite(value) for value in [zd, zg, *lows, *highs])
            or any(low > high for low, high in zip(lows, highs))
            or zd != max(lows[:3])
            or zg != min(highs[:3])
            or zd > zg
        ):
            return False
        member_dd, member_gg = min(lows[:3]), max(highs[:3])
        for position in range(3, len(members), 2):
            pair = fixed_core_pair_facts(
                members[position], members[position + 1],
                zd=zd, zg=zg,
                member_dd=member_dd, member_gg=member_gg,
                walk_direction=direction, allow_failed_breakout_return=True,
            )
            if not pair["accepted"]:
                return False
            member_dd = float(pair["post_pair_member_dd"])
            member_gg = float(pair["post_pair_member_gg"])
        return bool(
            float(center["dd"]) == member_dd
            and float(center["gg"]) == member_gg
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def validate_l0_to_l4_sidepath_bundle(bundle: Mapping[str, Any]) -> dict[str, Any]:
    errors = _malformed_container_errors(bundle)
    warnings: list[str] = []
    if errors:
        return _contract_validation_result(bundle, errors, warnings)
    levels = bundle.get("levels") or {}
    expected_levels = ("L0", "L1", "L2", "L3", "L4")
    if str(bundle.get("schema_version")) != "same_level_l0_to_l4_sidepath_bundle_v1":
        errors.append("invalid bundle schema_version")
    if set(levels) != set(expected_levels):
        errors.append("levels must contain exactly L0..L4")
    segments_by_level = {
        level: list((levels.get(level) or {}).get("segments") or [])
        for level in expected_levels
    }
    raw_watch_segments = bundle.get("watch_segments_by_level") or {}
    if set(raw_watch_segments) != set(expected_levels):
        errors.append("watch_segments_by_level must contain exactly L0..L4")
    watch_segments_by_level = {
        level: list(raw_watch_segments.get(level) or [])
        for level in expected_levels
    }
    manifest = bundle.get("manifest") or {}
    output_scope = manifest.get("output_scope")
    mt5_l2_scope = output_scope == MT5_L2_OUTPUT_SCOPE
    if output_scope is not None and not mt5_l2_scope:
        errors.append("manifest: invalid output_scope")
    mt5_segment_levels = MT5_L2_SEGMENT_LEVELS if mt5_l2_scope else expected_levels
    mt5_center_levels = MT5_L2_CENTER_LEVELS if mt5_l2_scope else expected_levels
    terminal = "L3" if mt5_l2_scope else "L4"
    coordinate_context = manifest.get("coordinate_context") or {}
    coordinate_core = {
        key: value for key, value in coordinate_context.items() if key != "revision"
    }
    if coordinate_context.get("schema_version") != "same_level_coordinate_context_v1":
        errors.append("coordinate_context: invalid schema")
    if str(coordinate_context.get("revision") or "") != _revision(coordinate_core):
        errors.append("coordinate_context: revision mismatch")
    for lane, lane_rows in (("formal", segments_by_level), ("watch", watch_segments_by_level)):
        lane_payload = coordinate_context.get(lane) or {}
        context_levels = lane_payload.get("levels") or {}
        if set(context_levels) != set(expected_levels):
            errors.append(f"coordinate_context {lane}: levels must contain exactly L0..L4")
        for level in expected_levels:
            context_level = context_levels.get(level) or {}
            rows = lane_rows[level]
            if int(context_level.get("segment_count") or 0) != len(rows):
                errors.append(f"coordinate_context {lane} {level}: segment_count mismatch")
            if str(context_level.get("segment_revision") or "") != _revision(rows):
                errors.append(f"coordinate_context {lane} {level}: segment revision mismatch")
            if str(context_level.get("source_identity_revision") or "") != _coordinate_source_identity_revision(rows):
                errors.append(f"coordinate_context {lane} {level}: source identity mismatch")
            units = context_level.get("final_units") or []
            if not isinstance(units, list) or any(not isinstance(unit, Mapping) for unit in units):
                errors.append(f"coordinate_context {lane} {level}: invalid final_units")
                units = []
            execution_status = str(context_level.get("execution_status") or "")
            allowed_statuses = {
                "executed", "terminal_output", "not_executed_no_input"
            }
            if execution_status not in allowed_statuses:
                errors.append(
                    f"coordinate_context {lane} {level}: unavailable execution evidence"
                )
            if execution_status == "terminal_output" and level != terminal:
                errors.append(
                    f"coordinate_context {lane} {level}: terminal_output is only valid for {terminal}"
                )
            if execution_status == "not_executed_no_input" and rows:
                errors.append(
                    f"coordinate_context {lane} {level}: nonempty unexecuted level"
                )
            flattened_unit_indices: list[int] = []
            for unit_pos, unit in enumerate(units):
                try:
                    unit_indices = [
                        int(value) for value in unit.get("segment_indices") or []
                    ]
                except (TypeError, ValueError):
                    unit_indices = []
                if not _strict_contiguous(unit_indices):
                    errors.append(
                        f"coordinate_context {lane} {level} unit {unit_pos}: "
                        "segment indices must be nonempty and contiguous"
                    )
                flattened_unit_indices.extend(unit_indices)
                unit_type = str(unit.get("unit_type") or "")
                expected_confirmation = (
                    "confirmed" if unit_type == "walk" else "pending"
                    if unit_type == "boundary_pending" else "non_formal"
                )
                if str(unit.get("confirmation_status") or "") != expected_confirmation:
                    errors.append(
                        f"coordinate_context {lane} {level} unit {unit_pos}: "
                        "confirmation_status mismatch"
                    )
                if unit_type == "walk" and unit.get("is_sure") is False:
                    errors.append(
                        f"coordinate_context {lane} {level} unit {unit_pos}: "
                        "walk cannot be explicitly unconfirmed"
                    )
            expected_indices = [int(row.get("idx", -1)) for row in rows]
            classified_indices = [
                int(value)
                for value in context_level.get("classified_segment_indices") or []
            ]
            unclassified_indices = [
                int(value)
                for value in context_level.get("unclassified_segment_indices") or []
            ]
            if classified_indices != flattened_unit_indices:
                errors.append(
                    f"coordinate_context {lane} {level}: classified scope "
                    "disagrees with final_units"
                )
            combined_indices = classified_indices + unclassified_indices
            if (
                len(combined_indices) != len(set(combined_indices))
                or sorted(combined_indices) != expected_indices
            ):
                errors.append(
                    f"coordinate_context {lane} {level}: classified and "
                    "unclassified scopes do not cover lane exactly once"
                )
            rows_by_idx = {int(row.get("idx", -1)): row for row in rows}
            classified_rows = [
                rows_by_idx[idx] for idx in classified_indices if idx in rows_by_idx
            ]
            if str(context_level.get("classified_segment_revision") or "") != _revision(classified_rows):
                errors.append(
                    f"coordinate_context {lane} {level}: classified segment revision mismatch"
                )
            if str(context_level.get("classified_source_identity_revision") or "") != _coordinate_source_identity_revision(classified_rows):
                errors.append(
                    f"coordinate_context {lane} {level}: classified source identity mismatch"
                )
            unclassified_rows = [
                rows_by_idx[idx] for idx in unclassified_indices if idx in rows_by_idx
            ]
            if str(context_level.get("unclassified_segment_revision") or "") != _revision(unclassified_rows):
                errors.append(
                    f"coordinate_context {lane} {level}: unclassified segment revision mismatch"
                )
            if str(context_level.get("unclassified_source_identity_revision") or "") != _coordinate_source_identity_revision(unclassified_rows):
                errors.append(
                    f"coordinate_context {lane} {level}: unclassified source identity mismatch"
                )
            if execution_status == "executed":
                if rows and not units:
                    errors.append(
                        f"coordinate_context {lane} {level}: nonempty executed "
                        "scope lacks final_units"
                    )
                if lane == "formal" and unclassified_indices:
                    errors.append(
                        f"coordinate_context formal {level}: executed formal "
                        "scope cannot have unclassified segments"
                    )
                if lane == "watch" and unclassified_rows and any(
                    _explicit_sure(row) is not False for row in unclassified_rows
                ):
                    errors.append(
                        f"coordinate_context watch {level}: unclassified "
                        "suffix must be explicitly unconfirmed"
                    )
            elif units or classified_indices:
                errors.append(
                    f"coordinate_context {lane} {level}: unexecuted level has classified evidence"
                )
    segment_maps = {
        level: {int(row.get("idx", -1)): row for row in rows}
        for level, rows in segments_by_level.items()
    }
    watch_segment_maps = {
        level: {int(row.get("idx", -1)): row for row in rows}
        for level, rows in watch_segments_by_level.items()
    }
    previous_root_sets: dict[str, set[int]] = {}
    for level in expected_levels:
        payload = levels.get(level) or {}
        segments = segments_by_level[level]
        if str(payload.get("schema_version")) != "same_level_sidepath_segments_v1":
            errors.append(f"{level}: invalid segment schema_version")
        if int(payload.get("segment_count") or 0) != len(segments):
            errors.append(f"{level}: segment_count mismatch")
        if str(payload.get("revision") or "") != _structural_revision(segments):
            errors.append(f"{level}: revision mismatch")
        indices = [int(row.get("idx", -1)) for row in segments]
        if indices != list(range(1, len(segments) + 1)):
            errors.append(f"{level}: non-contiguous local indices")
        directions = [str(row.get("direction") or row.get("dir") or "").lower() for row in segments]
        if any(value not in {"up", "down"} for value in directions):
            errors.append(f"{level}: missing or invalid direction")
        if any(left == right for left, right in zip(directions, directions[1:])):
            errors.append(f"{level}: same-direction adjacent segments")
        roots: set[int] = set()
        previous_root_end: int | None = None
        for pos, row in enumerate(segments):
            prices = {field: row.get(field) for field in ("p1", "p2", "high", "low")}
            if any(not _finite(value) for value in prices.values()):
                errors.append(f"{level} segment {pos}: non-finite or missing price")
            else:
                p1, p2 = float(prices["p1"]), float(prices["p2"])
                high, low = float(prices["high"]), float(prices["low"])
                if high + 1e-10 < max(p1, p2) or low - 1e-10 > min(p1, p2) or low > high + 1e-10:
                    errors.append(f"{level} segment {pos}: invalid price bounds")
                geometric_direction = "up" if p2 > p1 else ("down" if p2 < p1 else "")
                if geometric_direction and directions[pos] != geometric_direction:
                    errors.append(f"{level} segment {pos}: direction disagrees with endpoints")
            t1, t2 = str(row.get("t1") or ""), str(row.get("t2") or "")
            if not t1 or not t2 or t1 > t2:
                errors.append(f"{level} segment {pos}: invalid time range")
            local_indices = [int(value) for value in row.get("source_level_local_indices") or []]
            root_indices = [int(value) for value in row.get("source_root_l0_segment_indices") or []]
            if not _strict_contiguous(local_indices):
                errors.append(f"{level} segment {pos}: source-level indices are not contiguous")
            if not _strict_contiguous(root_indices):
                errors.append(f"{level} segment {pos}: root-L0 indices are not contiguous")
            if previous_root_end is not None and root_indices and root_indices[0] <= previous_root_end:
                errors.append(f"{level} segment {pos}: root-L0 provenance overlaps or runs backward")
            if root_indices:
                previous_root_end = root_indices[-1]
                roots.update(root_indices)
            if level != "L0":
                child_level = f"L{int(level[1:]) - 1}"
                if str(row.get("source_level") or "").upper() != child_level:
                    errors.append(f"{level} segment {pos}: source_level must equal {child_level}")
                if row.get("is_sure") is not True or str(row.get("unit_type") or "").lower() == "boundary_pending":
                    errors.append(f"{level} segment {pos}: recursive segment is not explicitly confirmed")
                if int(row.get("segment_count") or 0) != len(local_indices):
                    errors.append(f"{level} segment {pos}: source segment_count mismatch")
                if len(local_indices) % 2 == 0:
                    errors.append(f"{level} segment {pos}: even source segment count")
                if len(local_indices) == 1:
                    allowed_layers = {
                        "fallback_structural_a_b_split",
                        "fallback_endpoint_singleton_repartition",
                    }
                    if not bool(row.get("single_segment_turn")):
                        errors.append(f"{level} segment {pos}: unmarked single-segment turn")
                    if str(row.get("source_layer") or "") not in allowed_layers:
                        errors.append(f"{level} segment {pos}: invalid single-segment turn source")
                    if pos == 0 or pos == len(segments) - 1:
                        errors.append(f"{level} segment {pos}: single-segment turn at sequence edge")
                    elif directions[pos - 1] != directions[pos + 1] or directions[pos] == directions[pos - 1]:
                        errors.append(f"{level} segment {pos}: invalid single-segment turn direction context")
                children = [segment_maps[child_level].get(idx) for idx in local_indices]
                if any(child is None for child in children):
                    errors.append(f"{level} segment {pos}: declared child segment is missing")
                else:
                    child_root_groups = [
                        [int(value) for value in child.get("source_root_l0_segment_indices") or []]
                        for child in children
                        if child is not None
                    ]
                    ordered = all(
                        left and right and max(left) < min(right)
                        for left, right in zip(child_root_groups, child_root_groups[1:])
                    )
                    child_root_union = [root for group in child_root_groups for root in group]
                    if not ordered or child_root_union != root_indices:
                        errors.append(f"{level} segment {pos}: child root union disagrees with parent roots")
            else:
                if len(local_indices) != 1 or len(root_indices) != 1 or local_indices != root_indices:
                    errors.append(f"L0 segment {pos}: root atom must map to exactly one original L0 index")
                if row.get("is_sure") is not True:
                    errors.append(
                        f"L0 segment {pos}: formal root atom must be explicitly confirmed"
                    )
        previous_root_sets[level] = roots
        if level != "L0" and roots and not roots.issubset(previous_root_sets["L0"]):
            errors.append(f"{level}: root-L0 provenance escapes input range")

    flattened_l0_roots = [
        int(root)
        for row in segments_by_level["L0"]
        for root in row.get("source_root_l0_segment_indices") or []
    ]
    if flattened_l0_roots and flattened_l0_roots != list(range(flattened_l0_roots[0], flattened_l0_roots[-1] + 1)):
        errors.append("L0: root provenance is not globally dense")

    centers_by_level = bundle.get("centers_by_level") or {}
    watch_centers_by_level = bundle.get("watch_centers_by_level") or {}
    if set(centers_by_level) != set(expected_levels):
        errors.append("centers_by_level must contain exactly L0..L4")
    if set(watch_centers_by_level) != set(expected_levels):
        errors.append("watch_centers_by_level must contain exactly L0..L4")
    for level in expected_levels:
        for pos, center in enumerate(watch_centers_by_level.get(level) or []):
            if not bool(center.get("watch_only")):
                errors.append(f"{level} watch center {pos}: watch_only must be true")
            if center.get("is_sure") is not False:
                errors.append(f"{level} watch center {pos}: is_sure must be false")
            coordinate_lane = str(center.get("coordinate_lane") or "")
            if coordinate_lane not in {"formal", "watch"}:
                errors.append(f"{level} watch center {pos}: invalid coordinate_lane")
                continue
            coordinate_rows = (
                segments_by_level[level]
                if coordinate_lane == "formal"
                else watch_segments_by_level[level]
            )
            coordinate_map = {
                int(row.get("idx", -1)): row for row in coordinate_rows
                if row.get("idx") is not None
            }
            member_indices = [
                int(value) for value in center.get("segment_indices") or []
            ]
            if any(value not in coordinate_map for value in member_indices):
                errors.append(
                    f"{level} watch center {pos}: member escapes {coordinate_lane} lane"
                )
                continue
            member_roots = {
                int(root)
                for value in member_indices
                for root in (
                    coordinate_map[value].get("source_root_l0_segment_indices") or []
                )
            }
            parent_roots = {
                int(root)
                for root in center.get("parent_source_root_l0_segment_indices") or []
            }
            if parent_roots and not member_roots.issubset(parent_roots):
                errors.append(
                    f"{level} watch center {pos}: member roots escape declared parent"
                )
            scope_rule = str(center.get("scope_rule") or "")
            parent_level = f"L{int(level[1:]) + 1}" if level != "L4" else ""
            expected_parent: Mapping[str, Any] | None = None
            expected_parent_idx = -1
            expected_scope: set[int] = set()
            expected_direction = ""
            expected_name = ""
            expected_roots: list[int] = []
            if (
                coordinate_lane == "formal"
                and scope_rule == "rescan_from_scratch_inside_one_final_parent_segment"
                and parent_level
            ):
                expected_parent_idx = int(center.get("parent_segment_idx") or -1)
                expected_parent = next(
                    (
                        row for row in segments_by_level[parent_level]
                        if int(row.get("idx", -1)) == expected_parent_idx
                    ),
                    None,
                )
                if expected_parent is not None:
                    expected_scope = {
                        int(value) for value in
                        expected_parent.get("source_level_local_indices") or []
                    }
                    expected_direction = str(
                        expected_parent.get("direction")
                        or expected_parent.get("dir")
                        or ""
                    ).lower()
                    expected_name = str(expected_parent.get("name") or "")
                    expected_roots = [
                        int(root) for root in
                        expected_parent.get("source_root_l0_segment_indices") or []
                    ]
            elif (
                coordinate_lane == "watch"
                and scope_rule
                == "rescan_from_scratch_inside_one_official_boundary_pending_parent"
                and parent_level
            ):
                watch_map = {
                    int(row.get("idx", -1)): row
                    for row in watch_segments_by_level[level]
                }
                pending_candidates: list[tuple[Mapping[str, Any], list[int]]] = []
                for unit in _coordinate_units(coordinate_context, "watch", level):
                    if (
                        str(unit.get("unit_type") or "") != "boundary_pending"
                        or str(unit.get("boundary_pending_side") or "")
                        not in {"suffix", "both"}
                    ):
                        continue
                    scope = [int(value) for value in unit.get("segment_indices") or []]
                    false_positions = [
                        offset for offset, value in enumerate(scope)
                        if _explicit_sure(watch_map.get(value)) is False
                    ]
                    if false_positions:
                        first_false = false_positions[0]
                        if first_false > 0:
                            scope = scope[:first_false]
                        elif len(scope) > 1:
                            scope = [scope[0]]
                    if member_indices and set(member_indices).issubset(scope):
                        pending_candidates.append((unit, scope))
                if len(pending_candidates) == 1:
                    expected_parent, scope = pending_candidates[0]
                    expected_parent_idx = max(
                        (int(row.get("idx", -1)) for row in segments_by_level[parent_level]),
                        default=0,
                    ) + 1
                    expected_scope = set(scope)
                    expected_direction = str(
                        expected_parent.get("direction") or ""
                    ).lower()
                    expected_name = f"{parent_level}.{expected_parent_idx - 1}"
                    expected_roots = [
                        int(root) for value in scope
                        for root in (
                            watch_map.get(value, {}).get(
                                "source_root_l0_segment_indices"
                            ) or []
                        )
                    ]
            if scope_rule in {
                "rescan_from_scratch_inside_one_final_parent_segment",
                "rescan_from_scratch_inside_one_official_boundary_pending_parent",
            }:
                if expected_parent is None:
                    errors.append(
                        f"{level} watch center {pos}: no unique actual parent scope"
                    )
                    continue
                if not set(member_indices).issubset(expected_scope):
                    errors.append(
                        f"{level} watch center {pos}: members escape actual parent scope"
                    )
                expected_fields = {
                    "parent_level": parent_level,
                    "parent_segment_idx": expected_parent_idx,
                    "parent_trend_id": expected_parent_idx,
                    "parent_segment_name": expected_name,
                    "parent_direction": expected_direction,
                    "parent_source_level_local_indices": sorted(expected_scope),
                    "parent_source_root_l0_segment_indices": expected_roots,
                }
                if scope_rule == (
                    "rescan_from_scratch_inside_one_official_"
                    "boundary_pending_parent"
                ):
                    expected_fields.update(
                        {
                            "parent_pending": True,
                            "parent_pending_unit_id": expected_parent.get(
                                "final_unit_id"
                            ),
                            "parent_pending_side": str(
                                expected_parent.get("boundary_pending_side") or ""
                            ),
                            "parent_source_level_local_indices": sorted(
                                expected_scope
                            ),
                        }
                    )
                for field, expected_value in expected_fields.items():
                    actual_value = center.get(field)
                    if field == "parent_direction":
                        actual_value = str(actual_value or "").lower()
                    elif field in {"parent_segment_idx", "parent_trend_id"}:
                        actual_value = int(actual_value or -1)
                    elif field in {
                        "parent_source_root_l0_segment_indices",
                        "parent_source_level_local_indices",
                    }:
                        actual_value = [int(root) for root in actual_value or []]
                    elif field == "parent_pending":
                        actual_value = bool(actual_value)
                    elif field == "parent_pending_unit_id":
                        actual_value = actual_value
                    else:
                        actual_value = str(actual_value or "")
                    if actual_value != expected_value:
                        errors.append(
                            f"{level} watch center {pos}: {field} disagrees "
                            "with actual parent scope"
                        )
    center_rule_report = bundle.get("analysis_report") or {}
    center_rule_entries = (
        center_rule_report.get("levels") or []
        if isinstance(center_rule_report, Mapping) else []
    )
    center_rule_payloads: dict[str, Mapping[str, Any]] = {}
    for level in expected_levels:
        matches = [
            entry for entry in center_rule_entries
            if isinstance(entry, Mapping) and entry.get("level") == level
        ]
        center_rule_payloads[level] = (
            matches[0].get("payload") or {} if len(matches) == 1 else {}
        )
    for level in expected_levels:
        level_segment_count = len((levels.get(level) or {}).get("segments") or [])
        level_segment_map = segment_maps[level]
        for pos, center in enumerate(centers_by_level.get(level) or []):
            is_watch_center = (
                str(center.get("scope_rule") or "")
                == "rescan_from_scratch_inside_one_official_boundary_pending_parent"
            )
            if str(center.get("coordinate_lane") or "") != "formal":
                errors.append(f"{level} center {pos}: coordinate_lane must be formal")
            if is_watch_center:
                errors.append(f"{level} center {pos}: pending watch scope cannot be formal")
            center_rows = segments_by_level[level]
            center_segment_count = len(center_rows)
            center_segment_map = {
                int(row.get("idx", -1)): row
                for row in center_rows
                if row.get("idx") is not None
            }
            # ``centers_by_level`` is the formal publication lane.  A
            # watch/prospective probe must never cross that boundary, even if
            # it happens to carry enough geometry to satisfy the historical
            # center shape.  Explicitly reject unconfirmed formal rows here so
            # the local payload, MT5 payload and validator share one rule.
            if bool(center.get("watch_only")):
                errors.append(f"{level} center {pos}: watch-only center cannot be formal")
            if center.get("is_sure") is False:
                errors.append(f"{level} center {pos}: formal center must not be is_sure=False")
            for field in ("start_seg_idx", "end_seg_idx", "zd", "zg", "dd", "gg"):
                if center.get(field) is None:
                    errors.append(f"{level} center {pos}: missing {field}")
            if center.get("zd") is not None and center.get("zg") is not None:
                if float(center["zd"]) > float(center["zg"]) + 1e-10:
                    errors.append(f"{level} center {pos}: zd > zg")
            if center.get("dd") is not None and center.get("gg") is not None:
                if float(center["dd"]) > float(center["gg"]) + 1e-10:
                    errors.append(f"{level} center {pos}: dd > gg")
            start_idx, end_idx = int(center.get("start_seg_idx") or 0), int(center.get("end_seg_idx") or 0)
            if start_idx < 1 or end_idx < start_idx or end_idx > center_segment_count:
                errors.append(f"{level} center {pos}: segment range escapes level")
                continue
            member_indices = [int(value) for value in center.get("segment_indices") or []]
            watch_probe = bool(is_watch_center and center.get("watch_only"))
            if (
                (len(member_indices) < 3 and not (watch_probe and len(member_indices) <= 2))
                or member_indices != list(range(member_indices[0], member_indices[-1] + 1))
            ):
                errors.append(f"{level} center {pos}: member indices must be contiguous and contain at least 3 segments")
                continue
            if member_indices[0] != start_idx or member_indices[-1] != end_idx:
                errors.append(f"{level} center {pos}: member indices disagree with start/end")
            if int(center.get("segment_count") or 0) != len(member_indices):
                errors.append(f"{level} center {pos}: segment_count mismatch")
            members = [center_segment_map.get(idx) for idx in member_indices]
            if any(member is None for member in members):
                errors.append(f"{level} center {pos}: member segment is missing")
                continue
            member_directions = [str(member.get("direction") or member.get("dir") or "").lower() for member in members if member is not None]
            if any(left == right for left, right in zip(member_directions, member_directions[1:])):
                errors.append(f"{level} center {pos}: member directions do not alternate")
            if level != "L0" and not is_watch_center and any(member.get("is_sure") is not True for member in members if member is not None):
                errors.append(f"{level} center {pos}: member segment is not explicitly confirmed")
            leave_idx = center.get("leave_seg_idx")
            if leave_idx is not None and int(leave_idx) != end_idx + 1:
                errors.append(f"{level} center {pos}: leave segment must immediately follow center end")
            core_indices = [int(value) for value in center.get("core_segment_indices") or []]
            if (
                not watch_probe
                and (
                    len(core_indices) != 3
                    or core_indices != list(range(core_indices[0], core_indices[-1] + 1))
                    or core_indices[0] != int(center.get("core_start_seg_idx") or 0)
                    or core_indices[-1] != int(center.get("core_end_seg_idx") or 0)
                    or not set(core_indices).issubset(member_indices)
                )
            ):
                errors.append(f"{level} center {pos}: invalid three-segment core membership")
            zd, zg = float(center.get("zd") or 0.0), float(center.get("zg") or 0.0)
            if any(
                float(member.get("high") or max(float(member.get("p1") or 0.0), float(member.get("p2") or 0.0))) < zd - 1e-10
                or float(member.get("low") or min(float(member.get("p1") or 0.0), float(member.get("p2") or 0.0))) > zg + 1e-10
                for member in members
                if member is not None
            ) and not bool(center.get("watch_only")) and not _v65_fixed_core_member_sequence_valid(
                center, members, levels.get(level) or {}, center_rule_payloads[level]
            ):
                errors.append(f"{level} center {pos}: member does not overlap fixed center range")

    # Formal lifecycle evidence is always taken from the persisted formal
    # coordinate lane.  ``analysis_report`` is diagnostic/watch output and can
    # use a different local index origin after a confirmed-prefix projection.
    strict_center_levels = STRICT_CENTER_PARENT_LEVELS
    for child_level, parent_level in strict_center_levels:
        parent_scopes = [
            (
                int(parent.get("idx", -1)),
                set(
                    int(value)
                    for value in parent.get("source_level_local_indices") or []
                ),
                str(
                    parent.get("direction") or parent.get("dir") or ""
                ).lower(),
                str(parent.get("name") or ""),
                parent,
            )
            for parent in segments_by_level[parent_level]
        ]
        last_parent_idx = max((scope[0] for scope in parent_scopes), default=0)
        child_map = segment_maps[child_level]
        watch_child_map = {
            int(row.get("idx", -1)): row
            for row in watch_segments_by_level[child_level]
            if row.get("idx") is not None
        }
        child_tail_idx = max(watch_child_map or child_map, default=-1)
        pending_scopes: list[
            tuple[int, set[int], str, str, dict[str, Any]]
        ] = []
        for unit in _coordinate_units(
            coordinate_context, "watch", child_level
        ):
            if (
                not isinstance(unit, Mapping)
                or str(unit.get("unit_type") or "") != "boundary_pending"
                or str(unit.get("boundary_pending_side") or "")
                not in {"suffix", "both"}
            ):
                continue
            try:
                scope_values = [
                    int(value) for value in unit.get("segment_indices") or []
                ]
            except (TypeError, ValueError):
                continue
            if (
                not scope_values
                or not _strict_contiguous(scope_values)
                or scope_values[-1] != child_tail_idx
                or any(value not in watch_child_map for value in scope_values)
            ):
                continue
            # Match the producer's causal watch scope: an explicit false
            # frontier atom is visible for diagnostics, but the stable parent
            # scope ends immediately before it.  If the whole scope is one
            # pending atom, retain that atom as a marked probe.
            effective_scope = list(scope_values)
            false_positions = [
                position
                for position, value in enumerate(scope_values)
                if _explicit_sure(watch_child_map.get(value)) is False
            ]
            if false_positions:
                first_false = false_positions[0]
                if first_false > 0:
                    effective_scope = list(scope_values[:first_false])
                elif len(scope_values) > 1:
                    effective_scope = [scope_values[0]]
            if not effective_scope:
                continue
            pending_idx = last_parent_idx + 1
            pending_scopes.append(
                (
                    pending_idx,
                    set(effective_scope),
                    str(unit.get("direction") or "").lower(),
                    f"{parent_level}.{pending_idx - 1}",
                    dict(unit),
                )
            )
        for pos, center in enumerate(centers_by_level.get(child_level) or []):
            members = set(
                int(value) for value in center.get("segment_indices") or []
            )
            is_pending_parent = (
                str(center.get("scope_rule") or "")
                == "rescan_from_scratch_inside_one_official_boundary_pending_parent"
            )
            scopes = pending_scopes if is_pending_parent else parent_scopes
            containers = [
                (parent_idx, scope, direction, name, parent)
                for parent_idx, scope, direction, name, parent in scopes
                if members and members <= scope
            ]
            if len(containers) != 1:
                if is_pending_parent:
                    errors.append(
                        f"{child_level} center {pos}: must be contained by "
                        f"exactly one official boundary-pending {parent_level} "
                        "parent"
                    )
                else:
                    errors.append(
                        f"{child_level} center {pos}: must be contained by "
                        f"exactly one final {parent_level} segment"
                    )
                continue
            (
                expected_parent_idx,
                expected_scope,
                expected_direction,
                expected_name,
                expected_parent,
            ) = containers[0]
            if str(center.get("parent_level") or "") != parent_level:
                errors.append(
                    f"{child_level} center {pos}: parent_level must equal "
                    f"{parent_level}"
                )
            if int(center.get("parent_segment_idx") or -1) != expected_parent_idx:
                scope_label = (
                    "official boundary-pending"
                    if is_pending_parent
                    else "final"
                )
                errors.append(
                    f"{child_level} center {pos}: parent_segment_idx disagrees "
                    f"with {scope_label} {parent_level} containment"
                )
            if int(center.get("parent_trend_id") or -1) != expected_parent_idx:
                scope_label = (
                    "official boundary-pending"
                    if is_pending_parent
                    else "final"
                )
                errors.append(
                    f"{child_level} center {pos}: parent_trend_id disagrees "
                    f"with {scope_label} {parent_level} containment"
                )
            if (
                str(center.get("parent_direction") or "").lower()
                != expected_direction
            ):
                errors.append(
                    f"{child_level} center {pos}: parent_direction disagrees "
                    f"with {parent_level} parent"
                )
            if str(center.get("parent_segment_name") or "") != expected_name:
                errors.append(
                    f"{child_level} center {pos}: parent_segment_name disagrees "
                    f"with {parent_level} parent"
                )
            if str(center.get("source_level") or "") != child_level:
                errors.append(
                    f"{child_level} center {pos}: source_level must equal "
                    f"{child_level}"
                )
            expected_scope_rule = (
                "rescan_from_scratch_inside_one_official_boundary_pending_parent"
                if is_pending_parent
                else "rescan_from_scratch_inside_one_final_parent_segment"
            )
            if str(center.get("scope_rule") or "") != expected_scope_rule:
                errors.append(
                    f"{child_level} center {pos}: invalid strict parent "
                    "scope_rule"
                )
            leave_idx = center.get("leave_seg_idx")
            if leave_idx is not None and int(leave_idx) not in expected_scope and not bool(center.get("watch_only")):
                if is_pending_parent:
                    errors.append(
                        f"{child_level} center {pos}: leave segment escapes "
                        f"official boundary-pending {parent_level} parent"
                    )
                else:
                    errors.append(
                        f"{child_level} center {pos}: leave segment escapes "
                        f"final {parent_level} segment"
                    )
            if (
                leave_idx is None
                and int(center.get("end_seg_idx") or -1) != max(expected_scope)
            ):
                errors.append(
                    f"{child_level} center {pos}: no-leave center must end at "
                    f"{parent_level} parent boundary"
                )

            parent_tail_idx = max(expected_scope)
            metadata_child_map = watch_child_map if is_pending_parent else child_map
            terminal_child_is_sure = _explicit_sure(
                metadata_child_map.get(parent_tail_idx)
            )
            leave_is_sure = (
                _explicit_sure(metadata_child_map.get(int(leave_idx)))
                if leave_idx is not None
                else None
            )
            member_rows = [
                metadata_child_map.get(member_idx) for member_idx in sorted(members)
            ]
            members_are_sure = bool(member_rows) and all(
                _explicit_sure(member) is True for member in member_rows
            )
            if is_pending_parent:
                pending_frontier = any(
                    _explicit_sure(
                        watch_child_map.get(int(value))
                    ) is False
                    for value in expected_parent.get("segment_indices") or []
                )
                pending_state = "LIVE_TAIL_OPEN"
                if (
                    pending_frontier
                    and child_level == "L0"
                    and not bool(center.get("watch_only"))
                    and leave_idx is None
                    and len(expected_scope) % 2 == 1
                    and len(expected_scope) > 1
                ):
                    pending_state = "PARENT_BOUNDARY_NO_LEAVE"
                parent_reaches_child_tail = (
                    bool(expected_scope)
                    and max(expected_scope) == child_tail_idx
                )
                expected_metadata = {
                    "lifecycle_state": pending_state,
                    "has_in_parent_leave": leave_idx is not None,
                    "is_live_tail": pending_state == "LIVE_TAIL_OPEN",
                    "eligible_for_leave_based_bsp": False,
                    "is_sure": False,
                    "parent_is_global_last": True,
                    "parent_is_sure": False,
                    "parent_reaches_child_tail": parent_reaches_child_tail,
                    "terminal_child_is_sure": terminal_child_is_sure,
                    "leave_is_sure": leave_is_sure,
                    "parent_pending": True,
                    "parent_pending_unit_id": expected_parent.get(
                        "final_unit_id"
                    ),
                    "parent_pending_side": str(
                        expected_parent.get("boundary_pending_side") or ""
                    ),
                    "parent_source_level_local_indices": sorted(expected_scope),
                    "parent_source_root_l0_segment_indices": [
                        int(root)
                        for child_idx in sorted(expected_scope)
                        for root in (
                            watch_child_map[child_idx].get(
                                "source_root_l0_segment_indices"
                            )
                            or []
                        )
                    ],
                }
            else:
                # Rebuild from formal child rows.  Do not reuse written
                # lifecycle fields, and do not substitute the watch tail:
                # watch may omit a later formal child that already sits
                # outside this parent.
                expected_metadata = derive_center_lifecycle_metadata(
                    center=center,
                    parent=expected_parent,
                    source_segments=list(child_map.values()),
                    parent_is_global_last=expected_parent_idx == last_parent_idx,
                    parent_is_confirmed=_explicit_sure(expected_parent),
                )
            if (
                str(center.get("lifecycle_state") or "")
                not in CENTER_LIFECYCLE_STATES
            ):
                errors.append(
                    f"{child_level} center {pos}: invalid lifecycle_state"
                )
            for field, expected_value in expected_metadata.items():
                if center.get(field) != expected_value:
                    errors.append(
                        f"{child_level} center {pos}: lifecycle metadata "
                        f"mismatch for {field}"
                    )

    lifecycle_counts = (bundle.get("manifest") or {}).get("center_lifecycle_counts") or {}
    for child_level, _parent_level in strict_center_levels:
        expected_counts = {
            state: sum(
                center.get("lifecycle_state") == state
                for center in centers_by_level.get(child_level) or []
            )
            for state in CENTER_LIFECYCLE_STATES
        }
        if lifecycle_counts.get(child_level) != expected_counts:
            errors.append(f"{child_level}: manifest center_lifecycle_counts mismatch")

    mt5_segments = bundle.get("mt5_segments_by_level") or {}
    mt5_centers = bundle.get("mt5_centers_by_level") or {}
    manifest = bundle.get("manifest") or {}
    l0_preview_contract = manifest.get("mt5_l0_preview_contract")
    from .same_level_delivery import sidepath_algorithm_revision

    current_revision_scope = (
        {"output_scope": manifest.get("output_scope")}
        if manifest.get("output_scope") is not None else {}
    )
    current_algorithm_revision = sidepath_algorithm_revision(**current_revision_scope)
    historical_l0_preview_contract = (
        l0_preview_contract is None
        and manifest.get("algorithm_revision") != current_algorithm_revision
    )
    if l0_preview_contract not in {None, "root_l0_unconfirmed_suffix_v1"}:
        errors.append("L0 MT5: unknown preview contract")
    elif l0_preview_contract is None and not historical_l0_preview_contract:
        errors.append("L0 MT5: current preview contract marker is missing")
    elif l0_preview_contract == "root_l0_unconfirmed_suffix_v1":
        l0_display = mt5_segments.get("L0") or {}
        if "preview_segments" not in l0_display:
            errors.append("L0 MT5: current preview_segments field is missing")
        if type(l0_display.get("preview_segment_count")) is not int:
            errors.append("L0 MT5: current preview_segment_count field is missing")
    if mt5_l2_scope and (
        set(mt5_segments) != set(expected_levels) or set(mt5_centers) != set(expected_levels)
    ):
        errors.append("MT5 output scope: segment and center payloads must retain all five slots")
    parent_levels = dict(STRICT_CENTER_PARENT_LEVELS)
    role_payloads: dict[str, Mapping[str, Any]] = {}
    for level in parent_levels:
        evidence = (levels.get(level) or {}).get("authoritative_chain_evidence")
        entry = evidence.get("entry") if isinstance(evidence, Mapping) else None
        payload = entry.get("payload") if isinstance(entry, Mapping) else None
        if isinstance(payload, Mapping):
            role_payloads[level] = payload

    from .l0_whole_priority import RULE_VERSION

    role_version = manifest.get("mt5_formal_center_role_version")
    role_levels = [
        level for level in mt5_parent_role_levels(role_payloads, role_version)
        if level in mt5_center_levels
    ] if isinstance(role_version, str) else []
    if role_version is not None and (
        not role_levels or manifest.get("analysis_chain") != SINGLE_AUTHORITATIVE_CHAIN
    ):
        errors.append("MT5 centers: invalid confirmed parent role version")
    if role_version != RULE_VERSION and any(
        level in mt5_center_levels for level in mt5_parent_role_levels(role_payloads, RULE_VERSION)
    ):
        from .same_level_delivery import sidepath_algorithm_revision

        if mt5_l2_scope or manifest.get("algorithm_revision") == sidepath_algorithm_revision():
            errors.append("MT5 centers: current delivery must use confirmed parent roles")
    for level in expected_levels:
        display = mt5_segments.get(level) or {}
        rows = display.get("segments") or []
        if int(display.get("segment_count") or 0) != len(rows):
            errors.append(f"{level} MT5: segment_count mismatch")
        if str(display.get("revision") or "") != _revision(mt5_segment_display_revision_core(display)):
            errors.append(f"{level} MT5: revision mismatch")
        if "preview_segments" in display:
            preview = display["preview_segments"]
            if int(display.get("preview_segment_count") or 0) != len(preview):
                errors.append(f"{level} MT5: preview_segment_count mismatch")
            expected_preview = (
                []
                if level == "L0" and historical_l0_preview_contract
                else _expected_pending_preview(
                    level, segments_by_level, watch_segments_by_level, coordinate_context,
                ) if level in mt5_segment_levels else []
            )
            if preview != expected_preview:
                errors.append(f"{level} MT5: preview disagrees with pending source and current extreme")
        source_segments = segments_by_level[level] if level in mt5_segment_levels else []
        if len(rows) != len(source_segments):
            errors.append(f"{level} MT5: row count disagrees with formal segments")
        for pos, row in enumerate(rows):
            missing = [field for field in ("name", "t1", "p1", "t2", "p2", "color", "is_sure") if field not in row]
            if missing:
                errors.append(f"{level} MT5 segment {pos}: missing {missing}")
            if pos < len(source_segments):
                expected = _expected_mt5_segment(source_segments[pos], pos + 1)
                for field, expected_value in expected.items():
                    if row.get(field) != expected_value:
                        errors.append(
                            f"{level} MT5 segment {pos}: {field} disagrees "
                            "with formal segment source"
                        )
        center_payload = mt5_centers.get(level) or {}
        center_rows = center_payload.get("centers") or []
        preview_center_rows = center_payload.get("preview_centers")
        if mt5_l2_scope:
            for payload, field, count_field in (
                (display, "segments", "segment_count"),
                (display, "preview_segments", "preview_segment_count"),
                (center_payload, "centers", "center_count"),
                (center_payload, "preview_centers", "preview_center_count"),
            ):
                if not isinstance(payload.get(field), list) or type(payload.get(count_field)) is not int:
                    errors.append(f"{level} MT5: {field} and {count_field} must be explicit")
        if center_payload.get("schema_version") != "mt5_centers_v1":
            errors.append(f"{level} MT5 centers: invalid schema")
        if int(center_payload.get("center_count") or 0) != len(center_rows):
            errors.append(f"{level} MT5 centers: center_count mismatch")
        if not isinstance(preview_center_rows, list):
            errors.append(f"{level} MT5 centers: preview_centers must be an array")
            preview_center_rows = []
        if int(center_payload.get("preview_center_count") or 0) != len(preview_center_rows):
            errors.append(f"{level} MT5 centers: preview_center_count mismatch")
        center_revision_core = {
            "centers": center_rows,
            "preview_centers": preview_center_rows,
        }
        if str(center_payload.get("revision") or "") != _revision(center_revision_core):
            errors.append(f"{level} MT5 centers: revision mismatch")
        if level not in mt5_center_levels:
            source_center_rows = []
        elif level in role_levels:
            parent_level = parent_levels[level]
            try:
                # This entry is bound to the manifest and survives loading
                # the per-level delivery files without the full bundle.
                source_center_rows = project_mt5_formal_centers(
                    source_level=level,
                    parent_level=parent_level,
                    source_segments=segments_by_level[level],
                    parent_segments=segments_by_level[parent_level],
                    final_units=role_payloads[level]["final_units"],
                    formal_coordinate_units=_coordinate_units(coordinate_context, "formal", level),
                )
            except (KeyError, TypeError, ValueError, IndexError, OverflowError) as exc:
                errors.append(f"{level} MT5 centers: cannot project confirmed parent roles ({exc})")
                source_center_rows = []
        else:
            source_center_rows = list(centers_by_level.get(level) or [])
        if len(center_rows) != len(source_center_rows):
            errors.append(
                f"{level} MT5 centers: row count disagrees with official centers"
            )
        for pos, row in enumerate(center_rows):
            missing = [field for field in ("start_time", "end_time", "zd", "zg") if field not in row]
            if missing:
                errors.append(f"{level} MT5 center {pos}: missing {missing}")
            elif not row["start_time"] or not row["end_time"]:
                errors.append(f"{level} MT5 center {pos}: empty time range")
            if level in parent_levels:
                if pos >= len(source_center_rows):
                    errors.append(f"{level} MT5 center {pos}: unexpected extra row")
                    continue
                source_center = source_center_rows[pos]
                if row.get("parent_level") != source_center.get("parent_level"):
                    errors.append(f"{level} MT5 center {pos}: parent_level mismatch")
                if row.get("parent_segment_idx") != source_center.get("parent_segment_idx"):
                    errors.append(f"{level} MT5 center {pos}: parent_segment_idx mismatch")
                if row.get("scope_rule") != source_center.get("scope_rule"):
                    errors.append(f"{level} MT5 center {pos}: scope_rule mismatch")
                for field in (
                    "center_id", "start_seg_idx", "end_seg_idx", "zd", "zg", "dd", "gg",
                    "segment_count", "parent_segment_name", "parent_trend_id", "parent_direction",
                    "source_level", "is_sure", "lifecycle_state", "has_in_parent_leave",
                    "is_live_tail", "eligible_for_leave_based_bsp", "parent_is_global_last",
                    "parent_is_sure", "parent_reaches_child_tail", "terminal_child_is_sure",
                    "leave_is_sure", "parent_pending", "parent_pending_unit_id",
                    "parent_pending_side", "parent_source_level_local_indices",
                    "parent_source_root_l0_segment_indices", "parent_scope_fingerprint",
                ):
                    expected_value = source_center.get(field)
                    if field in {"zd", "zg", "dd", "gg"}:
                        expected_value = float(expected_value)
                    if row.get(field) != expected_value:
                        errors.append(f"{level} MT5 center {pos}: {field} mismatch")
                start_idx = int(source_center.get("start_seg_idx") or 0)
                end_idx = int(source_center.get("end_seg_idx") or 0)
                formal_start = segment_maps[level].get(start_idx)
                formal_end = segment_maps[level].get(end_idx)
                if formal_start is None or formal_end is None:
                    errors.append(
                        f"{level} MT5 center {pos}: formal segment boundary is missing"
                    )
                else:
                    expected_start_time = str(formal_start.get("t1") or "").strip().replace("-", ".")
                    expected_end_time = str(formal_end.get("t2") or "").strip().replace("-", ".")
                    if row.get("start_time") != expected_start_time:
                        errors.append(
                            f"{level} MT5 center {pos}: start_time disagrees with formal segment boundary"
                        )
                    if row.get("end_time") != expected_end_time:
                        errors.append(
                            f"{level} MT5 center {pos}: end_time disagrees with formal segment boundary"
                        )

        expected_preview_sources = []
        for center in (watch_centers_by_level.get(level) or []) if level in mt5_center_levels else []:
            member_indices = [
                value for value in center.get("segment_indices") or []
                if value is not None
            ]
            try:
                member_count = int(center.get("segment_count") or len(member_indices))
            except (TypeError, ValueError):
                member_count = len(member_indices)
            if (
                bool(center.get("watch_only"))
                and center.get("is_sure") is False
                and len(member_indices) >= 3
                and member_count >= 3
            ):
                expected_preview_sources.append(center)
        if len(preview_center_rows) != len(expected_preview_sources):
            errors.append(
                f"{level} MT5 centers: preview row count disagrees with drawable watch centers"
            )
        for pos, row in enumerate(preview_center_rows):
            if pos >= len(expected_preview_sources):
                errors.append(f"{level} MT5 preview center {pos}: unexpected extra row")
                continue
            source_center = expected_preview_sources[pos]
            coordinate_lane = str(source_center.get("coordinate_lane") or "watch")
            coordinate_map = (
                segment_maps[level]
                if coordinate_lane == "formal"
                else watch_segment_maps[level]
            )
            if row.get("watch_only") is not True:
                errors.append(f"{level} MT5 preview center {pos}: watch_only must be true")
            if row.get("is_sure") is not False:
                errors.append(f"{level} MT5 preview center {pos}: is_sure must be false")
            if row.get("coordinate_lane") != coordinate_lane:
                errors.append(f"{level} MT5 preview center {pos}: coordinate_lane mismatch")
            for field in (
                "center_id", "start_seg_idx", "end_seg_idx", "zd", "zg", "dd", "gg",
                "segment_count", "parent_level", "parent_segment_idx", "parent_segment_name",
                "parent_trend_id", "parent_direction", "source_level", "scope_rule",
                "lifecycle_state", "watch_reason",
                *(
                    (
                        "has_in_parent_leave", "is_live_tail", "eligible_for_leave_based_bsp",
                        "parent_is_global_last", "parent_is_sure", "parent_reaches_child_tail",
                        "terminal_child_is_sure", "leave_is_sure", "parent_pending",
                        "parent_pending_unit_id", "parent_pending_side",
                        "parent_source_level_local_indices",
                        "parent_source_root_l0_segment_indices", "parent_scope_fingerprint",
                    ) if mt5_l2_scope else ()
                ),
            ):
                expected_value = source_center.get(field)
                if field in {"zd", "zg", "dd", "gg"}:
                    expected_value = float(expected_value)
                if field == "watch_reason":
                    expected_value = str(expected_value or "")
                if field in {
                    "has_in_parent_leave", "is_live_tail", "eligible_for_leave_based_bsp",
                    "parent_is_global_last", "parent_reaches_child_tail",
                }:
                    expected_value = bool(expected_value)
                if row.get(field) != expected_value:
                    errors.append(f"{level} MT5 preview center {pos}: {field} mismatch")
            start_idx = int(source_center.get("start_seg_idx") or 0)
            end_idx = int(source_center.get("end_seg_idx") or 0)
            start_segment = coordinate_map.get(start_idx)
            end_segment = coordinate_map.get(end_idx)
            if start_segment is None or end_segment is None:
                errors.append(
                    f"{level} MT5 preview center {pos}: {coordinate_lane} segment boundary is missing"
                )
                continue
            expected_start_time = str(start_segment.get("t1") or "").strip().replace("-", ".")
            expected_end_time = str(end_segment.get("t2") or "").strip().replace("-", ".")
            if not expected_start_time or row.get("start_time") != expected_start_time:
                errors.append(
                    f"{level} MT5 preview center {pos}: start_time disagrees with {coordinate_lane} boundary"
                )
            if not expected_end_time or row.get("end_time") != expected_end_time:
                errors.append(
                    f"{level} MT5 preview center {pos}: end_time disagrees with {coordinate_lane} boundary"
                )

    combined = bundle.get("mt5_combined_display") or {}
    combined_core = {key: value for key, value in combined.items() if key != "revision"}
    if combined.get("schema_version") != "mt5_sidepath_display_v1":
        errors.append("combined MT5 display: invalid schema")
    if str(combined.get("revision") or "") != _display_revision(combined_core):
        errors.append("combined MT5 display: revision mismatch")
    limits = combined.get("limits") or {}
    combined_segments = combined.get("segments") or {}
    combined_preview = combined.get("preview_segments") or {}
    combined_centers = combined.get("centers") or {}
    raw_combined_preview_centers = combined.get("preview_centers")
    if not isinstance(raw_combined_preview_centers, Mapping):
        errors.append("combined MT5 display: preview_centers must be an object")
        combined_preview_centers: Mapping[str, Any] = {}
    else:
        combined_preview_centers = raw_combined_preview_centers
        if set(combined_preview_centers) != set(expected_levels):
            errors.append(
                "combined MT5 display: preview_centers must contain exactly L0..L4"
            )
    combined_watch_centers = combined.get("watch_centers") or {}
    combined_counts = combined.get("counts") or {}
    if mt5_l2_scope:
        for field in ("segments", "preview_segments", "centers", "preview_centers", "watch_centers"):
            by_level = combined.get(field)
            if (
                not isinstance(by_level, Mapping)
                or set(by_level) != set(expected_levels)
                or any(not isinstance(rows, list) for rows in by_level.values())
            ):
                errors.append(f"combined MT5 display: {field} must retain all five array slots")
            for level in expected_levels:
                count_name = level if field == "segments" else f"{level}_{field}"
                if type(combined_counts.get(count_name)) is not int:
                    errors.append(f"combined MT5 display: {count_name} count must be explicit")
    for level in expected_levels:
        segment_limit = int(limits.get(level) or 0)
        center_limit = int(limits.get("centers") or 0)
        expected_segments = list((mt5_segments.get(level) or {}).get("segments") or [])[-segment_limit:] if segment_limit else []
        expected_centers = list((mt5_centers.get(level) or {}).get("centers") or [])[-center_limit:] if center_limit else []
        expected_preview_centers = list(
            (mt5_centers.get(level) or {}).get("preview_centers") or []
        )[-center_limit:] if center_limit else []
        if list(combined_segments.get(level) or []) != expected_segments:
            errors.append(f"combined MT5 display: {level} segments disagree with level payload")
        if list(combined_centers.get(level) or []) != expected_centers:
            errors.append(f"combined MT5 display: {level} centers disagree with level payload")
        if list(combined_preview_centers.get(level) or []) != expected_preview_centers:
            errors.append(
                f"combined MT5 display: {level} preview centers disagree with level payload"
            )
        if int(combined_counts.get(level) or 0) != len(expected_segments):
            errors.append(f"combined MT5 display: {level} count mismatch")
        if "preview_segments" in (mt5_segments.get(level) or {}):
            expected_preview = (mt5_segments[level].get("preview_segments") or [])
            if combined_preview.get(level) != expected_preview:
                errors.append(f"combined MT5 display: {level} preview disagrees with level payload")
            if int(combined_counts.get(f"{level}_preview_segments") or 0) != len(expected_preview):
                errors.append(f"combined MT5 display: {level} preview count mismatch")
        if int(combined_counts.get(f"{level}_centers") or 0) != len(expected_centers):
            errors.append(f"combined MT5 display: {level} center count mismatch")
        if int(combined_counts.get(f"{level}_preview_centers") or 0) != len(expected_preview_centers):
            errors.append(f"combined MT5 display: {level} preview center count mismatch")
        watch_limit = int(limits.get("centers") or 0)
        expected_watch_centers = (
            list(watch_centers_by_level.get(level) or [])[-watch_limit:]
            if watch_limit and level in mt5_center_levels
            else []
        )
        if list(combined_watch_centers.get(level) or []) != expected_watch_centers:
            errors.append(f"combined MT5 display: {level} watch centers disagree with watch payload")
        if int(combined_counts.get(f"{level}_watch_centers") or 0) != len(expected_watch_centers):
            errors.append(f"combined MT5 display: {level} watch center count mismatch")

    generation = bundle.get("mt5_generation") or {}
    generation_core = {key: value for key, value in generation.items() if key != "revision"}
    if generation.get("schema_version") != "sidepath_mt5_generation_v1":
        errors.append("MT5 generation: invalid schema")
    if str(generation.get("revision") or "") != _revision(generation_core):
        errors.append("MT5 generation: revision mismatch")
    if generation.get("manifest_revision") != (bundle.get("manifest") or {}).get("revision"):
        errors.append("MT5 generation: manifest revision mismatch")
    for level in expected_levels:
        if (generation.get("segment_level_revisions") or {}).get(level) != (mt5_segments.get(level) or {}).get("revision"):
            errors.append(f"MT5 generation: {level} segment revision mismatch")
        if (generation.get("center_level_revisions") or {}).get(level) != (mt5_centers.get(level) or {}).get("revision"):
            errors.append(f"MT5 generation: {level} center revision mismatch")
    if generation.get("combined_display_revision") != combined.get("revision"):
        errors.append("MT5 generation: combined display revision mismatch")

    analysis_report = bundle.get("analysis_report") or {}
    report_chain = str(
        ((analysis_report.get("rules") or {}).get("analysis_chain") or "")
        if isinstance(analysis_report, Mapping)
        else ""
    )
    manifest_chain = str(manifest.get("analysis_chain") or "")
    if (
        mt5_l2_scope
        or (isinstance(analysis_report, Mapping) and analysis_report.get("output_scope") is not None)
        or manifest_chain == SINGLE_AUTHORITATIVE_CHAIN
        or report_chain == SINGLE_AUTHORITATIVE_CHAIN
    ):
        if manifest_chain != SINGLE_AUTHORITATIVE_CHAIN:
            errors.append(
                "single authoritative chain: manifest marker is missing"
            )
        errors.extend(
            _single_authoritative_chain_errors(
                bundle,
                segments_by_level=segments_by_level,
                watch_segments_by_level=watch_segments_by_level,
                coordinate_context=coordinate_context,
            )
        )
    manifest_core = {key: value for key, value in manifest.items() if key != "revision"}
    if str(manifest.get("revision") or "") != _manifest_revision(manifest_core):
        errors.append("manifest revision mismatch")
    center_level_revisions = manifest.get("center_level_revisions") or {}
    watch_center_level_revisions = manifest.get("watch_center_level_revisions") or {}
    for level in expected_levels:
        if center_level_revisions.get(level) != _revision(list(centers_by_level.get(level) or [])):
            errors.append(f"{level}: center revision mismatch")
        if watch_center_level_revisions.get(level) != _revision(
            list(watch_centers_by_level.get(level) or [])
        ):
            errors.append(f"{level}: watch center revision mismatch")
    watch_center_counts = manifest.get("watch_center_counts") or {}
    for level in expected_levels:
        if int(watch_center_counts.get(level) or 0) != len(watch_centers_by_level.get(level) or []):
            errors.append(f"{level}: watch center count mismatch")
    expected_scope_rules = {
        child_level: f"rescan_from_scratch_inside_one_final_{parent_level}_segment"
        for child_level, parent_level in STRICT_CENTER_PARENT_LEVELS
    } | {"L4": "unsupported_without_L5"}
    if manifest.get("center_scope_rules") != expected_scope_rules:
        errors.append("manifest center_scope_rules must declare strict L0-L3 parent scoping")
    expected_scope_status = {
        child_level: (
            "strict_parent_scoped"
            if (segments_by_level[parent_level] or watch_segments_by_level[parent_level])
            else f"no_final_{parent_level}_parent"
        )
        for child_level, parent_level in STRICT_CENTER_PARENT_LEVELS
    } | {"L4": "unsupported_without_L5"}
    if manifest.get("center_scope_status") != expected_scope_status:
        errors.append("manifest center_scope_status disagrees with final parent availability")
    expected_live_scope_rules = {
        child_level: (
            "watch_only_rescan_inside_current_official_boundary_pending_parent"
        )
        for child_level, _parent_level in STRICT_CENTER_PARENT_LEVELS
    } | {"L4": "unsupported_without_L5"}
    if manifest.get("live_center_scope_rules") != expected_live_scope_rules:
        errors.append(
            "manifest live_center_scope_rules must declare official "
            "boundary-pending WATCH scoping"
        )
    expected_live_scope_status = {
        child_level: (
            "official_boundary_pending_tail_scoped"
            if any(
                str(center.get("scope_rule") or "")
                == (
                    "rescan_from_scratch_inside_one_official_"
                    "boundary_pending_parent"
                )
                for center in (bundle.get("watch_centers_by_level") or {}).get(child_level) or []
            )
            else "no_live_tail_center"
        )
        for child_level, _parent_level in STRICT_CENTER_PARENT_LEVELS
    } | {"L4": "unsupported_without_L5"}
    if manifest.get("live_center_scope_status") != expected_live_scope_status:
        errors.append(
            "manifest live_center_scope_status disagrees with official "
            "boundary-pending center availability"
        )
    for run in manifest.get("level_runs") or []:
        level = str(run.get("level") or "?")
        tail_window = run.get("tail_window_optimization") or {}
        if tail_window.get("rule") == "tail_source_closure_structural_completion":
            # A structurally valid old fallback is not a successful V26 result.
            # Keep the last good publication until its fixed scope is resolved.
            if tail_window.get("status") not in {"applied", "unchanged"}:
                errors.append(
                    f"{level}: V26 tail window unresolved: "
                    f"{tail_window.get('status')}: {tail_window.get('reason')}"
                )
            if (
                tail_window.get("scope_status") == "scope_unresolved"
                or tail_window.get("scope_errors")
            ):
                errors.append(f"{level}: V26 source closure unresolved")
        validation = run.get("validation") or {}
        for field in (
            "boundary_pending_only_at_edges",
            "no_internal_pending_gap",
            "confirmed_plus_pending_exactly_covers_input",
        ):
            if not bool(validation.get(field)):
                errors.append(f"{level}: recursive validation failed: {field}")
    gate = manifest.get("quality_gate") or {}
    if gate.get("business_baseline") != "sidepath_accepted_rules":
        errors.append("quality gate does not declare sidepath rules as business baseline")
    if bool(gate.get("main_flow_result_comparison_used_as_gate")):
        errors.append("main-flow result comparison must not gate sidepath acceptance")
    if not bool(gate.get("structural_validation_passed")):
        errors.append("quality gate structural validation failed")
    if int(gate.get("severe_anomaly_count") or 0) > 0:
        errors.append("quality gate contains severe anomalies")
    if int(gate.get("edge_failure_count") or 0) > 0:
        warnings.append("edge failures remain unconfirmed")
    if int(gate.get("middle_minor_failure_count") or 0) > 0:
        warnings.append("minor middle endpoint deviations remain")
    return _contract_validation_result(bundle, errors, warnings)


__all__ = [
    "ValidatedSidepathContractProof",
    "derive_center_lifecycle_metadata",
    "validate_l0_to_l4_sidepath_bundle",
]
