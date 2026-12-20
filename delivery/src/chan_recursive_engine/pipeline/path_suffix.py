"""A private persistent representation of V52 paths during one native solve.

All choices survive up to the original per-state limit. A node holds only
one edge and a link to the full child. No state survives the solver call.
"""
from __future__ import annotations

_KIND = {"complete": 0, "formed_live": 1, "raw_pending": 2}
_DIR = {"up": 0, "down": 1, "": 2}


class Suffix:
    __slots__ = ("edge", "kind", "direction", "child", "token", "edge_hash",
                 "origin_nonextreme_count", "endpoint_penalty", "raw_pending_count",
                 "terminal_start", "terminal_kind", "rank_group", "rank_index")

    def __init__(self, context, *, head_edge, head_direction, head_kind, suffix,
                 origin_nonextreme_count, endpoint_penalty, raw_pending_count,
                 terminal_start, terminal_kind):
        self.rank_group = None
        self.rank_index = -1
        self.edge = head_edge
        self.kind = head_kind
        self.direction = head_direction
        # The only ordinary native suffix passed here is the empty end state.
        self.child = suffix if type(suffix) is Suffix else None
        if self.child is None and suffix is not None and suffix.edges:
            raise ValueError("nonempty foreign suffix in private selection")
        self.origin_nonextreme_count = origin_nonextreme_count
        self.endpoint_penalty = endpoint_penalty
        self.raw_pending_count = raw_pending_count
        self.terminal_start = terminal_start
        self.terminal_kind = terminal_kind
        a, b, _ = head_edge
        price = context.domain[b - 1]["p2"]
        self.token = (_KIND.get(head_kind, 3), a, _DIR.get(head_direction, 3),
                      -price if head_direction == "up" else price, -b)
        self.edge_hash = hash((head_edge, self.child.edge_hash if self.child is not None else 0))

    def __hash__(self):
        return self.edge_hash

    def __eq__(self, other):
        # Native deduplication is by the *complete* edge tuple only. Hashes
        # accelerate the lookup, never establish identity.
        if type(other) is not Suffix:
            return NotImplemented
        left, right = self, other
        while left is not right:
            if left is None or right is None or left.edge != right.edge:
                return False
            left, right = left.child, right.child
        return True

    def precedes(self, other):
        if self.origin_nonextreme_count != other.origin_nonextreme_count:
            return self.origin_nonextreme_count < other.origin_nonextreme_count
        left, right = self, other
        direction_tie = kind_tie = None
        while left is not right:
            if left is None or right is None:
                return left is None
            # Distinct retained paths in one bucket have distinct edge
            # sequences. Equal tokens imply identical edges (kind fixes
            # is_walk). At equal origin cost, their earlier ordering is
            # therefore a strict ordering of the complete token tails.
            # Never compare positions from different buckets or modes.
            if (left.rank_group is not None and left.rank_group is right.rank_group
                    and left.origin_nonextreme_count == right.origin_nonextreme_count):
                return left.rank_index < right.rank_index
            if left.token != right.token:
                return left.token < right.token
            if direction_tie is None and left.direction != right.direction:
                direction_tie = left.direction < right.direction
            if kind_tie is None and left.kind != right.kind:
                kind_tie = left.kind < right.kind
            left, right = left.child, right.child
        # Each native token encodes kind, start, direction and end. Equal
        # token sequences imply equal lengths, edges, directions and kinds.
        lhs = (-self.terminal_start, self.endpoint_penalty, self.raw_pending_count)
        rhs = (-other.terminal_start, other.endpoint_penalty, other.raw_pending_count)
        if lhs != rhs:
            return lhs < rhs
        return direction_tie if direction_tie is not None else bool(kind_tie)

    def expand(self, factory):
        edges, directions, kinds = [], [], []
        node = self
        while node is not None:
            edges.append(node.edge)
            directions.append(node.direction)
            kinds.append(node.kind)
            node = node.child
        return factory(tuple(edges), tuple(directions), tuple(kinds), self.origin_nonextreme_count,
                       self.endpoint_penalty, self.raw_pending_count, self.terminal_start, self.terminal_kind)


class _Rank:
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value

    def __lt__(self, other):
        return self.value.precedes(other.value)


def rank(values, *, domain, _native_token_context, max_alternatives):
    if not values:
        return ()
    if max_alternatives == 1:
        best = values[0]
        for candidate in values[1:]:
            if candidate.precedes(best):
                best = candidate
        return (best,)
    if len(values) == 1 and max_alternatives > 0:
        return (values[0],)
    unique = {}
    for item in values:
        before = unique.get(item)
        if before is None or item.precedes(before):
            unique[item] = item
    kept = tuple(sorted(unique.values(), key=_Rank)[:max_alternatives])
    if len(kept) > 1:
        group = object()
        for index, value in enumerate(kept):
            value.rank_group = group
            value.rank_index = index
    return kept
