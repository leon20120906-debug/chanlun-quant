from __future__ import annotations

"""Exactly-once Telegram delivery for the current A-share L0 report."""

import hashlib
import json
import re
import time
from datetime import date
from pathlib import Path
from typing import Any, Mapping

from chan_recursive_engine.notify.telegram import TelegramClient, load_telegram_config

from .current_recipient import LEGACY, load_enrollment
from .production_runtime import (
    LockHeldError,
    RunLock,
    atomic_write_json,
    iso_now,
    sha256_file,
)
from .telegram_delivery import (
    DeliveryState,
    TelegramDelivery,
    TelegramDeliveryStore,
    chunk_message,
    derive_receipt_hmac_key,
    receipt_hmac_key_id,
    stable_delivery_key,
)
from .telegram_document_delivery import (
    deliver_html_document,
    verify_document_receipt,
)


SCHEMA_VERSION = "a_share_current_l0_delivery_v1"
SCOPE_SCHEMA_VERSION = "a_share_current_l0_delivery_scope_v1"
BODY_KIND = "a_share_current_l0_body"
STATE_RELATIVE = Path("var") / "a_share" / "state" / "current_l0"
TELEGRAM_CONFIG_RELATIVE = Path("config") / "telegram.local.json"
_SHA256_RE = re.compile(r"[0-9a-f]{64}")


def _load_client(root: Path) -> TelegramClient:
    credentials = load_enrollment(root) or load_telegram_config(root / TELEGRAM_CONFIG_RELATIVE)
    token = str(credentials.get("bot_token") or "").strip()
    chat_id = str(credentials.get("chat_id") or "").strip()
    if not token or not chat_id:
        raise RuntimeError("telegram_config_incomplete")
    return TelegramClient(
        bot_token=token,
        chat_id=chat_id,
        timeout=180,
        pre_request_connect_attempts=3,
    )


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _chat_hash(client: TelegramClient) -> str:
    return _sha256_text(str(client.chat_id))


def _verify_authorized_chat(root: Path, current_chat_hash: str) -> None:
    """Bind the new task to the last explicitly used production recipient."""

    receipt_path = root / LEGACY
    # An existing production receipt always wins, including invalid or pending receipts.
    if not receipt_path.exists() and not receipt_path.is_symlink():
        enrolled = load_enrollment(root)
        if enrolled is not None:
            if _sha256_text(enrolled["chat_id"]) != current_chat_hash:
                raise ValueError("authorized_recipient_mismatch")
            return
    receipt = _read_json(receipt_path)
    delivery = receipt.get("delivery")
    if not isinstance(delivery, Mapping):
        raise ValueError("authorized_recipient_receipt_missing")
    authorized_hash = str(delivery.get("chat_hash") or "").strip().lower()
    if (
        str(receipt.get("status") or "").upper() != "SUCCEEDED"
        or str(delivery.get("status") or "").upper() != "SENT"
        or not _SHA256_RE.fullmatch(authorized_hash)
    ):
        raise ValueError("authorized_recipient_receipt_invalid")
    if authorized_hash != current_chat_hash:
        raise ValueError("authorized_recipient_mismatch")


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("json_object_required")
    return value


def _safe_write_receipt(path: Path, payload: Mapping[str, Any]) -> bool:
    try:
        atomic_write_json(path, payload)
        return True
    except Exception:
        return False


def _base_result(
    *,
    trade_date: str,
    run_id: str,
    body_sha256: str,
    attachment_sha256: str,
    state_root: Path,
    receipt_path: Path,
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "NOT_SENT",
        "trade_date": str(trade_date),
        "run_id": str(run_id),
        "body_status": "NOT_SENT",
        "chart_status": "NOT_SENT",
        "chart_message_id": None,
        "body_sha256": body_sha256,
        "attachment_sha256": attachment_sha256,
        "state_root": str(state_root.resolve()),
        "body_receipt_path": str((state_root / "telegram_delivery.json").resolve()),
        "chart_receipt_path": "",
        "delivery_receipt_path": str(receipt_path.resolve()),
        "verified_receipt_path": "",
        "updated_at": iso_now(),
    }


def _scope_identity(
    *,
    trade_date: str,
    body_sha256: str,
    attachment_sha256: str,
    attachment_name: str,
    chat_hash: str,
) -> dict[str, Any]:
    return {
        "schema_version": SCOPE_SCHEMA_VERSION,
        "trade_date": trade_date,
        "body_sha256": body_sha256,
        "attachment_sha256": attachment_sha256,
        "attachment_name": attachment_name,
        "chat_hash": chat_hash,
    }


def _prepare_scope(path: Path, identity: Mapping[str, Any], run_id: str) -> None:
    if path.exists():
        existing = _read_json(path)
        for field, expected in identity.items():
            if str(existing.get(field) or "") != str(expected):
                raise ValueError("same_date_identity_mismatch")
        return
    atomic_write_json(
        path,
        {
            **dict(identity),
            "run_id": str(run_id),
            "status": "PREPARED",
            "created_at": iso_now(),
        },
    )


def _body_keys(
    *,
    trade_date: str,
    run_id: str,
    body: str,
    body_sha256: str,
    chat_hash: str,
) -> list[str]:
    return [
        stable_delivery_key(
            trade_date=trade_date,
            run_id=run_id,
            chunk_index=index,
            chunk_text=chunk,
            report_sha256=body_sha256,
            chat_hash=chat_hash,
            kind=BODY_KIND,
            canonical_reports_digest=body_sha256,
        )
        for index, chunk in enumerate(chunk_message(body))
    ]


def _deliver_body(
    *,
    client: TelegramClient,
    state_root: Path,
    trade_date: str,
    run_id: str,
    body: str,
    body_sha256: str,
) -> dict[str, Any]:
    store_path = state_root / "telegram_delivery.json"
    store = TelegramDeliveryStore(store_path)
    chat_hash = _chat_hash(client)
    expected_keys = _body_keys(
        trade_date=trade_date,
        run_id=run_id,
        body=body,
        body_sha256=body_sha256,
        chat_hash=chat_hash,
    )
    existing = [store.get(key) for key in expected_keys]
    already_sent = bool(existing) and all(
        item is not None
        and str(item.get("state") or "").upper() == DeliveryState.SENT.value
        for item in existing
    )
    receipt_key = derive_receipt_hmac_key(client.bot_token)
    key_id = receipt_hmac_key_id(receipt_key)

    def send_chunk(chunk: str) -> Any:
        response = client.send_message(chunk)
        time.sleep(1.1)
        return response

    records = TelegramDelivery(store).deliver(
        trade_date=trade_date,
        run_id=run_id,
        message=body,
        send=send_chunk,
        report_sha256=body_sha256,
        chat_hash=chat_hash,
        kind=BODY_KIND,
        canonical_reports_digest=body_sha256,
        target_chat_id=client.chat_id,
        provider_hmac_key=receipt_key,
        provider_key_id=key_id,
    )
    actual_keys = [str(record.get("delivery_key") or "") for record in records]
    if actual_keys != expected_keys or not records:
        raise RuntimeError("body_receipt_set_incomplete")
    verified: list[dict[str, Any]] = []
    for key, record in zip(expected_keys, records):
        if str(record.get("state") or "").upper() != DeliveryState.SENT.value:
            raise RuntimeError("body_delivery_unresolved")
        verified.append(
            store.verify_provider_success(
                key,
                provider_hmac_key=receipt_key,
                provider_key_id=key_id,
                run_id=run_id,
            )
        )
    return {
        "status": "ALREADY_SENT" if already_sent else "SENT",
        "receipt_path": str(store_path.resolve()),
        "receipt_keys": expected_keys,
        "message_ids": [int(item["provider_message_id"]) for item in verified],
    }


def _verify_chart_result(
    *, result: Mapping[str, Any], client: TelegramClient, expected_sha256: str
) -> dict[str, Any]:
    receipt_path = Path(str(result.get("receipt_path") or ""))
    if not receipt_path.is_file():
        raise RuntimeError("chart_receipt_missing")
    receipt = _read_json(receipt_path)
    verified = verify_document_receipt(receipt, client=client, download=False)
    if (
        verified.get("status") != "VERIFIED"
        or verified.get("receipt_status") != "SENT"
        or verified.get("original_sha256") != expected_sha256
        or verified.get("delivery_key") != result.get("delivery_key")
        or verified.get("message_id") != result.get("message_id")
        or not _SHA256_RE.fullmatch(str(verified.get("uploaded_sha256") or ""))
    ):
        raise RuntimeError("chart_receipt_not_verified")
    return verified


def deliver_current(
    *,
    root: Path,
    run_dir: Path,
    trade_date: str,
    run_id: str,
    body: str,
    chart_path: Path,
) -> dict[str, Any]:
    """Deliver one current-L0 body and chart book, failing closed on ambiguity."""

    root = Path(root).resolve()
    run_dir = Path(run_dir).resolve()
    chart_path = Path(chart_path).resolve()
    state_root = root / STATE_RELATIVE
    receipt_path = run_dir / "current_delivery_receipt.json"
    body_text = str(body)
    body_sha = _sha256_text(body_text)
    chart_sha = ""
    try:
        if date.fromisoformat(str(trade_date)).isoformat() != str(trade_date):
            raise ValueError("invalid_trade_date")
        if not str(run_id).strip():
            raise ValueError("run_id_required")
        if not body_text.strip():
            raise ValueError("body_required")
        if not run_dir.is_dir() or run_dir.name != str(trade_date):
            raise ValueError("run_dir_must_be_trade_date_directory")
        if not chart_path.is_file() or chart_path.suffix.lower() not in {".html", ".htm"}:
            raise ValueError("chart_html_required")
        if not chart_path.is_relative_to(run_dir):
            raise ValueError("chart_must_be_inside_run_dir")
        chart_sha = sha256_file(chart_path)
    except Exception as exc:
        result = _base_result(
            trade_date=trade_date,
            run_id=run_id,
            body_sha256=body_sha,
            attachment_sha256=chart_sha,
            state_root=state_root,
            receipt_path=receipt_path,
        )
        result.update(status="NOT_SENT", reason=str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
        _safe_write_receipt(receipt_path, result)
        return result

    result = _base_result(
        trade_date=trade_date,
        run_id=run_id,
        body_sha256=body_sha,
        attachment_sha256=chart_sha,
        state_root=state_root,
        receipt_path=receipt_path,
    )
    lock = RunLock(state_root / str(trade_date) / "current_delivery.lock")
    scope_path = state_root / str(trade_date) / "delivery_scope.json"
    try:
        lock.acquire()
    except LockHeldError:
        result.update(status="UNCERTAIN", reason="delivery_locked")
        _safe_write_receipt(receipt_path, result)
        return result

    try:
        try:
            client = _load_client(root)
            chat_hash = _chat_hash(client)
            _verify_authorized_chat(root, chat_hash)
        except ValueError as exc:
            result.update(status="NOT_SENT", reason=str(exc))
            _safe_write_receipt(receipt_path, result)
            return result
        except Exception as exc:
            result.update(status="NOT_SENT", reason=type(exc).__name__)
            _safe_write_receipt(receipt_path, result)
            return result

        identity = _scope_identity(
            trade_date=str(trade_date),
            body_sha256=body_sha,
            attachment_sha256=chart_sha,
            attachment_name=chart_path.name,
            chat_hash=chat_hash,
        )
        try:
            _prepare_scope(scope_path, identity, run_id)
        except ValueError as exc:
            result.update(status="UNCERTAIN", reason=str(exc))
            _safe_write_receipt(receipt_path, result)
            return result
        except Exception as exc:
            result.update(status="UNCERTAIN", reason=type(exc).__name__)
            _safe_write_receipt(receipt_path, result)
            return result

        try:
            body_result = _deliver_body(
                client=client,
                state_root=state_root,
                trade_date=str(trade_date),
                run_id=str(run_id),
                body=body_text,
                body_sha256=body_sha,
            )
            result.update(
                body_status=body_result["status"],
                body_receipt_path=body_result["receipt_path"],
                body_receipt_keys=body_result["receipt_keys"],
                body_message_ids=body_result["message_ids"],
            )
        except Exception as exc:
            result.update(
                status="UNCERTAIN",
                body_status="UNCERTAIN",
                reason=type(exc).__name__,
            )
            _safe_write_receipt(scope_path, {**result, **identity})
            _safe_write_receipt(receipt_path, result)
            return result

        try:
            chart_result = deliver_html_document(
                html_path=chart_path,
                expected_sha256=chart_sha,
                trade_date=str(trade_date),
                run_id=str(run_id),
                state_root=state_root,
                client=client,
                current_l0=True,
            )
        except Exception as exc:
            chart_result = {"status": "UNCERTAIN", "reason": type(exc).__name__}
        chart_status = str(chart_result.get("status") or "UNCERTAIN").upper()
        result.update(
            chart_status=chart_status,
            chart_message_id=chart_result.get("message_id"),
            chart_receipt_path=str(chart_result.get("receipt_path") or ""),
        )
        if chart_status not in {"SENT", "ALREADY_SENT"}:
            result.update(status="UNCERTAIN", reason=str(chart_result.get("reason") or "chart_delivery_unresolved"))
            _safe_write_receipt(scope_path, {**result, **identity})
            _safe_write_receipt(receipt_path, result)
            return result
        try:
            _verify_chart_result(
                result=chart_result,
                client=client,
                expected_sha256=chart_sha,
            )
        except Exception as exc:
            result.update(status="UNCERTAIN", chart_status="UNCERTAIN", reason=type(exc).__name__)
            _safe_write_receipt(scope_path, {**result, **identity})
            _safe_write_receipt(receipt_path, result)
            return result

        result["status"] = (
            "ALREADY_SENT"
            if result["body_status"] == "ALREADY_SENT" and chart_status == "ALREADY_SENT"
            else "SENT"
        )
        result["updated_at"] = iso_now()
        if not _safe_write_receipt(scope_path, {**result, **identity}):
            result.update(status="UNCERTAIN", reason="scope_receipt_not_persisted")
            _safe_write_receipt(receipt_path, result)
            return result
        result["verified_receipt_path"] = str(receipt_path.resolve())
        if not _safe_write_receipt(receipt_path, result):
            result.update(status="UNCERTAIN", reason="delivery_receipt_not_persisted", verified_receipt_path="")
        return result
    finally:
        lock.release()


def verify_current_receipts(*, root: Path, run_dir: Path, run_id: str) -> dict[str, Any]:
    """Independently read back this run. Never upload, send or retry."""
    day = run_dir.name
    receipt = _read_json(run_dir / "current_delivery_receipt.json")
    done = {"SENT", "ALREADY_SENT"}
    if (receipt["trade_date"] != day or receipt["run_id"] != run_id
            or not all(receipt.get(field) in done for field in ("status", "body_status", "chart_status"))):
        raise RuntimeError("incomplete_current_delivery")
    body = (run_dir / "body.txt").read_text(encoding="utf-8")
    html_sha = sha256_file(run_dir / "daily_buy_charts.html")
    client = _load_client(root)
    chat_hash = _chat_hash(client)
    _verify_authorized_chat(root, chat_hash)
    keys = _body_keys(trade_date=day, run_id=run_id, body=body,
                      body_sha256=_sha256_text(body), chat_hash=chat_hash)
    if (not keys or keys != receipt["body_receipt_keys"] or _sha256_text(body) != receipt["body_sha256"]
            or html_sha != receipt["attachment_sha256"]):
        raise RuntimeError("report_bytes_changed")
    secret = derive_receipt_hmac_key(client.bot_token)
    store = TelegramDeliveryStore(root / STATE_RELATIVE / "telegram_delivery.json")
    ids = [int(store.verify_provider_success(k, provider_hmac_key=secret,
        provider_key_id=receipt_hmac_key_id(secret), run_id=run_id)["provider_message_id"]) for k in keys]
    document_path = Path(receipt["chart_receipt_path"]).resolve()
    if not document_path.is_relative_to((root / STATE_RELATIVE).resolve()):
        raise RuntimeError("attachment_outside_current_state")
    document = _read_json(document_path)
    ack = verify_document_receipt(document, client=client, download=False)
    env = document["envelope"]
    if (ids != receipt["body_message_ids"] or ack.get("status") != "VERIFIED"
            or ack["receipt_status"] != "SENT" or ack["original_sha256"] != html_sha
            or ack["message_id"] != receipt["chart_message_id"] or env["trade_date"] != day
            or env["run_id"] != run_id or env["downloaded_sha256"] != ack["uploaded_sha256"]
            or env["downloaded_size"] != ack["size"]):
        raise RuntimeError("current_delivery_evidence_mismatch")
    return dict(status="VERIFIED", trade_date=day, body_message_ids=ids,
                chart_message_id=ack["message_id"], filename=ack["filename"],
                uploaded_sha256=ack["uploaded_sha256"], size=ack["size"])


__all__ = ["deliver_current", "verify_current_receipts"]
