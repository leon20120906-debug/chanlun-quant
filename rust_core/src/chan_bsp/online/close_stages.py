"""Three close-only stages over the existing visible shadow evidence.

The caller supplies one closed candle at a time, in order, including candles
with no observation. Use one JSON-persistable state dict per symbol. Neither
lane changes the underlying observer, its notices, or their anchors.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any


_STATE = "close_stages_v1"
_WINDOW = 60
_TIMING = "LOCAL_TIMING_SHADOW_NOTICE"
_REVISION = "LOCAL_TIMING_REVISION_SHADOW_NOTICE"
_THIRD = frozenset({"3B", "3S"})
_PENDING = frozenset({"1B", "1S", "PZBC_B", "PZBC_S"})
_FORMAL = frozenset({"1B", "1S", "2B", "2S", "3B", "3S", "2B+3B", "2S+3S"})
_FORMAL_TRACE_FLAGS = (
    "displayed_actual", "source_event_unique", "record_active", "registration_published",
    "all_evidence_at_or_before_cutoff", "current_cutoff_confirmation",
)


def _stamp(value: Any) -> str | None:
    if not isinstance(value, (str, datetime)):
        return None
    text = str(value).strip()
    if len(text) <= 10:
        return None
    try:
        time = datetime.fromisoformat(text[:10].replace(".", "-") + text[10:])
        if time.tzinfo is not None:
            time = time.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        return None
    return time.isoformat()


def _price(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        price = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return (price or 0.0) if math.isfinite(price) else None


def _id(value: Any) -> str:
    return value if isinstance(value, str) and value.strip() else ""


def _rows(value: Any) -> list[Mapping[str, Any]]:
    if not isinstance(value, (list, tuple)):
        return []
    return [row for row in value if isinstance(row, Mapping)]


def _digest(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _point(value: Any) -> tuple[str, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    time, price = _stamp(value[0]), _price(value[1])
    return None if time is None or price is None else (time, price)


def _leg(value: Any, through: str) -> tuple[str, str, float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    start, end = _point((value[0], value[2])), _point((value[1], value[3]))
    if start is None or end is None or not start[0] < end[0] <= through:
        return None
    return start[0], end[0], start[1], end[1]


def _third_identity(row: Mapping[str, Any], symbol: str, code: str, through: str) -> dict | None:
    """Key the opportunity by physical roles, never by a window-local ID."""
    identity = row.get("identity")
    if (
        not isinstance(identity, Mapping)
        or str(identity.get("symbol", symbol)).upper() != symbol
        or identity.get("code", code) != code
    ):
        return None
    core = identity.get("core")
    if not isinstance(core, (list, tuple)) or len(core) != 3:
        return None
    legs = [_leg(member, through) for member in core]
    zd, zg = _price(identity.get("zd")), _price(identity.get("zg"))
    departure = _leg(identity.get("departure"), through)
    origin = _point(identity.get("return_origin"))
    if (
        any(leg is None for leg in legs)
        or zd is None or zg is None or zd > zg
        or departure is None or origin is None
        or origin != (departure[1], departure[3])
        or legs[-1][1] > departure[0]
    ):
        return None
    sell = code == "3S"
    departed = departure[2] > origin[1] if sell else departure[2] < origin[1]
    beyond_center = origin[1] < zd if sell else origin[1] > zg
    if not (departed and beyond_center):
        return None
    center = [legs, zd, zg]
    return {
        "key": _digest([center, code, departure, origin]),
        "center": _digest(center),
        "origin": list(origin),
        "boundary": zd if sell else zg,
        "identity": deepcopy(dict(identity)),
    }


def _side(code: str) -> str:
    return "buy" if code.endswith("B") else "sell"


def _event(
    stage: str, code: str, raw_code: str, cutoff: str, close: float, anchor: list,
    oid: str, event_id: str, identity: dict | None, reason: str,
) -> dict:
    return {
        "stage": stage,
        "code": code,
        "raw_code": raw_code,
        "side": _side(raw_code),
        "issued_at": cutoff,
        "price": close,
        "anchor_time": anchor[0],
        "anchor_price": anchor[1],
        "opportunity_id": oid,
        "event_id": event_id,
        "identity": deepcopy(identity),
        "reason": reason,
    }


def _notices(notices: Any) -> list[Mapping[str, Any]]:
    return _rows(notices.get("new_events") if isinstance(notices, Mapping) else notices)


def _current_notices(notices: list, cutoff: str, close: float, revision: Any) -> list:
    return [
        row for row in notices
        if _stamp(row.get("market_cutoff")) == cutoff
        and _id(row.get("event_id"))
        and (row.get("close") is None or _price(row["close"]) == close)
        and (revision is None or row.get("source_revision", revision) == revision)
    ]


def old_first_events(view, notices, bar, cutoff) -> list[dict]:
    """Project only the original lane's actually delivered first timing notices.

    Use stage ``old`` for scoring. Both codes, the notice ID and the anchor
    are preserved from the original notice.
    """
    end, close = _stamp(cutoff), _price(bar.get("close"))
    if end is None or close is None:
        raise ValueError("invalid closed candle")
    through = _stamp(bar.get("time")) or end
    view = view or {}
    third = {
        (_id(row.get("opportunity_id")), _id(row.get("bsp_code"))): row.get("identity")
        for row in _rows(view.get("third_observations"))
    }
    events, seen = [], set()
    for row in _current_notices(_notices(notices), end, close, view.get("source_revision")):
        code, oid, eid = _id(row.get("bsp_code")), _id(row.get("opportunity_id")), row["event_id"]
        anchor = _point(row.get("anchor"))
        if (
            row.get("event_type") != _TIMING or row.get("formal_bsp") is True
            or not code or not oid or eid in seen
            or anchor is None or anchor[0] > through
        ):
            continue
        seen.add(eid)
        events.append(_event(
            "old", code, code, str(cutoff), close, [str(row["anchor"][0]), anchor[1]],
            oid, eid, third.get((oid, code)) if code in _THIRD else None, _TIMING,
        ))
    return events


def _outside(sell: bool, low: float, high: float, third: dict) -> bool:
    origin = third["origin"][1]
    boundary = third["boundary"]
    return (high >= boundary or low < origin) if sell else (low <= boundary or high > origin)


def _return_ok(row: Mapping[str, Any], sell: bool, third: dict) -> bool | None:
    """False retires the return; missing evidence only prevents a turn."""
    if (
        row.get("structure_ok") is False or row.get("price_position_ok") is False
        or row.get("return_structure_completed") is True
    ):
        return False
    low, high = _price(row.get("return_low")), _price(row.get("return_high"))
    ranges = [(low, high)]
    proof = row.get("source_extraction")
    if isinstance(proof, Mapping) and "whole_return_range" in proof:
        whole = proof["whole_return_range"]
        ranges.append(
            (_price(whole[0]), _price(whole[1]))
            if isinstance(whole, (list, tuple)) and len(whole) == 2
            else (None, None)
        )
    for low, high in ranges:
        if low is not None and high is not None and low <= high and _outside(sell, low, high, third):
            return False
    if (
        any(low is None or high is None or low > high for low, high in ranges)
        or row.get("structure_ok") is not True or row.get("price_position_ok") is not True
        or ("boundary" in row and _price(row["boundary"]) != third["boundary"])
    ):
        return None
    return True


def _wick_break(sell: bool, low: float, high: float, anchor_price: float) -> bool:
    return high > anchor_price if sell else low < anchor_price


def _intact_at_issue(
    anchor: list, observation: Mapping[str, Any], sell: bool, recent: dict, opened: str,
    *, source_required: bool,
) -> bool:
    time, price = _point(anchor)
    if any(
        candle_time >= time and _wick_break(sell, low, high, price)
        for candle_time, (_, low, high) in recent.items()
    ):
        return False
    pivot = recent.get(time)
    if pivot is not None and pivot[2 if sell else 1] != price:
        return False
    proof = observation.get("source_extraction")
    if isinstance(proof, Mapping) and "timing_endpoint_intact" in proof:
        return (
            proof["timing_endpoint_intact"] is True
            and ("current_extreme" not in proof or _point(proof["current_extreme"]) == (time, price))
            and ("physical_bar_through" not in proof or _stamp(proof["physical_bar_through"]) == opened)
        )
    return pivot is not None and not source_required


def _mark_wick(track: dict | None, sell: bool, opened: str, end: str, low: float, high: float) -> None:
    if track is not None and track["broken_at"] is None:
        time, price = _point(track["anchor"])
        if time < opened and _wick_break(sell, low, high, price):
            track["broken_at"] = end


def _native_rows(source: Mapping[str, Any], opened: str, end: str) -> tuple | list:
    for field, expected in (("as_of_bar_time", opened), ("as_of_close_time", end)):
        if source.get(field) is not None and _stamp(source[field]) != expected:
            raise ValueError("native stroke snapshot is not for this closed candle")
    if (
        source.get("schema_version", 1) != 1
        or not source.get("as_of_bar_time") or not source.get("as_of_close_time")
    ):
        return ()
    strokes = source.get("strokes")
    return strokes if isinstance(strokes, (list, tuple)) else ()


def _native_turn(
    strokes: tuple | list, anchor: list, *, sell: bool, opened: str,
    end: str, close: float, recent: dict,
) -> bool:
    """Only the unique native A starting at the pivot and its immediate B."""
    start, level = _point(anchor)
    positions = [
        i for i, stroke in enumerate(strokes)
        if isinstance(stroke, Mapping)
        and _stamp(stroke.get("t1")) == start and _price(stroke.get("p1")) == level
        and start < (_stamp(stroke.get("t2")) or "") <= opened
    ]
    if len(positions) != 1 or positions[0] + 1 >= len(strokes):
        return False
    a, b = strokes[positions[0]:positions[0] + 2]
    if not isinstance(b, Mapping):
        return False
    turn, finish = _stamp(a.get("t2")), _stamp(b.get("t2"))
    a_end, b_end = _price(a.get("p2")), _price(b.get("p2"))
    if (
        type(a.get("idx")) is not int or type(b.get("idx")) is not int
        or a["idx"] < 0 or b["idx"] != a["idx"] + 1
        or _stamp(b.get("t1")) != turn or _price(b.get("p1")) != a_end
        or finish is None or not turn < finish <= opened
        or a_end is None or b_end is None
        or any(
            row.get("is_sure") is not True or row.get("is_virtual") is not False
            or ("confirmed_at" in row and not (_stamp(row.get("t2")) <= (_stamp(row["confirmed_at"]) or "") <= end))
            for row in (a, b)
        )
        or any(
            a[left] != b[right]
            for left, right in (("end_bar_idx", "begin_bar_idx"), ("end_klc_idx", "begin_klc_idx"))
            if left in a and right in b
        )
    ):
        return False
    directions = tuple(str(row.get("direction") or row.get("dir") or "").strip().lower() for row in (a, b))
    wick_field = "high" if sell else "low"
    if wick_field in b:
        extreme = _price(b[wick_field])
        if extreme is None or not (b_end <= extreme < level if sell else level < extreme <= b_end):
            return False
    elif turn not in recent or finish not in recent:
        # A past endpoint alone cannot prove the entire retest stayed clear.
        return False
    # Even a native range cannot override an actual wick that touched the pivot.
    for time, (_, low, high) in recent.items():
        if turn <= time <= finish and (high >= level if sell else low <= level):
            return False
    if sell:
        return directions == ("down", "up") and a_end < b_end < level and close < a_end
    return directions == ("up", "down") and a_end > b_end > level and close > a_end


def _revision_notice(row: Mapping[str, Any], end: str) -> bool:
    before, after = _point(row.get("previous_anchor")), _point(row.get("anchor"))
    broken = _stamp(row.get("previous_anchor_broken_at"))
    return bool(
        row.get("event_type") == _REVISION
        and row.get("formal_bsp") is False and row.get("bsp_code") in _THIRD
        and all(_id(row.get(key)) for key in (
            "opportunity_id", "current_opportunity_id", "original_notice_id", "replaces_event_id",
            "original_notification_key", "notification_key",
        ))
        and type(row.get("revision_no")) is int and row["revision_no"] > 0
        and before and after and broken and before[0] < broken <= end
        and before[0] < after[0]
        and (before[1] < after[1] if row["bsp_code"] == "3S" else before[1] > after[1])
    )


def _apply_timing(
    entry: dict, row: Mapping[str, Any], observation: Mapping[str, Any],
    recent: dict, opened: str, end: str, bar_no: int,
) -> None:
    eid = row["event_id"]
    chain = entry["timing"]
    replacing = row["event_type"] == _REVISION
    if replacing:
        if (
            chain is None or not chain["key"] or chain["broken_at"] is None
            or not _revision_notice(row, end)
            or row["opportunity_id"] != chain["original_oid"]
            or row["original_notice_id"] != chain["original_id"]
            or row["replaces_event_id"] != chain["last_id"]
            or row["original_notification_key"] != chain["key"]
            or eid == chain["last_id"] or any(item["event_id"] == eid for item in chain["superseded"])
            or row["revision_no"] != chain["revision_no"] + 1
            or _point(row["previous_anchor"]) != _point(chain["anchor"])
            or _stamp(row["previous_anchor_broken_at"]) != chain["broken_at"]
        ):
            return
    elif row["event_type"] != _TIMING or chain is not None:
        return

    anchor = [str(row["anchor"][0]), _price(row["anchor"][1])]
    intact = _intact_at_issue(
        anchor, observation, entry["code"] == "3S", recent, opened, source_required=replacing,
    )
    issue = {
        "anchor": anchor, "issued_at": end, "issued_bar_no": bar_no,
        "intact_at_issue": intact, "broken_at": None,
    }
    if not replacing:
        # Preserve the actual notice even if it cannot seed a turn. Only a
        # subsequent wick and a validated replacement can restart its clock.
        entry["timing"] = {
            **issue, "original_id": eid, "last_id": eid,
            "original_oid": row["opportunity_id"], "key": _id(row.get("notification_key")),
            "revision_no": 0, "superseded": [],
        }
    elif intact:
        chain["superseded"].append({
            "anchor": chain["anchor"], "event_id": chain["last_id"], "broken_at": chain["broken_at"],
            "issued_at": chain.get("issued_at"), "issued_bar_no": chain.get("issued_bar_no"),
        })
        chain.update(issue, last_id=eid, revision_no=row["revision_no"])


def _verified_formal_proof(trace: Any) -> Mapping[str, Any] | None:
    if not isinstance(trace, Mapping) or trace.get("verified", True) is not True:
        return None
    proof = trace.get("proof", trace)
    if (
        not isinstance(proof, Mapping) or proof.get("verified", True) is not True
        or any(proof.get(flag) is not True or trace.get(flag, True) is not True for flag in _FORMAL_TRACE_FLAGS)
    ):
        return None
    return proof


def _formal_events(
    ledger: dict, rows: list, end: str, cutoff: str, close: float, opened: str,
) -> list[dict]:
    baseline = not ledger["formal_covered"]
    ledger["formal_covered"] = True
    events = []
    seen = ledger["formal_seen"]
    for row in rows:
        trace = row.get("trace")
        proof = _verified_formal_proof(trace)
        if proof is None:
            continue
        sources = (row, trace) if proof is trace else (row, trace, proof)
        code = _id(row.get("bsp_code") or row.get("code"))
        raw_code = _id(row.get("raw_code", code))
        eid, sid = _id(row.get("event_id")), _id(row.get("signal_id"))
        signals = [
            _stamp(source[key]) for source in sources
            for key in ("first_signal_time", "signal_time", "signal_first_cutoff")
            if source.get(key) not in (None, "")
        ]
        first_cutoffs = [
            _stamp(source["confirmation_first_cutoff"]) for source in sources
            if source.get("confirmation_first_cutoff") not in (None, "")
        ]
        confirmations = [
            _stamp(row[key]) for key in (
                "confirmation_time", "confirmed_at", "evidence_complete_time",
                "evidence_confirmation_time", "fractal_confirmation_time",
                "first_confirmation_time", "first_evidence_confirmation_time",
                "first_fractal_confirmation_time", "current_confirmation_time",
                "current_evidence_confirmation_time", "current_fractal_confirmation_time",
            )
            if row.get(key) not in (None, "")
        ]
        anchor_time = row.get("anchor_time", row.get("event_time"))
        anchor = _point((anchor_time, row.get("anchor_price", row.get("event_price"))))
        not_backfilled = (
            row["is_backfilled"] is False if "is_backfilled" in row
            else row.get("state") == "TRIGGERED" and row.get("replay_only") is False
        )
        if (
            code not in _FORMAL or raw_code not in _FORMAL or _side(code) != _side(raw_code)
            or ("code" in row and row["code"] != code)
            or row.get("side", _side(code)) != _side(code) or not (eid or sid)
            or row.get("formal_bsp") is not True or not not_backfilled
            or row.get("replay_only", False) is not False
            or row.get("is_first_signal", True) is not True
            or ("symbol" in row and str(row["symbol"]).upper() != ledger["symbol"])
            or any(row.get(key) for key in (
                "backfilled", "backfill", "near", "is_near", "near_bsp", "is_near_bsp",
                "pzbc", "is_pzbc", "historical_morphology",
            ))
            or any(
                str(row.get(key, "")).strip().lower().startswith((
                    "near", "pzbc", "consolidation_divergence", "backfill", "historical", "morphology",
                ))
                for key in ("bsp_family", "kind", "state", "event_type", "analysis_lane", "analysis_state")
            )
            or anchor is None or not signals or signals[0] is None
            or any(time != signals[0] for time in signals)
            or signals[0] > end
            or ("decision_cutoff_time" in row and _stamp(row["decision_cutoff_time"]) != signals[0])
            or any(time != signals[0] for time in first_cutoffs)
            or not (confirmations or first_cutoffs)
            or any(time is None or not anchor[0] <= time <= signals[0] for time in confirmations + first_cutoffs)
        ):
            continue
        keys = [f"{kind}:{value}" for kind, value in (("event", eid), ("signal", sid)) if value]
        duplicate = any(key in seen for key in keys)
        seen.update(dict.fromkeys(keys, True))
        if baseline or duplicate or signals[0] != end:
            continue
        oid = _id(row.get("opportunity_id") or row.get("trade_opportunity_id") or row.get("hypothesis_id"))
        entry = ledger["thirds"].get(ledger["third_ids"].get(oid))
        third_code = code.split("+")[-1]
        if not entry and third_code in _THIRD and "identity" in row:
            geometry = _third_identity(row, ledger["symbol"], third_code, opened)
            if geometry:
                entry = ledger["thirds"].get(geometry["key"])
        identity = entry["identity"] if entry and entry["code"] == third_code else None
        event = _event(
            "formal", code, raw_code, cutoff, close, [str(anchor_time), anchor[1]],
            oid or sid or eid, eid or sid, identity, "authoritative_first_signal",
        )
        event["trace"] = deepcopy(trace)
        events.append(event)
    return events


def advance_stages(state, *, symbol, cutoff, bar, view, notices, terminal_source, formal=None) -> list[dict]:
    """Advance one frame, or return the last frame's events on an exact retry.

    ``bar.time`` is the candle's open; native stroke endpoints use that clock.
    Feed every actual closed candle. A turn is eligible on candles 1–60 after
    a timing notice or validated revision, not after its frozen pivot candle.
    ``notices`` is the original observer's ``new_events`` (or its result).

    ``formal=None`` means uncovered. Otherwise supply the real-time authority's
    ``strict_new`` list, directly or wrapped in a mapping. Only verified
    first-display traces with current-cutoff confirmation qualify. The first
    covered frame only seeds the baseline; gaps do not reset it.
    """
    view, terminal_source = view or {}, terminal_source or {}
    symbol = _id(symbol).strip().upper()
    issued = str(cutoff)
    end, opened = _stamp(cutoff), _stamp(bar.get("time"))
    low, high, close = (_price(bar.get(key)) for key in ("low", "high", "close"))
    if (
        not symbol or end is None or opened is None or not opened < end
        or low is None or high is None or close is None or not low <= close <= high
    ):
        raise ValueError("invalid closed candle")
    if "as_of_close_time" in view and _stamp(view["as_of_close_time"]) != end:
        raise ValueError("observation view is not for this closed candle")
    formal_rows = formal.get("strict_new") if isinstance(formal, Mapping) else formal
    if formal is not None and not isinstance(formal_rows, list):
        raise ValueError("formal must be None, a strict_new list, or a mapping containing one")
    ledger = state.get(_STATE)
    if ledger is not None and (ledger["symbol"] != symbol or end < ledger["last_cutoff"]):
        raise ValueError("out-of-order or wrong-symbol closed candle")

    strokes = _native_rows(terminal_source, opened, end)
    observations = _rows(view.get("observations")) + _rows(view.get("third_observations"))
    notices = _notices(notices)
    revision = view.get("source_revision")
    digest = _digest([
        symbol, end, bar, view.get("as_of_close_time"), revision,
        [{key: value for key, value in row.items() if key != "received_at"} for row in observations],
        notices, terminal_source.get("schema_version"), terminal_source.get("source_revision"),
        terminal_source.get("as_of_bar_time"), terminal_source.get("as_of_close_time"),
        terminal_source.get("strokes"), formal,
    ])
    if ledger is not None:
        if end == ledger["last_cutoff"]:
            if digest != ledger["last_digest"]:
                raise ValueError("different sources for the same closed candle")
            return deepcopy(ledger["last_events"])
        if opened < ledger["last_cutoff"]:
            raise ValueError("overlapping closed candles")
    else:
        ledger = {
            "symbol": symbol, "bar_no": 0, "recent": {}, "observed": {},
            "thirds": {}, "third_ids": {}, "center_origins": {},
            "formal_covered": False, "formal_seen": {},
        }

    bar_no = ledger["bar_no"] + 1
    recent = {time: candle for time, candle in ledger["recent"].items() if bar_no - candle[0] <= _WINDOW}
    recent[opened] = [bar_no, low, high]
    thirds, third_ids = ledger["thirds"], ledger["third_ids"]
    for entry in thirds.values():
        if entry["retired"]:
            continue
        sell = entry["code"] == "3S"
        entry["retired"] = _outside(sell, low, high, entry)
        _mark_wick(entry["timing"], sell, opened, end, low, high)

    current_notices = _current_notices(notices, end, close, revision)
    revised_points = {
        (row["current_opportunity_id"], row["bsp_code"], _point(row["anchor"]))
        for row in current_notices if _revision_notice(row, end)
    }
    events, visible = [], {}
    for row in observations:
        code, oid = _id(row.get("bsp_code")), _id(row.get("opportunity_id"))
        if (
            not oid or code not in (_FORMAL | _PENDING) or row.get("side") != _side(code)
            or ("closed_bar_close_time" in row and _stamp(row["closed_bar_close_time"]) != end)
            or ("closed_bar_open_time" in row and _stamp(row["closed_bar_open_time"]) != opened)
            or (revision is not None and row.get("source_revision", revision) != revision)
            or (row.get("symbol") is not None and str(row["symbol"]).upper() != symbol)
        ):
            continue
        raw_time = row.get("current_extreme_time")
        point = _point((raw_time, row.get("current_extreme_price")))
        anchor = [str(raw_time), point[1]] if point and point[0] <= opened else None
        if code in _THIRD:
            geometry = _third_identity(row, symbol, code, opened)
            if geometry is None:
                continue
            key = geometry["key"]
            if third_ids.get(oid, key) != key:
                continue
            origin = ledger["center_origins"].setdefault(geometry["center"], geometry["origin"])
            if origin != geometry["origin"]:
                continue
            third_ids[oid] = key
            entry = thirds.setdefault(key, {
                **geometry, "code": code, "opportunity_id": oid, "observation": None,
                "timing": None, "retired": False, "observed": False, "turned": False,
            })
            sell = code == "3S"
            valid = _return_ok(row, sell, entry)
            if valid is False or _outside(sell, low, high, entry):
                entry["retired"] = True
            if entry["retired"] or valid is not True or anchor is None or point[0] <= origin[0]:
                continue
            if not (origin[1] <= point[1] < entry["boundary"] if sell else origin[1] >= point[1] > entry["boundary"]):
                continue
            visible[oid] = (entry, row, anchor)
            if entry["observed"]:
                continue
            entry["observed"] = True
            if (oid, code, point) in revised_points:
                # A replay starting in the middle of a revision chain cannot
                # relabel the replacement as that opportunity's first event.
                continue
            entry["observation"] = {"anchor": anchor}
            identity, event_key = entry["identity"], key
            output_oid = entry["opportunity_id"]
        else:
            if (
                oid in ledger["observed"] or anchor is None
                or row.get("structure_ok") is not True or row.get("price_position_ok") is not True
            ):
                continue
            ledger["observed"][oid] = True
            identity, event_key, output_oid = None, oid, oid
        display = f"{_side(code).upper()}_PENDING" if code in _PENDING else code
        events.append(_event(
            "observation", display, code, issued, close, anchor, output_oid,
            "closeobs_" + _digest([symbol, event_key])[:32], identity, "visible_observation",
        ))

    for row in current_notices:
        kind = row.get("event_type")
        if kind not in (_TIMING, _REVISION) or row.get("formal_bsp") is not False:
            continue
        oid = _id(row.get("current_opportunity_id" if kind == _REVISION else "opportunity_id"))
        if oid not in visible:
            continue
        entry, observation, anchor = visible[oid]
        if entry["retired"] or row.get("bsp_code") != entry["code"] or _point(row.get("anchor")) != _point(anchor):
            continue
        _apply_timing(entry, row, observation, recent, opened, end, bar_no)

    if strokes and (
        revision is None or terminal_source.get("source_revision", revision) == revision
    ):
        for entry, _, _ in visible.values():
            if entry["turned"] or entry["retired"]:
                continue
            track = entry["timing"]
            if not track or track.get("intact_at_issue") is not True or track["broken_at"] is not None:
                continue
            issue_bar = track.get("issued_bar_no")
            if type(issue_bar) is not int or not 1 <= bar_no - issue_bar <= _WINDOW:
                continue
            code = entry["code"]
            anchor = track["anchor"]
            if _native_turn(strokes, anchor, sell=code == "3S", opened=opened, end=end, close=close, recent=recent):
                entry["turned"] = True
                trigger = "timing_revision" if track["revision_no"] else "original_timing"
                event = _event(
                    "turn", code, code, issued, close, anchor, entry["opportunity_id"],
                    "closeturn_" + _digest([symbol, entry["key"]])[:32], entry["identity"],
                    f"confirmed_native_turn_from_{trigger}",
                )
                event.update(timing_notice_id=track["last_id"], original_notice_id=track["original_id"])
                if track["revision_no"]:
                    event["replaces_event_id"] = track["superseded"][-1]["event_id"]
                events.append(event)

    if formal_rows is not None:
        events.extend(_formal_events(ledger, _rows(formal_rows), end, issued, close, opened))
    ledger.update(bar_no=bar_no, recent=recent, last_cutoff=end, last_digest=digest, last_events=deepcopy(events))
    state[_STATE] = ledger
    return events


__all__ = ["advance_stages", "old_first_events"]
