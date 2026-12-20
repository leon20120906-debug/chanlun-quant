from __future__ import annotations

import hashlib
import io
import json
import sys
import urllib.error
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths
add_project_paths()

from a_share_scanner.telegram_delivery import (  # noqa: E402
    DeliveryProviderError,
    DeliveryState,
    DeliveryUncertain,
    TelegramDelivery,
    TelegramDeliveryStore,
    derive_receipt_hmac_key,
    chunk_message,
    telegram_html_to_plaintext,
)
from a_share.run_daily_recommendation import build_telegram_message  # noqa: E402


TEST_CHAT_ID = "test-chat"
TEST_CHAT_HASH = hashlib.sha256(TEST_CHAT_ID.encode("utf-8")).hexdigest()
TEST_HMAC_KEY = derive_receipt_hmac_key("test-token")


def _ack(text: str, message_id: int = 1) -> dict[str, object]:
    return {
        "ok": True,
        "result": {
            "message_id": message_id,
            "chat": {"id": TEST_CHAT_ID},
            "text": telegram_html_to_plaintext(text),
        },
    }


def test_telegram_delivery_is_idempotent_and_uncertain_is_not_retried(tmp_path: Path) -> None:
    calls: list[str] = []
    delivery = TelegramDelivery(tmp_path / "delivery.json")
    first = delivery.deliver(
        trade_date="2026-07-31",
        run_id="r1",
        message="hello",
        send=lambda text: (calls.append(text) or _ack(text)),
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
    )
    second = delivery.deliver(
        trade_date="2026-07-31",
        run_id="r1",
        message="hello",
        send=lambda text: (calls.append(text) or _ack(text)),
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
    )
    assert first[0]["state"] == DeliveryState.SENT.value
    assert second[0]["state"] == DeliveryState.SENT.value
    assert calls == ["hello"]
    uncertain = TelegramDelivery(tmp_path / "uncertain.json")
    result = uncertain.deliver(
        trade_date="2026-07-31",
        run_id="r1",
        message="x",
        send=lambda text: (_ for _ in ()).throw(RuntimeError("network")),
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
    )
    assert result[0]["state"] == DeliveryState.UNCERTAIN.value
    retry = uncertain.deliver(
        trade_date="2026-07-31",
        run_id="r1",
        message="x",
        send=lambda text: calls.append(text),
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
    )
    assert retry[0]["state"] == DeliveryState.UNCERTAIN.value


def test_http_error_context_is_non_secret_and_uncertain_is_not_retried(
    tmp_path: Path,
) -> None:
    token = "secret-bot-token"
    response_body = "secret-provider-body"
    exception_text = "secret-wrapper-message"
    calls = 0
    state_path = tmp_path / "http-error.json"
    delivery = TelegramDelivery(state_path)

    def fail_with_http_error(_text: str):
        nonlocal calls
        calls += 1
        cause = urllib.error.HTTPError(
            url=f"https://api.telegram.org/bot{token}/sendMessage",
            code=502,
            msg=response_body,
            hdrs=None,
            fp=io.BytesIO(response_body.encode("utf-8")),
        )
        raise RuntimeError(exception_text) from cause

    first = delivery.deliver(
        trade_date="2026-11-04",
        run_id="http-error",
        message="private-message-text",
        send=fail_with_http_error,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
    )
    assert first[0]["state"] == DeliveryState.UNCERTAIN.value
    assert first[0]["error_context"] == {
        "schema_version": "telegram_delivery_error_v1",
        "stage": "send_request",
        "exception_type": "RuntimeError",
        "cause_type": "HTTPError",
        "http_status": 502,
    }

    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    raw = json.dumps(persisted, ensure_ascii=False)
    for secret in (
        token,
        response_body,
        exception_text,
        "private-message-text",
        "api.telegram.org",
        TEST_CHAT_ID,
    ):
        assert secret not in raw

    second = delivery.deliver(
        trade_date="2026-11-04",
        run_id="http-error",
        message="private-message-text",
        send=lambda _text: pytest.fail("UNCERTAIN delivery must not be sent again"),
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
    )
    assert second[0]["state"] == DeliveryState.UNCERTAIN.value
    assert calls == 1


def test_url_error_reason_keeps_safe_errno_and_deep_stack_without_secrets(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "url-error.json"
    secret_path = tmp_path / "secret-directory" / "secret-filename.txt"
    secret_reason = "secret-os-error-message"
    secret_url = "https://api.telegram.org/botsecret-token/sendMessage"
    calls = 0
    delivery = TelegramDelivery(state_path)

    def _raise_sensitive_missing_file() -> None:
        raise FileNotFoundError(2, secret_reason, str(secret_path))

    def _middle_frame() -> None:
        _raise_sensitive_missing_file()

    def fail_with_url_error(_text: str):
        nonlocal calls
        calls += 1
        try:
            _middle_frame()
        except FileNotFoundError as reason:
            raise RuntimeError(secret_url) from urllib.error.URLError(reason)

    first = delivery.deliver(
        trade_date="2026-11-04",
        run_id="url-error",
        message="secret-message-content",
        send=fail_with_url_error,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
    )
    context = first[0]["error_context"]
    assert first[0]["state"] == DeliveryState.UNCERTAIN.value
    assert context["stage"] == "send_request"
    assert context["exception_type"] == "RuntimeError"
    assert context["cause_type"] == "URLError"
    assert context["url_error_reason_type"] == "FileNotFoundError"
    assert context["url_error_reason_errno"] == 2
    assert len(context["url_error_reason_traceback"]) <= 12
    assert any(
        frame["function"] == "_raise_sensitive_missing_file"
        for frame in context["url_error_reason_traceback"]
    )
    assert all(
        set(frame) == {"file_basename", "function", "line"}
        for frame in context["url_error_reason_traceback"]
    )

    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    raw = json.dumps(persisted, ensure_ascii=False)
    for secret in (
        str(tmp_path),
        str(secret_path),
        "secret-directory",
        "secret-filename.txt",
        secret_reason,
        secret_url,
        "secret-token",
        "secret-message-content",
        TEST_CHAT_ID,
    ):
        assert secret not in raw

    second = delivery.deliver(
        trade_date="2026-11-04",
        run_id="url-error",
        message="secret-message-content",
        send=lambda _text: pytest.fail("UNCERTAIN delivery must not be sent again"),
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
    )
    assert second[0]["state"] == DeliveryState.UNCERTAIN.value
    assert calls == 1


def test_telegram_delivery_blocks_unresolved_other_run_and_identity_mismatch(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    delivery = TelegramDelivery(path)
    delivery.deliver(
        trade_date="2026-07-31",
        run_id="r1",
        message="hello",
        report_sha256="report",
        chat_hash=TEST_CHAT_HASH,
        canonical_reports_digest="semantic",
        send=_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
    )
    payload = __import__("json").loads(path.read_text(encoding="utf-8"))
    record = next(iter(payload["deliveries"].values()))
    record["state"] = DeliveryState.UNCERTAIN.value
    record["run_id"] = "old-run"
    payload["deliveries"][record["delivery_key"]] = record
    path.write_text(__import__("json").dumps(payload), encoding="utf-8")
    with pytest.raises(DeliveryUncertain, match="unresolved Telegram delivery"):
        delivery.deliver(
            trade_date="2026-07-31",
            run_id="new-run",
            message="hello",
            report_sha256="report",
            chat_hash=TEST_CHAT_HASH,
            canonical_reports_digest="semantic",
            send=lambda _text: pytest.fail("ambiguous delivery must not send"),
            target_chat_id=TEST_CHAT_ID,
            provider_hmac_key=TEST_HMAC_KEY,
        )


def test_generic_transition_cannot_fabricate_sent_without_provider_ack(tmp_path: Path) -> None:
    store = TelegramDeliveryStore(tmp_path / "state.json")
    store.prepare(
        "key",
        trade_date="2026-07-31",
        run_id="run",
        chunk_index=0,
        chunk_sha256="chunk",
        report_sha256="report",
        chat_hash="chat",
        kind="a_share_daily_report",
        canonical_reports_digest="digest",
    )
    store.transition("key", DeliveryState.IN_FLIGHT)
    with pytest.raises(DeliveryProviderError, match="provider acknowledgement"):
        store.transition("key", DeliveryState.SENT)
    assert store.get("key")["state"] == DeliveryState.IN_FLIGHT.value


def test_missing_provider_ack_never_persists_sent(tmp_path: Path) -> None:
    result = TelegramDelivery(tmp_path / "state.json").deliver(
        trade_date="2026-07-31",
        run_id="run",
        message="hello",
        send=lambda _text: None,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
    )
    assert result[0]["state"] == DeliveryState.UNCERTAIN.value


def test_telegram_html_ack_is_verified_against_plaintext_not_raw_markup(tmp_path: Path) -> None:
    result = TelegramDelivery(tmp_path / "state.json").deliver(
        trade_date="2026-08-03",
        run_id="run",
        message="<b>hello</b>",
        send=_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
    )
    assert result[0]["state"] == DeliveryState.SENT.value
    assert result[0]["provider_text_sha256"] == hashlib.sha256(b"hello").hexdigest()
    assert result[0]["expected_plaintext_sha256"] == hashlib.sha256(b"hello").hexdigest()
    assert result[0]["chunk_sha256"] != result[0]["expected_plaintext_sha256"]


def test_telegram_html_entities_and_wrong_plaintext_are_fail_closed(tmp_path: Path) -> None:
    entity = TelegramDelivery(tmp_path / "entity.json").deliver(
        trade_date="2026-08-03",
        run_id="entity",
        message="<b>A &amp; B</b>",
        send=_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
    )
    assert entity[0]["state"] == DeliveryState.SENT.value
    assert entity[0]["provider_text_sha256"] == hashlib.sha256(b"A & B").hexdigest()
    wrong = TelegramDelivery(tmp_path / "wrong.json").deliver(
        trade_date="2026-08-03",
        run_id="wrong",
        message="<b>hello</b>",
        send=lambda text: _ack("wrong"),
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
    )
    assert wrong[0]["state"] == DeliveryState.UNCERTAIN.value


def test_real_html_report_chunks_have_deterministic_plaintext_receipts(tmp_path: Path) -> None:
    message = build_telegram_message(
        trade_date="2026-08-03",
        summary={"success_count": 1, "failure_count": 0},
        candidates=[
            {
                "analysis_lane": "historical_morphology",
                "side": "buy",
                "candidate_bucket": "confirmed",
                "symbol": "SH.600000",
                "name": "A & B",
                "bsp_code": "2B",
                "event_time": "2026-08-03T15:00:00",
                "event_price": 10,
                "invalidation": {"price": 9},
                "first_observed_trade_date": "2026-08-03",
                "historical_claim_revision": "v1",
            }
        ],
        max_items_per_bucket=1,
    )
    records = TelegramDelivery(tmp_path / "report.json").deliver(
        trade_date="2026-08-03",
        run_id="report",
        message=message,
        send=_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
        max_chars=120,
    )
    assert records
    assert all(item["state"] == DeliveryState.SENT.value for item in records)
    assert all(item["expected_plaintext_sha256"] == item["provider_text_sha256"] for item in records)


def test_daily_report_chunks_keep_complete_rows_and_verify_trimmed_acks(tmp_path: Path) -> None:
    rows = [f"{i}. 测试股票 sz.{i:06d}｜参考收盘 10｜目标 12｜上行空间 20.00%" for i in range(1,257)]
    message = "<b>11月3日结构目标价补充版</b>\n\n"+"\n".join(rows)
    chunks = chunk_message(message,max_chars=3500)
    received_rows = [line for chunk in chunks for line in chunk.splitlines() if "测试股票" in line]
    assert received_rows == rows
    assert all(len(chunk)<=3500 and telegram_html_to_plaintext(chunk)==telegram_html_to_plaintext(chunk).strip()
               for chunk in chunks)
    def trimmed_ack(text):
        result = _ack(text)
        result["result"]["text"] = result["result"]["text"].strip()
        return result
    records = TelegramDelivery(tmp_path/"trim.json").deliver(
        trade_date="2026-11-03",run_id="complete-lines",message=message,
        send=trimmed_ack,target_chat_id=TEST_CHAT_ID,provider_hmac_key=TEST_HMAC_KEY,max_chars=3500)
    assert len(records)==len(chunks) and all(row["state"]=="SENT" for row in records)
    wrong = TelegramDelivery(tmp_path/"wrong-ack.json").deliver(
        trade_date="2026-11-03",run_id="wrong-text",message="hello",
        send=lambda text:_ack("wrong"),target_chat_id=TEST_CHAT_ID,provider_hmac_key=TEST_HMAC_KEY)
    assert wrong[0]["state"]=="UNCERTAIN"
    assert wrong[0]["provider_ack_diagnostic"]["reason"]=="RETURNED_TEXT_HASH_MISMATCH"
    assert wrong[0]["provider_ack_diagnostic"]["message_id"]==1
    assert "text" not in wrong[0]["provider_ack_diagnostic"]
