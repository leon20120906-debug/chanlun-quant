"""Necessary source geometry of a nine-member completion, never a proof."""
import math
from contextvars import ContextVar
from contextlib import contextmanager
from .search_runtime import current_search_runtime

_ACTIVE = ContextVar("v70_native_replay_source_geometry_gate", default=False)

@contextmanager
def use_historical_replay_source_screen():
    token = _ACTIVE.set(current_search_runtime() is None)
    try:
        yield
    finally:
        _ACTIVE.reset(token)

def source_screen_enabled(context):
    return _ACTIVE.get() and getattr(context, "_bsp_reads", None) is None


def possible_ninth_member(domain, left, start, end, direction, bound, channel):
    # The selected core must start after the connector and end before the
    # terminal leave. Every path extends that same core by consecutive pairs
    # to exactly 9 members, so the ninth position is always core_start + 8,
    # regardless of whether initially selected roles had 3, 5 or 7 members.
    earliest = max(start + 1, end - 7)
    latest = min(end - 3, len(domain) - 9)
    if latest < earliest:
        return False
    # Candidate source already passed checked_source_rows. Do not short-circuit
    # on unfamiliar future-row types or bypass diagnostic source errors.
    for raw in domain[end + 1:min(len(domain), end + 6)]:
        if type(raw) is not dict or type(raw.get("idx")) is not int:
            return True
        for k in ("low", "high", "p1", "p2"):
            v = raw.get(k)
            try:
                if type(v) not in (float, int) or not math.isfinite(v):
                    return True
            except (OverflowError, ValueError):
                return True
    opposite = "down" if direction == "up" else "up"
    terminal = left[-1]["p2"]
    return_price = float(domain[end + 1]["p2"])
    for i in range(earliest, latest + 1):
        a, b, c = left[i - start:i + 3 - start]
        if a["direction"] != opposite:
            continue
        ninth = i + 8
        if channel == "bridge" and end - i not in (3, 5, 7):
            continue
        if bound is not None and int(domain[ninth]["idx"]) >= int(bound):
            continue
        zd = max(a["low"], b["low"], c["low"])
        zg = min(a["high"], b["high"], c["high"])
        if zd > zg:
            continue
        if channel == "cross" and not (
            terminal > zg and return_price < zd if direction == "up"
            else terminal < zd and return_price > zg
        ):
            continue
        pair_a, pair_b = domain[ninth - 1], domain[ninth]
        if pair_a.get("is_sure") is not True or pair_b.get("is_sure") is not True:
            continue
        lo_b, hi_b = float(pair_b["low"]), float(pair_b["high"])
        if lo_b > zg or hi_b < zd:
            continue  # Both normal and failed-breakout pairs require this contact.
        lo_a, hi_a = float(pair_a["low"]), float(pair_a["high"])
        if lo_a <= zg and hi_a >= zd:
            if channel == "bridge" and ninth - 1 == end:
                continue  # Here the mandatory first bridge pair is also the last.
            return True
        if channel != "cross" and (lo_a > zg if direction == "up" else hi_a < zd):
            # Optimistic: do not evaluate the frozen envelope, explicit field
            # provenance or prior pairs here. The original solver still does.
            return True
    return False
