"""Short-lived role decisions for native historical event replays.

The main solve and its V68 probes share the parser work but never BSP
outcomes. Re-evaluate the exact validation trace at the current visible
frontier before accepting any hit. Values reference existing immutable
local parser bytes. Neither a prefix classifier nor an audit can see the
table of another top-level solve.
"""
import marshal
from collections import OrderedDict
from .classifier_candidate_graph_cache import _plain_cache_identity


class EventRoleProofs:
    MAX_BYTES = 96 * 1024 * 1024
    MAX_COUNT = 32768
    MAX_NEGATIVES = 65536
    MAX_ENTRY = 256 * 1024

    def __init__(self, rows, rule):
        from .v70_local_evidence import seal_role_rows
        self.sealed = seal_role_rows(rows)
        if self.sealed and any(
            r["idx"] != rows[0]["idx"] + j for j, r in enumerate(rows)
        ):
            self.sealed = None
        self.first = rows[0]["idx"] if self.sealed else None
        self.rule = rule
        self.negatives = set()
        self.negative_hits = 0
        self.entries = OrderedDict()
        self.size = self.hits = self.changes = self.saves = 0

    def close(self):
        self.entries.clear()
        self.negatives.clear()
        self.sealed = None
        self.size = 0

    def reference_guard(self, domain, rule, writing):
        # The two references read only the candidate span and the next
        # 8 or 2 rows. The source comparison includes the complete span,
        # real prices and times, direction, explicitness and all provenance.
        # Never reuse a positive witness or an incomplete look-ahead.
        from .v70_local_evidence import seal_role_rows, _cross, _entry
        from . import cross_boundary_reference_bsp as native
        if (self.sealed is None or self.rule != rule or type(domain) is not list
                or not domain or type(domain[0]) is not dict or type(domain[0].get("idx")) is not int
                or native.entry_tail_reference_bsp_completion_witness is not _entry
                or native.cross_boundary_reference_bsp_completion_witness is not _cross):
            return None
        base = domain[0]["idx"] - self.first
        if (base < 0 or base + len(domain) > len(self.sealed)
                or self.sealed[base:base + len(domain)] != seal_role_rows(domain)):
            return None

        def query(candidate, channel):
            fn = _cross if channel == 1 else _entry
            if type(candidate) is not dict:
                return fn(domain, candidate)
            a, b, d = candidate["start_offset"], candidate["end_offset"], candidate.get("direction")
            horizon = 8 if channel == 1 else 2
            if (type(a) is not int or type(b) is not int or type(d) is not str
                    or not 0 <= a <= b < len(domain) - horizon or d not in ("up", "down")):
                return fn(domain, candidate)
            key = (channel, a + base, b + base, d, candidate.get("qualified_by_strict_successor") is True)
            if not writing and key in self.negatives:
                self.negative_hits += 1
                return None
            result = fn(domain, candidate)
            if result is None and len(self.negatives) < self.MAX_NEGATIVES:
                self.negatives.add(key)
            return result
        return query

    def key(self, source, flags):
        if (self.sealed is None or len(source) > 64 or not source
                or type(source[0].get("idx")) is not int or not _plain_cache_identity(source)):
            return None
        start = source[0]["idx"] - self.first
        if start < 0 or start + len(source) > len(self.sealed):
            return None
        try:
            if any(marshal.dumps(row, 2) != self.sealed[start + i] for i, row in enumerate(source)):
                return None
        except (TypeError, ValueError, OverflowError, RecursionError):
            return None
        return start, len(source), flags

    def load(self, key, validate):
        found = self.entries.get(key)
        if found is None:
            return None
        payload, checks, _ = found
        # Every call is part of the parser's control flow. Matching all
        # responses replays its original path, including failed alternatives.
        for centers, issues in checks:
            if validate is None or tuple(validate(marshal.loads(centers))) != issues:
                self.changes += 1
                return None
        self.entries.move_to_end(key)
        self.hits += 1
        return payload

    @staticmethod
    def capture(validate, checks):
        if validate is None:
            return None
        def checked(centers):
            issues = validate(centers)
            if len(checks) < 33:
                checks.append((marshal.dumps(centers, 4), tuple(issues)))
            return issues
        return checked

    def save(self, key, payload, checks):
        if len(checks) > 32:
            return
        size = (len(payload) + 768
                + sum(len(c) + 256 + 16 * len(ans) for c, ans in checks))
        if self.MAX_COUNT <= 0 or size > self.MAX_ENTRY or size > self.MAX_BYTES:
            return
        old = self.entries.pop(key, None)
        if old is not None:
            self.size -= old[2]
        while self.entries and (len(self.entries) >= self.MAX_COUNT or self.size + size > self.MAX_BYTES):
            self.size -= self.entries.popitem(last=False)[1][2]
        self.entries[key] = (payload, tuple(checks), size)
        self.size += size
        self.saves += 1
