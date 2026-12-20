"""Causal ledger for L1 morphologies first visible on a continuous prefix."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence


SCHEMA_VERSION = "chan_bsp_l1_observation_summary_v1"


def _parse_time(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace(".", "-"))
    except ValueError:
        return None


def _event_ids(events: Sequence[Mapping[str, Any]]) -> list[str]:
    return sorted({
        str(event.get("event_id") or "")
        for event in events
        if str(event.get("target_level") or "").upper() == "L1"
        and str(event.get("event_id") or "")
    })


def _prior_ids(summary: Mapping[str, Any]) -> list[str] | None:
    raw = summary.get("observed_event_ids")
    if not isinstance(raw, list):
        return None
    values = [str(value or "") for value in raw]
    if any(not value for value in values) or len(values) != len(set(values)):
        return None
    return sorted(values)


def reconcile_l1_observation_summary(
    *,
    events: Sequence[Mapping[str, Any]],
    prior_summary: Mapping[str, Any] | None,
    symbol: str,
    base_level: str,
    rules_revision: str,
    as_of_root_l0_idx: int,
    latest_market_time: str,
    prefix_continuity_verified: bool,
    realtime_event_ids: Sequence[str] = (),
) -> tuple[dict[str, Any], set[str], dict[str, Any]]:
    """Build a baseline or report L1 events first seen on a proven append."""
    current_ids = _event_ids(events)
    scope = {
        "symbol": str(symbol).strip().upper(),
        "base_level": str(base_level).strip().upper(),
    }
    prior = dict(prior_summary or {})
    prior_ids = _prior_ids(prior)
    raw_tracked = prior.get("tracked_event_ids")
    prior_tracked_ids = (
        [str(value or "") for value in raw_tracked]
        if isinstance(raw_tracked, list)
        else None
    )
    tracked_contract_valid = bool(
        prior_tracked_ids is not None
        and all(prior_tracked_ids)
        and len(prior_tracked_ids) == len(set(prior_tracked_ids))
        and prior_ids is not None
        and set(prior_tracked_ids).issubset(set(prior_ids))
    ) or prior_tracked_ids == []
    prior_time = _parse_time(prior.get("latest_market_time"))
    current_time = _parse_time(latest_market_time)
    try:
        prior_root = int(prior.get("as_of_root_l0_idx"))
    except (TypeError, ValueError):
        prior_root = -1
    valid_prior = bool(
        prefix_continuity_verified
        and prior.get("schema_version") == SCHEMA_VERSION
        and prior.get("initialized") is True
        and dict(prior.get("scope") or {}) == scope
        and str(prior.get("rules_revision") or "") == str(rules_revision)
        and prior_ids is not None
        and tracked_contract_valid
        and prior_time is not None
        and current_time is not None
        and prior_time <= current_time
        and 0 <= prior_root <= int(as_of_root_l0_idx)
    )
    newly_observed = (
        set(current_ids).difference(prior_ids or [])
        if valid_prior
        else set()
    )
    observed_ids = sorted(
        set(current_ids).union(prior_ids or [])
        if valid_prior
        else set(current_ids)
    )
    current_set = set(current_ids)
    prior_tracked = set(prior_tracked_ids or [])
    tracked_ids = (
        prior_tracked.intersection(current_set).union(newly_observed)
        if valid_prior
        else current_set.intersection(str(value) for value in realtime_event_ids)
    )
    summary = {
        "schema_version": SCHEMA_VERSION,
        "initialized": True,
        "scope": scope,
        "rules_revision": str(rules_revision),
        "as_of_root_l0_idx": int(as_of_root_l0_idx),
        "latest_market_time": str(latest_market_time),
        "observed_event_ids": observed_ids,
        "tracked_event_ids": sorted(tracked_ids),
    }
    diagnostics = {
        "status": "continuous" if valid_prior else "baseline",
        "prior_summary_supplied": prior_summary is not None,
        "prefix_continuity_verified": bool(prefix_continuity_verified),
        "valid_prior_summary": valid_prior,
        "current_event_count": len(current_ids),
        "observed_event_count": len(observed_ids),
        "newly_observed_event_count": len(newly_observed),
        "newly_observed_event_ids": sorted(newly_observed),
        "tracked_event_count": len(tracked_ids),
        "tracked_event_ids": sorted(tracked_ids),
        "cold_start_backfill_blocked": not valid_prior,
    }
    return summary, tracked_ids, diagnostics


__all__ = ["SCHEMA_VERSION", "reconcile_l1_observation_summary"]
