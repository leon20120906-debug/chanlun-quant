"""Necessary source conditions shared by native V70 completion queries.

Bits only allow a full query. They never supply a witness. Each graph (including
a graph independently rebuilt by the auditor) owns its own physical suffix.
The single transferable strip is a set of *positive possibilities* contributed
by closed nine-row windows. Appending must add the new window to OLD endpoints.
"""
from __future__ import annotations

from math import isfinite

from .source_segment_contract import checked_source_rows
from .l0_third_bsp import L0ThirdBspContext

CROSS, BRIDGE, NINE, TERMINAL, RETURN = 1, 2, 4, 8, 16
ALL = CROSS | BRIDGE | NINE | TERMINAL | RETURN
_MAX_ROWS = 16384
_STRIP = ("closed-nine", 1)


def _add_ninth(rows, flags, i):
    # The original three channels require a contiguous core after entry,
    # 3/5/7 initial members, then pairs through the same ninth member.
    # The three-row V66 exception starts its core exactly at start+1.
    a, b, c = rows[i:i+3]
    zd = max(a["low"], b["low"], c["low"])
    zg = min(a["high"], b["high"], c["high"])
    x, y = rows[i+7], rows[i+8]
    if zd > zg or y["low"] > zg or y["high"] < zd:
        return
    up = a["direction"] == "down"
    contact = x["low"] <= zg and x["high"] >= zd
    if not contact and not (x["low"] > zg if up else x["high"] < zd):
        return
    flags[i+1] |= NINE
    for end in (i+3, i+5, i+7):
        flags[end] |= NINE
        leave, retrace = rows[end], rows[end+1]
        # V65 requires its first pair to start exactly at the cut and
        # leave the core completely. Do not infer contact with prior DD/GG.
        if (leave["low"] > zg if up else leave["high"] < zd):
            if retrace["low"] <= zg and retrace["high"] >= zd:
                flags[end] |= BRIDGE
        if contact and (leave["p2"] > zg and retrace["p2"] < zd if up
                        else leave["p2"] < zd and retrace["p2"] > zg):
            flags[end] |= CROSS


class CompletionFrontiers:
    def __init__(self, rows, flags, epsilon, appended):
        self.rows = rows
        self.appended = appended
        self.flags = flags
        self.future = [None] * len(rows)
        # The last atom can change the entire reverse tail. Rebuild its
        # price bounds for this invocation only, never inherit them.
        lo, hi = float("inf"), -float("inf")
        # Each stack item covers opposite returns up to the next same-side
        # p2 at least as good as this cut. A later equal p2 wins the tie.
        # Include every possible earlier return. Never use these bounds to
        # grant a witness or to suppress a different confirmation channel.
        up_ranges = []
        down_ranges = []
        for pos in range(len(rows)-1, 0, -1):
            r = rows[pos]
            p1, p2 = r["p1"], r["p2"]
            lo, hi = min(lo, p1, p2), max(hi, p1, p2)
            cut = rows[pos-1]["p2"]
            if r["direction"] == "down":
                min_low = r["low"]
                while up_ranges and up_ranges[-1][0] < cut:
                    min_low = min(min_low, up_ranges.pop()[1])
                self.future[pos-1] = min_low
                up_ranges.append((cut, min_low))
                extreme = hi
            else:
                max_high = r["high"]
                while down_ranges and down_ranges[-1][0] > cut:
                    max_high = max(max_high, down_ranges.pop()[1])
                self.future[pos-1] = max_high
                down_ranges.append((cut, max_high))
                extreme = lo
            if abs(p1 - extreme) <= epsilon:
                flags[pos-1] |= TERMINAL

    @classmethod
    def build(cls, domain, context, evidence, epsilon):
        if (type(domain) not in (list, tuple) or not 12 <= len(domain) <= _MAX_ROWS
                or type(context) is not L0ThirdBspContext
                or context._bsp_reads is not None or context._window_role_proofs is not None
                or len(context.position_by_idx) != len(context.rows)
                or type(domain[0]) is not dict or type(domain[0].get("idx")) is not int):
            return None
        start = context.position_by_idx.get(domain[0]["idx"])
        if start is None or start < 0 or start + len(domain) > len(context.rows):
            return None
        # Restrict the shortcut to normal scalar native rows. A malformed
        # source goes back through the original diagnostics in original order.
        previous = None
        for j, row in enumerate(domain):
            if (type(row) is not dict or row.get("is_sure") is not True
                    or type(row.get("idx")) is not int
                    or type(row.get("direction")) is not str
                    or row["direction"] not in ("up", "down")
                    or (j and row["idx"] != domain[j-1]["idx"] + 1)
                    or row["direction"] == previous
                    or type(row.get("t1")) is not str or type(row.get("t2")) is not str
                    or (row.get("dir") is not None and (type(row["dir"]) is not str
                        or row["dir"].strip().lower() != row["direction"]))
                    or context.position_by_idx.get(row["idx"]) != start+j
                    or row != context.rows[start+j]):
                return None
            previous = row["direction"]
            for field in ("p1", "p2", "low", "high"):
                if type(row.get(field)) is not float or not isfinite(row[field]):
                    return None
        # LocalEvidence is only opened after exact, typed equality of ALL
        # previous source rows and the rule, with one additional confirmed row.
        old = evidence.previous.get(_STRIP) if evidence is not None and evidence.append else None
        append = type(old) is bytes and len(old) + 1 == len(domain)
        try:
            checked_source_rows(domain[-2:] if append else domain)
        except ValueError as exc:
            if not str(exc).startswith("observation_source_"):
                raise
            return None
        if append:
            flags = bytearray(old)
            flags.append(0)
            _add_ninth(domain, flags, len(domain)-9)
        else:
            flags = bytearray(len(domain))
            for i in range(1, len(domain)-8):
                _add_ninth(domain, flags, i)
        if evidence is not None:
            evidence.store(_STRIP, bytes(flags))
        return cls(domain, flags, epsilon, append)


    def reference_possibilities(self):
        """Necessary price relations at a three-row reference, never a proof.

        At i the fixed core is rows i..i+2. A cross-boundary candidate
        ends at i and may leave after 3, 5 or 7 members. An entry-tail
        candidate ends at i+2 and may only leave immediately. In either
        case the following strict retrace must be on the same side of
        the original core. Ignore all extension and role restrictions:
        this only keeps extra candidates. The physical suffix belongs
        to this invocation. No negative bit survives a new frontier.
        """
        rows = self.rows
        n = len(rows)
        maybe = bytearray(n)
        for row in rows:
            fields = row.get("_v60_observation_explicit_source_fields")
            missing = row.get("_v65_failed_breakout_missing_source_fields")
            if (row["direction"] not in ("up", "down")
                    or (fields is not None and (type(fields) not in (tuple, list)
                        or not all(type(field) is str for field in fields)))
                    or type(missing) not in (type(None), bool, tuple, list)):
                return None
        for i in range(n - 4):
            a, b, c = rows[i], rows[i + 1], rows[i + 2]
            lower = max(a["low"], b["low"], c["low"])
            upper = min(a["high"], b["high"], c["high"])
            if lower > upper:
                continue
            up = a["direction"] == "up"
            for distance in (3, 5, 7):
                j = i + distance
                if j + 1 >= n:
                    break
                leave, retrace = rows[j], rows[j + 1]
                if ((leave["p2"] < lower and retrace["high"] < lower) if up
                        else (leave["p2"] > upper and retrace["low"] > upper)):
                    maybe[i] |= 1
                    if distance == 3:
                        maybe[i + 2] |= 2
                    break
        return maybe

    def available(self, candidate, end):
        rows = self.rows
        if type(candidate) is not dict:
            return ALL
        a = candidate.get("start_offset")
        if (type(a) is not int or type(candidate.get("end_offset")) is not int
                or candidate["end_offset"] != end or not 0 <= a <= end < len(rows)
                or (end-a) % 2 or type(candidate.get("direction")) is not str
                or candidate["direction"] != rows[a]["direction"]):
            return ALL
        flags = self.flags[end]
        if flags & TERMINAL and not self._adjacent_reverse_possible(a, end):
            flags &= ~TERMINAL
        if end+1 == len(rows) or end-a < 4:
            return flags & (NINE | TERMINAL)
        # V45 requires a fixed formal core, a same-direction event already
        # confirmed by end, and its FIRST return strictly later. The last
        # opposite atom by end must still be outside. A return must occur
        # before a later same-direction equal or better p2 takes the cut.
        # Ignore the upper bound and role restrictions (optimistic only).
        if end-a > 32:
            return flags | RETURN
        future = self.future[end]
        prev = rows[end-1]
        if rows[a]["direction"] == "up":
            limit = prev["low"]
            if future < limit:
                for i in range(a+1, end-2, 2):
                    if future <= min(rows[i]["high"], rows[i+1]["high"], rows[i+2]["high"]) < limit:
                        return flags | RETURN
        else:
            limit = prev["high"]
            if future > limit:
                for i in range(a+1, end-2, 2):
                    if future >= max(rows[i]["low"], rows[i+1]["low"], rows[i+2]["low"]) > limit:
                        return flags | RETURN
        return flags

    def _adjacent_reverse_possible(self, a, end):
        """V40 requires leave at end+1 and confirmation at end+2.

        Both the fixed origin reference and every role core use bounds
        computed from three consecutive real rows. Consider every triple,
        including the leave as a possible terminal member. Only reject if
        none can supply both original strict price comparisons.
        """
        rows = self.rows
        if end + 2 >= len(rows):
            return False
        if end - a > 32:
            return True
        leave, confirm = rows[end+1], rows[end+2]
        up = rows[a]["direction"] == "up"
        limit = (max(leave["p2"], confirm["high"]) if up
                 else min(leave["p2"], confirm["low"]))
        for i in range(a, end):
            x, y, z = rows[i], rows[i+1], rows[i+2]
            lower = max(x["low"], y["low"], z["low"])
            upper = min(x["high"], y["high"], z["high"])
            if lower <= upper and (limit < lower if up else limit > upper):
                return True
        return False
