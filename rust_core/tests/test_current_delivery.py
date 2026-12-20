from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from a_share_scanner import current_delivery as delivery
from a_share_scanner.telegram_delivery import telegram_html_to_plaintext


class FakeTelegramClient:
    def __init__(self, *, fail_body: bool = False) -> None:
        self.bot_token = "test-token"
        self.chat_id = "test-chat"
        self.timeout = 1
        self.fail_body = fail_body
        self.body_calls = 0
        self.document_calls = 0
        self.uploaded = b""
        self.filename = ""

    def send_message(self, text: str) -> dict[str, Any]:
        self.body_calls += 1
        if self.fail_body:
            raise OSError("offline simulated failure")
        return {
            "ok": True,
            "result": {
                "message_id": 100 + self.body_calls,
                "chat": {"id": self.chat_id},
                "text": telegram_html_to_plaintext(text),
            },
        }

    def send_document(self, path: str | Path, *, caption: str = "") -> dict[str, Any]:
        assert "L0" in caption and "预测" not in caption
        self.document_calls += 1
        source = Path(path)
        self.uploaded = source.read_bytes()
        self.filename = source.name
        return {
            "ok": True,
            "result": {
                "message_id": 900,
                "chat": {"id": self.chat_id},
                "caption": caption,
                "document": {
                    "file_name": self.filename,
                    "file_size": len(self.uploaded),
                    "file_id": "file-id",
                    "file_unique_id": "unique-id",
                },
            },
        }

    def _request_json(
        self, method: str, data: Mapping[str, Any], *, files: Any = None
    ) -> dict[str, Any]:
        assert method == "getFile"
        assert data == {"file_id": "file-id"}
        return {
            "ok": True,
            "result": {
                "file_id": "file-id",
                "file_unique_id": "unique-id",
                "file_size": len(self.uploaded),
                "file_path": f"documents/{self.filename}",
            },
        }

    def download_file(self, file_path: str) -> bytes:
        assert file_path == f"documents/{self.filename}"
        return self.uploaded


def _inputs(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "root"
    old_state = root / "var" / "a_share" / "state" / "daily_once"
    old_state.mkdir(parents=True)
    old_state.joinpath("last_run.json").write_text(
        json.dumps({
            "schema_version": "a_share_daily_once_receipt_v1",
            "status": "SUCCEEDED",
            "delivery": {
                "status": "SENT",
                "chat_hash": hashlib.sha256(b"test-chat").hexdigest(),
            },
        }),
        encoding="utf-8",
    )
    run_dir = tmp_path / "run" / "2026-12-11"
    run_dir.mkdir(parents=True)
    chart = run_dir / "current_l0_charts.html"
    chart.write_text("<!doctype html><title>current L0</title>", encoding="utf-8")
    return root, run_dir, chart


def test_verified_body_and_chart_are_exactly_once(tmp_path: Path, monkeypatch) -> None:
    root, run_dir, chart = _inputs(tmp_path)
    client = FakeTelegramClient()
    monkeypatch.setattr(delivery, "_load_client", lambda _root: client)
    monkeypatch.setattr(delivery.time, "sleep", lambda _seconds: None)
    body = "\n".join(["<b>当下 L0 买点</b>", *(f"sh.600000 条目 {i}" for i in range(450))])

    first = delivery.deliver_current(
        root=root, run_dir=run_dir, trade_date="2026-12-11", run_id="run-1",
        body=body, chart_path=chart,
    )
    assert first["status"] == "SENT"
    assert first["body_status"] == "SENT"
    assert first["chart_status"] == "SENT"
    assert first["chart_message_id"] == 900
    assert first["body_sha256"] == hashlib.sha256(body.encode("utf-8")).hexdigest()
    assert first["attachment_sha256"] == hashlib.sha256(chart.read_bytes()).hexdigest()
    assert Path(first["body_receipt_path"]).is_file()
    assert Path(first["chart_receipt_path"]).is_file()
    assert Path(first["verified_receipt_path"]).is_file()
    (run_dir / "body.txt").write_text(body, encoding="utf-8")
    (run_dir / "daily_buy_charts.html").write_bytes(chart.read_bytes())
    checked = delivery.verify_current_receipts(root=root, run_dir=run_dir, run_id="run-1")
    assert checked["status"] == "VERIFIED" and checked["chart_message_id"] == 900
    assert client.body_calls > 1
    body_calls = client.body_calls

    second = delivery.deliver_current(
        root=root, run_dir=run_dir, trade_date="2026-12-11", run_id="run-2",
        body=body, chart_path=chart,
    )
    assert second["status"] == "ALREADY_SENT"
    assert second["body_status"] == "ALREADY_SENT"
    assert second["chart_status"] == "ALREADY_SENT"
    assert client.body_calls == body_calls
    assert client.document_calls == 1


def test_uncertain_body_is_not_retried_and_chart_is_not_sent(
    tmp_path: Path, monkeypatch
) -> None:
    root, run_dir, chart = _inputs(tmp_path)
    client = FakeTelegramClient(fail_body=True)
    monkeypatch.setattr(delivery, "_load_client", lambda _root: client)

    first = delivery.deliver_current(
        root=root, run_dir=run_dir, trade_date="2026-12-11", run_id="run-1",
        body="当下买点", chart_path=chart,
    )
    second = delivery.deliver_current(
        root=root, run_dir=run_dir, trade_date="2026-12-11", run_id="run-1",
        body="当下买点", chart_path=chart,
    )
    assert first["body_status"] == second["body_status"] == "UNCERTAIN"
    assert first["chart_status"] == second["chart_status"] == "NOT_SENT"
    assert client.body_calls == 1
    assert client.document_calls == 0


def test_same_date_changed_identity_fails_closed(tmp_path: Path, monkeypatch) -> None:
    root, run_dir, chart = _inputs(tmp_path)
    client = FakeTelegramClient()
    monkeypatch.setattr(delivery, "_load_client", lambda _root: client)
    monkeypatch.setattr(delivery.time, "sleep", lambda _seconds: None)
    delivery.deliver_current(
        root=root, run_dir=run_dir, trade_date="2026-12-11", run_id="run-1",
        body="原正文", chart_path=chart,
    )
    sent = (client.body_calls, client.document_calls)

    changed = delivery.deliver_current(
        root=root, run_dir=run_dir, trade_date="2026-12-11", run_id="run-2",
        body="修改后的正文", chart_path=chart,
    )
    assert changed["status"] == "UNCERTAIN"
    assert changed["reason"] == "same_date_identity_mismatch"
    assert (client.body_calls, client.document_calls) == sent


def test_changed_recipient_is_rejected_before_send(tmp_path: Path, monkeypatch) -> None:
    root, run_dir, chart = _inputs(tmp_path)
    receipt = root / "var" / "a_share" / "state" / "daily_once" / "last_run.json"
    value = json.loads(receipt.read_text(encoding="utf-8"))
    value["delivery"]["chat_hash"] = hashlib.sha256(b"other-chat").hexdigest()
    receipt.write_text(json.dumps(value), encoding="utf-8")
    client = FakeTelegramClient()
    monkeypatch.setattr(delivery, "_load_client", lambda _root: client)

    result = delivery.deliver_current(
        root=root, run_dir=run_dir, trade_date="2026-12-11", run_id="run-1",
        body="当下买点", chart_path=chart,
    )
    assert result["status"] == "NOT_SENT"
    assert result["reason"] == "authorized_recipient_mismatch"
    assert client.body_calls == client.document_calls == 0
