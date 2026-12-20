"""Range facts for one immutable completion-graph source domain.

These counters replace repeated scans of the same confirmed physical suffix.
They never contain completion/role/selection decisions and are not shared with
another frontier or with an independent audit.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence


class CompletionSourceRanges:
    """Two prefix counts over the exact list/tuple owned by a graph call."""

    __slots__ = ("domain", "length", "unconfirmed", "equal_direction")

    def __init__(self, domain, unconfirmed, equal_direction):
        self.domain = domain
        self.length = len(domain)
        self.unconfirmed = unconfirmed
        self.equal_direction = equal_direction

    @classmethod
    def build(cls, domain: Sequence[Mapping[str, Any]]):
        # The old functions still handle small domains and unusual source
        # objects in their original access/exception order.  No user callback
        # or coercion is evaluated merely to populate this optional index.
        if type(domain) not in (list, tuple) or not 128 <= len(domain) <= 65536:
            return None
        unconfirmed = [0]
        equal_direction = [0]
        previous = None
        for position, row in enumerate(domain):
            if type(row) is not dict:
                return None
            sure = row.get("is_sure")
            direction = row.get("direction")
            if (sure is not None and type(sure) is not bool) or (
                direction is not None and type(direction) is not str
            ):
                return None
            direction = direction or ""
            unconfirmed.append(unconfirmed[-1] + (sure is False))
            equal_direction.append(
                equal_direction[-1] + (position > 0 and previous == direction)
            )
            previous = direction
        return cls(domain, unconfirmed, equal_direction)

    def matches(self, domain) -> bool:
        return self.domain is domain and self.length == len(domain)

    def all_confirmed(self, start: int, stop: int) -> bool:
        """Exact ``not any(row.get('is_sure') is False)`` on [start, stop)."""
        return self.unconfirmed[stop] == self.unconfirmed[start]

    def alternates(self, start: int, stop: int) -> bool:
        """Compare directions only between adjacent rows inside the range."""
        return stop - start < 2 or (
            self.equal_direction[stop] == self.equal_direction[start + 1]
        )
