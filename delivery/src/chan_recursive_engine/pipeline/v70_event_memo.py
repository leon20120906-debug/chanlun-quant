"""Content-bound, replay-local first-event receipts, never shared with audit."""
from __future__ import annotations
from collections import OrderedDict
import marshal
from .classifier_candidate_graph_cache import _plain_cache_identity
from .bsp_dependency_index import ConfirmedLimit, SourceReads


class FirstEventMemo:
    def __init__(self, domain):
        self.rows = tuple(
            marshal.dumps(row, 2)
            if type(row) is dict and _plain_cache_identity(row) else None
            for row in domain
        )
        self.positions = {
            int(row["idx"]): i for i, row in enumerate(domain) if self.rows[i] is not None
        }
        self.roles = RoleReplayMemo()
        self.entries = OrderedDict()
        self.hits = self.saved = self.matches = self.misses = 0

    def match_context(self, rows):
        if not rows:
            return None
        base = self.positions.get(int(rows[0]["idx"]))
        n = len(rows)
        if base is None or base + n > len(self.rows):
            return None
        try:
            for left, right in zip(rows, self.rows[base:base + n]):
                if right is None or type(left) is not dict or marshal.dumps(left, 2) != right:
                    return None
        except (TypeError, ValueError, OverflowError, RecursionError):
            return None
        self.matches += 1
        return base

    def save(self, key, read, event, *, base, n):
        guards = tuple((base + r.probe, base + r.limit, r.exact) for r in read.limits)
        output = None if event is None else dict(
            event,
            leave_source_position=base + event["leave_source_position"],
            confirm_source_position=base + event["confirm_source_position"],
        )
        self.entries[key] = (
            base + read.start, base + read.stop, guards,
            base + n if read.physical_end else None, output,
        )
        self.entries.move_to_end(key)
        if len(self.entries) > 16_384:
            self.entries.popitem(last=False)
        self.saved += 1

    def find(self, key, base, n, next_unconfirmed):
        saved = self.entries.get(key)
        if saved is None:
            self.misses += 1
            return False, None
        start, stop, guards, physical, event = saved
        if not (base <= start <= stop <= base+n and (physical is None or physical == base+n)):
            self.misses += 1
            return False, None
        for p, limit, exact in guards:
            p -= base
            limit -= base
            if not 0 <= p < len(next_unconfirmed):
                self.misses += 1
                return False, None
            actual = next_unconfirmed[p]
            if actual < limit or (exact and actual != limit):
                self.misses += 1
                return False, None
        self.entries.move_to_end(key)
        self.hits += 1
        if event is None:
            return True, None
        return True, dict(
            event,
            leave_source_position=event["leave_source_position"] - base,
            confirm_source_position=event["confirm_source_position"] - base,
        )


class RoleReplayMemo:
    """Reuse a complete parser decision only after all its gates agree again.

    The inputs to the parser and its ordered validation gates are keyed by
    typed contents. Validators run against the new physical frontier; a
    different result forces a fresh full interpretation search.
    """
    MAX_COUNT = 4096
    MAX_BYTES = 16 * 1024 * 1024

    def __init__(self):
        self.entries = OrderedDict()
        self.size = 0
        self.hits = self.misses = self.different = 0

    def solve(self, *, source, mode, parse, validate):
        try:
            key = (mode, marshal.dumps(source, 2))
        except (TypeError, ValueError, OverflowError, RecursionError):
            return parse(validate)
        stored = self.entries.get(key)
        if stored is not None:
            result, trials, _sz = stored
            if not trials or (
                validate is not None and all(
                    tuple(validate(marshal.loads(case))) == gates
                    for case, gates in trials
                )
            ):
                self.entries.move_to_end(key)
                self.hits += 1
                return marshal.loads(result)
            self.different += 1
        self.misses += 1
        trials = []
        size = len(key[-1])

        def recording_validator(centers):
            nonlocal size
            issues = validate(centers)
            if size <= self.MAX_BYTES:
                encoded = marshal.dumps(centers, 4)
                trials.append((encoded, tuple(issues)))
                size += len(encoded) + 96
            return issues

        result = parse(recording_validator if validate is not None else None)
        if size > self.MAX_BYTES:
            return result
        encoded = marshal.dumps(result, 4)
        size += len(encoded) + 256
        if size > self.MAX_BYTES:
            return result
        previous = self.entries.pop(key, None)
        if previous is not None:
            self.size -= previous[2]
        while self.entries and (
            len(self.entries) >= self.MAX_COUNT or self.size + size > self.MAX_BYTES
        ):
            _, past = self.entries.popitem(last=False)
            self.size -= past[2]
        self.entries[key] = (encoded, tuple(trials), size)
        self.size += size
        return result
