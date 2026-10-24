"""Causal, revocable observations for the end of a forming L0 down segment.

The observer consumes the already-built authoritative V33 report and the Rust
payload used to build it. A V33 child model consumes all pens of that bound
parent; it never partitions external L0 segments again or emits a formal BSP.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from chan_bsp import macd as macd_rules
from chan_bsp.macd import strict_segment_macd_divergence
from chan_recursive_engine.signals import macd_divergence as macd_metrics
from chan_recursive_engine.a_share.kline_cache import parse_datetime
from chan_recursive_engine.signals.macd_divergence import build_segment_macd_metrics_by_idx
from .stroke_profile import analyze_whole_stroke_profile


SCHEMA = "a_share_l0_end_observer_state_v2"
PUBLIC_SCHEMA = "a_share_l0_end_observer_v2"
MAX_TRANSITIONS = 64
MAX_TERMINAL_RECORDS = 64
MAX_AGE_BARS = 48
ACTIVE_STAGES = ("END_CANDIDATE", "BOTTOM_FRACTAL", "BREAKOUT", "RETEST_HOLDS")


def observer_revision() -> str:
    digest = hashlib.sha256()
    for source in (__file__, macd_rules.__file__, macd_metrics.__file__):
        digest.update(Path(source).read_bytes())
    for name in ("native_end.py", "stroke_profile.py", "l0_watch.py", "internal_divergence.py", "internal_prediction.py"):
        digest.update(Path(__file__).with_name(name).read_bytes())
    return "sha256:" + digest.hexdigest()


def _identity(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _time(row: Mapping[str, Any]) -> str:
    return str(row.get("closed_at") or row["time"])


def _direction(row: Mapping[str, Any]) -> str:
    return str(row.get("direction") or row.get("dir") or "").lower()


def _same_price(left: Any, right: Any) -> bool:
    try:
        return math.isfinite(float(left)) and math.isfinite(float(right)) and math.isclose(
            float(left), float(right), rel_tol=0, abs_tol=1e-8)
    except (TypeError, ValueError):
        return False


def _same_geometry(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return (_direction(left) == _direction(right)
            and all(parse_datetime(left.get(key)) == parse_datetime(right.get(key)) is not None
                    for key in ("t1", "t2"))
            and all(_same_price(left.get(key), right.get(key)) for key in ("p1", "p2")))


def _prefix_proof(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    values = [[_time(row), *(row.get(key) for key in ("open", "high", "low", "close", "volume"))]
              for row in rows]
    return {"first_time": values[0][0], "last_time": values[-1][0], "bar_count": len(values),
            "digest": _identity(values)}


def _previous_is_usable(previous: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], *,
                        symbol: str, base_level: str, strategy_revision: str,
                        replay: bool, cutoff: str) -> tuple[bool, bool, str | None]:
    if not previous:
        return False, False, None
    if previous.get("schema_version") != SCHEMA:
        return False, False, "schema_mismatch"
    if previous.get("symbol") != symbol or previous.get("base_level") != base_level:
        return False, False, "instrument_identity_changed"
    if previous.get("strategy_revision") != strategy_revision:
        return False, False, "strategy_revision_changed"
    if previous.get("replay") is not replay:
        return False, False, "replay_mode_changed"
    if str(previous.get("last_market_time") or "") > cutoff:
        return False, False, "market_time_not_monotonic"
    proof = previous.get("prefix_proof") or {}
    # Stored native/fractal indices are relative to row zero. Prepending or
    # trimming history requires a fresh observation epoch, even if an old
    # time interval still has identical OHLCV values somewhere in the input.
    count = proof.get("bar_count")
    retained = rows[:count] if isinstance(count, int) and 0 < count <= len(rows) else []
    prefix_matches = bool(retained) and _prefix_proof(retained) == proof
    if not prefix_matches:
        return False, False, "source_prefix_mismatch"
    return True, True, None


def _healthy_forming_down_unit(bundle: Mapping[str, Any]) -> tuple[dict[str, Any], dict[int, dict[str, Any]]] | None:
    report = next((row.get("payload") or {} for row in (bundle.get("analysis_report") or {}).get("levels") or []
                   if row.get("level") == "L0"), {})
    atoms = {int(row["idx"]): dict(row) for row in report.get("segments") or []}
    units = report.get("final_units") or []
    if not units or not atoms:
        return None
    unit = dict(units[-1])
    if (unit.get("completion_state") != "forming"
            or unit.get("unit_type") != "boundary_pending" or unit.get("is_sure") is not False
            or unit.get("boundary_pending_side", "suffix") not in {"suffix", "both"}
            or unit.get("forming_kind") in {"blocked_suffix", "residual"}
            or unit.get("hard_structure_violations") or unit.get("historical_prefix_excluded")
            or unit.get("forming_role_frontier_witness") or unit.get("forming_unabsorbable_ddgg_witness")
            or unit.get("reverse_origin_witness")
            or unit.get("unresolved_reason", "rightmost_walk_still_forming") != "rightmost_walk_still_forming"):
        return None
    indices = [int(value) for value in unit.get("segment_indices") or []]
    if not indices or any(value not in atoms for value in indices):
        return None
    for left, right in zip((atoms[value] for value in indices), (atoms[value] for value in indices[1:])):
        if (parse_datetime(left.get("t2")) != parse_datetime(right.get("t1"))
                or not _same_price(left.get("p2"), right.get("p1"))
                or _direction(left) == _direction(right)):
            return None
    return unit, atoms


def _validate_stroke(stroke: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> bool:
    try:
        begin, end = int(stroke["begin_bar_idx"]), int(stroke["end_bar_idx"])
        direction = _direction(stroke)
        if direction not in {"up", "down"} or not 0 <= begin < end < len(rows):
            return False
        if (parse_datetime(stroke.get("t1")) != parse_datetime(rows[begin].get("time"))
                or parse_datetime(stroke.get("t2")) != parse_datetime(rows[end].get("time"))):
            return False
        return (_same_price(stroke.get("p1"), rows[begin]["high" if direction == "down" else "low"])
                and _same_price(stroke.get("p2"), rows[end]["low" if direction == "down" else "high"]))
    except (KeyError, TypeError, ValueError, IndexError):
        return False


def _candidate(*, bundle: Mapping[str, Any], rust_payload: Mapping[str, Any],
               rows: Sequence[Mapping[str, Any]], symbol: str, base_level: str,
               known_ids: set[str]) -> dict[str, Any] | None:
    healthy = _healthy_forming_down_unit(bundle)
    terminal = rust_payload.get("terminal_source") or {}
    raw_segments = rust_payload.get("segments") or []
    native_segments = terminal.get("segments") or []
    strokes = terminal.get("strokes") or []
    if (str(base_level).upper() != "5M" or not healthy or not rows
            or not raw_segments or not native_segments or not strokes):
        return None
    unit, atoms = healthy
    if parse_datetime(terminal.get("as_of_bar_time")) != parse_datetime(rows[-1].get("time")):
        return None

    # The current down segment can be the final native segment or the segment
    # immediately before a newly-forming up segment.  Looking further left
    # would turn this observer into a second movement selector.
    tail = list(native_segments[-2:])
    native = next((row for row in reversed(tail) if _direction(row) == "down"), None)
    if native is None:
        return None
    if native is not native_segments[-1]:
        last = native_segments[-1]
        if (_direction(last) != "up" or native.get("end_bar_idx") != last.get("begin_bar_idx")
                or parse_datetime(native.get("t2")) != parse_datetime(last.get("t1"))
                or not _same_price(native.get("p2"), last.get("p1"))):
            return None

    matches = [(position, raw) for position, raw in enumerate(raw_segments, start=1)
               if _same_geometry(raw, native)
               and raw.get("begin_idx") == native.get("begin_bar_idx")
               and raw.get("end_idx") == native.get("end_bar_idx")]
    if len(matches) != 1:
        return None
    root, raw = matches[0]
    report_matches = [atom for atom in atoms.values()
                      if atom.get("source_root_l0_segment_indices") == [root]
                      and _same_geometry(atom, raw)
                      and atom.get("begin_idx") == raw.get("begin_idx")
                      and atom.get("end_idx") == raw.get("end_idx")]
    unit_indices = {int(value) for value in unit.get("segment_indices") or []}
    if len(report_matches) != 1 or int(report_matches[0]["idx"]) not in unit_indices:
        return None

    try:
        members = [int(value) for value in native.get("constituent_stroke_indices") or []]
        if len(members) < 3 or members != list(range(members[0], members[-1] + 1)):
            return None
        by_idx = {int(row["idx"]): row for row in strokes}
        if len(by_idx) != len(strokes) or any(value not in by_idx for value in members):
            return None
        chain = [by_idx[value] for value in members]
        if any(not _validate_stroke(row, rows) for row in chain):
            return None
        if any(row.get("is_sure") is not True or row.get("is_virtual") is not False for row in chain[:-1]):
            return None
        for left, right in zip(chain, chain[1:]):
            if (left.get("end_bar_idx") != right.get("begin_bar_idx")
                    or parse_datetime(left.get("t2")) != parse_datetime(right.get("t1"))
                    or not _same_price(left.get("p2"), right.get("p1"))
                    or _direction(left) == _direction(right)):
                return None
        if (chain[0].get("begin_bar_idx") != native.get("begin_bar_idx")
                or chain[-1].get("end_bar_idx") != native.get("end_bar_idx")
                or not _same_geometry({"direction": _direction(native), "t1": chain[0].get("t1"),
                                       "t2": chain[-1].get("t2"), "p1": chain[0].get("p1"),
                                       "p2": chain[-1].get("p2")}, native)):
            return None
        a, b, c = chain[-3:]
        if ([_direction(row) for row in (a, b, c)] != ["down", "up", "down"]
                or a.get("is_sure") is not True or a.get("is_virtual") is not False
                or b.get("is_sure") is not True or b.get("is_virtual") is not False):
            return None
        prior_down = [float(row["p2"]) for row in chain[:-1] if _direction(row) == "down"]
        if not prior_down or float(c["p2"]) >= min(prior_down):
            return None
        candidate_key = [symbol, base_level, root,
                         [native.get(key) for key in ("begin_bar_idx", "t1", "p1")],
                         [[row.get(key) for key in ("idx", "begin_bar_idx", "end_bar_idx", "t1", "t2", "p1", "p2")]
                          for row in (a, b, c)]]
        event_id = "l0_end_" + _identity(candidate_key).split(":", 1)[1]
        if ((native.get("is_sure") is not False or raw.get("is_sure") is not False)
                and event_id not in known_ids):
            return None
        metrics = build_segment_macd_metrics_by_idx(
            segments=[{**a, "idx": 1}, {**c, "idx": 2}], klines=rows)
        previous_metric, current_metric = metrics.get(1) or {}, metrics.get(2) or {}
        macd = strict_segment_macd_divergence(previous_metric, current_metric, direction="down")
        # Local a/c comparison is retained as a diagnostic only. It neither
        # selects a strict divergence nor determines segment completion.
        whole_profile = analyze_whole_stroke_profile(strokes=chain, rows=rows)
        return {
            "event_id": event_id, "symbol": symbol, "base_level": base_level, "target_level": "L0",
            "bsp_code": None, "bsp_label": "L0末段整段笔与价格观察", "side": "buy", "state": "WATCH",
            "observation_category": "WHOLE_SEGMENT_STROKE_ANALYSIS",
            "whole_segment_stroke_analysis": whole_profile,
            "stroke_exhaustion": {"status": "LOCAL_EXHAUSTION_OBSERVED" if macd.get("strict_macd_divergence") is True else "LOCAL_EXHAUSTION_NOT_OBSERVED",
                                  "basis": "last_three_pens_local_diagnostic_only", "macd": macd,
                                  "strict_internal_structure_verified": False, "segment_end_claimed": False},
            "native_origin": {k: native[k] for k in ("begin_bar_idx", "t1", "p1")},
            "stage": "END_CANDIDATE", "analysis_state": "FORMING_L0_END_OBSERVATION",
            "analysis_lane": "stock_l0_end_observer", "event_time": str(c["t2"]),
            "event_price": float(c["p2"]), "candidate_low": float(c["p2"]),
            "breakout_price": float(b["p2"]), "confirmation_time": None,
            "formal_bsp": False, "execution_claimed": False, "formal_completion": False,
            "recommendation_status": "watch_only", "is_prospective": True,
            "actionability": {"status": "WATCH_ONLY", "reason": "V33_completion_missing"},
            "critical_leg": {"canonical_root_l0_segment_index": root,
                             "native_segment_idx": int(native["idx"]),
                             "constituent_stroke_indices": members,
                             "abc_stroke_indices": [int(row["idx"]) for row in (a, b, c)],
                             "coordinate_lane": "authoritative_report_plus_rust_terminal_source"},
            "evidence": {"tentative_strength": macd.get("strict_macd_divergence") is True,
                         "semantic_scope": "terminal_native_l0_segment_only_not_authoritative_whole_completion",
                         "parent_unit_direction": unit.get("direction"), "native_direction": "down",
                         "semantic_mapping": "native_stroke_engineering_evidence_not_strict_lower_level_trend",
                         "strict_lower_level_trend_claimed": False,
                         "macd": macd, "macd_revision": previous_metric.get("macd_revision"),
                         "candidate_low_bar_idx": int(c["end_bar_idx"]),
                         "native_segment_is_sure": native.get("is_sure") is True,
                         "abc_stroke_evidence": [dict(row) for row in (a, b, c)]},
            "trigger": {"status": "END_CANDIDATE", "reason": "whole_native_segment_observation_not_strict_divergence"},
        }
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return None


def _bottom_fractal(candidate: Mapping[str, Any], rust_payload: Mapping[str, Any],
                    rows: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    terminal = rust_payload.get("terminal_source") or {}
    abc = (candidate.get("evidence") or {}).get("abc_stroke_evidence") or []
    if len(abc) != 3:
        return None
    c = abc[-1]
    matches = [row for row in terminal.get("fractals") or []
               if row.get("idx") == c.get("end_klc_idx") and row.get("type") == "bottom"
               and row.get("confirmed") is True]
    if len(matches) != 1:
        return None
    fractal = matches[0]
    try:
        formed_idx = int(fractal["formed_at_bar_idx"])
        right_idx = int((fractal.get("right") or {})["raw_end_bar_idx"])
        if (not int(c["end_bar_idx"]) < formed_idx < len(rows) or formed_idx != right_idx
                or not _same_price((fractal.get("middle") or {}).get("low"), c.get("p2"))):
            return None
        return {"bar_idx": formed_idx, "evidence_time": _time(rows[formed_idx]),
                "time_basis": "rust_right_raw_bar_idx_bound_to_input_close_label",
                "fractal_idx": fractal.get("idx")}
    except (KeyError, TypeError, ValueError, IndexError):
        return None


def _transition(old: Mapping[str, Any], event: Mapping[str, Any], *, kind: str | None,
                cutoff: str, observed_at: str, evidence_time: str | None = None,
                reason: str | None = None) -> dict[str, Any]:
    transitions = list(old.get("transitions") or [])
    count = int(old.get("transition_count", len(transitions)))
    if kind:
        transitions.append({"kind": kind, "market_time": cutoff, "observed_at": observed_at,
                            "evidence_time": evidence_time, "from_state": old.get("state"),
                            "from_stage": old.get("stage"), "to_state": event.get("state"),
                            "to_stage": event.get("stage"), "reason": reason})
        count += 1
    return {"transitions": transitions[-MAX_TRANSITIONS:], "transition_count": count,
            "transitions_truncated": count > MAX_TRANSITIONS}


def _advance(candidate: dict[str, Any], old: Mapping[str, Any], *, rust_payload: Mapping[str, Any],
             rows: Sequence[Mapping[str, Any]], cutoff: str, observed_at: str, replay: bool) -> dict[str, Any]:
    event = dict(candidate)
    candidate_end_idx = int((candidate.get("evidence") or {})["candidate_low_bar_idx"])
    event["event_age_bars"] = max(0, len(rows) - 1 - candidate_end_idx)
    event["max_age_bars"] = MAX_AGE_BARS
    seen = bool(old)
    event.update(first_seen_at=old.get("first_seen_at") if seen else observed_at,
                 first_seen_market_time=old.get("first_seen_market_time") if seen else cutoff,
                 first_seen_event_time=old.get("first_seen_event_time") if seen else candidate["event_time"],
                 first_seen_event_price=old.get("first_seen_event_price") if seen else candidate["event_price"],
                 observation_basis="processed_prefix_replay" if replay else "processed_current_prefix")
    stage = str(old.get("stage") or "END_CANDIDATE") if old.get("state") == "WATCH" else "END_CANDIDATE"
    stage_seen = dict(old.get("stage_first_seen") or {})
    stage_evidence = dict(old.get("stage_evidence") or {})
    transitions_old: Mapping[str, Any] = old
    if not seen:
        stage_seen["END_CANDIDATE"] = {"observed_at": observed_at, "market_time": cutoff}
        stage_evidence["END_CANDIDATE"] = {"evidence_time": candidate["event_time"],
                                            "price": candidate["event_price"]}
        event.update(stage=stage)
        event.update(_transition({}, event, kind="FIRST_SEEN", cutoff=cutoff, observed_at=observed_at,
                                 evidence_time=candidate["event_time"], reason="candidate_detected"))
        transitions_old = dict(event)

    fractal = _bottom_fractal(candidate, rust_payload, rows)
    breakout: dict[str, Any] | None = None
    retest: dict[str, Any] | None = None
    if fractal:
        if ACTIVE_STAGES.index(stage) < ACTIVE_STAGES.index("BOTTOM_FRACTAL"):
            stage = "BOTTOM_FRACTAL"
            event["stage"] = stage
            stage_seen[stage] = {"observed_at": observed_at, "market_time": cutoff}
            stage_evidence[stage] = fractal
            event.update(_transition(transitions_old, event, kind=stage, cutoff=cutoff, observed_at=observed_at,
                                     evidence_time=fractal["evidence_time"], reason="confirmed_bottom_fractal"))
            transitions_old = dict(event)
        start = int(fractal["bar_idx"]) + 1
        valid_end = min(len(rows), candidate_end_idx + MAX_AGE_BARS + 1)
        for idx in range(start, valid_end):
            if float(rows[idx]["close"]) > float(candidate["breakout_price"]):
                breakout = {"bar_idx": idx, "evidence_time": _time(rows[idx]),
                            "close": float(rows[idx]["close"]), "threshold": float(candidate["breakout_price"])}
                break
        if breakout and ACTIVE_STAGES.index(stage) < ACTIVE_STAGES.index("BREAKOUT"):
            stage = "BREAKOUT"
            event["stage"] = stage
            stage_seen[stage] = {"observed_at": observed_at, "market_time": cutoff}
            stage_evidence[stage] = breakout
            event.update(_transition(transitions_old, event, kind=stage, cutoff=cutoff, observed_at=observed_at,
                                     evidence_time=breakout["evidence_time"], reason="closed_close_above_frozen_H"))
            transitions_old = dict(event)
        if breakout:
            for idx in range(int(breakout["bar_idx"]) + 1, valid_end):
                row = rows[idx]
                if (float(row["low"]) <= float(candidate["breakout_price"])
                        and float(row["low"]) > float(candidate["candidate_low"])
                        and float(row["close"]) >= float(candidate["breakout_price"])):
                    retest = {"bar_idx": idx, "evidence_time": _time(row), "low": float(row["low"]),
                              "close": float(row["close"]), "threshold": float(candidate["breakout_price"])}
                    break
        if retest and ACTIVE_STAGES.index(stage) < ACTIVE_STAGES.index("RETEST_HOLDS"):
            stage = "RETEST_HOLDS"
            event["stage"] = stage
            stage_seen[stage] = {"observed_at": observed_at, "market_time": cutoff}
            stage_evidence[stage] = retest
            event.update(_transition(transitions_old, event, kind=stage, cutoff=cutoff, observed_at=observed_at,
                                     evidence_time=retest["evidence_time"], reason="retest_H_closed_without_new_low"))
    event.update(state="WATCH", stage=stage, stage_first_seen=stage_seen, stage_evidence=stage_evidence,
                 last_seen_market_time=cutoff,
                 trigger={"status": stage, "reason": "revocable_forming_L0_end_observation"})
    if seen and not event.get("transitions"):
        event.update(_transition(old, event, kind=None, cutoff=cutoff, observed_at=observed_at))
    event["event_revision"] = _identity({key: event.get(key) for key in
                                          ("event_id", "stage", "stage_evidence", "last_seen_market_time")})
    return event


def _end_record(old: Mapping[str, Any], *, state: str, cutoff: str, observed_at: str,
                evidence_time: str | None, reason: str) -> dict[str, Any]:
    record = dict(old)
    record.update(state=state, ended_at_market_time=cutoff, ended_observed_at=observed_at,
                  reason=reason, confirmation_time=None, formal_bsp=False,
                  execution_claimed=False, formal_completion=False,
                  recommendation_status="watch_only")
    record.update(_transition(old, record, kind=state, cutoff=cutoff, observed_at=observed_at,
                              evidence_time=evidence_time, reason=reason))
    record["event_revision"] = _identity({key: record.get(key) for key in
                                           ("event_id", "state", "ended_at_market_time", "reason")})
    return record


def _ending(old: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> tuple[str, str | None, str]:
    try:
        end_idx = int((old.get("evidence") or {})["candidate_low_bar_idx"])
        # The first terminal event wins. At age 49 the observation has already
        # expired; a later low must not change a batched scan's result into
        # INVALIDATED when closed-bar replay would retain EXPIRED.
        for row in rows[end_idx + 1:min(len(rows), end_idx + MAX_AGE_BARS + 1)]:
            if float(row["low"]) < float(old["candidate_low"]):
                return "INVALIDATED", _time(row), "new_low_below_frozen_candidate_E"
        age = len(rows) - 1 - end_idx
        if age > MAX_AGE_BARS:
            return "EXPIRED", _time(rows[end_idx + MAX_AGE_BARS + 1]), "candidate_age_exceeded_48_closed_bars"
    except (KeyError, TypeError, ValueError, IndexError):
        return "WITHDRAWN", None, "stored_candidate_source_invalid"
    return "WITHDRAWN", None, "authoritative_forming_source_changed_or_completed"


def _active_terminal_condition(old: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> tuple[str, str | None, str] | None:
    state, evidence_time, reason = _ending(old, rows)
    return None if state == "WITHDRAWN" and reason == "authoritative_forming_source_changed_or_completed" else (
        state, evidence_time, reason)


def _attach_native_end(event: dict[str, Any], old: Mapping[str, Any], *, bundle: Mapping[str, Any],
                       rust_payload: Mapping[str, Any], rows: Sequence[Mapping[str, Any]],
                       cutoff: str, observed_at: str) -> None:
    from .native_end import verify_native_segment_end
    proof = verify_native_segment_end(endpoint=event, bundle=bundle, rust_payload=rust_payload, rows=rows)
    proof["observed_at"] = observed_at
    previous = old.get("native_segment_end") or {}
    event["native_segment_end"] = proof
    if proof.get("confirmed") is True:
        proof["first_observed_confirmed_at"] = previous.get("first_observed_confirmed_at") or observed_at
        proof["first_observed_confirmed_market_time"] = previous.get("first_observed_confirmed_market_time") or cutoff
    elif previous.get("first_observed_confirmed_at"):
        proof["first_observed_confirmed_at"] = previous["first_observed_confirmed_at"]
        proof["first_observed_confirmed_market_time"] = previous.get("first_observed_confirmed_market_time")
    if bool(proof.get("confirmed")) != bool(previous.get("confirmed")):
        kind = "NATIVE_END_CONFIRMED" if proof["confirmed"] else "NATIVE_END_WITHDRAWN"
        event.update(_transition(dict(event), event, kind=kind, cutoff=cutoff, observed_at=observed_at,
                                 evidence_time=proof.get("knowledge_time"),
                                 reason="current_Rust_feature_sequence_evidence_changed"))


def _outer_trend_divergence_binding(
    event: Mapping[str, Any], *, bundle: Mapping[str, Any], rust_payload: Mapping[str, Any],
    outer_watch_bundle: Mapping[str, Any], cutoff: str,
) -> dict[str, Any]:
    """Bind one outer V33 down-trend divergence to this exact native C leg."""
    rejected: list[str] = []
    healthy = _healthy_forming_down_unit(bundle)
    if not healthy:
        return {"qualified": False, "reason": "current_authoritative_owner_unavailable",
                "rejection_reasons": ["current_authoritative_owner_unavailable"]}
    unit, atoms = healthy
    unit_indices = [int(value) for value in unit.get("segment_indices") or []]
    if unit.get("direction") != "down":
        return {"qualified": False, "reason": "current_authoritative_owner_not_down_trend",
                "rejection_reasons": ["current_authoritative_owner_not_down_trend"]}
    try:
        candidate_root = int((event.get("critical_leg") or {})["canonical_root_l0_segment_index"])
        native_idx = int((event.get("critical_leg") or {})["native_segment_idx"])
        native = next(row for row in (rust_payload.get("terminal_source") or {}).get("segments") or []
                      if int(row["idx"]) == native_idx)
    except (KeyError, TypeError, ValueError, StopIteration):
        return {"qualified": False, "reason": "current_native_binding_unavailable",
                "rejection_reasons": ["current_native_binding_unavailable"]}

    for outer in outer_watch_bundle.get("events") or []:
        prediction = outer.get("divergence_prediction") or {}
        owner = outer.get("owner_unit") or {}
        critical = outer.get("critical_leg") or {}
        entry = prediction.get("entry_leg") or {}
        exit_leg = prediction.get("exit_leg") or {}
        reasons: list[str] = []
        if (outer.get("state") != "WATCH"
                or outer.get("observation_category") != "STRUCTURE_DIVERGENCE_PREDICTION"
                or prediction.get("status") != "WATCH_ONLY"
                or prediction.get("qualified") is not True
                or prediction.get("divergence_kind") != "TREND_DIVERGENCE"):
            reasons.append("outer_event_not_qualified_down_trend_divergence")
        if (outer.get("symbol") != event.get("symbol")
                or str(outer.get("base_level") or "").upper() != str(event.get("base_level") or "").upper()
                or outer.get("target_level") != "L0" or outer.get("side") != "buy"):
            reasons.append("outer_instrument_or_lane_mismatch")
        try:
            if parse_datetime(outer.get("observed_at")) != parse_datetime(cutoff):
                reasons.append("outer_processed_cutoff_mismatch")
        except (TypeError, ValueError):
            reasons.append("outer_processed_cutoff_mismatch")
        try:
            owner_indices = [int(value) for value in owner.get("segment_indices") or []]
        except (TypeError, ValueError):
            owner_indices = []
        if (unit.get("final_unit_id") is None
                or owner.get("final_unit_id") != unit.get("final_unit_id")
                or owner_indices != unit_indices or owner.get("direction") != unit.get("direction")
                or owner.get("completion_state") != unit.get("completion_state")
                or owner.get("unit_type") != unit.get("unit_type")
                or owner.get("forming_kind") != unit.get("forming_kind")):
            reasons.append("outer_authoritative_owner_mismatch")
        roots = critical.get("root_l0_segment_indices") or []
        if roots != [candidate_root]:
            reasons.append("outer_exit_root_mismatch")
        if (prediction.get("macd_auxiliary") or {}).get("strict_macd_divergence") is not True:
            reasons.append("outer_strict_macd_divergence_missing")
        try:
            entry_idx, exit_idx = int(entry["idx"]), int(exit_leg["idx"])
            if (entry_idx not in atoms or not _same_geometry(entry, atoms[entry_idx])
                    or exit_idx not in atoms or not _same_geometry(exit_leg, atoms[exit_idx])):
                reasons.append("outer_entry_or_exit_not_current_report_source")
            if (entry_idx not in unit_indices or exit_idx not in unit_indices
                    or atoms[exit_idx].get("source_root_l0_segment_indices") != roots):
                reasons.append("outer_entry_exit_owner_or_root_mismatch")
            if int(critical.get("segment_idx")) != exit_idx or int(owner.get("current_leave_segment_idx")) != exit_idx:
                reasons.append("outer_current_leave_segment_mismatch")
            position = unit_indices.index(exit_idx)
            if position == len(unit_indices) - 1:
                pass
            elif position == len(unit_indices) - 2:
                trailing = atoms[unit_indices[-1]]
                trailing_roots = trailing.get("source_root_l0_segment_indices") or []
                raw_segments = rust_payload.get("segments") or []
                native_segments = (rust_payload.get("terminal_source") or {}).get("segments") or []
                if (_direction(trailing) != "up" or not _same_geometry(exit_leg, native)
                        or len(trailing_roots) != 1 or not native_segments
                        or not 0 < int(trailing_roots[0]) <= len(raw_segments)
                        or not _same_geometry(trailing, raw_segments[int(trailing_roots[0]) - 1])
                        or not _same_geometry(trailing, native_segments[-1])):
                    reasons.append("outer_exit_not_terminal_C_or_bound_reverse_tail")
            else:
                reasons.append("outer_exit_not_terminal_C_or_bound_reverse_tail")
        except (KeyError, TypeError, ValueError, IndexError):
            reasons.append("outer_entry_exit_geometry_invalid")
        try:
            native_geometry = {"direction": _direction(native), "t1": event["native_origin"]["t1"],
                               "t2": event["event_time"], "p1": event["native_origin"]["p1"],
                               "p2": event["event_price"]}
            if (not _same_geometry(exit_leg, native) or not _same_geometry(exit_leg, native_geometry)
                    or parse_datetime(outer.get("event_time")) != parse_datetime(event.get("event_time"))
                    or not _same_price(outer.get("event_price"), event.get("event_price"))):
                reasons.append("outer_exit_endpoint_not_same_native_C")
        except (KeyError, TypeError, ValueError):
            reasons.append("outer_exit_endpoint_not_same_native_C")
        if not reasons:
            return {
                "qualified": True, "reason": "same_authoritative_outer_trend_and_native_C",
                "divergence_kind": "TREND_DIVERGENCE", "outer_event_id": outer.get("event_id"),
                "owner_unit": dict(owner), "entry_leg": dict(entry), "exit_leg": dict(exit_leg),
                "previous_center": dict(prediction.get("previous_center") or {}),
                "comparison_center": dict(prediction.get("comparison_center") or {}),
                "macd_auxiliary": dict(prediction.get("macd_auxiliary") or {}),
                "critical_leg": dict(critical), "event_time": outer.get("event_time"),
                "event_price": outer.get("event_price"), "observed_at": outer.get("observed_at"),
            }
        rejected.extend(reasons)
    unique = list(dict.fromkeys(rejected))
    return {"qualified": False,
            "reason": unique[0] if unique else "outer_trend_divergence_missing",
            "rejection_reasons": unique or ["outer_trend_divergence_missing"]}


def _withdraw_internal_prediction(prior: Mapping[str, Any], *, reason: str,
                                  cutoff: str, observed_at: str) -> dict[str, Any]:
    if prior.get("state") != "WATCH":
        return dict(prior)
    return {**prior, "state": "WITHDRAWN", "withdrawn_at": observed_at,
            "withdrawn_market_time": cutoff, "reason": reason}


def _apply_deterministic_parent_end_to_prediction(record: dict[str, Any], *, cutoff: str) -> None:
    """Price/age endings at this prefix outrank a same-prefix outer withdrawal."""
    prediction = record.get("internal_prediction") or {}
    state = record.get("state")
    same_prefix_withdrawal = (prediction.get("state") == "WITHDRAWN"
                              and prediction.get("withdrawn_market_time") == cutoff)
    if state not in {"INVALIDATED", "EXPIRED"} or not (
            prediction.get("state") == "WATCH" or same_prefix_withdrawal):
        return
    updated = {**prediction, "state": state, "reason": record.get("reason"),
               "ended_at_market_time": record.get("ended_at_market_time"),
               "event_age_bars": record.get("event_age_bars")}
    if same_prefix_withdrawal:
        updated.pop("withdrawn_at", None)
        updated.pop("withdrawn_market_time", None)
    record["internal_prediction"] = updated


def _attach_internal_prediction(event: dict[str, Any], old: Mapping[str, Any], *,
                                bundle: Mapping[str, Any], rust_payload: Mapping[str, Any],
                                outer_watch_bundle: Mapping[str, Any], rows: Sequence[Mapping[str, Any]],
                                cutoff: str, observed_at: str) -> None:
    from .internal_prediction import analyze_internal_prediction
    native = next(s for s in rust_payload["terminal_source"]["segments"]
                  if s["idx"] == event["critical_leg"]["native_segment_idx"])
    by_idx = {p["idx"]: p for p in rust_payload["terminal_source"]["strokes"]}
    chain = [by_idx[i] for i in event["critical_leg"]["constituent_stroke_indices"]]
    proof = analyze_internal_prediction(strokes=chain, rows=rows, parent=native, symbol=event["symbol"])
    event["internal_structure_analysis"] = proof
    prior = old.get("internal_prediction") or {}
    # A qualified current-terminal pen model alone is an observation, not a public signal.
    # Revalidate the current Rust fractal instead of a retained stage label:
    # the right raw bar must already exist in this processed closed prefix.
    fractal = _bottom_fractal(event, rust_payload, rows)
    outer = _outer_trend_divergence_binding(
        event, bundle=bundle, rust_payload=rust_payload,
        outer_watch_bundle=outer_watch_bundle, cutoff=cutoff)
    event["outer_trend_divergence_analysis"] = outer
    terminal_qualified = proof.get("terminal_qualified") is True
    qualified = outer["qualified"] and terminal_qualified and fractal is not None
    event["prediction_trigger"] = {
        "policy": "outer_V33_trend_divergence_same_C_then_internal_divergence_and_bottom_fractal_v1",
        "qualified": qualified,
        "outer_trend_divergence_qualified": outer["qualified"],
        "outer_trend_divergence": outer,
        "internal_divergence_qualified": terminal_qualified,
        "confirmed_bottom_fractal": fractal,
    }
    # Discovery requires all three facts in this processed prefix. Never
    # backfill the outer event, internal low or fractal evidence time.
    if qualified and prior.get("state") != "WITHDRAWN":
        event["internal_prediction"] = {
            "event_id": "internal_" + event["event_id"], "symbol": event["symbol"],
            "native_origin": dict(event["native_origin"]), "candidate_low": event["candidate_low"],
            "event_time": event["event_time"], "event_price": event["event_price"],
            "state": "WATCH", "prediction_kind": proof["prediction_kind"], "bsp_code": None,
            "formal_bsp": False, "formal_completion": False, "execution_claimed": False,
            "max_age_bars": MAX_AGE_BARS, "event_age_bars": event["event_age_bars"],
            "first_seen_at": prior.get("first_seen_at") or observed_at,
            "first_seen_market_time": prior.get("first_seen_market_time") or cutoff,
            "first_seen_prefix_rows": prior.get("first_seen_prefix_rows") or len(rows),
            "first_seen_signal_price": prior.get("first_seen_signal_price", float(rows[-1]["close"])),
            "signal_price_basis": "first_processed_closed_5M_bar_close_not_fill",
            "trigger_policy": "outer_V33_trend_divergence_same_C_then_internal_divergence_and_bottom_fractal_v1",
            "outer_divergence_evidence": outer,
            "bottom_fractal_evidence": fractal,
            "prediction_evidence": proof, "observation_basis": event["observation_basis"],
            "success_probability": proof["success_probability"],
            "payoff_ratio": {"status": "UNKNOWN", "value": None, "reason": "not_calibrated"},
            "actual_trade_cost": {"status": "UNKNOWN", "value": None, "reason": "account_and_fill_evidence_missing"}}
    elif prior:
        reason = ("current_outer_trend_divergence_missing_or_binding_changed" if not outer["qualified"]
                  else "current_terminal_intercenter_area_not_qualified" if not terminal_qualified
                  else "current_confirmed_bottom_fractal_missing")
        event["internal_prediction"] = _withdraw_internal_prediction(
            prior, reason=reason, cutoff=cutoff, observed_at=observed_at)


def reconcile_l0_end_observer(
    previous: Mapping[str, Any], *, bundle: Mapping[str, Any], rust_payload: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]], symbol: str, base_level: str, strategy_revision: str,
    observed_at: str, replay: bool = False,
    outer_watch_bundle: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Reconcile one processed prefix without claiming historical discovery time."""
    if not rows:
        raise ValueError("l0_end_observer_requires_rows")
    from .native_end import build_native_end_evidence
    cutoff = _time(rows[-1])
    if outer_watch_bundle is None:
        from .l0_watch import build_l0_watch_bundle
        outer_watch_bundle = build_l0_watch_bundle(
            bundle=bundle, klines=rows, symbol=symbol, base_level=base_level)
    usable, prefix_verified, reset_reason = _previous_is_usable(
        previous, rows, symbol=symbol, base_level=base_level,
        strategy_revision=strategy_revision, replay=replay, cutoff=cutoff)
    records = {key: dict(value) for key, value in (previous.get("records") or {}).items()} if usable else {}
    known_ids = set(records)
    found = _candidate(bundle=bundle, rust_payload=rust_payload, rows=rows, symbol=symbol,
                       base_level=base_level, known_ids=known_ids)
    current: dict[str, dict[str, Any]] = {}
    if found:
        key = found["event_id"]
        old = records.get(key, {})
        if not old or old.get("state") == "WATCH":
            current[key] = _advance(found, old, rust_payload=rust_payload, rows=rows, cutoff=cutoff,
                                    observed_at=observed_at, replay=replay)
            _attach_native_end(current[key], old, bundle=bundle, rust_payload=rust_payload, rows=rows,
                               cutoff=cutoff, observed_at=observed_at)
            _attach_internal_prediction(
                current[key], old, bundle=bundle, rust_payload=rust_payload,
                outer_watch_bundle=outer_watch_bundle, rows=rows,
                cutoff=cutoff, observed_at=observed_at)
            records[key] = current[key]

    ended: list[dict[str, Any]] = []
    for key, event in list(current.items()):
        condition = _active_terminal_condition(event, rows)
        if condition is None:
            continue
        state_name, evidence_time, reason = condition
        records[key] = _end_record(event, state=state_name, cutoff=cutoff, observed_at=observed_at,
                                   evidence_time=evidence_time, reason=reason)
        _apply_deterministic_parent_end_to_prediction(records[key], cutoff=cutoff)
        ended.append(dict(records[key]))
        del current[key]
    for key, old in list(records.items()):
        if key in current or old.get("state") != "WATCH":
            continue
        state, evidence_time, reason = _ending(old, rows)
        ending_record = dict(old)
        try:
            ending_record["event_age_bars"] = max(
                0, len(rows) - 1 - int((old.get("evidence") or {})["candidate_low_bar_idx"]))
        except (KeyError, TypeError, ValueError):
            pass
        records[key] = _end_record(ending_record, state=state, cutoff=cutoff, observed_at=observed_at,
                                   evidence_time=evidence_time, reason=reason)
        prediction = (records[key].get("internal_prediction") or {})
        _apply_deterministic_parent_end_to_prediction(records[key], cutoff=cutoff)
        prediction = (records[key].get("internal_prediction") or {})
        if prediction.get("state") == "WATCH":
            outer = _outer_trend_divergence_binding(
                old, bundle=bundle, rust_payload=rust_payload,
                outer_watch_bundle=outer_watch_bundle, cutoff=cutoff)
            if not outer["qualified"]:
                records[key]["internal_prediction"] = _withdraw_internal_prediction(
                    prediction, reason="current_outer_trend_divergence_missing_or_binding_changed",
                    cutoff=cutoff, observed_at=observed_at)
        _attach_native_end(records[key], old, bundle=bundle, rust_payload=rust_payload, rows=rows,
                           cutoff=cutoff, observed_at=observed_at)
        ended.append(dict(records[key]))

    active = {key: value for key, value in records.items() if value.get("state") == "WATCH"}
    all_terminal = list(value for value in records.values() if value.get("state") != "WATCH")
    terminal = sorted(all_terminal,
                      key=lambda row: (str(row.get("ended_at_market_time") or ""), str(row.get("event_id") or "")),
                      reverse=True)[:MAX_TERMINAL_RECORDS]
    records = {row["event_id"]: row for row in [*active.values(), *terminal]}
    for record in records.values():
        prediction = record.get("internal_prediction")
        if prediction and prediction.get("state") == "WATCH" and record.get("state") != "WATCH":
            record["internal_prediction"] = {**prediction, "state": record["state"],
                "reason": record.get("reason"), "ended_at_market_time": record.get("ended_at_market_time"),
                "event_age_bars": record.get("event_age_bars")}
    state = {"schema_version": SCHEMA, "symbol": symbol, "base_level": base_level,
             "strategy_revision": strategy_revision,
             "last_market_time": cutoff, "replay": replay, "records": records,
             "prefix_proof": _prefix_proof(rows), "previous_prefix_verified": prefix_verified,
             "reset_reason": reset_reason, "terminal_records_truncated":
             max(0, len(all_terminal) - MAX_TERMINAL_RECORDS)}
    public = {"schema_version": PUBLIC_SCHEMA, "status": "ok", "symbol": symbol,
              "base_level": base_level, "target_level": "L0", "events": list(current.values()),
              "prediction_candidates": [e["internal_prediction"] for e in current.values()
                                        if (e.get("internal_prediction") or {}).get("state") == "WATCH"],
              "ended_predictions": [e["internal_prediction"] for e in records.values()
                                    if e.get("internal_prediction") and e["internal_prediction"].get("state") != "WATCH"],
              "ended_events": ended, "formal_bsp_claimed": False, "execution_claimed": False,
              "segment_end_evidence": build_native_end_evidence(
                  bundle=bundle, rust_payload=rust_payload, rows=rows, observed_at=observed_at),
              "causal_trigger_claimed": True,
              "observation_basis": "processed_prefix_replay" if replay else "processed_current_prefix",
              "strategy_revision": strategy_revision, "previous_prefix_verified": prefix_verified,
              "reset_reason": reset_reason}
    return state, public
