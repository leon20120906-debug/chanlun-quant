"""Lazy dynamic programming for one immutable nine-role geometry index.

A selected core's suffix depends on that core, the walk direction and the
inclusive right boundary.  The entry start only decides which roots may be
used.  Keep those two questions separate so candidates sharing an end do not
traverse the same suffix graph again.  Producer and auditor own separate
geometry instances and therefore never share these boolean subproblems.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import OrderedDict
from typing import Any, Sequence


_MAX_BYTES = 32 * 1024 * 1024
_MAX_ENTRIES = 8192
_UNKNOWN, _IMPOSSIBLE, _POSSIBLE = 0, 1, 2


class _ReachabilityMemo:
    def __init__(self) -> None:
        self.entries: OrderedDict[tuple[str, int], tuple[int, bytearray]] = OrderedDict()
        self.bytes = 0
        self.stats = dict.fromkeys(("queries", "nodes_computed", "nodes_reused", "evictions"), 0)

    def states(self, key: tuple[str, int], first: int, stop: int) -> tuple[int, bytearray]:
        previous = self.entries.get(key)
        if previous is not None and previous[0] <= first:
            self.entries.move_to_end(key)
            return previous

        # Arbitrary query order may expose earlier roots at this same end.
        # Preserve already computed suffixes when widening the ordinal range.
        states = bytearray(stop - first)
        if previous is not None:
            offset = previous[0] - first
            states[offset:offset + len(previous[1])] = previous[1]
            self.bytes -= len(previous[1])
            del self.entries[key]
        size = len(states)
        if size > _MAX_BYTES:
            return first, states
        while self.entries and (
            len(self.entries) >= _MAX_ENTRIES or self.bytes + size > _MAX_BYTES
        ):
            _, old = self.entries.popitem(last=False)
            self.bytes -= len(old[1])
            self.stats["evictions"] += 1
        self.entries[key] = (first, states)
        self.bytes += size
        return first, states


def reachable_clean_role_chain(
    geometry: Any,
    start: int,
    end: int,
    reverse: str,
    starts: Sequence[int],
    first: int,
    stop: int,
) -> bool:
    """Evaluate the original acyclic role graph, filling only unknown nodes.

    Every edge advances beyond a center's members.  The explicit stack avoids
    Python recursion limits on long histories.  A positive child proves its
    waiting ancestors; a negative node is stored only after all legal children
    have failed.  No state is reused at a different right boundary.
    """
    memo = getattr(geometry, "_nine_role_reachability", None)
    if type(memo) is not _ReachabilityMemo:
        memo = _ReachabilityMemo()
        geometry._nine_role_reachability = memo
    memo.stats["queries"] += 1
    origin, states = memo.states((reverse, end), first, stop)

    # Entry legality remains specific to this exact requested source start.
    roots = []
    for ordinal in range(first, stop):
        if geometry._span_has_complete_center(start, starts[ordinal] - 1):
            break
        roots.append(ordinal)
    walk_direction = "down" if reverse == "up" else "up"
    for root in reversed(roots):
        status = states[root - origin]
        if status != _UNKNOWN:
            memo.stats["nodes_reused"] += 1
            if status == _POSSIBLE:
                return True
            continue

        stack = [(root, None)]
        while stack:
            ordinal, children = stack[-1]
            slot = ordinal - origin
            status = states[slot]
            if status != _UNKNOWN:
                stack.pop()
                if status == _POSSIBLE:
                    for ancestor, _ in stack:
                        states[ancestor - origin] = _POSSIBLE
                    return True
                continue

            if children is None:
                memo.stats["nodes_computed"] += 1
                core_start = starts[ordinal]
                member_end = geometry._candidate_member_end(
                    starts, ordinal, stop, end, walk_direction,
                )
                if member_end >= core_start + 8:
                    states[slot] = _IMPOSSIBLE
                    continue
                zd, zg = geometry.core_by_start[core_start]
                connector_start = member_end + 1
                successor = geometry._first_strictly_separate_global(
                    reverse, connector_start, zd, zg,
                )
                if successor is None or successor > end - 3:
                    states[slot] = (
                        _IMPOSSIBLE if geometry._span_has_nine(connector_start, end)
                        else _POSSIBLE
                    )
                    continue
                first_option = bisect_left(starts, successor, ordinal + 1, stop)
                if first_option == stop or starts[first_option] != successor:
                    raise RuntimeError("global successor core missing from local candidate window")
                options = []
                for option in range(first_option, stop):
                    option_start = starts[option]
                    if (
                        geometry._span_has_complete_center(connector_start, option_start - 1)
                        or geometry._span_has_nine(connector_start, option_start - 1)
                    ):
                        break
                    option_zd, option_zg = geometry.core_by_start[option_start]
                    if geometry._strictly_separate(zd, zg, option_zd, option_zg):
                        options.append(option)
                children = iter(reversed(options))
                stack[-1] = (ordinal, children)

            for child in children:
                child_status = states[child - origin]
                if child_status != _UNKNOWN:
                    memo.stats["nodes_reused"] += 1
                    if child_status == _POSSIBLE:
                        states[slot] = _POSSIBLE
                        break
                else:
                    stack.append((child, None))
                    break
            else:
                states[slot] = _IMPOSSIBLE
    return False

def closed_negative_prefix(geometry: Any, start: int, end: int) -> bool:
    """Prove the native graph stays negative for every longer end at this start.

    Called only after an actual negative decision. A negative by itself proves
    nothing for a longer end. Both the root list and EACH successor list must
    have a visible monotone blocker. Each reachable core must be past its last
    possible membership change. If the proof is incomplete or too expensive,
    simply decline reuse and let the normal decision run at the next end.
    """
    from bisect import bisect_right

    walk = geometry.rows[start]["direction"]
    reverse = "down" if walk == "up" else "up"
    starts = geometry.core_starts_by_direction[reverse]
    first = bisect_right(starts, start)
    stop = bisect_left(starts, end - 2, first)
    if stop - first < 16:
        return False  # Stay on the standard short-window evaluator.
    budget = 512  # Bound only this optional proof, never the actual search.
    pending = []
    seen = set()
    for ordinal in range(first, stop):
        if geometry._span_has_complete_center(start, starts[ordinal] - 1):
            break
        if not budget:
            return False
        budget -= 1
        pending.append(ordinal)
        seen.add(ordinal)
    else:
        return False
    while pending:
        ordinal = pending.pop()
        core_start = starts[ordinal]
        # The last pair ends at +8; a core that caps it is visible, with
        # all three rows and a terminal leave, no later than +11.
        if core_start + 11 > end:
            return False
        member_end = geometry._candidate_member_end(starts, ordinal, stop, end, walk)
        if member_end >= core_start + 8:
            continue
        connector = member_end + 1
        zd, zg = geometry.core_by_start[core_start]
        successor = geometry._first_strictly_separate_global(reverse, connector, zd, zg)
        if successor is None or successor > end - 3:
            return False  # An unseen successor can still open a new path.
        first_option = bisect_left(starts, successor, ordinal + 1, stop)
        if first_option == stop or starts[first_option] != successor:
            return False
        for option in range(first_option, stop):
            if not budget:
                return False
            budget -= 1
            pos = starts[option]
            if (geometry._span_has_complete_center(connector, pos - 1)
                    or geometry._span_has_nine(connector, pos - 1)):
                break
            if option not in seen and geometry._strictly_separate(
                zd, zg, *geometry.core_by_start[pos]
            ):
                seen.add(option)
                pending.append(option)
        else:
            return False
    return True
