"""Core config compatibility wrapper."""

from .ChanConfig import CChanConfig


class ChanConfig(CChanConfig):
    """Alias class reserved for the new core namespace."""


__all__ = ["ChanConfig", "CChanConfig"]
