"""Project delivered notices and closed-bar invalidations into a display-only chart."""
from __future__ import annotations

import math
from copy import deepcopy
from datetime import datetime, timedelta

from chan_bsp.online.predictive_observation_view import RULES_REVISION as VISIBLE_REVISION
from mt5_sync_support.closed_bars import parse_kline_open_time
from mt5_close_feed import BASE_LEVEL, CHART_SCHEMA, atomic_write_json, market_time, read_json
from nested_predictive_replay import _frame_key, _visible_notice_envelope


NOTICE_KINDS = {
    "FORECAST_SHADOW_NOTICE": "forecast",
    "LOCAL_TIMING_SHADOW_NOTICE": "timing",
    "LOCAL_TIMING_REVISION_SHADOW_NOTICE": "revision",
}
PROJECTION_NAME = "mt5_close_shadow_state.json"
PROJECTION_SCHEMA = "chan_close_projection_v1"
MARKER_LIMIT = 64
MAX_TICK_LAG = 30  # Broker wall seconds after the proved M1 close.
MAX_PACKET_AGE = 30  # UTC seconds between export and successful read.
MAX_WRITE_LAG = 30  # UTC seconds between successful read and chart replace.


def _utc_seconds(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() != timedelta(0):
        raise ValueError("mt5_close_receipt_needs_utc")
    return stamp.timestamp()


def delivery_kind(receipt, written_at, *, recovered=False):
    if recovered:
        return "recovered"
    kind = receipt["receipt_kind"]
    if kind != "single_append_observed":
        return {
            "initial_warmup": "warmup",
            "restart_backfill": "restart",
            "batch_backfill": "backfill",
        }[kind]
    packet = receipt["mt5_close_feed"]
    cutoff = receipt["market_close_time"]
    tick_lag = (market_time(packet["server_tick"]) - market_time(cutoff)).total_seconds()
    read_at = _utc_seconds(receipt["read_at_utc"])
    if (receipt["proof_bar_open_time"] == packet["proof_open"] == cutoff
        and 0 <= tick_lag <= MAX_TICK_LAG
        and 0 <= read_at - packet["exported_utc"] <= MAX_PACKET_AGE
        and 0 <= written_at - read_at <= MAX_WRITE_LAG):
        return "current"
    return "delayed"


def _price(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("mt5_close_notice_price_invalid")
    return float(value)


def _anchor(pair):
    time, price = pair
    return [parse_kline_open_time(time).isoformat(sep=" ", timespec="seconds"), _price(price)]


def _fixed_identity(observation):
    """Bind an ID alias to the same proven core, boundary and departure endpoint."""
    identity = observation["identity"]
    code = observation["bsp_code"]
    zd, zg = _price(identity["zd"]), _price(identity["zg"])
    boundary = _price(observation["boundary"])
    origin = _anchor(identity["return_origin"])
    if (zd > zg or boundary != (zg if code == "3B" else zd)
        or origin != _anchor([identity["departure"][1], identity["departure"][3]])
        or len(identity["core"]) != 3):
        raise ValueError("mt5_close_notice_fixed_setup_invalid")
    core = [[_anchor([t1, p1]), _anchor([t2, p2])] for t1, t2, p1, p2 in identity["core"]]
    return {"code": code, "core": core, "zd": zd, "zg": zg, "boundary": boundary, "origin": origin}


def _anchor_broken(code, bar, price):
    wick = bar["low"] if code == "3B" else bar["high"]
    return _beyond(code, wick, price)


def _beyond(code, price, anchor):
    return price < anchor if code == "3B" else price > anchor


def _setup_broken(fixed, bar):
    origin = fixed["origin"][1]
    if fixed["code"] == "3B":
        return bar["low"] <= fixed["boundary"] or bar["high"] > origin
    return bar["high"] >= fixed["boundary"] or bar["low"] < origin


def _marker(kind, notice_id, code, anchor, cutoff, close, *, parent=""):
    return {"id": notice_id, "kind": kind, "code": code, "market_cutoff": cutoff,
            "close": close, "anchor_time": anchor[0], "anchor_price": anchor[1],
            "parent_notice_id": parent}


def _project(setups, frame, bar, records, digest):
    """Update only already-notified setups, using this one physical close."""
    view, result = frame["evidence"], frame["result"]
    cutoff, close = view["as_of_close_time"], bar["close"]
    observed = {}
    by_setup = {}
    for obs in view["third_observations"]:
        if obs["bsp_code"] not in ("3B", "3S"):
            continue
        fixed = _fixed_identity(obs)
        key = digest(fixed)
        observed[obs["opportunity_id"]] = (key, fixed, obs)
        by_setup.setdefault(key, []).append(obs)
    results = {row["opportunity_id"]: row for row in result["results"]}
    prior = tuple(setups)
    hard = {key for key in prior if not setups[key]["retired"] and _setup_broken(setups[key]["fixed"], bar)}
    markers = []
    fresh = set()

    for record in records:
        event = record["event"]
        kind = NOTICE_KINDS[event["event_type"]]
        code, oid, notice_id = event["bsp_code"], event["opportunity_id"], event["event_id"]
        anchor = _anchor(event["anchor"])
        current_oid = event.get("current_opportunity_id", oid) if kind == "revision" else oid
        key, fixed, obs = observed[current_oid]
        stage = "forecast_ready" if kind == "forecast" else "local_timing_ready"
        if (code != fixed["code"] or results[current_oid][stage] is not True
            or anchor != _anchor([obs["current_extreme_time"], obs["current_extreme_price"]])
            or anchor[0] > bar["time"]):
            raise ValueError("mt5_close_canonical_notice_binding_mismatch")
        setup = setups.setdefault(key, {
            "fixed": fixed, "forecast": None, "timing": None, "retired": False,
            "pending": False,
        })
        # The frozen setup wins over any current re-interpretation on this bar.
        if setup["retired"] or key in hard:
            continue
        timing = setup["timing"]
        parent = ""
        if kind == "revision":
            if timing is None:
                raise ValueError("mt5_close_revision_lacks_a_delivered_timing")
            old = timing["anchor"]
            broken_at = timing["broken_at"]
            if broken_at is None and _anchor_broken(code, bar, old[1]):
                broken_at = cutoff
            if (oid != timing["opportunity_id"]
                or event["original_notice_id"] != timing["original_id"]
                or event["original_notification_key"] != timing["notification_key"]
                or event["replaces_event_id"] != timing["id"]
                or _anchor(event["previous_anchor"]) != old
                or event["revision_no"] != timing["number"] + 1
                or broken_at is None or event["previous_anchor_broken_at"] != broken_at
                or anchor[0] <= old[0]
                or not _beyond(code, anchor[1], old[1])
                or _anchor_broken(code, bar, anchor[1])):
                raise ValueError("mt5_close_revision_does_not_replace_delivered_chain_head")
            parent = timing["id"]
            timing.update(id=notice_id, anchor=anchor, number=event["revision_no"], broken_at=None)
        elif kind == "timing":
            if timing is not None:
                raise ValueError("mt5_close_repeated_first_timing")
            setup["timing"] = {
                "id": notice_id, "anchor": anchor, "original_id": notice_id, "opportunity_id": oid,
                "notification_key": event["notification_key"], "number": 0, "broken_at": None,
            }
        else:
            if setup["forecast"] is not None:
                raise ValueError("mt5_close_repeated_first_forecast")
            setup["forecast"] = {"id": notice_id, "anchor": anchor}
        setup["pending"] = False
        fresh.add(key)
        markers.append((_marker(kind, notice_id, code, anchor, cutoff, close, parent=parent),
                        record["local_delivery"]["recovered"]))

    def invalidate(kind, code, notice):
        parent = notice["id"]
        stable = digest([kind, parent, cutoff]).split(":")[-1]
        markers.append((_marker(kind, "csh_" + stable[:32], code, notice["anchor"],
                                cutoff, close, parent=parent), False))

    for key in prior:
        setup = setups[key]
        if setup["retired"]:
            continue
        timing = setup["timing"]
        notice = timing or setup["forecast"]
        code = setup["fixed"]["code"]
        if key in hard:
            invalidate("setup_invalid", code, notice)
            setup["retired"] = True
            continue
        if key in fresh:
            # A verified replacement carries the old ID even on the break bar.
            continue
        candidates = by_setup.get(key, [])
        available = False
        if len(candidates) == 1:
            obs = candidates[0]
            readiness = results.get(obs["opportunity_id"], {})
            available = (
                obs["structure_ok"] is True and obs["price_position_ok"] is True
                and (readiness.get("forecast_ready") is True if timing is None else
                     readiness.get("local_timing_ready") is True
                     and _anchor([obs["current_extreme_time"], obs["current_extreme_price"]]) == timing["anchor"])
            )
        if available:
            setup["pending"] = False
        if timing is not None and _anchor_broken(code, bar, timing["anchor"][1]):
            if timing["broken_at"] is None:
                invalidate("timing_invalid", code, timing)
                timing["broken_at"] = cutoff
        elif not available and not setup["pending"]:
            invalidate("evidence_pending", code, notice)
            setup["pending"] = True
    return markers


class Mt5CloseShadow:
    """One durable projection checkpoint, ahead of its replaceable chart at most one close."""

    def __init__(self, output, feed, *, warmup_count, digest, now):
        self.feed = feed
        self.path = output / PROJECTION_NAME
        self.warmup_count = warmup_count
        self.digest = digest
        self.now = now
        binding = {"output": str(output), **feed.binding}
        try:
            self.state = read_json(self.path)
        except FileNotFoundError:
            self.state = {"schema": PROJECTION_SCHEMA, "binding": binding,
                          "latest": None, "setups": {}, "markers": []}
        if (not isinstance(self.state, dict) or self.state.get("schema") != PROJECTION_SCHEMA
            or self.state.get("binding") != binding or "latest" not in self.state
            or not isinstance(self.state.get("setups"), dict) or not isinstance(self.state.get("markers"), list)):
            raise ValueError("mt5_close_projection_binding_mismatch")

    def _chart(self, state):
        latest = state["latest"]
        if latest is None:
            return None
        return {
            "schema": CHART_SCHEMA, "symbol": self.feed.symbol, "base_level": BASE_LEVEL,
            "formal_bsp": False, "execution_allowed": False, "status": "ok",
            "market_cutoff": latest["clock"]["as_of_bar_close_time"],
            "revision": latest["clock"]["snapshot_revision"], "published_utc": latest["published_utc"],
            "markers": state["markers"][-MARKER_LIMIT:],
        }

    def _check_channel(self):
        expected = self._chart(self.state)
        existing = self.feed.read_chart()
        latest = self.state["latest"]
        identity = self.digest(existing) if existing is not None else None
        present = identity == (self.digest(expected) if expected is not None else None)
        if existing is not None and not present and (
            latest is None or identity != latest["previous_chart_digest"]
        ):
            raise ValueError("mt5_close_chart_unowned_or_newer")
        seen = self.feed.read_seen()
        if seen is not None:
            if expected is None or seen["market_cutoff"] > expected["market_cutoff"]:
                raise ValueError("mt5_close_seen_unowned_or_newer")
            if seen["market_cutoff"] == expected["market_cutoff"]:
                markers = expected["markers"]
                if (seen["revision"] != expected["revision"] or seen["marker_count"] != len(markers)
                    or seen["last_marker_id"] != (markers[-1]["id"] if markers else "")):
                    raise ValueError("mt5_close_seen_chart_mismatch")
        return present

    def reconcile(self, committed, closed, predictive):
        present = self._check_channel()
        latest = self.state["latest"]
        if committed is None:
            if latest is not None:
                raise ValueError("mt5_close_projection_ahead_of_progress")
            return
        count = committed["prefix"]["bar_count"]
        if latest is not None and latest["bar_count"] == count:
            if latest["clock"] != committed["clock"]:
                raise ValueError("mt5_close_projection_clock_mismatch")
            if not present:
                self._restamp("recovered")
        else:
            self.commit(committed, closed[count - 1], predictive, recovered=True)

    def _committed_frame(self, committed, bar, predictive):
        clock, receipt = committed["clock"], committed["receipt"]
        cutoff = clock["as_of_bar_close_time"]
        directory = predictive.visible_directory
        frame = read_json(directory / "frames" / (_frame_key(cutoff) + ".json"))
        ledger = predictive.visible_observer.state
        if (ledger["last_clock"] != {**clock, "rules_revision": clock["rules_revision"] + "/" + VISIBLE_REVISION}
            or ledger["last_result"] != frame["result"]
            or frame["file_shadow"] != receipt or frame["close"] != bar["close"]
            or frame["evidence"]["as_of_close_time"] != cutoff
            or frame["evidence"]["source_revision"] != clock["snapshot_revision"]
            or receipt["market_close_time"] != cutoff
            or market_time(bar["time"]) + timedelta(minutes=1) != market_time(cutoff)):
            raise ValueError("mt5_close_committed_frame_binding_mismatch")
        records = []
        for event in frame["result"]["new_events"]:
            if event["event_type"] not in NOTICE_KINDS or event.get("bsp_code") not in ("3B", "3S"):
                continue
            envelope = _visible_notice_envelope(event)
            record = read_json(directory / "events" / (event["event_id"] + ".json"))
            delivery = record.pop("local_delivery", {})
            if (record != envelope or event["formal_bsp"] is not False
                or event["market_cutoff"] != cutoff or event["source_revision"] != clock["snapshot_revision"]
                or event["close"] != bar["close"] or delivery.get("local_message_id") != event["event_id"]
                or delivery.get("market_close_time") != cutoff
                or delivery.get("receipt_kind") != receipt["receipt_kind"]
                or delivery.get("read_at_utc") != receipt["read_at_utc"]
                or type(delivery.get("recovered")) is not bool):
                raise ValueError("mt5_close_canonical_notice_file_binding_mismatch")
            records.append({**record, "local_delivery": delivery})
        return frame, records

    def commit(self, committed, bar, predictive, *, recovered=False):
        self._check_channel()
        old_chart = self._chart(self.state)
        latest = self.state["latest"]
        count = committed["prefix"]["bar_count"]
        clock, receipt = committed["clock"], committed["receipt"]
        if count != (self.warmup_count if latest is None else latest["bar_count"] + 1) or (
            old_chart is not None and (
                clock["as_of_bar_close_time"] <= old_chart["market_cutoff"]
                or clock["snapshot_revision"] == old_chart["revision"]
            )
        ):
            raise ValueError("mt5_close_projection_progress_not_consecutive")
        frame, records = self._committed_frame(committed, bar, predictive)
        state = deepcopy(self.state)
        markers = _project(state["setups"], frame, bar, records, self.digest)
        written_at = _utc_seconds(self.now())
        state["latest"] = {
            "clock": clock, "bar_count": count, "published_utc": int(written_at),
            "previous_chart_digest": self.digest(old_chart) if old_chart is not None else None,
        }
        for marker, notice_recovered in markers:
            marker.update(
                delivery=delivery_kind(receipt, written_at, recovered=recovered or notice_recovered),
                read_utc=int(_utc_seconds(receipt["read_at_utc"])), written_utc=int(written_at),
            )
            state["markers"].append(marker)
        self._save(state)
        guard = None
        if any(marker["delivery"] == "current" for marker, _ in markers):
            guard = lambda: delivery_kind(receipt, _utc_seconds(self.now())) == "current"
        if not atomic_write_json(self.feed.chart_path, self._chart(state), before_replace=guard):
            self._restamp("delayed", only_current=True)

    def _save(self, state):
        atomic_write_json(self.path, state)
        self.state = state

    def _restamp(self, delivery, *, only_current=False):
        # No new decision or ID. If a chart was never made visible, repairing
        # its latest cutoff must not claim it was delivered in real time.
        state = deepcopy(self.state)
        latest = state["latest"]
        written = int(_utc_seconds(self.now()))
        latest["published_utc"] = written
        cutoff = latest["clock"]["as_of_bar_close_time"]
        for marker in reversed(state["markers"]):
            if marker["market_cutoff"] != cutoff:
                break
            if not only_current or marker["delivery"] == "current":
                marker.update(delivery=delivery, written_utc=written)
        self._save(state)
        atomic_write_json(self.feed.chart_path, self._chart(state))
