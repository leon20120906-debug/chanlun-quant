"""Role-bound third-class buy/sell geometry for the V9 root L0 snapshot.

The detector consumes centers selected by the existing V2 role parser, plus
an opt-in fixed reference made from a candidate's first three segments.  It
never scans arbitrary three-segment overlap windows, and it never mutates the
role choice to avoid a confirmed event.
"""
from __future__ import annotations

import marshal
from typing import Any, Mapping, Sequence

from .fixed_core_member_continuity import fixed_core_pair_facts


THIRD_BSP_BOUNDARY_OVERRUN = "third_bsp_reverse_boundary_overrun"
THIRD_BSP_RETURN_TO_CENTER = "third_bsp_return_to_center_after_confirmation"
THIRD_BSP_CONFIRMED_RETURN_COMPLETION = (
    "same_direction_third_bsp_confirmed_return_completion"
)
THIRD_BSP_MEMBER_OVERLAP_COMPLETION = (
    "origin_prefix_third_bsp_member_overlap_completion"
)


def _high(row: Mapping[str, Any]) -> float:
    v = row.get("high")
    if v is not None:
        return float(v)
    return max(float(row["p1"]), float(row["p2"]))


def _low(row: Mapping[str, Any]) -> float:
    v = row.get("low")
    if v is not None:
        return float(v)
    return min(float(row["p1"]), float(row["p2"]))


def _direction(row: Mapping[str, Any]) -> str:
    value = row.get("direction") or row.get("dir")
    if isinstance(value, str):
        lv = value.lower()
        if lv in ("up", "down"):
            return lv
    return "up" if float(row["p2"]) > float(row["p1"]) else "down"


class L0ThirdBspContext:
    """Immutable full-source context with cached first events per fixed center."""

    def __init__(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        protect_origin_prefix: bool = False,
        _track_role_bsp_reads: bool = True,
    ) -> None:
        self.rows = [dict(row) for row in rows]
        self.protect_origin_prefix = bool(protect_origin_prefix)
        from .l1_window_dependencies import ContextRoleProofs, active_l1_role_bank

        role_bank = active_l1_role_bank()
        self.position_by_idx = {
            int(row["idx"]): position for position, row in enumerate(self.rows)
        }
        # Full-source rows are immutable for this context, as required by the
        # existing event caches.  Resolve the same exclusive confirmation
        # boundary once instead of scanning the source again for every core.
        source_size = len(self.rows)
        self._next_unconfirmed_position = [source_size] * (source_size + 1)
        next_unconfirmed = source_size
        for position in range(source_size - 1, -1, -1):
            if self.rows[position].get("is_sure") is False:
                next_unconfirmed = position
            self._next_unconfirmed_position[position] = next_unconfirmed
        self._bsp_reads = (
            role_bank.index_source(self.rows, self._next_unconfirmed_position)
            if role_bank is not None and _track_role_bsp_reads is not False else None
        )
        # A bounded witness may skip building full-prefix source tokens. Keep
        # the bank: source=None replays every stored role validator instead of
        # accepting a same-read proof. BSP decisions still use this context.
        self._window_role_proofs = (
            ContextRoleProofs(
                role_bank, protect_origin_prefix=self.protect_origin_prefix, source=self._bsp_reads,
            )
            if role_bank is not None else None
        )
        self._historical_role_bank = None
        self._historical_role_writer = False
        self._prefix_first_event_memo = None
        self._prefix_first_event_base = None
        if (
            self._bsp_reads is None and self._window_role_proofs is None
            and type(self) is L0ThirdBspContext and bool(_track_role_bsp_reads)
        ):
            from .v70_incremental_prefix import (
                V70PrefixContext,
                active_v70_prefix_context,
                v70_frozen_completions_enabled,
                v70_full_native_reuse_enabled,
            )
            owner = active_v70_prefix_context()
            if (
                type(owner) is V70PrefixContext and owner.size >= 128
                and v70_frozen_completions_enabled() and not v70_full_native_reuse_enabled()
            ):
                if owner.first_event_memo is None:
                    from .v70_event_memo import FirstEventMemo
                    owner.first_event_memo = FirstEventMemo(owner.domain)
                base = owner.first_event_memo.match_context(self.rows)
                if base is not None:
                    self._prefix_first_event_memo = owner.first_event_memo
                    self._prefix_first_event_base = base
        self._event_reads = {}
        self._return_reads = {}
        self._first_event_cache: dict[
            tuple[int, int, int, int, int | None, float, float, str],
            dict[str, Any] | None,
        ] = {}
        # Once a third buy/sell is confirmed, a later return is observed across
        # the complete confirmed source.  A successor core cannot retire that
        # already-established event.  Candidate end filtering is applied only
        # after this fixed-core/confirmation result is cached.
        self._first_return_cache: dict[
            tuple[int, int, str, int, float, float],
            dict[str, Any] | None,
        ] = {}
        self._local_role_cache: dict[tuple[Any, ...], bytes] = {}

    @staticmethod
    def _overlaps(row: Mapping[str, Any], *, zd: float, zg: float) -> bool:
        return _low(row) <= float(zg) and _high(row) >= float(zd)

    def _center_scope(
        self,
        *,
        core_start_global_idx: int,
        core_end_global_idx: int,
        member_end_global_idx: int,
        member_count: int,
        selected_successor_core_start_global_idx: int | None,
        zd: float,
        zg: float,
        walk_direction: str,
    ) -> dict[str, Any]:
        """Continue one fixed core with V4's pair/independent-core rules."""
        core_start = self.position_by_idx.get(int(core_start_global_idx))
        core_end = self.position_by_idx.get(int(core_end_global_idx))
        member_end = self.position_by_idx.get(int(member_end_global_idx))
        if (
            core_start is None
            or core_end is None
            or member_end is None
            or core_end - core_start != 2
            or member_end < core_end
        ):
            return {"valid": False, "reason": "fixed_core_unavailable"}

        confirmed_limit = self._next_unconfirmed_position[core_end + 1]

        reverse_direction = "down" if walk_direction == "up" else "up"
        independent_start = (
            self.position_by_idx.get(int(selected_successor_core_start_global_idx))
            if selected_successor_core_start_global_idx is not None
            else None
        )
        # V4 qualifies an independent core only when one later terminal row
        # exists. Full source is confirmation context, not an infinite tail.
        if independent_start is None:
            for position in range(member_end + 1, max(member_end + 1, confirmed_limit - 3)):
                if _direction(self.rows[position]) != reverse_direction:
                    continue
                window = self.rows[position : position + 3]
                next_zd = max(_low(row) for row in window)
                next_zg = min(_high(row) for row in window)
                if next_zd > next_zg:
                    continue
                strictly_separate = next_zg < float(zd) or next_zd > float(zg)
                if strictly_separate and not self._overlaps(
                    self.rows[position], zd=zd, zg=zg
                ):
                    independent_start = int(position)
                    break

        extension_limit = confirmed_limit - 1
        if independent_start is not None:
            # The selected V9 role already gives the fixed center priority
            # over connector labelling.  Continue the same maximal pair rule
            # in full-source BSP confirmation, but never consume the first
            # row of the independent successor core.
            extension_limit = int(independent_start - 1)
        if int(member_count) >= 9:
            return {
                "valid": False,
                "reason": "center_upgraded_to_nine_members_before_third_bsp",
                "effective_member_count": int(member_count),
                "effective_member_end_source_position": int(member_end),
            }
        return {
            "valid": True,
            "reason": None,
            "effective_member_count": int(member_count),
            "effective_member_end_source_position": int(member_end),
            "pair_extension_limit_source_position": int(extension_limit),
            # A new core only becomes qualified after its three core rows and
            # the required terminal row are confirmed.  Old-center events
            # confirmed earlier (or by that same terminal row) win by time.
            "scan_stop_after_source_position": (
                None if independent_start is None else int(independent_start + 3)
            ),
            "confirmed_limit_source_position": int(confirmed_limit),
        }

    def _first_event(
        self,
        *,
        core_start_global_idx: int,
        core_end_global_idx: int,
        member_end_global_idx: int,
        member_count: int,
        selected_successor_core_start_global_idx: int | None,
        zd: float,
        zg: float,
        walk_direction: str,
    ) -> dict[str, Any] | None:
        key = (
            int(core_start_global_idx),
            int(core_end_global_idx),
            int(member_end_global_idx),
            int(member_count),
            (
                None
                if selected_successor_core_start_global_idx is None
                else int(selected_successor_core_start_global_idx)
            ),
            float(zd),
            float(zg),
            str(walk_direction),
        )
        cached = self._first_event_cache.get(key)
        if key in self._first_event_cache:
            if self._bsp_reads is not None:
                self._bsp_reads.record(self._event_reads.get(key))
            return None if cached is None else dict(cached)

        if (
            self._prefix_first_event_memo is not None
            and all(getattr(type(self), k) is fn and k not in self.__dict__
                    for k, fn in _NATIVE_MEMO_METHODS)
        ):
            # A supplied successor must remain in this concrete prefix. If
            # absent, the native detector follows its fallback search.
            successor = key[4]
            if successor is None or successor in self.position_by_idx:
                found, reused = self._prefix_first_event_memo.find(
                    (self.protect_origin_prefix, *key), self._prefix_first_event_base,
                    len(self.rows), self._next_unconfirmed_position,
                )
                if found:
                    self._first_event_cache[key] = None if reused is None else dict(reused)
                    return reused

        scope = self._center_scope(
            core_start_global_idx=int(core_start_global_idx),
            core_end_global_idx=int(core_end_global_idx),
            member_end_global_idx=int(member_end_global_idx),
            member_count=int(member_count),
            selected_successor_core_start_global_idx=(
                None
                if selected_successor_core_start_global_idx is None
                else int(selected_successor_core_start_global_idx)
            ),
            zd=float(zd),
            zg=float(zg),
            walk_direction=str(walk_direction),
        )
        if not bool(scope.get("valid")):
            self._first_event_cache[key] = None
            if self._bsp_reads is not None:
                self._bsp_reads.record(None)
            return None
        member_position = int(scope["effective_member_end_source_position"])
        effective_member_count = int(scope["effective_member_count"])
        pair_extension_limit = int(scope["pair_extension_limit_source_position"])
        stop_after = scope.get("scan_stop_after_source_position")
        scan_limit = int(scope["confirmed_limit_source_position"])
        if stop_after is not None:
            scan_limit = min(scan_limit, int(stop_after) + 1)

        read_stop = member_position
        pending_side: str | None = None
        pending_leave_position: int | None = None
        event: dict[str, Any] | None = None
        extension_active = True
        core_start_position = self.position_by_idx[int(core_start_global_idx)]
        member_dd = min(_low(row) for row in self.rows[core_start_position : member_position + 1])
        member_gg = max(_high(row) for row in self.rows[core_start_position : member_position + 1])
        # The terminal member can also be the directional leaving segment:
        # its envelope still touches the fixed center while its p2 exits it.
        for position in range(member_position, scan_limit):
            read_stop = position + 1
            row = self.rows[position]
            if row.get("is_sure") is False:
                break
            direction = _direction(row)

            if pending_side == "up":
                if direction == "down" and _low(row) > float(zg):
                    event = {
                        "event_type": "third_buy",
                        "direction": "up",
                        "leave_source_position": int(pending_leave_position),
                        "confirm_source_position": int(position),
                        "confirmation_price": float(_low(row)),
                    }
                    break
                pending_side = None
                pending_leave_position = None
            elif pending_side == "down":
                if direction == "up" and _high(row) < float(zd):
                    event = {
                        "event_type": "third_sell",
                        "direction": "down",
                        "leave_source_position": int(pending_leave_position),
                        "confirm_source_position": int(position),
                        "confirmation_price": float(_high(row)),
                    }
                    break
                pending_side = None
                pending_leave_position = None

            # A failed confirmation may itself be a leave on the other side.
            # Strict comparisons make an exact touch a return to the center.
            endpoint = float(row["p2"])
            if direction == "up" and endpoint > float(zg):
                pending_side = "up"
                pending_leave_position = int(position)
            elif direction == "down" and endpoint < float(zd):
                pending_side = "down"
                pending_leave_position = int(position)

            # Pair membership is resolved only after event processing for the
            # same rows.  A directional endpoint may leave the fixed zone yet
            # its envelope can still touch it; if the next row returns, that
            # failed leave remains eligible for V4's paired extension.  A
            # valid confirmation wins before the pair can be counted.
            pair_start = member_position + 1
            if (
                extension_active
                and position > pair_start
                and (position - pair_start) % 2 == 1
                and position <= pair_extension_limit
            ):
                left = self.rows[position - 1]
                pair_facts = fixed_core_pair_facts(
                    left, row,
                    zd=zd, zg=zg,
                    member_dd=member_dd, member_gg=member_gg,
                    walk_direction=walk_direction,
                    allow_failed_breakout_return=self.protect_origin_prefix,
                )
                if pair_facts["accepted"]:
                    effective_member_count += 2
                    member_dd = float(pair_facts["post_pair_member_dd"])
                    member_gg = float(pair_facts["post_pair_member_gg"])
                    if effective_member_count >= 9:
                        self._first_event_cache[key] = None
                        self._save_first_event_reads(
                            key, scope, read_stop, exhausted=False,
                        )
                        return None
                else:
                    extension_active = False

        self._first_event_cache[key] = None if event is None else dict(event)
        self._save_first_event_reads(key, scope, read_stop, exhausted=event is None)
        return None if event is None else dict(event)

    def _save_first_event_reads(self, key, scope, read_stop: int, *, exhausted: bool) -> None:
        if self._bsp_reads is None and self._prefix_first_event_memo is None:
            return
        from .bsp_dependency_index import ConfirmedLimit, SourceReads

        core_start_idx, core_end_idx, _, _, successor_idx, _, _, _ = key
        start = self.position_by_idx[core_start_idx]
        probe = self.position_by_idx[core_end_idx] + 1
        confirmed_limit = int(scope["confirmed_limit_source_position"])
        stop_after = scope["scan_stop_after_source_position"]
        cap = int(stop_after) + 1 if stop_after is not None else None
        if successor_idx is not None and successor_idx not in self.position_by_idx:
            if self._bsp_reads is not None:
                self._bsp_reads.record(None)
            return
        exact_limit = False
        minimum_limit = read_stop
        if successor_idx is None:
            if cap is None:
                # The search for an independent core exhausted this horizon.
                exact_limit = True
                read_stop = max(read_stop, confirmed_limit)
            else:
                # The first independent core must still be observable, with
                # its required terminal row, in the current confirmed source.
                read_stop = max(read_stop, cap)
                minimum_limit = max(minimum_limit, cap)
        if exhausted:
            if cap is None or confirmed_limit < cap:
                exact_limit = True
            else:
                minimum_limit = max(minimum_limit, cap)
        reads = SourceReads(
            start, read_stop,
            (ConfirmedLimit(probe, confirmed_limit if exact_limit else minimum_limit, exact_limit),),
        )
        if self._bsp_reads is not None:
            self._event_reads[key] = reads
            self._bsp_reads.record(reads)
        elif (
            self._prefix_first_event_memo is not None
            and all(getattr(type(self), k) is fn and k not in self.__dict__
                    for k, fn in _NATIVE_MEMO_METHODS)
        ):
            self._prefix_first_event_memo.save(
                (self.protect_origin_prefix, *key), reads,
                self._first_event_cache[key], base=self._prefix_first_event_base,
                n=len(self.rows),
            )

    def _prefix_role_bsp_issues(
        self,
        ordered: Sequence[Mapping[str, Any]],
        centers: Sequence[Mapping[str, Any]],
        candidate_indices: Sequence[int],
        direction: str,
    ) -> tuple[bool, bool]:
        """The same BSP gate predicates, without constructing unused reports.

        This is only for ordinary parser-generated roles in an untracked V70
        prefix context. Standalone event reporting and dependency-tracked audit
        paths continue to materialize and bind the original detailed evidence.
        """
        if not ordered or direction not in ("up", "down"):
            return False, False
        start, end = candidate_indices[0], candidate_indices[-1]
        start_pos = self.position_by_idx.get(start)
        split = returning = False

        def requires_split(event):
            # Same test as constructing the reverse event payload, followed by
            # validate's overrun check. Origin de-duplication only removes
            # identical event signatures, so it cannot remove the boolean flag.
            leave_pos = int(event["leave_source_position"])
            return (
                start_pos is not None and start_pos <= leave_pos
                and end >= int(self.rows[leave_pos]["idx"])
            )

        for i, c in enumerate(centers):
            core = c["core_relative_offsets"]
            members = c["member_relative_offsets"]
            core_start = candidate_indices[int(core[0])]
            core_end = candidate_indices[int(core[-1])]
            zd, zg = float(c["zd"]), float(c["zg"])
            event = self._first_event(
                core_start_global_idx=core_start,
                core_end_global_idx=core_end,
                member_end_global_idx=candidate_indices[int(members[-1])],
                member_count=len(members),
                selected_successor_core_start_global_idx=(
                    candidate_indices[int(centers[i+1]["core_relative_offsets"][0])]
                    if i+1 < len(centers) else None
                ),
                zd=zd, zg=zg, walk_direction=direction,
            )
            if event is None:
                continue
            if str(event["direction"]) != direction:
                split = split or requires_split(event)
            else:
                recovered = self._first_return_after_event(
                    core_start_global_idx=core_start,
                    core_end_global_idx=core_end,
                    raw_event=event, zd=zd, zg=zg,
                )
                returning = returning or (
                    recovered is not None
                    and int(self.rows[int(recovered["return_source_position"])]["idx"]) <= end
                )

        if self.protect_origin_prefix and len(ordered) >= 3 and not split:
            prefix = ordered[:3]
            zd, zg = max(_low(r) for r in prefix), min(_high(r) for r in prefix)
            if all(row.get("is_sure") is not False for row in prefix) and zd <= zg:
                event = self._first_event(
                    core_start_global_idx=start,
                    core_end_global_idx=candidate_indices[2],
                    member_end_global_idx=candidate_indices[2],
                    member_count=3,
                    selected_successor_core_start_global_idx=None,
                    zd=zd, zg=zg, walk_direction=direction,
                )
                if event is not None and str(event["direction"]) != direction:
                    split = requires_split(event)
        return split, returning

    def select_role_interpretation(
        self,
        candidate_rows: Sequence[Mapping[str, Any]],
        *,
        apply_bsp_gate: bool = True,
        require_single_center: bool = False,
        preserve_non_extreme_front_members: bool = False,
    ) -> dict[str, Any]:
        """Recompute one jointly legal V9 role witness from original prices.

        All eligible role chains are evaluated with this same source context.
        A structural pass from one chain cannot be combined with a BSP pass
        from another. Callers still independently recheck the returned facts.
        """
        from .l0_movement_classifier import _detect_complete_walk_internal_centers_v2

        ordered = sorted((dict(row) for row in candidate_rows),
                         key=lambda row: int(row["idx"]))
        direction = _direction(ordered[0]) if ordered else ""
        from .v70_incremental_prefix import active_v70_prefix_context
        fast_gate = (
            apply_bsp_gate and self._bsp_reads is None
            and self._window_role_proofs is None and type(self) is L0ThirdBspContext
            and active_v70_prefix_context() is not None
            and all(getattr(type(self), k) is fn
                for k, fn in _NATIVE_ROLE_EVENT_METHODS
                if k not in self.__dict__)
            and not any(k in self.__dict__ for k, _ in _NATIVE_ROLE_EVENT_METHODS)
        )
        candidate_indices = tuple(int(r["idx"]) for r in ordered) if fast_gate else ()

        def validate(centers: Sequence[Mapping[str, Any]]) -> list[str]:
            issues: list[str] = []
            if require_single_center:
                if len(centers) != 1:
                    issues.append("post3_endpoint_exception_requires_single_center")
                elif int(centers[0].get("member_count") or 0) >= 9:
                    issues.append("center_segment_count_gte_9")
            if not apply_bsp_gate:
                return issues
            if fast_gate:
                split, returned = self._prefix_role_bsp_issues(
                    ordered, centers, candidate_indices, direction,
                )
                if split:
                    issues.append(THIRD_BSP_BOUNDARY_OVERRUN)
                if returned:
                    issues.append(THIRD_BSP_RETURN_TO_CENTER)
                return issues
            payload = {"valid": True, "walk_direction": direction,
                       "centers": [dict(c, center_id=i) for i, c in enumerate(centers)]}
            end = int(ordered[-1]["idx"])
            events = self.events_for_role_payload(candidate_rows=ordered, role_payload=payload)
            if any(
                bool(event.get("requires_split")) and end >= int(event["leave_global_idx"])
                for event in events
            ):
                issues.append(THIRD_BSP_BOUNDARY_OVERRUN)
            if self.return_events_for_role_payload(candidate_rows=ordered, role_payload=payload):
                issues.append(THIRD_BSP_RETURN_TO_CENTER)
            return issues

        def parse(validator):
            return _detect_complete_walk_internal_centers_v2(
                ordered, policy="ver9",
                preserve_non_extreme_front_members=preserve_non_extreme_front_members,
                interpretation_validator=validator,
            )

        validator = validate if apply_bsp_gate or require_single_center else None
        if self._window_role_proofs is not None:
            return self._window_role_proofs.solve(
                ordered,
                (apply_bsp_gate, require_single_center, preserve_non_extreme_front_members),
                validator, parse,
            )
        local_key: tuple[Any, ...] | None = None
        if ordered:
            s_pos = self.position_by_idx.get(int(ordered[0]["idx"]))
            e_pos = self.position_by_idx.get(int(ordered[-1]["idx"]))
            if (
                s_pos is not None
                and e_pos is not None
                and e_pos - s_pos + 1 == len(ordered)
                and all(
                    int(ordered[i]["idx"]) == int(self.rows[s_pos + i]["idx"])
                    and float(ordered[i]["p1"]) == float(self.rows[s_pos + i]["p1"])
                    and float(ordered[i]["p2"]) == float(self.rows[s_pos + i]["p2"])
                    and float(_low(ordered[i])) == float(_low(self.rows[s_pos + i]))
                    and float(_high(ordered[i])) == float(_high(self.rows[s_pos + i]))
                    and ordered[i].get("is_sure") == self.rows[s_pos + i].get("is_sure")
                    for i in range(len(ordered))
                )
            ):
                local_key = (
                    s_pos,
                    e_pos,
                    bool(apply_bsp_gate),
                    bool(require_single_center),
                    bool(preserve_non_extreme_front_members),
                )
                cached_bytes = self._local_role_cache.get(local_key)
                if cached_bytes is not None:
                    return marshal.loads(cached_bytes)
        bank = self._historical_role_bank
        receipt_key = None
        if (bank is not None and local_key is not None
                and self._bsp_reads is None and self._window_role_proofs is None
                and self._prefix_first_event_memo is None
                and type(require_single_center) is type(apply_bsp_gate) is bool
                and type(preserve_non_extreme_front_members) is bool):
            from .search_runtime import current_search_runtime
            if current_search_runtime() is None:
                receipt_key = bank.key(ordered, (self.protect_origin_prefix, *local_key[2:]))
            if receipt_key is not None:
                if not self._historical_role_writer:
                    payload = bank.load(receipt_key, validator)
                    if payload is not None:
                        self._local_role_cache[local_key] = payload
                        return marshal.loads(payload)
                checks = []
                validator = bank.capture(validator, checks)
        if self._prefix_first_event_memo is not None:
            from .search_runtime import current_search_runtime
            use_role_replay = current_search_runtime() is None
        else:
            use_role_replay = False
        if use_role_replay:
            res = self._prefix_first_event_memo.roles.solve(
                source=ordered,
                mode=(bool(self.protect_origin_prefix), bool(require_single_center),
                      bool(apply_bsp_gate), bool(preserve_non_extreme_front_members)),
                parse=parse, validate=validator,
            )
        else:
            res = parse(validator)
        if local_key is not None:
            try:
                self._local_role_cache[local_key] = marshal.dumps(res, 4)
                if receipt_key is not None:
                    bank.save(receipt_key, self._local_role_cache[local_key], checks)
            except (TypeError, ValueError):
                pass
        return res

    def _event_payload(
        self,
        *,
        raw_event: Mapping[str, Any],
        center_id: int,
        core_indices: Sequence[int],
        member_indices: Sequence[int],
        zd: float,
        zg: float,
        walk_direction: str,
        candidate_start: int,
        candidate_end: int,
        reference_kind: str | None = None,
    ) -> dict[str, Any] | None:
        leave_position = int(raw_event["leave_source_position"])
        confirm_position = int(raw_event["confirm_source_position"])
        if self._bsp_reads is not None and self._bsp_reads.collector is not None:
            from .bsp_dependency_index import SourceReads

            start = self.position_by_idx.get(candidate_start)
            self._bsp_reads.record(
                SourceReads(min(start, leave_position), max(leave_position, confirm_position) + 1)
                if start is not None else None
            )
        leave_row = self.rows[leave_position]
        confirm_row = self.rows[confirm_position]
        event_direction = str(raw_event["direction"])
        relation = "same_direction" if event_direction == walk_direction else "reverse"

        cut_idx: int | None = None
        cut_price: float | None = None
        if relation == "reverse":
            candidate_start_position = self.position_by_idx.get(candidate_start)
            if candidate_start_position is None or candidate_start_position > leave_position:
                return None
            extreme_rows = self.rows[candidate_start_position : leave_position + 1]
            if walk_direction == "up":
                cut_price = max(float(row["p2"]) for row in extreme_rows)
                cut_idx = max(
                    int(row["idx"])
                    for row in extreme_rows
                    if float(row["p2"]) == cut_price
                )
            else:
                cut_price = min(float(row["p2"]) for row in extreme_rows)
                cut_idx = max(
                    int(row["idx"])
                    for row in extreme_rows
                    if float(row["p2"]) == cut_price
                )

        event = {
            "center_id": int(center_id),
            "center_core_global_indices": [int(value) for value in core_indices],
            "center_member_global_indices": [int(value) for value in member_indices],
            "center_zd": float(zd),
            "center_zg": float(zg),
            "event_type": str(raw_event["event_type"]),
            "direction": event_direction,
            "relation_to_walk": relation,
            "requires_split": relation == "reverse",
            "walk_direction": walk_direction,
            "candidate_start_global_idx": candidate_start,
            "candidate_end_global_idx": candidate_end,
            "leave_global_idx": int(leave_row["idx"]),
            "leave_candidate_relative_offset": int(leave_row["idx"]) - candidate_start,
            "confirm_global_idx": int(confirm_row["idx"]),
            "confirm_candidate_relative_offset": int(confirm_row["idx"]) - candidate_start,
            "confirmation_price": float(raw_event["confirmation_price"]),
            "confirmation_outside_candidate": int(confirm_row["idx"]) > candidate_end,
            "cut_extreme_global_idx": cut_idx,
            "cut_extreme_candidate_relative_offset": (
                None if cut_idx is None else int(cut_idx) - candidate_start
            ),
            "cut_extreme_price": cut_price,
            "cut_extreme_basis": "directional_segment_end_vertex_p2",
            "cut_extreme_tie_break": "latest_equal_endpoint_vertex",
        }
        if reference_kind is not None:
            event["reference_kind"] = str(reference_kind)
            event["origin_prefix_reference"] = True
        return event

    def events_for_role_payload(
        self,
        *,
        candidate_rows: Sequence[Mapping[str, Any]],
        role_payload: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        """Return each selected center's first confirmed event in source time."""
        ordered = sorted(
            (dict(row) for row in candidate_rows), key=lambda row: int(row["idx"])
        )
        if not ordered or not bool(role_payload.get("valid")):
            return []
        candidate_indices = [int(row["idx"]) for row in ordered]
        candidate_start = int(candidate_indices[0])
        candidate_end = int(candidate_indices[-1])
        walk_direction = str(
            role_payload.get("walk_direction")
            or role_payload.get("direction")
            or _direction(ordered[0])
        ).lower()
        if walk_direction not in {"up", "down"}:
            return []

        events: list[dict[str, Any]] = []
        raw_centers = list(role_payload.get("centers") or [])
        for center_position, raw_center in enumerate(raw_centers):
            if not isinstance(raw_center, Mapping):
                continue
            try:
                member_offsets = [
                    int(value)
                    for value in raw_center.get("member_relative_offsets") or []
                ]
                core_offsets = [
                    int(value)
                    for value in raw_center.get("core_relative_offsets") or []
                ]
                zd = float(raw_center["zd"])
                zg = float(raw_center["zg"])
            except (KeyError, TypeError, ValueError):
                continue
            if (
                not member_offsets
                or any(offset < 0 or offset >= len(ordered) for offset in member_offsets)
                or any(offset < 0 or offset >= len(ordered) for offset in core_offsets)
            ):
                continue
            member_indices = [candidate_indices[offset] for offset in member_offsets]
            core_indices = [candidate_indices[offset] for offset in core_offsets]
            raw_event = self._first_event(
                core_start_global_idx=int(core_indices[0]),
                core_end_global_idx=int(core_indices[-1]),
                member_end_global_idx=int(member_indices[-1]),
                member_count=int(len(member_indices)),
                selected_successor_core_start_global_idx=(
                    None
                    if center_position + 1 >= len(raw_centers)
                    else int(
                        candidate_indices[
                            int(
                                list(raw_centers[center_position + 1].get(
                                    "core_relative_offsets"
                                ) or [])[0]
                            )
                        ]
                    )
                ),
                zd=zd,
                zg=zg,
                walk_direction=walk_direction,
            )
            if raw_event is None:
                continue
            event = self._event_payload(
                raw_event=raw_event,
                center_id=int(raw_center.get("center_id", center_position)),
                core_indices=core_indices,
                member_indices=member_indices,
                zd=zd,
                zg=zg,
                walk_direction=walk_direction,
                candidate_start=candidate_start,
                candidate_end=candidate_end,
            )
            if event is not None:
                events.append(event)

        if self.protect_origin_prefix and len(ordered) >= 3:
            prefix = ordered[:3]
            prefix_zd = max(_low(row) for row in prefix)
            prefix_zg = min(_high(row) for row in prefix)
            if (
                all(row.get("is_sure") is not False for row in prefix)
                and prefix_zd <= prefix_zg
            ):
                prefix_indices = [int(row["idx"]) for row in prefix]
                raw_event = self._first_event(
                    core_start_global_idx=prefix_indices[0],
                    core_end_global_idx=prefix_indices[-1],
                    member_end_global_idx=prefix_indices[-1],
                    member_count=3,
                    selected_successor_core_start_global_idx=None,
                    zd=float(prefix_zd),
                    zg=float(prefix_zg),
                    walk_direction=walk_direction,
                )
                if (
                    raw_event is not None
                    and str(raw_event.get("direction") or "") != walk_direction
                ):
                    origin_event = self._event_payload(
                        raw_event=raw_event,
                        center_id=-1,
                        core_indices=prefix_indices,
                        member_indices=prefix_indices,
                        zd=float(prefix_zd),
                        zg=float(prefix_zg),
                        walk_direction=walk_direction,
                        candidate_start=candidate_start,
                        candidate_end=candidate_end,
                        reference_kind="origin_prefix_first_three",
                    )
                    if origin_event is not None:
                        signature = (
                            origin_event["event_type"],
                            origin_event["direction"],
                            origin_event["cut_extreme_global_idx"],
                            origin_event["leave_global_idx"],
                            origin_event["confirm_global_idx"],
                        )
                        duplicate_positions = [
                            position
                            for position, event in enumerate(events)
                            if (
                                event.get("event_type"),
                                event.get("direction"),
                                event.get("cut_extreme_global_idx"),
                                event.get("leave_global_idx"),
                                event.get("confirm_global_idx"),
                            ) == signature
                        ]
                        if not duplicate_positions:
                            events.append(origin_event)
                        else:
                            first_duplicate = duplicate_positions[0]
                            duplicate_set = set(duplicate_positions)
                            events = [
                                event
                                for position, event in enumerate(events)
                                if position not in duplicate_set
                            ]
                            events.insert(first_duplicate, origin_event)
        return events

    def _first_return_after_event(
        self,
        *,
        core_start_global_idx: int,
        core_end_global_idx: int,
        raw_event: Mapping[str, Any],
        zd: float,
        zg: float,
    ) -> dict[str, Any] | None:
        event_type = str(raw_event.get("event_type") or "")
        confirm_position = int(raw_event["confirm_source_position"])
        key = (
            int(core_start_global_idx),
            int(core_end_global_idx),
            event_type,
            confirm_position,
            float(zd),
            float(zg),
        )
        cached = self._first_return_cache.get(key)
        if key in self._first_return_cache:
            if self._bsp_reads is not None:
                self._bsp_reads.record(self._return_reads.get(key))
            return None if cached is None else dict(cached)

        result: dict[str, Any] | None = None
        read_stop = confirm_position + 1
        exhausted = True
        for position in range(confirm_position + 1, len(self.rows)):
            read_stop = position + 1
            row = self.rows[position]
            if row.get("is_sure") is False:
                exhausted = False
                break
            direction = _direction(row)
            if (
                event_type == "third_buy"
                and direction == "down"
                and _low(row) <= float(zg)
            ):
                result = {
                    "return_source_position": int(position),
                    "return_price": float(_low(row)),
                    "return_direction": "down",
                    "return_boundary": "ZG",
                    "return_comparison": "low_lte_zg_touch_counts",
                }
                break
            if (
                event_type == "third_sell"
                and direction == "up"
                and _high(row) >= float(zd)
            ):
                result = {
                    "return_source_position": int(position),
                    "return_price": float(_high(row)),
                    "return_direction": "up",
                    "return_boundary": "ZD",
                    "return_comparison": "high_gte_zd_touch_counts",
                }
                break

        self._first_return_cache[key] = None if result is None else dict(result)
        if self._bsp_reads is not None:
            from .bsp_dependency_index import SourceReads

            reads = SourceReads(
                confirm_position + 1, read_stop, physical_end=exhausted and result is None,
            )
            self._return_reads[key] = reads
            self._bsp_reads.record(reads)
        return None if result is None else dict(result)

    def return_events_for_role_payload(
        self,
        *,
        candidate_rows: Sequence[Mapping[str, Any]],
        role_payload: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        """Return fixed-role third-BSP returns contained by this candidate.

        Event confirmation may use full-source context, but a future return does
        not invalidate a candidate ending before the return segment.
        """
        ordered = sorted(
            (dict(row) for row in candidate_rows), key=lambda row: int(row["idx"])
        )
        if not ordered or not bool(role_payload.get("valid")):
            return []
        candidate_indices = [int(row["idx"]) for row in ordered]
        candidate_start = int(candidate_indices[0])
        candidate_end = int(candidate_indices[-1])
        walk_direction = str(
            role_payload.get("walk_direction")
            or role_payload.get("direction")
            or _direction(ordered[0])
        ).lower()
        if walk_direction not in {"up", "down"}:
            return []

        returns: list[dict[str, Any]] = []
        raw_centers = list(role_payload.get("centers") or [])
        for center_position, raw_center in enumerate(raw_centers):
            if not isinstance(raw_center, Mapping):
                continue
            try:
                member_offsets = [
                    int(value)
                    for value in raw_center.get("member_relative_offsets") or []
                ]
                core_offsets = [
                    int(value)
                    for value in raw_center.get("core_relative_offsets") or []
                ]
                zd = float(raw_center["zd"])
                zg = float(raw_center["zg"])
            except (KeyError, TypeError, ValueError):
                continue
            if (
                not member_offsets
                or not core_offsets
                or any(offset < 0 or offset >= len(ordered) for offset in member_offsets)
                or any(offset < 0 or offset >= len(ordered) for offset in core_offsets)
            ):
                continue
            member_indices = [candidate_indices[offset] for offset in member_offsets]
            core_indices = [candidate_indices[offset] for offset in core_offsets]
            successor_core_start: int | None = None
            if center_position + 1 < len(raw_centers):
                successor = raw_centers[center_position + 1]
                if isinstance(successor, Mapping):
                    successor_offsets = [
                        int(value)
                        for value in successor.get("core_relative_offsets") or []
                    ]
                    if (
                        successor_offsets
                        and 0 <= successor_offsets[0] < len(candidate_indices)
                    ):
                        successor_core_start = candidate_indices[successor_offsets[0]]
            raw_event = self._first_event(
                core_start_global_idx=int(core_indices[0]),
                core_end_global_idx=int(core_indices[-1]),
                member_end_global_idx=int(member_indices[-1]),
                member_count=int(len(member_indices)),
                selected_successor_core_start_global_idx=successor_core_start,
                zd=zd,
                zg=zg,
                walk_direction=walk_direction,
            )
            if raw_event is None:
                continue
            # The V13 continuation rule applies to a third buy in an up walk
            # or a third sell in a down walk.  Opposite-direction events keep
            # the existing pre-leave boundary rule and are not double-counted.
            if str(raw_event.get("direction") or "") != walk_direction:
                continue
            raw_return = self._first_return_after_event(
                core_start_global_idx=int(core_indices[0]),
                core_end_global_idx=int(core_indices[-1]),
                raw_event=raw_event,
                zd=zd,
                zg=zg,
            )
            if raw_return is None:
                continue
            return_position = int(raw_return["return_source_position"])
            return_row = self.rows[return_position]
            return_idx = int(return_row["idx"])
            if return_idx > candidate_end:
                continue
            confirm_position = int(raw_event["confirm_source_position"])
            confirm_row = self.rows[confirm_position]
            returns.append({
                "issue_type": THIRD_BSP_RETURN_TO_CENTER,
                "center_id": int(raw_center.get("center_id", center_position)),
                "center_core_global_indices": core_indices,
                "center_member_global_indices": member_indices,
                "center_zd": float(zd),
                "center_zg": float(zg),
                "event_type": str(raw_event["event_type"]),
                "walk_direction": walk_direction,
                "candidate_start_global_idx": candidate_start,
                "candidate_end_global_idx": candidate_end,
                "confirm_global_idx": int(confirm_row["idx"]),
                "confirmation_price": float(raw_event["confirmation_price"]),
                "return_global_idx": return_idx,
                "return_candidate_relative_offset": return_idx - candidate_start,
                "return_price": float(raw_return["return_price"]),
                "return_direction": str(raw_return["return_direction"]),
                "return_boundary": str(raw_return["return_boundary"]),
                "return_comparison": str(raw_return["return_comparison"]),
            })
        return returns

    def same_direction_return_completion_events(
        self,
        *,
        candidate_rows: Sequence[Mapping[str, Any]],
        role_payload: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        """Return first confirmed future returns for one legal fixed role.

        Unlike ``return_events_for_role_payload``, this bounded evidence query
        deliberately looks beyond the candidate end.  It does not alter the
        contained-return hard gate used while parsing the candidate itself.
        """
        ordered = sorted(
            (dict(row) for row in candidate_rows), key=lambda row: int(row["idx"])
        )
        if (
            not ordered
            or not bool(role_payload.get("valid"))
            or any(row.get("is_sure") is False for row in ordered)
        ):
            return []
        candidate_indices = [int(row["idx"]) for row in ordered]
        candidate_start = candidate_indices[0]
        candidate_end = candidate_indices[-1]
        candidate_start_position = self.position_by_idx.get(candidate_start)
        if candidate_start_position is None:
            return []
        walk_direction = str(
            role_payload.get("walk_direction")
            or role_payload.get("direction")
            or _direction(ordered[0])
        ).lower()
        if walk_direction not in {"up", "down"}:
            return []

        results: list[dict[str, Any]] = []
        raw_centers = list(role_payload.get("centers") or [])
        for center_position, raw_center in enumerate(raw_centers):
            if not isinstance(raw_center, Mapping):
                continue
            try:
                member_offsets = [
                    int(value)
                    for value in raw_center.get("member_relative_offsets") or []
                ]
                core_offsets = [
                    int(value)
                    for value in raw_center.get("core_relative_offsets") or []
                ]
                zd = float(raw_center["zd"])
                zg = float(raw_center["zg"])
            except (KeyError, TypeError, ValueError):
                continue
            if (
                not member_offsets
                or not core_offsets
                or any(offset < 0 or offset >= len(ordered) for offset in member_offsets)
                or any(offset < 0 or offset >= len(ordered) for offset in core_offsets)
            ):
                continue
            member_indices = [candidate_indices[offset] for offset in member_offsets]
            core_indices = [candidate_indices[offset] for offset in core_offsets]
            successor_core_start: int | None = None
            if center_position + 1 < len(raw_centers):
                successor = raw_centers[center_position + 1]
                if isinstance(successor, Mapping):
                    successor_offsets = [
                        int(value)
                        for value in successor.get("core_relative_offsets") or []
                    ]
                    if (
                        successor_offsets
                        and 0 <= successor_offsets[0] < len(candidate_indices)
                    ):
                        successor_core_start = candidate_indices[successor_offsets[0]]
            raw_event = self._first_event(
                core_start_global_idx=core_indices[0],
                core_end_global_idx=core_indices[-1],
                member_end_global_idx=member_indices[-1],
                member_count=len(member_indices),
                selected_successor_core_start_global_idx=successor_core_start,
                zd=zd,
                zg=zg,
                walk_direction=walk_direction,
            )
            if (
                raw_event is None
                or str(raw_event.get("direction") or "") != walk_direction
            ):
                continue
            event = self._event_payload(
                raw_event=raw_event,
                center_id=int(raw_center.get("center_id", center_position)),
                core_indices=core_indices,
                member_indices=member_indices,
                zd=zd,
                zg=zg,
                walk_direction=walk_direction,
                candidate_start=candidate_start,
                candidate_end=candidate_end,
            )
            if (
                event is None
                or int(event["confirm_global_idx"]) > candidate_end
            ):
                continue
            raw_return = self._first_return_after_event(
                core_start_global_idx=core_indices[0],
                core_end_global_idx=core_indices[-1],
                raw_event=raw_event,
                zd=zd,
                zg=zg,
            )
            if raw_return is None:
                continue
            return_position = int(raw_return["return_source_position"])
            return_row = self.rows[return_position]
            return_idx = int(return_row["idx"])
            if return_idx <= candidate_end:
                continue

            pre_return_rows = self.rows[
                int(candidate_start_position) : return_position
            ]
            if not pre_return_rows:
                continue
            if walk_direction == "up":
                cut_price = max(float(row["p2"]) for row in pre_return_rows)
            else:
                cut_price = min(float(row["p2"]) for row in pre_return_rows)
            cut_idx = max(
                int(row["idx"])
                for row in pre_return_rows
                if float(row["p2"]) == cut_price
            )
            results.append({
                "issue_type": THIRD_BSP_CONFIRMED_RETURN_COMPLETION,
                "center_id": int(raw_center.get("center_id", center_position)),
                "center_core_global_indices": core_indices,
                "center_member_global_indices": member_indices,
                "center_zd": zd,
                "center_zg": zg,
                "event_type": str(raw_event["event_type"]),
                "walk_direction": walk_direction,
                "candidate_start_global_idx": candidate_start,
                "candidate_end_global_idx": candidate_end,
                "third_bsp_event": event,
                "return_global_idx": return_idx,
                "return_price": float(raw_return["return_price"]),
                "return_direction": str(raw_return["return_direction"]),
                "return_boundary": str(raw_return["return_boundary"]),
                "return_comparison": str(raw_return["return_comparison"]),
                "cut_extreme_global_idx": cut_idx,
                "cut_extreme_price": cut_price,
                "cut_extreme_basis": "directional_segment_end_vertex_p2_before_return",
                "cut_extreme_tie_break": "latest_equal_endpoint_vertex",
            })
        return sorted(
            results,
            key=lambda event: (
                int(event["return_global_idx"]),
                int(event["third_bsp_event"]["confirm_global_idx"]),
                int(event["center_id"]),
            ),
        )

    def origin_prefix_member_overlap_completion_events(
        self,
        *,
        candidate_rows: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        """Rebuild one fixed-origin BSP and its later member-range overlap.

        The first three rows are a completion-evidence reference only.  They
        do not become a formal center and this method never scans a sliding
        three-row window.  DD/GG is frozen at BSP confirmation from those three
        confirmed members plus only the pre-confirmation pair extensions that
        the existing center-scope rule admits; later rows cannot enlarge the
        range and manufacture a return retroactively.
        """
        ordered = sorted(
            (dict(row) for row in candidate_rows), key=lambda row: int(row["idx"])
        )
        if (
            len(ordered) < 5
            or any(row.get("is_sure") is False for row in ordered)
        ):
            return []
        candidate_start = int(ordered[0]["idx"])
        candidate_end = int(ordered[-1]["idx"])
        candidate_start_position = self.position_by_idx.get(candidate_start)
        candidate_end_position = self.position_by_idx.get(candidate_end)
        walk_direction = _direction(ordered[0])
        if (
            candidate_start_position is None
            or candidate_end_position is None
            or walk_direction not in {"up", "down"}
        ):
            return []

        prefix = ordered[:3]
        prefix_indices = [int(row["idx"]) for row in prefix]
        zd = max(_low(row) for row in prefix)
        zg = min(_high(row) for row in prefix)
        if zd > zg:
            return []
        raw_event = self._first_event(
            core_start_global_idx=prefix_indices[0],
            core_end_global_idx=prefix_indices[-1],
            member_end_global_idx=prefix_indices[-1],
            member_count=3,
            selected_successor_core_start_global_idx=None,
            zd=float(zd),
            zg=float(zg),
            walk_direction=walk_direction,
        )
        if (
            raw_event is None
            or str(raw_event.get("direction") or "") != walk_direction
        ):
            return []
        scope = self._center_scope(
            core_start_global_idx=prefix_indices[0],
            core_end_global_idx=prefix_indices[-1],
            member_end_global_idx=prefix_indices[-1],
            member_count=3,
            selected_successor_core_start_global_idx=None,
            zd=float(zd),
            zg=float(zg),
            walk_direction=walk_direction,
        )
        if not bool(scope.get("valid")):
            return []
        confirm_position = int(raw_event["confirm_source_position"])
        prefix_end_position = self.position_by_idx[prefix_indices[-1]]
        member_positions = list(
            range(self.position_by_idx[prefix_indices[0]], prefix_end_position + 1)
        )
        pair_start = prefix_end_position + 1
        pair_limit = int(scope["pair_extension_limit_source_position"])
        extension_active = True
        member_dd = min(_low(row) for row in self.rows[member_positions[0] : member_positions[-1] + 1])
        member_gg = max(_high(row) for row in self.rows[member_positions[0] : member_positions[-1] + 1])
        # Rebuild only pairs already admitted before the confirming row.  The
        # confirming row itself wins before pair extension in ``_first_event``.
        for position in range(prefix_end_position + 1, confirm_position):
            if (
                extension_active
                and position > pair_start
                and (position - pair_start) % 2 == 1
                and position <= pair_limit
            ):
                pair_facts = fixed_core_pair_facts(
                    self.rows[position - 1], self.rows[position],
                    zd=zd, zg=zg,
                    member_dd=member_dd, member_gg=member_gg,
                    walk_direction=walk_direction,
                    allow_failed_breakout_return=self.protect_origin_prefix,
                )
                if pair_facts["accepted"]:
                    member_positions.extend([position - 1, position])
                    member_dd = float(pair_facts["post_pair_member_dd"])
                    member_gg = float(pair_facts["post_pair_member_gg"])
                else:
                    extension_active = False
        member_rows = [self.rows[position] for position in member_positions]
        member_indices = [int(row["idx"]) for row in member_rows]
        event = self._event_payload(
            raw_event=raw_event,
            center_id=-1,
            core_indices=prefix_indices,
            member_indices=member_indices,
            zd=float(zd),
            zg=float(zg),
            walk_direction=walk_direction,
            candidate_start=candidate_start,
            candidate_end=candidate_end,
            reference_kind="origin_prefix_first_three_member_range",
        )
        if event is None:
            return []
        confirm_idx = int(event["confirm_global_idx"])
        confirm_position = self.position_by_idx.get(confirm_idx)
        if (
            confirm_position is None
            or confirm_idx > candidate_end
            or confirm_position >= candidate_end_position
        ):
            return []

        member_dd = min(_low(row) for row in member_rows)
        member_gg = max(_high(row) for row in member_rows)
        opposite = "down" if walk_direction == "up" else "up"
        return_position: int | None = None
        for position in range(confirm_position + 1, len(self.rows)):
            row = self.rows[position]
            if row.get("is_sure") is False:
                break
            if (
                _direction(row) == opposite
                and _low(row) <= member_gg
                and _high(row) >= member_dd
            ):
                return_position = int(position)
                break
        if return_position is None:
            return []

        pre_return_rows = self.rows[candidate_start_position:return_position]
        if walk_direction == "up":
            cut_price = max(float(row["p2"]) for row in pre_return_rows)
        else:
            cut_price = min(float(row["p2"]) for row in pre_return_rows)
        cut_idx = max(
            int(row["idx"])
            for row in pre_return_rows
            if float(row["p2"]) == cut_price
        )
        return_row = self.rows[return_position]
        return [{
            "issue_type": THIRD_BSP_MEMBER_OVERLAP_COMPLETION,
            "reference_kind": "origin_prefix_first_three_member_range",
            "origin_prefix_reference": True,
            "reference_is_formal_center": False,
            "center_core_global_indices": prefix_indices,
            "center_member_global_indices": member_indices,
            "center_zd": float(zd),
            "center_zg": float(zg),
            "member_dd_at_bsp_confirmation": float(member_dd),
            "member_gg_at_bsp_confirmation": float(member_gg),
            "member_range_basis": (
                "origin_prefix_members_and_preconfirmation_pair_extensions_only"
            ),
            "event_type": str(raw_event["event_type"]),
            "walk_direction": walk_direction,
            "candidate_start_global_idx": candidate_start,
            "candidate_end_global_idx": candidate_end,
            "third_bsp_event": event,
            "return_global_idx": int(return_row["idx"]),
            "return_direction": opposite,
            "return_low": float(_low(return_row)),
            "return_high": float(_high(return_row)),
            "return_comparison": "closed_overlap_with_frozen_member_dd_gg",
            "cut_extreme_global_idx": int(cut_idx),
            "cut_extreme_price": float(cut_price),
            "cut_extreme_basis": "directional_segment_end_vertex_p2_before_return",
            "cut_extreme_tie_break": "latest_equal_endpoint_vertex",
        }]

    @staticmethod
    def boundary_violations(
        events: Sequence[Mapping[str, Any]],
        *,
        candidate_end_global_idx: int,
    ) -> list[str]:
        for event in events:
            cut_idx = event.get("cut_extreme_global_idx")
            if (
                bool(event.get("requires_split"))
                and cut_idx is not None
                and int(candidate_end_global_idx) > int(cut_idx)
            ):
                return [THIRD_BSP_BOUNDARY_OVERRUN]
        return []


_NATIVE_MEMO_METHODS = tuple(
    (name, getattr(L0ThirdBspContext, name))
    for name in ("_center_scope", "_first_event", "_save_first_event_reads")
)


_NATIVE_ROLE_EVENT_METHODS = tuple(
    (name, getattr(L0ThirdBspContext, name))
    for name in (
        "events_for_role_payload", "return_events_for_role_payload",
        "_first_event", "_first_return_after_event", "_event_payload",
    )
)


__all__ = [
    "L0ThirdBspContext",
    "THIRD_BSP_CONFIRMED_RETURN_COMPLETION",
    "THIRD_BSP_BOUNDARY_OVERRUN",
    "THIRD_BSP_RETURN_TO_CENTER",
]
