"""Conservative open-prefix feasibility for the V9 role-alternative policy.

A forming suffix is NOT a completed odd walk. This checker permits a partially
known future core and an unfinished final pair, but must not hide an already
complete center in entry/connector or ignore independent-member DD/GG conflicts.
It rejects only if every admissible role frontier is blocked. No invented price
rows, maximum tail length, or earliest-canonical-core veto is used.
"""
from __future__ import annotations
from typing import Any, Mapping, Sequence

from .l0_movement_classifier import _v33_non_extreme_front_pair_facts
from .fixed_core_member_continuity import fixed_core_pair_envelope

ROLE_FRONTIER_FAILURE = "forming_no_legal_role_frontier"


class V9OpenRolePrefixIndex:
    def __init__(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        preserve_non_extreme_front_members: bool = False,
        require_disjoint_partial_core: bool = False,
    ) -> None:
        self.rows = [dict(r) for r in rows]
        n = len(self.rows)
        self.preserve_non_extreme_front_members = bool(
            preserve_non_extreme_front_members
        )
        self.require_disjoint_partial_core = require_disjoint_partial_core
        self.lows = [float(r.get("low", min(r["p1"], r["p2"]))) for r in self.rows]
        self.highs = [float(r.get("high", max(r["p1"], r["p2"]))) for r in self.rows]
        self.dirs = [
            str(
                r.get("direction")
                or r.get("dir")
                or ("up" if r["p2"] > r["p1"] else "down")
            ).lower()
            for r in self.rows
        ]
        self._unsure_ps = [0] * (n + 1)
        self._bad_dir_ps = [0] * (n + 1)
        self._same_adj_ps = [0] * max(1, n)
        for i in range(n):
            self._unsure_ps[i + 1] = self._unsure_ps[i] + (
                1 if self.rows[i].get("is_sure") is False else 0
            )
            self._bad_dir_ps[i + 1] = self._bad_dir_ps[i] + (
                1 if self.dirs[i] not in {"up", "down"} else 0
            )
            if i + 1 < n:
                self._same_adj_ps[i + 1] = self._same_adj_ps[i] + (
                    1 if self.dirs[i] == self.dirs[i + 1] else 0
                )

        self.cores: dict[int, tuple[float, float]] = {}
        self._core_up_ps = [0] * (n + 1)
        self._core_down_ps = [0] * (n + 1)
        for k in range(max(0, n - 2)):
            zd = max(self.lows[k : k + 3])
            zg = min(self.highs[k : k + 3])
            if zd <= zg:
                self.cores[k] = (zd, zg)
        for i in range(n):
            is_core = i in self.cores
            self._core_up_ps[i + 1] = self._core_up_ps[i] + (
                1 if is_core and self.dirs[i] == "up" else 0
            )
            self._core_down_ps[i + 1] = self._core_down_ps[i] + (
                1 if is_core and self.dirs[i] == "down" else 0
            )

        self._core_exts: dict[tuple[int, str], tuple[tuple[int, float, float], ...]] = {}
        self._core_ext_complete: set[tuple[int, str]] = set()
        self._nine_up_ps = [0] * (n + 1)
        self._nine_down_ps = [0] * (n + 1)
        for i in range(n):
            nine_u = 0
            nine_d = 0
            z = self.cores.get(i)
            if z is not None and self.dirs[i] in {"up", "down"}:
                w_dir = "down" if self.dirs[i] == "up" else "up"
                # The nine-member index needs only three accepted pairs.
                # Keep that exact prefix and extend it lazily if a later
                # witness really reads farther.  Scanning to the physical
                # end here repeatedly built unused long extension chains.
                exts = self._get_core_exts(i, w_dir, through=i + 8)
                if len(exts) >= 4:
                    if self.dirs[i] == "up":
                        nine_u = 1
                    else:
                        nine_d = 1
            self._nine_up_ps[i + 1] = self._nine_up_ps[i] + nine_u
            self._nine_down_ps[i + 1] = self._nine_down_ps[i] + nine_d

        self._v33_cache: dict[tuple[str, int, int], dict[str, Any] | None] = {}
        self.cache: dict[tuple[int, int], dict[str, Any] | None] = {}

    def _get_core_exts(
        self, k: int, walk_dir: str, *, through: int | None = None,
    ) -> tuple[tuple[int, float, float], ...]:
        key = (k, walk_dir)
        cached = self._core_exts.get(key)
        n = len(self.rows)
        limit = n - 1 if through is None else min(n - 1, int(through))
        if cached is not None and (
            key in self._core_ext_complete or cached[-1][0] + 2 > limit
        ):
            return cached
        z = self.cores[k]
        if cached is None:
            dd = min(self.lows[k : k + 3])
            gg = max(self.highs[k : k + 3])
            min_low = dd
            max_high = gg
            out: list[tuple[int, float, float]] = [(k + 2, min_low, max_high)]
            scan = k + 3
        else:
            out = list(cached)
            last, min_low, max_high = cached[-1]
            dd, gg = min_low, max_high
            scan = last + 1
        while scan + 1 <= limit:
            envelope = fixed_core_pair_envelope(
                self.rows[scan],
                self.rows[scan + 1],
                zd=z[0],
                zg=z[1],
                member_dd=dd,
                member_gg=gg,
                walk_direction=walk_dir,
                allow_failed_breakout_return=self.preserve_non_extreme_front_members,
            )
            if envelope is None:
                self._core_ext_complete.add(key)
                break
            last = scan + 1
            dd, gg = envelope
            if self.lows[scan] < min_low:
                min_low = self.lows[scan]
            if self.lows[last] < min_low:
                min_low = self.lows[last]
            if self.highs[scan] > max_high:
                max_high = self.highs[scan]
            if self.highs[last] > max_high:
                max_high = self.highs[last]
            out.append((last, min_low, max_high))
            scan += 2
        if scan + 1 >= n:
            self._core_ext_complete.add(key)
        res = tuple(out)
        self._core_exts[key] = res
        return res

    def _complete_center(self, start: int, end: int) -> bool:
        if end - start + 1 < 5:
            return False
        ps = self._core_down_ps if self.dirs[start] == "up" else self._core_up_ps
        return (ps[end - 2] - ps[start + 1]) > 0

    def _nine_center(self, start: int, end: int) -> bool:
        if end - start + 1 < 11:
            return False
        ps = self._nine_down_ps if self.dirs[start] == "up" else self._nine_up_ps
        return (ps[end - 8] - ps[start + 1]) > 0

    def witness(self, start: int = 0, end: int | None = None) -> dict[str, Any] | None:
        n = len(self.rows)
        end = n - 1 if end is None else int(end)
        start = int(start)
        key = (start, end)
        if key in self.cache:
            return self.cache[key]
        if start < 0 or end >= n or end - start + 1 < 5:
            return None
        if (self._unsure_ps[end + 1] - self._unsure_ps[start]) > 0:
            return None
        if (self._bad_dir_ps[end + 1] - self._bad_dir_ps[start]) > 0:
            return None
        if (self._same_adj_ps[end] - self._same_adj_ps[start]) > 0:
            return None

        walk_dir = self.dirs[start]
        positions = list(range(start + 1, end + 3, 2))
        cores = self.cores
        full: dict[int, tuple[float, float]] = {}
        members: dict[int, tuple[int, float, float]] = {}
        for k in positions:
            if k + 2 <= end and k in cores:
                full[k] = cores[k]
                exts = self._get_core_exts(k, walk_dir, through=end)
                idx = (end - (k + 2)) >> 1
                if idx >= len(exts):
                    idx = len(exts) - 1
                members[k] = exts[idx]

        def omits_required_front_pair(
            core_start: int,
            connector_start: int,
        ) -> bool:
            if not self.preserve_non_extreme_front_members:
                return False
            v33_key = (walk_dir, connector_start, core_start)
            if v33_key not in self._v33_cache:
                self._v33_cache[v33_key] = _v33_non_extreme_front_pair_facts(
                    self.rows,
                    walk_direction=walk_dir,
                    connector_start=connector_start,
                    selected_core_start=core_start,
                )
            facts = self._v33_cache[v33_key]
            if facts is None or not facts["requires_front_member_preservation"]:
                return False
            earlier = int(facts["earlier_core_start_relative_offset"])
            earlier_member = members.get(earlier)
            return bool(
                earlier in full
                and earlier_member is not None
                and int(earlier_member[0]) >= int(core_start) + 2
            )

        rejected: set[str] = set()
        examined = 0
        stack: list[tuple[tuple[int, int, float, float], ...]] = []
        for k in positions:
            if self._complete_center(start, min(k - 1, end)):
                rejected.add("entry_contains_complete_center")
                break
            if k + 2 > end:
                self.cache[key] = None
                return None
            if k not in full:
                continue
            if omits_required_front_pair(k, start):
                rejected.add("non_extreme_front_members_omitted")
                continue
            last, dd, gg = members[k]
            if last - k + 1 >= 9 and last < end:
                rejected.add("center_segment_count_gte_9")
                continue
            stack.append(((k, last, dd, gg),))
        while stack:
            chain = stack.pop()
            examined += 1
            k, last, dd, gg = chain[-1]
            zd, zg = full[k]
            has_mandatory = any(
                q > last and q + 3 <= end and (z[1] < zd or z[0] > zg)
                for q, z in full.items()
            )
            has_nine = self._nine_center(last + 1, end)
            if not has_mandatory and not has_nine:
                self.cache[key] = None
                return None
            if has_nine:
                rejected.add("center_segment_count_gte_9")
            for q in positions:
                if q <= last:
                    continue
                if self._complete_center(last + 1, min(q - 1, end)):
                    rejected.add("inter_center_connector_contains_complete_center")
                    break
                if q + 2 > end:
                    if self.require_disjoint_partial_core and q <= end:
                        # Later members may enlarge this range, but cannot undo contact.
                        known_dd = min(self.lows[q : end + 1])
                        known_gg = max(self.highs[q : end + 1])
                        if any(
                            max(cdd, known_dd) <= min(cgg, known_gg)
                            for _, _, cdd, cgg in chain
                        ):
                            rejected.add("partial_center_known_dd_gg_overlap")
                            continue
                    self.cache[key] = None
                    return None
                z = full.get(q)
                if z is None or not (z[1] < zd or z[0] > zg):
                    continue
                if omits_required_front_pair(q, last + 1):
                    rejected.add("non_extreme_front_members_omitted")
                    continue
                qend, qdd, qgg = members[q]
                if qend - q + 1 >= 9 and qend < end:
                    rejected.add("center_segment_count_gte_9")
                    continue
                if any(max(cdd, qdd) <= min(cgg, qgg) for _, _, cdd, cgg in chain):
                    rejected.add("center_dd_gg_overlap")
                    continue
                stack.append((*chain, (q, qend, qdd, qgg)))
        result = {
            "rule": ROLE_FRONTIER_FAILURE,
            "source_start_seg_idx": int(self.rows[start]["idx"]),
            "source_end_seg_idx": int(self.rows[end]["idx"]),
            "all_source_atoms_confirmed": True,
            "role_frontiers_examined": examined,
            "blocking_conditions": sorted(rejected),
            "allows_partial_future_core": True,
            "canonical_interpretation_not_frozen": True,
        }
        self.cache[key] = result
        return result
