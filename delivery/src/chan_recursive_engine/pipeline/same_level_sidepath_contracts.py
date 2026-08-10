"""Contract validation for additive L0→L4 side-path delivery bundles."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping


STRICT_CENTER_PARENT_LEVELS = (("L0", "L1"), ("L1", "L2"), ("L2", "L3"), ("L3", "L4"))
CENTER_LIFECYCLE_STATES = {
    "LEFT_INSIDE_PARENT",
    "PARENT_BOUNDARY_NO_LEAVE",
    "LIVE_TAIL_OPEN",
}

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


def validate_l0_to_l4_sidepath_bundle(bundle: Mapping[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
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
    watch_segments_by_level = {
        level: list((bundle.get("watch_segments_by_level") or {}).get(level) or segments_by_level[level])
        for level in expected_levels
    }
    segment_maps = {
        level: {int(row.get("idx", -1)): row for row in rows}
        for level, rows in segments_by_level.items()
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
    for level in expected_levels:
        level_segment_count = len((levels.get(level) or {}).get("segments") or [])
        level_segment_map = segment_maps[level]
        for pos, center in enumerate(centers_by_level.get(level) or []):
            is_watch_center = (
                str(center.get("scope_rule") or "")
                == "rescan_from_scratch_inside_one_official_boundary_pending_parent"
            )
            center_rows = watch_segments_by_level[level] if is_watch_center else segments_by_level[level]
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
            ) and not bool(center.get("watch_only")):
                errors.append(f"{level} center {pos}: member does not overlap fixed center range")

    analysis_levels = {
        str(entry.get("level") or ""): dict(entry.get("payload") or {})
        for entry in ((bundle.get("analysis_report") or {}).get("levels") or [])
        if isinstance(entry, Mapping)
    }
    # The compact per-level cache deliberately omits the heavyweight
    # ``analysis_report`` final-unit graph.  Validate strict center lifecycle
    # metadata when that graph is present (full in-memory/audit bundle), while
    # still validating all segment/MT5/provenance contracts for a reconstructed
    # current bundle.
    strict_center_levels = STRICT_CENTER_PARENT_LEVELS if analysis_levels else ()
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
        parent_confirmation: dict[int, bool] = {}
        for unit in analysis_levels.get(parent_level, {}).get("final_units") or []:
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
        for unit in (
            analysis_levels.get(child_level, {}).get("final_units") or []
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
                parent_is_global_last = (
                    expected_parent_idx == last_parent_idx
                )
                parent_reaches_child_tail = (
                    parent_tail_idx == child_tail_idx and child_tail_idx >= 0
                )
                parent_is_sure = _explicit_sure(expected_parent)
                parent_is_confirmed = parent_confirmation.get(
                    expected_parent_idx
                )
                parent_is_mutable = (
                    parent_is_confirmed is False
                    or (parent_is_global_last and parent_reaches_child_tail)
                )
                if parent_is_mutable:
                    expected_state = "LIVE_TAIL_OPEN"
                elif leave_idx is not None:
                    expected_state = "LEFT_INSIDE_PARENT"
                else:
                    expected_state = "PARENT_BOUNDARY_NO_LEAVE"
                expected_metadata = {
                    "lifecycle_state": expected_state,
                    "has_in_parent_leave": leave_idx is not None,
                    "is_live_tail": expected_state == "LIVE_TAIL_OPEN",
                    "eligible_for_leave_based_bsp": (
                        expected_state == "LEFT_INSIDE_PARENT"
                    ),
                    "is_sure": bool(
                        members_are_sure
                        and expected_state != "LIVE_TAIL_OPEN"
                    ),
                    "parent_is_global_last": parent_is_global_last,
                    "parent_is_sure": parent_is_sure,
                    "parent_reaches_child_tail": parent_reaches_child_tail,
                    "terminal_child_is_sure": terminal_child_is_sure,
                    "leave_is_sure": leave_is_sure,
                }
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
    for level in expected_levels:
        display = mt5_segments.get(level) or {}
        rows = display.get("segments") or []
        if int(display.get("segment_count") or 0) != len(rows):
            errors.append(f"{level} MT5: segment_count mismatch")
        if str(display.get("revision") or "") != _revision(rows):
            errors.append(f"{level} MT5: revision mismatch")
        for pos, row in enumerate(rows):
            missing = [field for field in ("name", "t1", "p1", "t2", "p2", "color", "is_sure") if field not in row]
            if missing:
                errors.append(f"{level} MT5 segment {pos}: missing {missing}")
        center_payload = mt5_centers.get(level) or {}
        center_rows = center_payload.get("centers") or []
        if center_payload.get("schema_version") != "mt5_centers_v1":
            errors.append(f"{level} MT5 centers: invalid schema")
        if int(center_payload.get("center_count") or 0) != len(center_rows):
            errors.append(f"{level} MT5 centers: center_count mismatch")
        if str(center_payload.get("revision") or "") != _revision(center_rows):
            errors.append(f"{level} MT5 centers: revision mismatch")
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
            if level in {child for child, _parent in STRICT_CENTER_PARENT_LEVELS}:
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

    combined = bundle.get("mt5_combined_display") or {}
    combined_core = {key: value for key, value in combined.items() if key != "revision"}
    if combined.get("schema_version") != "mt5_sidepath_display_v1":
        errors.append("combined MT5 display: invalid schema")
    if str(combined.get("revision") or "") != _display_revision(combined_core):
        errors.append("combined MT5 display: revision mismatch")
    limits = combined.get("limits") or {}
    combined_segments = combined.get("segments") or {}
    combined_centers = combined.get("centers") or {}
    combined_watch_centers = combined.get("watch_centers") or {}
    combined_counts = combined.get("counts") or {}
    for level in expected_levels:
        segment_limit = int(limits.get(level) or 0)
        center_limit = int(limits.get("centers") or 0)
        expected_segments = list((mt5_segments.get(level) or {}).get("segments") or [])[-segment_limit:] if segment_limit else []
        expected_centers = list((mt5_centers.get(level) or {}).get("centers") or [])[-center_limit:] if center_limit else []
        if list(combined_segments.get(level) or []) != expected_segments:
            errors.append(f"combined MT5 display: {level} segments disagree with level payload")
        if list(combined_centers.get(level) or []) != expected_centers:
            errors.append(f"combined MT5 display: {level} centers disagree with level payload")
        if int(combined_counts.get(level) or 0) != len(expected_segments):
            errors.append(f"combined MT5 display: {level} count mismatch")
        if int(combined_counts.get(f"{level}_centers") or 0) != len(expected_centers):
            errors.append(f"combined MT5 display: {level} center count mismatch")
        watch_limit = int(limits.get("centers") or 0)
        expected_watch_centers = (
            list(watch_centers_by_level.get(level) or [])[-watch_limit:]
            if watch_limit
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

    manifest = bundle.get("manifest") or {}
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
    return {
        "schema_version": "same_level_sidepath_contract_validation_v1",
        "passed": not errors,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "bundle_revision": _revision(bundle),
    }


__all__ = [
    "ValidatedSidepathContractProof",
    "validate_l0_to_l4_sidepath_bundle",
]
