"""Revalidate horizon-sensitive evidence of private standalone raw starts."""
from __future__ import annotations

import marshal
from weakref import ref
from .bsp_dependency_index import BspDependencyIndex


class AppendReads(BspDependencyIndex):
    """For an exact one-row append, repeat the original open queries.

    The old source, order, geometry, rule configuration and classifier
    identity are checked outside this class. Static reads still use the
    original binding. A changed event invalidates the whole affected start.
    No query observes a row past the current standalone prefix.
    """

    def __init__(self, source, context, counts):
        super().__init__(source.tokens, source.first_idx, source.next_unconfirmed)
        self.context = ref(context)
        self.counts = counts
        self._queries = {}
        self._checked = {}

    def _identify(self, reads):
        previous = self._queries.get(id(reads))
        if previous is not None and previous[0] is reads:
            return previous[1]
        c = self.context()
        if c is None:
            return None
        # Native predicates record their cache entry immediately before
        # recording its read witness. Match the actual witness by identity.
        # A read not proven to be from either predicate stays end-bound.
        events = (c._return_reads if reads.physical_end else c._event_reads)
        answers = (c._first_return_cache if reads.physical_end else c._first_event_cache)
        if not events:
            return None
        key = next(reversed(events))
        if events[key] is not reads or key not in answers:
            return None
        try:
            payload = marshal.dumps((reads.physical_end, key, marshal.dumps(answers[key], 2)), 2)
        except (TypeError, ValueError, OverflowError, RecursionError):
            return None
        if len(payload) > 65536 or len(self._queries) >= 4096:
            return None
        self._queries[id(reads)] = (reads, payload)
        return payload

    def record(self, reads):
        collector = self.collector
        if (collector is not None and reads is not None
                and (reads.physical_end or any(limit.exact for limit in reads.limits))):
            query = self._identify(reads)
            if query is not None:
                if not hasattr(collector, "open_events"):
                    collector.open_events = set()
                collector.open_events.add(query)
                return
        super().record(reads)

    def confirm(self, queries):
        c = self.context()
        if c is None or self.collector is not None:
            return False
        for payload in queries:
            if payload in self._checked:
                if not self._checked[payload]:
                    return False
                continue
            is_return, args, expected = marshal.loads(payload)
            if is_return:
                a, b, kind, confirm, zd, zg = args
                result = c._first_return_after_event(
                    core_start_global_idx=a, core_end_global_idx=b,
                    raw_event={"event_type": kind, "confirm_source_position": confirm},
                    zd=zd, zg=zg,
                )
            else:
                a, b, last, count, nxt, zd, zg, direction = args
                result = c._first_event(
                    core_start_global_idx=a, core_end_global_idx=b,
                    member_end_global_idx=last, member_count=count,
                    selected_successor_core_start_global_idx=nxt, zd=zd, zg=zg,
                    walk_direction=direction,
                )
            self.counts["open_event_rechecks"] += 1
            same = marshal.dumps(result, 2) == expected
            self._checked[payload] = same
            if same and len(self._queries) < 4096:
                # A subsequent alternative may hit an earlier replayed
                # predicate after other keys have entered the native cache.
                table = c._return_reads if is_return else c._event_reads
                reads = table.get(args)
                if reads is not None:
                    self._queries[id(reads)] = (reads, payload)
            if not same:
                self.counts["open_event_changes"] += 1
                return False
        return True
