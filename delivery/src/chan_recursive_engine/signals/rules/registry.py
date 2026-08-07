from __future__ import annotations

from typing import Mapping

from .base import RealtimeSignalRule


def get_enabled_realtime_signal_rules(config: Mapping[str, object] | None = None) -> list[RealtimeSignalRule]:
    _ = dict(config or {})
    return []
