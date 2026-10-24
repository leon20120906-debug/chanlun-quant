"""Append-only lifecycle journal for observed, non-trading hypotheses.

The reconciler records when the process actually observed a state.  It never
uses an anchor's market time as a lifecycle timestamp and it never emits an
instruction to trade.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence


SCHEMA_VERSION = 1
ALLOWED_MODES = {
    "live_observation",
    "recorded_snapshot_replay",
    "segment_prefix_replay",
    "raw_bar_prefix_replay",
    "snapshot_review",
}
ALLOWED_STAGES = {"setup", "prewatch", "armed", "triggered", "confirmed"}
STAGE_RANK = {stage: rank for rank, stage in enumerate(
    ("setup", "prewatch", "armed", "triggered", "confirmed")
)}
TERMINAL_LIFECYCLES = {"revoked", "retracted", "failed"}
COMPARISONS = {
    "lt": lambda current, boundary: current < boundary,
    "le": lambda current, boundary: current <= boundary,
    "gt": lambda current, boundary: current > boundary,
    "ge": lambda current, boundary: current >= boundary,
}


def _utc_datetime(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a non-empty ISO timestamp")
    candidate = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError(f"{field} must be timezone-aware UTC")
    return parsed


def _number(value: Any, field: str) -> float | int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be numeric")
    return value


def _validate_hypothesis(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError("each hypothesis must be an object")
    required = {"id", "kind", "side", "stage", "anchor", "invalidation"}
    missing = sorted(required.difference(raw))
    if missing:
        raise ValueError(f"hypothesis missing fields: {', '.join(missing)}")
    hypothesis = copy.deepcopy(dict(raw))
    for field in ("id", "kind", "side"):
        if not isinstance(hypothesis[field], str) or not hypothesis[field]:
            raise ValueError(f"hypothesis {field} must be a non-empty string")
    if hypothesis["stage"] not in ALLOWED_STAGES:
        raise ValueError(f"unsupported hypothesis stage: {hypothesis['stage']!r}")
    anchor = hypothesis["anchor"]
    if not isinstance(anchor, Mapping) or "time" not in anchor or "price" not in anchor:
        raise ValueError("hypothesis anchor must contain time and price")
    if not isinstance(anchor["time"], str) or not anchor["time"]:
        raise ValueError("hypothesis anchor.time must be a non-empty string")
    _number(anchor["price"], "hypothesis anchor.price")
    invalidation = hypothesis["invalidation"]
    _validate_boundary(invalidation, "hypothesis invalidation")
    if hypothesis.get("local_invalidation") is not None:
        _validate_boundary(
            hypothesis["local_invalidation"], "hypothesis local_invalidation"
        )
    if hypothesis.get("trigger_price") is not None:
        _number(hypothesis["trigger_price"], "hypothesis trigger_price")
    terminal_extreme = hypothesis.get("terminal_candidate_extreme")
    if terminal_extreme is not None:
        if not isinstance(terminal_extreme, Mapping):
            raise ValueError("hypothesis terminal_candidate_extreme must be an object")
        if _broker_wall_datetime(terminal_extreme.get("time")) is None:
            raise ValueError(
                "hypothesis terminal_candidate_extreme.time must be a broker wall-time"
            )
        _number(
            terminal_extreme.get("price"),
            "hypothesis terminal_candidate_extreme.price",
        )
    try:
        json.dumps(hypothesis, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("hypothesis evidence must be JSON serializable") from exc
    return hypothesis


def _validate_boundary(raw: Any, field: str) -> None:
    if not isinstance(raw, Mapping):
        raise ValueError(f"{field} must be an object")
    if raw.get("comparison") not in COMPARISONS:
        raise ValueError(f"{field}.comparison must be lt/le/gt/ge")
    _number(raw.get("price"), f"{field}.price")
    if raw.get("triggered_at") is not None and _broker_wall_datetime(
        raw["triggered_at"]
    ) is None:
        raise ValueError(f"{field}.triggered_at must be a broker wall-time")


def _validate_observation(observation: Any) -> tuple[dict[str, Any], datetime]:
    if not isinstance(observation, Mapping):
        raise ValueError("observation must be an object")
    required = {
        "symbol",
        "observed_at",
        "market_time",
        "source_revision",
        "mode",
        "current_price",
        "quality_blocked",
        "hypotheses",
    }
    missing = sorted(required.difference(observation))
    if missing:
        raise ValueError(f"observation missing fields: {', '.join(missing)}")
    result = copy.deepcopy(dict(observation))
    if not isinstance(result["symbol"], str) or not result["symbol"]:
        raise ValueError("symbol must be a non-empty string")
    observed = _utc_datetime(result["observed_at"], "observed_at")
    if not isinstance(result["market_time"], str) or not result["market_time"]:
        raise ValueError("market_time must be a non-empty broker wall-time string")
    if _broker_wall_datetime(result["market_time"]) is None:
        raise ValueError("market_time must be a parseable broker wall-time string")
    if result["mode"] not in ALLOWED_MODES:
        raise ValueError(f"unsupported observation mode: {result['mode']!r}")
    _number(result["current_price"], "current_price")
    if not isinstance(result["quality_blocked"], bool):
        raise ValueError("quality_blocked must be boolean")
    if not isinstance(result["hypotheses"], list):
        raise ValueError("hypotheses must be a list")
    validated = [_validate_hypothesis(item) for item in result["hypotheses"]]
    ids = [item["id"] for item in validated]
    if len(ids) != len(set(ids)):
        raise ValueError("hypothesis ids must be unique within an observation")
    result["hypotheses"] = validated
    try:
        json.dumps(result["source_revision"], allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("source_revision must be JSON serializable") from exc
    return result, observed


def _event(
    state: dict[str, Any],
    events: list[dict[str, Any]],
    observation: Mapping[str, Any],
    event_type: str,
    hypothesis_id: str,
    episode: int,
    **details: Any,
) -> None:
    state["last_event_sequence"] += 1
    item = {
        "sequence": state["last_event_sequence"],
        "type": event_type,
        "symbol": observation["symbol"],
        "hypothesis_id": hypothesis_id,
        "episode": episode,
        "observed_at": observation["observed_at"],
        "market_time": observation["market_time"],
        "source_revision": copy.deepcopy(observation["source_revision"]),
        "mode": observation["mode"],
    }
    item.update(copy.deepcopy(details))
    events.append(item)


def _new_episode(
    hypothesis: Mapping[str, Any], observation: Mapping[str, Any], number: int
) -> dict[str, Any]:
    known = {
        "id",
        "kind",
        "side",
        "stage",
        "anchor",
        "invalidation",
        "local_invalidation",
        "reopened",
        "trigger_evidence_at",
        "trigger_price",
        "terminal_candidate_key",
    }
    discovered = hypothesis["stage"] in {"triggered", "confirmed"}
    episode = {
        "episode": number,
        "kind": hypothesis["kind"],
        "side": hypothesis["side"],
        "stage": hypothesis["stage"],
        "lifecycle": "confirmed" if hypothesis["stage"] == "confirmed" else "active",
        "eligible": hypothesis["stage"] == "armed",
        "operation_eligible": False,
        "first_seen": observation["observed_at"],
        "first_seen_market_time": observation["market_time"],
        "updated": observation["observed_at"],
        "triggered_at": observation["observed_at"] if discovered else None,
        "trigger_market_time": observation["market_time"] if discovered else None,
        "confirmed_at": observation["observed_at"] if hypothesis["stage"] == "confirmed" else None,
        "revoked_at": None,
        "retracted_at": None,
        "failed_at": None,
        "trigger_price": (
            hypothesis["trigger_price"]
            if discovered and hypothesis.get("trigger_price") is not None
            else observation["current_price"] if discovered else None
        ),
        "anchor": copy.deepcopy(hypothesis["anchor"]),
        "invalidation": copy.deepcopy(hypothesis["invalidation"]),
        "local_invalidation": copy.deepcopy(hypothesis.get("local_invalidation")),
        "frozen_invalidation": None,
        "frozen_local_invalidation": None,
        "terminal_candidate_key": copy.deepcopy(
            hypothesis.get("terminal_candidate_key")
        ),
        "frozen_terminal_candidate_key": (
            copy.deepcopy(hypothesis.get("terminal_candidate_key"))
            if discovered
            else None
        ),
        "trigger_classification": "historical_discovery" if discovered else None,
        "historical_discovery": discovered,
        "seen_pretrigger": not discovered,
        "trigger_evidence_at": hypothesis.get("trigger_evidence_at"),
        "suspended_from": None,
        "evidence": {
            key: copy.deepcopy(value)
            for key, value in hypothesis.items()
            if key not in known
        },
    }
    if discovered:
        episode["frozen_invalidation"] = _freeze_boundary(episode)
        episode["frozen_local_invalidation"] = _freeze_local_boundary(episode)
    return episode


def _sync_record(record: dict[str, Any]) -> None:
    current = record["episodes"][-1]
    record["current_episode"] = current["episode"]
    optional_episode_fields = {
        "trigger_market_time",
        "local_invalidation",
        "frozen_local_invalidation",
        "terminal_candidate_key",
        "frozen_terminal_candidate_key",
    }
    for key in (
        "kind",
        "side",
        "stage",
        "lifecycle",
        "eligible",
        "operation_eligible",
        "first_seen",
        "first_seen_market_time",
        "updated",
        "triggered_at",
        "trigger_market_time",
        "confirmed_at",
        "revoked_at",
        "retracted_at",
        "failed_at",
        "trigger_price",
        "anchor",
        "invalidation",
        "local_invalidation",
        "frozen_invalidation",
        "frozen_local_invalidation",
        "terminal_candidate_key",
        "frozen_terminal_candidate_key",
        "trigger_classification",
        "historical_discovery",
        "trigger_evidence_at",
        "evidence",
    ):
        value = current.get(key) if key in optional_episode_fields else current[key]
        record[key] = copy.deepcopy(value)


def _is_third_class(kind: str) -> bool:
    return kind.strip().upper() in {"B3", "S3"}


def _freeze_boundary(episode: dict[str, Any]) -> dict[str, Any]:
    """Freeze the declared invalidation boundary at trigger time.

    ``anchor`` is the structural t2/extreme and is retained as identity evidence;
    it is not necessarily the price that invalidates B1/B2-style hypotheses.
    B3/S3 keep their already-declared boundary under a distinct source label.
    """

    frozen = copy.deepcopy(episode["invalidation"])
    frozen["source"] = (
        "existing_invalidation" if _is_third_class(episode["kind"])
        else "trigger_invalidation"
    )
    return frozen


def _freeze_local_boundary(episode: Mapping[str, Any]) -> dict[str, Any] | None:
    boundary = episode.get("local_invalidation")
    if boundary is None:
        return None
    frozen = copy.deepcopy(boundary)
    frozen["source"] = "local_trigger_invalidation"
    return frozen


def _boundary_breached(current_price: float | int, boundary: Mapping[str, Any]) -> bool:
    return COMPARISONS[boundary["comparison"]](current_price, boundary["price"])


def _strictly_crossed_boundary(
    extreme_price: float | int, boundary: Mapping[str, Any]
) -> bool:
    if boundary["comparison"] in {"lt", "le"}:
        return extreme_price < boundary["price"]
    return extreme_price > boundary["price"]


def _broker_wall_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    for pattern in ("%Y.%m.%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, pattern)
        except ValueError:
            pass
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=None)


def _operation_eligibility(
    episode: Mapping[str, Any],
    hypothesis: Mapping[str, Any],
    observation: Mapping[str, Any],
) -> tuple[bool, str | None]:
    if hypothesis.get("operation_eligible") is not True:
        return False, "upstream_ineligible"
    if hypothesis.get("policy_passed") is False:
        return False, "upstream_policy_failed"
    if observation["mode"] != "live_observation":
        return False, "non_live_mode"
    evidence_at = hypothesis.get("trigger_evidence_at")
    if evidence_at is None:
        return False, "missing_trigger_evidence_time"
    evidence_time = _broker_wall_datetime(evidence_at)
    first_seen_market_time = _broker_wall_datetime(episode["first_seen_market_time"])
    observation_market_time = _broker_wall_datetime(observation["market_time"])
    if (
        evidence_time is None
        or first_seen_market_time is None
        or observation_market_time is None
    ):
        return False, "uncomparable_trigger_evidence_time"
    if evidence_time < first_seen_market_time:
        return False, "trigger_evidence_predates_episode"
    if evidence_time > observation_market_time:
        return False, "trigger_evidence_is_in_the_future"
    return True, None


def _mark_price_invalid(
    state: dict[str, Any],
    events: list[dict[str, Any]],
    observation: Mapping[str, Any],
    record: dict[str, Any],
    hypothesis: Mapping[str, Any] | None = None,
) -> bool:
    episode = record["episodes"][-1]
    after_trigger = episode["triggered_at"] is not None
    if not after_trigger and episode["invalidation"].get("active_before_trigger") is False:
        return False
    boundaries: list[tuple[str, Mapping[str, Any]]] = []
    if after_trigger and episode.get("frozen_local_invalidation") is not None:
        boundaries.append(("local", episode["frozen_local_invalidation"]))
    boundaries.append((
        "structure",
        episode["frozen_invalidation"] if after_trigger else episode["invalidation"],
    ))
    current_local = episode.get("local_invalidation")
    terminal_extreme = (
        hypothesis.get("terminal_candidate_extreme")
        if hypothesis is not None
        else None
    )
    trigger_market_time = _broker_wall_datetime(episode.get("trigger_market_time"))
    extreme_time = (
        _broker_wall_datetime(terminal_extreme.get("time"))
        if isinstance(terminal_extreme, Mapping)
        else None
    )
    extreme_crossed_frozen = (
        after_trigger
        and episode.get("frozen_local_invalidation") is not None
        and isinstance(terminal_extreme, Mapping)
        and trigger_market_time is not None
        and extreme_time is not None
        and extreme_time > trigger_market_time
        and _strictly_crossed_boundary(
            terminal_extreme["price"], episode["frozen_local_invalidation"]
        )
    )
    local_break_at = (
        current_local.get("triggered_at")
        if isinstance(current_local, Mapping)
        else None
    )
    if local_break_at is None and hypothesis is not None:
        local_break_at = hypothesis.get("broke_at")
    local_break_time = _broker_wall_datetime(local_break_at)
    observation_market_time = _broker_wall_datetime(observation["market_time"])
    same_local_boundary = (
        after_trigger
        and isinstance(current_local, Mapping)
        and episode.get("frozen_local_invalidation") is not None
        and current_local.get("price") == episode["frozen_local_invalidation"].get("price")
        and current_local.get("comparison")
        == episode["frozen_local_invalidation"].get("comparison")
    )
    path_breached = (
        same_local_boundary
        and trigger_market_time is not None
        and local_break_time is not None
        and observation_market_time is not None
        and trigger_market_time <= local_break_time <= observation_market_time
        and (
            current_local.get("triggered") is True
            or (
                hypothesis is not None
                and hypothesis.get("candidate_extreme_broken") is True
            )
        )
    ) or extreme_crossed_frozen
    breached = (
        ("local", episode["frozen_local_invalidation"])
        if path_breached
        else next((
        (scope, boundary)
        for scope, boundary in boundaries
        if _boundary_breached(observation["current_price"], boundary)
        ), None)
    )
    if breached is None:
        return False
    boundary_scope, boundary = breached
    if after_trigger:
        episode["lifecycle"] = "failed"
        episode["failed_at"] = observation["observed_at"]
        event_type = "failed"
    else:
        episode["lifecycle"] = "revoked"
        episode["revoked_at"] = observation["observed_at"]
        event_type = "revoked"
    episode["eligible"] = False
    episode["operation_eligible"] = False
    episode["updated"] = observation["observed_at"]
    _event(
        state,
        events,
        observation,
        event_type,
        record["id"],
        episode["episode"],
        reason=(
            "local_price_invalidated"
            if boundary_scope == "local"
            else "price_invalidated"
        ),
        boundary_scope=boundary_scope,
        breach_observed_by=(
            "closed_bar_path" if path_breached else "current_price"
        ),
        broke_at=(
            terminal_extreme.get("time")
            if extreme_crossed_frozen
            else local_break_at
            if path_breached
            else None
        ),
        current_price=observation["current_price"],
        boundary=boundary,
    )
    _sync_record(record)
    return True


def _suspend(
    state: dict[str, Any],
    events: list[dict[str, Any]],
    observation: Mapping[str, Any],
    record: dict[str, Any],
) -> None:
    episode = record["episodes"][-1]
    if episode["lifecycle"] in TERMINAL_LIFECYCLES:
        return
    if episode["lifecycle"] != "suspended":
        episode["suspended_from"] = episode["lifecycle"]
        episode["lifecycle"] = "suspended"
        _event(
            state,
            events,
            observation,
            "suspended",
            record["id"],
            episode["episode"],
            reason="quality_blocked",
        )
    episode["eligible"] = False
    episode["operation_eligible"] = False
    episode["updated"] = observation["observed_at"]
    _sync_record(record)


def _emit_discovery_event(
    state: dict[str, Any],
    events: list[dict[str, Any]],
    observation: Mapping[str, Any],
    record: Mapping[str, Any],
    episode: Mapping[str, Any],
) -> None:
    _event(
        state,
        events,
        observation,
        "discovered_trigger",
        record["id"],
        episode["episode"],
        historical_discovery=True,
        observed_stage=episode["stage"],
        operation_eligible=False,
    )


def _apply_present_hypothesis(
    state: dict[str, Any],
    events: list[dict[str, Any]],
    observation: Mapping[str, Any],
    record: dict[str, Any],
    hypothesis: Mapping[str, Any],
) -> None:
    episode = record["episodes"][-1]
    if episode["lifecycle"] in {"revoked", "retracted", "failed"}:
        previous_key = episode.get("terminal_candidate_key")
        incoming_key = hypothesis.get("terminal_candidate_key")
        candidate_changed = (
            previous_key is not None
            and incoming_key is not None
            and incoming_key != previous_key
        )
        if not hypothesis.get("reopened") and not candidate_changed:
            return
        episode = _new_episode(hypothesis, observation, episode["episode"] + 1)
        record["episodes"].append(episode)
        _event(
            state,
            events,
            observation,
            "reopened",
            record["id"],
            episode["episode"],
            previous_lifecycle=record["episodes"][-2]["lifecycle"],
            reason=(
                "terminal_candidate_changed"
                if candidate_changed
                else "explicit_reopen"
            ),
        )
        if episode["historical_discovery"]:
            _emit_discovery_event(state, events, observation, record, episode)
    elif episode["lifecycle"] == "suspended":
        episode["lifecycle"] = episode.get("suspended_from") or "active"
        episode["suspended_from"] = None
        _event(state, events, observation, "resumed", record["id"], episode["episode"])

    previous_key = episode.get("terminal_candidate_key")
    incoming_key = hypothesis.get("terminal_candidate_key")
    pretrigger_candidate_changed = (
        episode["triggered_at"] is None
        and previous_key is not None
        and incoming_key is not None
        and incoming_key != previous_key
    )
    if pretrigger_candidate_changed:
        episode["lifecycle"] = "revoked"
        episode["revoked_at"] = observation["observed_at"]
        episode["eligible"] = False
        episode["operation_eligible"] = False
        episode["updated"] = observation["observed_at"]
        _event(
            state,
            events,
            observation,
            "candidate_replaced",
            record["id"],
            episode["episode"],
            outcome="revoked",
            previous_terminal_candidate_key=previous_key,
            terminal_candidate_key=incoming_key,
        )
        episode = _new_episode(hypothesis, observation, episode["episode"] + 1)
        record["episodes"].append(episode)
        _event(
            state, events, observation, "first_seen", record["id"], episode["episode"]
        )
        if episode["historical_discovery"]:
            _emit_discovery_event(state, events, observation, record, episode)

    previous_stage = episode["stage"]
    incoming_stage = hypothesis["stage"]
    episode["kind"] = hypothesis["kind"]
    episode["side"] = hypothesis["side"]
    episode["anchor"] = copy.deepcopy(hypothesis["anchor"])
    episode["invalidation"] = copy.deepcopy(hypothesis["invalidation"])
    episode["local_invalidation"] = copy.deepcopy(hypothesis.get("local_invalidation"))
    if episode["triggered_at"] is None:
        episode["terminal_candidate_key"] = copy.deepcopy(incoming_key)
    known = {
        "id",
        "kind",
        "side",
        "stage",
        "anchor",
        "invalidation",
        "local_invalidation",
        "reopened",
        "trigger_evidence_at",
        "trigger_price",
        "terminal_candidate_key",
        "operation_eligible",
    }
    episode["evidence"] = {
        key: copy.deepcopy(value) for key, value in hypothesis.items() if key not in known
    }

    # A terminal break can remove the timing evidence that produced the trigger,
    # so test the frozen boundaries before treating a lower incoming stage as a
    # mere structural retraction.
    if _mark_price_invalid(state, events, observation, record, hypothesis):
        return

    if previous_stage in {"triggered", "confirmed"} and STAGE_RANK[incoming_stage] < STAGE_RANK["triggered"]:
        episode["stage"] = incoming_stage
        episode["lifecycle"] = "retracted"
        episode["retracted_at"] = observation["observed_at"]
        episode["eligible"] = False
        episode["operation_eligible"] = False
        episode["updated"] = observation["observed_at"]
        _event(
            state,
            events,
            observation,
            "retracted",
            record["id"],
            episode["episode"],
            reason="stage_revised",
            previous_stage=previous_stage,
            observed_stage=incoming_stage,
        )
        _sync_record(record)
        return

    if previous_stage == "confirmed" and incoming_stage == "triggered":
        episode["lifecycle"] = "active"
        _event(
            state,
            events,
            observation,
            "confirmation_retracted",
            record["id"],
            episode["episode"],
            confirmed_at=episode["confirmed_at"],
        )
    if previous_stage == "armed" and incoming_stage == "prewatch":
        _event(
            state,
            events,
            observation,
            "warning_retracted",
            record["id"],
            episode["episode"],
            previous_stage=previous_stage,
            observed_stage=incoming_stage,
        )
    episode["stage"] = incoming_stage
    if incoming_stage in {"setup", "prewatch", "armed"}:
        episode["seen_pretrigger"] = True
        episode["operation_eligible"] = False

    fresh_trigger = (
        incoming_stage in {"triggered", "confirmed"}
        and episode["triggered_at"] is None
    )
    if fresh_trigger:
        episode["triggered_at"] = observation["observed_at"]
        episode["trigger_market_time"] = observation["market_time"]
        episode["trigger_price"] = (
            hypothesis["trigger_price"]
            if hypothesis.get("trigger_price") is not None
            else observation["current_price"]
        )
        episode["frozen_invalidation"] = _freeze_boundary(episode)
        episode["frozen_local_invalidation"] = _freeze_local_boundary(episode)
        episode["frozen_terminal_candidate_key"] = copy.deepcopy(
            episode.get("terminal_candidate_key")
        )
        episode["trigger_evidence_at"] = hypothesis.get("trigger_evidence_at")
        operation_eligible, blocked_reason = _operation_eligibility(
            episode, hypothesis, observation
        )
        episode["trigger_classification"] = "fresh_trigger"
        episode["historical_discovery"] = False
        episode["operation_eligible"] = operation_eligible
        _event(
            state,
            events,
            observation,
            "fresh_trigger",
            record["id"],
            episode["episode"],
            trigger_price=episode["trigger_price"],
            frozen_invalidation=episode["frozen_invalidation"],
            frozen_local_invalidation=episode["frozen_local_invalidation"],
            operation_eligible=operation_eligible,
            operation_blocked_reason=blocked_reason,
        )
    elif incoming_stage in {"triggered", "confirmed"}:
        previous_operation_eligible = episode["operation_eligible"]
        if episode["trigger_classification"] == "fresh_trigger":
            operation_eligible, blocked_reason = _operation_eligibility(
                episode, hypothesis, observation
            )
        else:
            operation_eligible, blocked_reason = False, "historical_discovery"
        episode["operation_eligible"] = operation_eligible
        episode["trigger_evidence_at"] = hypothesis.get("trigger_evidence_at")
        if operation_eligible != previous_operation_eligible:
            _event(
                state,
                events,
                observation,
                "operation_eligibility_changed",
                record["id"],
                episode["episode"],
                operation_eligible=operation_eligible,
                operation_blocked_reason=blocked_reason,
            )
    if incoming_stage == "confirmed":
        if episode["confirmed_at"] is None:
            episode["confirmed_at"] = observation["observed_at"]
            _event(state, events, observation, "confirmed", record["id"], episode["episode"])
        episode["lifecycle"] = "confirmed"

    episode["updated"] = observation["observed_at"]
    episode["eligible"] = (
        episode["lifecycle"] in {"active", "confirmed"}
        and incoming_stage in {"armed", "triggered", "confirmed"}
    )
    _sync_record(record)


def reconcile_observation(
    previous_state: Mapping[str, Any] | None,
    observation: Mapping[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Reconcile one observation and return a new state plus only new events.

    The function does no I/O and never mutates either argument. Repeating the
    same ``observed_at`` and ``source_revision`` is idempotent. Older time,
    symbol changes, and mode changes are rejected so independent histories
    cannot be mixed.
    """

    current, observed_dt = _validate_observation(observation)
    if previous_state is None:
        state: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "symbol": current["symbol"],
            "last_observed_at": None,
            "last_market_time": None,
            "last_source_revision": None,
            "last_mode": current["mode"],
            "last_observation_key": None,
            "quality_blocked": False,
            "hypotheses": {},
            "last_event_sequence": 0,
            "automation_allowed": False,
        }
    else:
        state = copy.deepcopy(dict(previous_state))
        if state.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("unsupported journal state schema_version")
        if state.get("symbol") != current["symbol"]:
            raise ValueError("observation symbol does not match journal state")
        if state.get("last_mode") not in {None, current["mode"]}:
            raise ValueError("observation mode does not match journal state")
        last = state.get("last_observed_at")
        if last is not None:
            last_dt = _utc_datetime(last, "state.last_observed_at")
            if observed_dt < last_dt:
                raise ValueError("observation time moved backwards")
        last_market_time = state.get("last_market_time")
        if last_market_time is not None:
            previous_market_dt = _broker_wall_datetime(last_market_time)
            current_market_dt = _broker_wall_datetime(current["market_time"])
            if previous_market_dt is None:
                raise ValueError("state.last_market_time is not parseable")
            if current_market_dt < previous_market_dt:
                raise ValueError("market_time moved backwards")
        key = state.get("last_observation_key")
        if key == {
            "observed_at": current["observed_at"],
            "source_revision": current["source_revision"],
        }:
            return state, []

    hypotheses = state.setdefault("hypotheses", {})
    if not isinstance(hypotheses, dict):
        raise ValueError("state hypotheses must be an id mapping")
    state.setdefault("last_event_sequence", 0)
    events: list[dict[str, Any]] = []
    incoming = {item["id"]: item for item in current["hypotheses"]}

    def register(hypothesis_id: str, hypothesis: Mapping[str, Any]) -> None:
        episode = _new_episode(hypothesis, current, 1)
        record = {"id": hypothesis_id, "episodes": [episode]}
        hypotheses[hypothesis_id] = record
        _event(state, events, current, "first_seen", hypothesis_id, 1)
        if episode["historical_discovery"]:
            _emit_discovery_event(state, events, current, record, episode)
        _sync_record(record)

    # Quality is checked before every price boundary. A missing or stale quote
    # may suspend a hypothesis but can never fail or revoke it.
    if current["quality_blocked"]:
        for hypothesis_id, hypothesis in incoming.items():
            if hypothesis_id not in hypotheses:
                register(hypothesis_id, hypothesis)
            _suspend(state, events, current, hypotheses[hypothesis_id])
        for hypothesis_id in sorted(set(hypotheses).difference(incoming)):
            _suspend(state, events, current, hypotheses[hypothesis_id])
    else:
        for hypothesis_id, hypothesis in incoming.items():
            if hypothesis_id not in hypotheses:
                register(hypothesis_id, hypothesis)
            _apply_present_hypothesis(
                state, events, current, hypotheses[hypothesis_id], hypothesis
            )

        for hypothesis_id in sorted(set(hypotheses).difference(incoming)):
            record = hypotheses[hypothesis_id]
            episode = record["episodes"][-1]
            if episode["lifecycle"] in {"revoked", "retracted", "failed"}:
                continue
            if _mark_price_invalid(state, events, current, record):
                continue
            if episode["triggered_at"] is not None:
                episode["lifecycle"] = "retracted"
                episode["retracted_at"] = current["observed_at"]
                event_type = "retracted"
                details = {"reason": "structure_revised"}
            else:
                episode["lifecycle"] = "revoked"
                episode["revoked_at"] = current["observed_at"]
                event_type = "structure_revised"
                details = {"outcome": "revoked"}
            episode["eligible"] = False
            episode["operation_eligible"] = False
            episode["updated"] = current["observed_at"]
            _event(
                state,
                events,
                current,
                event_type,
                hypothesis_id,
                episode["episode"],
                **details,
            )
            _sync_record(record)

    state.update(
        {
            "last_observed_at": current["observed_at"],
            "last_market_time": current["market_time"],
            "last_source_revision": copy.deepcopy(current["source_revision"]),
            "last_mode": current["mode"],
            "last_observation_key": {
                "observed_at": current["observed_at"],
                "source_revision": copy.deepcopy(current["source_revision"]),
            },
            "quality_blocked": current["quality_blocked"],
            "automation_allowed": False,
            "latest_observation": copy.deepcopy(current),
        }
    )
    return state, events


class JsonlJournalStore:
    """Single-writer JSONL log with an atomically replaced derived state."""

    def __init__(
        self,
        event_path: str | os.PathLike[str],
        state_path: str | os.PathLike[str] | None = None,
    ):
        self.event_path = Path(event_path)
        self.state_path = (
            Path(state_path)
            if state_path is not None
            else Path(f"{self.event_path}.state.json")
        )
        self.lock_path = Path(f"{self.event_path}.lock")
        self.quarantine_path = Path(f"{self.event_path}.quarantine")

    @contextmanager
    def _single_writer(self) -> Iterator[None]:
        self.event_path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.lock_path.open("a+b")
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError(f"journal already has a writer: {self.lock_path}") from exc
            handle.seek(0)
            handle.truncate()
            handle.write(f"pid={os.getpid()}\n".encode("ascii"))
            handle.flush()
            yield
        finally:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()

    def load_state(self) -> dict[str, Any] | None:
        if not self.state_path.exists():
            return None
        with self.state_path.open("r", encoding="utf-8") as handle:
            loaded = json.load(handle)
        if not isinstance(loaded, dict):
            raise ValueError("journal state file must contain an object")
        return loaded

    def load_events(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for item in self._load_lines(repair_tail=False):
            if item.get("record_type") == "observation_transaction":
                transaction_events = item.get("events", [])
                if not isinstance(transaction_events, list):
                    raise ValueError("observation transaction has invalid events")
                events.extend(transaction_events)
            else:
                events.append(item)
        return events

    def _event_signature(self) -> tuple[int, int] | None:
        try:
            stat = self.event_path.stat()
        except FileNotFoundError:
            return None
        return stat.st_size, stat.st_mtime_ns

    def _load_lines(self, *, repair_tail: bool) -> list[dict[str, Any]]:
        if not self.event_path.exists():
            return []
        data = self.event_path.read_bytes()
        if data and not data.endswith(b"\n"):
            split = data.rfind(b"\n") + 1
            tail = data[split:]
            if not repair_tail:
                raise ValueError("journal has an unterminated tail record")
            with self.quarantine_path.open("ab") as quarantine:
                quarantine.write(
                    f"\n--- unterminated journal tail: {len(tail)} bytes ---\n".encode("ascii")
                )
                quarantine.write(tail)
                quarantine.write(b"\n")
                quarantine.flush()
                os.fsync(quarantine.fileno())
            with self.event_path.open("r+b") as handle:
                handle.truncate(split)
                handle.flush()
                os.fsync(handle.fileno())
            data = data[:split]
        items: list[dict[str, Any]] = []
        for line_number, raw_line in enumerate(data.splitlines(), start=1):
            if not raw_line.strip():
                continue
            try:
                item = json.loads(raw_line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"journal line {line_number} is invalid") from exc
            if not isinstance(item, dict):
                raise ValueError(f"journal line {line_number} must contain an object")
            items.append(item)
        return items

    def _load_transactions(self, *, repair_tail: bool = False) -> list[dict[str, Any]]:
        transactions = []
        for line_number, item in enumerate(
            self._load_lines(repair_tail=repair_tail), start=1
        ):
            if item.get("record_type") != "observation_transaction":
                continue
            if not isinstance(item.get("observation"), dict):
                raise ValueError(f"transaction line {line_number} has invalid observation")
            transactions.append(item)
        return transactions

    def _append_line_locked(self, item: Mapping[str, Any]) -> None:
        with self.event_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(item, ensure_ascii=False, sort_keys=True))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())

    def _replace_state_locked(self, state: Mapping[str, Any]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=self.state_path.parent,
                prefix=f".{self.state_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary_name = handle.name
                json.dump(state, handle, ensure_ascii=False, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_name, self.state_path)
            temporary_name = None
        finally:
            if temporary_name is not None:
                try:
                    Path(temporary_name).unlink()
                except FileNotFoundError:
                    pass

    def _recover_state_and_key_locked(
        self,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        transactions = self._load_transactions(repair_tail=True)
        if not transactions:
            return self.load_state(), None
        state: dict[str, Any] | None = None
        for transaction in transactions:
            state, _ = reconcile_observation(state, transaction["observation"])
        last = transactions[-1]["observation"]
        return state, {
            "observed_at": last["observed_at"],
            "source_revision": copy.deepcopy(last["source_revision"]),
        }

    def _recover_state_locked(self) -> dict[str, Any] | None:
        state, _ = self._recover_state_and_key_locked()
        return state

    def append_and_replace_state(
        self,
        state: Mapping[str, Any],
        events: Sequence[Mapping[str, Any]],
    ) -> None:
        """Compatibility API: flush event rows, then atomically replace state."""

        event_items = [copy.deepcopy(dict(item)) for item in events]
        state_item = copy.deepcopy(dict(state))
        json.dumps(event_items, allow_nan=False)
        json.dumps(state_item, allow_nan=False)
        with self._single_writer():
            for item in event_items:
                self._append_line_locked(item)
            self._replace_state_locked(state_item)


class NestedLiveJournal:
    """Recoverable journal facade; ``path`` is a dedicated directory."""

    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        self.store = JsonlJournalStore(
            self.path / "observations.jsonl", self.path / "state.json"
        )
        self._cache_loaded = False
        self._cached_signature: tuple[int, int] | None = None
        self._cached_state: dict[str, Any] | None = None
        self._cached_last_key: dict[str, Any] | None = None

    def observe(
        self, observation: Mapping[str, Any]
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        observation_item = copy.deepcopy(dict(observation))
        with self.store._single_writer():
            signature = self.store._event_signature()
            if self._cache_loaded and signature == self._cached_signature:
                previous = copy.deepcopy(self._cached_state)
                last_key = copy.deepcopy(self._cached_last_key)
            else:
                previous, last_key = self.store._recover_state_and_key_locked()
            state, events = reconcile_observation(previous, observation_item)
            current_key = {
                "observed_at": observation_item.get("observed_at"),
                "source_revision": copy.deepcopy(observation_item.get("source_revision")),
            }
            duplicate = last_key == current_key
            if not duplicate:
                transaction = {
                    "record_type": "observation_transaction",
                    "observation": observation_item,
                    "events": events,
                    "last_event_sequence": state["last_event_sequence"],
                }
                json.dumps(transaction, allow_nan=False)
                self.store._append_line_locked(transaction)
                last_key = current_key
            self.store._replace_state_locked(state)
            self._cached_state = copy.deepcopy(state)
            self._cached_last_key = copy.deepcopy(last_key)
            self._cached_signature = self.store._event_signature()
            self._cache_loaded = True
        return state, events


__all__ = ["JsonlJournalStore", "NestedLiveJournal", "reconcile_observation"]
