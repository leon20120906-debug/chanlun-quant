from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
import update_guard


def _reply(**values):
    payload = dict(schema="chan9.update-activity.v1", process_count=0,
                   task_count=0, uncertain_count=0)
    payload.update(values)
    return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")


def test_idle_passes_and_uses_environment_not_command_line(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(update_guard.os, "name", "nt")
    monkeypatch.setattr(update_guard.shutil, "which", lambda _name: r"C:\Windows\powershell.exe")

    def run(args, **kwargs):
        seen.update(args=args, kwargs=kwargs)
        return _reply()

    monkeypatch.setattr(update_guard.subprocess, "run", run)
    update_guard.assert_idle(tmp_path)
    assert str(tmp_path.resolve()) not in " ".join(seen["args"])
    assert seen["kwargs"]["env"]["CHAN9_UPDATE_ROOT"] == str(tmp_path.resolve())
    assert seen["kwargs"]["capture_output"] is True


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"process_count": 1}, "程序正在运行"),
        ({"task_count": 1}, "自动任务正在运行或即将触发"),
        ({"uncertain_count": 1}, "无法确认"),
    ],
)
def test_activity_blocks_without_details(tmp_path, monkeypatch, values, message):
    monkeypatch.setattr(update_guard, "_inspect", lambda _root: {
        "schema": "chan9.update-activity.v1", "process_count": values.get("process_count", 0),
        "task_count": values.get("task_count", 0), "uncertain_count": values.get("uncertain_count", 0),
    })
    with pytest.raises(RuntimeError, match=message) as failure:
        update_guard.assert_idle(tmp_path)
    assert str(tmp_path) not in str(failure.value)


@pytest.mark.parametrize(
    "reply",
    [
        SimpleNamespace(returncode=1, stdout="", stderr="secret command line"),
        SimpleNamespace(returncode=0, stdout="not json", stderr=""),
        SimpleNamespace(returncode=0, stdout='{"schema":"wrong"}', stderr=""),
    ],
)
def test_query_failure_is_fail_closed(tmp_path, monkeypatch, reply):
    monkeypatch.setattr(update_guard.os, "name", "nt")
    monkeypatch.setattr(update_guard.shutil, "which", lambda _name: "powershell.exe")
    monkeypatch.setattr(update_guard.subprocess, "run", lambda *_a, **_kw: reply)
    with pytest.raises(RuntimeError) as failure:
        update_guard.assert_idle(tmp_path)
    assert "secret command line" not in str(failure.value)


def test_other_root_is_ignored_by_successful_inspection(tmp_path, monkeypatch):
    monkeypatch.setattr(update_guard, "_inspect", lambda _root: {
        "schema": "chan9.update-activity.v1", "process_count": 0,
        "task_count": 0, "uncertain_count": 0,
    })
    update_guard.assert_idle(tmp_path)
