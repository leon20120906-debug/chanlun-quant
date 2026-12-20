"""Verified A-share holdings used to gate sell notifications.

The current 5M scanner checks this ledger before evaluating sells and again at
report time. A buy signal never establishes a holding.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from chan_recursive_engine.a_share.kline_cache import parse_datetime


LEDGER_SCHEMA = "a_share_position_ledger_v1"
MATCH_SCHEMA = "a_share_held_exit_match_v1"
_SELL_NOTIFICATION_MARKERS = {"1S", "2S", "3S", "一卖", "二卖", "三卖"}


class PositionLedgerError(ValueError):
    pass


def _revision(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _number(value: Any, *, field: str) -> float:
    if isinstance(value, bool):
        raise PositionLedgerError(f"{field} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise PositionLedgerError(f"{field} must be a finite number") from exc
    if not math.isfinite(number):
        raise PositionLedgerError(f"{field} must be a finite number")
    return number


def canonical_a_share_symbol(value: Any) -> str:
    text = str(value or "").strip().upper()
    digits = "".join(re.findall(r"\d", text))
    if len(digits) != 6:
        raise PositionLedgerError("position symbol must contain exactly six digits")
    return digits


def _position_payload(raw: Mapping[str, Any], *, ledger_as_of: str) -> dict[str, Any]:
    position_id = str(raw.get("position_id") or "").strip()
    if not position_id:
        raise PositionLedgerError("position_id must be non-empty")
    symbol = canonical_a_share_symbol(raw.get("symbol"))
    opened = parse_datetime(raw.get("opened_at"))
    as_of = parse_datetime(ledger_as_of)
    if opened is None or as_of is None or opened > as_of:
        raise PositionLedgerError("position opened_at must not exceed ledger as_of")
    quantity = _number(raw.get("quantity"), field="quantity")
    sold_quantity = _number(raw.get("sold_quantity", 0), field="sold_quantity")
    sellable_quantity = _number(
        raw.get("sellable_quantity"), field="sellable_quantity"
    )
    if quantity <= 0 or sold_quantity < 0 or sold_quantity > quantity:
        raise PositionLedgerError("position quantities are inconsistent")
    remaining = quantity - sold_quantity
    if sellable_quantity < 0 or sellable_quantity > remaining:
        raise PositionLedgerError("sellable_quantity exceeds remaining quantity")
    closed_at = str(raw.get("closed_at") or "").strip()
    closed_dt = parse_datetime(closed_at) if closed_at else None
    if closed_at and (closed_dt is None or closed_dt < opened):
        raise PositionLedgerError("closed_at is invalid")
    return {
        "position_id": position_id,
        "symbol": symbol,
        "opened_at": opened.strftime("%Y-%m-%d %H:%M:%S"),
        "quantity": quantity,
        "sold_quantity": sold_quantity,
        "remaining_quantity": remaining,
        "sellable_quantity": sellable_quantity,
        "closed_at": closed_dt.strftime("%Y-%m-%d %H:%M:%S") if closed_dt else None,
    }


def load_position_ledger(path_value: Any) -> dict[str, Any]:
    """Load a strict ledger.  A missing configuration means a verified empty account."""

    if path_value in {None, ""}:
        payload = {
            "schema_version": LEDGER_SCHEMA,
            "as_of": None,
            "positions": [],
            "source": "default_empty",
        }
        payload["ledger_revision"] = _revision(payload)
        return payload
    path = Path(str(path_value)).expanduser().resolve()
    if not path.is_file():
        raise PositionLedgerError(f"position ledger does not exist: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PositionLedgerError(f"position ledger is unreadable: {path}") from exc
    if not isinstance(raw, Mapping) or raw.get("schema_version") != LEDGER_SCHEMA:
        raise PositionLedgerError(f"position ledger schema must equal {LEDGER_SCHEMA}")
    as_of_dt = parse_datetime(raw.get("as_of"))
    positions_raw = raw.get("positions")
    if as_of_dt is None or not isinstance(positions_raw, Sequence) or isinstance(
        positions_raw, (str, bytes, bytearray)
    ):
        raise PositionLedgerError("position ledger as_of or positions is invalid")
    as_of = as_of_dt.strftime("%Y-%m-%d %H:%M:%S")
    raw_valid_from = raw.get("valid_from")
    raw_valid_until = raw.get("valid_until")
    valid_from_dt = (
        parse_datetime(raw_valid_from)
        if raw_valid_from is not None and raw_valid_from != ""
        else as_of_dt
    )
    valid_until_dt = (
        parse_datetime(raw_valid_until)
        if raw_valid_until is not None and raw_valid_until != ""
        else as_of_dt
    )
    if valid_from_dt is None or valid_until_dt is None:
        raise PositionLedgerError("position ledger validity timestamps are invalid")
    if valid_from_dt > as_of_dt or valid_until_dt < as_of_dt:
        raise PositionLedgerError(
            "position ledger as_of must fall within valid_from and valid_until"
        )
    if valid_from_dt > valid_until_dt:
        raise PositionLedgerError("position ledger validity interval is invalid")
    positions = [
        _position_payload(item, ledger_as_of=as_of)
        for item in positions_raw
        if isinstance(item, Mapping)
    ]
    if len(positions) != len(positions_raw):
        raise PositionLedgerError("position ledger positions must contain objects")
    ids = [item["position_id"] for item in positions]
    if len(ids) != len(set(ids)):
        raise PositionLedgerError("position_id values must be unique")
    payload = {
        "schema_version": LEDGER_SCHEMA,
        "as_of": as_of,
        "valid_from": valid_from_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "valid_until": valid_until_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "positions": sorted(positions, key=lambda item: item["position_id"]),
        "source": str(path),
    }
    payload["ledger_revision"] = _revision(payload)
    return payload


def _match_payload(candidate: Mapping[str, Any], ledger: Mapping[str, Any]) -> dict[str, Any] | None:
    if str(candidate.get("side") or "").lower() != "sell":
        return None
    confirmation = parse_datetime(
        candidate.get("confirmation_time") or candidate.get("signal_time")
    )
    ledger_as_of = parse_datetime(ledger.get("as_of"))
    valid_from = parse_datetime(ledger.get("valid_from") or ledger.get("as_of"))
    valid_until = parse_datetime(ledger.get("valid_until") or ledger.get("as_of"))
    effective = parse_datetime(
        candidate.get("snapshot_evaluated_at")
        or candidate.get("delivery_time")
        or candidate.get("signal_time")
        or candidate.get("confirmation_time")
    )
    if (
        confirmation is None
        or ledger_as_of is None
        or valid_from is None
        or valid_until is None
        or effective is None
        or not (valid_from <= ledger_as_of <= valid_until)
        or not (valid_from <= confirmation <= valid_until)
        or not (valid_from <= effective <= valid_until)
    ):
        return None
    try:
        symbol = canonical_a_share_symbol(candidate.get("symbol"))
    except PositionLedgerError:
        return None
    matches = []
    for raw in ledger.get("positions") or []:
        if not isinstance(raw, Mapping) or raw.get("symbol") != symbol:
            continue
        opened = parse_datetime(raw.get("opened_at"))
        closed = parse_datetime(raw.get("closed_at")) if raw.get("closed_at") else None
        if (
            opened is None
            or opened >= confirmation
            or (closed is not None and closed <= effective)
            or float(raw.get("remaining_quantity") or 0) <= 0
            or float(raw.get("sellable_quantity") or 0) <= 0
        ):
            continue
        matches.append(deepcopy(dict(raw)))
    if not matches:
        return None
    return {
        "schema_version": MATCH_SCHEMA,
        "candidate_event_id": str(candidate.get("event_id") or ""),
        "candidate_event_revision": str(candidate.get("event_revision") or ""),
        "candidate_confirmation_time": confirmation.strftime("%Y-%m-%d %H:%M:%S"),
        "candidate_effective_time": effective.strftime("%Y-%m-%d %H:%M:%S"),
        "symbol": symbol,
        "ledger_as_of": ledger.get("as_of"),
        "ledger_valid_from": valid_from.strftime("%Y-%m-%d %H:%M:%S"),
        "ledger_valid_until": valid_until.strftime("%Y-%m-%d %H:%M:%S"),
        "ledger_revision": ledger.get("ledger_revision"),
        "matched_positions": sorted(matches, key=lambda item: item["position_id"]),
        "sellable_quantity": sum(float(item["sellable_quantity"]) for item in matches),
    }


def attach_holding_evidence(
    candidate: Mapping[str, Any], ledger: Mapping[str, Any]
) -> dict[str, Any] | None:
    payload = _match_payload(candidate, ledger)
    if payload is None:
        return None
    payload["match_revision"] = _revision(payload)
    result = deepcopy(dict(candidate))
    result["holding_evidence"] = payload
    result["holding_exit_only"] = True
    return result


def held_sell_candidate_verified(candidate: Mapping[str, Any]) -> bool:
    evidence = candidate.get("holding_evidence")
    if (
        str(candidate.get("side") or "").lower() != "sell"
        or candidate.get("holding_exit_only") is not True
        or not isinstance(evidence, Mapping)
        or evidence.get("schema_version") != MATCH_SCHEMA
        or evidence.get("match_revision")
        != _revision({key: value for key, value in evidence.items() if key != "match_revision"})
        or evidence.get("candidate_event_id") != candidate.get("event_id")
        or evidence.get("candidate_event_revision") != candidate.get("event_revision")
    ):
        return False
    confirmation = parse_datetime(candidate.get("confirmation_time") or candidate.get("signal_time"))
    evidence_confirmation = parse_datetime(evidence.get("candidate_confirmation_time"))
    effective = parse_datetime(
        candidate.get("snapshot_evaluated_at")
        or candidate.get("delivery_time")
        or candidate.get("signal_time")
        or candidate.get("confirmation_time")
    )
    evidence_effective = parse_datetime(evidence.get("candidate_effective_time"))
    valid_from = parse_datetime(evidence.get("ledger_valid_from"))
    valid_until = parse_datetime(evidence.get("ledger_valid_until"))
    ledger_as_of = parse_datetime(evidence.get("ledger_as_of"))
    if (
        confirmation is None
        or confirmation != evidence_confirmation
        or effective is None
        or effective != evidence_effective
        or valid_from is None
        or valid_until is None
        or ledger_as_of is None
        or not (valid_from <= ledger_as_of <= valid_until)
        or not (valid_from <= confirmation <= valid_until)
        or not (valid_from <= effective <= valid_until)
    ):
        return False
    try:
        symbol = canonical_a_share_symbol(candidate.get("symbol"))
    except PositionLedgerError:
        return False
    rows = evidence.get("matched_positions")
    if (
        evidence.get("symbol") != symbol
        or not isinstance(rows, Sequence)
        or isinstance(rows, (str, bytes, bytearray))
        or not rows
    ):
        return False
    total = 0.0
    for raw in rows:
        if not isinstance(raw, Mapping) or raw.get("symbol") != symbol:
            return False
        opened = parse_datetime(raw.get("opened_at"))
        closed = parse_datetime(raw.get("closed_at")) if raw.get("closed_at") else None
        remaining = float(raw.get("remaining_quantity") or 0)
        sellable = float(raw.get("sellable_quantity") or 0)
        if (
            opened is None
            or opened >= confirmation
            or (closed is not None and closed <= effective)
            or remaining <= 0
            or sellable <= 0
            or sellable > remaining
        ):
            return False
        total += sellable
    return math.isclose(
        total, float(evidence.get("sellable_quantity") or 0), rel_tol=0, abs_tol=1e-8
    )


def filter_publishable_candidates(
    candidates: Sequence[Mapping[str, Any]], ledger: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    output: list[dict[str, Any]] = []
    sell_count = held_count = 0
    blocked: list[str] = []
    for raw in candidates:
        candidate = dict(raw)
        if str(candidate.get("side") or "").lower() != "sell":
            output.append(candidate)
            continue
        sell_count += 1
        matched = attach_holding_evidence(candidate, ledger)
        if matched is None:
            blocked.append(str(candidate.get("event_id") or ""))
            continue
        if not held_sell_candidate_verified(matched):
            raise PositionLedgerError("attached holding evidence failed verification")
        held_count += 1
        output.append(matched)
    return output, {
        "ledger_schema": ledger.get("schema_version"),
        "ledger_revision": ledger.get("ledger_revision"),
        "ledger_as_of": ledger.get("as_of"),
        "ledger_source": ledger.get("source"),
        "analyzed_sell_count": sell_count,
        "held_sell_count": held_count,
        "blocked_sell_count": sell_count - held_count,
        "blocked_event_ids": blocked,
    }


def is_sell_notification(item: Mapping[str, Any]) -> bool:
    return str(item.get("side") or "").strip().lower() == "sell" or any(
        str(item.get(key) or "").strip().upper() in _SELL_NOTIFICATION_MARKERS
        for key in ("bsp_code", "bsp_type", "bsp_label", "buy_label", "buy_type")
    )


def sell_notification_verified(item: Mapping[str, Any]) -> bool:
    # A sell code or label cannot repair a missing or contradictory side.
    side = str(item.get("side") or "").strip().lower()
    if side != "sell":
        return False
    try:
        return held_sell_candidate_verified({**item, "side": side})
    except (TypeError, ValueError, OverflowError):
        return False


def telegram_notification_items(
    items: Sequence[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    return [
        item for item in items if isinstance(item, Mapping)
        and (not is_sell_notification(item) or sell_notification_verified(item))
    ]


def load_notification_holdings(
    path_value: Any, *, base_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Read the current normalized ledger; unavailable is not proven empty."""
    try:
        if path_value is None or path_value == "":
            return load_position_ledger(None)
        path = Path(path_value).expanduser()
        if base_dir is not None and not path.is_absolute():
            path = base_dir / path
        return load_position_ledger(path)
    except (OSError, TypeError, ValueError, OverflowError, RuntimeError):
        return None


def _position_key(position: Mapping[str, Any]) -> str:
    return _revision([position.get("position_id"), position.get("opened_at")])


def sell_notification_binding(item: Mapping[str, Any]) -> dict[str, Any]:
    """Keep the original proof clock and position identities, not account rows."""
    evidence = item["holding_evidence"]  # caller verified this original proof
    return {
        "confirmation_time": evidence["candidate_confirmation_time"],
        "effective_time": evidence["candidate_effective_time"],
        "ledger_as_of": evidence["ledger_as_of"],
        "position_keys": sorted(_position_key(row) for row in evidence["matched_positions"]),
    }


def current_sell_holding_matches(
    symbol: Any, binding: Mapping[str, Any], ledger: Mapping[str, Any] | None,
    *, checked_at: datetime | None = None,
) -> bool | None:
    """Match the current normalized ledger; None means it cannot be checked."""
    if ledger is None:
        return None
    valid_until = parse_datetime(ledger.get("valid_until"))
    if checked_at is not None and valid_until is not None and checked_at > valid_until:
        return None
    positions = ledger["positions"]
    if not positions:
        return False
    confirmation = parse_datetime(binding.get("confirmation_time"))
    if confirmation is None:
        return False
    as_of = parse_datetime(ledger.get("as_of"))
    original_as_of = parse_datetime(binding.get("ledger_as_of"))
    original_effective = parse_datetime(binding.get("effective_time")) or confirmation
    if as_of is None or valid_until is None or (original_as_of and as_of < original_as_of):
        return None
    # The new ledger may postdate the proof. Its sellability is a market-time
    # record; the later scan/dispatch clocks can rule out a known closure.
    market_time = max(as_of, confirmation)
    close_cutoff = max(market_time, original_effective)
    if market_time > valid_until or (checked_at is not None and close_cutoff > checked_at):
        return None
    try:
        normalized_symbol = canonical_a_share_symbol(symbol)
    except PositionLedgerError:
        return False
    position_keys = binding.get("position_keys")  # absent on legacy queue entries
    for position in positions:
        if position["symbol"] != normalized_symbol:
            continue
        opened = parse_datetime(position["opened_at"])
        closed = parse_datetime(position["closed_at"])
        if (
            opened is not None
            and opened < confirmation
            and (closed is None or closed > (checked_at or close_cutoff))
            and position["remaining_quantity"] > 0
            and position["sellable_quantity"] > 0
            and (position_keys is None or _position_key(position) in position_keys)
        ):
            return True
    return False


def recheck_telegram_sell_holdings(
    items: Sequence[Mapping[str, Any]], path_value: Any, *, base_dir: Path | None = None,
) -> list[Mapping[str, Any]]:
    """Allow only previously proven sells that still match the configured ledger."""
    selected = telegram_notification_items(items)
    if not any(is_sell_notification(item) for item in selected):
        return selected
    ledger = load_notification_holdings(path_value, base_dir=base_dir)
    return [
        item for item in selected
        if not is_sell_notification(item)
        or current_sell_holding_matches(item.get("symbol"), sell_notification_binding(item), ledger)
    ]


__all__ = [
    "LEDGER_SCHEMA",
    "MATCH_SCHEMA",
    "PositionLedgerError",
    "attach_holding_evidence",
    "canonical_a_share_symbol",
    "current_sell_holding_matches",
    "filter_publishable_candidates",
    "held_sell_candidate_verified",
    "is_sell_notification",
    "load_notification_holdings",
    "load_position_ledger",
    "recheck_telegram_sell_holdings",
    "sell_notification_binding",
    "sell_notification_verified",
    "telegram_notification_items",
]
