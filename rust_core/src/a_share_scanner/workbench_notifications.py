"""Persistent, local-only delivery for new live A-share workbench signals."""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from zoneinfo import ZoneInfo

from chan_recursive_engine.a_share.kline_cache import parse_datetime
from local_desktop_alert import submit_windows_notice

from .position_ledger import (
    current_sell_holding_matches,
    is_sell_notification,
    load_notification_holdings,
    sell_notification_binding,
    sell_notification_verified,
)


SCHEMA = "a_share_local_notification_ledger_v1"
_SHANGHAI = ZoneInfo("Asia/Shanghai")
Notifier = Callable[[Mapping[str, Any]], Mapping[str, Any]]


class LocalNotificationError(RuntimeError):
    pass


def _now_text(now: datetime | None = None) -> str:
    value = now or datetime.now(_SHANGHAI)
    if value.tzinfo is not None:
        value = value.astimezone(_SHANGHAI).replace(tzinfo=None)
    return value.isoformat(sep=" ", timespec="seconds")


def _atomic_write(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf-8",
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _read_ledger(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"schema_version": SCHEMA, "entries": []}
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LocalNotificationError(f"local notification ledger unreadable: {path}") from exc
    if not isinstance(payload, Mapping) or payload.get("schema_version") != SCHEMA:
        raise LocalNotificationError("local notification ledger schema mismatch")
    entries = payload.get("entries")
    if not isinstance(entries, list) or any(not isinstance(row, Mapping) for row in entries):
        raise LocalNotificationError("local notification ledger entries are invalid")
    normalized = {"schema_version": SCHEMA, "entries": [dict(row) for row in entries]}
    identities = [str(row.get("notification_id") or "") for row in normalized["entries"]]
    if any(not identity for identity in identities) or len(identities) != len(set(identities)):
        raise LocalNotificationError("local notification ledger identities are invalid")
    return normalized


def _signal_time(signal: Mapping[str, Any]) -> str:
    value = (
        signal.get("signal_time")
        or signal.get("confirmation_time")
        or signal.get("decision_cutoff_time")
    )
    parsed = parse_datetime(value)
    return parsed.strftime("%Y-%m-%d %H:%M:%S") if parsed is not None else ""


def _notification_id(signal: Mapping[str, Any]) -> str:
    stable = {
        "signal_id": str(signal.get("signal_id") or ""),
        "event_id": str(signal.get("event_id") or ""),
        "event_revision": str(signal.get("event_revision") or ""),
        "symbol": str(signal.get("symbol") or "").upper(),
        "bsp_code": str(signal.get("bsp_code") or "").upper(),
        "signal_time": _signal_time(signal),
    }
    if not stable["event_id"] or not stable["event_revision"] or not stable["signal_time"]:
        raise LocalNotificationError("live signal lacks a stable event identity or signal time")
    encoded = json.dumps(stable, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _eligible_signal(signal: Mapping[str, Any]) -> bool:
    if str(signal.get("target_level") or "").upper() != "L1":
        return False
    side = str(signal.get("side") or "").lower()
    code = str(signal.get("bsp_code") or "").upper()
    if is_sell_notification(signal):
        return code in {"1S", "2S", "3S"} and sell_notification_verified(signal)
    return side == "buy" and code in {"1B", "2B", "3B"}


def _entry(signal: Mapping[str, Any], *, notification_id: str, now: str) -> dict[str, Any]:
    holding = dict(signal.get("holding_evidence") or {})
    side = str(signal.get("side") or "").strip().lower()
    code = str(signal.get("bsp_code") or "").upper()
    symbol = str(signal.get("symbol") or "").upper()
    name = str(signal.get("name") or symbol)
    price = signal.get("event_price")
    revocable = signal.get("revocable") is True
    title = (
        "A股 L1 可撤回预警"
        if revocable
        else ("A股 L1 买点" if side == "buy" else "A股 L1 持仓卖点")
    )
    body = f"{name} {symbol}｜{code}｜确认 {_signal_time(signal)}"
    if revocable:
        body += "｜预警可撤回，尚非正式买卖点"
    if price not in (None, ""):
        body += f"｜结构价 {price}"
    return {
        "notification_id": notification_id,
        "status": "PENDING",
        "attempt_count": 0,
        "created_at": now,
        "updated_at": now,
        "first_attempt_at": None,
        "last_attempt_at": None,
        "delivered_at": None,
        "last_error": None,
        "delivery_receipt": None,
        "signal": {
            "signal_id": str(signal.get("signal_id") or ""),
            "event_id": str(signal.get("event_id") or ""),
            "event_revision": str(signal.get("event_revision") or ""),
            "symbol": symbol,
            "name": name,
            "target_level": "L1",
            "bsp_code": code,
            "side": side,
            "signal_time": _signal_time(signal),
            "event_time": str(signal.get("event_time") or signal.get("anchor_time") or ""),
            "event_price": price,
            "holding_match_revision": str(holding.get("match_revision") or ""),
            "holding_sellable_quantity": holding.get("sellable_quantity"),
            **({"holding_at_signal": sell_notification_binding(signal)} if side == "sell" else {}),
            "revocable": revocable,
            "formal_bsp": signal.get("formal_bsp") is True,
            "warning_reason": str(signal.get("warning_reason") or ""),
        },
        "notification": {"title": title, "body": body},
    }


def _sell_delivery_block(
    signal: Mapping[str, Any], path_value: Any, *, now: datetime,
) -> tuple[str, bool]:
    """Return a non-sensitive reason and whether to stop retrying."""
    if not signal.get("holding_match_revision"):
        return "missing_original_holding_proof", True
    binding = signal.get("holding_at_signal")
    if "holding_at_signal" not in signal:
        # Legacy entries persisted the proof revision and signal clock only.
        binding = {"confirmation_time": signal.get("confirmation_time") or signal.get("signal_time")}
    elif (
        not isinstance(binding, Mapping)
        or not isinstance(binding.get("position_keys"), list)
        or not binding["position_keys"]
    ):
        return "missing_original_holding_proof", True
    current = current_sell_holding_matches(
        signal.get("symbol"), binding, load_notification_holdings(path_value), checked_at=now,
    )
    if current is None:
        return "current_holding_unavailable", False
    if not current:
        return "no_current_sellable_holding", True
    return "", False


def windows_toast_notifier(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Submit one local notice; tests inject a fake and never display it."""

    notification = dict(payload.get("notification") or {})
    title = str(notification.get("title") or "A股买卖点提醒")
    body = str(notification.get("body") or "")
    if not body:
        raise LocalNotificationError("local notification body is empty")
    try:
        delivered = submit_windows_notice(title, body)
    except Exception as exc:
        raise LocalNotificationError(f"local notice submission failed: {exc}") from exc
    if not delivered:
        raise LocalNotificationError("local notice was not accepted by the desktop")
    return {
        "delivered": True,
        "channel": "local_desktop_notice",
        "delivered_at": _now_text(),
    }


def configured_local_notifier(config: Mapping[str, Any]) -> Notifier | None:
    settings = dict(config.get("local_notifications") or {})
    if settings.get("enabled") is not True:
        return None
    if str(settings.get("channel") or "windows_toast") != "windows_toast":
        raise LocalNotificationError("unsupported local notification channel")
    return windows_toast_notifier


def dispatch_live_notifications(
    *,
    signals: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any],
    notifier: Notifier | None,
    live_current_batch: bool,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Persist first, deliver once, and retain an auditable local-only ledger."""

    settings = dict(config.get("local_notifications") or {})
    enabled = settings.get("enabled") is True
    state_root = Path(str(config["state_root"]))
    ledger_path = state_root / "local_notifications" / "ledger.json"
    if not enabled:
        return {
            "status": "disabled", "ledger_path": str(ledger_path),
            "new_count": 0, "delivered_count": 0, "failed_count": 0,
            "uncertain_count": 0, "duplicate_count": 0,
        }
    if notifier is None:
        raise LocalNotificationError("enabled local notifications require a notifier")
    ledger = _read_ledger(ledger_path)
    now_text = _now_text(now)
    by_id = {str(row["notification_id"]): row for row in ledger["entries"]}
    new_count = duplicate_count = blocked_count = 0
    if live_current_batch:
        for raw in signals:
            if not isinstance(raw, Mapping) or not _eligible_signal(raw):
                blocked_count += 1
                continue
            identity = _notification_id(raw)
            if identity in by_id:
                duplicate_count += 1
                continue
            row = _entry(raw, notification_id=identity, now=now_text)
            ledger["entries"].append(row)
            by_id[identity] = row
            new_count += 1
        if new_count:
            _atomic_write(ledger_path, ledger)

    max_attempts = max(1, int(settings.get("max_attempts", 3)))
    retry_minutes = max(1, int(settings.get("retry_window_minutes", 10)))
    now_dt = parse_datetime(now_text)
    delivered_count = failed_count = uncertain_count = 0
    for row in ledger["entries"]:
        status = str(row.get("status") or "")
        if status == "DELIVERY_STARTED":
            row.update(
                status="DELIVERY_UNCERTAIN",
                updated_at=now_text,
                last_error="prior process ended after delivery started; not retried to avoid duplicate",
            )
            uncertain_count += 1
            _atomic_write(ledger_path, ledger)
            continue
        if status not in {"PENDING", "FAILED"}:
            continue
        created = parse_datetime(row.get("created_at"))
        attempts = int(row.get("attempt_count") or 0)
        if str(row.get("last_attempt_at") or "") == now_text:
            continue
        if (
            created is None
            or now_dt is None
            or now_dt - created > timedelta(minutes=retry_minutes)
            or attempts >= max_attempts
        ):
            row.update(status="EXPIRED", updated_at=now_text)
            _atomic_write(ledger_path, ledger)
            continue
        signal = row.get("signal")
        if isinstance(signal, Mapping) and is_sell_notification(signal):
            reason, terminal = _sell_delivery_block(
                signal, config.get("position_ledger_path"), now=now_dt,
            )
            if reason:
                row.update(
                    status="SUPPRESSED" if terminal else status,
                    updated_at=now_text,
                    last_error=reason,
                )
                blocked_count += 1
                _atomic_write(ledger_path, ledger)
                continue
        row.update(
            status="DELIVERY_STARTED",
            attempt_count=attempts + 1,
            first_attempt_at=row.get("first_attempt_at") or now_text,
            last_attempt_at=now_text,
            updated_at=now_text,
            last_error=None,
        )
        _atomic_write(ledger_path, ledger)
        try:
            receipt = notifier(deepcopy(row))
            if not isinstance(receipt, Mapping) or receipt.get("delivered") is not True:
                raise LocalNotificationError("notifier did not return a positive delivery receipt")
        except Exception as exc:
            row.update(
                status="FAILED",
                updated_at=now_text,
                last_error=f"{type(exc).__name__}: {exc}"[:500],
                delivery_receipt=None,
                delivered_at=None,
            )
            failed_count += 1
            _atomic_write(ledger_path, ledger)
            continue
        delivered_at = str(receipt.get("delivered_at") or now_text)
        row.update(
            status="DELIVERED",
            updated_at=now_text,
            delivered_at=delivered_at,
            delivery_receipt=deepcopy(dict(receipt)),
            last_error=None,
        )
        delivered_count += 1
        _atomic_write(ledger_path, ledger)
    return {
        "status": "ok" if failed_count == 0 and uncertain_count == 0 else "degraded",
        "ledger_path": str(ledger_path),
        "new_count": new_count,
        "delivered_count": delivered_count,
        "failed_count": failed_count,
        "uncertain_count": uncertain_count,
        "duplicate_count": duplicate_count,
        "blocked_count": blocked_count,
        "entry_count": len(ledger["entries"]),
    }


__all__ = [
    "LocalNotificationError",
    "Notifier",
    "configured_local_notifier",
    "dispatch_live_notifications",
    "windows_toast_notifier",
]
