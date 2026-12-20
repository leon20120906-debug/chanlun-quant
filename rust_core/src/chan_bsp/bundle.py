"""Build the official current-prefix BSP event and trading-signal bundle."""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import datetime
from typing import Any, Mapping, Sequence

from .events import BSP_RULES_REVISION, bsp_event_revision, business_revision_payload
from .trade_opportunities import (
    bind_trade_opportunity_evidence,
    paired_opportunity_id,
    same_trade_return,
    trade_opportunity_candidates,
)
from .execution_policy import current_execution_policy, ea_export_authorized
from .first_class import detect_consolidation_divergence_events, detect_first_class_events
from .market_structure_snapshot import build_current_l1_structure_snapshot
from .promoter import promote_with_locator_confirmation
from .online.observation_summary import reconcile_l1_observation_summary
from .second_class import detect_second_class_events
from .third_class import detect_third_class_events
from .triggering import trigger_confirmed_bsp_event
from .online.l0_trend_turn_anchor import (
    ANCHOR_KIND as L0_TURN_ANCHOR_KIND,
    build_realtime_l0_trend_turn_anchor_candidates,
    validate_realtime_l0_trend_turn_anchor_current_structure,
)


def _canonical_revision(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _trade_system_contract() -> dict[str, Any]:
    return {
        "target_level": "L1",
        "locator_level": "L0",
        "trend_context_level": "L2",
        "risk_context_levels": ["L3", "L4"],
    }


def _segments(levels: Mapping[str, Any], level: str) -> list[dict[str, Any]]:
    payload = levels.get(level) or {}
    rows = payload.get("segments") if isinstance(payload, Mapping) else []
    return [dict(row) for row in (rows or []) if isinstance(row, Mapping)]


def _roots(row: Mapping[str, Any]) -> list[int]:
    try:
        return [int(value) for value in (row.get("source_root_l0_segment_indices") or [])]
    except (TypeError, ValueError):
        return []


def _parse_time(value: Any) -> datetime | None:
    text = str(value or "").strip().replace("T", " ").replace("Z", "")
    try:
        return datetime.fromisoformat(text[:19].replace(".", "-"))
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y.%m.%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y.%m.%d %H:%M"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _market_time(rows: Sequence[Mapping[str, Any]]) -> tuple[str, datetime | None]:
    candidates = []
    for row in rows:
        text = str(row.get("time") or row.get("datetime") or row.get("timestamp") or "")
        parsed = _parse_time(text)
        if parsed is not None:
            candidates.append((parsed, text))
    if not candidates:
        return "", None
    parsed, text = max(candidates, key=lambda item: item[0])
    return text, parsed


def _critical_root_l0_indices(event: Mapping[str, Any]) -> list[int]:
    critical = event.get("critical_leg")
    critical_map = dict(critical) if isinstance(critical, Mapping) else {}
    try:
        return [
            int(value)
            for value in (
                critical_map.get("root_l0_segment_indices")
                or event.get("target_critical_leg_root_l0_range")
                or []
            )
        ]
    except (TypeError, ValueError):
        return []


def _is_historical_morphology_event(
    event: Mapping[str, Any], *, current_root_l0_idx: int
) -> bool:
    roots = _critical_root_l0_indices(event)
    return bool(roots and max(roots) < int(current_root_l0_idx))


def _as_historical_morphology_event(
    event: Mapping[str, Any],
) -> dict[str, Any]:
    """Freeze shape facts without importing realtime interval-nesting claims."""
    result = deepcopy(dict(event))
    result["analysis_lane"] = "historical_morphology"
    result["analysis_state"] = result["state"] = "MORPHOLOGY_CONFIRMED"
    result["formal_bsp"] = True
    result["is_prospective"] = False
    result["historical_morphology"] = {
        "status": "CONFIRMED",
        "requires_interval_nesting": False,
        "execution_claimed": False,
    }
    if str(result.get("bsp_family") or "") == "second":
        anchor = dict(result.get("anchor_first_event") or {})
        anchor["analysis_lane"] = "historical_morphology"
        anchor["analysis_state"] = "MORPHOLOGY_CONFIRMED"
        anchor["readiness"] = {
            "status": "MORPHOLOGY_CONFIRMED",
            "blocker": "",
        }
        result["anchor_first_event"] = anchor
    result["interval_nesting"] = {
        "status": "NOT_REQUIRED",
        "reason": "historical_morphology_is_classified_on_target_level_shape",
        "ready_for_confirmation": False,
    }
    result["confirmation_path"] = []
    result["readiness"] = {
        "status": "MORPHOLOGY_CONFIRMED",
        "blocker": "",
    }
    result["actionability"] = {
        "status": "HISTORICAL_ANALYSIS_ONLY",
        "reason": "historical_shape_is_not_a_realtime_entry",
    }
    result["trigger"] = {
        "status": "NOT_APPLICABLE",
        "reason": "historical_morphology_is_not_backfilled_as_realtime_trigger",
    }
    result["delivery"] = {
        "status": "BLOCKED",
        "reason": "historical_morphology_is_not_deliverable",
    }
    result["event_revision"] = bsp_event_revision(result)
    return result


def _as_current_growth_candidate(
    event: Mapping[str, Any],
) -> dict[str, Any]:
    result = deepcopy(dict(event))
    result["analysis_lane"] = "current_growth"
    result["formal_bsp"] = False
    result["is_prospective"] = False
    result["event_revision"] = bsp_event_revision(result)
    return result


def _eligible_first_anchor(event: Mapping[str, Any]) -> bool:
    locator = dict(event.get("locator_confirmation") or {})
    as_of = dict(event.get("as_of") or {})
    readiness = dict(event.get("readiness") or {})
    return bool(
        str(event.get("bsp_family") or "") == "first"
        and str(event.get("analysis_state") or "") in {"NESTING_CONFIRMED", "TRIGGERED"}
        and str(locator.get("status") or "") == "CONFIRMED"
        and (
            locator.get("is_current_snapshot_tail") is True
            or locator.get("is_current_observation") is True
        )
        and as_of.get("verified") is True
        and str(readiness.get("status") or "") == "NESTING_CONFIRMED"
        and str(dict(event.get("revisions") or {}).get("bsp_rules_revision") or "") == BSP_RULES_REVISION
        and str(event.get("event_id") or "")
        and str(event.get("event_revision") or "") == bsp_event_revision(event)
    )


def _merge_confirmed_first_anchor_ledger(
    prior_ledger: Sequence[Mapping[str, Any]],
    current_first_events: Sequence[Mapping[str, Any]] = (),
    *,
    symbol: str | None = None,
    base_level: str | None = None,
) -> list[dict[str, Any]]:
    """Validate the persisted realtime first-class ledger.

    ``current_first_events`` is retained only for source compatibility.  A
    current-prefix event is not proof that it was observed and emitted in real
    time, so it must never seed second-class detection.
    """
    del current_first_events
    by_id: dict[str, dict[str, Any]] = {}
    for raw in prior_ledger:
        record = dict(raw)
        event = dict(record.get("event") or {})
        record_rules_revision = str(
            dict(record.get("revisions") or {}).get("bsp_rules_revision") or ""
        )
        event_scope = dict(event.get("scope") or {})
        record_scope = dict(record.get("scope") or {})
        event_symbol = str(event.get("symbol") or event_scope.get("symbol") or "").strip().upper()
        event_base = str(event.get("base_level") or event_scope.get("base_level") or "").strip().upper()
        record_symbol = str(record_scope.get("symbol") or "").strip().upper()
        record_base = str(record_scope.get("base_level") or "").strip().upper()
        expected_symbol = str(symbol or "").strip().upper()
        expected_base = str(base_level or "").strip().upper()
        scope_mismatch = bool(
            not event_symbol
            or not event_base
            or not record_symbol
            or not record_base
            or record_symbol != event_symbol
            or record_base != event_base
            or (expected_symbol and event_symbol != expected_symbol)
            or (expected_base and event_base != expected_base)
        )
        if (
            str(record.get("schema_version") or "") != "realtime_first_class_anchor_v1"
            or record.get("is_backfilled") is not False
            or str(record.get("state") or "").upper() != "ACTIVE"
            or str(record.get("status") or "").upper() != "ACTIVE"
            or record_rules_revision != BSP_RULES_REVISION
            or not str(record.get("signal_id") or "")
            or not str(record.get("signal_time") or "")
            or str(record.get("signal_time") or "")
            != str(record.get("decision_cutoff_time") or "")
            or str(record.get("event_id") or "") != str(event.get("event_id") or "")
            or str(record.get("event_revision") or "")
            != str(event.get("event_revision") or "")
            or scope_mismatch
            or not _eligible_first_anchor(event)
        ):
            continue
        by_id[str(event["event_id"])] = event
    return sorted(
        by_id.values(),
        key=lambda event: (
            int(dict(event.get("as_of") or {}).get("root_l0_idx") or -1),
            str(event.get("event_id") or ""),
        ),
    )


def _classify_trigger_freshness(
    events: list[dict[str, Any]], latest_market_time: str,
    latest_market_dt: datetime | None, expiry: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    triggered = [event for event in events if str(event.get("analysis_state") or "") == "TRIGGERED"]
    actionable: list[dict[str, Any]] = []
    local_audit_fresh: list[dict[str, Any]] = []
    for event in triggered:
        triggered_at = str(dict(event.get("trigger") or {}).get("triggered_at") or "")
        triggered_dt = _parse_time(triggered_at)
        age_minutes = (
            (latest_market_dt - triggered_dt).total_seconds() / 60.0
            if latest_market_dt is not None and triggered_dt is not None
            else None
        )
        fresh = age_minutes is not None and 0.0 <= age_minutes <= expiry
        event["freshness"] = {
            "fresh": fresh,
            "age_minutes": round(age_minutes, 6) if age_minutes is not None else None,
            "expire_minutes": expiry,
            "latest_market_time": latest_market_time,
        }
        authorization = dict(event.get("execution_authorization") or {})
        if fresh and authorization.get("ea_export_allowed") is True:
            event["actionability"] = {
                "status": "ACTIVE",
                "reason": "confirmed_fresh_and_execution_authorized",
            }
            actionable.append(event)
        elif fresh:
            event["actionability"] = {
                "status": "LOCAL_AUDIT_ONLY",
                "reason": "fresh_structural_trigger_execution_blocked",
            }
            event["delivery"] = {
                "status": "LOCAL_AUDIT_PENDING",
                "idempotency_key": str(event.get("event_id") or ""),
                "ea_export_allowed": False,
            }
            local_audit_fresh.append(event)
        else:
            event["actionability"] = {"status": "EXPIRED", "reason": "missing_market_clock_or_signal_expired"}
            event["delivery"] = {"status": "BLOCKED", "reason": "signal_not_fresh"}
        event["event_revision"] = bsp_event_revision(event)
    return triggered, actionable, local_audit_fresh


def build_official_bsp_event_bundle(
    *,
    bundle: Mapping[str, Any],
    symbol: str,
    base_level: str,
    klines: Sequence[Mapping[str, Any]],
    expire_minutes: int = 30,
    contract_validation: Mapping[str, Any] | None = None,
    first_class_anchor_ledger: Sequence[Mapping[str, Any]] | None = None,
    l0_trend_turn_anchor_ledger: Sequence[Mapping[str, Any]] | None = None,
    prior_trade_opportunities: Sequence[Mapping[str, Any]] = (),
    macd_rows: Sequence[Mapping[str, Any]] | None = None,
    bundle_revision: str | None = None,
    terminal_source: Mapping[str, Any] | None = None,
    current_l1_candidates_only: bool = False,
    _stroke_terminal_source: Mapping[str, Any] | None = None,
    prior_l1_observation_summary: Mapping[str, Any] | None = None,
    observation_prefix_continuity_verified: bool = False,
) -> dict[str, Any]:
    """Analyze the committed official snapshot without falling back to legacy BSP."""
    input_validation = dict(contract_validation or {})
    # A compact signal view may intentionally omit heavyweight audit graphs.
    # Its caller supplies the already validated full-bundle revision so the
    # contract identity remains exactly the same as the full event path.
    current_bundle_revision = str(bundle_revision or _canonical_revision(bundle))
    if (
        input_validation.get("passed") is not True
        or str(input_validation.get("bundle_revision") or "") != current_bundle_revision
    ):
        return {
            "schema_version": "chan_bsp_events_v1",
            "trade_system": _trade_system_contract(),
            "status": "unavailable",
            "reason": "official_sidepath_contract_not_verified",
            "input_validation": input_validation,
            "current_bundle_revision": current_bundle_revision,
            "events": [],
            "triggered_events": [],
        }
    levels = bundle.get("levels") or {}
    centers_by_level = bundle.get("centers_by_level") or {}
    if not isinstance(levels, Mapping) or not isinstance(centers_by_level, Mapping):
        return {"schema_version": "chan_bsp_events_v1", "trade_system": _trade_system_contract(), "status": "unavailable", "reason": "official_levels_or_centers_missing", "events": [], "triggered_events": []}
    l0 = _segments(levels, "L0")
    all_l0_roots = [root for row in l0 for root in _roots(row)]
    if not all_l0_roots or len(all_l0_roots) != len(set(all_l0_roots)):
        return {"schema_version": "chan_bsp_events_v1", "trade_system": _trade_system_contract(), "status": "unavailable", "reason": "invalid_l0_root_snapshot", "events": [], "triggered_events": []}
    cutoff = max(all_l0_roots)
    snapshot_revision = _canonical_revision(
        business_revision_payload({"levels": levels, "centers_by_level": centers_by_level})
    )
    manifest = dict(bundle.get("manifest") or {})
    generation = dict(bundle.get("mt5_generation") or {})
    manifest_revision = str(manifest.get("revision") or _canonical_revision(manifest))
    generation_revision = str(generation.get("revision") or _canonical_revision(generation))
    algorithm_revision = str(manifest.get("algorithm_revision") or "")
    level_revisions = {
        level: str(dict(payload).get("revision") or _canonical_revision(payload))
        for level, payload in levels.items() if isinstance(payload, Mapping)
    }
    # ``KlinePrefixView`` is a read-only full-history view used by the
    # production signal path.  Preserve row mappings there; the public API
    # still normalizes arbitrary sequences for compatibility.
    from .macd_input import KlinePrefixView

    if isinstance(klines, KlinePrefixView):
        kline_rows: Sequence[Mapping[str, Any]] = klines
    else:
        kline_rows = [dict(row) for row in klines if isinstance(row, Mapping)]
    latest_market_time, latest_market_dt = _market_time(kline_rows)
    l1_observation_market_time = latest_market_time
    if current_l1_candidates_only and kline_rows:
        from mt5_sync_support.closed_bars import kline_close_time

        l1_observation_market_time = kline_close_time(
            kline_rows[-1],
            base_level=base_level,
        ).strftime("%Y-%m-%d %H:%M:%S")
    metrics_by_level: dict[str, Mapping[int, Mapping[str, Any]]] = {}
    shared_macd_rows: Sequence[Mapping[str, Any]] = ()
    macd_diagnostics: dict[str, Any] = {
        "status": "not_requested" if not kline_rows else "ok",
        "errors": [],
        "levels": [],
    }
    if kline_rows:
        try:
            from .macd_input import resolve_prefix_macd_rows
            from chan_recursive_engine.signals.macd_divergence import build_segment_macd_metrics_by_idx
            shared_macd_rows = resolve_prefix_macd_rows(kline_rows, macd_rows)
            for level in ("L0", "L1", "L2", "L3"):
                rows = _segments(levels, level)
                if rows:
                    metrics_by_level[level] = build_segment_macd_metrics_by_idx(
                        segments=rows,
                        klines=kline_rows,
                        macd_rows=shared_macd_rows,
                    )
                    macd_diagnostics["levels"].append(level)
        except Exception as exc:
            metrics_by_level = {}
            macd_diagnostics = {
                "status": "unavailable",
                "errors": [f"{type(exc).__name__}: {exc}"],
                "levels": [],
            }
    l0_macd_revision = str(next(iter((metrics_by_level.get("L0") or {}).values()), {}).get("macd_revision") or "")
    first_structural: list[dict[str, Any]] = []
    consolidation_divergence_events: list[dict[str, Any]] = []
    third_structural: list[dict[str, Any]] = []
    l0_trend_turn_anchor_candidates: list[dict[str, Any]] = []
    target_levels = ["L1"] if _segments(levels, "L1") else []
    for level in target_levels:
        common = dict(
            symbol=symbol, base_level=base_level, target_level=level, levels=levels,
            centers_by_level=centers_by_level, as_of_root_l0_idx=cutoff,
            input_snapshot_mode="current_live_snapshot", structure_manifest_revision=manifest_revision,
            algorithm_revision=algorithm_revision, level_revision=level_revisions.get(level, ""),
            level_revisions=level_revisions, center_revision=_canonical_revision(centers_by_level.get(level) or []),
            generation_revision=generation_revision, snapshot_revision=snapshot_revision,
        )
        first_structural.extend(
            detect_first_class_events(
                macd_metrics_by_level=metrics_by_level,
                macd_revision=str(getattr(shared_macd_rows, "macd_revision", "") or ""),
                require_stable_parent_scope=True,
                enumerate_history=True,
                **common,
            )
        )
        if not current_l1_candidates_only:
            level_metrics = metrics_by_level.get(level) or {}
            macd_revision = str(next(iter(level_metrics.values()), {}).get("macd_revision") or "")
            consolidation_divergence_events.extend(
                detect_consolidation_divergence_events(
                    macd_metrics_by_level=metrics_by_level, macd_revision=macd_revision,
                    require_stable_parent_scope=True, **common,
                )
            )
        third_structural.extend(
            detect_third_class_events(
                require_stable_center_identity=True,
                **common,
            )
        )
        l0_trend_turn_anchor_candidates.extend(
            build_realtime_l0_trend_turn_anchor_candidates(
                levels=levels,
                centers_by_level=centers_by_level,
                symbol=symbol,
                base_level=base_level,
                as_of_root_l0_idx=cutoff,
                input_snapshot_mode="current_live_snapshot",
                structure_manifest_revision=manifest_revision,
                algorithm_revision=algorithm_revision,
                level_revision=level_revisions.get(level, ""),
                center_revision=_canonical_revision(centers_by_level.get(level) or []),
                level_revisions=level_revisions,
                generation_revision=generation_revision,
                snapshot_revision=snapshot_revision,
                locator_revision=l0_macd_revision,
                macd_metrics_by_level=metrics_by_level,
            )
        )

    tracked_observation_event_ids: set[str] = set()

    def promote_and_trigger(event: Mapping[str, Any]) -> dict[str, Any]:
        promoted = promote_with_locator_confirmation(
            event=_as_current_growth_candidate(event),
            levels=levels, macd_metrics_by_level=metrics_by_level,
            as_of_root_l0_idx=cutoff, input_snapshot_mode="current_live_snapshot",
            locator_revision=l0_macd_revision,
            terminal_source=_stroke_terminal_source if _stroke_terminal_source is not None else terminal_source,
            confirmation_known_at=(
                l1_observation_market_time
                if str(event.get("event_id") or "")
                in tracked_observation_event_ids
                else None
            ),
        )
        triggered_event = trigger_confirmed_bsp_event(
            event=promoted, levels=levels, centers_by_level=centers_by_level,
            as_of_root_l0_idx=cutoff,
            decision_revision="l1-bsp-l2-regime-risk-v2", max_context_level="L4",
            macd_metrics_by_level=metrics_by_level,
        )
        if str(triggered_event.get("analysis_state") or "") == "TRIGGERED":
            triggered_event["formal_bsp"] = True
            triggered_event["event_revision"] = bsp_event_revision(triggered_event)
        return triggered_event

    incoming_anchor_ledger = [
        dict(row)
        for row in (first_class_anchor_ledger or [])
        if isinstance(row, Mapping)
    ]
    incoming_l0_trend_turn_anchor_ledger = [
        dict(row)
        for row in (l0_trend_turn_anchor_ledger or [])
        if isinstance(row, Mapping)
    ]
    eligible_first = _merge_confirmed_first_anchor_ledger(
        incoming_anchor_ledger,
        symbol=symbol,
        base_level=base_level,
    )
    validated_anchor_records = [
        row
        for row in incoming_anchor_ledger
        if _merge_confirmed_first_anchor_ledger(
            [row], symbol=symbol, base_level=base_level
        )
    ]
    second_anchor_by_id: dict[str, dict[str, Any]] = {}
    for event in [*first_structural, *eligible_first]:
        event_id = str(event.get("event_id") or "")
        if event_id:
            second_anchor_by_id[event_id] = dict(event)
    second_class_anchors = sorted(
        second_anchor_by_id.values(),
        key=lambda event: (
            str(event.get("event_time") or ""),
            str(event.get("event_id") or ""),
        ),
    )
    second_structural_raw: list[dict[str, Any]] = []
    for level in target_levels:
        second_structural_raw.extend(detect_second_class_events(
            symbol=symbol, base_level=base_level, target_level=level, levels=levels,
            centers_by_level=centers_by_level,
            first_class_events=second_class_anchors, as_of_root_l0_idx=cutoff,
            # Causal dedupe/same-level priority may use only persisted,
            # envelope-validated realtime first anchors; final structural
            # events and the current-prefix projection are not proof.
            realtime_first_class_events=validated_anchor_records,
            input_snapshot_mode="current_live_snapshot", structure_manifest_revision=manifest_revision,
            algorithm_revision=algorithm_revision, level_revision=level_revisions.get(level, ""),
            level_revisions=level_revisions, generation_revision=generation_revision,
            snapshot_revision=snapshot_revision,
            l0_trend_turn_anchor_ledger=incoming_l0_trend_turn_anchor_ledger,
            macd_metrics_by_level=metrics_by_level,
        ))
    # The small-to-large path is causal, but it is not a lower-level first
    # class anchor.  Keep its acceptance gate independent from the normal
    # realtime_first_class_anchor_ledger gate; only ACTIVE, non-backfilled
    # records from the prior prefix may authorize current 2B/2S output.
    causal_anchor_ids = {
        str(dict(record.get("event") or {}).get("event_id") or "")
        for record in incoming_l0_trend_turn_anchor_ledger
        if isinstance(record, Mapping)
        and validate_realtime_l0_trend_turn_anchor_current_structure(
            record,
            bundle=bundle,
            symbol=symbol,
            base_level=base_level,
            as_of_root_l0_idx=cutoff,
            target_level="L1",
        )[0]
    }
    realtime_first_anchor_ids = {
        str(event.get("event_id") or "")
        for event in eligible_first
        if str(event.get("event_id") or "")
    }
    blocked_current_second_without_realtime_anchor = [
        event
        for event in second_structural_raw
        if not _is_historical_morphology_event(
            event,
            current_root_l0_idx=cutoff,
        )
        and not (
            str(dict(event.get("anchor_first_event") or {}).get("event_id") or "")
            in realtime_first_anchor_ids
            or (
                str(dict(event.get("anchor_first_event") or {}).get("anchor_kind") or "")
                == L0_TURN_ANCHOR_KIND
                and str(dict(event.get("anchor_first_event") or {}).get("event_id") or "")
                in causal_anchor_ids
            )
        )
    ]
    second_structural = [
        event
        for event in second_structural_raw
        if _is_historical_morphology_event(
            event,
            current_root_l0_idx=cutoff,
        )
        or str(dict(event.get("anchor_first_event") or {}).get("event_id") or "")
        in realtime_first_anchor_ids
        or (
            str(dict(event.get("anchor_first_event") or {}).get("anchor_kind") or "")
            == L0_TURN_ANCHOR_KIND
            and str(dict(event.get("anchor_first_event") or {}).get("event_id") or "")
            in causal_anchor_ids
        )
    ]
    second_class_diagnostics = {
        "historical_morphology_anchor_allowed": True,
        # Backward-compatible diagnostic for callers that specifically track
        # the normal same-level path.  Causal L0-turn anchors are reported in
        # the additive fields below and do not weaken that path.
        "current_growth_requires_realtime_first_anchor": True,
        "current_growth_requires_realtime_anchor": True,
        "current_growth_causal_l0_anchor_allowed": True,
        "raw_structural_count": len(second_structural_raw),
        "accepted_structural_count": len(second_structural),
        "blocked_current_without_realtime_anchor_count": len(
            blocked_current_second_without_realtime_anchor
        ),
    }
    all_structural = [
        *first_structural,
        *second_structural,
        *third_structural,
    ]
    (
        l1_observation_summary,
        tracked_observation_event_ids,
        l1_observation_diagnostics,
    ) = reconcile_l1_observation_summary(
        events=all_structural,
        prior_summary=prior_l1_observation_summary,
        symbol=symbol,
        base_level=base_level,
        rules_revision=BSP_RULES_REVISION,
        as_of_root_l0_idx=cutoff,
        latest_market_time=l1_observation_market_time,
        prefix_continuity_verified=observation_prefix_continuity_verified,
        # Only a validated prior summary may establish that a morphology is
        # newly observed. A cold start or rules/source reset is a baseline,
        # even when the complete current frame already contains the event.
        realtime_event_ids=[],
    )
    current_structural = [
        event
        for event in all_structural
        if not _is_historical_morphology_event(
            event,
            current_root_l0_idx=cutoff,
        )
        or str(event.get("event_id") or "") in tracked_observation_event_ids
    ]
    events = sorted(
        [promote_and_trigger(event) for event in current_structural],
        key=lambda event: (str(event.get("trigger", {}).get("triggered_at") or event.get("event_time") or ""), str(event.get("event_id") or "")),
    )
    expiry = max(1, int(expire_minutes or 30))
    if current_l1_candidates_only:
        # MT5 consumes the outer candidate before its parent-bound stroke and
        # fractal check. No historical shape or independent observer is a signal.
        bind_trade_opportunity_evidence(events, levels=levels, centers_by_level=centers_by_level)
        if kline_rows:
            from mt5_sync_support.closed_bars import kline_close_time
            latest_market_dt = kline_close_time(kline_rows[-1], base_level=base_level)
            latest_market_time = latest_market_dt.strftime("%Y-%m-%d %H:%M:%S")
        _classify_trigger_freshness(events, latest_market_time, latest_market_dt, expiry)
        return {
            "schema_version": "chan_bsp_events_v1",
            "official_engine": "sidepath_same_level", "trade_system": _trade_system_contract(),
            "status": "warning" if macd_diagnostics["status"] == "unavailable" else "ok",
            "reason": "macd_metrics_unavailable" if macd_diagnostics["status"] == "unavailable" else "",
            "symbol": str(symbol).strip().upper(), "base_level": str(base_level).strip().upper(),
            "input_validation": input_validation, "execution_policy": current_execution_policy(),
            "macd_diagnostics": macd_diagnostics, "as_of_root_l0_idx": cutoff,
            "snapshot_revision": snapshot_revision, "manifest_revision": manifest_revision,
            "generation_revision": generation_revision, "latest_market_time": latest_market_time,
            "expire_minutes": expiry, "events": events,
            "l1_observation_summary": l1_observation_summary,
            "l1_observation_diagnostics": l1_observation_diagnostics,
            "first_class_anchor_ledger": validated_anchor_records,
            "realtime_l0_trend_turn_anchor_candidates": l0_trend_turn_anchor_candidates,
            "realtime_l0_trend_turn_anchor_candidate_count": len(l0_trend_turn_anchor_candidates),
            "second_class_diagnostics": second_class_diagnostics,
        }
    historical_morphology_events = sorted(
        [
            _as_historical_morphology_event(event)
            for event in all_structural
            if _is_historical_morphology_event(
                event,
                current_root_l0_idx=cutoff,
            )
            and str(event.get("event_id") or "")
            not in tracked_observation_event_ids
        ],
        key=lambda event: (
            str(event.get("event_time") or ""),
            str(event.get("event_id") or ""),
        ),
    )
    # A later classification may relate to an already emitted return. Recheck
    # only that return's missing label in the current prefix; historical events
    # remain in their own lane and cannot become new entries.
    complement = {"2B": "3B", "3B": "2B", "2S": "3S", "3S": "2S"}
    prior_returns = []
    for signal in prior_trade_opportunities:
        codes = signal.get("bsp_codes") or []
        if len(codes) != 1 or codes[0] not in complement:
            continue
        for source in signal.get("source_events") or []:
            event = source["event"]
            returned = (event.get("trade_return_evidence") or {}).get("return_source_fingerprint")
            if returned:
                prior_returns.append((event, (codes[0], returned), (complement[codes[0]], returned)))

    def return_key(event: Mapping[str, Any]) -> tuple[Any, Any]:
        return event.get("bsp_code"), (event.get("critical_leg") or {}).get("source_fingerprint")

    present_keys = {
        return_key(event) for event in all_structural
        if event.get("bsp_family") == "third" or event.get("second_third_merge")
    } if prior_returns else set()
    needed_keys = {
        key for _, original, sibling in prior_returns if sibling in present_keys
        for key in (original, sibling)
    }
    historical_updates = [
        promote_and_trigger(event)
        for event in all_structural
        if return_key(event) in needed_keys
        and _is_historical_morphology_event(event, current_root_l0_idx=cutoff)
    ] if needed_keys else []
    for event in historical_updates:
        event["analysis_lane"] = "historical_opportunity_evidence"
        event["event_revision"] = bsp_event_revision(event)
    bind_trade_opportunity_evidence(
        [*events, *historical_updates],
        levels=levels,
        centers_by_level=centers_by_level,
    )
    proofs_by_return: dict[tuple[Any, Any], list[tuple[str, dict[str, Any]]]] = {}
    for event in [*events, *historical_updates]:
        key = return_key(event)
        if key in needed_keys and (identity := paired_opportunity_id(event)):
            proofs_by_return.setdefault(key, []).append((identity, event))
    opportunity_evidence_updates: dict[str, dict[str, Any]] = {}
    for prior, original, sibling in prior_returns:
        identity = paired_opportunity_id(prior)
        newly_bound = None
        if not identity:
            for candidate_id, candidate in proofs_by_return.get(original, []):
                if same_trade_return(prior, candidate):
                    identity, newly_bound = candidate_id, candidate
                    break
        complements = [
            event for candidate_id, event in proofs_by_return.get(sibling, [])
            if candidate_id == identity
        ]
        if complements:
            if newly_bound is not None:
                opportunity_evidence_updates[newly_bound["event_id"]] = newly_bound
            for event in complements:
                opportunity_evidence_updates[event["event_id"]] = event
    prospective_tail_setups: list[dict[str, Any]] = []
    prewatch_tail_setups: list[dict[str, Any]] = []
    prospective_tail_diagnostics: dict[str, Any] = {
        "status": "ok",
        "families": ["first", "second", "third"],
        "reason": "",
    }
    try:
        from .online.identity import stable_hypothesis_id
        from .online.first_class_observer import (
            observe_prospective_first_class_setups,
        )
        from .online.second_class_observer import (
            observe_prospective_second_class_setups,
        )
        from .online.third_class_observer import (
            observe_prospective_third_class_setups,
        )
        from .online.tail_projection import (
            evaluate_tail_l0_movement_watch_eligibility,
        )

        raw_prospective_tail_setups = [
            *observe_prospective_first_class_setups(
                bundle=bundle,
                symbol=symbol,
                base_level=base_level,
                as_of_root_l0_idx=cutoff,
                snapshot_revision=snapshot_revision,
                l0_macd_metrics_by_idx=metrics_by_level.get("L0") or {},
            ),
            *observe_prospective_second_class_setups(
                bundle=bundle,
                first_class_events=validated_anchor_records,
                # Only the prior-prefix persisted causal ledger is visible to
                # the observer.  Current-prefix candidates are appended by
                # the online orchestrator after this bundle is consumed.
                l0_trend_turn_anchor_ledger=incoming_l0_trend_turn_anchor_ledger,
                symbol=symbol,
                base_level=base_level,
                as_of_root_l0_idx=cutoff,
                snapshot_revision=snapshot_revision,
                l0_macd_metrics_by_idx=metrics_by_level.get("L0") or {},
            ),
            *observe_prospective_third_class_setups(
                bundle=bundle,
                symbol=symbol,
                base_level=base_level,
                as_of_root_l0_idx=cutoff,
                snapshot_revision=snapshot_revision,
                l0_macd_metrics_by_idx=metrics_by_level.get("L0") or {},
            ),
        ]
        formal_hypotheses = {
            stable_hypothesis_id(event, rules_revision=BSP_RULES_REVISION)
            for event in [*events, *historical_morphology_events]
        }
        raw_prospective_tail_setups = [
            event
            for event in raw_prospective_tail_setups
            if stable_hypothesis_id(event, rules_revision=BSP_RULES_REVISION)
            not in formal_hypotheses
        ]
        for raw_event in raw_prospective_tail_setups:
            event = deepcopy(dict(raw_event))
            tail = event.get("prospective_tail")
            tail_map = dict(tail) if isinstance(tail, Mapping) else {}
            eligibility = evaluate_tail_l0_movement_watch_eligibility(
                bundle=bundle,
                tail=tail_map,
            )
            event["analysis_lane"] = "current_growth"
            event["watch_stage_eligibility"] = eligibility
            event["event_revision"] = bsp_event_revision(event)
            if str(eligibility.get("status") or "") == "READY":
                event["analysis_state"] = event["state"] = "STRUCTURAL_CANDIDATE"
                event["event_revision"] = bsp_event_revision(event)
                prospective_tail_setups.append(event)
            else:
                event["analysis_lane"] = "current_prewatch"
                event["analysis_state"] = event["state"] = "PREWATCH"
                event["event_revision"] = bsp_event_revision(event)
                prewatch_tail_setups.append(event)
        prewatch_reason_counts: dict[str, int] = {}
        for event in prewatch_tail_setups:
            reason = str(
                dict(event.get("watch_stage_eligibility") or {}).get("reason")
                or "unknown"
            )
            prewatch_reason_counts[reason] = (
                prewatch_reason_counts.get(reason, 0) + 1
            )
        prospective_tail_diagnostics.update(
            {
                "raw_setup_count": len(raw_prospective_tail_setups),
                "watch_setup_count": len(prospective_tail_setups),
                "prewatch_setup_count": len(prewatch_tail_setups),
                "prewatch_reason_counts": prewatch_reason_counts,
            }
        )
    except Exception as exc:
        prospective_tail_setups = []
        prewatch_tail_setups = []
        prospective_tail_diagnostics = {
            "status": "unavailable",
            "families": ["first", "second", "third"],
            "reason": f"prospective_tail_failed: {type(exc).__name__}: {exc}",
        }
    macd_early_warning_observations: list[dict[str, Any]] = []
    macd_early_warning_evaluations: list[dict[str, Any]] = []
    if str(prospective_tail_diagnostics.get("status") or "") != "ok":
        macd_early_warning_diagnostics = {
            "status": "unavailable",
            "reason": "prospective_tail_evidence_unavailable",
            "upstream_diagnostics": dict(prospective_tail_diagnostics),
            "evaluated_prospective_setup_count": 0,
        }
    elif not shared_macd_rows:
        macd_early_warning_diagnostics = {
            "status": "unavailable",
            "reason": "current_prefix_macd_rows_unavailable",
            "evaluated_prospective_setup_count": 0,
        }
    elif not (metrics_by_level.get("L0") or {}):
        macd_early_warning_diagnostics = {
            "status": "unavailable",
            "reason": "current_prefix_l0_macd_metrics_unavailable",
            "evaluated_prospective_setup_count": len(prospective_tail_setups),
        }
    else:
        try:
            from .online.macd_early_warning import (
                build_macd_early_warning_observations,
            )

            macd_early_warning_observations = (
                build_macd_early_warning_observations(
                    prospective_tail_setups=prospective_tail_setups,
                    l0_rows=l0,
                    l0_macd_metrics_by_idx=metrics_by_level.get("L0") or {},
                    macd_rows=shared_macd_rows,
                    as_of_root_l0_idx=cutoff,
                    snapshot_revision=snapshot_revision,
                    diagnostic_rows=macd_early_warning_evaluations,
                )
            )
            reason_counts: dict[str, int] = {}
            status_counts: dict[str, int] = {}
            for evaluation in macd_early_warning_evaluations:
                reason = str(evaluation.get("reason") or "ready")
                status = str(evaluation.get("status") or "unknown")
                reason_counts[reason] = reason_counts.get(reason, 0) + 1
                status_counts[status] = status_counts.get(status, 0) + 1
            macd_early_warning_diagnostics = {
                "status": "ok",
                "reason": "",
                "evaluated_prospective_setup_count": len(
                    prospective_tail_setups
                ),
                "status_counts": status_counts,
                "reason_counts": reason_counts,
                "evaluations": macd_early_warning_evaluations,
            }
        except Exception as exc:
            macd_early_warning_observations = []
            macd_early_warning_diagnostics = {
                "status": "unavailable",
                "reason": (
                    "macd_early_warning_failed: "
                    f"{type(exc).__name__}: {exc}"
                ),
                "evaluated_prospective_setup_count": len(
                    prospective_tail_setups
                ),
            }
    macd_prewatch_warning_observations: list[dict[str, Any]] = []
    macd_prewatch_warning_evaluations: list[dict[str, Any]] = []
    if str(prospective_tail_diagnostics.get("status") or "") != "ok":
        macd_prewatch_warning_diagnostics = {
            "status": "unavailable",
            "reason": "prospective_tail_evidence_unavailable",
            "upstream_diagnostics": dict(prospective_tail_diagnostics),
            "evaluated_prewatch_setup_count": 0,
        }
    elif not shared_macd_rows:
        macd_prewatch_warning_diagnostics = {
            "status": "unavailable",
            "reason": "current_prefix_macd_rows_unavailable",
            "evaluated_prewatch_setup_count": 0,
        }
    elif not (metrics_by_level.get("L0") or {}):
        macd_prewatch_warning_diagnostics = {
            "status": "unavailable",
            "reason": "current_prefix_l0_macd_metrics_unavailable",
            "evaluated_prewatch_setup_count": len(prewatch_tail_setups),
        }
    else:
        try:
            from .online.macd_early_warning import (
                build_macd_prewatch_warning_observations,
            )

            macd_prewatch_warning_observations = (
                build_macd_prewatch_warning_observations(
                    prewatch_tail_setups=prewatch_tail_setups,
                    l0_rows=l0,
                    l0_macd_metrics_by_idx=metrics_by_level.get("L0") or {},
                    macd_rows=shared_macd_rows,
                    as_of_root_l0_idx=cutoff,
                    snapshot_revision=snapshot_revision,
                    diagnostic_rows=macd_prewatch_warning_evaluations,
                )
            )
            prewatch_reason_counts: dict[str, int] = {}
            prewatch_status_counts: dict[str, int] = {}
            for evaluation in macd_prewatch_warning_evaluations:
                reason = str(evaluation.get("reason") or "ready")
                status = str(evaluation.get("status") or "unknown")
                prewatch_reason_counts[reason] = (
                    prewatch_reason_counts.get(reason, 0) + 1
                )
                prewatch_status_counts[status] = (
                    prewatch_status_counts.get(status, 0) + 1
                )
            macd_prewatch_warning_diagnostics = {
                "status": "ok",
                "reason": "",
                "evaluated_prewatch_setup_count": len(
                    prewatch_tail_setups
                ),
                "status_counts": prewatch_status_counts,
                "reason_counts": prewatch_reason_counts,
                "evaluations": macd_prewatch_warning_evaluations,
            }
        except Exception as exc:
            macd_prewatch_warning_observations = []
            macd_prewatch_warning_diagnostics = {
                "status": "unavailable",
                "reason": (
                    "macd_prewatch_warning_failed: "
                    f"{type(exc).__name__}: {exc}"
                ),
                "evaluated_prewatch_setup_count": len(
                    prewatch_tail_setups
                ),
            }
    triggered, actionable, local_audit_fresh = _classify_trigger_freshness(
        events, latest_market_time, latest_market_dt, expiry
    )
    opportunities = trade_opportunity_candidates(events)
    execution_policy = current_execution_policy()
    market_structure_snapshot = build_current_l1_structure_snapshot(
        symbol=symbol,
        base_level=base_level,
        levels=levels,
        centers_by_level=centers_by_level,
        proven_closed_klines=kline_rows,
        as_of_root_l0_idx=cutoff,
        snapshot_revision=snapshot_revision,
        manifest_revision=manifest_revision,
        generation_revision=generation_revision,
        formal_events=events,
        historical_morphology_events=historical_morphology_events,
        prospective_tail_setups=prospective_tail_setups,
        execution_policy=execution_policy,
    )
    live_observations = None
    if terminal_source is not None or kline_rows:
        from .online.nesting_positioning import build_live_nesting_observations
        live_observations = build_live_nesting_observations(
            bundle=bundle, terminal_source=terminal_source, klines=kline_rows,
            l0_metrics=metrics_by_level.get("L0") or {}, macd_rows=shared_macd_rows,
            symbol=symbol, base_level=base_level,
        )
    return {
        **({"live_nesting_observations": live_observations} if live_observations is not None else {}),
        "schema_version": "chan_bsp_events_v1",
        "execution_policy": execution_policy,
        "status": "warning" if macd_diagnostics["status"] == "unavailable" else "ok",
        "reason": "macd_metrics_unavailable_first_class_detection_blocked" if macd_diagnostics["status"] == "unavailable" else "",
        "official_engine": "sidepath_same_level",
        "trade_system": _trade_system_contract(),
        "input_validation": input_validation,
        "macd_diagnostics": macd_diagnostics,
        "symbol": str(symbol).strip().upper(), "base_level": str(base_level).strip().upper(),
        "as_of_root_l0_idx": cutoff, "snapshot_revision": snapshot_revision,
        "manifest_revision": manifest_revision, "generation_revision": generation_revision,
        "event_count": len(events),
        "historical_morphology_event_count": len(
            historical_morphology_events
        ),
        "total_analysis_event_count": (
            len(events) + len(historical_morphology_events)
        ),
        "triggered_count": len(triggered), "actionable_triggered_count": len(actionable),
        "latest_market_time": latest_market_time, "expire_minutes": expiry,
        "l1_observation_summary": l1_observation_summary,
        "l1_observation_diagnostics": l1_observation_diagnostics,
        "first_class_anchor_ledger": validated_anchor_records,
        "realtime_l0_trend_turn_anchor_candidates": l0_trend_turn_anchor_candidates,
        "realtime_l0_trend_turn_anchor_candidate_count": len(
            l0_trend_turn_anchor_candidates
        ),
        "second_class_diagnostics": second_class_diagnostics,
        "prospective_tail_setup_count": len(prospective_tail_setups),
        "prospective_tail_setups": prospective_tail_setups,
        "prewatch_tail_setup_count": len(prewatch_tail_setups),
        "prewatch_tail_setups": prewatch_tail_setups,
        "prospective_tail_diagnostics": prospective_tail_diagnostics,
        "macd_early_warning_count": len(macd_early_warning_observations),
        "macd_early_warning_observations": macd_early_warning_observations,
        "macd_early_warning_diagnostics": macd_early_warning_diagnostics,
        "macd_prewatch_warning_count": len(
            macd_prewatch_warning_observations
        ),
        "macd_prewatch_warning_observations": (
            macd_prewatch_warning_observations
        ),
        "macd_prewatch_warning_diagnostics": (
            macd_prewatch_warning_diagnostics
        ),
        "counts_by_family": {family: sum(1 for event in events if event.get("bsp_family") == family) for family in ("first", "second", "third")},
        "historical_morphology_counts_by_family": {
            family: sum(
                1
                for event in historical_morphology_events
                if event.get("bsp_family") == family
            )
            for family in ("first", "second", "third")
        },
        "historical_morphology_events": historical_morphology_events,
        "consolidation_divergence_count": len(consolidation_divergence_events),
        "consolidation_divergence_events": consolidation_divergence_events,
        "market_structure_snapshot": market_structure_snapshot,
        "events": events, "triggered_events": triggered,
        "trade_opportunities": opportunities,
        "triggered_opportunity_count": len({
            paired_opportunity_id(event) or event["event_id"] for event in triggered
        }),
        "opportunity_evidence_updates": list(opportunity_evidence_updates.values()),
        "latest_triggered_event": actionable[-1] if actionable else None,
        "latest_local_audit_triggered_event": (
            local_audit_fresh[-1] if local_audit_fresh else None
        ),
    }


def build_ea_signal_from_official_events(payload: Mapping[str, Any]) -> dict[str, Any]:
    event = payload.get("latest_triggered_event")
    if not isinstance(event, Mapping):
        return {"schema_version": "mt5_ea_signal_v1", "status": "no_signal", "source": "official_bsp_events_v1", "reason": "no_triggered_official_bsp", "signal": {}}
    if str(event.get("target_level") or "").upper() != "L1":
        return {"schema_version": "mt5_ea_signal_v1", "status": "no_signal", "source": "official_bsp_events_v1", "reason": "official_bsp_target_level_not_l1", "signal": {}}
    if not ea_export_authorized(payload, event):
        return {
            "schema_version": "mt5_ea_signal_v1",
            "status": "no_signal",
            "source": "official_bsp_events_v1",
            "reason": "execution_not_authorized",
            "signal": {},
        }
    if (
        str(dict(event.get("actionability") or {}).get("status") or "") != "ACTIVE"
        or dict(event.get("freshness") or {}).get("fresh") is not True
    ):
        return {"schema_version": "mt5_ea_signal_v1", "status": "no_signal", "source": "official_bsp_events_v1", "reason": "official_bsp_not_fresh_or_active", "signal": {}}
    trigger = dict(event.get("trigger") or {})
    opportunity = next(
        (
            item for item in payload.get("trade_opportunities") or []
            if any(row.get("event_id") == event.get("event_id") for row in item.get("source_events") or [])
        ),
        {},
    )
    return {
        "schema_version": "mt5_ea_signal_v1", "status": "ok", "source": "official_bsp_events_v1",
        "signal": {
            **opportunity,
            "signal_id": paired_opportunity_id(event) or str(event.get("event_id") or ""), "event_revision": str(event.get("event_revision") or ""),
            "symbol": str(event.get("symbol") or ""), "base_level": str(event.get("base_level") or ""),
            "level": str(event.get("target_level") or ""), "side": str(event.get("side") or ""),
            "action": "enter", "setup_type": str(event.get("bsp_type") or event.get("bsp_code") or ""),
            "bsp_code": str(event.get("bsp_code") or ""),
            "anchor_price": float(event.get("event_price") or 0.0),
            "anchor_time": str(trigger.get("triggered_at") or event.get("event_time") or ""),
            "signal_grade": str(trigger.get("signal_grade") or ""), "risk_multiplier": float(trigger.get("risk_multiplier") or 0.0),
            "stop_loss": float(dict(event.get("invalidation") or {}).get("price") or 0.0),
            "invalidation": dict(event.get("invalidation") or {}),
            "source_event": {"event_type": str(event.get("bsp_type") or ""), "event_time": str(event.get("event_time") or ""), "event_price": float(event.get("event_price") or 0.0)},
        },
    }


__all__ = ["build_ea_signal_from_official_events", "build_official_bsp_event_bundle"]
