from __future__ import annotations

from typing import Any, Mapping, Protocol, Sequence

from ..context import SignalContext
from ..models import RealtimeSignal


class RealtimeSignalRule(Protocol):
    rule_id: str
    levels: set[str]

    def evaluate(self, context: SignalContext) -> Sequence[RealtimeSignal | Mapping[str, Any]]:
        ...
