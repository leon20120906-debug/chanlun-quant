"""P1 Stateful Snapshot Journal, Anti-Spam Deduplication & MT5 Display Adapter.

Solves Gap 5:
  - Prevents repeated desktop/Telegram alert spam when the same live setup
    persists across multiple sync cycles.
  - Emits notifications ONLY on upward stage transitions into
    ``DIVERGENCE_WARNING`` or ``TRIGGERED``. Invalidation is local only.
  - Appends compact immutable snapshots to a JSONL journal for post-hoc audit
    without ever running historical BSP back-scans.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Mapping


JOURNAL_STATE_SCHEMA = "chan_live_bsp_journal_state_v1"
_STAGE_RANK = {
    "INVALIDATED": -1,
    "WAIT_STRUCTURE": 0,
    "WATCH_ZONE": 1,
    "DIVERGENCE_WARNING": 2,
    "TRIGGERED": 3,
}
_MT5_SUPPORTED_CODES = frozenset({"1B", "1S", "2B", "2S", "3B", "3S", "2B+3B", "2S+3S"})
_PZBC_WARNINGS = {"PZBC_B": "L1", "PZBC_S": "L1", "L0_PZBC_B": "L0", "L0_PZBC_S": "L0"}


def _published_stage(primary: Mapping[str, Any]) -> str:
    stage = str(primary.get("stage") or "WAIT_STRUCTURE")
    # Older snapshots could mark a consolidation warning as internally triggered.
    if stage == "TRIGGERED" and primary.get("bsp_type") in _PZBC_WARNINGS:
        return "DIVERGENCE_WARNING"
    return stage


def _tracking_stage(candidate: Mapping[str, Any]) -> str:
    # A double bottom/top may stay on the watch list after its formal second has failed.
    if (candidate.get("bsp_type") in {"2B", "2S"}
            and candidate.get("formal_trend_bsp") is False
            and (candidate.get("anchor_evidence") or {}).get("lookback_mode") in {
                "bounded_right_edge_lesson21_double_bottom", "bounded_right_edge_lesson21_double_top"}):
        return "INVALIDATED"
    return _published_stage(candidate)


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        tmp.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _stable_anchor(bsp_type: str, anchor: Mapping[str, Any]) -> dict[str, Any]:
    """Keep setup identity stable while a live pullback changes stage or stop."""
    if bsp_type in {"1B", "1S"}:
        return {k: anchor.get(k) for k in ("leg_start", "dd", "gg", "center_count")}
    if bsp_type in {"2B", "2S"}:
        keys = ("anchor_seg_idx", "anchor_low", "anchor_high", "departure_seg_idx")
        return {key: anchor.get(key) for key in keys if anchor.get(key) is not None}
    if bsp_type in {"3B", "3S"}:
        keys = ("center_name", "zd", "zg", "leave_seg_idx")
        return {key: anchor.get(key) for key in keys if anchor.get(key) is not None}
    if bsp_type in {"2B+3B", "2S+3S"}:
        return {
            "second": _stable_anchor(bsp_type[:2], anchor.get("second") or {}),
            "third": _stable_anchor("3" + bsp_type[-1], anchor.get("third") or {}),
        }
    return dict(anchor)


def _component_tokens(bsp_type: str, side: str, anchor: Mapping[str, Any]) -> list[str]:
    pairs = [(bsp_type, anchor)]
    if bsp_type in {"2B+3B", "2S+3S"}:
        suffix = bsp_type[-1]
        pairs = [("2" + suffix, anchor.get("second") or {}), ("3" + suffix, anchor.get("third") or {})]
    return [
        json.dumps(
            {"bsp_type": code, "side": side, "anchor": _stable_anchor(code, evidence)},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        )
        for code, evidence in pairs
    ]


def _setup_identity(
    snapshot: Mapping[str, Any], expectation: Mapping[str, Any] | None = None,
) -> tuple[str, str]:
    """Return ``(setup_key, stable_24hex_id)`` for the primary live expectation."""
    symbol = str(snapshot.get("symbol") or "")
    base_level = str(snapshot.get("base_level") or "")
    primary = expectation or (snapshot.get("dimension_2_bsp_expectation") or {}).get("primary") or {}
    bsp_type = str(primary.get("bsp_type") or "WAIT")
    side = str(primary.get("side") or "neutral")
    anchor = _stable_anchor(bsp_type, primary.get("anchor_evidence") or {})
    # Losing the third on a touch does not create a new second to alert on.
    if (bsp_type in {"2B+3B", "2S+3S"}
            and ((primary.get("anchor_evidence") or {}).get("third") or {}).get("authority")
            == "verified_first_origin_center"):
        bsp_type, anchor = bsp_type[:2], anchor["second"]
    canonical = {
        "symbol": symbol,
        "base_level": base_level,
        "bsp_type": bsp_type,
        "side": side,
        "anchor": anchor,
    }
    raw = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest24 = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    setup_key = f"{symbol}|{base_level}|{bsp_type}|{digest24[:12]}"
    return setup_key, digest24


def reconcile_live_bsp_state(
    snapshot: Mapping[str, Any],
    *,
    prior_state: Mapping[str, Any] | None = None,
    journal_path: Path | None = None,
    state_path: Path | None = None,
    log_unchanged: bool = False,
    allow_alerts: bool = True,
) -> dict[str, Any]:
    """Reconcile one new live BSP snapshot against prior dedupe state.

    Returns a dict with:
      - ``state``: updated state payload to persist
      - ``transition``: ``NEW_ALERT | STAGE_UPGRADED | INVALIDATED_AFTER_ALERT | STEADY | WAIT``
      - ``emit_alert``: bool (True ONLY when a fresh alert should fire)
      - ``alert_stage``: ``warning | formal | invalidated | none``
      - ``alert_token``: deterministic dedupe token
      - ``setup_key`` / ``event_id``
    """
    prior = dict(prior_state or {})
    tracked = dict(prior.get("tracked_setups") or {})
    # Prune old setups (keep at most last 32 bounded entries)
    if len(tracked) > 32:
        ordered_keys = sorted(
            tracked.keys(),
            key=lambda k: str((tracked[k] or {}).get("last_seen_time") or ""),
        )
        for old_k in ordered_keys[:-32]:
            tracked.pop(old_k, None)

    primary = (snapshot.get("dimension_2_bsp_expectation") or {}).get("primary") or {}
    d3 = snapshot.get("dimension_3_interval_nesting") or {}
    bsp_type = str(primary.get("bsp_type") or "WAIT")
    stage = _tracking_stage(primary)
    stage_rank = _STAGE_RANK.get(stage, 0)
    as_of_time = str(snapshot.get("as_of_time") or "")
    as_of_price = snapshot.get("as_of_price")
    setup_key, event_id = _setup_identity(snapshot)

    silently_invalidated: list[str] = []
    secondary = (snapshot.get("dimension_2_bsp_expectation") or {}).get("secondary") or []
    invalidated_tokens = {
        token
        for candidate in [primary, *secondary]
        if isinstance(candidate, Mapping) and _tracking_stage(candidate) == "INVALIDATED"
        for token in _component_tokens(
            str(candidate.get("bsp_type") or "WAIT"),
            str(candidate.get("side") or "neutral"),
            candidate.get("anchor_evidence") or {},
        )
    }
    if invalidated_tokens:
        for key, value in list(tracked.items()):
            old = dict(value or {})
            if key == setup_key:
                continue
            if old.get("last_stage") == "INVALIDATED" or int(old.get("max_alerted_rank", 0)) < 2:
                continue
            if not invalidated_tokens.intersection(old.get("component_tokens") or []):
                continue
            old.update(
                last_stage="INVALIDATED", last_seen_time=as_of_time,
                last_price=as_of_price, invalidation_alerted=True,
            )
            tracked[key] = old
            silently_invalidated.append(key)

    prev_entry = dict(tracked.get(setup_key) or {})
    prev_stage = str(prev_entry.get("last_stage") or "")
    prev_max_alert_rank = int(prev_entry.get("max_alerted_rank", 0))

    emit_alert = False
    alert_stage = "none"
    transition = "WAIT"

    if stage == "INVALIDATED":
        if prev_max_alert_rank >= 2 and prev_stage != "INVALIDATED":
            transition = "INVALIDATED_AFTER_ALERT"
            prev_entry["invalidation_alerted"] = True
            silently_invalidated.append(setup_key)
        else:
            transition = "STEADY"
    elif bsp_type == "WAIT" or stage_rank <= 1:
        transition = "STEADY" if prev_stage == stage else "WAIT"
    elif stage_rank >= 2:
        if stage_rank > prev_max_alert_rank:
            emit_alert = True
            alert_stage = "formal" if stage == "TRIGGERED" else "warning"
            transition = "STAGE_UPGRADED" if prev_max_alert_rank >= 2 else "NEW_ALERT"
            prev_max_alert_rank = stage_rank
        else:
            transition = "STEADY"

    if not allow_alerts and emit_alert:
        # Remember the stage, but never turn a restart/backfill into an alert.
        emit_alert = False
        alert_stage = "none"
        transition = "BASELINED_SILENTLY"

    alert_token = hashlib.sha256(
        f"{setup_key}|{stage}|{alert_stage}".encode("utf-8")
    ).hexdigest()[:24]

    entry = {
        "setup_key": setup_key,
        "event_id": event_id,
        "bsp_type": bsp_type,
        "side": str(primary.get("side") or "neutral"),
        "first_seen_time": str(prev_entry.get("first_seen_time") or as_of_time),
        "last_seen_time": as_of_time,
        "last_price": as_of_price,
        "last_stage": stage,
        "max_alerted_rank": prev_max_alert_rank,
        "invalidation_alerted": bool(prev_entry.get("invalidation_alerted", False)),
        "alert_token": alert_token,
        "headline_cn": str(primary.get("headline_cn") or ""),
        "invalidation_price": primary.get("invalidation_price"),
        "component_tokens": _component_tokens(
            bsp_type, str(primary.get("side") or "neutral"), primary.get("anchor_evidence") or {},
        ),
    }
    tracked[setup_key] = entry

    new_state = {
        "schema_version": JOURNAL_STATE_SCHEMA,
        "symbol": str(snapshot.get("symbol") or ""),
        "base_level": str(snapshot.get("base_level") or ""),
        "last_as_of_time": as_of_time,
        "last_setup_key": setup_key,
        "last_stage": stage,
        "tracked_setups": tracked,
    }

    if state_path is not None:
        _atomic_write_json(state_path, new_state)

    should_log = bool(
        log_unchanged
        or silently_invalidated
        or emit_alert
        or prev_stage != stage
        or prior.get("last_setup_key") != setup_key
    )
    if journal_path is not None and should_log:
        journal_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "as_of_time": as_of_time,
            "as_of_price": as_of_price,
            "symbol": str(snapshot.get("symbol") or ""),
            "base_level": str(snapshot.get("base_level") or ""),
            "setup_key": setup_key,
            "bsp_type": bsp_type,
            "side": str(primary.get("side") or "neutral"),
            "stage": stage,
            "stage_cn": str(primary.get("stage_cn") or ""),
            "transition": transition,
            "silently_invalidated_setup_keys": silently_invalidated,
            "emit_alert": emit_alert,
            "alert_stage": alert_stage,
            "nesting_passed": int(d3.get("passed_steps") or 0),
            "nesting_total": int(d3.get("total_steps") or 5),
            "gate_mode": str(d3.get("nesting_gate_mode") or ""),
            "invalidation_price": primary.get("invalidation_price"),
            "headline_cn": str(primary.get("headline_cn") or ""),
        }
        with journal_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    return {
        "state": new_state,
        "transition": transition,
        "emit_alert": emit_alert,
        "alert_stage": alert_stage,
        "alert_token": alert_token,
        "setup_key": setup_key,
        "event_id": event_id,
        "silently_invalidated_setup_keys": silently_invalidated,
    }


def _normalize_mt5_time(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text.replace(".", "-")[:19]


def project_live_snapshot_to_mt5_lanes(
    snapshot: Mapping[str, Any],
    *,
    reconciled: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project a live 3-dimension snapshot into MT5 ``fractal_bsp_v1`` lanes + HUD panel.

    - Maps standard formal codes (1B/1S/2B/2S/3B/3S/2B+3B/2S+3S) at ``TRIGGERED``
      into ``markers``, ``DIVERGENCE_WARNING`` into ``warning_markers``, and
      ``WATCH_ZONE`` into ``near_markers``.
    - Maps non-trend consolidation divergence (``PZBC_B`` / ``PZBC_S``) into
      ``warning_markers`` (never formal ``markers``) with explicit label, while
      always emitting the complete ``live_bsp_panel`` for the MQL5 chart HUD!
    """
    d1 = snapshot.get("dimension_1_trend_state") or {}
    d2 = snapshot.get("dimension_2_bsp_expectation") or {}
    d3 = snapshot.get("dimension_3_interval_nesting") or {}
    primary = d2.get("primary") or {}
    steps = list(d3.get("steps") or [])

    bsp_type = str(primary.get("bsp_type") or "WAIT")
    side = str(primary.get("side") or "neutral")
    stage = _published_stage(primary)
    as_of_time = _normalize_mt5_time(snapshot.get("as_of_time"))
    as_of_price = snapshot.get("as_of_price")

    _, event_id = _setup_identity(snapshot)
    alert_token = str((reconciled or {}).get("alert_token") or event_id)
    emit_alert = bool((reconciled or {}).get("emit_alert", False))

    # Extract fractal confirmation time & price from Step 5 if available
    step5_ev = (steps[4].get("evidence") or {}) if len(steps) >= 5 else {}
    frac = step5_ev.get("matched_fractal") or {}
    frac_time = _normalize_mt5_time(frac.get("formed_at_time") or as_of_time)
    frac_price = frac.get("price") if frac.get("price") is not None else as_of_price
    if frac_time and as_of_time and frac_time > as_of_time:
        frac_time = as_of_time

    markers: list[dict[str, Any]] = []
    warning_markers: list[dict[str, Any]] = []
    near_markers: list[dict[str, Any]] = []

    valid_price = isinstance(as_of_price, (int, float)) and float(as_of_price) > 0
    valid_frac_price = isinstance(frac_price, (int, float)) and float(frac_price) > 0

    if side in {"buy", "sell"} and as_of_time and valid_price and valid_frac_price:
        is_formal_code = bsp_type in _MT5_SUPPORTED_CODES and bool(primary.get("formal_trend_bsp", False))

        if stage == "TRIGGERED" and is_formal_code:
            markers.append(
                {
                    "event_id": event_id,
                    "bsp_code": bsp_type,
                    "side": side,
                    "target_level": "L1",
                    "state": "TRIGGERED",
                    "status": "ACTIVE",
                    "formal_bsp": True,
                    "formal_completion": False,
                    "execution_allowed": False,
                    "event_time": frac_time or as_of_time,
                    "fractal_confirmation_time": frac_time or as_of_time,
                    "evidence_confirmation_time": as_of_time,
                    "confirmation_time": as_of_time,
                    "signal_time": as_of_time,
                    "event_price": float(frac_price),
                    "signal_price": float(as_of_price),
                    "alert_eligible": emit_alert,
                    "alert_token": alert_token,
                    "headline_cn": str(primary.get("headline_cn") or ""),
                    "invalidation_price": primary.get("invalidation_price"),
                }
            )
        elif stage == "DIVERGENCE_WARNING" and (
            is_formal_code or bsp_type in _PZBC_WARNINGS or (
                bsp_type in _MT5_SUPPORTED_CODES and (primary.get("anchor_evidence") or {}).get("current_return")
                and d3.get("nesting_gate_mode") == "current_return_observation")
        ):
            warning_markers.append(
                {
                    "event_id": event_id,
                    "bsp_code": bsp_type,
                    "display_code": bsp_type,
                    "side": side,
                    "target_level": _PZBC_WARNINGS.get(bsp_type, "L1"),
                    "state": "WARNING",
                    "status": "ACTIVE",
                    "formal_bsp": False,
                    "revocable": True,
                    "formal_completion": False,
                    "execution_allowed": False,
                    "event_time": frac_time or as_of_time,
                    "evidence_time": frac_time or as_of_time,
                    "signal_time": as_of_time,
                    "event_price": float(frac_price),
                    "signal_price": float(as_of_price),
                    "warning_reason": str(primary.get("stage_cn") or primary.get("headline_cn") or f"{bsp_type}_divergence_warning"),
                    "alert_eligible": emit_alert,
                    "alert_token": alert_token,
                    "headline_cn": str(primary.get("headline_cn") or ""),
                    "invalidation_price": primary.get("invalidation_price"),
                }
            )
        elif stage == "WATCH_ZONE" and is_formal_code:
            missing_steps = [
                f"第{st.get('step')}层({st.get('level')}): {st.get('title_cn')}"
                for st in steps
                if st.get("status") not in {"PASS"}
            ] or ["等待次级别背驰与底/顶分型确认"]
            near_markers.append(
                {
                    "event_id": event_id,
                    "bsp_code": bsp_type,
                    "side": side,
                    "target_level": "L1",
                    "state": "NEAR",
                    "status": "ACTIVE",
                    "formal_bsp": False,
                    "formal_completion": False,
                    "execution_allowed": False,
                    "event_time": as_of_time,
                    "signal_time": as_of_time,
                    "event_price": float(as_of_price),
                    "signal_price": float(as_of_price),
                    "missing_confirmation": missing_steps,
                    "headline_cn": str(primary.get("headline_cn") or ""),
                    "invalidation_price": primary.get("invalidation_price"),
                }
            )

    l2 = d1.get("l2") or {}
    l1 = d1.get("l1") or {}
    l0 = d1.get("l0") or {}
    l0_struct = l0.get("l0_structure") or {}

    live_bsp_panel = {
        "as_of_time": as_of_time,
        "as_of_price": as_of_price,
        "trend_l2_cn": f"{l2.get('regime_cn', '-')}/{l2.get('phase_cn', '-')}",
        "trend_l1_cn": f"{l1.get('regime_cn', '-')}({l1.get('price_position_cn', '-')})",
        "trend_l0_cn": str(l0_struct.get("regime_cn") or f"{l0.get('l0_count_inside_current_l1', 0)}根L0"),
        "bsp_type": bsp_type,
        "side": side,
        "stage": stage,
        "stage_cn": str(primary.get("stage_cn") or d3.get("final_stage_cn") or stage),
        "headline_cn": str(primary.get("headline_cn") or ""),
        "invalidation_price": primary.get("invalidation_price"),
        "invalidation_rule_cn": str(primary.get("invalidation_rule_cn") or ""),
        "nesting_progress": f"{int(d3.get('passed_steps') or 0)}/{int(d3.get('total_steps') or 5)}",
        "nesting_steps_brief": " | ".join(
            f"{st.get('step')}:{st.get('status')}" for st in steps
        ),
    }

    return {
        "markers": markers,
        "warning_markers": warning_markers,
        "near_markers": near_markers,
        "live_bsp_panel": live_bsp_panel,
    }
