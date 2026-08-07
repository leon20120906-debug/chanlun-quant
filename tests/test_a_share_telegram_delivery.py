from __future__ import annotations

import sys
import hashlib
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
