"""Append-only state transition and atomic persistence helpers."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any


ATOMIC_REPLACE_MAX_ATTEMPTS = 10
_ATOMIC_REPLACE_INITIAL_DELAY_SECONDS = 0.01
_ATOMIC_REPLACE_MAX_DELAY_SECONDS = 0.5


def append_transition(
    state: dict[str, Any],
    *,
    setup: dict[str, Any],
    to_state: str,
    clock: dict[str, Any],
    reason: str,
) -> None:
    from_state = str(setup.get("state") or "")
    setup["state"] = str(to_state)
    setup["decision_cutoff_time"] = str(clock["as_of_bar_close_time"])
    setup["last_generation"] = int(clock["generation_seq"])
    event_id = str(setup.get("event_id") or "")
    if (
        to_state == "CANCELLED" and event_id and reason != "rules_revision_changed"
        and (setup.get("last_event") or {}).get("schema_version") == "chan_bsp_event_v1"
    ):
        retired = state.setdefault("retired_event_ids", [])
        if event_id not in retired:
            retired.append(event_id)
    state["signal_journal"].append(
        {
            "journal_seq": len(state["signal_journal"]) + 1,
            **({"opportunity_id": setup["opportunity_id"]} if setup.get("opportunity_id") else {}),
            "hypothesis_id": str(setup["hypothesis_id"]),
            "event_id": event_id,
            "event_revision": str(setup.get("event_revision") or ""),
            "from_state": from_state,
            "to_state": str(to_state),
            "reason": str(reason),
            "as_of_bar_seq": int(clock["as_of_bar_seq"]),
            "decision_cutoff_time": str(clock["as_of_bar_close_time"]),
            "generation_seq": int(clock["generation_seq"]),
            "snapshot_revision": str(clock["snapshot_revision"]),
            "rules_revision": str(clock["rules_revision"]),
        }
    )


def atomic_write_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".tmp.{os.getpid()}")
    try:
        temporary.write_text(
            json.dumps(
                state,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n",
            encoding="utf-8",
        )
        for attempt in range(ATOMIC_REPLACE_MAX_ATTEMPTS):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:
                if attempt + 1 >= ATOMIC_REPLACE_MAX_ATTEMPTS:
                    raise
                delay = min(
                    _ATOMIC_REPLACE_INITIAL_DELAY_SECONDS * (2**attempt),
                    _ATOMIC_REPLACE_MAX_DELAY_SECONDS,
                )
                time.sleep(delay)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


__all__ = [
    "ATOMIC_REPLACE_MAX_ATTEMPTS",
    "append_transition",
    "atomic_write_state",
]
