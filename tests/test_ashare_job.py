"""Offline scheduler and local authorization checks. Never register real tasks."""
import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
import ashare_job as job
from a_share_scanner import current_recipient as recipient
from a_share_scanner import current_delivery as delivery


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(job, "ROOT", tmp_path)
    monkeypatch.setattr(job, "TradingCalendar", lambda _: SimpleNamespace(status=lambda day: "OPEN"))
    monkeypatch.setattr(job, "_telegram", lambda *_a, **_kw: pytest.fail("no external calls"))
    return tmp_path


def test_no_run_before_time_or_when_closed(isolated, monkeypatch):
    monkeypatch.setattr(job.subprocess, "run", lambda *_a, **_kw: pytest.fail("no launch"))
    assert job.execute("intraday", datetime(2026, 12, 21, 9, 19))["status"] == "SKIPPED_TIME"
    assert job.execute("daily", datetime(2026, 12, 21, 15, 59))["status"] == "SKIPPED_TIME"
    assert job.execute("daily", datetime(2026, 12, 21, 16))["status"] == "RECIPIENT_REQUIRED"
    monkeypatch.setattr(job, "TradingCalendar", lambda _: SimpleNamespace(status=lambda day: "CLOSED"))
    assert job.execute("intraday", datetime(2026, 12, 21, 9, 20))["status"] == "SKIPPED"


def test_monitor_existing_and_never_retry(isolated, monkeypatch):
    calls = []
    def launch(argv, **_):
        calls.append(argv)
        return SimpleNamespace(returncode=0, stdout='{"status":"LAUNCHED"}')
    monkeypatch.setattr(job.subprocess, "run", launch)
    monkeypatch.setattr(job, "monitor", lambda *args: {"ok":False, "status":"TIMEOUT"})
    at = datetime(2026, 12, 21, 9, 20)
    assert not job.execute("intraday", at)["ok"]
    (isolated / job.INTRADAY / str(at.date())).mkdir(parents=True)
    assert not job.execute("intraday", at)["ok"]
    assert len(calls) == 1 and calls[0][-1] == "--intraday"


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_explicit_recipient_is_local_and_cannot_override_history(isolated):
    token = "101:" + "a" * 30
    chat = "-123456"
    recipient.save_enrollment(isolated, token, chat)
    binding = isolated / recipient.BINDING
    assert token.encode() not in binding.read_bytes()
    client = delivery._load_client(isolated)
    h = hashlib.sha256(chat.encode()).hexdigest()
    delivery._verify_authorized_chat(isolated, h)
    with pytest.raises(ValueError):
        delivery._verify_authorized_chat(isolated, "0" * 64)
    old = isolated / recipient.LEGACY
    old.parent.mkdir(parents=True)
    old.write_text(json.dumps({"status":"FAILED","delivery":{"chat_hash":h}}))
    with pytest.raises(ValueError):
        delivery._verify_authorized_chat(isolated, h)
    binding.write_bytes(b"damaged")
    with pytest.raises(RuntimeError):
        delivery._load_client(isolated)


def test_no_enrollment_without_consent(isolated, monkeypatch):
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda _msg: "")
    with pytest.raises(ValueError):
        job._enroll()
    assert not (isolated / recipient.BINDING).exists()
