"""Bounded facts from completed isolated native prefix classifications."""
from __future__ import annotations

from collections import OrderedDict
import marshal


class NativePrefixSelectionMemo:
    MAX_ENTRIES = 512
    MAX_BYTES = 16 * 1024 * 1024

    def __init__(self, store_owner=None):
        self.store_owner = store_owner
        self.owner = None
        self.signature = ()
        self.entries = OrderedDict()
        self.size = 0
        self.hits = self.misses = self.stores = self.evictions = self.resets = 0

    def copy_for_store(self, store_owner):
        """Keep copied audit-scope dictionaries isolated, including their LRU."""
        result = type(self)(store_owner)
        result.owner = self.owner
        result.signature = self.signature
        result.entries = self.entries.copy()
        result.size = self.size
        return result

    def bind(self, owner, signature):
        if self.owner is not owner or not (
            len(self.signature) == len(signature)
            and all(a is b for a, b in zip(self.signature, signature))
        ):
            self.entries.clear()
            self.size = 0
            self.owner = owner
            self.signature = signature
            self.resets += 1

    def get(self, key):
        saved = self.entries.get(key)
        if saved is None:
            self.misses += 1
            return None
        self.entries.move_to_end(key)
        self.hits += 1
        return marshal.loads(saved[0])

    def put(self, key, facts):
        try:
            encoded = marshal.dumps(facts, 4)
            size = len(marshal.dumps(key, 4)) + len(encoded) + 256
        except (TypeError, ValueError, OverflowError, RecursionError):
            return
        if size > self.MAX_BYTES or self.MAX_ENTRIES < 1:
            return
        old = self.entries.pop(key, None)
        if old is not None:
            self.size -= old[1]
        while self.entries and (
            len(self.entries) >= self.MAX_ENTRIES or self.size + size > self.MAX_BYTES
        ):
            _, old = self.entries.popitem(last=False)
            self.size -= old[1]
            self.evictions += 1
        self.entries[key] = (encoded, size)
        self.size += size
        self.stores += 1
