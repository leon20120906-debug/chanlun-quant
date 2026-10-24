from __future__ import annotations

"""Fail-closed causal observer boundary for current 2B/2S.

Daily snapshots remain a historical morphology lane.  This module is the only
entry point allowed to consume prefix observations for a potential current
signal; capability is deliberately disabled until an operator supplies real
closed-5M prefixes and a verified strategy fingerprint.
"""

import hashlib
import json
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from chan_bsp.online import OnlineBspOrchestrator

CAUSAL_SCHEMA_VERSION = "a_share_causal_observer_v1"
CAUSAL_CAPABILITY = "disabled"
CAPABILITY_REASON = "online_prefix_engine_not_enabled_for_production"


def strategy_fingerprint(strategy: Mapping[str, Any] | str) -> str:
    if isinstance(strategy, Mapping):
        encoded = json.dumps(dict(strategy), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    else:
        encoded = str(strategy)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CausalGate:
    """Publication gate shared by the scanner and the independent observer."""

    enabled: bool = False
    strategy_fingerprint: str = ""
    require_online_outbox: bool = True

    @property
    def capability(self) -> str:
        return "enabled" if self.enabled and self.strategy_fingerprint else CAUSAL_CAPABILITY

    def evaluate(self, *, outbox: Sequence[Mapping[str, Any]] = (), requested_codes: Sequence[str] = ("2B", "2S")) -> dict[str, Any]:
        codes = {str(code).upper() for code in requested_codes}
        online = [dict(row) for row in outbox if isinstance(row, Mapping)]
        if not self.enabled or not self.strategy_fingerprint:
            return {
                "passed": False,
                "publishable": False,
                "capability": CAUSAL_CAPABILITY,
                "reason": CAPABILITY_REASON,
                "confirmed_source": "online_outbox_only",
                "requested_codes": sorted(codes),
                "events": [],
            }
        accepted: list[dict[str, Any]] = []
        for item in online:
            code = str(item.get("bsp_code") or item.get("bsp_type") or "").upper()
            if code not in codes:
                continue
            if str(item.get("strategy_fingerprint") or "") != self.strategy_fingerprint:
                continue
            accepted.append(item)
        passed = bool(accepted) if self.require_online_outbox else True
        return {
            "passed": passed,
            "publishable": passed,
            "capability": self.capability,
            "reason": "online_outbox_confirmed" if passed else "no_matching_online_outbox",
            "confirmed_source": "online_outbox_only",
            "requested_codes": sorted(codes),
            "events": accepted,
        }


class CausalObserver:
    """Independent per-symbol prefix observer.

    No historical final snapshot is accepted as an online event.  ``observe``
    returns a blocked result while capability is disabled and never fabricates
    a confirmed event.  Enabling it requires an explicit strategy fingerprint,
    a state path scoped to the symbol, and caller-supplied verified clocks.
    """

    def __init__(
        self,
        *,
        symbol: str,
        base_level: str = "5M",
        state_root: str | Path | None = None,
        strategy: Mapping[str, Any] | str | None = None,
        strategy_fingerprint_value: str | None = None,
        fingerprint: str | None = None,
        enabled: bool = False,
    ) -> None:
        self.symbol = str(symbol).strip().upper()
        self.base_level = str(base_level).strip().upper()
        supplied_fp = str(strategy_fingerprint_value or fingerprint or "").strip()
        if supplied_fp:
            self.strategy_fp = supplied_fp
        elif isinstance(strategy, str) and len(strategy.strip()) == 64 and all(ch in "0123456789abcdefABCDEF" for ch in strategy.strip()):
            self.strategy_fp = strategy.strip().lower()
        else:
            self.strategy_fp = strategy_fingerprint(strategy or "") if strategy is not None else ""
        self.gate = CausalGate(enabled=bool(enabled), strategy_fingerprint=self.strategy_fp)
        self.state_path: Path | None = None
        self._orchestrator: OnlineBspOrchestrator | None = None
        if state_root is not None:
            root = Path(state_root)
            root.mkdir(parents=True, exist_ok=True)
            safe = self.symbol.replace(".", "_").replace("/", "_")
            fp = self.strategy_fp[:16] or "disabled"
            self.state_path = root / f"{safe}_{self.base_level}_{fp}.json"
        if self.gate.capability == "enabled" and self.state_path is not None:
            self._orchestrator = OnlineBspOrchestrator(
                symbol=self.symbol,
                base_level=self.base_level,
                state_path=self.state_path,
            )

    @property
    def capability(self) -> str:
        return self.gate.capability

    def blocked(self, *, reason: str = CAPABILITY_REASON, clock: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return {
            "schema_version": CAUSAL_SCHEMA_VERSION,
            "symbol": self.symbol,
            "base_level": self.base_level,
            "capability": CAUSAL_CAPABILITY,
            "publishable": False,
            "confirmed": [],
            "outbox": [],
            "reason": reason,
            "clock": deepcopy(dict(clock or {})),
        }

    def observe(
        self,
        *,
        event_bundle: Mapping[str, Any] | None,
        clock: Mapping[str, Any] | None,
        warmup: bool = False,
    ) -> dict[str, Any]:
        if self._orchestrator is None or event_bundle is None or clock is None:
            return self.blocked(clock=clock)
        # The orchestrator validates snapshot revision, closed-bar cutoff,
        # root evidence, and gap continuity.  Any failure is a barrier, never
        # a fallback to the historical snapshot.
        try:
            snapshot = self._orchestrator.observe(event_bundle=event_bundle, clock=clock, warmup=warmup)
        except Exception as exc:
            try:
                snapshot = self._orchestrator.record_blocked_observation(
                    clock=clock,
                    reason="causal_observation_rejected",
                    details={"error": str(exc)},
                )
            except Exception:
                return self.blocked(reason=f"causal_observation_rejected: {exc}", clock=clock)
        # ``snapshot.outbox`` is a durable cumulative journal.  Publication
        # must be based only on the decision emitted by this observation;
        # replaying an old signal after a gap/barrier would be state
        # contamination and a current/realtime time-travel claim.
        current_decision = snapshot.get("current_decision")
        current_signal = (
            dict(current_decision.get("signal"))
            if isinstance(current_decision, Mapping)
            and current_decision.get("emitted") is True
            and isinstance(current_decision.get("signal"), Mapping)
            else None
        )
        outbox = (
            [
                {
                    **current_signal,
                    "strategy_fingerprint": self.strategy_fp,
                    "online_provenance": {
                        "schema_version": CAUSAL_SCHEMA_VERSION,
                        "confirmed_source": "online_outbox_only",
                        "strategy_fingerprint": self.strategy_fp,
                    },
                }
            ]
            if current_signal is not None
            else []
        )
        gate = self.gate.evaluate(outbox=outbox)
        return {
            "schema_version": CAUSAL_SCHEMA_VERSION,
            "symbol": self.symbol,
            "base_level": self.base_level,
            "capability": self.capability,
            "publishable": gate["publishable"],
            "confirmed": gate["events"],
            "outbox": outbox,
            "gate": gate,
            "snapshot": snapshot,
        }

    def current_publish_gate(self, snapshot: Mapping[str, Any] | None = None) -> dict[str, Any]:
        payload = snapshot if isinstance(snapshot, Mapping) else {}
        decision = payload.get("current_decision")
        signal = (
            dict(decision.get("signal"))
            if isinstance(decision, Mapping)
            and decision.get("emitted") is True
            and isinstance(decision.get("signal"), Mapping)
            else None
        )
        return self.gate.evaluate(outbox=[signal] if signal is not None else ())


def daily_snapshot_causal_gate(coverage: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Gate used by supervisor: snapshot reports cannot claim current 2B/2S."""
    payload = dict(coverage or {})
    try:
        outbox_count = int(payload.get("causal_online_outbox_count") or 0)
    except (TypeError, ValueError):
        outbox_count = 0
    ready = (
        str(payload.get("causal_observer_capability") or "").lower() == "enabled"
        and payload.get("causal_observer_ready") is True
        and payload.get("current_second_class_publishable") is True
        and outbox_count > 0
    )
    return {
        "passed": bool(ready),
        "publishable": bool(ready),
        "capability": str(payload.get("causal_observer_capability") or CAUSAL_CAPABILITY),
        "reason": "causal_capability_ready" if ready else CAPABILITY_REASON,
        "current_2b_2s_confirmed": bool(ready),
    }


__all__ = [
    "CAUSAL_CAPABILITY",
    "CAUSAL_SCHEMA_VERSION",
    "CAPABILITY_REASON",
    "CausalGate",
    "CausalObserver",
    "daily_snapshot_causal_gate",
    "strategy_fingerprint",
]
