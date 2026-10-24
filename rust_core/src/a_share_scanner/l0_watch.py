"""Revocable stock one-buy observations from the single authoritative report."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from chan_bsp.first_class import _center_relation, _contiguous_legs, _direction, _roots
from chan_bsp.macd import completed_leg_directional_macd_area_proxy
from chan_recursive_engine.a_share.kline_cache import parse_datetime
from chan_recursive_engine.signals.macd_divergence import build_segment_macd_metrics_by_idx


def l0_watch_revision() -> str:
    return "sha256:" + hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def _identity(value: Any) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _invalidated(event: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> str | None:
    when = parse_datetime(event.get("event_time"))
    boundary = float(event["event_price"])
    return next((str(row.get("closed_at") or row["time"]) for row in rows
                 if parse_datetime(row.get("closed_at") or row.get("time")) > when
                 and float(row["low"]) < boundary), None)


def build_l0_watch_bundle(*, bundle: Mapping[str, Any], klines: Sequence[Mapping[str, Any]],
                          symbol: str, base_level: str) -> dict[str, Any]:
    result = {"schema_version": "a_share_l0_watch_v1", "events": [], "target_level": "L0",
              "status": "ok", "revision": l0_watch_revision(), "causal_trigger_claimed": False}
    if not klines:
        return result
    report = next((r.get("payload") or {} for r in (bundle.get("analysis_report") or {}).get("levels") or []
                   if r.get("level") == "L0"), {})
    atoms = {int(s["idx"]): s for s in report.get("segments") or []}
    units = report.get("final_units") or []
    if not units or not atoms:
        return result
    unit = units[-1]
    if (unit.get("completion_state") != "forming" or unit.get("direction") != "down"
            or unit.get("unit_type") != "boundary_pending" or unit.get("is_sure") is not False
            or unit.get("boundary_pending_side", "suffix") not in {"suffix", "both"}
            or unit.get("forming_kind") in {"blocked_suffix", "residual"}
            or unit.get("hard_structure_violations") or unit.get("historical_prefix_excluded")
            or unit.get("forming_role_frontier_witness") or unit.get("forming_unabsorbable_ddgg_witness")
            or unit.get("reverse_origin_witness")
            or unit.get("unresolved_reason", "rightmost_walk_still_forming") != "rightmost_walk_still_forming"):
        return result
    indices = unit.get("segment_indices") or []
    if not indices or any(i not in atoms for i in indices):
        return result
    source = [atoms[i] for i in indices]
    if any(not _contiguous_legs(a, b) for a, b in zip(source, source[1:])):
        return result
    # These facts already belong to this report.  No second classification or
    # center rescan is allowed here; physical suffix observations can change.
    centers = list(unit.get("forming_center_observations") or [])
    if len(centers) < 2:
        return result
    previous, current = centers[-2:]
    if _center_relation(previous, current) != "down":
        return result
    current_members = current.get("segment_indices") or []
    previous_members = previous.get("segment_indices") or []
    core = [*(previous.get("core_segment_indices") or []), *(current.get("core_segment_indices") or [])]
    if (not core or not current_members or not previous_members
            or any(i not in indices for i in [*core, *current_members, *previous_members])
            or any(atoms[i].get("is_sure") is not True for i in core)):
        return result
    positions = {s["idx"]: i for i, s in enumerate(source)}
    core_pos = positions.get(current.get("core_start_seg_idx"), 0)
    end_pos = positions.get(current.get("end_seg_idx"), len(source)-1)
    if core_pos <= 0 or end_pos + 1 >= len(source):
        return result
    entry, exit_leg = source[core_pos-1], source[end_pos+1]
    if (_direction(entry) != "down" or _direction(exit_leg) != "down"
            or entry.get("is_sure") is not True
            or current.get("leave_seg_idx") != exit_leg["idx"]):
        return result
    dd = min(min(float(atoms[i]["p1"]), float(atoms[i]["p2"])) for i in current_members)
    price = float(exit_leg["p2"])
    if (price >= dd or price >= float(entry["p2"])
            or price != min(float(s["p2"]) for s in source)):
        return result
    market_time = str(klines[-1].get("closed_at") or klines[-1]["time"])
    if parse_datetime(exit_leg["t2"]) > parse_datetime(market_time):
        return result
    later_rows = [row for row in klines
                  if parse_datetime(row.get("closed_at") or row.get("time")) > parse_datetime(exit_leg["t2"])]
    if len(later_rows) > 48:
        return result
    metrics = build_segment_macd_metrics_by_idx(segments=[entry, exit_leg], klines=klines)
    macd = completed_leg_directional_macd_area_proxy(metrics.get(entry["idx"], {}),
                                                    metrics.get(exit_leg["idx"], {}), direction="down")
    if not macd.get("strict_macd_divergence"):
        return result
    roots = _roots(exit_leg)
    if not roots:
        return result
    # The endpoint can move while forming.  Identity binds the confirmed
    # cores and the exit start; revisions carry its current endpoint.
    core_identity = [{k: atoms[i].get(k) for k in ("t1", "t2", "p1", "p2")} for i in core]
    identity = _identity([symbol, base_level, core_identity, exit_leg["t1"], exit_leg["p1"]])
    event = {"event_id": "l0_watch_" + identity.split(":")[1], "symbol": symbol, "base_level": base_level,
             "target_level": "L0", "bsp_code": "1B", "bsp_label": "一买观察", "side": "buy",
             "state": "WATCH", "analysis_state": "FORMING_OBSERVATION", "analysis_lane": "stock_l0_watch",
             "event_time": exit_leg["t2"], "event_price": price, "observed_at": market_time,
             "confirmation_time": None, "first_seen_at": None, "first_seen_market_time": None,
             "formal_bsp": False, "execution_claimed": False, "recommendation_status": "watch_only",
             "is_prospective": True, "formal_completion": False,
             "event_age_bars": len(later_rows), "max_age_bars": 48,
             "observation_category": "STRUCTURE_DIVERGENCE_PREDICTION",
             "divergence_prediction": {
                 "status": "WATCH_ONLY", "basis": "V33_report_center_roles_and_whole_entry_exit_intervals",
                 "qualified": True, "divergence_kind": "TREND_DIVERGENCE",
                 "entry_leg": dict(entry), "exit_leg": dict(exit_leg),
                 "previous_center": dict(previous), "comparison_center": dict(current),
                 "macd_auxiliary": dict(macd), "strict_internal_structure_verified": False,
                 "missing_proofs": ["strict_internal_trend_structure", "V33_completion"],
                 "native_segment_end_claimed": False,
             },
             "critical_leg": {"segment_idx": exit_leg["idx"], "root_l0_segment_indices": roots,
                              "coordinate_lane": "authoritative_report"},
             "owner_unit": {"final_unit_id": unit.get("final_unit_id"),
                            "segment_indices": list(indices),
                            "direction": unit.get("direction"),
                            "completion_state": unit.get("completion_state"),
                            "unit_type": unit.get("unit_type"),
                            "forming_kind": unit.get("forming_kind"),
                            "current_leave_segment_idx": exit_leg["idx"]},
             "invalidation": {"price": price, "operator": "<"},
             "evidence": {**macd, "entry_leg_segment_idx": entry["idx"], "exit_leg_segment_idx": exit_leg["idx"],
                          "center_dd": dd, "below_center_dd": True, "tentative_terminal_low": True,
                          "source": "authoritative_report_forming_center_observations",
                          "parent_completion": "forming", "exit_leg_is_sure": exit_leg.get("is_sure") is True,
                          "forming_kind": unit.get("forming_kind"),
                          "whole_shape_qualified": (unit.get("formed_live_structure_evidence") or {}).get("hard_structure_gate") == "pass",
                          "center_members": current_members, "core_source_roots": [_roots(atoms[i]) for i in core]},
             "trigger": {"status": "NOT_EVALUATED", "reason": "revocable_forming_observation"},
             "actionability": {"status": "WATCH_ONLY", "reason": "V33_completion_missing"}}
    if _invalidated(event, klines):
        return result
    event["event_revision"] = _identity(event)
    result["events"].append(event)
    return result


def _prefix_proof(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    values = [[str(r.get("closed_at") or r["time"]), *(r.get(k) for k in ("open", "high", "low", "close", "volume"))] for r in rows]
    return {"first_time": values[0][0], "last_time": values[-1][0], "bar_count": len(values),
            "digest": _identity(values)}


def _lifecycle(old: Mapping[str, Any], event: Mapping[str, Any], *, kind: str | None,
               cutoff: str, observed_at: str) -> dict[str, Any]:
    """Keep bounded, causal endpoint/state changes across a stable identity."""
    transitions = list(old.get("transitions") or [])
    count = int(old.get("transition_count", len(transitions)))
    if kind:
        transitions.append({"kind": kind, "market_time": cutoff, "observed_at": observed_at,
                            "from_state": old.get("state"), "to_state": event.get("state"),
                            "previous_endpoint": ({"time": old.get("event_time"), "price": old.get("event_price")}
                                                  if old else None),
                            "current_endpoint": {"time": event.get("event_time"), "price": event.get("event_price")},
                            "reason": event.get("reason"), "invalidated_at": event.get("invalidated_at")})
        count += 1
    limit = 64
    return {"transitions": transitions[-limit:], "transition_count": count,
            "transitions_truncated": count > limit}


def reconcile_watch_state(previous: Mapping[str, Any], watch: Mapping[str, Any], *,
                          confirmed: Sequence[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]],
                          strategy_revision: str, observed_at: str, replay: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    """Record when a prefix was actually processed, never backfill first seen."""
    cutoff = str(rows[-1].get("closed_at") or rows[-1]["time"])
    previous_proof = previous.get("prefix_proof") or {}
    retained = [r for r in rows if previous_proof.get("first_time", "") <=
                str(r.get("closed_at") or r["time"]) <= previous_proof.get("last_time", "")]
    prefix_matches = bool(retained) and _prefix_proof(retained) == previous_proof
    same = (previous.get("schema_version") == "a_share_l0_watch_state_v1"
            and previous.get("strategy_revision") == strategy_revision
            and previous.get("replay") is replay
            and str(previous.get("last_market_time") or "") <= cutoff and prefix_matches)
    records = {k: dict(v) for k, v in (previous.get("records") or {}).items()} if same else {}
    current = {e["event_id"]: dict(e) for e in watch.get("events") or []}
    for key, event in current.items():
        old = records.get(key, {})
        active = old.get("state") == "WATCH"
        seen = bool(old)
        event.update(first_seen_at=old.get("first_seen_at") if seen else observed_at,
                     first_seen_market_time=old.get("first_seen_market_time") if seen else cutoff,
                     first_seen_event_time=old.get("first_seen_event_time") if seen else event["event_time"],
                     first_seen_event_price=old.get("first_seen_event_price") if seen else event["event_price"],
                     observation_basis="processed_prefix_replay" if replay else "processed_current_prefix")
        moved = (old.get("event_time"), old.get("event_price")) != (event["event_time"], event["event_price"])
        kind = "FIRST_SEEN" if not seen else "REAPPEARED" if not active else "ENDPOINT_UPDATED" if moved else None
        event.update(_lifecycle(old, event, kind=kind, cutoff=cutoff, observed_at=observed_at))
        records[key] = {**event, "state": "WATCH", "last_seen_market_time": cutoff}
    for key, record in records.items():
        if key in current or record.get("state") != "WATCH":
            continue
        invalid = _invalidated(record, rows)
        matching = next((e for e in confirmed if e.get("bsp_code") == "1B"
                         and (e.get("critical_leg") or {}).get("root_l0_segment_indices") ==
                         (record.get("critical_leg") or {}).get("root_l0_segment_indices")
                         and e.get("event_time") == record.get("event_time")
                         and e.get("event_price") == record.get("event_price")), None)
        old = dict(record)
        record.update(state="INVALIDATED" if invalid else "CONFIRMED_STRUCTURE" if matching and
                      (matching.get("stock_screening") or {}).get("qualified") is True else "WITHDRAWN",
                      ended_at_market_time=cutoff, invalidated_at=invalid,
                      reason="price_break" if invalid else "current_structure_changed_or_completed")
        record.update(_lifecycle(old, record, kind=record["state"], cutoff=cutoff, observed_at=observed_at))
    state = {"schema_version": "a_share_l0_watch_state_v1", "strategy_revision": strategy_revision,
             "last_market_time": cutoff, "replay": replay, "records": records,
             "prefix_proof": _prefix_proof(rows), "previous_prefix_verified": prefix_matches}
    return state, {**watch, "events": list(current.values()), "observation_basis":
                   "processed_prefix_replay" if replay else "processed_current_prefix"}
