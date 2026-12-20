"""Persistent causal observation for the local stock workbench, without sending."""
from __future__ import annotations

import hashlib
import json
import calendar
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence

from chan_bsp.events import BSP_RULES_REVISION
from chan_bsp.online import OnlineBspOrchestrator
from chan_bsp.online.orchestrator import current_observation_signals

from .workbench import _json_text, _read_json, atomic_write, expected_closed_bar


def _paths(symbol: str, config: Mapping[str, Any]) -> tuple[Path, Path]:
    root = Path(config["state_root"]) / symbol.replace(".", "_")
    return root / "online.json", root / "prefix.json"


def _invalidate_stock_observation(observer: OnlineBspOrchestrator, *, reason: str) -> OnlineBspOrchestrator:
    """Retire both anchor ledgers durably at this stock-only boundary."""
    observer.invalidate_nonadvancing_observation(reason=reason)
    state_path = observer.state_path
    if state_path is None:
        raise ValueError("stock_observer_requires_persistent_state")
    # Read the just-persisted full state, not snapshot(), which omits terminal
    # setups. Preserve its journal and terminal identities on the round trip.
    state = json.loads(state_path.read_text(encoding="utf-8"))
    for row in state.get("realtime_first_class_anchor_ledger") or []:
        if (str(row.get("state") or row.get("status") or "ACTIVE") == "ACTIVE"
                or str(row.get("status") or row.get("state") or "ACTIVE") == "ACTIVE"):
            row.update(state="SUPERSEDED", status="SUPERSEDED", supersede_reason=reason)
    atomic_write(state_path, _json_text(state))
    return OnlineBspOrchestrator(symbol=observer.symbol, base_level="5M", state_path=state_path)


def _active_anchors(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows
            if str(row.get("state") or row.get("status") or "ACTIVE") == "ACTIVE"
            and str(row.get("status") or row.get("state") or "ACTIVE") == "ACTIVE"]


def block_live(symbol: str, config: Mapping[str, Any], reason: str) -> None:
    state_path, _ = _paths(symbol, config)
    observer = OnlineBspOrchestrator(symbol=symbol, base_level="5M", state_path=state_path)
    _invalidate_stock_observation(observer, reason=reason)


def observe_live(*, symbol: str, rows: Sequence[Mapping[str, Any]],
                 event_bundle: Mapping[str, Any], config: Mapping[str, Any],
                 algorithm_revision: str, now: datetime, fresh: bool,
                 structure_bundle: Mapping[str, Any] | None = None,
                 formal_l1_candidates: Sequence[Mapping[str, Any]] | None = None,
                 strategy_revision: str | None = None,
                 replay: bool = False) -> dict[str, Any]:
    state_path, prefix_path = _paths(symbol, config)
    observer = OnlineBspOrchestrator(symbol=symbol, base_level="5M", state_path=state_path)
    previous = _read_json(prefix_path)
    old_state = observer.snapshot()
    row_hashes = {str(row["time"]): hashlib.sha256(json.dumps(dict(row), sort_keys=True).encode()).hexdigest() for row in rows}
    last_time = str(rows[-1]["closed_at"])
    revision = f"{strategy_revision or algorithm_revision}:{BSP_RULES_REVISION}"
    same = previous.get("row_hashes") == row_hashes and previous.get("revision") == revision
    if not fresh and not replay:
        _invalidate_stock_observation(observer, reason="stale_or_historical_market_data")
        return {"status": "blocked", "reason": "stale_or_historical_market_data", "confirmed": [], "outbox": []}
    if same:
        old_state["current_decision"] = {"emitted": False, "signal": None}
        old_state["current_signals"] = []
        return {"status": "unchanged", "reason": "same_closed_prefix", "confirmed": [], "outbox": [],
                "snapshot": old_state}
    last_clock = old_state.get("last_clock") or {}
    barrier = ""
    old_hashes = previous.get("row_hashes") or {}
    overlap = set(old_hashes) & set(row_hashes)
    if previous:
        if previous.get("revision") != revision:
            barrier = "strategy_revision_changed"
        elif not overlap or any(old_hashes[key] != row_hashes[key] for key in overlap):
            barrier = "input_history_revised"
        elif previous.get("last_time") not in row_hashes:
            barrier = "previous_prefix_missing"
        else:
            appended = [key for key in row_hashes if key > str(previous.get("last_time"))]
            expected_previous = expected_closed_bar(datetime.fromisoformat(last_time) - timedelta(seconds=1), config.get("calendar_path"))
            if len(appended) != 1 or expected_previous is None or expected_previous.isoformat(sep=" ") != previous.get("last_time"):
                barrier = "closed_prefix_gap"
    if barrier:
        observer = _invalidate_stock_observation(observer, reason=barrier)
        old_state = observer.snapshot()
    # Same-bar revisions cannot consume a fabricated clock. A later real bar
    # recovers through the observer's persistent warmup barrier.
    if last_clock and last_time <= str(last_clock.get("as_of_bar_close_time", "")):
        if not barrier:
            _invalidate_stock_observation(observer, reason="nonadvancing_prefix")
        atomic_write(prefix_path, _json_text({"row_hashes": row_hashes, "last_time": last_time, "revision": revision}))
        return {"status": "blocked", "reason": barrier or "nonadvancing_prefix", "confirmed": [], "outbox": []}
    bundle = dict(event_bundle)
    # Rebuild only the signal projection with prior persisted anchors. The
    # stock snapshot API intentionally rejects caller-provided anchor ledgers.
    if structure_bundle is not None and formal_l1_candidates is None:
        from chan_bsp.bundle import build_official_bsp_event_bundle
        contract = dict(structure_bundle.get("contract_validation") or {})
        bundle = build_official_bsp_event_bundle(
            bundle=structure_bundle, symbol=symbol, base_level="5M", klines=rows,
            expire_minutes=int(config.get("bsp_expire_minutes", 30)),
            contract_validation=contract, bundle_revision=str(contract.get("bundle_revision") or ""),
            first_class_anchor_ledger=_active_anchors(old_state.get("realtime_first_class_anchor_ledger") or []),
            l0_trend_turn_anchor_ledger=_active_anchors(old_state.get("realtime_l0_trend_turn_anchor_ledger") or []),
            prior_trade_opportunities=old_state.get("outbox") or [])
    verified_formal: list[dict[str, Any]] = []
    if formal_l1_candidates is not None:
        if structure_bundle is None:
            raise ValueError("formal L1 workbench candidates require the authoritative structure bundle")
        from .l1_daily_signals import l1_formal_candidate_verified

        for raw in formal_l1_candidates:
            if not isinstance(raw, Mapping) or not l1_formal_candidate_verified(
                raw, bundle=structure_bundle
            ):
                raise ValueError("workbench formal L1 candidate failed internal pen/fractal verification")
            source = raw.get("source_event")
            if not isinstance(source, Mapping):
                raise ValueError("workbench formal L1 candidate source event missing")
            verified_formal.append(deepcopy(dict(raw)))
        bundle["events"] = [
            deepcopy(dict(candidate["source_event"])) for candidate in verified_formal
        ]
        # The revocable early-warning lane is evaluated separately by the
        # shared endpoint_warning detector. Generic prospective events must
        # never regain notification authority here.
        bundle["prospective_tail_setups"] = []
    else:
        for key in ("events", "prospective_tail_setups"):
            bundle[key] = [dict(event) for event in bundle.get(key, []) if str(event.get("target_level", "")).upper() == "L1"]
    clock = {"as_of_bar_seq": calendar.timegm(datetime.fromisoformat(last_time).timetuple()),
             "as_of_bar_close_time": last_time, "generation_seq": int(last_clock.get("generation_seq", 0)) + 1,
             "snapshot_revision": str(bundle.get("snapshot_revision") or ""), "rules_revision": BSP_RULES_REVISION}
    warmup = not previous or bool(barrier) or bool(old_state.get("pending_blocked_gap_recovery"))
    try:
        snapshot = observer.observe(event_bundle=bundle, clock=clock, warmup=warmup)
    except Exception as exc:
        _invalidate_stock_observation(observer, reason=f"official_observation_rejected: {exc}")
        raise
    atomic_write(prefix_path, _json_text({"row_hashes": row_hashes, "last_time": last_time, "revision": revision}))
    confirmed = current_observation_signals(snapshot)
    formal_by_event = {
        (str(candidate.get("event_id") or ""), str(candidate.get("event_revision") or "")): candidate
        for candidate in verified_formal
    }
    if formal_l1_candidates is not None:
        enriched = []
        for signal in confirmed:
            key = (str(signal.get("event_id") or ""), str(signal.get("event_revision") or ""))
            candidate = formal_by_event.get(key)
            if candidate is None:
                raise ValueError("online signal is not bound to a verified formal L1 candidate")
            enriched.append({
                **dict(signal),
                "formal_confirmation_gate": {
                    "schema_version": "a_share_l1_internal_pen_fractal_gate_v1",
                    "verified": True,
                    "candidate_revision": candidate.get("candidate_revision"),
                    "confirmation_time": candidate.get("confirmation_time"),
                    "fractal_confirmation_time": candidate.get("fractal_confirmation_time"),
                    "evidence_confirmation_time": candidate.get("evidence_confirmation_time"),
                    "internal_termination_proof": deepcopy(
                        dict(candidate.get("internal_termination_proof") or {})
                    ),
                },
            })
        confirmed = enriched
    return {"status": "warmup" if warmup else "observing", "reason": barrier or "closed_prefix_observed",
            "confirmed": confirmed, "outbox": confirmed, "snapshot": snapshot,
            "clock": clock, "replay": replay, "target_level": "L1",
            "formal_candidate_count": len(verified_formal)}
