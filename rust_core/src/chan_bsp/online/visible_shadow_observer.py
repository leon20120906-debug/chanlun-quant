"""Isolated L1 shadow ledger. The original predictor remains unchanged.

No execution/delivery calls. The divergence core uses its existing durable
outbox; third-class timing is independent of A/C area. All accepted/lost
qualifications are retained even when the evidence adapter stops supplying ID.
"""

from copy import deepcopy
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
from .journal import atomic_write_state
from .predictive_window import PredictiveWindowObserver
from .predictive_window_evidence import _bar_close_text, _canonical_digest, _time, _same_price
from .predictive_observation_view import (
    RULES_REVISION,
    _FIRST_VISIBLE_MOMENTUM_SCHEMA,
)

TIMING_REVISION = "LOCAL_TIMING_REVISION_SHADOW_NOTICE"


def _timing_chain(event, center, boundary=None, origin_price=None):
    return {
        "center": center, "boundary": boundary, "origin_price": origin_price,
        "side": "sell" if event["bsp_code"] == "3S" else "buy",
        "opportunity_id": event["opportunity_id"], "original_notice_id": event["event_id"],
        "last_event_id": event["event_id"], "anchor": event["anchor"], "revision_no": 0,
        "broken_at": None, "retired": False,
    }


def _recover_timing_chains(state):
    """Carry existing v4 deliveries forward without issuing historical updates."""
    chains, by_opportunity = {}, {}
    for event in state["events"]:
        kind, oid = event["event_type"], event["opportunity_id"]
        if kind == "LOCAL_TIMING_SHADOW_NOTICE" and event.get("bsp_code") in ("3B", "3S"):
            key = event["notification_key"]
            side = "sell" if event["bsp_code"] == "3S" else "buy"
            centers = [center for center, origin in state.get("third_notice_origins", {}).items()
                       if _canonical_digest("notify", {"side": side, "origin": origin, "level": "L1"})
                       + "|LOCAL_TIMING" == key]
            detail = state["active"].get(oid, {}).get("decision_evidence") or {}
            origin = detail.get("return_origin")
            chains[key] = by_opportunity[oid] = _timing_chain(
                event, centers[0] if len(centers) == 1 else None,
                detail.get("return_boundary"), origin[1] if origin else None,
            )
        elif oid in by_opportunity:
            chain = by_opportunity[oid]
            if kind == "ANCHOR_BROKEN" and event["anchor"] == chain["anchor"]:
                chain["broken_at"] = event["market_cutoff"]
            elif kind in ("RETURN_BOUNDARY_INVALIDATED", "RETURN_ORIGIN_INVALIDATED"):
                chain["retired"] = True
    return chains


def _track_timing_bar(chain, bar, cutoff):
    """Use actual closed wicks even when this frame has no return observation."""
    if chain["retired"]:
        return
    sell = chain["side"] == "sell"
    high, low = float(bar["high"]), float(bar["low"])
    boundary, origin = chain["boundary"], chain["origin_price"]
    if boundary is not None and (high >= boundary if sell else low <= boundary):
        chain["retired"] = True
    if origin is not None and (low < origin if sell else high > origin):
        chain["retired"] = True
    price = float(chain["anchor"][1])
    if chain["broken_at"] is None and (high > price if sell else low < price):
        chain["broken_at"] = cutoff


def _can_replace_timing(chain, observation, bar):
    if chain["retired"] or chain["broken_at"] is None:
        return False
    if (observation.get("source_extraction") or {}).get("timing_endpoint_intact") is not True:
        return False
    previous_time, previous_price = chain["anchor"]
    price = float(observation["current_extreme_price"])
    if _time(observation["current_extreme_time"]) <= _time(previous_time):
        return False
    if chain["side"] == "sell":
        return price > previous_price and float(bar["high"]) <= price
    return price < previous_price and float(bar["low"]) >= price


def _verified_first_momentum_seed(observation):
    """Validate the adapter-only receipt and derive the core's prior state."""
    receipt = observation.get("_first_visible_momentum_evidence")
    if receipt is None:
        return None
    if (
        not isinstance(receipt, dict)
        or receipt.get("schema_version") != _FIRST_VISIBLE_MOMENTUM_SCHEMA
        or observation.get("bsp_code") not in ("1B", "1S")
        or receipt.get("bsp_code") != observation.get("bsp_code")
        or receipt.get("opportunity_id") != observation.get("opportunity_id")
        or receipt.get("side") != observation.get("side")
        or receipt.get("source_revision") != observation.get("source_revision")
        or receipt.get("macd_revision") != observation.get("macd_revision")
        or receipt.get("macd_periods") != observation.get("macd_periods")
        or receipt.get("area_unit") != observation.get("area_unit")
        or receipt.get("period_seconds") != observation.get("period_seconds")
        or receipt.get("c_start_exclusive")
        != observation.get("c_area_start_exclusive")
        or receipt.get("current_open_time")
        != observation.get("closed_bar_open_time")
        or receipt.get("historical_event_allowed") is not False
        or receipt.get("prepared_anchor_allowed") is not False
    ):
        raise ValueError("first_visible_momentum_evidence_binding_invalid")
    rows = receipt.get("phase_rows")
    if not isinstance(rows, list) or len(rows) < 2:
        raise ValueError("first_visible_momentum_rows_invalid")
    try:
        c_start_position = int(receipt["c_start_position"])
        current_position = int(receipt["current_position"])
        phase_start_position = int(receipt["phase_start_position"])
        complete_c_row_count = int(receipt["complete_c_row_count"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("first_visible_momentum_positions_invalid") from exc
    if (
        any(
            type(receipt.get(field)) is bool
            for field in (
                "c_start_position",
                "current_position",
                "phase_start_position",
                "complete_c_row_count",
            )
        )
        or complete_c_row_count != current_position - c_start_position
        or complete_c_row_count != observation.get("c_area_owned_bar_count")
        or not c_start_position < phase_start_position < current_position
        or len(rows) != current_position - phase_start_position + 1
    ):
        raise ValueError("first_visible_momentum_positions_invalid")
    normalized = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {
            "time",
            "directional_histogram",
        }:
            raise ValueError("first_visible_momentum_row_invalid")
        try:
            value = float(row["directional_histogram"])
        except (TypeError, ValueError) as exc:
            raise ValueError("first_visible_momentum_value_invalid") from exc
        if not math.isfinite(value):
            raise ValueError("first_visible_momentum_value_invalid")
        normalized.append({"time": str(row["time"]), "directional": value})
    phase_receipt = [
        {
            "time": row["time"],
            "directional_histogram": row["directional"],
        }
        for row in normalized
    ]
    if receipt.get("phase_digest") != _canonical_digest(
        "first-visible-momentum-phase", phase_receipt
    ):
        raise ValueError("first_visible_momentum_digest_invalid")
    period = timedelta(seconds=int(observation["period_seconds"]))
    if any(
        _time(right["time"]) - _time(left["time"]) != period
        for left, right in zip(normalized, normalized[1:])
    ):
        raise ValueError("first_visible_momentum_rows_not_contiguous")
    current_directional = observation["histogram"] * (
        1 if observation["side"] == "sell" else -1
    )
    if (
        normalized[-1]["time"] != observation["closed_bar_open_time"]
        or not _same_price(normalized[-1]["directional"], current_directional)
    ):
        raise ValueError("first_visible_momentum_current_bar_mismatch")
    previous = None
    previous_delta = None
    count = 0
    for row in normalized[:-1]:
        directional = row["directional"]
        delta = (
            None
            if previous is None or previous <= 0 or directional <= 0
            else directional - previous
        )
        count = count + 1 if delta is not None and delta < 0 else 0
        previous, previous_delta = directional, delta
    if previous is None or previous <= 0:
        raise ValueError("first_visible_momentum_previous_wave_invalid")
    return {
        "opportunity_id": observation["opportunity_id"],
        "current_open_time": observation["closed_bar_open_time"],
        "current_directional_histogram": current_directional,
        "previous_directional_histogram": previous,
        "previous_histogram_delta": previous_delta,
        "contraction_count": count,
        "historical_event_allowed": False,
        "prepared_anchor_allowed": False,
    }


def _momentum(obs, previous, contractions):
    # Same causal phase logic as the frozen predictive core, without an A/C
    # ratio (3B/3S are not divergence categories).
    now = obs["histogram"] * (1 if obs["side"] == "sell" else -1)
    anchor = [obs["current_extreme_time"], obs["current_extreme_price"]]
    p = previous or {}
    continuous = bool(
        p
        and obs["closed_bar_seq"] == p["seq"] + 1
        and _time(obs["closed_bar_open_time"]) - _time(p["open_time"])
        == timedelta(seconds=obs["period_seconds"])
    )
    old = p.get("directional") if continuous else None
    old_delta = p.get("delta") if continuous else None
    delta = now - old if old is not None and old > 0 and now > 0 else None
    count = 0
    prepared = p.get("prepared_anchor") if continuous else None
    closed = p.get("closed_anchor") if continuous else None
    if now > 0:
        if old is None or old <= 0:
            prepared = closed = None
        if delta is not None and delta < 0:
            phase = "CONTRACTING"
            count = int(p.get("count", 0)) + 1
        elif delta is not None and delta > 0 and old_delta is not None and 0 < delta < old_delta:
            phase = "SLOWING"
        else:
            phase = "EXTENDING"
    else:
        phase = "CLOSED"
        if old is not None and old > 0:
            closed = prepared
    base = obs["structure_ok"] and obs["price_position_ok"]
    forecast = bool(base and phase in ("SLOWING", "CONTRACTING"))
    if forecast:
        prepared = anchor
    closed_ready = bool(base and phase == "CLOSED" and closed == anchor)
    ready = bool(base and ((phase == "CONTRACTING" and count >= contractions) or closed_ready))
    f = obs["fractal"]
    fractal = bool(
        obs["fractal_valid"]
        and f.get("valid") is True
        and f.get("extreme_time") == anchor[0]
        and _same_price(f.get("extreme_price"), anchor[1])
        and f.get("confirmed_at")
        and _time(anchor[0]) <= _time(f["confirmed_at"]) <= _time(obs["closed_bar_close_time"])
    )
    return {
        "opportunity_id": obs["opportunity_id"],
        "phase": phase,
        "contraction_count": count,
        "forecast_ready": bool(forecast or closed_ready),
        "local_timing_ready": bool(ready and fractal),
        "endpoint_fractal_valid": fractal,
        "projected_area_ratio": None,
        "execution_allowed": False,
        "blockers": ([] if obs["structure_ok"] else ["return_broke_departure_origin"])
        + ([] if obs["price_position_ok"] else ["return_touched_or_crossed_fixed_boundary"])
        + ([] if ready else ["momentum_timing_not_ready"])
        + ([] if fractal else ["endpoint_fractal_missing_or_stale"]),
        "state": "LOCAL_TIMING_READY"
        if ready and fractal
        else "WAIT_ENDPOINT"
        if ready
        else "FORECAST"
        if forecast
        else "WATCH",
    }, {
        "seq": obs["closed_bar_seq"],
        "open_time": obs["closed_bar_open_time"],
        "directional": now,
        "delta": delta,
        "count": count,
        "prepared_anchor": prepared,
        "closed_anchor": closed,
    }


def _decision_evidence(observation, result, contractions):
    """Expose the actual forecast and timing inputs without granting either stage."""
    ratio = result["projected_area_ratio"]
    first_visible = observation.get("_first_visible_momentum_evidence") or {}
    return {
        "checked_by": (
            "visible_shadow_observer._momentum"
            if ratio is None else "predictive_window_observer.PredictiveWindowObserver._process"
        ),
        "structure_ok": observation["structure_ok"],
        "price_position_ok": observation["price_position_ok"],
        "price_position_reasons": list(observation.get("price_position_blockers") or []),
        "a_area": observation.get("a_directional_area"),
        "c_area_to_close": observation.get("c_visible_directional_area"),
        "twice_c_over_a": ratio,
        "area_passed": None if ratio is None else ratio < 1.0,
        "return_boundary": observation.get("boundary"),
        "return_origin": (observation.get("identity") or {}).get("return_origin"),
        "return_low": observation.get("return_low"),
        "return_high": observation.get("return_high"),
        "directional_histogram": observation["histogram"] * (1 if observation["side"] == "sell" else -1),
        "phase": result["phase"],
        "contractions": result["contraction_count"],
        "required_contractions": contractions,
        "endpoint_time": observation["current_extreme_time"],
        "endpoint_price": observation["current_extreme_price"],
        "matching_endpoint_fractal": result["endpoint_fractal_valid"],
        "fractal_confirmed_at": (
            observation.get("fractal_confirmed_at") or (observation.get("fractal") or {}).get("confirmed_at")
        ),
        "forecast_ready": result["forecast_ready"],
        "local_timing_ready": result["local_timing_ready"],
        "first_visible_momentum_seed_applied": bool(
            result.get("first_visible_momentum_seed_applied")
        ),
        "first_visible_momentum": (
            {
                "schema_version": first_visible["schema_version"],
                "complete_c_row_count": first_visible["complete_c_row_count"],
                "c_start_position": first_visible["c_start_position"],
                "current_position": first_visible["current_position"],
                "phase_start_position": first_visible["phase_start_position"],
                "phase_digest": first_visible["phase_digest"],
                "phase_rows": deepcopy(first_visible["phase_rows"]),
                "historical_event_allowed": False,
                "prepared_anchor_allowed": False,
            }
            if result.get("first_visible_momentum_seed_applied")
            else None
        ),
    }


class VisibleShadowObserver:
    def __init__(self, directory, *, symbol, base_level, contraction_bars):
        self.directory = Path(directory)
        self.path = self.directory / "ledger.json"
        self.contractions = contraction_bars
        if contraction_bars < 1:
            raise ValueError("contraction_bars_invalid")
        self.core = PredictiveWindowObserver(
            self.directory / "divergence_core.json",
            symbol=symbol,
            base_level=base_level,
            mode="shadow",
            contraction_bars=contraction_bars,
        )
        config = {
            "symbol": symbol,
            "base_level": base_level,
            "contraction_bars": contraction_bars,
            "revision": RULES_REVISION,
        }
        self.state = (
            json.loads(self.path.read_text(encoding="utf-8"))
            if self.path.exists()
            else {
                "config": config,
                "last_clock": None,
                "last_digest": None,
                "last_result": None,
                "active": {},
                "history": {},
                "third_phase": {},
                "notification_locks": [],
                "events": [],
            }
        )
        if self.state["config"] != config:
            raise ValueError("visible_shadow_ledger_config_mismatch_use_new_directory")

    def observe(self, evidence, clock, bar):
        # Independent lane uses the same current snapshot/revision, but a
        # different rules ID and state directory. Never update the old ledger.
        clock = {**clock, "rules_revision": clock["rules_revision"] + "/" + RULES_REVISION}
        cutoff = clock["as_of_bar_close_time"]
        seq = clock["as_of_bar_seq"]
        if _time(_bar_close_text(bar, self.state["config"]["base_level"])) != _time(cutoff):
            raise ValueError("visible_shadow_closed_bar_clock_mismatch")
        if not float(bar["low"]) <= float(bar["close"]) <= float(bar["high"]):
            raise ValueError("invalid_closed_bar")
        # Receipt time belongs to the replay process. An identical market
        # prefix can be received at a different wall-clock time after restart.
        causal_evidence = dict(evidence)
        causal_evidence["observations"] = [
            {k: v for k, v in row.items() if k != "received_at"} for row in evidence["observations"]
        ]
        digest = _canonical_digest("frame", {"evidence": causal_evidence, "clock": clock, "bar": bar})
        oldclock = self.state["last_clock"]
        core_state = self.core.snapshot()
        core_clock = core_state.get("last_clock")
        if core_clock and core_clock != oldclock and core_clock != clock:
            raise ValueError("visible_shadow_replay_uncommitted_frame_first")
        if oldclock and (
            seq <= oldclock["as_of_bar_seq"] or _time(cutoff) <= _time(oldclock["as_of_bar_close_time"])
        ):
            # A pre-revision v4 ledger lacks the additive physical-wick proof.
            # On that last frame, compare its old representation for retry only.
            if clock == oldclock and digest != self.state["last_digest"] and "third_timing_notices" not in self.state:
                previous_evidence = deepcopy(causal_evidence)
                for record in previous_evidence.get("evaluations", []) + previous_evidence["third_observations"]:
                    if isinstance(record.get("source_extraction"), dict):
                        record["source_extraction"].pop("timing_endpoint_intact", None)
                digest = _canonical_digest("frame", {"evidence": previous_evidence, "clock": clock, "bar": bar})
            if clock == oldclock and digest == self.state["last_digest"]:
                if core_state["outbox"]:
                    self.core.acknowledge([e["event_id"] for e in core_state["outbox"]])
                return {**deepcopy(self.state["last_result"]), "duplicate": True, "new_events": []}
            raise ValueError("visible_shadow_stale_or_revised_prefix")
        if (
            evidence["as_of_close_time"] != cutoff
            or evidence["source_revision"] != clock["snapshot_revision"]
        ):
            raise ValueError("visible_shadow_evidence_clock_mismatch")
        snapshot = deepcopy(self.state)
        if "third_timing_notices" not in snapshot:
            snapshot["third_timing_notices"] = _recover_timing_chains(snapshot)
        timing_notices = snapshot["third_timing_notices"]
        for chain in timing_notices.values():
            _track_timing_bar(chain, bar, cutoff)
        events = []
        all_obs = evidence["observations"] + evidence["third_observations"]
        observations = {r["opportunity_id"]: r for r in all_obs}
        if len(observations) != len(all_obs):
            raise ValueError("duplicate_visible_opportunity")
        third_results = {}
        phases = {}
        for o in evidence["third_observations"]:
            if (
                o["closed_bar_close_time"] != cutoff
                or o["source_revision"] != clock["snapshot_revision"]
                or o["closed_bar_seq"] != seq
            ):
                raise ValueError("third_clock_mismatch")
            if (
                _time(o["closed_bar_open_time"]) != _time(bar["time"])
                or _time(cutoff) - _time(bar["time"]) != timedelta(seconds=o["period_seconds"])
                or not _same_price(o["close"], bar["close"])
            ):
                raise ValueError("third_closed_bar_binding_mismatch")
            if _time(o["current_extreme_time"]) > _time(o["closed_bar_open_time"]):
                raise ValueError("third_future_anchor")
            rr, phase = _momentum(o, snapshot["third_phase"].get(o["opportunity_id"]), self.contractions)
            third_results[o["opportunity_id"]] = rr
            phases[o["opportunity_id"]] = phase
        core_observations = []
        first_phase_seeds = {}
        for observation in evidence["observations"]:
            seed = _verified_first_momentum_seed(observation)
            clean = {
                key: value
                for key, value in observation.items()
                if key != "_first_visible_momentum_evidence"
            }
            core_observations.append(clean)
            history = snapshot["history"].get(observation["opportunity_id"]) or {}
            if seed is not None and history.get("seen") is not True:
                first_phase_seeds[observation["opportunity_id"]] = seed
        result = (
            self.core._observe_frame_with_causal_seeds(
                observations=core_observations,
                clock=clock,
                first_phase_seeds=first_phase_seeds,
            )
            if first_phase_seeds
            else self.core.observe_frame(observations=core_observations, clock=clock)
        )
        if result.get("stale"):
            raise ValueError("visible_shadow_core_ahead_of_ledger")
        results = {r["opportunity_id"]: r for r in result["results"]}
        results.update(third_results)

        def emit(kind, oid, **extra):
            e = {
                "event_type": kind,
                "opportunity_id": oid,
                "market_cutoff": cutoff,
                "source_revision": clock["snapshot_revision"],
                "execution_allowed": False,
                "mode": "shadow",
                "close": float(bar["close"]),
                **extra,
            }
            e["event_id"] = _canonical_digest("vsh", e)
            events.append(e)
            return e

        new_active = {}
        for oid, rr in results.items():
            o = observations[oid]
            history = snapshot["history"].setdefault(
                oid, {"seen": False, "forecast_ready": False, "local_timing_ready": False}
            )
            prior = snapshot["active"].get(oid)
            anchor = [o["current_extreme_time"], o["current_extreme_price"]]
            code = o["bsp_code"]
            notify_origin = o.get("c_origin_fingerprint")
            if not notify_origin:
                opened, price = o["identity"]["return_origin"]
                notify_origin = _canonical_digest("returnorigin", {
                    "origin": [_time(opened).isoformat(), float(price)], "side": o["side"],
                })
            # Same semantic C/return start retains one action lock even if the
            # current selected center/comparison is replaced. New genuine origin
            # and side can create a new opportunity.
            notify_key = _canonical_digest(
                "notify", {"side": o["side"], "origin": notify_origin, "level": "L1"}
            )
            identity = o.get("identity") or {}
            fixed_center = None
            timing_key = notify_key + "|LOCAL_TIMING"
            timing_chain = None
            if code in ("3B", "3S") and identity.get("core"):
                fixed_center = _canonical_digest("fixed-third-center", {
                    "core": [[_time(t1).isoformat(), _time(t2).isoformat(), float(p1), float(p2)]
                             for t1, t2, p1, p2 in identity["core"]],
                    "zd": float(identity["zd"]), "zg": float(identity["zg"]),
                })
                # The first evidenced return belongs to this fixed center even
                # if it touches the boundary or never develops weak momentum.
                first_return = snapshot.setdefault("third_notice_origins", {}).setdefault(
                    fixed_center, notify_origin
                )
                if first_return != notify_origin:
                    reason = "fixed_center_first_return_already_observed"
                    rr.update(forecast_ready=False, local_timing_ready=False,
                              state="BLOCKED", notice_suppression=reason)
                    rr["blockers"].append(reason)
                else:
                    timing_chain = timing_notices.get(timing_key)
                    if timing_chain is not None:
                        # Bind a legacy record with ambiguous center metadata
                        # only on the exact opportunity that actually notified.
                        if timing_chain["center"] is None and timing_chain["opportunity_id"] == oid:
                            timing_chain["center"] = fixed_center
                        if timing_chain["center"] != fixed_center:
                            timing_chain = None
                        else:
                            timing_chain["boundary"] = float(o["boundary"])
                            timing_chain["origin_price"] = float(identity["return_origin"][1])
                            if not o["structure_ok"] or not o["price_position_ok"]:
                                timing_chain["retired"] = True
            if not history["seen"]:
                emit("SOURCE_FIRST_SEEN", oid, bsp_code=code, anchor=anchor)
            elif not prior:
                emit("SOURCE_RETURNED", oid, bsp_code=code, anchor=anchor)
            if prior and prior["anchor"] != anchor:
                emit("ANCHOR_REVISED", oid, old_anchor=prior["anchor"], anchor=anchor)
            # Keep every observed pivot, including pivots replaced on this bar.
            pivots = history.setdefault("anchor_history", [])
            if not any(p["anchor"] == anchor for p in pivots):
                pivots.append({"anchor": anchor, "first_seen_at": cutoff, "broken": False})
            for field, label in [("forecast_ready", "FORECAST"), ("local_timing_ready", "LOCAL_TIMING")]:
                was = bool(prior and prior[field])
                now = bool(rr[field])
                if was and not now:
                    emit(label + "_QUALIFICATION_LOST", oid, bsp_code=code, blockers=rr["blockers"])
                elif now and not was:
                    emit(
                        label + ("_QUALIFICATION_RESTORED" if history[field] else "_QUALIFICATION_ACQUIRED"),
                        oid,
                        bsp_code=code,
                        anchor=anchor,
                    )
                if now:
                    key = notify_key + "|" + label
                    if key not in snapshot["notification_locks"]:
                        snapshot["notification_locks"].append(key)
                        notice = emit(
                            label + "_SHADOW_NOTICE",
                            oid,
                            bsp_code=code,
                            anchor=anchor,
                            area_ratio=rr.get("projected_area_ratio"),
                            notification_key=key,
                            formal_bsp=False,
                        )
                        if label == "LOCAL_TIMING" and fixed_center is not None:
                            timing_notices[key] = _timing_chain(
                                notice, fixed_center, float(o["boundary"]), float(identity["return_origin"][1]),
                            )
                    elif label == "LOCAL_TIMING" and timing_chain is not None and _can_replace_timing(timing_chain, o, bar):
                        number = timing_chain["revision_no"] + 1
                        revision_key = _canonical_digest("timingrevision", {
                            "original": timing_chain["original_notice_id"],
                            "anchor": [_time(anchor[0]).isoformat(), float(anchor[1])],
                        })
                        revision = emit(
                            TIMING_REVISION, timing_chain["opportunity_id"], bsp_code=code,
                            current_opportunity_id=oid, anchor=anchor, previous_anchor=timing_chain["anchor"],
                            previous_anchor_broken_at=timing_chain["broken_at"], revision_no=number,
                            original_notice_id=timing_chain["original_notice_id"],
                            replaces_event_id=timing_chain["last_event_id"], original_notification_key=key,
                            notification_key=revision_key, formal_bsp=False,
                        )
                        timing_chain.update(anchor=anchor, last_event_id=revision["event_id"],
                                            revision_no=number, broken_at=None)
                history[field] = history[field] or now
            if prior and prior["phase"] in ("SLOWING", "CONTRACTING") and rr["phase"] == "EXTENDING":
                emit("MOMENTUM_REACCELERATED", oid, bsp_code=code)
            if prior and prior.get("endpoint_fractal_valid") and not rr.get("endpoint_fractal_valid"):
                emit("ENDPOINT_FRACTAL_INVALIDATED", oid, bsp_code=code, old_anchor=prior["anchor"])
            if (
                prior
                and prior.get("projected_area_ratio") is not None
                and rr.get("projected_area_ratio") is not None
                and prior["projected_area_ratio"] < 1 <= rr["projected_area_ratio"]
            ):
                emit("AREA_PROJECTION_NO_LONGER_SUPPORTED", oid, bsp_code=code)
            if (
                prior
                and "return_touched_or_crossed_fixed_boundary" not in prior["blockers"]
                and "return_touched_or_crossed_fixed_boundary" in rr["blockers"]
            ):
                emit("RETURN_BOUNDARY_INVALIDATED", oid, bsp_code=code, boundary=o.get("boundary"))
            if prior and "return_broke_departure_origin" not in prior["blockers"] and "return_broke_departure_origin" in rr["blockers"]:
                emit("RETURN_ORIGIN_INVALIDATED", oid, bsp_code=code, origin=o["identity"]["return_origin"])
            history.update(
                seen=True,
                anchor=anchor,
                side=o["side"],
                bsp_code=code,
                anchor_broken=False
                if history.get("anchor") != anchor
                else history.get("anchor_broken", False),
            )
            new_active[oid] = {
                **rr,
                "anchor": anchor,
                "side": o["side"],
                "bsp_code": code,
                "decision_evidence": _decision_evidence(o, rr, self.contractions),
            }
        for oid, prior in snapshot["active"].items():
            if oid not in new_active:
                emit(
                    "SOURCE_DISAPPEARED",
                    oid,
                    bsp_code=prior["bsp_code"],
                    reason="not_supplied_by_current_adapter",
                )
                for field, label in [("forecast_ready", "FORECAST"), ("local_timing_ready", "LOCAL_TIMING")]:
                    if prior[field]:
                        emit(
                            label + "_QUALIFICATION_LOST",
                            oid,
                            bsp_code=prior["bsp_code"],
                            reason="source_disappeared",
                        )
        # Track a notified pivot even after the opportunity disappears. Not a
        # trade stop; just evidence that its former extreme was broken.
        for oid, h in snapshot["history"].items():
            for pivot in h.get("anchor_history", []):
                if pivot["broken"]:
                    continue
                price = pivot["anchor"][1]
                broken = float(bar["high"]) > price if h["side"] == "sell" else float(bar["low"]) < price
                if broken:
                    pivot.update(broken=True, broken_at=cutoff)
                    emit("ANCHOR_BROKEN", oid, bsp_code=h["bsp_code"], anchor=pivot["anchor"])
        output = {
            "results": list(new_active.values()),
            "new_events": events,
            "mode": "shadow",
            "execution_allowed": False,
            "formal_bsp": False,
        }
        snapshot.update(
            last_clock=clock, last_digest=digest, last_result=output, active=new_active, third_phase=phases
        )
        snapshot["events"].extend(events)
        atomic_write_state(self.path, snapshot)
        self.state = snapshot
        # A crash before this ack can be retried: observer's immutable outbox
        # remains; only the ledger's once-only notices are user-visible.
        if result.get("pending_events"):
            self.core.acknowledge([e["event_id"] for e in result["pending_events"]])
        return output
