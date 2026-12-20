"""Local health of the single MT5 reader, independent of market activity."""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

from .minute_feed import _atomic_json

SCHEMA = "chan_mt5_link_v1"
FILENAME = "_connection.status"
STATES = frozenset({"starting", "connected", "disconnected", "reconnecting", "stopped", "unavailable"})
MAX_AGE = 30


class LinkHealth:
    """Only the broker owning the terminal may publish a positive heartbeat."""

    def __init__(self, root: str | Path | None, session_id: str):
        self.target = Path(root) / FILENAME if root and session_id else None
        self.session_id = session_id
        self._last = ""
        self._next = 0.0

    def update(self, status: str) -> None:
        if self.target is None:
            return
        if status not in STATES:
            status = "unavailable"
        tick = time.monotonic()
        if status == self._last and tick < self._next:
            return
        try:
            _atomic_json(self.target, dict(schema=SCHEMA, session_id=self.session_id,
                                           heartbeat=int(time.time()), status=status))
        except OSError:
            # Never stop quotes for a telemetry failure. The last heartbeat expires.
            self._next = tick + 1
        else:
            self._next = tick + 5
        self._last = status


def read_link_status(path: str | Path, *, session_id: str, now: float) -> dict:
    def unavailable(reason):
        return {"status": "unavailable", "heartbeat": 0, "reason": reason}

    try:
        data = json.loads(Path(path).read_bytes())
    except (OSError, ValueError, TypeError, RecursionError):
        return unavailable("missing_or_unreadable")
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return unavailable("invalid")
    if not session_id or data.get("session_id") != session_id:
        return unavailable("wrong_session")
    heartbeat, status = data.get("heartbeat"), data.get("status")
    if (not isinstance(status, str) or status not in STATES
            or type(heartbeat) is not int or not 0 < heartbeat < 2**53
            or type(now) not in (int, float) or not 0 < now < 2**53 or not math.isfinite(now)):
        return unavailable("invalid")
    if not 0 <= now - heartbeat <= MAX_AGE:
        return unavailable("expired")
    return {"status": status, "heartbeat": heartbeat, "reason": ""}
