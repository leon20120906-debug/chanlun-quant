"""Exact incremental prefix replay acceleration for V70 earlier-extreme history.

Reuses the parent solver's already-constructed full-domain raw, Q0, V30, V47
and completion graphs across chronological prefix steps, and scans long
histories with a self-verifying sliding suffix window whose candidate V70 cuts
are always certified by an exact full-prefix replay at their decision frontier.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from typing import Any, Callable, Iterator, Mapping, Sequence

from .earlier_extreme_boundary import COMPLETION_CHANNEL, EPSILON, use_local_retired_proposals
from .earlier_extreme_history import (
    _digest_rows,
    _overlap,
    _possible_windows,
    _remember,
    _resume,
    current_prefix_only,
    history_replay_active,
)
from .internal_rebound_boundary import STRUCTURAL_CHANNELS
from .l0_role_prefix import V9OpenRolePrefixIndex
from .search_runtime import runtime_check


_V70_PREFIX_CONTEXT: ContextVar[V70PrefixContext | None] = ContextVar(
    "v70_incremental_prefix_context", default=None,
)
_V70_USE_FROZEN_COMPLETIONS: ContextVar[bool] = ContextVar(
    "v70_use_frozen_completions", default=False,
)
_V70_ALLOW_FULL_NATIVE: ContextVar[bool] = ContextVar(
    "v70_allow_full_native_reuse", default=False,
)


def _event_max_idx(event: Mapping[str, Any]) -> int:
    hi = -1
    for key in (
        "confirm_global_idx",
        "leave_global_idx",
        "cut_extreme_global_idx",
        "return_global_idx",
    ):
        val = event.get(key)
        if val is not None:
            iv = int(val)
            if iv > hi:
                hi = iv
    for value in event.get("center_core_global_indices") or ():
        iv = int(value)
        if iv > hi:
            hi = iv
    for value in event.get("center_member_global_indices") or ():
        iv = int(value)
        if iv > hi:
            hi = iv
    return hi


try:
    from ._candidate_binding import visible_events as _visible_events
except (ImportError, OSError):
    _visible_events = None
_NATIVE_EVENT_MAX = (_event_max_idx, _event_max_idx.__code__)


def _filter_events_through(
    events: Sequence[Mapping[str, Any]] | None,
    through_idx: int,
) -> list[dict[str, Any]]:
    if not events:
        return []
    if (_visible_events is not None and _event_max_idx is _NATIVE_EVENT_MAX[0]
            and _event_max_idx.__code__ is _NATIVE_EVENT_MAX[1]):
        kept = _visible_events(events, through_idx)
        if kept is not None:
            return kept
    kept: list[dict[str, Any]] = []
    for event in events:
        if _event_max_idx(event) > through_idx:
            continue
        kept.append(dict(event))
    return kept


def _shift_candidate(
    candidate: Mapping[str, Any],
    *,
    shift: int,
    through_idx: int,
    max_event_idx: int | None = None,
) -> dict[str, Any]:
    item = dict(candidate)
    item["start_offset"] = int(candidate["start_offset"]) - shift
    item["end_offset"] = int(candidate["end_offset"]) - shift
    evts = candidate.get("third_bsp_events")
    if evts:
        if max_event_idx is not None and max_event_idx <= through_idx:
            item["third_bsp_events"] = [dict(e) for e in evts]
        else:
            item["third_bsp_events"] = _filter_events_through(evts, through_idx)
    return item


class V70PrefixContext:
    """Read-only full-domain snapshot shared across one V70 history replay."""

    def __init__(
        self,
        *,
        domain: Sequence[Mapping[str, Any]],
        raw_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
        raw_diagnostics: Mapping[str, Any],
        q0_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
        qualified_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
        v30_witnesses: Mapping[tuple[int, int], Mapping[str, Any]],
        v47_boundaries: Mapping[tuple[int, int], Mapping[str, Any]],
        completed_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
        completion_confirmations: Mapping[tuple[int, int], Mapping[str, Any]],
        policy: str,
        protect_origin_prefix: bool,
        preserve_non_extreme_front_members: bool,
        head_start_filtered: bool,
        known_bsp_cut_ranges: Sequence[Sequence[int]] | None = None,
        head_prefix_rows: Sequence[Mapping[str, Any]] = (),
        head_prefix_raw_candidates: Mapping[int, Sequence[Mapping[str, Any]]] | None = None,
        unfiltered_domain_zero_raw: Sequence[Mapping[str, Any]] | None = None,
        allow_single_center_one_sided: bool = True,
        pre_barrier_snapshot: Mapping[str, Any] | None = None,
        shared_span_reasons_cache: dict[tuple[int, int, int], list[str]] | None = None,
        shared_full_tail_reasons_cache: dict[tuple[int, int, int, int, int, int], list[str]] | None = None,
    ) -> None:
        self.first_event_memo = None
        self.domain = tuple(domain)
        self.size = len(self.domain)
        self.indices = tuple(int(row["idx"]) for row in self.domain)
        self.pos_by_idx = {idx: pos for pos, idx in enumerate(self.indices)}
        self.raw_candidates = raw_candidates
        self.raw_diagnostics = dict(raw_diagnostics)
        self.head_prefix_rows = tuple(head_prefix_rows)
        self.head_prefix_indices = tuple(
            int(row["idx"]) for row in self.head_prefix_rows
        )
        self.head_prefix_raw_candidates = (
            dict(head_prefix_raw_candidates)
            if head_prefix_raw_candidates is not None
            else {}
        )
        self.unfiltered_domain_zero_raw = (
            tuple(unfiltered_domain_zero_raw)
            if unfiltered_domain_zero_raw is not None
            else None
        )
        self.q0_candidates = q0_candidates
        self.qualified_candidates = qualified_candidates
        self.v30_witnesses = v30_witnesses
        qual_edge_keys: set[tuple[int, int, str]] = {
            (int(s), int(c["end_offset"]), str(c.get("direction") or ""))
            for s, opts in qualified_candidates.items()
            for c in opts
        }
        q0_edge_keys: set[tuple[int, int, str]] = {
            (int(s), int(c["end_offset"]), str(c.get("direction") or ""))
            for s, opts in q0_candidates.items()
            for c in opts
        }
        # Q0 edges eliminated only by a later V30-qualified 3-seg candidate.
        # In a shorter prefix where that V30 candidate is not yet qualified,
        # these Q0 edges resurrect.
        self.q0_killed_by_v30: tuple[tuple[int, int, Mapping[str, Any]], ...] = tuple(
            sorted(
                (
                    (int(s), int(c["end_offset"]), c)
                    for s, opts in q0_candidates.items()
                    for c in opts
                    if (int(s), int(c["end_offset"]), str(c.get("direction") or ""))
                    not in qual_edge_keys
                ),
                key=lambda item: (-item[0], item[1]),
            )
        )
        self.raw_three_seg_non_q0: dict[int, tuple[Mapping[str, Any], ...]] = {}
        for s, opts in raw_candidates.items():
            si = int(s)
            three = tuple(
                c
                for c in opts
                if int(c["end_offset"]) - si + 1 == 3
                and (si, int(c["end_offset"]), str(c.get("direction") or ""))
                not in q0_edge_keys
                and not any(
                    self.domain[k].get("is_sure") is False
                    for k in range(si, int(c["end_offset"]) + 1)
                )
            )
            if three:
                self.raw_three_seg_non_q0[si] = three
        self.policy = str(policy)
        self.protect_origin_prefix = bool(protect_origin_prefix)
        self.head_start_filtered = bool(head_start_filtered)
        self.allow_single_center_one_sided = bool(allow_single_center_one_sided)
        from .formal_center_crossing_completion import _BoundedRoleMemo

        # Content-bound role and span-reason memos strictly owned by this
        # V70PrefixContext instance (production and independent auditor never
        # share instances).
        self.shared_bounded_role_memo = _BoundedRoleMemo()
        self.shared_span_reasons_cache: dict[tuple[int, int, int], list[str]] = (
            shared_span_reasons_cache if shared_span_reasons_cache is not None else {}
        )
        self.shared_full_tail_reasons_cache: dict[
            tuple[int, int, int, int, int, int], list[str]
        ] = (
            shared_full_tail_reasons_cache
            if shared_full_tail_reasons_cache is not None
            else {}
        )
        self.known_bsp_cut_ranges: frozenset[tuple[int, int]] | None = (
            None
            if known_bsp_cut_ranges is None
            else frozenset(
                (int(item[0]), int(item[1]))
                for item in known_bsp_cut_ranges
                if len(item) == 2
            )
        )

        # V47 member-overlap and entry-tail boundaries are source-bound to
        # their confirmation_effective_seg_idx and stay valid for through >= eff.
        self.pure_v47_boundaries: dict[tuple[int, int], tuple[int, dict[str, Any]]] = {
            (int(edge[0]), int(edge[1])): (
                int(
                    witness.get("confirmation_effective_seg_idx")
                    or witness.get("return_global_idx")
                    or 0
                ),
                dict(witness),
            )
            for edge, witness in v47_boundaries.items()
            if str(witness.get("confirmation_channel") or "")
            == "origin_prefix_third_bsp_member_overlap_completion"
        }
        self.entry_tail_boundaries: dict[tuple[int, int], tuple[int, dict[str, Any]]] = {
            (int(edge[0]), int(edge[1])): (
                int(witness.get("confirmation_effective_seg_idx") or 0),
                dict(witness),
            )
            for edge, witness in v47_boundaries.items()
            if str(witness.get("confirmation_channel") or "")
            == "entry_tail_reference_third_bsp"
        }

        has_pre_barrier = bool(
            pre_barrier_snapshot is not None
            and pre_barrier_snapshot.get("ready") is True
        )
        self.has_pre_barrier_snapshot = has_pre_barrier
        src_completed = (
            pre_barrier_snapshot["completed"]
            if has_pre_barrier
            else completed_candidates
        )
        src_confirmations = (
            pre_barrier_snapshot["confirmations"]
            if has_pre_barrier
            else completion_confirmations
        )
        self.completed_by_edge: dict[tuple[int, int], dict[str, Any]] = {
            (int(start), int(cand["end_offset"]) + 1): dict(cand)
            for start, opts in src_completed.items()
            for cand in opts
        }
        self.confirmations: dict[tuple[int, int], dict[str, Any]] = {
            (int(edge[0]), int(edge[1])): dict(witness)
            for edge, witness in src_confirmations.items()
        }

        def _witness_avail_idx(witness: Mapping[str, Any]) -> int:
            eff = int(witness.get("confirmation_effective_seg_idx") or 0)
            rr = witness.get("reverse_structure_range") or ()
            rr_end = int(rr[1]) if len(rr) == 2 else 0
            ret = int(witness.get("return_global_idx") or 0)
            root_r = witness.get("confirmation_root_range") or ()
            root_end = int(root_r[1]) if len(root_r) == 2 else 0
            return max(eff, rr_end, ret, root_end)

        self.rooted_by_edge: dict[tuple[int, int], tuple[int, dict[str, Any]]] = {}
        self.legacy_by_edge: dict[tuple[int, int], tuple[int, dict[str, Any]]] = {}
        self.v66_rooted_by_edge: dict[tuple[int, int], tuple[int, dict[str, Any]]] = {}
        self.v66_legacy_by_edge: dict[tuple[int, int], tuple[int, dict[str, Any]]] = {}
        self.cross_boundary_by_edge: dict[
            tuple[int, int], tuple[int, dict[str, Any], dict[str, Any]]
        ] = {}
        if has_pre_barrier and pre_barrier_snapshot is not None:
            for src_key, target_map in (
                ("rooted_completion_map", self.rooted_by_edge),
                ("legacy_strict_confirmation_map", self.legacy_by_edge),
                ("v66_rooted_completion_map", self.v66_rooted_by_edge),
                ("v66_legacy_strict_confirmation_map", self.v66_legacy_by_edge),
            ):
                for edge, witness in (pre_barrier_snapshot.get(src_key) or {}).items():
                    ek = (int(edge[0]), int(edge[1]))
                    target_map[ek] = (_witness_avail_idx(witness), dict(witness))
            for edge, (cb_cand, cb_w) in (
                pre_barrier_snapshot.get("cross_boundary_options") or {}
            ).items():
                ek = (int(edge[0]), int(edge[1]))
                cb_avail = max(
                    _witness_avail_idx(cb_w),
                    int(cb_w.get("evidence_confirmation_asof_seg_idx") or 0),
                    int(cb_w.get("boundary_decision_asof_seg_idx") or 0),
                )
                self.cross_boundary_by_edge[ek] = (cb_avail, dict(cb_cand), dict(cb_w))

        max_edge_len = 0
        max_rev_len_at = [0] * (self.size + 1)
        for start, opts in raw_candidates.items():
            s = int(start)
            longest = 0
            for cand in opts:
                span = int(cand["end_offset"]) + 1 - s
                if span > longest:
                    longest = span
                if span > max_edge_len:
                    max_edge_len = span
            if 0 <= s <= self.size:
                max_rev_len_at[s] = longest
        self.max_edge_len = max_edge_len
        self.max_rev_len_at = max_rev_len_at

        # Precompute earliest exclusive `through` where open-role suffix breaks
        # and where InternalReboundBoundaryGuard is permanently None.
        open_idx = V9OpenRolePrefixIndex(
            self.domain,
            preserve_non_extreme_front_members=bool(preserve_non_extreme_front_members),
        )
        rebound_dead = [self.size + 1] * (self.size + 1)
        open_dead = [self.size + 1] * (self.size + 1)
        for s in range(self.size):
            direction = str(self.domain[s].get("direction") or "")
            origin = float(self.domain[s]["p1"])
            r_dead = self.size + 1
            o_dead = self.size + 1
            for t in range(s + 1, self.size):
                if r_dead > self.size:
                    p1 = float(self.domain[t]["p1"])
                    p2 = float(self.domain[t]["p2"])
                    if (
                        direction == "up"
                        and (p1 < origin - EPSILON or p2 < origin - EPSILON)
                    ) or (
                        direction == "down"
                        and (p1 > origin + EPSILON or p2 > origin + EPSILON)
                    ):
                        r_dead = t + 1
                if o_dead > self.size and open_idx.witness(s, t) is not None:
                    o_dead = t + 1
                    if r_dead > self.size:
                        r_dead = t + 1
                if r_dead <= self.size and o_dead <= self.size:
                    break
            rebound_dead[s] = r_dead
            open_dead[s] = o_dead
        self.rebound_dead_at = rebound_dead
        self.open_role_dead_at = open_dead
        # Each actual query through the *first* failure was evaluated above.
        # Later prefixes have no receipt, even if a failure looks permanent.
        # Bind those observations to an immutable typed snapshot, independent
        # of subsequent mutations to the row dictionaries.
        self._open_role_observations = None
        if preserve_non_extreme_front_members and 0 < self.size <= 12288:
            from .v70_local_evidence import seal_role_rows
            snapshot = seal_role_rows(self.domain)
            if snapshot is not None:
                # Keep only geometry/prefix sums. No witness, extension
                # decision or role search from a later time can be consumed.
                import marshal
                open_idx.rows = [marshal.loads(row) for row in snapshot]
                open_idx.cache.clear()
                open_idx._v33_cache.clear()
                open_idx._core_exts.clear()
                open_idx._core_ext_complete.clear()
                self._open_role_observations = (snapshot, tuple(open_dead), open_idx)

        # Precompute earliest non-frontier confirmation index for each completed edge.
        self.edge_base_avail_idx: dict[tuple[int, int], int] = {}
        self.edge_is_terminal_only: set[tuple[int, int]] = set()
        terminal_or_tail_channels = {
            "terminal_pending_reverse_no_extreme",
            "terminal_reverse_third_bsp_pending",
            "terminal_short_reverse_origin_break",
            "unabsorbable_continuation_successor_completion",
            "reverse_prefix_predecessor_completion",
        }
        if not has_pre_barrier:
            terminal_or_tail_channels.add("cross_boundary_reference_third_bsp")
        for edge, witness in self.confirmations.items():
            channel = str(witness.get("confirmation_channel") or "")
            comp_cand_meta = self.completed_by_edge.get(edge)
            if (
                channel in terminal_or_tail_channels
                or witness.get("independent_predecessor_required") is True
                or (
                    comp_cand_meta is not None
                    and comp_cand_meta.get("partition_endpoint_status")
                    == "three_segment_terminal_extreme_soft"
                )
            ):
                self.edge_is_terminal_only.add(edge)
                continue
            self.edge_base_avail_idx[edge] = _witness_avail_idx(witness)

    def match_sub_domain(
        self, sub_domain: Sequence[Mapping[str, Any]],
    ) -> tuple[int, int] | None:
        n = len(sub_domain)
        if n == 0 or n > self.size:
            return None
        first_idx = int(sub_domain[0]["idx"])
        base = self.pos_by_idx.get(first_idx)
        if base is None or base + n > self.size:
            return None
        last_idx = int(sub_domain[-1]["idx"])
        if self.indices[base + n - 1] != last_idx:
            return None
        if sub_domain[0] is self.domain[base] and sub_domain[-1] is self.domain[base + n - 1]:
            return base, base + n
        for offset in range(n):
            if int(sub_domain[offset]["idx"]) != self.indices[base + offset]:
                return None
        return base, base + n

    def slice_raw_graph(
        self, base: int, through: int,
    ) -> tuple[dict[int, list[dict[str, Any]]], dict[str, Any]]:
        through_idx = self.indices[through - 1]
        end_limit = through - 1
        sliced: dict[int, list[dict[str, Any]]] = {}
        for s in range(base, through):
            opts = self.raw_candidates.get(s)
            if not opts:
                continue
            kept = [
                _shift_candidate(cand, shift=base, through_idx=through_idx)
                for cand in opts
                if int(cand["end_offset"]) <= end_limit
            ]
            if kept:
                sliced[s - base] = kept
        return sliced, dict(self.raw_diagnostics)

    def slice_raw_graph_for_rows(
        self, sub_rows: Sequence[Mapping[str, Any]],
    ) -> tuple[dict[int, list[dict[str, Any]]], dict[str, Any]] | None:
        """Slice raw candidates for either a domain slice or a pre-anchor prefix."""
        span = self.match_sub_domain(sub_rows)
        if span is not None:
            return self.slice_raw_graph(span[0], span[1])
        head_len = len(self.head_prefix_rows)
        if not head_len or not self.head_prefix_raw_candidates or not sub_rows:
            return None
        first_idx = int(sub_rows[0]["idx"])
        h_pos = None
        for idx_pos, h_idx in enumerate(self.head_prefix_indices):
            if h_idx == first_idx:
                h_pos = idx_pos
                break
        if h_pos is None:
            return None
        head_take = head_len - h_pos
        n = len(sub_rows)
        if n <= head_take:
            return None
        dom_len = n - head_take
        if dom_len > self.size:
            return None
        if int(sub_rows[-1]["idx"]) != self.indices[dom_len - 1]:
            return None
        for offset in range(head_take):
            if int(sub_rows[offset]["idx"]) != self.head_prefix_indices[h_pos + offset]:
                return None
        for offset in range(dom_len):
            if int(sub_rows[head_take + offset]["idx"]) != self.indices[offset]:
                return None
        through_idx = self.indices[dom_len - 1]
        full_end_limit = h_pos + n - 1
        sliced: dict[int, list[dict[str, Any]]] = {}
        for orig_s in range(h_pos, head_len):
            opts = self.head_prefix_raw_candidates.get(orig_s)
            if not opts:
                continue
            kept = [
                _shift_candidate(cand, shift=h_pos, through_idx=through_idx)
                for cand in opts
                if int(cand["end_offset"]) <= full_end_limit
            ]
            if kept:
                sliced[orig_s - h_pos] = kept
        dom_end_limit = dom_len - 1
        for dom_s in range(0, dom_len):
            opts = (
                self.unfiltered_domain_zero_raw
                if dom_s == 0 and self.unfiltered_domain_zero_raw is not None
                else self.raw_candidates.get(dom_s)
            )
            if not opts:
                continue
            kept = [
                _shift_candidate(cand, shift=-head_take, through_idx=through_idx)
                for cand in opts
                if int(cand["end_offset"]) <= dom_end_limit
            ]
            if kept:
                sliced[head_take + dom_s] = kept
        return sliced, dict(self.raw_diagnostics)

    def slice_qualification(
        self, base: int, through: int,
    ) -> tuple[
        dict[int, list[dict[str, Any]]],
        dict[int, list[dict[str, Any]]],
        dict[tuple[int, int], dict[str, Any]],
    ]:
        through_idx = self.indices[through - 1]
        end_limit = through - 1
        q0_sliced: dict[int, list[dict[str, Any]]] = {}
        q0_edges: set[tuple[int, int]] = set()
        for s in range(base, through):
            opts = self.q0_candidates.get(s)
            if not opts:
                continue
            kept = []
            for cand in opts:
                eo = int(cand["end_offset"])
                if eo <= end_limit:
                    shifted = _shift_candidate(cand, shift=base, through_idx=through_idx)
                    kept.append(shifted)
                    q0_edges.add((s, eo + 1))
            if kept:
                q0_sliced[s - base] = kept

        qual_sliced: dict[int, list[dict[str, Any]]] = {}
        v30_w_sliced: dict[tuple[int, int], dict[str, Any]] = {}
        dropped_v30: list[tuple[int, int, Mapping[str, Any]]] = []
        for s in range(base, through):
            opts = self.qualified_candidates.get(s)
            if not opts:
                continue
            kept = []
            for cand in opts:
                eo = int(cand["end_offset"])
                if eo > end_limit:
                    continue
                edge_g = (s, eo + 1)
                if cand.get("qualified_by_strict_successor") is True and edge_g not in q0_edges:
                    witness = self.v30_witnesses.get(edge_g)
                    if witness is None:
                        continue
                    qual_eff = witness.get("qualification_effective_seg_idx")
                    if qual_eff is None:
                        qual_eff = witness.get("confirmation_effective_seg_idx")
                    if qual_eff is None:
                        rr = witness.get("reverse_structure_range") or ()
                        qual_eff = rr[1] if len(rr) == 2 else None
                    if qual_eff is None or int(qual_eff) > through_idx:
                        dropped_v30.append((s, eo, cand))
                        continue
                    local_edge = (s - base, eo + 1 - base)
                    shifted_w = dict(witness)
                    if "start_offset" in shifted_w:
                        shifted_w["start_offset"] = int(shifted_w["start_offset"]) - base
                    if "end_offset" in shifted_w:
                        shifted_w["end_offset"] = int(shifted_w["end_offset"]) - base
                    v30_w_sliced[local_edge] = shifted_w
                kept.append(_shift_candidate(cand, shift=base, through_idx=through_idx))
            if kept:
                qual_sliced[s - base] = kept

        if dropped_v30:
            from .l0_whole_priority import (
                _reverse_origin_witness_from_graph,
                _v32_completed_successor_chain_witness,
                _v32_rooted_immediate_confirmation_witness,
                _v32_three_seg_qualification_witness,
            )

            domain_slice = self.domain[base:through]
            local_q0_keys = {
                (ls, int(c["end_offset"]) + 1, str(c.get("direction") or ""))
                for ls, opts in q0_sliced.items()
                for c in opts
            }
            # Determine exact suffix [repair_start, through) that could be
            # affected by dropped V30 witnesses, resurrected Q0 edges, or
            # newly chained 3-seg qualifications.
            repair_start = min(s for s, _, _ in dropped_v30)
            while True:
                prev_start = repair_start
                for s, eo, _ in self.q0_killed_by_v30:
                    if base <= s < repair_start and eo <= end_limit and eo + 1 > repair_start:
                        repair_start = s
                while (
                    repair_start - 3 >= base
                    and (repair_start - 3) in self.raw_three_seg_non_q0
                ):
                    repair_start -= 3
                if repair_start == prev_start:
                    break

            # Rebuild [repair_start, through) with exact right-to-left V30 logic
            # (including rooted_completion_witnesses for arbitrary-depth chains).
            local_repair_start = repair_start - base
            local_len = through - base
            for ls in range(local_repair_start, local_len):
                qual_sliced.pop(ls, None)
            for edge_k in [
                k for k in v30_w_sliced if k[0] >= local_repair_start
            ]:
                del v30_w_sliced[edge_k]

            q0_by_local_start_end: dict[tuple[int, int, str], dict[str, Any]] = {
                (ls, int(c["end_offset"]), str(c.get("direction") or "")): c
                for ls, opts in q0_sliced.items()
                if ls >= local_repair_start
                for c in opts
            }
            rooted_local: dict[tuple[int, int], dict[str, Any]] = {}
            for s in range(through - 1, repair_start - 1, -1):
                ls = s - base
                cand_list: list[tuple[int, bool, dict[str, Any]]] = []
                seen_keys: set[tuple[int, str]] = set()
                for c in q0_sliced.get(ls, ()):
                    le = int(c["end_offset"])
                    key = (le, str(c.get("direction") or ""))
                    if key not in seen_keys:
                        seen_keys.add(key)
                        cand_list.append((le, True, c))
                for raw_c in self.raw_three_seg_non_q0.get(s, ()):
                    eo = int(raw_c["end_offset"])
                    if eo > end_limit:
                        continue
                    le = eo - base
                    key = (le, str(raw_c.get("direction") or ""))
                    if key not in seen_keys:
                        seen_keys.add(key)
                        cand_list.append(
                            (
                                le,
                                False,
                                _shift_candidate(
                                    raw_c, shift=base, through_idx=through_idx
                                ),
                            )
                        )
                cand_list.sort(key=lambda item: item[0])
                for le, is_q0, cand in cand_list:
                    edge_l = (ls, le + 1)
                    q_witness = None
                    if not is_q0:
                        rev_start = le + 1
                        surviving_rev = [
                            v
                            for v in qual_sliced.get(rev_start, ())
                            if (
                                rev_start,
                                int(v["end_offset"]) + 1,
                                str(v.get("direction") or ""),
                            )
                            in local_q0_keys
                        ]
                        strict_c = (
                            _v32_rooted_immediate_confirmation_witness(
                                domain_slice,
                                {rev_start: surviving_rev},
                                cand,
                            )
                            if surviving_rev
                            else None
                        )
                        if strict_c is None:
                            strict_c = _v32_completed_successor_chain_witness(
                                domain_slice,
                                qual_sliced,
                                cand,
                                rooted_local,
                            )
                        if strict_c is None:
                            continue
                        q_witness = _v32_three_seg_qualification_witness(
                            domain_slice, cand, strict_c
                        )
                    if (
                        _reverse_origin_witness_from_graph(
                            domain_slice, qual_sliced, ls, le
                        )
                        is not None
                    ):
                        continue
                    admitted = dict(cand)
                    if q_witness is not None:
                        admitted.update(
                            {
                                "qualified_by_strict_successor": True,
                                "terminal_endpoint_qualified": False,
                                "three_seg_strict_successor_qualification_witness": dict(
                                    q_witness
                                ),
                            }
                        )
                        v30_w_sliced[edge_l] = dict(q_witness)
                    qual_sliced.setdefault(ls, []).append(admitted)
                    rooted_w = q_witness
                    if rooted_w is None:
                        rev_start = le + 1
                        surviving_rev = [
                            v
                            for v in qual_sliced.get(rev_start, ())
                            if (
                                rev_start,
                                int(v["end_offset"]) + 1,
                                str(v.get("direction") or ""),
                            )
                            in local_q0_keys
                        ]
                        rooted_w = (
                            _v32_rooted_immediate_confirmation_witness(
                                domain_slice,
                                {rev_start: surviving_rev},
                                admitted,
                            )
                            if surviving_rev
                            else None
                        )
                        if rooted_w is None:
                            rooted_w = _v32_completed_successor_chain_witness(
                                domain_slice,
                                qual_sliced,
                                admitted,
                                rooted_local,
                            )
                    if rooted_w is not None:
                        rooted_local[edge_l] = dict(rooted_w)
                if ls in qual_sliced:
                    qual_sliced[ls].sort(key=lambda c: int(c["end_offset"]))
        return q0_sliced, qual_sliced, v30_w_sliced

    def _build_frozen_completions_reference(
        self, base: int, through: int,
    ) -> tuple[
        dict[tuple[int, int], tuple[dict[str, Any], dict[str, Any]] | None],
        dict[tuple[int, int], dict[str, Any]],
        dict[str, Any] | None,
    ]:
        """Return safe O(1) pre-barrier completion proofs plus V66 auxiliary maps."""
        through_idx = self.indices[through - 1]
        frozen_edges: dict[tuple[int, int], tuple[dict[str, Any], dict[str, Any]] | None] = {}
        frozen_v47: dict[tuple[int, int], dict[str, Any]] = {}
        use_aux = self.has_pre_barrier_snapshot
        frozen_rooted: dict[tuple[int, int], dict[str, Any]] = {}
        frozen_legacy: dict[tuple[int, int], dict[str, Any]] = {}
        frozen_v66_rooted: dict[tuple[int, int], dict[str, Any]] = {}
        frozen_v66_legacy: dict[tuple[int, int], dict[str, Any]] = {}
        frozen_cross_boundary: dict[tuple[int, int], tuple[dict[str, Any], dict[str, Any]]] = {}
        uncompleted_safe_margin = max(self.max_edge_len + 4, 24)

        def _adjust_structural(witness: Mapping[str, Any]) -> dict[str, Any]:
            w = dict(witness)
            if str(w.get("confirmation_channel") or "") in STRUCTURAL_CHANNELS:
                w["boundary_decision_asof_seg_idx"] = through_idx
                w["evidence_confirmation_asof_seg_idx"] = max(
                    through_idx,
                    int(w.get("confirmation_effective_seg_idx") or 0),
                )
            return w

        for s in range(base, through):
            opts = self.qualified_candidates.get(s)
            if not opts:
                continue
            r_dead = self.rebound_dead_at[s]
            for cand in opts:
                eo = int(cand["end_offset"])
                e = eo + 1
                if e > through:
                    continue
                edge_g = (s, e)
                local_edge = (s - base, e - base)
                v47_w = self.pure_v47_boundaries.get(edge_g)
                if v47_w is not None and v47_w[0] <= through_idx:
                    frozen_v47[local_edge] = dict(v47_w[1])
                else:
                    et = self.entry_tail_boundaries.get(edge_g)
                    if et is not None and et[0] <= through_idx:
                        frozen_v47[local_edge] = dict(et[1])

                if through < r_dead:
                    continue
                if through <= e + self.max_rev_len_at[e]:
                    continue
                if through < self.open_role_dead_at[e]:
                    continue

                if use_aux:
                    cb_entry = self.cross_boundary_by_edge.get(edge_g)
                    if cb_entry is not None and cb_entry[0] > through_idx:
                        continue
                    r_entry = self.rooted_by_edge.get(edge_g)
                    if r_entry is not None and r_entry[0] > through_idx:
                        continue
                    l_entry = self.legacy_by_edge.get(edge_g)
                    if l_entry is not None and l_entry[0] > through_idx:
                        continue
                    vr_entry = self.v66_rooted_by_edge.get(edge_g)
                    if vr_entry is not None and vr_entry[0] > through_idx:
                        continue
                    vl_entry = self.v66_legacy_by_edge.get(edge_g)
                    if vl_entry is not None and vl_entry[0] > through_idx:
                        continue

                comp_cand = self.completed_by_edge.get(edge_g)
                froze_this = False
                if comp_cand is not None and edge_g not in self.edge_is_terminal_only:
                    base_avail = self.edge_base_avail_idx.get(edge_g)
                    if base_avail is not None and base_avail <= through_idx:
                        witness = _adjust_structural(self.confirmations[edge_g])
                        shifted = _shift_candidate(comp_cand, shift=base, through_idx=through_idx)
                        frozen_edges[local_edge] = (shifted, witness)
                        froze_this = True
                elif (
                    comp_cand is None
                    and edge_g not in self.edge_is_terminal_only
                    and (through - e) > uncompleted_safe_margin
                ):
                    frozen_edges[local_edge] = None
                    froze_this = True

                if froze_this and use_aux:
                    if r_entry is not None:
                        frozen_rooted[local_edge] = _adjust_structural(r_entry[1])
                    if l_entry is not None:
                        frozen_legacy[local_edge] = _adjust_structural(l_entry[1])
                    if vr_entry is not None:
                        frozen_v66_rooted[local_edge] = _adjust_structural(vr_entry[1])
                    if vl_entry is not None:
                        frozen_v66_legacy[local_edge] = _adjust_structural(vl_entry[1])
                    if cb_entry is not None:
                        cb_shifted = _shift_candidate(
                            cb_entry[1], shift=base, through_idx=through_idx
                        )
                        frozen_cross_boundary[local_edge] = (
                            cb_shifted,
                            dict(cb_entry[2]),
                        )

        frozen_aux: dict[str, Any] | None = (
            {
                "rooted": frozen_rooted,
                "legacy": frozen_legacy,
                "v66_rooted": frozen_v66_rooted,
                "v66_legacy": frozen_v66_legacy,
                "cross_boundary": frozen_cross_boundary,
                "shared_span_reasons_cache": self.shared_span_reasons_cache,
                "shared_full_tail_reasons_cache": self.shared_full_tail_reasons_cache,
            }
            if use_aux
            else {
                "shared_span_reasons_cache": self.shared_span_reasons_cache,
                "shared_full_tail_reasons_cache": self.shared_full_tail_reasons_cache,
            }
        )
        return frozen_edges, frozen_v47, frozen_aux

    def build_frozen_completions_with_aux(self, base: int, through: int):
        from .v70_frozen_frontier import FrozenFrontier
        if not 0 <= base < through <= len(self.indices):
            return self._build_frozen_completions_reference(base, through)
        book = getattr(self, "_frozen_frontier", None)
        if book is None:
            book = self._frozen_frontier = FrozenFrontier(self)
        return book.materialize(base, through)

    def build_frozen_completions(
        self, base: int, through: int,
    ) -> tuple[
        dict[tuple[int, int], tuple[dict[str, Any], dict[str, Any]] | None],
        dict[tuple[int, int], dict[str, Any]],
    ]:
        """Return safe O(1) completion proofs for edges unaffected by the live tail."""
        frozen_edges, frozen_v47, _aux = self.build_frozen_completions_with_aux(
            base, through
        )
        return frozen_edges, frozen_v47


@contextmanager
def use_v70_prefix_context(
    ctx: V70PrefixContext,
    *,
    use_frozen_completions: bool = True,
    allow_full_native: bool = False,
) -> Iterator[V70PrefixContext]:
    t1 = _V70_PREFIX_CONTEXT.set(ctx)
    t2 = _V70_USE_FROZEN_COMPLETIONS.set(bool(use_frozen_completions))
    t3 = _V70_ALLOW_FULL_NATIVE.set(bool(allow_full_native))
    try:
        yield ctx
    finally:
        _V70_ALLOW_FULL_NATIVE.reset(t3)
        _V70_USE_FROZEN_COMPLETIONS.reset(t2)
        _V70_PREFIX_CONTEXT.reset(t1)


def active_v70_prefix_context() -> V70PrefixContext | None:
    return _V70_PREFIX_CONTEXT.get()


def v70_frozen_completions_enabled() -> bool:
    return _V70_USE_FROZEN_COMPLETIONS.get()


def v70_full_native_reuse_enabled() -> bool:
    return _V70_ALLOW_FULL_NATIVE.get()


def _valid_addition(
    item: Mapping[str, Any],
    *,
    domain: Sequence[Mapping[str, Any]],
    through: int,
    window_start: int,
    occupied: Sequence[tuple[int, int]],
    protected: Sequence[tuple[int, int]],
) -> tuple[int, int] | None:
    left = tuple(item["left_edge"])
    right = tuple(item["right_edge"])
    outer = (int(left[0]), int(right[1]))
    if outer[0] < window_start or int(left[1]) != int(right[0]) or outer[1] > through:
        return None
    if any(_overlap(outer, edge) for edge in occupied):
        return None
    witness = item["witness"]
    first_idx = int(domain[outer[0]]["idx"])
    last_idx = int(domain[outer[1] - 1]["idx"])
    if (
        witness.get("confirmation_channel") != COMPLETION_CHANNEL
        or witness.get("boundary_decision_asof_seg_idx") != int(domain[through - 1]["idx"])
        or list(witness.get("native_pair_range") or ()) != [first_idx, last_idx]
        or any(first_idx <= b and a <= last_idx for a, b in protected)
    ):
        return None
    return outer


def _coalesce_suffix_edges(
    current_edges: Sequence[tuple[int, int, bool]],
    anchor_idx: int,
    local_edges: Sequence[tuple[int, int, bool]],
    *,
    through: int,
    max_edge_len: int,
) -> list[tuple[int, int, bool]] | None:
    """Verify local suffix merges cleanly onto the tracked prefix path."""
    if not local_edges:
        return None
    cutoff = through - max(max_edge_len + 4, 16)
    prefix_index: dict[tuple[int, int, bool], int] = {
        edge: idx
        for idx in range(anchor_idx, len(current_edges))
        for edge in (current_edges[idx],)
        if edge[2] and edge[0] < cutoff
    }
    for local_i, edge in enumerate(local_edges):
        if edge[2] and edge in prefix_index:
            merge_i = prefix_index[edge]
            return list(current_edges[:merge_i]) + list(local_edges[local_i:])
    return None


def scan_v70_retained_pairs(
    domain: Sequence[Mapping[str, Any]],
    *,
    ctx: V70PrefixContext,
    run_prefix_replay: Callable[[int, int, Sequence[Mapping[str, Any]], bool], dict[str, Any]],
    protected_ranges: Sequence[Sequence[int]] = (),
    window_start: int = 0,
    cache_scope: Any = None,
) -> list[dict[str, Any]]:
    """Fast exact V70 history replay with self-verifying sliding suffix window.

    ``run_prefix_replay(win_start, through, prior_locked, use_frozen)`` returns:
      {"selected_additions": [...], "selected_edges": [(s, e, is_walk), ...]}
    in ``domain`` coordinates.
    """
    if history_replay_active() or len(domain) <= window_start + 11:
        return []
    protected = tuple((int(a), int(b)) for a, b in protected_ranges)
    windows = [
        (a, b) for a, b in _possible_windows(domain, window_start)
        if not any(
            int(domain[a]["idx"]) <= end and start <= int(domain[b - 1]["idx"])
            for start, end in protected
        )
    ]
    if not windows:
        return []

    digests = list(_digest_rows(domain)) if cache_scope is not None else [None] * len(domain)
    previous, locked = _resume(cache_scope, digests)
    occupied = [(int(item["left_edge"][0]), int(item["right_edge"][1])) for item in locked]

    def earliest_unlocked_decision() -> int:
        return min(
            (
                window[1] + 3
                for window in windows
                if not any(_overlap(window, edge) for edge in occupied)
            ),
            default=len(domain),
        )

    earliest = earliest_unlocked_decision()
    start_through = max(previous + 1, window_start + 11)
    if start_through >= len(domain):
        _remember(cache_scope, digests[-2], locked)
        return sorted(locked, key=lambda item: item["left_edge"][0])

    # Small histories run direct exact full-prefix replay on every step (still
    # reusing sliced raw/Q0/V30 graphs and V68 BSP memo).
    win_size = max(2 * ctx.max_edge_len + 24, 80)
    max_sticky_span = win_size + 48
    use_sliding = (len(domain) - window_start) > (win_size + 24)
    current_edges: list[tuple[int, int, bool]] = []
    sticky_win_start: int | None = None
    bad_left_anchors: set[int] = set()
    # (outer_start, left_end, outer_end) triples proposed by a localized window
    # where exact ws=0 replay proved the native path does not even contain a
    # walk pair spanning (outer_start, outer_end).
    diverged_rejected_pairs: set[tuple[int, int, int]] = set()
    retired_local_proposals: set[tuple[int, int, int, int]] = set()

    def accept_certified(additions: Sequence[Mapping[str, Any]], through: int) -> bool:
        added = False
        for item in additions:
            outer = _valid_addition(
                item,
                domain=domain,
                through=through,
                window_start=window_start,
                occupied=occupied,
                protected=protected,
            )
            if outer is None:
                continue
            occupied.append(outer)
            locked.append(deepcopy(dict(item)))
            added = True
        return added

    for through in range(start_through, len(domain)):
        if through < earliest:
            continue
        runtime_check("earlier_extreme_confirmed_prefix")

        last_locked_end = max((edge[1] for edge in occupied), default=window_start)
        if last_locked_end > window_start and through < last_locked_end + 11:
            # No new opposite-direction V70 pair (>= 11 segments) can complete
            # entirely after the most recent locked V70 boundary yet.
            continue

        if not use_sliding or through <= window_start + win_size + 16 or not current_edges:
            with current_prefix_only(locked):
                replayed = run_prefix_replay(0, through, locked, True)
            edges = [
                (int(s), int(e), bool(w))
                for s, e, w in (replayed.get("selected_edges") or ())
            ]
            if edges and not (len(edges) == 1 and not edges[0][2]):
                current_edges = edges
            cand_additions = replayed.get("selected_additions") or []
            if cand_additions:
                # Certify with exact un-frozen completion graph at this frontier.
                with current_prefix_only(locked):
                    certified = run_prefix_replay(0, through, locked, False)
                cert_edges = [
                    (int(s), int(e), bool(w))
                    for s, e, w in (certified.get("selected_edges") or ())
                ]
                if cert_edges and not (len(cert_edges) == 1 and not cert_edges[0][2]):
                    current_edges = cert_edges
                if accept_certified(certified.get("selected_additions") or [], through):
                    earliest = earliest_unlocked_decision()
            continue

        # Sliding localized suffix replay with sticky window start so we do not
        # shift win_start on every walk; only advance win_start when span grows
        # past max_sticky_span or when a new V70 lock advances last_locked_end.
        target_start = max(last_locked_end, through - win_size)
        candidate_anchors: list[tuple[int, int]] = []
        sticky_anchor: tuple[int, int] | None = None
        for idx, edge in enumerate(current_edges):
            if (
                edge[2]
                and edge[0] >= last_locked_end
                and edge[0] <= target_start
                and edge[0] not in bad_left_anchors
            ):
                candidate_anchors.append((idx, edge[0]))
                if (
                    sticky_win_start is not None
                    and edge[0] == sticky_win_start
                    and (through - sticky_win_start) <= max_sticky_span
                ):
                    sticky_anchor = (idx, edge[0])

        local_additions: list[dict[str, Any]] = []
        merged_edges: list[tuple[int, int, bool]] | None = None
        unresolved_tail = False

        if not candidate_anchors and last_locked_end > window_start:
            # Start right after the last locked V70 pair.
            sticky_win_start = last_locked_end
            with current_prefix_only(()), use_local_retired_proposals(retired_local_proposals):
                replayed = run_prefix_replay(last_locked_end, through, (), True)
            local_edges = [
                (int(s), int(e), bool(w))
                for s, e, w in (replayed.get("selected_edges") or ())
            ]
            if len(local_edges) == 1 and not local_edges[0][2]:
                unresolved_tail = True
            else:
                prefix_before = [e for e in current_edges if e[1] <= last_locked_end]
                if prefix_before and prefix_before[-1][1] == last_locked_end:
                    merged_edges = prefix_before + local_edges
                local_additions = list(replayed.get("selected_additions") or [])
        else:
            # Prefer sticky anchor if still within span budget; otherwise jump
            # to the rightmost valid anchor. Keep its immediate predecessor walk
            # as backup in case the chosen start cannot serve as a fixed head.
            probe_anchors: list[tuple[int, int]] = []
            if sticky_anchor is not None:
                probe_anchors.append(sticky_anchor)
                start_pos = next(
                    i for i, item in enumerate(candidate_anchors)
                    if item == sticky_anchor
                )
            elif candidate_anchors:
                start_pos = len(candidate_anchors) - 1
                probe_anchors.append(candidate_anchors[start_pos])
            else:
                start_pos = -1

            if start_pos > 0:
                probe_anchors.append(candidate_anchors[start_pos - 1])
            step_back = win_size
            while start_pos > 1:
                prev_target = candidate_anchors[start_pos][1] - step_back
                nxt = next(
                    (
                        i
                        for i in range(start_pos - 2, -1, -1)
                        if candidate_anchors[i][1] <= prev_target
                    ),
                    0,
                )
                if nxt == start_pos:
                    break
                if candidate_anchors[nxt] not in probe_anchors:
                    probe_anchors.append(candidate_anchors[nxt])
                start_pos = nxt
                step_back *= 2

            unresolved_anchor_starts: list[int] = []
            for anchor_idx, win_start in probe_anchors:
                with current_prefix_only(()), use_local_retired_proposals(retired_local_proposals):
                    replayed = run_prefix_replay(win_start, through, (), True)
                local_edges = [
                    (int(s), int(e), bool(w))
                    for s, e, w in (replayed.get("selected_edges") or ())
                ]
                if len(local_edges) == 1 and not local_edges[0][2]:
                    unresolved_anchor_starts.append(win_start)
                    # If 2 distinct left anchors both report an unresolved tail,
                    # or the sole post-lock anchor (last_locked_end) reports an
                    # unresolved tail, the live right edge itself is blocked.
                    if len(unresolved_anchor_starts) >= 2 or (
                        len(probe_anchors) == 1
                        and win_start == last_locked_end
                        and last_locked_end > window_start
                    ):
                        unresolved_tail = True
                        break
                    continue
                # A wider left anchor succeeded, proving earlier single-edge
                # failures were incompatible fixed-head anchors, not a blocked tail.
                if unresolved_anchor_starts:
                    bad_left_anchors.update(unresolved_anchor_starts)
                spliced = _coalesce_suffix_edges(
                    current_edges,
                    anchor_idx,
                    local_edges,
                    through=through,
                    max_edge_len=ctx.max_edge_len,
                )
                if spliced is not None:
                    merged_edges = spliced
                    sticky_win_start = win_start
                    local_additions = list(replayed.get("selected_additions") or [])
                    break
                if win_start == last_locked_end and last_locked_end > window_start:
                    prefix_before = [e for e in current_edges if e[1] <= last_locked_end]
                    if prefix_before and prefix_before[-1][1] == last_locked_end:
                        merged_edges = prefix_before + local_edges
                        sticky_win_start = win_start
                        local_additions = list(replayed.get("selected_additions") or [])
                        break

        if unresolved_tail:
            continue

        if merged_edges is None:
            # Fallback to exact full-prefix replay if localized windows did not coalesce.
            with current_prefix_only(locked):
                replayed = run_prefix_replay(0, through, locked, True)
            edges = [
                (int(s), int(e), bool(w))
                for s, e, w in (replayed.get("selected_edges") or ())
            ]
            if edges and not (len(edges) == 1 and not edges[0][2]):
                current_edges = edges
            local_additions = list(replayed.get("selected_additions") or [])
        else:
            current_edges = merged_edges

        if local_additions:
            # Pre-filter candidate additions against protected/occupied ranges
            # and previously proved local-window-only divergences before
            # invoking full-prefix certification.
            def _pair_sig(item: Mapping[str, Any]) -> tuple[int, int, int]:
                le = item["left_edge"]
                re = item["right_edge"]
                return (int(le[0]), int(le[1]), int(re[1]))

            plausible = [
                item
                for item in local_additions
                if _valid_addition(
                    item,
                    domain=domain,
                    through=through,
                    window_start=window_start,
                    occupied=occupied,
                    protected=protected,
                )
                is not None
                and (
                    merged_edges is None
                    or _pair_sig(item) not in diverged_rejected_pairs
                )
            ]
            if plausible and merged_edges is not None and sticky_win_start is not None:
                # Re-verify locally with exact un-frozen completion graph (~80ms)
                # before paying for a full ws=0 replay (~5-20s).
                with current_prefix_only(()):
                    local_exact = run_prefix_replay(
                        sticky_win_start, through, (), False
                    )
                plausible = [
                    item
                    for item in (local_exact.get("selected_additions") or ())
                    if _valid_addition(
                        item,
                        domain=domain,
                        through=through,
                        window_start=window_start,
                        occupied=occupied,
                        protected=protected,
                    )
                    is not None
                    and _pair_sig(item) not in diverged_rejected_pairs
                ]
            if plausible:
                # Always certify any candidate V70 cut via exact full-prefix replay
                # (with full un-frozen completion graph) so witness, predecessor_edges
                # and independent completion audit match 100%.
                with current_prefix_only(locked):
                    certified = run_prefix_replay(0, through, locked, False)
                cert_edges = [
                    (int(s), int(e), bool(w))
                    for s, e, w in (certified.get("selected_edges") or ())
                ]
                if cert_edges and not (len(cert_edges) == 1 and not cert_edges[0][2]):
                    current_edges = cert_edges
                cert_adds = certified.get("selected_additions") or []
                if accept_certified(cert_adds, through):
                    earliest = earliest_unlocked_decision()
                    sticky_win_start = None
                    diverged_rejected_pairs.clear()
                    retired_local_proposals.clear()
                elif merged_edges is not None and sticky_win_start is not None:
                    # The localized anchor proposed a cut rejected by exact ws=0
                    # replay (e.g. path divergence). Retire this anchor, and if
                    # exact ws=0 already committed completed walks over the
                    # proposed span without forming that native pair, suppress
                    # repeated ws=0 retries for the same diverged local pair.
                    bad_left_anchors.add(sticky_win_start)
                    sticky_win_start = None
                    cert_pair_spans = {
                        (a[0], b[1])
                        for a, b in zip(cert_edges, cert_edges[1:])
                        if a[2] and b[2]
                    }
                    for item in plausible:
                        sig = _pair_sig(item)
                        if (
                            sig[2] < through - 6
                            and (sig[0], sig[2]) not in cert_pair_spans
                        ):
                            diverged_rejected_pairs.add(sig)
                            w = item["witness"]
                            retired_local_proposals.add((
                                int(domain[sig[0]]["idx"]), int(w["old_turn"]),
                                int(domain[sig[1]-1]["idx"]), int(domain[sig[2]-1]["idx"]),
                            ))

    _remember(cache_scope, digests[-2], locked)
    return sorted(locked, key=lambda item: item["left_edge"][0])


# A local, fixed-start selection can read the same raw slice twice. Guard
# both readers, the index predicate and the projection before sharing it.
_SLICE_NATIVE = tuple(
    (fn.__name__, fn, fn.__code__) for fn in (
        V70PrefixContext.slice_raw_graph_for_rows, V70PrefixContext.slice_raw_graph,
        V70PrefixContext.match_sub_domain,
    )
)
_SHIFT_NATIVE = tuple(
    (fn.__name__, fn, fn.__code__) for fn in (
        _shift_candidate, _filter_events_through, _event_max_idx,
    )
)


def native_raw_slice_readers(ctx):
    return type(ctx) is V70PrefixContext and all(
        name not in ctx.__dict__ and getattr(V70PrefixContext, name, None) is fn
        and fn.__code__ is code for name, fn, code in _SLICE_NATIVE
    ) and all(globals().get(name) is fn and fn.__code__ is code
              for name, fn, code in _SHIFT_NATIVE)
