"""Reproduce the first V70 decision from confirmed sources in time order."""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import marshal
from threading import RLock
import zlib

from .earlier_extreme_boundary import COMPLETION_CHANNEL, EPSILON
from .search_runtime import runtime_check


_PRIOR = ContextVar("earlier_extreme_prior_at_replay", default=None)
# Only prefix journals built by this process from actual, confirmed inputs.
# An eviction, an input correction or a changed policy entails exact replay.
_JOURNALS = OrderedDict()
_CACHE_LOCK = RLock()
_MAX_BYTES = 16 * 1024 * 1024
_MAX_ENTRIES = 256


@contextmanager
def current_prefix_only(prior=()):
    token = _PRIOR.set(tuple(sorted(prior, key=lambda item: item["left_edge"][0])))
    try:
        yield
    finally:
        _PRIOR.reset(token)


def history_replay_active():
    return _PRIOR.get() is not None


def prior_prefix_additions():
    return _PRIOR.get() or ()


def _digest_rows(rows):
    rolling = sha256()
    for row in rows:
        if rolling is None:
            yield None
            continue
        try:
            content = marshal.dumps(dict(row), 2)
        except (TypeError, ValueError, OverflowError, RecursionError):
            # Unsupported source metadata is legal, just not cacheable.
            rolling = None
            yield None
            continue
        rolling.update(len(content).to_bytes(8, "big"))
        rolling.update(content)
        yield rolling.digest()


def _overlap(left, right):
    return left[0] < right[1] and right[0] < left[1]


def _possible_windows(rows, start_at):
    """Source-only lower bound for the common end, independent of future roles.

    Both proposed turns must finish a native leg of the same direction and
    move favourably from its start. One must be strictly better and hold both
    envelope ends. Once the original start has lost its price extreme, no
    subsequent proposed turn can restore it. An earlier strict turn can
    still improve a later displaced turn.
    """
    windows = []
    for start in range(start_at, len(rows) - 10):
        upward = rows[start]["direction"] == "up"
        sign = 1 if upward else -1
        origin = sign * rows[start]["p1"]
        least_old = float("inf")
        greatest_strict = float("-inf")
        lower = upper = origin
        for turn in range(start, len(rows) - 6):
            row = rows[turn]
            low, high = row["low"], row["high"]
            lo, hi = (low, high) if upward else (-high, -low)
            lower, upper = min(lower, lo), max(upper, hi)
            start_extreme = abs(lower - origin) <= EPSILON
            if not start_extreme and greatest_strict == float("-inf"):
                break
            if turn < start + 2 or (turn - start) % 2:
                continue
            price = sign * row["p2"]
            if price <= origin:
                continue
            strict = start_extreme and abs(upper - price) <= EPSILON
            if greatest_strict > price + EPSILON or strict and price > least_old + EPSILON:
                windows.append((start, turn + 4))
                break
            least_old = min(least_old, price)
            if strict:
                greatest_strict = max(greatest_strict, price)
    return windows


def _resume(scope, digests):
    if scope is not None:
        with _CACHE_LOCK:
            for through in range(len(digests) - 1, 0, -1):
                digest = digests[through - 1]
                key = (scope, digest)
                if digest is not None and key in _JOURNALS:
                    value = _JOURNALS[key]
                    _JOURNALS.move_to_end(key)
                    return through, marshal.loads(zlib.decompress(value))
    return 0, []


def _remember(scope, digest, locked):
    if scope is None or digest is None:
        return
    try:
        data = zlib.compress(marshal.dumps(locked, 2), 1)
    except (TypeError, ValueError, OverflowError, RecursionError):
        return
    if len(data) > _MAX_BYTES:
        return
    with _CACHE_LOCK:
        _JOURNALS[scope, digest] = data
        _JOURNALS.move_to_end((scope, digest))
        used = sum(map(len, _JOURNALS.values()))
        while len(_JOURNALS) > _MAX_ENTRIES or used > _MAX_BYTES:
            _, evicted = _JOURNALS.popitem(last=False)
            used -= len(evicted)


def retained_earlier_extreme_edges(
    domain, *, native_prefix_decisions, protected_ranges=(), window_start=0, cache_scope=None,
):
    """Return only independently selected, compatible, first-observed pairs.

    End offsets are exclusive. Each side of each alternative needs at least
    three sources, the two cuts differ by at least two, and the independent
    reverse root needs at least three more. Later graph membership cannot
    prove when a cut was first adopted. In particular a previously selected
    native pair can disappear completely during a later consolidation.

    The geometric screen is independent of later graph membership. Only
    replay of the complete visible prefix grants a boundary.
    """
    if history_replay_active() or len(domain) <= window_start + 11:
        return []
    protected = tuple((int(a), int(b)) for a, b in protected_ranges)
    windows = [
        (a, b) for a, b in _possible_windows(domain, window_start)
        if not any(int(domain[a]["idx"]) <= end and start <= int(domain[b - 1]["idx"])
                   for start, end in protected)
    ]
    if not windows:
        return []
    digests = list(_digest_rows(domain)) if cache_scope is not None else [None] * len(domain)
    previous, locked = _resume(cache_scope, digests)
    occupied = [(item["left_edge"][0], item["right_edge"][1]) for item in locked]
    def earliest_unlocked_decision():
        return min((window[1] + 3 for window in windows
                    if not any(_overlap(window, edge) for edge in occupied)),
                   default=len(domain))

    earliest = earliest_unlocked_decision()
    for through in range(max(previous + 1, window_start + 11), len(domain)):
        if through < earliest:
            continue
        runtime_check("earlier_extreme_confirmed_prefix")
        with current_prefix_only(locked):
            additions = native_prefix_decisions(through)
        for item in additions:
            left = tuple(item["left_edge"])
            right = tuple(item["right_edge"])
            outer = (left[0], right[1])
            if left[0] < window_start or left[1] != right[0] or right[1] > through:
                continue
            if any(_overlap(outer, edge) for edge in occupied):
                continue
            witness = item["witness"]
            first_idx = int(domain[outer[0]]["idx"])
            last_idx = int(domain[outer[1] - 1]["idx"])
            if (
                witness.get("confirmation_channel") != COMPLETION_CHANNEL
                or witness.get("boundary_decision_asof_seg_idx") != int(domain[through - 1]["idx"])
                or list(witness.get("native_pair_range") or ()) != [first_idx, last_idx]
                or any(first_idx <= b and a <= last_idx for a, b in protected)
            ):
                continue
            occupied.append(outer)
            locked.append(item)
        if additions:
            earliest = earliest_unlocked_decision()
    # The current prefix is processed by the caller with these locks. The
    # archived journal therefore covers the penultimate source, inclusive.
    _remember(cache_scope, digests[-2], locked)
    return sorted(locked, key=lambda item: item["left_edge"][0])
