from __future__ import annotations

import json
import os
from pathlib import Path

import pytest


def test_atomic_write_state_retries_transient_windows_replace_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from chan_bsp.online import journal

    path = tmp_path / "online_state.json"
    real_replace = os.replace
    replace_calls = 0
    sleeps: list[float] = []

    def transient_replace(source: Path, target: Path) -> None:
        nonlocal replace_calls
        replace_calls += 1
        if replace_calls < 3:
            raise PermissionError(5, "transient Windows sharing violation")
        real_replace(source, target)

    monkeypatch.setattr(journal.os, "replace", transient_replace)
    monkeypatch.setattr(journal.time, "sleep", sleeps.append)

    journal.atomic_write_state(path, {"generation": 42})

    assert replace_calls == 3
    assert sleeps == [0.01, 0.02]
    assert json.loads(path.read_text(encoding="utf-8")) == {"generation": 42}
    assert path.read_text(encoding="utf-8") == '{"generation":42}\n'
    assert not path.with_name(path.name + f".tmp.{os.getpid()}").exists()


def test_atomic_write_state_exhausts_retry_budget_and_removes_temp_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from chan_bsp.online import journal

    path = tmp_path / "online_state.json"
    replace_calls = 0

    def permanently_locked(source: Path, target: Path) -> None:
        nonlocal replace_calls
        replace_calls += 1
        raise PermissionError(5, "persistent Windows sharing violation")

    monkeypatch.setattr(journal.os, "replace", permanently_locked)
    monkeypatch.setattr(journal.time, "sleep", lambda _: None)

    with pytest.raises(PermissionError, match="persistent Windows sharing violation"):
        journal.atomic_write_state(path, {"generation": 43})

    assert replace_calls == journal.ATOMIC_REPLACE_MAX_ATTEMPTS
    assert not path.exists()
    assert not path.with_name(path.name + f".tmp.{os.getpid()}").exists()
