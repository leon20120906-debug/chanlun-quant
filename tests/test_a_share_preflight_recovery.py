from __future__ import annotations

import json
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from a_share import run_daily_once as daily


def test_read_only_preflight_allows_proxy_reconnection_window(monkeypatch):
    elapsed = 0.0
    calls = []

    def sleep(seconds):
        nonlocal elapsed
        elapsed += seconds

    class Client:
        def __init__(self, **kwargs):
            pass

        def _request_json(self, method, payload):
            assert method == "getMe" and payload == {}
            calls.append(elapsed)
            if elapsed < 10.0:
                raise RuntimeError("private-wrapper") from urllib.error.URLError(
                    FileNotFoundError(2, "private-transport-detail")
                )
            return {"ok": True, "result": {"id": 1}}

    monkeypatch.setattr(daily, "TelegramClient", Client)
    monkeypatch.setattr(daily, "sleep", sleep)
    result = daily._telegram_network_preflight(
        Path("unused.json"), credentials={"bot_token": "test-token", "chat_id": "test-chat"},
    )
    assert result["status"] == "READY" and result["attempts"] == 3
    assert calls == [0.0, 2.0, 10.0]
    assert [item["attempts"] for item in result["recovered_errors"]] == [1, 2]
    assert all(item["url_error_reason_type"] == "FileNotFoundError" for item in result["recovered_errors"])


def test_preflight_keeps_only_safe_transport_stack_fields():
    def handshake_probe():
        raise FileNotFoundError(2, "private-reason", "C:/private/proxy.sock")

    try:
        try:
            handshake_probe()
        except FileNotFoundError as reason:
            raise urllib.error.URLError(reason) from reason
    except urllib.error.URLError as cause:
        try:
            raise RuntimeError("private-wrapper") from cause
        except RuntimeError as error:
            context = daily._telegram_network_error_context(error, attempts=3)
    assert context["url_error_reason_type"] == "FileNotFoundError"
    assert context["url_error_reason_traceback"][-1]["function"] == "handshake_probe"
    assert context["stage"] == "getMe"
    assert "private" not in json.dumps(context)
