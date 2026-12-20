"""Consume the broker-owned M1 feed and evaluate every unseen close exactly once."""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Callable, Mapping, Sequence

from mt5_sync_support.minute_feed import packet_path, safe_symbol_token, validate_packet


STATE_SCHEMA = "chan_mt5_minute_monitor_state_v1"
MAX_IDENTITIES = 512
OVERLAP_ROWS = 64
CURRENT_PACKET_AGE_SECONDS = 90


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                prefix=".minute-monitor-", suffix=".tmp",
                                dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(dict(payload), stream, ensure_ascii=False, allow_nan=False,
                      sort_keys=True, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _load(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    return dict(value) if isinstance(value, Mapping) else {}


def _digest_rows(rows: Sequence[Mapping[str, Any]]) -> str:
    raw = json.dumps([dict(row) for row in rows], ensure_ascii=False,
                     sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _state_path(root: Path, symbol: str) -> Path:
    return root / "state" / f"{safe_symbol_token(symbol)}.json"


def _receipt_path(root: Path, symbol: str) -> Path:
    return root / "receipts" / f"{safe_symbol_token(symbol)}.json"


def reserve_formal_notice(root: Path, *, symbol: str, code: str, side: str,
                          fractal_time: str, price: float, source: str) -> bool:
    """Both local senders must claim the same M1 turn before calling Windows."""
    # Segment indices and the later confirmation price can differ across windows.
    key = [symbol, "1M", code, side, fractal_time.replace("T", " ").replace(".", "-")[:19],
           round(float(price), 8)]
    digest = hashlib.sha256(json.dumps(key).encode("utf-8")).hexdigest()
    folder = root / "formal_notices"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        with (folder / f"{digest}.json").open("x", encoding="utf-8") as stream:
            json.dump({"turn": key, "reserved_by": source}, stream, ensure_ascii=False)
    except FileExistsError:
        return False
    return True


def _overlap(rows: Sequence[Mapping[str, Any]], cursor: str) -> list[dict[str, Any]]:
    eligible = [dict(row) for row in rows if str(row.get("time") or "") <= cursor]
    return eligible[-OVERLAP_ROWS:]


def _rule_revision(evaluator: Any) -> str:
    value = str(getattr(evaluator, "RULES_REVISION", "") or "")
    if not value:
        module = __import__(evaluator.__module__, fromlist=["__name__"])
        path = Path(module.__file__).resolve()
        value = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    return value


def _validate_alert(raw: Mapping[str, Any]) -> dict[str, Any]:
    row = dict(raw)
    required = ("code", "side", "stage", "price", "time", "message", "identity")
    if any(key not in row for key in required):
        raise ValueError("minute_alert_fields_missing")
    if row["side"] not in ("buy", "sell") or row["stage"] not in ("warning", "formal"):
        raise ValueError("minute_alert_side_or_stage_invalid")
    if not isinstance(row["identity"], str) or not row["identity"]:
        raise ValueError("minute_alert_identity_invalid")
    if type(row["price"]) not in (int, float) or not isinstance(row["message"], str):
        raise ValueError("minute_alert_price_or_message_invalid")
    return row


def _invalidation_extremes(rows):
    """Keep the closed bars that set a high or low when walking backwards.

    For any signal time the later bars have exactly the same min/max as the
    complete packet suffix. A crossed limit stays crossed after three bars.
    """
    low, high = math.inf, -math.inf
    kept = []
    for bar in reversed(rows):
        if bar["low"] < low or bar["high"] > high:
            low, high = min(low, bar["low"]), max(high, bar["high"])
            kept.append({k: bar[k] for k in ("time", "high", "low")})
    return kept[::-1]


def _chart_frame(packet, result, previous):
    """Keep only a live alert actually seen on time, never a catch-up event."""
    live = (result.get("state") or {}).get("opportunities") or {}
    item = previous.get("item") or {}
    withdrawn_at = previous.get("withdrawn_at", "")
    if item and item.get("identity") not in {entry["identity"] for entry in live.values()}:
        item = {}
        withdrawn_at = packet["proof_open"]
    status = result.get("status")
    if status in {"initial_or_gap", "structure_unavailable"}:
        item = {}
    return dict(as_of=packet["proof_open"], published_utc=packet["published_utc"],
                status=status, item=item, withdrawn_at=withdrawn_at,
                history_from=packet["rows"][0]["time"] if packet["rows"] else "",
                recent=_invalidation_extremes(packet["rows"]))


def _formal_close(alert, cutoff):
    """A delayed notice still needs a decision made on the original closed prefix."""
    close = str(datetime.fromisoformat(cutoff) + timedelta(minutes=1))
    return (alert["stage"] == "formal" and alert.get("fractal_time") == alert["time"] == close
            and alert["code"] in {"1B", "2B", "3B", "2B+3B", "1S", "2S", "3S", "2S+3S"}
            and alert["code"].endswith("B" if alert["side"] == "buy" else "S")
            and math.isfinite(alert["price"]) and alert["price"] > 0)


def _catchup_text(symbol, alert, proof, age):
    elapsed = max(0, int((proof - datetime.fromisoformat(alert["time"])).total_seconds() + age))
    delay = f"{elapsed // 60} 分 {elapsed % 60} 秒" if elapsed >= 60 else f"{elapsed} 秒"
    name = {"1B": "一买", "2B": "二买", "3B": "三买", "2B+3B": "二三买合一",
            "1S": "一卖", "2S": "二卖", "3S": "三卖", "2S+3S": "二三卖合一"}[alert["code"]]
    status = "此后已失效" if alert.get("invalidated") else "仅记录当时信号，当前有效性未确认"
    return (f"{symbol} {name} · 历史补报",
            f"原确认 {alert['time']}（行情时间），转折价 {alert['price']}。"
            f"延迟约 {delay}，{status}。")


def _previously_silent(state, receipt_path):
    """Recover pre-upgrade formal observations only where the full turn survives."""
    seen = set(state.get("alert_identities") or ())
    seen.difference_update(state.get("fast_delivery_records") or {})
    seen.difference_update(row["identity"] for row in state.get("fast_notified", []) if "identity" in row)
    if not seen:
        return {}
    try:
        receipt = _load(receipt_path)
    except (OSError, ValueError):
        receipt = {}
    candidates = []
    if (receipt.get("symbol") == state["symbol"] and receipt.get("rules_revision") == state["rules_revision"]
            and receipt.get("cursor") == state["cursor"]):
        candidates.extend(r for r in receipt.get("alerts", []) if r.get("delivery") == "silent_catchup"
                          and r.get("notified") is False)
    for item in (state["prior"].get("opportunities") or {}).values():
        if item.get("stage") == "formal" and item.get("observed_at") and item.get("code"):
            candidates.append(dict(item, time=item["observed_at"], fractal_time=item["observed_at"]))
    pending = {}
    for item in candidates:
        if item.get("identity") not in seen or item.get("stage") != "formal":
            continue
        clock = datetime.fromisoformat(item["time"])
        if clock <= datetime.fromisoformat(state["proof_open"]) and _formal_close(item, str(clock - timedelta(minutes=1))):
            pending[item["identity"]] = dict(item, delivery="pending", notified=False)
    return pending


def process_packet(
    *, packet: Mapping[str, Any], symbol: str, state_root: Path,
    output_root: Path, work_root: Path, rust_bin: Path,
    evaluator: Callable[..., Mapping[str, Any]], notifier: Callable[[str, str], bool],
    notifications_enabled: bool, now: Callable[[], float] = time.time,
    current_guard: Callable[[], bool] | None = None,
    expected_session_id: str = "",
    initial_lookback_minutes: int = 0,
) -> dict[str, Any]:
    if expected_session_id and packet.get("session_id") != expected_session_id:
        return {"symbol": symbol, "status": "foreign_scheduler_session", "alert_count": 0}
    rows = validate_packet(packet, symbol=symbol, minimum_rows=2)
    state_path = _state_path(state_root, symbol)
    state = _load(state_path)
    revision = _rule_revision(evaluator)
    valid_state = (
        state.get("schema") == STATE_SCHEMA and state.get("symbol") == symbol
        and state.get("rules_revision") == revision
        # Only the scheduler can authenticate a different session. The saved
        # market overlap and rule revision still have to match on restart.
        and (state.get("session_id") == packet.get("session_id")
             or bool(expected_session_id and state.get("session_id")))
        and isinstance(state.get("prior"), Mapping)
    )
    cursor = str(state.get("cursor") or "") if valid_state else ""
    by_time = {str(row["time"]): index for index, row in enumerate(rows)}
    overlap = list(state.get("overlap") or []) if valid_state else []
    history_matches = bool(
        cursor and cursor in by_time and overlap and overlap[-1].get("time") == cursor
        and overlap == _overlap(rows, cursor)[-len(overlap):]
        and _digest_rows(overlap) == state.get("overlap_revision")
    )
    cold_replay = False
    if not history_matches:
        # Only a true first run may seed a short continuous lookback. A changed
        # source, rules revision or lost cursor must not authorize old turns.
        start = len(rows) - 1
        if not state and notifications_enabled and expected_session_id and initial_lookback_minutes > 0:
            while start > 1 and len(rows) - 1 - start < initial_lookback_minutes:
                delta = datetime.fromisoformat(rows[start]["time"]) - datetime.fromisoformat(rows[start-1]["time"])
                if delta != timedelta(minutes=1):
                    break
                start -= 1
            cold_replay = start < len(rows) - 1
        baseline = rows[:start + 1]
        result = dict(evaluator(
            symbol=symbol, rows=baseline, prior={}, output_root=output_root,
            work_dir=work_root / safe_symbol_token(symbol), rust_bin=rust_bin,
        ))
        cursor = str(baseline[-1]["time"])
        overlap = _overlap(baseline, cursor)
        retained_identities = (
            [str(item) for item in state.get("alert_identities") or [] if str(item)]
            if valid_state else []
        )
        state = {
            "schema": STATE_SCHEMA, "symbol": symbol, "rules_revision": revision,
            "session_id": packet.get("session_id"),
            "cursor": cursor, "prior": dict(result.get("state") or {}),
            "overlap": overlap, "overlap_revision": _digest_rows(overlap),
            "alert_identities": retained_identities[-MAX_IDENTITIES:], "baselined_at": int(now()),
            "fast_notified": list(state.get("fast_notified") or [])[-MAX_IDENTITIES:] if valid_state else [],
            "fast_delivery_records": dict(state.get("fast_delivery_records") or {}) if valid_state else {},
            "proof_open": packet.get("proof_open"),
            "published_utc": packet.get("published_utc"),
            "baseline_reason": "initial_or_revised_prefix",
            "chart": {} if cold_replay else _chart_frame(packet, result, {}),
        }
        if cold_replay:
            state["baseline_reason"] = "initial_lookback"
            state["proof_open"] = rows[start + 1]["time"]
        _atomic_json(state_path, state)
    if not history_matches and not cold_replay:
        receipt = {"symbol": symbol, "status": "baselined_silently", "cursor": cursor,
                   "rules_revision": revision, "alert_count": 0}
        _atomic_json(_receipt_path(state_root, symbol), receipt)
        return receipt

    if history_matches and notifications_enabled and "pending_formals" not in state:
        state["pending_formals"] = _previously_silent(state, _receipt_path(state_root, symbol))
    restarted = state.get("session_id") != packet.get("session_id")
    if restarted:
        state.update(session_id=packet["session_id"], chart={})
    cursor_index = by_time[cursor]
    new_rows = rows[cursor_index + 1:]
    if not new_rows and not state.get("pending_formals"):
        if restarted:
            _atomic_json(state_path, state)
        return {"symbol": symbol, "status": "unchanged", "cursor": cursor, "alert_count": 0}
    identities = [str(item) for item in state.get("alert_identities") or [] if str(item)]
    delivered: list[dict[str, Any]] = []
    # A computed signal is not a delivery receipt. Keep deferred turns in the
    # same atomic checkpoint as the cursor, independently of the latest chart.
    pending = state.setdefault("pending_formals", {})
    queued_here = set()
    fast_notified = [dict(item) for item in state.get("fast_notified") or []
                     if isinstance(item, Mapping)]
    delivery_records = {
        str(key): dict(value) for key, value in dict(state.get("fast_delivery_records") or {}).items()
        if isinstance(value, Mapping)
    }

    def send(alert, *, catchup=False):
        identity = alert["identity"]
        formal = alert["stage"] == "formal"
        previous = delivery_records.get(identity, {})
        retry = previous.get("status") == "NOT_SHOWN"
        if catchup:
            elapsed = max(0, now() - float(packet["published_utc"])) + quote_age
            title, message = _catchup_text(symbol, alert, proof, elapsed)
            alert.update(delivery="catchup", message=message)
        else:
            label = "正式出现" if formal else "当下候选"
            title, message = f"{symbol} {alert['code']} {label}", str(alert["message"])
        if formal:
            pending[identity] = dict(alert)
        delivery_records[identity] = {
            "identity": identity, "status": "RESERVED", "reserved_at": int(now()),
            "symbol": symbol, "code": alert["code"], "price": alert["price"], "stage": alert["stage"],
            "fractal_time": str(alert.get("fractal_time") or ""), "delivery": alert["delivery"],
            "attempts": previous.get("attempts", 0) + 1,
        }
        state.update(alert_identities=identities[-MAX_IDENTITIES:],
                     fast_delivery_records=dict(list(delivery_records.items())[-MAX_IDENTITIES:]))
        _atomic_json(state_path, state)
        # The pending turn and its recoverable progress must be durable before
        # acquiring the shared claim. No checkpoint I/O between claim and send.
        if formal and not retry and not reserve_formal_notice(
            state_root, symbol=symbol, code=alert["code"], side=alert["side"],
            fractal_time=alert["fractal_time"], price=alert["price"],
            source="minute_catchup" if catchup else "minute",
        ):
            pending.pop(identity, None)
            delivery_records[identity]["status"] = "ALREADY_RESERVED"
            alert.update(notified=False, delivery="already_reserved")
            return
        try:
            shown = bool(notifier(title, message))
            status = "ACCEPTED" if shown else "NOT_SHOWN"
            failure = "" if shown else "notifier_returned_false"
        except Exception as exc:
            # An interrupted desktop acknowledgement may already have shown
            # the toast. Keep the exclusive claim instead of duplicating it.
            shown, status = False, "UNCERTAIN"
            failure = f"{type(exc).__name__}: {exc}"
        alert["notified"] = shown
        delivery_records[identity].update(status=status, completed_at=int(now()))
        if failure:
            delivery_records[identity]["failure"] = failure
        if formal and status == "NOT_SHOWN":
            pending[identity] = dict(alert)
        else:
            pending.pop(identity, None)
        if shown:
            fast_notified.append({
                "symbol": symbol, "code": alert["code"], "side": alert["side"],
                "stage": alert["stage"], "price": alert["price"],
                "endpoint_time": str(alert.get("endpoint_time") or ""),
                "fractal_time": str(alert.get("fractal_time") or ""),
                "identity": identity, "notified_at": int(now()), "delivery": alert["delivery"],
            })
        state.update(fast_delivery_records=dict(list(delivery_records.items())[-MAX_IDENTITIES:]),
                     fast_notified=fast_notified[-MAX_IDENTITIES:])
        _atomic_json(state_path, state)

    try:
        proof = datetime.fromisoformat(str(packet.get("proof_open") or ""))
        last_close = datetime.fromisoformat(str(rows[-1]["time"]))
        previous_proof = datetime.fromisoformat(str(state.get("proof_open") or ""))
        tick_clock = datetime.utcfromtimestamp(int(packet.get("server_tick_utc") or 0))
        quote_age = (tick_clock - proof).total_seconds()
        market_delta = (proof - previous_proof).total_seconds()
        host_delta = float(packet.get("published_utc") or 0) - float(state.get("published_utc") or 0)
        prefix_current = (
            market_delta >= 60
            and proof - last_close == timedelta(minutes=1)
            and 0 <= quote_age < 120
            and host_delta > 0
            and abs(host_delta - market_delta) <= 120
        )
    except (OSError, OverflowError, TypeError, ValueError):
        prefix_current = False
        quote_age = float("inf")
    published_age = now() - float(packet.get("published_utc") or 0)
    for offset in range(cursor_index + 1, len(rows)):
        cutoff = str(rows[offset]["time"])
        result = dict(evaluator(
            symbol=symbol, rows=rows[:offset + 1], prior=dict(state.get("prior") or {}),
            output_root=output_root, work_dir=work_root / safe_symbol_token(symbol),
            rust_bin=rust_bin,
        ))
        alerts = [_validate_alert(raw) for raw in result.get("alerts") or []]
        latest_close = offset == len(rows) - 1
        latest_packet = current_guard is None or current_guard()
        observed = now()
        published_age = observed - float(packet.get("published_utc") or 0)
        current_delivery = (
            0 <= published_age <= CURRENT_PACKET_AGE_SECONDS
            and prefix_current and latest_close and latest_packet
        )
        if latest_close and latest_packet:
            state["chart"] = _chart_frame(packet, result, state.get("chart") or {})
            state["chart"]["current"] = current_delivery
            if not current_delivery:
                state["chart"]["item"] = {}
        for missed in pending.values():
            if missed["identity"] in result["state"].get("withdrawn", ()):
                missed["invalidated"] = True
        for alert in alerts:
            formal = alert["stage"] == "formal"
            if formal and not _formal_close(alert, cutoff):
                continue
            identity = alert["identity"]
            if identity in identities:
                continue
            identities.append(identity)
            alert["delivery"] = "current" if current_delivery else "silent_catchup"
            if formal and (cold_replay or alert.get("fractal_time") != packet["proof_open"]
                           or alert["time"] != packet["proof_open"]
                           or published_age + quote_age >= 60):
                alert["delivery"] = "silent_catchup"
            if cold_replay and not formal:
                alert["delivery"] = "silent_catchup"
            entry = (result["state"].get("opportunities") or {}).get(alert["code"][:2]) or {}
            if entry.get("identity") == identity and entry.get("observed_at") == alert["time"]:
                if formal:
                    alert["limit"] = entry.get("limit")
                if alert["delivery"] == "current":
                    state["chart"]["item"] = entry
            if formal and alert["delivery"] != "current" and notifications_enabled:
                alert.update(delivery="pending", notified=False)
                pending[identity] = alert
                queued_here.add(identity)
            else:
                if alert["delivery"] == "current" and notifications_enabled:
                    send(alert)
                else:
                    alert["notified"] = False
                delivered.append(alert)
        cursor = cutoff
        overlap = _overlap(rows[:offset + 1], cursor)
        state.update(
            cursor=cursor, prior=dict(result.get("state") or {}), overlap=overlap,
            overlap_revision=_digest_rows(overlap),
            alert_identities=identities[-MAX_IDENTITIES:], last_status=str(result.get("status") or ""),
            fast_notified=fast_notified[-MAX_IDENTITIES:],
            fast_delivery_records=dict(list(delivery_records.items())[-MAX_IDENTITIES:]),
            proof_open=packet.get("proof_open"),
            published_utc=packet.get("published_utc"),
        )
        _atomic_json(state_path, state)
    # The latest close gets the first desktop slot. A newer packet, clock
    # mismatch or disabled delivery cannot silently consume a missed signal.
    if (pending and notifications_enabled and published_age >= 0 and 0 <= quote_age < 60
            and proof - last_close == timedelta(minutes=1)):
        for identity, alert in list(pending.items()):
            if current_guard is not None and not current_guard():
                break
            previous = delivery_records.get(identity, {})
            if previous.get("status") == "NOT_SHOWN" and previous.get("completed_at", 0) >= packet["published_utc"]:
                continue
            if datetime.fromisoformat(alert["time"]) > proof:
                continue
            buy = alert["side"] == "buy"
            limit = alert.get("limit")
            for bar in reversed(rows):
                if bar["time"] < alert["time"]:
                    break
                extreme = bar["low" if buy else "high"]
                if (extreme < alert["price"] if buy else extreme > alert["price"]) or (
                    limit is not None and (extreme <= limit if buy else extreme >= limit)
                ):
                    alert["invalidated"] = True
                    break
            send(alert, catchup=True)
            delivered.append(alert)
        _atomic_json(state_path, state)
    delivered.extend(alert for identity, alert in pending.items()
                     if identity in queued_here and alert["delivery"] == "pending")
    receipt = {
        "symbol": symbol, "status": "processed", "cursor": cursor,
        "rules_revision": revision, "new_close_count": len(new_rows),
        "alert_count": len(delivered), "alerts": delivered,
        "catchup_count": sum(a["delivery"] == "catchup" and a["notified"] for a in delivered),
        "pending_formal_count": len(pending),
    }
    _atomic_json(_receipt_path(state_root, symbol), receipt)
    return receipt


__all__ = ["CURRENT_PACKET_AGE_SECONDS", "STATE_SCHEMA", "process_packet", "reserve_formal_notice"]
