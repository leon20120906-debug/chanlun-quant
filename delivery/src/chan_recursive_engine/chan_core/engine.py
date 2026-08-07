"""Core engine compatibility wrapper."""

from .Chan import CChan


class ChanEngine(CChan):
    """Alias class reserved for the new core namespace."""


__all__ = ["ChanEngine", "CChan"]
