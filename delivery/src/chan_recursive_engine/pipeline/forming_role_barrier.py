"""One-sided structural proof for the V66 blocker-only query.

Use only visible confirmed rows. A proof says the V9 role validator is
unreachable, never that a center, a split or a completion has been found.
The caller still evaluates origin events with the original context.
"""
from bisect import bisect_left

# Limit temporary proof work only. No result at the limit means full parsing.
_PREFIX = 193


def blocks_all_interpretations(rows, index_type):
    """Prove every interpretation violates a hard rule before BSP validation."""
    if len(rows) < _PREFIX:
        return False
    prefix = rows[:_PREFIX]
    index = index_type(prefix, allow_failed_breakout_return=True)
    if not index._can_trace_role_chain():
        return False
    reverse = "down" if prefix[0]["direction"] == "up" else "up"
    starts = index.core_starts_by_direction[reverse]
    nines = index.raw_nine_starts_by_direction[reverse]
    # Leave one real row on the right. 193 is odd, so even a confirmed
    # tail with its last row omitted by the odd frontier contains this row.
    limit = bisect_left(nines, _PREFIX - 9)
    if not limit:
        return False
    barrier = nines[limit - 1]
    return _blocked(prefix, starts, barrier)


def _validated_blocked(prefix, envelope):
    """The same barrier predicate on 193 already validated, alternating rows.

    It needs neither direction's range trees nor a complete list of nines.
    Only odd offsets can point in the reverse direction. The last eligible
    nine is the first success when scanning those cores backwards.
    """
    if len(prefix) != _PREFIX:
        return False
    starts = []
    for start in range(1, _PREFIX - 2, 2):
        a, b, c = prefix[start], prefix[start+1], prefix[start+2]
        if max(a["low"], b["low"], c["low"]) <= min(a["high"], b["high"], c["high"]):
            starts.append(start)
    for start in reversed(starts):
        if start >= _PREFIX - 9:
            continue
        core = prefix[start:start+3]
        zd = max(row["low"] for row in core)
        zg = min(row["high"] for row in core)
        dd = min(row["low"] for row in core)
        gg = max(row["high"] for row in core)
        for left in range(start + 3, start + 9, 2):
            pair = envelope(prefix[left], prefix[left+1], zd=zd, zg=zg,
                            member_dd=dd, member_gg=gg,
                            walk_direction=prefix[0]["direction"], allow_failed_breakout_return=True)
            if pair is None:
                break
            dd, gg = pair
        else:
            return _blocked(prefix, starts, start)
    return False


def _blocked(prefix, starts, barrier):
    # A cursor denotes the entry or the start of the next actual connector.
    # All cursors are even because cores start at odd offsets and extend by
    # pairs. A chain stopping at any cursor < barrier hides this complete
    # nine in its terminal leave, which is forbidden even for open roles.
    todo = [(0, None)]
    seen = set()
    while todo:
        cursor, previous = todo.pop()
        pos = bisect_left(starts, cursor + 1)
        first = starts[pos]  # barrier itself is in starts and still ahead
        for k in starts[pos:pos + 2]:
            # Later starts would hide a complete center in entry/connector:
            # one entry row, first..first+2, and at least one leave row.
            # With alternating directions there are at most two options.
            if k > first + 3:
                break
            core = prefix[k:k + 3]
            dd = min(row["low"] for row in core)
            gg = max(row["high"] for row in core)
            if previous is not None and dd <= previous[1] and previous[0] <= gg:
                continue
            if k in seen:
                continue
            seen.add(k)
            # Over-approximate the parser: allow *every* member count below
            # nine, ignore maximality, nonadjacent overlaps and front-pair
            # checks. Real member ranges include the three core rows.
            if k + 7 >= barrier:
                return False
            for count in (3, 5, 7):
                todo.append((k + count, (dd, gg)))
    return True
