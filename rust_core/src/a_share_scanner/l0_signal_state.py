"""Causal first-observation state for stock L0 BSP candidates."""
from __future__ import annotations

import hashlib
import json
import math
from copy import deepcopy
from typing import Any, Mapping, Sequence

from chan_recursive_engine.a_share.kline_cache import parse_datetime
from chan_recursive_engine.production_api import canonical_revision
from . import fractal_history
from .fractal_history import reconcile_first_class_history, verified_first_class_anchors

SCHEMA = "a_share_l0_confirmed_signal_state_v1"
_FIRST_OBSERVATION_FIELDS = (
    "first_observed_market_time", "first_observed_at", "first_signal_price",
    "first_fractal_confirmation_time", "first_trigger_fractal_evidence",
    "first_evidence_revision",
)


def _row_payload(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: row.get(key)
        for key in ("time", "closed_at", "open", "high", "low", "close", "volume")
    }


def _prefix_digest(rows: Sequence[Mapping[str, Any]], count: int | None = None) -> str:
    selected = rows if count is None else rows[:count]
    digest = hashlib.sha256()
    for row in selected:
        digest.update(json.dumps(
            _row_payload(row), ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), default=str,
        ).encode("utf-8"))
        digest.update(b"\n")
    return "sha256:" + digest.hexdigest()


def _market_cutoff(rows: Sequence[Mapping[str, Any]]) -> str:
    if not rows:
        return ""
    return str(rows[-1].get("closed_at") or rows[-1].get("time") or "")


def _evidence_revision(event: Mapping[str, Any]) -> str:
    if event.get("signal_kind") == "divergence_fractal":
        return canonical_revision({
            "signal_kind": event.get("signal_kind"), "event_id": event.get("event_id"),
            "bsp_code": event.get("bsp_code"), "event_time": event.get("event_time"),
            "event_price": event.get("event_price"),
            "invalidation": dict(event.get("invalidation") or {}),
            "proof_revision": (event.get("signal_evidence") or {}).get("evidence_revision"),
        })
    center = event.get("center") or {}
    leave = event.get("leave_leg") or {}
    critical = event.get("critical_leg") or {}
    structural = event.get("structural_candidate") or {}
    screening = event.get("stock_screening") or {}
    internal = screening.get("internal_divergence") or {}
    trend = internal.get("internal_trend_proof") or {}
    native_end = trend.get("native_end") or {}
    macd = trend.get("complete_A_C_macd") or {}
    return canonical_revision({
        "event_id": event.get("event_id"),
        "bsp_code": event.get("bsp_code"),
        "event_time": event.get("event_time"),
        "event_price": event.get("event_price"),
        "center": {
            "source_fingerprint": center.get("source_fingerprint"),
            # content_fingerprint includes the whole authority owner and is
            # intentionally excluded: appending a tail must not turn the same
            # fixed BSP into a newly confirmed event.
            "core_root_l0_segment_indices": center.get("core_root_l0_segment_indices"),
            "zd": center.get("zd"),
            "zg": center.get("zg"),
        },
        "leave": {
            "source_fingerprint": leave.get("source_fingerprint"),
            "root_l0_segment_indices": leave.get("root_l0_segment_indices"),
            "t1": leave.get("t1"), "t2": leave.get("t2"),
            "p1": leave.get("p1"), "p2": leave.get("p2"),
        },
        "critical": {
            "source_fingerprint": critical.get("source_fingerprint"),
            "root_l0_segment_indices": critical.get("root_l0_segment_indices"),
            "t1": critical.get("t1"), "t2": critical.get("t2"),
            "p1": critical.get("p1"), "p2": critical.get("p2"),
        },
        "entry_interval": structural.get("entry_interval"),
        "exit_interval": structural.get("exit_interval"),
        "invalidation": event.get("invalidation"),
        "internal": {
            "rule": internal.get("rule"),
            "external_critical_root_l0_segment_indices": trend.get(
                "external_critical_root_l0_segment_indices"
            ),
            "native_parent_segment_idx": trend.get("native_parent_segment_idx"),
            "native_constituent_stroke_indices": trend.get(
                "native_constituent_stroke_indices"
            ),
            "complete_A_local_positions": trend.get("complete_A_local_positions"),
            "complete_C_local_positions": trend.get("complete_C_local_positions"),
            "centers": trend.get("centers"),
            "complete_A": trend.get("complete_A"),
            "complete_C": trend.get("complete_C"),
            "macd": {
                key: macd.get(key)
                for key in (
                    "available", "strict_macd_divergence", "previous_strength",
                    "current_strength", "direction",
                )
            },
            "native_end": {
                key: native_end.get(key)
                for key in (
                    "confirmed", "native_segment_idx",
                    "canonical_root_l0_segment_index", "event_time",
                    "event_price", "native_origin", "feature_sequence_case",
                )
            },
        },
    })


def _signal_verified(event: Mapping[str, Any]) -> bool:
    if (event.get("stock_v40_event_evidence") or {}).get("verified") is True:
        return True
    from .fractal_bsp import fractal_signal_verified
    return fractal_signal_verified(event)


def signal_prefix_verified(
    previous: Mapping[str, Any] | None, *, rows: Sequence[Mapping[str, Any]],
    signal_revision: str, strategy_revision: str, replay: bool,
) -> bool:
    prior = previous or {}
    count = prior.get("source_row_count")
    return bool(
        prior.get("schema_version") == SCHEMA
        and prior.get("signal_revision") == signal_revision
        and prior.get("strategy_revision") == strategy_revision
        and prior.get("replay") is bool(replay)
        and isinstance(count, int) and not isinstance(count, bool)
        and 0 <= count <= len(rows)
        and prior.get("source_prefix_digest") == _prefix_digest(rows, count)
    )


def first_class_anchors_for_prefix(
    previous: Mapping[str, Any] | None, *, rows: Sequence[Mapping[str, Any]],
    signal_revision: str, strategy_revision: str, replay: bool,
) -> list[dict[str, Any]]:
    valid = signal_prefix_verified(previous, rows=rows,
        signal_revision=signal_revision, strategy_revision=strategy_revision,
        replay=replay)
    return verified_first_class_anchors((previous or {}).get("first_class_history"),
                                        rows=rows, prefix_verified=valid)


def first_class_observations(
    state: Mapping[str, Any], *, rows: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Keep actual observations within the current data horizon, never anchor proof."""
    if state.get("schema_version") != SCHEMA or state.get("replay") is not False:
        return {}
    oldest = parse_datetime(_market_cutoff(rows[:1]))
    observations: dict[str, dict[str, Any]] = {}

    def remember(key: str, observation: Mapping[str, Any]) -> None:
        endpoint = parse_datetime(observation.get("event_time"))
        first_market_time = parse_datetime(observation.get("first_observed_market_time"))
        observed_at = parse_datetime(observation.get("first_observed_at"))
        price = observation.get("first_signal_price")
        if (observation.get("geometry_key") != key
                or observation.get("anchor_revision") != fractal_history._revision(observation)
                or endpoint is None or (oldest is not None and endpoint < oldest)
                or first_market_time is None or first_market_time < endpoint
                or observed_at is None or observed_at < first_market_time
                or not isinstance(price, (int, float)) or not math.isfinite(price)):
            return
        existing = observations.get(key)
        if existing is None or observed_at < parse_datetime(existing["first_observed_at"]):
            observations[key] = deepcopy(dict(observation))

    for key, observation in (state.get("first_class_observations") or {}).items():
        if isinstance(observation, Mapping):
            remember(key, observation)

    # Import legacy live records and record newly observed events. Replayed
    # history may be valid structure evidence but never proves an observation.
    records = state.get("records") or {}
    for event_id, anchor in (state.get("first_class_history") or {}).items():
        if not isinstance(anchor, Mapping) or anchor.get("replay_observation") is True:
            continue
        event = anchor.get("event") or {}
        record = records.get(event_id) or {}
        key = fractal_history.first_class_observation_key(event)
        if (key is None or event.get("event_id") != event_id
                or event.get("formal_bsp") is not True or event.get("replay_observation") is True
                or record.get("observation_mode") != "live_closed_prefix"
                or record.get("first_observed_market_time") != anchor.get("first_signal_time")
                or record.get("first_signal_prefix_rows") != anchor.get("first_signal_prefix_rows")
                or parse_datetime(event.get("confirmation_time")) != parse_datetime(anchor.get("first_signal_time"))
                or record.get("first_evidence_revision") != _evidence_revision(event)
                or anchor.get("anchor_revision") != fractal_history._revision(anchor)
                or not _signal_verified(event)):
            continue
        observation = {
            "geometry_key": key, "original_event_id": event_id,
            "event_time": event["event_time"], "event_price": event["event_price"],
            **{field: record.get(field) for field in _FIRST_OBSERVATION_FIELDS},
        }
        observation["anchor_revision"] = fractal_history._revision(observation)
        remember(key, observation)
    return observations


def reconcile_confirmed_signal_state(
    previous: Mapping[str, Any] | None,
    events: Sequence[Mapping[str, Any]],
    *,
    rows: Sequence[Mapping[str, Any]],
    signal_revision: str,
    strategy_revision: str,
    observed_at: str,
    replay: bool = False,
    prior_first_class_observations: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Record the first prefix where an authority-bound event was observed.

    The stock first-class journal may supply the actual time of the same
    geometry after the current event has independently passed verification.
    """
    previous = dict(previous or {})
    row_count = len(rows)
    prior_count = previous.get("source_row_count")
    revision_match = (
        previous.get("schema_version") == SCHEMA
        and previous.get("signal_revision") == signal_revision
        and previous.get("strategy_revision") == strategy_revision
        and previous.get("replay") is bool(replay)
    )
    count_compatible = isinstance(prior_count, int) and 0 <= prior_count <= row_count
    prefix_match = bool(
        revision_match
        and count_compatible
        and _prefix_digest(rows, prior_count) == previous.get("source_prefix_digest")
    )
    same_epoch = prefix_match
    previous_records = dict(previous.get("records") or {}) if same_epoch else {}
    epoch = int(previous.get("epoch") or 0) if same_epoch else int(previous.get("epoch") or 0) + 1
    cutoff = _market_cutoff(rows)
    current_by_id = {
        str(event.get("event_id")): event
        for event in events
        if event.get("event_id") and _signal_verified(event)
    }
    records: dict[str, dict[str, Any]] = {}
    annotations: dict[str, dict[str, Any]] = {}
    for event_id, event in current_by_id.items():
        evidence_revision = _evidence_revision(event)
        prior = dict(previous_records.get(event_id) or {})
        if (event.get("signal_kind") == "divergence_fractal"
                and prior.get("signal_kind") == "divergence_fractal"
                and prior.get("state") in {"WITHDRAWN", "INVALIDATED"}):
            # A later reinterpretation of the same fixed endpoint must not
            # manufacture a newer first signal or reset its lifetime.
            records[event_id] = prior
            continue
        retained = bool(
            prior
            and prior.get("state") == "ACTIVE"
            and (
                prior.get("evidence_revision") == evidence_revision
                or (
                    event.get("signal_kind") == prior.get("signal_kind") == "divergence_fractal"
                    and event.get("event_time") == prior.get("event_time")
                    and event.get("event_price") == prior.get("event_price")
                    and event.get("bsp_code") == prior.get("bsp_code")
                )
            )
        )
        first_observed_at = str(prior.get("first_observed_at") or observed_at) if retained else str(observed_at)
        first_market_time = str(prior.get("first_observed_market_time") or cutoff) if retained else cutoff
        first_verified_time = (
            str(prior.get("first_condition_verified_market_time") or first_market_time)
            if retained else cutoff
        )
        record = {
            "event_id": event_id,
            "state": "ACTIVE",
            "evidence_revision": evidence_revision,
            "first_evidence_revision": prior.get("first_evidence_revision", prior.get("evidence_revision")) if retained else evidence_revision,
            "event_time": event.get("event_time"),
            "event_price": event.get("event_price"),
            "bsp_code": event.get("bsp_code"), "side": event.get("side"),
            "signal_kind": event.get("signal_kind"),
            "invalidation": dict(event.get("invalidation") or {}),
            "first_signal_price": (
                prior.get("first_signal_price", rows[-1].get("close"))
                if retained else rows[-1].get("close")
            ),
            "first_signal_prefix_rows": prior.get("first_signal_prefix_rows", row_count) if retained else row_count,
            "first_fractal_confirmation_time": (
                prior.get("first_fractal_confirmation_time", event.get("fractal_confirmation_time"))
                if retained else event.get("fractal_confirmation_time")
            ),
            "first_trigger_fractal_evidence": (
                prior.get("first_trigger_fractal_evidence", (event.get("signal_evidence") or {}).get("fractal"))
                if retained else (event.get("signal_evidence") or {}).get("fractal")
            ),
            "first_condition_verified_market_time": first_verified_time,
            "first_observed_market_time": first_market_time,
            "first_observed_at": first_observed_at,
            "last_observed_market_time": cutoff,
            "last_observed_at": str(observed_at),
            "observation_mode": "replay" if replay else "live_closed_prefix",
        }
        if prior_first_class_observations and not replay and event.get("bsp_code") in {"1B", "1S"}:
            key = fractal_history.first_class_observation_key(event)
            observation = prior_first_class_observations.get(key) if key is not None else None
            if observation is not None:
                first_market = parse_datetime(observation["first_observed_market_time"])
                if first_market <= parse_datetime(first_market_time):
                    first_market_time = observation["first_observed_market_time"]
                    first_observed_at = observation["first_observed_at"]
                    record.update({field: observation[field] for field in _FIRST_OBSERVATION_FIELDS})
                    record["first_signal_prefix_rows"] = next(
                        (i for i, row in enumerate(rows, 1)
                         if parse_datetime(row.get("closed_at") or row.get("time")) == first_market),
                        None,
                    )
        records[event_id] = record
        first_prefix_rows = record["first_signal_prefix_rows"]
        annotations[event_id] = {
            "first_discovered_at": first_observed_at,
            "first_observed_at": first_observed_at,
            "first_observed_market_time": first_market_time,
            "evidence_confirmation_time": first_verified_time,
            "confirmation_time": first_market_time,
            "confirmation_time_basis": "first_actual_closed_prefix_observation",
            "historical_first_discovery_claimed": False,
            "replay_observation": bool(replay),
            "signal_price": record["first_signal_price"],
            "signal_bar_index": first_prefix_rows - 1 if first_prefix_rows is not None else None,
        }
        if event.get("signal_kind") == "divergence_fractal":
            annotations[event_id].update(
                fractal_confirmation_time=record["first_fractal_confirmation_time"],
                first_trigger_fractal_evidence=record["first_trigger_fractal_evidence"],
            )
    for event_id, prior_raw in previous_records.items():
        if event_id in records:
            continue
        prior = dict(prior_raw or {})
        if prior.get("signal_kind") == "divergence_fractal":
            if prior.get("state") != "ACTIVE":
                records[event_id] = prior
                continue
            price_time = parse_datetime(prior.get("event_time"))
            boundary = (prior.get("invalidation") or {}).get("price", prior.get("event_price"))
            invalidated_at = next((str(row.get("closed_at") or row.get("time")) for row in rows
                                   if price_time is not None
                                   and parse_datetime(row.get("closed_at") or row.get("time")) > price_time
                                   and isinstance(boundary, (int, float))
                                   and (float(row["low"]) < boundary if prior.get("side") == "buy" else float(row["high"]) > boundary)), None)
            prior.update(state="INVALIDATED" if invalidated_at else "WITHDRAWN",
                         withdrawn_at_market_time=invalidated_at or cutoff, withdrawn_at=str(observed_at))
            records[event_id] = prior
            continue
        prior.update(
            state="WITHDRAWN",
            withdrawn_at_market_time=cutoff,
            withdrawn_at=str(observed_at),
        )
        records[event_id] = prior

    proposal = {
        "schema_version": SCHEMA,
        "epoch": epoch,
        "previous_prefix_verified": same_epoch,
        "epoch_reset_reason": (
            None if same_epoch else
            "initial_state" if not previous else
            "signal_or_strategy_revision_changed" if not revision_match else
            "source_prefix_changed_or_trimmed"
        ),
        "signal_revision": signal_revision,
        "strategy_revision": strategy_revision,
        "source_row_count": row_count,
        "source_prefix_digest": _prefix_digest(rows),
        "market_cutoff": cutoff,
        "observed_at": str(observed_at),
        "replay": bool(replay),
        "records": records,
        "first_class_history": reconcile_first_class_history(
            previous.get("first_class_history"), events, rows=rows,
            prefix_verified=same_epoch),
    }
    if prior_first_class_observations is not None and not replay:
        proposal["first_class_observations"] = first_class_observations(
            {**proposal, "first_class_observations": prior_first_class_observations}, rows=rows,
        )
    return proposal, annotations


def trading_minutes_since(
    rows: Sequence[Mapping[str, Any]], *, since: Any, until: Any,
) -> int:
    """Count elapsed closed 5M market bars; weekends and overnight gaps add zero."""
    start = parse_datetime(since)
    end = parse_datetime(until)
    if start is None or end is None or end < start:
        return 0
    return 5 * sum(
        1
        for row in rows
        if start < (parse_datetime(row.get("closed_at") or row.get("time")) or start) <= end
    )


__all__ = ["SCHEMA", "reconcile_confirmed_signal_state", "trading_minutes_since",
           "first_class_anchors_for_prefix", "signal_prefix_verified"]
