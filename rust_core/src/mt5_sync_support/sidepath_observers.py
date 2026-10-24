from __future__ import annotations

import calendar
import hashlib
import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping, Sequence


def _canonical_revision(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()




# Rule-owned observer implementations live in this boundary module.  The
# higher-level orchestrator only coordinates their staged outputs.

def observe_official_bsp_prefix(
    *,
    event_bundle: Mapping[str, Any],
    symbol: str,
    base_level: str,
    state_path: Path,
    klines: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Persist one causal closed-bar observation; never publish to MT5."""
    from chan_bsp.events import BSP_RULES_REVISION
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator
    from mt5_sync_support.closed_bars import kline_close_time, parse_kline_open_time

    observer = OnlineBspOrchestrator(
        symbol=symbol,
        base_level=base_level,
        state_path=state_path,
    )
    previous = observer.snapshot()
    if not klines:
        result = observer.invalidate_nonadvancing_observation(
            reason="no_proven_closed_kline",
            details={
                "event_bundle_snapshot_revision": str(
                    event_bundle.get("snapshot_revision") or ""
                )
            },
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = "no_proven_closed_kline"
        return result
    last_raw = klines[-1]
    if not isinstance(last_raw, Mapping):
        result = observer.invalidate_nonadvancing_observation(
            reason="invalid_latest_proven_closed_kline",
            details={
                "event_bundle_snapshot_revision": str(
                    event_bundle.get("snapshot_revision") or ""
                )
            },
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = "invalid_latest_proven_closed_kline"
        return result
    last_row = last_raw
    opened = parse_kline_open_time(
        last_row.get("time") or last_row.get("datetime") or last_row.get("timestamp")
    )
    closed = kline_close_time(last_row, base_level=base_level)
    bar_seq = int(calendar.timegm(opened.utctimetuple()))
    previous_clock = dict(previous.get("last_clock") or {})
    previous_rules_revision = str(previous_clock.get("rules_revision") or "")
    rules_revision_changed = bool(
        previous_rules_revision and previous_rules_revision != BSP_RULES_REVISION
    )
    same_bar_rule_upgrade = bool(
        rules_revision_changed
        and bar_seq == int(previous_clock.get("as_of_bar_seq") or -1)
    )
    if (previous_clock and bar_seq <= int(previous_clock.get("as_of_bar_seq") or -1)
            and not same_bar_rule_upgrade):
        current_revision = str(event_bundle.get("snapshot_revision") or "")
        previous_revision = str(
            previous_clock.get("snapshot_revision") or ""
        )
        current_market = event_bundle.get("market_structure_snapshot")
        previous_market = previous.get("market_structure_snapshot")
        same_market_identity = bool(
            isinstance(current_market, Mapping)
            and isinstance(previous_market, Mapping)
            and str(current_market.get("snapshot_revision") or "")
            and str(current_market.get("snapshot_revision") or "")
            == str(previous_market.get("snapshot_revision") or "")
            and str(
                dict(current_market.get("as_of") or {}).get(
                    "source_structure_snapshot_revision"
                )
                or ""
            )
            == current_revision
            and str(
                dict(previous_market.get("as_of") or {}).get(
                    "source_structure_snapshot_revision"
                )
                or ""
            )
            == previous_revision
        )
        exact_duplicate = bool(
            current_revision
            and current_revision == previous_revision
            and previous_rules_revision == BSP_RULES_REVISION
            and (
                same_market_identity
                or (
                    current_market is None
                    and not previous_market
                )
            )
        )
        if exact_duplicate:
            result = deepcopy(previous)
            result["observation_status"] = "no_new_closed_bar"
            result["observation_reason"] = (
                "latest_proven_closed_bar_already_observed"
            )
            result["current_decision"] = {"emitted": False, "signal": None}
            return result
        result = observer.invalidate_nonadvancing_observation(
            reason="nonadvancing_official_snapshot_changed",
            details={
                "incoming_bar_seq": bar_seq,
                "last_bar_seq": int(
                    previous_clock.get("as_of_bar_seq") or -1
                ),
                "incoming_snapshot_revision": current_revision,
                "last_snapshot_revision": previous_revision,
                "market_snapshot_identity_equal": same_market_identity,
            },
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = (
            "nonadvancing_official_snapshot_changed"
        )
        return result
    clock = {
        "as_of_bar_seq": bar_seq,
        "as_of_bar_close_time": closed.strftime("%Y-%m-%d %H:%M:%S"),
        "generation_seq": int(previous_clock.get("generation_seq") or 0) + 1,
        "snapshot_revision": str(
            event_bundle.get("snapshot_revision")
            or _canonical_revision(
                {
                    "blocked_official_bsp_event_bundle": dict(event_bundle),
                    "as_of_bar_seq": bar_seq,
                }
            )
        ),
        "rules_revision": BSP_RULES_REVISION,
    }
    if str(event_bundle.get("status") or "") != "ok":
        blocked_reason = str(
            event_bundle.get("reason") or "official_bsp_event_bundle_not_ok"
        )
        if same_bar_rule_upgrade:
            result = observer.invalidate_nonadvancing_observation(
                reason=blocked_reason,
                details={"rules_revision_changed": True},
            )
            result["observation_status"] = "blocked"
            result["observation_reason"] = "official_bsp_event_bundle_not_ok"
            return result
        result = observer.record_blocked_observation(
            clock=clock,
            reason=blocked_reason,
            details={
                "status": str(event_bundle.get("status") or ""),
                "reason": str(event_bundle.get("reason") or ""),
            },
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = "official_bsp_event_bundle_not_ok"
        return result
    blocked_gap_recovery = bool(previous.get("pending_blocked_gap_recovery"))
    try:
        result = observer.observe(
            event_bundle=event_bundle,
            clock=clock,
            warmup=not bool(previous_clock) or rules_revision_changed,
        )
    except ValueError as exc:
        if same_bar_rule_upgrade:
            result = observer.invalidate_nonadvancing_observation(
                reason="official_bsp_observation_contract_failed",
                details={"error": str(exc), "rules_revision_changed": True},
            )
            result["observation_status"] = "blocked"
            result["observation_reason"] = f"official_bsp_observation_contract_failed: {exc}"
            return result
        result = observer.record_blocked_observation(
            clock=clock,
            reason="official_bsp_observation_contract_failed",
            details={"error": str(exc)},
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = (
            f"official_bsp_observation_contract_failed: {exc}"
        )
        return result
    if not previous_clock:
        result["observation_status"] = "warmup"
        result["observation_reason"] = "initial_snapshot_never_publishes_old_events"
    elif rules_revision_changed:
        result["observation_status"] = "rule_upgrade_warmup"
        result["observation_reason"] = (
            "rules_revision_changed_old_setups_cancelled_new_snapshot_never_publishes"
        )
    elif blocked_gap_recovery:
        result["observation_status"] = "blocked_gap_recovery_warmup"
        result["observation_reason"] = (
            "previous_closed_prefix_was_blocked_recovery_never_publishes_old_events"
        )
    else:
        result["observation_status"] = "observed"
        result["observation_reason"] = "new_proven_closed_bar_observed"
    return result

def observe_macd_early_warning_prefix(
    *,
    event_bundle: Mapping[str, Any],
    symbol: str,
    base_level: str,
    state_path: Path,
    formal_online_state: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]] = (),
    warning_lane: str = "watch",
) -> dict[str, Any]:
    """Persist the advisory MACD warning lane with the same closed-bar clock.

    The observer owns an independent state file and cannot write the formal
    BSP outbox or realtime first-class anchor ledger.
    """

    from chan_bsp.online.macd_early_warning import (
        MACD_EARLY_WARNING_RULES_REVISION,
        MACD_PREWATCH_WARNING_RULES_REVISION,
    )
    from chan_bsp.online.macd_early_warning_observer import (
        MacdEarlyWarningObserver,
        MacdPrewatchWarningObserver,
    )

    normalized_lane = str(warning_lane).strip().lower()
    if normalized_lane == "watch":
        observer_type = MacdEarlyWarningObserver
        warning_rules_revision = MACD_EARLY_WARNING_RULES_REVISION
        warning_diagnostics_key = "macd_early_warning_diagnostics"
        observed_reason = "macd_early_warning_prefix_observed"
    elif normalized_lane == "prewatch":
        observer_type = MacdPrewatchWarningObserver
        warning_rules_revision = MACD_PREWATCH_WARNING_RULES_REVISION
        warning_diagnostics_key = "macd_prewatch_warning_diagnostics"
        observed_reason = "macd_prewatch_warning_prefix_observed"
    else:
        raise ValueError(f"unsupported MACD warning lane: {warning_lane}")

    observer = observer_type(
        symbol=symbol,
        base_level=base_level,
        state_path=state_path,
    )
    previous = observer.snapshot()
    formal_clock = dict(formal_online_state.get("last_clock") or {})
    reconstructed_blocked_clock = False
    if not formal_clock:
        if not klines:
            result = deepcopy(previous)
            result["observation_status"] = "blocked"
            result["observation_reason"] = (
                "formal_closed_bar_clock_unavailable_state_preserved"
            )
            result["current_advisory"] = {
                **dict(result.get("current_advisory") or {}),
                "alerted": False,
                "alert": None,
            }
            return result
        from mt5_sync_support.closed_bars import (
            kline_close_time,
            parse_kline_open_time,
        )

        last_raw = klines[-1]
        if not isinstance(last_raw, Mapping):
            result = deepcopy(previous)
            result["observation_status"] = "blocked"
            result["observation_reason"] = (
                "invalid_latest_proven_closed_kline"
            )
            result["current_advisory"] = {
                **dict(result.get("current_advisory") or {}),
                "alerted": False,
                "alert": None,
            }
            return result
        last_row = last_raw
        opened = parse_kline_open_time(
            last_row.get("time")
            or last_row.get("datetime")
            or last_row.get("timestamp")
        )
        closed = kline_close_time(last_row, base_level=base_level)
        previous_warning_clock = dict(previous.get("last_clock") or {})
        formal_clock = {
            "as_of_bar_seq": int(
                calendar.timegm(opened.utctimetuple())
            ),
            "as_of_bar_close_time": closed.strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "generation_seq": int(
                previous_warning_clock.get("generation_seq") or 0
            )
            + 1,
            "snapshot_revision": str(
                event_bundle.get("snapshot_revision")
                or _canonical_revision(
                    {
                        "blocked_warning_event_bundle": dict(
                            event_bundle
                        ),
                        "closed_bar_time": closed.strftime(
                            "%Y-%m-%d %H:%M:%S"
                        ),
                    }
                )
            ),
            "rules_revision": (
                warning_rules_revision
            ),
        }
        reconstructed_blocked_clock = True
    warning_clock = {
        **formal_clock,
        "rules_revision": warning_rules_revision,
    }
    previous_clock = dict(previous.get("last_clock") or {})
    if previous_clock and int(warning_clock["as_of_bar_seq"]) <= int(
        previous_clock.get("as_of_bar_seq") or -1
    ):
        result = deepcopy(previous)
        result["observation_status"] = "no_new_closed_bar"
        result["observation_reason"] = (
            "latest_proven_closed_bar_already_observed"
        )
        result["current_advisory"] = {
            **dict(result.get("current_advisory") or {}),
            "alerted": False,
            "alert": None,
        }
        return result
    formal_status = str(
        formal_online_state.get("observation_status") or ""
    )
    warning_diagnostics = dict(
        event_bundle.get(warning_diagnostics_key) or {}
    )
    prospective_diagnostics = dict(
        event_bundle.get("prospective_tail_diagnostics") or {}
    )
    upstream_warning_unavailable = bool(
        str(warning_diagnostics.get("status") or "") != "ok"
        or str(prospective_diagnostics.get("status") or "") != "ok"
    )
    if (
        str(event_bundle.get("status") or "") != "ok"
        or formal_status == "blocked"
        or upstream_warning_unavailable
        or reconstructed_blocked_clock
    ):
        blocked_reason = (
            str(event_bundle.get("reason") or "")
            or str(warning_diagnostics.get("reason") or "")
            or str(prospective_diagnostics.get("reason") or "")
            or str(formal_online_state.get("observation_reason") or "")
            or (
                "formal_closed_bar_clock_reconstructed_as_blocked_gap"
                if reconstructed_blocked_clock
                else "formal_or_warning_observation_blocked"
            )
        )
        result = observer.record_blocked_observation(
            clock=warning_clock,
            reason=blocked_reason,
            details={
                "formal_observation_status": formal_status,
                "formal_observation_reason": str(
                    formal_online_state.get("observation_reason") or ""
                ),
                "macd_early_warning_diagnostics": warning_diagnostics,
                "warning_lane": normalized_lane,
                "prospective_tail_diagnostics": prospective_diagnostics,
            },
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = blocked_reason
        return result
    warmup = bool(
        not previous_clock
        or previous.get("pending_blocked_gap_recovery") is True
        or formal_status
        in {
            "warmup",
            "rule_upgrade_warmup",
            "blocked_gap_recovery_warmup",
        }
    )
    result = observer.observe(
        event_bundle=event_bundle,
        clock=warning_clock,
        warmup=warmup,
    )
    if previous.get("pending_blocked_gap_recovery") is True:
        result["observation_status"] = "blocked_gap_recovery_warmup"
        result["observation_reason"] = (
            "warning_gap_recovery_never_alerts_existing_prediction"
        )
    else:
        result["observation_status"] = "warmup" if warmup else "observed"
        result["observation_reason"] = (
            "initial_or_formal_recovery_warning_warmup"
            if warmup
            else observed_reason
        )
    return result

def observe_macd_prewatch_prefix(
    *,
    event_bundle: Mapping[str, Any],
    symbol: str,
    base_level: str,
    state_path: Path,
    formal_online_state: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    return observe_macd_early_warning_prefix(
        event_bundle=event_bundle,
        symbol=symbol,
        base_level=base_level,
        state_path=state_path,
        formal_online_state=formal_online_state,
        klines=klines,
        warning_lane="prewatch",
    )

class SidepathObserverStage:
    """Run BSP and MACD observers against private staged state paths."""

    def __init__(
        self,
        *,
        symbol: str,
        base_level: str,
        online_state_path: Path | str,
        macd_state_path: Path | str | None = None,
        prewatch_state_path: Path | str | None = None,
    ) -> None:
        self.symbol = str(symbol)
        self.base_level = str(base_level)
        self.online_state_path = Path(online_state_path)
        self.macd_state_path = Path(macd_state_path) if macd_state_path else None
        self.prewatch_state_path = (
            Path(prewatch_state_path) if prewatch_state_path else None
        )

    def prior_ledgers(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Return prior-prefix first-class and causal ledgers."""

        from chan_bsp.online.orchestrator import OnlineBspOrchestrator

        snapshot = OnlineBspOrchestrator(
            symbol=self.symbol,
            base_level=self.base_level,
            state_path=self.online_state_path,
        ).snapshot()
        first = [
            dict(row)
            for row in snapshot.get("realtime_first_class_anchor_ledger") or []
            if isinstance(row, Mapping)
        ]
        causal = [
            dict(row)
            for row in snapshot.get("realtime_l0_trend_turn_anchor_ledger") or []
            if isinstance(row, Mapping)
        ]
        return first, causal

    def observe_bsp(
        self,
        *,
        event_bundle: Mapping[str, Any],
        klines: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        previous_private = {}
        if self.online_state_path.exists():
            previous_private = json.loads(self.online_state_path.read_text(encoding="utf-8-sig"))
        result = observe_official_bsp_prefix(
            event_bundle=event_bundle, symbol=self.symbol, base_level=self.base_level,
            state_path=self.online_state_path, klines=klines,
        )
        if "live_nesting_observations" in event_bundle:
            from chan_bsp.online.nesting_positioning import observe_live_nesting_positioning, live_nesting_revision
            from chan_bsp.online.journal import atomic_write_state
            from mt5_sync_support.closed_bars import parse_kline_open_time, kline_close_time
            prior = dict(previous_private.get("live_nesting_positioning") or {})
            if str(result.get("observation_status")) in {"rule_upgrade_warmup", "blocked_gap_recovery_warmup"}:
                prior["gap"] = True
            payload = dict(event_bundle.get("live_nesting_observations") or {})
            if str(result.get("observation_status")) == "blocked" or str(event_bundle.get("status")) != "ok":
                payload.update(status="unavailable", reason="formal_prefix_contract_unavailable")
            if klines:
                opened = parse_kline_open_time(klines[-1].get("time") or klines[-1].get("time_key"))
                closed = kline_close_time(klines[-1], base_level=self.base_level)
                clock = {"as_of_bar_seq": int(calendar.timegm(opened.utctimetuple())),
                    "as_of_bar_close_time": closed.strftime("%Y-%m-%d %H:%M:%S"),
                    "generation_seq": int((prior.get("last_clock") or {}).get("generation_seq", 0)) + 1,
                    "snapshot_revision": _canonical_revision({"structure": event_bundle.get("snapshot_revision"), "native_source": payload.get("native_source_revision"), "status": payload.get("status")}),
                    "rules_revision": _canonical_revision({"positioning": live_nesting_revision(), "source_policy": payload.get("source_policy_revision")})}
                positioning = observe_live_nesting_positioning(payload=payload, clock=clock,
                    previous_state=prior, klines=klines, formal_events=event_bundle.get("events") or [])
            else:
                positioning = deepcopy(prior)
                positioning.update(gap=True, new_alerts=[], observation_status="blocked", observation_reason="no_proven_closed_kline")
            private = json.loads(self.online_state_path.read_text(encoding="utf-8-sig")) if self.online_state_path.exists() else dict(result)
            private["live_nesting_positioning"] = positioning
            atomic_write_state(self.online_state_path, private)
            result["live_nesting_positioning"] = positioning
            # The parent publisher exports this in the existing bsp_events file.
            event_bundle["live_nesting_positioning"] = positioning
        return result

    def observe_macd_early_warning(
        self,
        *,
        event_bundle: Mapping[str, Any],
        formal_online_state: Mapping[str, Any],
        klines: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        if self.macd_state_path is None:
            raise ValueError("macd_state_path is required for the MACD observer")
        return observe_macd_early_warning_prefix(
            event_bundle=event_bundle,
            symbol=self.symbol,
            base_level=self.base_level,
            state_path=self.macd_state_path,
            formal_online_state=formal_online_state,
            klines=klines,
        )

    def observe_macd_prewatch(
        self,
        *,
        event_bundle: Mapping[str, Any],
        formal_online_state: Mapping[str, Any],
        klines: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        if self.prewatch_state_path is None:
            raise ValueError("prewatch_state_path is required for the prewatch observer")
        return observe_macd_prewatch_prefix(
            event_bundle=event_bundle,
            symbol=self.symbol,
            base_level=self.base_level,
            state_path=self.prewatch_state_path,
            formal_online_state=formal_online_state,
            klines=klines,
        )

    def observe_blocked(
        self,
        *,
        event_bundle: Mapping[str, Any],
        klines: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        """Observe a failed official bundle and return private state payloads."""

        online = self.observe_bsp(event_bundle=event_bundle, klines=klines)
        macd: dict[str, Any] | None = None
        prewatch: dict[str, Any] | None = None
        if self.macd_state_path is not None:
            macd = self.observe_macd_early_warning(
                event_bundle=event_bundle,
                formal_online_state=online,
                klines=klines,
            )
        if self.prewatch_state_path is not None:
            prewatch = self.observe_macd_prewatch(
                event_bundle=event_bundle,
                formal_online_state=online,
                klines=klines,
            )
        return {
            "online_state": deepcopy(dict(online)),
            "macd_state": deepcopy(dict(macd or {})),
            "prewatch_state": deepcopy(dict(prewatch or {})),
        }


__all__ = ["SidepathObserverStage"]
