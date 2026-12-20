"""Keep the entire ordered family of suffix alternatives under a common edge.

Inside a single V52 solve only. All transitions and admission gates run as
before. No results are exchanged between origins, horizons or audit scopes.
"""
from .path_suffix import Suffix

# No new source cache. At most 3 * 12,288 states, each with at most eight
# ranked links. The input graph is only read. Skip the optimization for
# unrecognised graphs and limit the local scratch to 256 heads per state.
def eligible(graph, size, limit):
    if (type(graph) is not dict or not 192 <= size <= 12288
            or type(limit) is not int or not 2 <= limit <= 8):
        return False
    for start, options in graph.items():
        if (type(start) is not int or not 0 <= start < size
                or type(options) not in (list, tuple) or len(options) > 256):
            return False
        ends = set()
        for item in options:
            if type(item) is not dict:
                return False
            end = item.get("end_offset")
            sign = item.get("direction")
            if (type(end) is not int or not start <= end < size or end in ends
                    or type(sign) is not str or sign not in ("up", "down")):
                return False
            ends.add(end)
    return True


class RankedPaths:
    """A consecutive run, or a small merge of runs with different heads."""
    __slots__ = ("costs", "head", "slots")

    def __init__(self, costs, head, slots=None):
        self.costs = costs
        self.head = head
        self.slots = slots

    def __len__(self):
        return len(self.costs)

    def expand(self, index, factory):
        edges, directions, kinds = [], [], []
        origin_cost = self.costs[index]
        penalty = 0
        state = self
        while type(state) is RankedPaths:
            head = state.head
            if head is None:
                head, index = state.slots[index]
                if head is None:
                    # Direct formed-live alternative stored in the merge.
                    state, index = (index,), 0
                    break
            start, end, direction, step_penalty, _, state = head
            edges.append((start, end, True))
            directions.append(direction)
            kinds.append("complete")
            penalty += step_penalty
        terminal = state[index]
        if type(terminal) is Suffix:
            terminal = terminal.expand(factory)
        return factory(tuple(edges) + terminal.edges, tuple(directions) + terminal.directions,
                       tuple(kinds) + terminal.kinds, origin_cost, penalty + terminal.endpoint_penalty,
                       terminal.raw_pending_count, terminal.terminal_start, terminal.terminal_kind)


def _costs(head):
    children = head[5]
    if type(children) is RankedPaths:
        return children.costs
    return tuple(p.origin_nonextreme_count for p in children)


def _run(head, costs):
    defect = head[4]
    return RankedPaths(tuple(c + defect for c in costs) if defect else costs, head)


def merge(heads, direct, domain, limit):
    """Return the exact top-K plus the pre-ranking count.

    A shared complete edge adds the same origin cost, token and penalty to
    every child, so its child ordering stays exact. Different complete
    heads have distinct ends by eligible(), hence different first tokens
    and disjoint edge sequences. Direct paths are already deduplicated and
    start with a non-complete token. No tail tie-breaker is dropped.
    """
    if len(heads) == 1 and not direct:
        head = heads[0]
        costs = _costs(head)
        return _run(head, costs), len(costs)

    runs = []
    generated = len(direct)
    for head in heads:
        _, end, direction, _, defect, _ = head
        costs = _costs(head)
        price = domain[end - 1]["p2"]
        token = (0, -price, -end) if direction == "up" else (1, price, -end)
        runs.append((costs[0] + defect, token, head, costs))
        generated += len(costs)

    # On most long histories a whole block of eight wins at once. Even
    # when a shorter alternative loses, count every eligible transition.
    if not direct:
        runs.sort()
        _, token, head, costs = runs[0]
        if len(costs) == limit and (costs[-1] + head[4], token) < runs[1][:2]:
            return _run(head, costs), generated

    # For interleaved groups order by total origin defects, then the
    # complete head token, then the original exact child rank. All heads
    # have a common start. The original direct rank is preserved as well.
    order = [(p.origin_nonextreme_count, (2,), i, None, p) for i,p in enumerate(direct)]
    for _, token, head, costs in runs:
        defect = head[4]
        order.extend((cost + defect, token, i, head, i) for i,cost in enumerate(costs))
    order.sort()
    keep = order[:limit]
    return RankedPaths(tuple(k[0] for k in keep), None,
                       tuple((k[3], k[4]) for k in keep)), generated
