"""Source-only evidence that a structural successor is an internal rebound.

This proof only withholds a weak completion edge.  It cannot admit a walk,
complete a movement, override an ending event, or create a projection.
"""
from __future__ import annotations

import math
import marshal
from typing import Any, Mapping, Sequence

from .l0_movement_classifier import (
    _detect_complete_walk_internal_centers_v2,
    _l0_v2_hard_structure_violations,
)
from .l0_third_bsp import L0ThirdBspContext
from .l0_role_prefix import V9OpenRolePrefixIndex


STRUCTURAL_CHANNELS = frozenset({
    "immediate_strict_reverse",
    "delayed_strict_successor_confirmation",
    "completed_successor_chain",
    "terminal_pending_reverse_no_extreme",
})
POLICY = "rebound_absorbed_by_complete_legal_continuation_roles_v2"
_ENDPOINT_EPSILON = 1e-10  # Same endpoint arithmetic tolerance as the native solver.


def _plain_finite_number(value: Any) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except (OverflowError, ValueError):
        return False


class InternalReboundBoundaryGuard:
    """Rebuild each observation from the immutable source known at its frontier."""

    def __init__(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        physical_rows: Sequence[Mapping[str, Any]] | None = None,
    ) -> None:
        self.rows = list(rows)
        self.positions = {int(row["idx"]): position for position, row in enumerate(rows)}
        self.physical_rows = list(physical_rows) if physical_rows is not None else list(rows)
        self.physical_positions = {
            int(row["idx"]): position for position, row in enumerate(self.physical_rows)
        }
        self.cache: dict[tuple[int, int, int], dict[str, Any] | None] = {}
        self._confirmed_suffix_floor = len(self.rows)
        self._unconfirmed_suffixes: set[int] = set()
        self._endpoint_extrema: dict[tuple[bool, int, str], float] = {}
        self._endpoint_extrema_floor: dict[tuple[bool, str], int] = {}
        self._open_role_index: V9OpenRolePrefixIndex | None = None
        self._shared_open_role_supported: bool | None = None
        self._prefix_role_proof = None
        # These proofs belong to this exact immutable frontier.  In particular,
        # they are never carried into the next historical prefix: a new source
        # can make a formerly internal rebound independently complete.
        self._main_role_cache: dict[int, bytes] = {}
        self._main_role_cache_bytes = 0
        self._main_hard_cache: dict[int, bool] = {}
        self._reverse_role_counts: dict[tuple[int, int], int | None] = {}

    def _role_memo_allowed(self) -> bool:
        from .search_runtime import current_search_runtime

        # Keep unusual source objects and checkpointed searches on the native
        # evaluation path, just as the existing shared open-role index does.
        return self._shared_open_role_supported is True and current_search_runtime() is None

    def _main_continuation_roles(
        self, start: int, prefix: Sequence[Mapping[str, Any]], direction: str,
    ) -> dict[str, Any]:
        use_memo = self._role_memo_allowed()
        if use_memo:
            cached = self._main_role_cache.get(start)
            if cached is not None:
                # Every caller receives a detached role payload.  The cache is
                # not exposed through a returned observation or a later cut.
                return marshal.loads(cached)
        context = L0ThirdBspContext(prefix, protect_origin_prefix=True)

        def validate(centers: Sequence[Mapping[str, Any]]) -> list[str]:
            if not centers:
                return ["continuing_main_structure_has_no_observed_center"]
            payload = {"valid": True, "walk_direction": direction, "centers": list(centers)}
            events = context.events_for_role_payload(candidate_rows=prefix, role_payload=payload)
            returns = context.return_events_for_role_payload(candidate_rows=prefix, role_payload=payload)
            if any(event.get("requires_split") for event in events) or returns:
                return ["main_movement_has_mandatory_ending_event"]
            return []

        roles = _detect_complete_walk_internal_centers_v2(
            prefix, policy="ver9", preserve_non_extreme_front_members=True,
            interpretation_validator=validate, _open_role_observation=True,
        )
        if use_memo:
            try:
                encoded = marshal.dumps(roles, 4)
            except (TypeError, ValueError, OverflowError, RecursionError):
                pass
            else:
                limit = 4 * 1024 * 1024
                if len(encoded) <= limit:
                    while self._main_role_cache and (
                        len(self._main_role_cache) >= 256
                        or self._main_role_cache_bytes + len(encoded) > limit
                    ):
                        old_key = next(iter(self._main_role_cache))
                        self._main_role_cache_bytes -= len(self._main_role_cache.pop(old_key))
                    self._main_role_cache[start] = encoded
                    self._main_role_cache_bytes += len(encoded)
        return roles

    def _reverse_own_center_count(
        self, start: int, end: int, reverse: Sequence[Mapping[str, Any]],
    ) -> int | None:
        key = (start, end)
        use_memo = self._role_memo_allowed()
        if use_memo and key in self._reverse_role_counts:
            return self._reverse_role_counts[key]
        roles = _detect_complete_walk_internal_centers_v2(
            reverse, policy="ver9", preserve_non_extreme_front_members=True,
        )
        count = len(roles.get("centers") or []) if roles.get("valid") else None
        if use_memo:
            if len(self._reverse_role_counts) >= 4096:
                self._reverse_role_counts.pop(next(iter(self._reverse_role_counts)))
            self._reverse_role_counts[key] = count
        return count

    def _open_role_suffix_is_legal(
        self, start: int, prefix: Sequence[Mapping[str, Any]],
    ) -> bool:
        """Reuse source geometry for suffixes of this immutable guard input.

        The witness uses explicit [start, end] boundaries for every core,
        connector and member query. It cannot read an earlier source into
        the suffix's roles. Keep unusual Mapping/numeric inputs on the old
        standalone path so an unrelated malformed row cannot change when
        their exception is raised.
        """
        if self._shared_open_role_supported is None:
            from .classifier_candidate_graph_cache import _plain_cache_identity

            self._shared_open_role_supported = _plain_cache_identity(self.rows) and all(
                type(row) is dict
                and type(row.get("idx")) is int
                and all(
                    _plain_finite_number(row.get(key))
                    for key in ("p1", "p2", "low", "high")
                )
                and all(
                    row.get(key) is None or type(row[key]) is str
                    for key in ("direction", "dir")
                )
                and (
                    row.get("_v60_observation_explicit_source_fields") is None
                    or (
                        type(row["_v60_observation_explicit_source_fields"]) in (list, tuple)
                        and all(type(value) is str for value in row["_v60_observation_explicit_source_fields"])
                    )
                )
                for row in self.rows
            )
        if self._shared_open_role_supported:
            # Establish the original eligibility predicate first. Later
            # continuation/role checks also rely on this same verified flag.
            if self._prefix_role_proof is not None:
                proved = self._prefix_role_proof(start)
                if proved is not None:
                    return proved
            if self._open_role_index is None:
                self._open_role_index = V9OpenRolePrefixIndex(
                    self.rows, preserve_non_extreme_front_members=True,
                )
            return self._open_role_index.witness(start, len(self.rows) - 1) is None
        return V9OpenRolePrefixIndex(
            prefix, preserve_non_extreme_front_members=True,
        ).witness() is None

    def _confirmed_suffix(
        self, start: int, suffix: Sequence[Mapping[str, Any]],
    ) -> bool:
        if start >= self._confirmed_suffix_floor:
            return True
        if start in self._unconfirmed_suffixes:
            return False
        unchecked = max(0, self._confirmed_suffix_floor - start)
        confirmed = not any(
            suffix[offset].get("is_sure") is not True
            for offset in range(unchecked)
        )
        if confirmed:
            self._confirmed_suffix_floor = start
        else:
            self._unconfirmed_suffixes.add(start)
        return confirmed

    def _suffix_endpoint_extreme(
        self,
        rows: Sequence[Mapping[str, Any]],
        start: int,
        direction: str,
        *,
        physical: bool,
    ) -> float:
        key = (physical, start, direction)
        if key in self._endpoint_extrema:
            return self._endpoint_extrema[key]

        cache_lane = (physical, direction)
        cached_floor = self._endpoint_extrema_floor.get(cache_lane, len(rows))
        scan_stop = max(start, cached_floor)
        endpoints = [
            float(row[field])
            for row in rows[start:scan_stop]
            for field in ("p1", "p2")
        ]
        select = min if direction == "up" else max
        cached_extreme = self._endpoint_extrema.get(
            (physical, scan_stop, direction)
        )
        combined = endpoints + (
            [] if cached_extreme is None else [cached_extreme]
        )
        extreme = select(combined)
        self._endpoint_extrema[key] = extreme

        # NaN makes min/max order-dependent. Keep the exact result above for
        # this start and let other starts use their original forward scan.
        if any(value != value for value in endpoints):
            full_endpoints = [
                float(row[field])
                for row in rows[start:]
                for field in ("p1", "p2")
            ]
            extreme = select(full_endpoints)
            self._endpoint_extrema[key] = extreme
            return extreme

        suffix_extreme = cached_extreme
        for offset in range(scan_stop - 1, start - 1, -1):
            relative = offset - start
            row_extreme = select(
                endpoints[relative * 2], endpoints[relative * 2 + 1]
            )
            suffix_extreme = (
                row_extreme
                if suffix_extreme is None
                else select(row_extreme, suffix_extreme)
            )
            self._endpoint_extrema[(physical, offset, direction)] = suffix_extreme
        self._endpoint_extrema_floor[cache_lane] = min(cached_floor, start)
        return extreme

    def observation(
        self, candidate: Mapping[str, Any], witness: Mapping[str, Any] | None,
    ) -> dict[str, Any] | None:
        if not witness or witness.get("confirmation_channel") not in STRUCTURAL_CHANNELS:
            return None
        start = int(candidate["start_offset"])
        end = int(candidate["end_offset"])
        reverse_range = witness.get("reverse_structure_range") or []
        if len(reverse_range) != 2:
            return None
        reverse_start = self.positions.get(int(reverse_range[0]))
        reverse_end = self.positions.get(int(reverse_range[1]))
        if reverse_start != end + 1 or reverse_end is None:
            return None
        key = (start, end, reverse_end)
        if key not in self.cache:
            self.cache[key] = self._rebuild(start, end, reverse_end)
        return self.cache[key]

    def _rebuild(self, start: int, end: int, reverse_end: int) -> dict[str, Any] | None:
        reverse_count = reverse_end - end
        # The rebound may span several centers, connectors or a terminal
        # leave.  Nine-member and DD/GG rules belong to the joint role audit,
        # rather than an arbitrary cap on the number of reverse sources.
        if reverse_count < 3 or reverse_count % 2 == 0:
            return None
        # Absorption must remain legal through the currently known confirmed
        # frontier. A short A+B interpretation cannot hide a later known hard
        # conflict. No source beyond this classifier input is read or invented.
        prefix = self.rows[start:]
        reverse = self.rows[end + 1:reverse_end + 1]
        if not prefix or not self._confirmed_suffix(start, prefix):
            return None
        direction = str(self.rows[start].get("direction") or "")
        if direction not in {"up", "down"}:
            return None
        if str(reverse[0].get("direction")) == direction:
            return None
        origin = float(prefix[0]["p1"])
        has_unconfirmed_physical_tail = len(self.physical_rows) > len(self.rows)
        phys_start = (
            self.physical_positions.get(int(prefix[0]["idx"]))
            if has_unconfirmed_physical_tail
            else None
        )
        check_rows = self.physical_rows if phys_start is not None else self.rows
        check_start = phys_start if phys_start is not None else start
        endpoint_extreme = self._suffix_endpoint_extreme(
            check_rows,
            check_start,
            direction,
            physical=phys_start is not None,
        )
        if (direction == "up" and endpoint_extreme < origin - _ENDPOINT_EPSILON) or (
            direction == "down" and endpoint_extreme > origin + _ENDPOINT_EPSILON
        ):
            return None
        if not self._open_role_suffix_is_legal(start, prefix):
            return None
        reverse_center_count = self._reverse_own_center_count(end + 1, reverse_end, reverse)
        if reverse_center_count is None:
            return None
        indices = [int(row["idx"]) for row in prefix]
        relative_reverse = set(range(end + 1 - start, reverse_end + 1 - start))
        roles = self._main_continuation_roles(start, prefix, direction)
        if not roles.get("valid") or roles.get("protected_structure_violations"):
            return None
        centers = list(roles.get("centers") or [])
        role_by_offset = {int(r["relative_offset"]): r for r in roles.get("segment_roles") or []}
        if not centers or not relative_reverse <= role_by_offset.keys():
            return None
        selected = next((center for center in centers
                         if relative_reverse <= set(center["member_relative_offsets"])), None)
        absorption_kind = "single_center_members" if selected is not None else "joint_continuation_roles"
        display_center = selected or centers[0]
        use_memo = self._role_memo_allowed()
        if use_memo and start in self._main_hard_cache:
            hard_clean = self._main_hard_cache[start]
        else:
            hard_clean = _l0_v2_hard_structure_violations(
                {"segment_indices": indices}, segment_by_idx={int(r["idx"]): r for r in prefix},
                policy="ver9", role_payload=roles, _open_role_observation=True,
            ) == []
            if use_memo:
                self._main_hard_cache[start] = hard_clean
        if not hard_clean:
            return None
        return {
            "policy": POLICY,
            "main_candidate_range": [indices[0], int(self.rows[end]["idx"])],
            "reverse_candidate_range": [int(reverse[0]["idx"]), int(reverse[-1]["idx"])],
            "observed_source_range": [indices[0], indices[-1]],
            "boundary_decision_asof_seg_idx": indices[-1],
            "absorption_kind": absorption_kind,
            "reverse_own_center_count": reverse_center_count,
            "center_core": [indices[i] for i in display_center["core_relative_offsets"]],
            "center_members": [indices[i] for i in display_center["member_relative_offsets"]],
            "joint_centers": [{
                "core": [indices[i] for i in c["core_relative_offsets"]],
                "members": [indices[i] for i in c["member_relative_offsets"]],
                **{k: c[k] for k in ("zd", "zg", "dd", "gg")},
            } for c in centers],
            "reverse_role_assignment": [dict(role_by_offset[i], source_seg_idx=indices[i])
                                        for i in sorted(relative_reverse)],
            **{k: display_center[k] for k in ("zd", "zg", "dd", "gg")},
            "source_atoms_all_confirmed": True,
            "formal_completion": False,
            "formal_projection": False,
        }
