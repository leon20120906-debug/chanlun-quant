from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Mapping


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths

add_project_paths()

from a_share_scanner import telegram_document_delivery as document_delivery  # noqa: E402


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


class FakeTelegramClient:
    def __init__(self, *, chat_id: str = "test-chat", bot_token: str = "test-token") -> None:
        self.chat_id = chat_id
        self.bot_token = bot_token
        self.timeout = 1
        self.send_count = 0
        self.get_file_count = 0
        self.fail_download = False
        self.uploaded = b""
        self.filename = ""
        self.file_id = "file-id-1"
        self.file_unique_id = "unique-id-1"

    def send_document(self, path: str | Path, *, caption: str = "") -> dict[str, Any]:
        self.send_count += 1
        payload = Path(path)
        self.uploaded = payload.read_bytes()
        self.filename = payload.name
        return {
            "ok": True,
            "result": {
                "message_id": 4316,
                "chat": {"id": self.chat_id},
                "caption": caption,
                "document": {
                    "file_name": self.filename,
                    "file_size": len(self.uploaded),
                    "file_id": self.file_id,
                    "file_unique_id": self.file_unique_id,
                },
            },
        }

    def _request_json(
        self, method: str, data: Mapping[str, Any], *, files: Any = None
    ) -> dict[str, Any]:
        assert method == "getFile"
        assert data == {"file_id": self.file_id}
        self.get_file_count += 1
        if self.fail_download:
            raise OSError("simulated read failure")
        return {
            "ok": True,
            "result": {
                "file_id": self.file_id,
                "file_unique_id": self.file_unique_id,
                "file_size": len(self.uploaded),
                "file_path": f"documents/{self.filename}",
            },
        }

    def download_file(self, file_path: str) -> bytes:
        if self.fail_download:
            raise OSError("simulated download failure")
        assert file_path == f"documents/{self.filename}"
        return self.uploaded


def _html(tmp_path: Path) -> tuple[Path, str]:
    path = tmp_path / "daily_buy_charts.html"
    value = b"<!doctype html><meta charset=utf-8><title>buy charts</title>"
    path.write_bytes(value)
    return path, _sha256(value)


def _deliver(tmp_path: Path, client: FakeTelegramClient) -> dict[str, Any]:
    html_path, digest = _html(tmp_path)
    return document_delivery.deliver_html_document(
        html_path=html_path,
        expected_sha256=digest,
        trade_date="2026-11-11",
        run_id="run-1",
        state_root=tmp_path / "state",
        client=client,
    )


def test_ack_download_sha_is_signed_and_sent_reentry_is_read_only(tmp_path: Path) -> None:
    client = FakeTelegramClient()
    first = _deliver(tmp_path, client)
    assert first["status"] == "SENT"
    assert first["uploaded_sha256"] == _sha256(client.uploaded)
    assert first["message_id"] == 4316
    assert client.send_count == 1
    assert client.get_file_count == 1

    receipt = json.loads(Path(first["receipt_path"]).read_text(encoding="utf-8"))
    verified = document_delivery.verify_document_receipt(
        receipt, client=client, download=True
    )
    assert verified["status"] == "VERIFIED"
    assert verified["downloaded_sha256"] == first["uploaded_sha256"]

    get_file_count = client.get_file_count
    second = _deliver(tmp_path, client)
    assert second["status"] == "ALREADY_SENT"
    assert client.send_count == 1
    assert client.get_file_count == get_file_count


def test_ack_download_failure_recovers_read_only_without_reupload(tmp_path: Path) -> None:
    client = FakeTelegramClient()
    client.fail_download = True
    first = _deliver(tmp_path, client)
    assert first["status"] == "UNCERTAIN"
    assert first["stage"] == "download_verification"
    assert client.send_count == 1

    state = json.loads(Path(first["state_path"]).read_text(encoding="utf-8"))
    assert state["status"] == "ACKNOWLEDGED"
    client.fail_download = False
    second = _deliver(tmp_path, client)
    assert second["status"] == "SENT"
    assert second["reason"] == "acknowledged_delivery_recovered"
    assert client.send_count == 1


def test_sending_state_is_a_no_reupload_barrier(tmp_path: Path) -> None:
    client = FakeTelegramClient()
    client.fail_download = True
    first = _deliver(tmp_path, client)
    state_path = Path(first["state_path"])
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["status"] = "SENDING"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    Path(first["receipt_path"]).unlink()

    second = _deliver(tmp_path, client)
    assert second["status"] == "UNCERTAIN"
    assert second["reason"] == "unresolved_upload_barrier"
    assert client.send_count == 1


def test_wrong_chat_or_tampered_sha_does_not_verify(tmp_path: Path) -> None:
    client = FakeTelegramClient()
    result = _deliver(tmp_path, client)
    receipt = json.loads(Path(result["receipt_path"]).read_text(encoding="utf-8"))

    wrong_chat = FakeTelegramClient(chat_id="other-chat")
    assert document_delivery.verify_document_receipt(
        receipt, client=wrong_chat, download=False
    )["status"] == "UNCERTAIN"

    receipt["envelope"]["uploaded_sha256"] = "0" * 64
    assert document_delivery.verify_document_receipt(
        receipt, client=client, download=False
    )["status"] == "UNCERTAIN"
