"""Prefix-by-prefix BSP state orchestration with causal publication isolation."""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping

from ..events import BSP_RULES_REVISION, bsp_event_revision
from ..market_structure_snapshot import (
    RULES_REVISION as MARKET_STRUCTURE_RULES_REVISION,
    SCHEMA_VERSION as MARKET_STRUCTURE_SNAPSHOT_SCHEMA_VERSION,
    build_blocked_structure_snapshot,
)
from ..trade_opportunities import opportunity_metadata, opportunity_source, paired_opportunity_id, same_trade_return
from .anchor_ledger import append_realtime_first_class_anchor
from .clock import validate_observation_clock
from .identity import stable_hypothesis_id, stable_signal_id
from .journal import append_transition, atomic_write_state
from .l0_trend_turn_anchor import (
    ANCHOR_KIND,
    ANCHOR_SCHEMA,
    append_realtime_l0_trend_turn_anchor,
    validate_realtime_l0_trend_turn_anchor,
)
from .observers import observe_event_state


TERMINAL_STATES = {
    "EMITTED",
    "CANCELLED",
    "SUPERSEDED",
    "BACKFILLED_HISTORICAL_ANCHOR",
}


def current_observation_signals(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Read this observation's batch, with the legacy one-signal fallback."""
    decision = snapshot.get("current_decision") or {}
    if decision.get("emitted") is not True:
        return []
    rows = snapshot.get("current_signals")
    if rows is None:
        rows = [decision.get("signal")]
    return [dict(row) for row in rows if isinstance(row, Mapping)]


def _without_online_internal_fields(event: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: deepcopy(value)
        for key, value in dict(event).items()
        if not str(key).startswith("_online_")
    }


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _is_legacy_project_rules_revision(value: Any) -> bool:
    text = str(value or "")
    return bool(
        text.startswith((
            "chan-l1-bsp-history-all-families-current-nesting-l0-movement-v",
            "chan-l1-bsp-complete-ac-ddgg-second-anchor-v",
        ))
        and text != BSP_RULES_REVISION
    )


def _persisted_state_needs_rules_upgrade(payload: Mapping[str, Any]) -> bool:
    if _is_legacy_project_rules_revision(
        dict(payload.get("last_clock") or {}).get("rules_revision")
    ):
        return True
    for row in (
        payload.get("realtime_first_class_anchor_ledger") or [],
        payload.get("realtime_l0_trend_turn_anchor_ledger") or [],
    ):
        for record in row:
            if not isinstance(record, Mapping):
                continue
            event = record.get("event")
            record_revision = dict(record.get("revisions") or {}).get(
                "bsp_rules_revision"
            )
            event_revision = (
                dict(event.get("revisions") or {}).get("bsp_rules_revision")
                if isinstance(event, Mapping)
                else None
            )
            if _is_legacy_project_rules_revision(
                record_revision
            ) or _is_legacy_project_rules_revision(event_revision):
                return True
    return False


def _prospective_tail_identity(event: Mapping[str, Any]) -> tuple[str, str]:
    """Return the stable prospective tail identity used for lane replacement."""
    tail = dict(event.get("prospective_tail") or {})
    return (
        str(tail.get("tail_id") or ""),
        str(event.get("side") or "").strip().lower(),
    )


def _is_causal_second_event(event: Mapping[str, Any]) -> bool:
    return bool(
        str(event.get("bsp_family") or "") == "second"
        and str(event.get("second_class_path") or "")
        == "small_level_to_large_level_engineering_anchor"
    )


def _is_same_level_second_event(event: Mapping[str, Any]) -> bool:
    return bool(
        str(event.get("bsp_family") or "") == "second"
        and str(event.get("second_class_path") or "")
        == "same_level_realtime_first_anchor"
    )


class OnlineBspOrchestrator:
    """Consume only successively prefix-recomputed official BSP snapshots.

    This layer never rebuilds levels or centers.  It records what was knowable
    at each closed-bar cutoff and physically separates realtime publication
    from later historical annotations.
    """

    def __init__(
        self,
        *,
        symbol: str,
        base_level: str,
        state_path: Path | str | None = None,
    ) -> None:
        self.symbol = str(symbol).strip().upper()
        self.base_level = str(base_level).strip().upper()
        self.state_path = Path(state_path) if state_path else None
        self._state = self._load_or_initialize()

    def _load_or_initialize(self) -> dict[str, Any]:
        if self.state_path and self.state_path.is_file():
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
            if payload.get("schema_version") != "chan_bsp_online_state_v1":
                raise ValueError("unsupported online state schema")
            scope = dict(payload.get("scope") or {})
            if (
                str(scope.get("symbol") or "").upper() != self.symbol
                or str(scope.get("base_level") or "").upper() != self.base_level
            ):
                raise ValueError("online state scope mismatch")
            payload.setdefault("blocked_observations", [])
            payload.setdefault("pending_blocked_gap_recovery", False)
            # A persisted false flag cannot bypass a mandatory rule upgrade.
            payload["pending_rules_upgrade"] = bool(
                payload.get("pending_rules_upgrade")
            ) or _persisted_state_needs_rules_upgrade(payload)
            payload.setdefault("market_structure_snapshot", {})
            payload.setdefault("last_reconciliation_clock", {})
            payload.setdefault("realtime_l0_trend_turn_anchor_ledger", [])
            if "retired_event_ids" not in payload:
                payload["retired_event_ids"] = sorted({
                    str(row["event_id"]) for row in payload.get("signal_journal") or []
                    if row.get("to_state") == "CANCELLED"
                    and str(row.get("event_id") or "").startswith("bsp_")
                    and row.get("reason") != "rules_revision_changed"
                })
            # ``snapshot()`` intentionally exports only ``open_setups`` and
            # removes the internal mapping.  Rehydrate that public list when
            # loading a state written by the previous cycle; otherwise the
            # next append crashes in ``snapshot`` with ``KeyError: setups``.
            if not isinstance(payload.get("setups"), Mapping):
                payload["setups"] = {
                    str(
                        setup.get("setup_id")
                        or setup.get("event_id")
                        or f"setup-{position}"
                    ): dict(setup)
                    for position, setup in enumerate(payload.get("open_setups") or [])
                    if isinstance(setup, Mapping)
                }
            return payload
        return {
            "schema_version": "chan_bsp_online_state_v1",
            "scope": {"symbol": self.symbol, "base_level": self.base_level},
            "last_clock": {},
            "last_reconciliation_clock": {},
            "setups": {},
            "signal_journal": [],
            "outbox": [],
            "emitted_signal_ids": [],
            "retired_event_ids": [],
            "historical_annotations": [],
            "realtime_first_class_anchor_ledger": [],
            "realtime_l0_trend_turn_anchor_ledger": [],
            "blocked_observations": [],
            "pending_blocked_gap_recovery": False,
            "pending_rules_upgrade": False,
            "current_decision": {"emitted": False, "signal": None},
            "current_signals": [],
            "market_structure_snapshot": {},
        }

    def _persist(self) -> None:
        if self.state_path:
            atomic_write_state(self.state_path, self._state)

    def _cancel_open_setups_for_rule_upgrade(
        self,
        *,
        clock: Mapping[str, Any],
    ) -> None:
        """Retire every pre-upgrade setup before observing the new rules.

        Stable hypothesis identities include ``rules_revision``.  Keeping an
        old open setup alive across an identity/rule change would either join
        incompatible evidence or let the first post-upgrade snapshot publish
        a historical event.  The upgrade prefix is therefore a forced warmup:
        old setups are retained in the append-only journal as cancelled, while
        current new-rule evidence is handled by the normal warmup isolation.
        """
        for setup in self._state["setups"].values():
            if str(setup.get("state") or "") in TERMINAL_STATES:
                continue
            append_transition(
                self._state,
                setup=setup,
                to_state="CANCELLED",
                clock=dict(clock),
                reason="rules_revision_changed",
            )
        for row in self._state.get("realtime_l0_trend_turn_anchor_ledger", []):
            if str(row.get("state") or "ACTIVE") == "ACTIVE":
                row["state"] = "SUPERSEDED"
                row["status"] = "SUPERSEDED"
                row["supersede_reason"] = "rules_revision_changed"
        for row in self._state.get("realtime_first_class_anchor_ledger", []):
            event = row.get("event")
            record_revision = dict(row.get("revisions") or {}).get(
                "bsp_rules_revision"
            )
            event_revision = (
                dict(event.get("revisions") or {}).get("bsp_rules_revision")
                if isinstance(event, Mapping)
                else None
            )
            if _is_legacy_project_rules_revision(
                record_revision
            ) or _is_legacy_project_rules_revision(event_revision):
                row["state"] = "SUPERSEDED"
                row["status"] = "SUPERSEDED"
                row["supersede_reason"] = "rules_revision_changed"

    def _append_current_l0_turn_anchor_candidates(
        self,
        *,
        event_bundle: Mapping[str, Any],
        clock: Mapping[str, Any],
    ) -> None:
        """Append candidates after event detection, never before it.

        ``build_official_bsp_event_bundle`` receives the previous ledger.  The
        append happens only after this prefix has been observed, which makes a
        newly constructed L0 turn causally unavailable to the same-prefix
        second-class detector.
        """
        candidates = event_bundle.get("realtime_l0_trend_turn_anchor_candidates") or []
        if not isinstance(candidates, list):
            return
        ledger = self._state.get("realtime_l0_trend_turn_anchor_ledger", [])
        for candidate in candidates:
            if not isinstance(candidate, Mapping):
                continue
            ledger = append_realtime_l0_trend_turn_anchor(
                ledger,
                event=candidate,
                clock=clock,
            )
        self._state["realtime_l0_trend_turn_anchor_ledger"] = ledger

    def _supersede_l0_turn_anchors(self, *, reason: str) -> None:
        for row in self._state.get("realtime_l0_trend_turn_anchor_ledger", []):
            if str(row.get("state") or "ACTIVE") != "ACTIVE":
                continue
            row["state"] = "SUPERSEDED"
            row["status"] = "SUPERSEDED"
            row["supersede_reason"] = str(reason)

    def record_blocked_observation(
        self,
        *,
        clock: Mapping[str, Any],
        reason: str,
        details: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Consume an unusable closed prefix as a causal continuity barrier.

        A closed bar whose official bundle failed validation cannot be skipped:
        the structure may have changed during that prefix.  Persisting the
        clock, cancelling every open setup, and forcing the next valid prefix
        through warmup prevents an event discovered across the gap from being
        republished as realtime evidence.
        """

        previous_clock = dict(self._state.get("last_clock") or {})
        normalized_clock = validate_observation_clock(
            clock,
            previous_clock=previous_clock or None,
            events=(),
        )
        cancelled_ids: list[str] = []
        for hypothesis_id, setup in self._state["setups"].items():
            if str(setup.get("state") or "") in TERMINAL_STATES:
                continue
            append_transition(
                self._state,
                setup=setup,
                to_state="CANCELLED",
                clock=normalized_clock,
                reason="blocked_official_bundle_contract_failure",
            )
            cancelled_ids.append(str(hypothesis_id))
        self._supersede_l0_turn_anchors(
            reason="blocked_official_bundle_contract_failure"
        )
        self._state["blocked_observations"].append(
            {
                "schema_version": "chan_bsp_blocked_observation_v1",
                **normalized_clock,
                "reason": str(reason),
                "details": deepcopy(dict(details or {})),
                "cancelled_open_setup_ids": cancelled_ids,
                "barrier_active": True,
            }
        )
        self._state["pending_blocked_gap_recovery"] = True
        self._state["current_decision"] = {"emitted": False, "signal": None}
        self._state["current_signals"] = []
        self._state["market_structure_snapshot"] = (
            build_blocked_structure_snapshot(
                symbol=self.symbol,
                base_level=self.base_level,
                clock=normalized_clock,
                reason=str(reason),
                details=details,
            )
        )
        self._state["last_clock"] = normalized_clock
        self._persist()
        return self.snapshot()

    def invalidate_nonadvancing_observation(
        self,
        *,
        reason: str,
        details: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Fail closed when no newer closed-bar clock can be consumed.

        Missing input rows or a same-bar structure revision conflict cannot be
        passed to ``record_blocked_observation`` because there is no valid
        advancing clock.  Keeping the prior market snapshot would falsely
        present it as current.  This method invalidates that snapshot, retires
        open causal setups, and forces the next real closed prefix to warm up
        without manufacturing a new clock.
        """

        clock = deepcopy(dict(self._state.get("last_clock") or {}))
        cancelled_ids: list[str] = []
        if clock:
            for hypothesis_id, setup in self._state["setups"].items():
                if str(setup.get("state") or "") in TERMINAL_STATES:
                    continue
                append_transition(
                    self._state,
                    setup=setup,
                    to_state="CANCELLED",
                    clock=clock,
                    reason="nonadvancing_official_observation_invalidated",
                )
                cancelled_ids.append(str(hypothesis_id))
        self._supersede_l0_turn_anchors(
            reason="nonadvancing_official_observation_invalidated"
        )
        self._state["blocked_observations"].append(
            {
                "schema_version": "chan_bsp_blocked_observation_v1",
                **clock,
                "reason": str(reason),
                "details": deepcopy(dict(details or {})),
                "cancelled_open_setup_ids": cancelled_ids,
                "barrier_active": True,
                "nonadvancing": True,
            }
        )
        self._state["pending_blocked_gap_recovery"] = True
        self._state["current_decision"] = {"emitted": False, "signal": None}
        self._state["current_signals"] = []
        self._state["market_structure_snapshot"] = (
            build_blocked_structure_snapshot(
                symbol=self.symbol,
                base_level=self.base_level,
                clock=clock,
                reason=str(reason),
                details=details,
            )
        )
        self._persist()
        return self.snapshot()

    def _validate_bundle(
        self,
        event_bundle: Mapping[str, Any],
        *,
        include_prospective: bool = True,
    ) -> list[dict[str, Any]]:
        if str(event_bundle.get("schema_version") or "") != "chan_bsp_events_v1":
            raise ValueError("unsupported official BSP event bundle schema")
        if str(event_bundle.get("status") or "") != "ok":
            raise ValueError("official BSP event bundle must have status=ok")
        if str(event_bundle.get("official_engine") or "") != "sidepath_same_level":
            raise ValueError("online observer accepts official sidepath output only")
        if dict(event_bundle.get("input_validation") or {}).get("passed") is not True:
            raise ValueError("official sidepath contract validation must pass")
        if str(event_bundle.get("symbol") or "").upper() != self.symbol:
            raise ValueError("official BSP event bundle symbol mismatch")
        if str(event_bundle.get("base_level") or "").upper() != self.base_level:
            raise ValueError("official BSP event bundle base level mismatch")
        events = [
            {
                **deepcopy(dict(event)),
                "_online_source_lane": "formal_events",
            }
            for event in (event_bundle.get("events") or [])
            if isinstance(event, Mapping)
        ]
        if include_prospective:
            events.extend(
                {
                    **deepcopy(dict(event)),
                    "_online_source_lane": "prospective_tail_setups",
                }
                for event in (event_bundle.get("prospective_tail_setups") or [])
                if isinstance(event, Mapping)
            )
        for event in events:
            if str(event.get("target_level") or "").upper() != "L1":
                raise ValueError("online production observer accepts target_level=L1 only")
            if (
                str(event.get("symbol") or "").upper() != self.symbol
                or str(event.get("base_level") or "").upper() != self.base_level
            ):
                raise ValueError("online BSP event scope mismatch")
            if str(event.get("_online_source_lane") or "") == "formal_events":
                if str(event.get("schema_version") or "") != "chan_bsp_event_v1":
                    raise ValueError("formal online lane accepts chan_bsp_event_v1 only")
                public_event = _without_online_internal_fields(event)
                if (
                    not str(public_event.get("event_revision") or "")
                    or str(public_event.get("event_revision") or "")
                    != bsp_event_revision(public_event)
                ):
                    raise ValueError("formal BSP event revision is invalid")
        return events

    @staticmethod
    def _validate_causal_binding(
        *,
        event_bundle: Mapping[str, Any],
        clock: Mapping[str, Any],
        events: list[dict[str, Any]],
    ) -> None:
        bundle_revision = str(event_bundle.get("snapshot_revision") or "")
        clock_revision = str(clock.get("snapshot_revision") or "")
        if not bundle_revision or bundle_revision != clock_revision:
            raise ValueError("event bundle and observation clock snapshot revision mismatch")
        try:
            bundle_cutoff = int(event_bundle.get("as_of_root_l0_idx"))
        except (TypeError, ValueError):
            raise ValueError("event bundle root-L0 cutoff is missing") from None
        for event in events:
            as_of = dict(event.get("as_of") or {})
            try:
                event_cutoff = int(as_of.get("root_l0_idx"))
            except (TypeError, ValueError):
                raise ValueError("event root-L0 cutoff is missing") from None
            if as_of.get("verified") is not True or event_cutoff != bundle_cutoff:
                raise ValueError("event cutoff is not verified against bundle cutoff")
            event_snapshot = str(as_of.get("snapshot_revision") or "")
            if event_snapshot and event_snapshot != bundle_revision:
                raise ValueError("event snapshot revision differs from bundle snapshot revision")
            if str(event.get("_online_source_lane") or "") == "formal_events":
                event_rules_revision = str(
                    dict(event.get("revisions") or {}).get(
                        "bsp_rules_revision"
                    )
                    or ""
                )
                if (
                    not event_rules_revision
                    or event_rules_revision != str(clock["rules_revision"])
                ):
                    raise ValueError(
                        "formal BSP event rules revision differs from observation clock"
                    )
            top_level_cutoff = event.get("as_of_root_l0_idx")
            if top_level_cutoff not in (None, "") and int(top_level_cutoff) != bundle_cutoff:
                raise ValueError("event top-level root-L0 cutoff differs from bundle cutoff")

            locator = dict(event.get("locator_confirmation") or {})
            single_root_fields = (
                ("event.evidence_complete_at_root_l0_idx", event.get("evidence_complete_at_root_l0_idx")),
                (
                    "locator_confirmation.evidence_complete_at_root_l0_idx",
                    locator.get("evidence_complete_at_root_l0_idx"),
                ),
            )
            root_list_fields = [
                (
                    f"{key}.root_l0_segment_indices",
                    dict(event.get(key) or {}).get("root_l0_segment_indices"),
                )
                for key in (
                    "critical_leg",
                    "leave_leg",
                    "return_leg",
                    "departure_leg",
                    "anchor_surrogate",
                    "prospective_tail",
                )
            ]
            root_list_fields.extend(
                [
                    (
                        "center.core_root_l0_segment_indices",
                        dict(event.get("center") or {}).get(
                            "core_root_l0_segment_indices"
                        ),
                    ),
                    (
                        "locator_confirmation.critical_parent_root_l0_indices",
                        locator.get("critical_parent_root_l0_indices"),
                    ),
                ]
            )
            for label, raw in single_root_fields:
                if raw in (None, ""):
                    continue
                try:
                    root = int(raw)
                except (TypeError, ValueError):
                    raise ValueError(f"{label} is not a valid root-L0 index") from None
                if root > bundle_cutoff:
                    raise ValueError(
                        f"event contains future root-L0 evidence in {label}"
                    )
            for label, raw in root_list_fields:
                if raw in (None, ""):
                    continue
                if not isinstance(raw, (list, tuple)):
                    raise ValueError(f"{label} is not a root-L0 index list")
                try:
                    roots = [int(value) for value in raw]
                except (TypeError, ValueError):
                    raise ValueError(f"{label} contains an invalid root-L0 index") from None
                if any(root > bundle_cutoff for root in roots):
                    raise ValueError(
                        f"event contains future root-L0 evidence in {label}"
                    )

            if (
                str(locator.get("status") or "") == "CONFIRMED"
                and locator.get("is_current_snapshot_tail") is True
            ):
                locator_root = locator.get("evidence_complete_at_root_l0_idx")
                if locator_root in (None, ""):
                    raise ValueError(
                        "current-tail locator evidence root is missing"
                    )
                if int(locator_root) != bundle_cutoff:
                    raise ValueError(
                        "current-tail locator evidence root differs from bundle cutoff"
                    )
                top_evidence_root = event.get("evidence_complete_at_root_l0_idx")
                if (
                    top_evidence_root not in (None, "")
                    and int(top_evidence_root) != bundle_cutoff
                ):
                    raise ValueError(
                        "current-tail event evidence root differs from bundle cutoff"
                    )
        candidates = event_bundle.get(
            "realtime_l0_trend_turn_anchor_candidates"
        ) or []
        if not isinstance(candidates, list):
            raise ValueError(
                "realtime L0 trend-turn anchor candidates must be a list"
            )
        for candidate in candidates:
            if not isinstance(candidate, Mapping):
                raise ValueError(
                    "realtime L0 trend-turn anchor candidate is invalid"
                )
            probe = {
                "schema_version": "realtime_l0_trend_turn_anchor_v1",
                "event_id": str(candidate.get("event_id") or ""),
                "event_revision": str(candidate.get("event_revision") or ""),
                "anchor_kind": str(candidate.get("anchor_kind") or ANCHOR_KIND),
                "anchor_schema": str(candidate.get("anchor_schema") or ANCHOR_SCHEMA),
                "is_backfilled": False,
                "state": "ACTIVE",
                "status": "ACTIVE",
                "causal_leg_source_fingerprint": str(
                    dict(candidate.get("causal_leg") or {}).get(
                        "source_fingerprint"
                    )
                    or ""
                ),
                "event": dict(candidate),
            }
            valid, reason = validate_realtime_l0_trend_turn_anchor(
                probe,
                current_cutoff=bundle_cutoff,
            )
            if not valid:
                raise ValueError(
                    "realtime L0 trend-turn anchor candidate is invalid: "
                    + str(reason)
                )
            candidate_as_of = dict(candidate.get("as_of") or {})
            if candidate_as_of.get("verified") is not True:
                raise ValueError(
                    "realtime L0 trend-turn anchor candidate cutoff is unverified"
                )
            candidate_snapshot = str(
                candidate_as_of.get("snapshot_revision") or ""
            )
            if candidate_snapshot and candidate_snapshot != bundle_revision:
                raise ValueError(
                    "realtime L0 trend-turn anchor candidate snapshot revision differs"
                )

    def _validated_market_structure_snapshot(
        self,
        *,
        event_bundle: Mapping[str, Any],
        clock: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        """Validate a present v1 snapshot; tolerate only legacy absence."""
        raw = event_bundle.get("market_structure_snapshot")
        if raw is None:
            return None
        if not isinstance(raw, Mapping):
            raise ValueError("market structure snapshot must be a mapping")
        snapshot = deepcopy(dict(raw))
        if (
            str(snapshot.get("schema_version") or "")
            != MARKET_STRUCTURE_SNAPSHOT_SCHEMA_VERSION
        ):
            raise ValueError("unsupported market structure snapshot schema")
        if str(snapshot.get("status") or "") not in {
            "ok",
            "no_confirmed_center",
            "unavailable",
            "conflict",
        }:
            raise ValueError("market structure snapshot status is invalid")
        if (
            str(snapshot.get("rules_revision") or "")
            != MARKET_STRUCTURE_RULES_REVISION
        ):
            raise ValueError("market structure snapshot rules revision mismatch")
        scope = dict(snapshot.get("scope") or {})
        if (
            str(scope.get("symbol") or "").upper() != self.symbol
            or str(scope.get("base_level") or "").upper()
            != self.base_level
            or str(scope.get("target_level") or "").upper() != "L1"
        ):
            raise ValueError("market structure snapshot scope mismatch")
        as_of = dict(snapshot.get("as_of") or {})
        bundle_revision = str(event_bundle.get("snapshot_revision") or "")
        if (
            not bundle_revision
            or str(
                as_of.get("source_structure_snapshot_revision") or ""
            )
            != bundle_revision
        ):
            raise ValueError(
                "market structure snapshot source revision mismatch"
            )
        if _int_or_none(as_of.get("root_l0_idx")) != _int_or_none(
            event_bundle.get("as_of_root_l0_idx")
        ):
            raise ValueError("market structure snapshot root cutoff mismatch")
        if (
            str(as_of.get("bar_close_time") or "")
            != str(clock.get("as_of_bar_close_time") or "")
        ):
            raise ValueError("market structure snapshot closed-bar mismatch")
        if not str(snapshot.get("snapshot_revision") or ""):
            raise ValueError("market structure snapshot revision is missing")
        decision = dict(snapshot.get("decision") or {})
        if (
            decision.get("entry_authorized") is not False
            or decision.get("ea_export_allowed") is not False
        ):
            raise ValueError(
                "market structure snapshot must remain analysis-only"
            )
        return snapshot

    def _new_setup(
        self,
        *,
        hypothesis_id: str,
        event: Mapping[str, Any],
        clock: Mapping[str, Any],
    ) -> dict[str, Any]:
        setup = {
            "schema_version": "chan_bsp_online_setup_v1",
            "hypothesis_id": hypothesis_id,
            "event_id": str(event.get("event_id") or ""),
            "event_revision": str(event.get("event_revision") or ""),
            "bsp_code": str(event.get("bsp_code") or ""),
            "bsp_family": str(event.get("bsp_family") or ""),
            "side": str(event.get("side") or ""),
            "target_level": "L1",
            "state": "",
            "anchor_time": str(event.get("structure_time") or event.get("event_time") or ""),
            "first_seen_time": str(clock["as_of_bar_close_time"]),
            "first_seen_generation": int(clock["generation_seq"]),
            "evidence_complete_time": "",
            "signal_time": "",
            "decision_cutoff_time": str(clock["as_of_bar_close_time"]),
            "is_backfilled": False,
            "revisions": deepcopy(dict(event.get("revisions") or {})),
            "revision_history": [
                {
                    "event_revision": str(event.get("event_revision") or ""),
                    "first_seen_time": str(clock["as_of_bar_close_time"]),
                    "first_seen_generation": int(clock["generation_seq"]),
                }
            ],
            "last_event": _without_online_internal_fields(event),
        }
        append_transition(
            self._state,
            setup=setup,
            to_state="IDLE",
            clock=dict(clock),
            reason="setup_first_observed",
        )
        return setup

    def _backfill(
        self,
        *,
        event: Mapping[str, Any],
        clock: Mapping[str, Any],
        reason: str,
    ) -> None:
        hypothesis_id = stable_hypothesis_id(event, rules_revision=str(clock["rules_revision"]))
        current_revision = str(event.get("event_revision") or "")
        existing = next(
            (
                row
                for row in self._state["historical_annotations"]
                if str(row.get("hypothesis_id") or "") == hypothesis_id
            ),
            None,
        )
        if existing is not None:
            previous_revision = str(existing.get("event_revision") or "")
            if previous_revision == current_revision:
                return
            history = existing.setdefault("revision_history", [])
            if not history and previous_revision:
                history.append(
                    {
                        "event_revision": previous_revision,
                        "first_seen_time": str(existing.get("first_seen_time") or ""),
                        "first_seen_generation": int(
                            existing.get("first_seen_generation") or 0
                        ),
                    }
                )
            if current_revision and not any(
                str(row.get("event_revision") or "") == current_revision
                for row in history
                if isinstance(row, Mapping)
            ):
                history.append(
                    {
                        "event_revision": current_revision,
                        "first_seen_time": str(clock["as_of_bar_close_time"]),
                        "first_seen_generation": int(clock["generation_seq"]),
                    }
                )
            existing.update(
                {
                    "event_id": str(event.get("event_id") or ""),
                    "event_revision": current_revision,
                    "bsp_code": str(event.get("bsp_code") or ""),
                    "evidence_complete_time": str(
                        dict(event.get("locator_confirmation") or {}).get(
                            "confirmed_at"
                        )
                        or event.get("detected_at")
                        or existing.get("evidence_complete_time")
                        or ""
                    ),
                    "last_seen_time": str(clock["as_of_bar_close_time"]),
                    "last_seen_generation": int(clock["generation_seq"]),
                    "reason": reason,
                    "event": _without_online_internal_fields(event),
                }
            )
            return
        self._state["historical_annotations"].append(
            {
                "schema_version": "chan_bsp_historical_annotation_v1",
                "hypothesis_id": hypothesis_id,
                "event_id": str(event.get("event_id") or ""),
                "event_revision": current_revision,
                "bsp_code": str(event.get("bsp_code") or ""),
                "state": "BACKFILLED_HISTORICAL_ANCHOR",
                "anchor_time": str(event.get("structure_time") or event.get("event_time") or ""),
                "first_seen_time": str(clock["as_of_bar_close_time"]),
                "evidence_complete_time": str(
                    dict(event.get("locator_confirmation") or {}).get("confirmed_at")
                    or event.get("detected_at")
                    or ""
                ),
                "signal_time": "",
                "decision_cutoff_time": str(clock["as_of_bar_close_time"]),
                "first_seen_generation": int(clock["generation_seq"]),
                "is_backfilled": True,
                "reason": reason,
                "revision_history": [
                    {
                        "event_revision": current_revision,
                        "first_seen_time": str(clock["as_of_bar_close_time"]),
                        "first_seen_generation": int(clock["generation_seq"]),
                    }
                ],
                "event": _without_online_internal_fields(event),
            }
        )

    def _signal_payload(
        self,
        *,
        setup: Mapping[str, Any],
        event: Mapping[str, Any],
        clock: Mapping[str, Any],
    ) -> dict[str, Any]:
        hypothesis_id = str(setup["hypothesis_id"])
        return {
            "schema_version": "chan_bsp_online_signal_v1",
            "signal_id": stable_signal_id(hypothesis_id, event),
            "hypothesis_id": hypothesis_id,
            "event_id": str(event.get("event_id") or ""),
            "event_revision": str(event.get("event_revision") or ""),
            "symbol": self.symbol,
            "base_level": self.base_level,
            "target_level": "L1",
            "bsp_code": str(event.get("bsp_code") or ""),
            "bsp_family": str(event.get("bsp_family") or ""),
            "side": str(event.get("side") or ""),
            "anchor_time": str(setup.get("anchor_time") or ""),
            "first_seen_time": str(setup.get("first_seen_time") or ""),
            "evidence_complete_time": str(
                dict(event.get("locator_confirmation") or {}).get("confirmed_at")
                or event.get("detected_at")
                or clock["as_of_bar_close_time"]
            ),
            "signal_time": str(clock["as_of_bar_close_time"]),
            "decision_cutoff_time": str(clock["as_of_bar_close_time"]),
            "first_seen_generation": int(setup.get("first_seen_generation") or 0),
            "is_backfilled": False,
            "structure_revision": str(
                dict(event.get("revisions") or {}).get("structure_manifest_revision") or ""
            ),
            "macd_revision": str(
                dict(event.get("revisions") or {}).get("macd_revision")
                or dict(event.get("locator_confirmation") or {}).get("confirmation_revision")
                or ""
            ),
            "center_revision": str(
                dict(event.get("revisions") or {}).get("center_revision") or ""
            ),
            "rules_revision": str(clock["rules_revision"]),
            "delivery_status": "LOCAL_AUDIT_ONLY",
            "actionability": deepcopy(dict(event.get("actionability") or {})),
            "execution_authorization": deepcopy(
                dict(event.get("execution_authorization") or {})
            ),
            "semantic_mapping": deepcopy(dict(event.get("semantic_mapping") or {})),
        }

    def _add_opportunity_source(
        self,
        signal: dict[str, Any],
        *,
        event: Mapping[str, Any],
        clock: Mapping[str, Any],
        first_seen_time: str,
    ) -> bool:
        identity = paired_opportunity_id(event)
        if not identity:
            return False
        sources = list(signal.get("source_events") or [])
        known = signal.get("trade_opportunity_id") or next(
            (key for row in sources if (key := paired_opportunity_id(row["event"]))), "",
        )
        if known and known != identity:
            return False
        previous_source = next((row for row in sources if row["event_id"] == event.get("event_id")), None)
        if previous_source is not None:
            if known:
                return True
            if not same_trade_return(previous_source["event"], event):
                return False
            sources.remove(previous_source)
            first_seen_time = str(previous_source["first_seen_time"] or first_seen_time)
        elif not known and (
            sources
            or signal.get("event_id") != event.get("event_id")
            or signal.get("bsp_code") != event.get("bsp_code")
            or signal.get("evidence_complete_time") != event["locator_confirmation"]["confirmed_at"]
        ):
            return False
        sources.append(opportunity_source(
            _without_online_internal_fields(event), first_seen_time=first_seen_time,
        ))
        signal.update(opportunity_metadata(str(signal.get("opportunity_id") or signal["signal_id"]), sources))
        signal["trade_opportunity_id"] = identity
        signal["evidence_updated_at"] = str(clock["as_of_bar_close_time"])
        signal.setdefault("evidence_updates", []).append({
            "event_id": event["event_id"],
            "bsp_code": event["bsp_code"],
            "observed_at": str(clock["as_of_bar_close_time"]),
        })
        return True

    def _publish_ready_opportunities(
        self,
        *,
        ready: Mapping[str, list[tuple[dict[str, Any], dict[str, Any]]]],
        clock: Mapping[str, Any],
        emitted_by_id: Mapping[str, dict[str, Any]],
        emitted_by_event: Mapping[str, dict[str, Any]],
    ) -> None:
        emitted_ids = set(self._state["emitted_signal_ids"])
        current_signals = []
        for identity, records in sorted(ready.items()):
            ranked = sorted(records, key=lambda pair: (pair[1]["bsp_code"], pair[1]["event_id"]))
            existing = emitted_by_id.get(identity)
            pending = []
            for setup, event in ranked:
                duplicate = existing or emitted_by_event.get(str(event["event_id"]))
                if duplicate is None:
                    pending.append((setup, event))
                    continue
                if existing is not None:
                    self._add_opportunity_source(
                        duplicate, event=event, clock=clock,
                        first_seen_time=str(setup["first_seen_time"]),
                    )
                setup["opportunity_id"] = duplicate.get("opportunity_id") or identity
                append_transition(self._state, setup=setup, to_state="SUPERSEDED", clock=dict(clock),
                                  reason="trade_opportunity_already_emitted" if existing is not None else "event_already_emitted")
            if not pending:
                continue
            setup, event = pending[0]
            paired = paired_opportunity_id(event)
            signal = self._signal_payload(setup=setup, event=event, clock=clock)
            if paired:
                signal["signal_id"] = identity
                signal["trade_opportunity_id"] = identity
            if signal["signal_id"] in emitted_ids:
                continue
            sources = [
                opportunity_source(
                    _without_online_internal_fields(source_event),
                    first_seen_time=str(source_setup["first_seen_time"]),
                )
                for source_setup, source_event in pending
            ]
            signal.update(opportunity_metadata(identity, sources))
            earliest = min((row for row, _ in pending), key=lambda row: int(row["first_seen_generation"]))
            signal["first_seen_time"] = str(earliest["first_seen_time"])
            signal["first_seen_generation"] = int(earliest["first_seen_generation"])
            setup["opportunity_id"] = identity
            setup["evidence_complete_time"] = str(signal["evidence_complete_time"])
            setup["signal_time"] = str(signal["signal_time"])
            append_transition(self._state, setup=setup, to_state="TRIGGERED", clock=dict(clock),
                              reason="ready_at_current_closed_bar")
            append_transition(self._state, setup=setup, to_state="EMITTED", clock=dict(clock),
                              reason="local_audit_outbox_append_once")
            for other, _ in pending[1:]:
                other["opportunity_id"] = identity
                append_transition(self._state, setup=other, to_state="SUPERSEDED", clock=dict(clock),
                                  reason="same_trade_opportunity")
            self._state["emitted_signal_ids"].append(signal["signal_id"])
            self._state["outbox"].append(signal)
            emitted_ids.add(signal["signal_id"])
            current_signals.append(signal)
            self._state["realtime_first_class_anchor_ledger"] = append_realtime_first_class_anchor(
                self._state["realtime_first_class_anchor_ledger"], event=event, signal=signal,
            )
        current_signals.sort(
            key=lambda signal: (str(signal["evidence_complete_time"]), str(signal["signal_id"])),
            reverse=True,
        )
        self._state["current_signals"] = deepcopy(current_signals)
        if current_signals:
            self._state["current_decision"] = {"emitted": True, "signal": deepcopy(current_signals[0])}

    def _supersede_causal_setups_replaced_by_same_level(
        self,
        *,
        events: list[dict[str, Any]],
        clock: Mapping[str, Any],
    ) -> None:
        """Retire a causal 2B/2S watch when a realtime same-level anchor wins.

        The two lanes deliberately have different stable hypothesis identities.
        Without this explicit semantic replacement, the old causal setup would
        merely look absent from the next prefix and be reported as a generic
        cancellation, obscuring that the stronger realtime-first anchor took
        over the same prospective tail.
        """
        replacement_keys = {
            _prospective_tail_identity(event)
            for event in events
            if _is_same_level_second_event(event)
            and _prospective_tail_identity(event)[0]
        }
        if not replacement_keys:
            return
        for setup in self._state["setups"].values():
            if str(setup.get("state") or "") in TERMINAL_STATES:
                continue
            last_event = dict(setup.get("last_event") or {})
            if not _is_causal_second_event(last_event):
                continue
            if _prospective_tail_identity(last_event) not in replacement_keys:
                continue
            append_transition(
                self._state,
                setup=setup,
                to_state="SUPERSEDED",
                clock=dict(clock),
                reason="same_level_realtime_anchor_replaced_causal_setup",
            )

    @staticmethod
    def _deduplicate_hypotheses(
        events: list[dict[str, Any]],
        *,
        rules_revision: str,
    ) -> list[dict[str, Any]]:
        """Prefer a formal event when a tail WATCH resolves in the same prefix."""
        by_hypothesis: dict[str, dict[str, Any]] = {}
        for event in sorted(
            events,
            key=lambda row: (
                row.get("is_prospective") is True or row.get("schema_version") != "chan_bsp_event_v1",
                str(row.get("event_id") or ""), str(row.get("event_revision") or ""),
            ),
        ):
            hypothesis_id = stable_hypothesis_id(
                event,
                rules_revision=rules_revision,
            )
            by_hypothesis.setdefault(hypothesis_id, event)
        return [by_hypothesis[hypothesis_id] for hypothesis_id in sorted(by_hypothesis)]

    def observe(
        self,
        *,
        event_bundle: Mapping[str, Any],
        clock: Mapping[str, Any],
        warmup: bool = False,
    ) -> dict[str, Any]:
        events = self._validate_bundle(event_bundle, include_prospective=True)
        updates = self._validate_bundle(
            {**event_bundle, "events": event_bundle.get("opportunity_evidence_updates") or []},
            include_prospective=False,
        )
        previous_clock = dict(self._state.get("last_clock") or {})
        # A rule upgrade may rebuild the last closed prefix without a new bar.
        # Accept that exact clock only for explicit warmup; the upgrade path
        # cancels prior setups and never emits historical events.
        same_bar_rule_upgrade = bool(
            warmup
            and previous_clock.get("rules_revision")
            and str(previous_clock["rules_revision"]) != str(clock.get("rules_revision") or "")
            and int(clock.get("as_of_bar_seq", -1)) == int(previous_clock.get("as_of_bar_seq", -1))
            and str(clock.get("as_of_bar_close_time") or "") == str(previous_clock.get("as_of_bar_close_time") or "")
            and int(clock.get("generation_seq", -1)) > int(previous_clock.get("generation_seq", -1))
        )
        normalized_clock = validate_observation_clock(
            clock,
            previous_clock=None if same_bar_rule_upgrade else (previous_clock or None),
            events=[*events, *updates],
        )
        previous_rules_revision = str(previous_clock.get("rules_revision") or "")
        blocked_gap_recovery = bool(
            self._state.get("pending_blocked_gap_recovery")
        )
        rules_revision_changed = bool(
            previous_rules_revision
            and previous_rules_revision
            != str(normalized_clock["rules_revision"])
        ) or bool(self._state.get("pending_rules_upgrade"))
        self._validate_causal_binding(
            event_bundle=event_bundle,
            clock=normalized_clock,
            events=[*events, *updates],
        )
        market_structure_snapshot = (
            self._validated_market_structure_snapshot(
                event_bundle=event_bundle,
                clock=normalized_clock,
            )
        )
        if market_structure_snapshot is not None:
            self._state["market_structure_snapshot"] = (
                market_structure_snapshot
            )
        events = self._deduplicate_hypotheses(
            events,
            rules_revision=str(normalized_clock["rules_revision"]),
        )
        self._state["current_decision"] = {"emitted": False, "signal": None}
        self._state["current_signals"] = []
        emitted_by_id = {
            str(key): signal for signal in self._state["outbox"]
            if (key := signal.get("trade_opportunity_id") or signal.get("opportunity_id"))
        }
        emitted_by_event = {
            str(source["event_id"]): signal for signal in self._state["outbox"]
            for source in signal.get("source_events") or [signal] if source.get("event_id")
        }
        if rules_revision_changed:
            self._cancel_open_setups_for_rule_upgrade(clock=normalized_clock)
        isolated = warmup or rules_revision_changed or blocked_gap_recovery
        for event in events if isolated else [*events, *updates]:
            prior = emitted_by_event.get(str(event.get("event_id") or ""))
            if prior is not None and self._add_opportunity_source(
                prior, event=event, clock=normalized_clock,
                first_seen_time=str(prior.get("first_seen_time") or ""),
            ):
                emitted_by_id[str(prior["trade_opportunity_id"])] = prior
        if isolated:
            for event in events:
                locator = dict(event.get("locator_confirmation") or {})
                analysis_state = str(event.get("analysis_state") or event.get("state") or "")
                hypothesis_id = stable_hypothesis_id(
                    event,
                    rules_revision=str(normalized_clock["rules_revision"]),
                )
                unresolved = (
                    analysis_state == "STRUCTURAL_CANDIDATE"
                    and str(locator.get("status") or "") != "CONFIRMED"
                    and locator.get("is_current_snapshot_tail") is True
                )
                if not unresolved:
                    self._backfill(
                        event=event,
                        clock=normalized_clock,
                        reason=(
                            "blocked_gap_recovery_never_publish"
                            if blocked_gap_recovery
                            else "initial_or_upgrade_warmup_never_publish"
                        ),
                    )
                    continue
                existing_setup = self._state["setups"].get(hypothesis_id)
                if (
                    existing_setup is not None
                    and str(existing_setup.get("state") or "")
                    in TERMINAL_STATES
                ):
                    continue
                setup = self._new_setup(
                    hypothesis_id=hypothesis_id,
                    event=event,
                    clock=normalized_clock,
                )
                target_state = observe_event_state(event)
                if target_state != "IDLE":
                    append_transition(
                        self._state,
                        setup=setup,
                        to_state=target_state,
                        clock=normalized_clock,
                        reason="warmup_unfinished_setup_observed",
                )
                self._state["setups"][hypothesis_id] = setup
            if blocked_gap_recovery:
                self._state["pending_blocked_gap_recovery"] = False
                for blocked in self._state["blocked_observations"]:
                    if blocked.get("barrier_active") is not True:
                        continue
                    blocked["barrier_active"] = False
                    blocked["recovered_at"] = str(
                        normalized_clock["as_of_bar_close_time"]
                    )
                    blocked["recovered_generation"] = int(
                        normalized_clock["generation_seq"]
                    )
            # Warmup also performs detection, so persist any causal L0-turn
            # candidates after detection and before returning.  They remain
            # invisible to this prefix's second-class pass and are available
            # only to the next prefix.
            self._append_current_l0_turn_anchor_candidates(
                event_bundle=event_bundle,
                clock=normalized_clock,
            )
            self._state["pending_rules_upgrade"] = False
            self._state["last_clock"] = normalized_clock
            self._persist()
            return self.snapshot()

        backfilled_ids = {
            str(row.get("hypothesis_id") or "")
            for row in self._state["historical_annotations"]
        }
        retired_events = set(self._state["retired_event_ids"])
        backfilled_opportunities = {
            identity
            for row in self._state["historical_annotations"]
            if (identity := paired_opportunity_id(row.get("event") or {}))
        }
        for event in updates:
            signal = emitted_by_id.get(paired_opportunity_id(event))
            if signal is not None:
                hypothesis_id = stable_hypothesis_id(event, rules_revision=str(normalized_clock["rules_revision"]))
                earlier = self._state["setups"].get(hypothesis_id) or {}
                self._add_opportunity_source(
                    signal, event=event, clock=normalized_clock,
                    first_seen_time=str(earlier.get("first_seen_time") or normalized_clock["as_of_bar_close_time"]),
                )
        ready: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
        seen: set[str] = set()
        setups = self._state["setups"]
        self._supersede_causal_setups_replaced_by_same_level(
            events=events,
            clock=normalized_clock,
        )
        for event in events:
            hypothesis_id = stable_hypothesis_id(
                event, rules_revision=str(normalized_clock["rules_revision"])
            )
            locator = dict(event.get("locator_confirmation") or {})
            analysis_state = str(
                event.get("analysis_state") or event.get("state") or ""
            )
            stale_unresolved_candidate = (
                analysis_state == "STRUCTURAL_CANDIDATE"
                and str(locator.get("status") or "") != "CONFIRMED"
                and locator.get("is_current_snapshot_tail") is not True
            )
            if stale_unresolved_candidate:
                existing_setup = setups.get(hypothesis_id)
                if (
                    existing_setup is not None
                    and str(existing_setup.get("state") or "") not in TERMINAL_STATES
                ):
                    append_transition(
                        self._state,
                        setup=existing_setup,
                        to_state="CANCELLED",
                        clock=normalized_clock,
                        reason="candidate_no_longer_at_current_snapshot_tail",
                    )
                self._backfill(
                    event=event,
                    clock=normalized_clock,
                    reason="non_current_tail_candidate_never_publish",
                )
                seen.add(hypothesis_id)
                continue
            if hypothesis_id in backfilled_ids or event.get("event_id") in retired_events:
                continue
            seen.add(hypothesis_id)
            setup = setups.get(hypothesis_id)
            if setup and str(setup.get("state") or "") == "EMITTED":
                continue
            if setup and str(setup.get("state") or "") in TERMINAL_STATES:
                # Formal cancellation/supersession is a permanent tombstone.
                # Reopening after a later revision would turn backfilled
                # historical evidence into a new realtime setup.
                continue
            if setup is None:
                setup = self._new_setup(
                    hypothesis_id=hypothesis_id,
                    event=event,
                    clock=normalized_clock,
                )
                setups[hypothesis_id] = setup
            previous_revision = str(setup.get("event_revision") or "")
            current_revision = str(event.get("event_revision") or "")
            if previous_revision != current_revision:
                history = setup.setdefault("revision_history", [])
                if not any(
                    str(row.get("event_revision") or "") == current_revision
                    for row in history
                    if isinstance(row, Mapping)
                ):
                    history.append(
                        {
                            "event_revision": current_revision,
                            "first_seen_time": str(normalized_clock["as_of_bar_close_time"]),
                            "first_seen_generation": int(normalized_clock["generation_seq"]),
                        }
                    )
            setup["event_id"] = str(event.get("event_id") or "")
            setup["event_revision"] = current_revision
            setup["revisions"] = deepcopy(dict(event.get("revisions") or {}))
            setup["last_event"] = _without_online_internal_fields(event)
            target_state = observe_event_state(event)
            if str(setup.get("state") or "") != target_state:
                append_transition(
                    self._state,
                    setup=setup,
                    to_state=target_state,
                    clock=normalized_clock,
                    reason=(
                        str(dict(event.get("invalidation") or {}).get("reason")
                            or "structural_event_hard_invalidated")
                        if target_state == "CANCELLED"
                        else "prefix_event_evidence_state"
                    ),
                )
            if target_state != "READY_NOW":
                continue
            identity = paired_opportunity_id(event) or str(event["event_id"])
            if identity in backfilled_opportunities and identity not in emitted_by_id:
                setup["opportunity_id"] = identity
                append_transition(self._state, setup=setup, to_state="SUPERSEDED",
                                  clock=normalized_clock, reason="historical_trade_opportunity_never_publish")
                continue
            ready.setdefault(identity, []).append((setup, event))

        self._publish_ready_opportunities(
            ready=ready, clock=normalized_clock,
            emitted_by_id=emitted_by_id, emitted_by_event=emitted_by_event,
        )

        for hypothesis_id, setup in list(setups.items()):
            if (
                hypothesis_id not in seen
                and str(setup.get("state") or "") not in TERMINAL_STATES
            ):
                append_transition(
                    self._state,
                    setup=setup,
                    to_state="CANCELLED",
                    clock=normalized_clock,
                    reason="candidate_absent_from_next_prefix",
                )
        # Append independent causal L0 turn evidence only after all formal
        # events for this prefix have been consumed.  It is therefore visible
        # to the next bundle build, never to the current one.
        self._append_current_l0_turn_anchor_candidates(
            event_bundle=event_bundle,
            clock=normalized_clock,
        )
        self._state["last_clock"] = normalized_clock
        self._persist()
        return self.snapshot()

    def reconcile_final(
        self,
        *,
        event_bundle: Mapping[str, Any],
        clock: Mapping[str, Any],
    ) -> dict[str, Any]:
        events = self._validate_bundle(event_bundle, include_prospective=False)
        previous_clock = dict(self._state.get("last_clock") or {})
        normalized_clock = validate_observation_clock(
            clock,
            previous_clock=previous_clock or None,
            events=events,
        )
        previous_rules_revision = str(previous_clock.get("rules_revision") or "")
        rules_revision_changed = bool(
            previous_rules_revision
            and previous_rules_revision
            != str(normalized_clock["rules_revision"])
        ) or bool(self._state.get("pending_rules_upgrade"))
        self._validate_causal_binding(
            event_bundle=event_bundle,
            clock=normalized_clock,
            events=events,
        )
        # Final reconciliation annotates events that were never seen during
        # prefix replay.  Its clock is deliberately synthetic and therefore
        # must never validate, replace, or re-time the last real closed-bar
        # market-structure snapshot.
        if rules_revision_changed:
            self._cancel_open_setups_for_rule_upgrade(clock=normalized_clock)
            for event in events:
                self._backfill(
                    event=event,
                    clock=normalized_clock,
                    reason="rule_upgrade_final_reconciliation_never_publish",
                )
            self._state["current_decision"] = {"emitted": False, "signal": None}
            self._state["current_signals"] = []
            self._state["pending_rules_upgrade"] = False
            self._state["last_reconciliation_clock"] = normalized_clock
            self._persist()
            return self.snapshot()
        known_event_ids = {
            str(row.get("event_id") or "")
            for row in self._state["setups"].values()
        } | {
            str(row.get("event_id") or "")
            for row in self._state["historical_annotations"]
        }
        for event in events:
            if str(event.get("event_id") or "") not in known_event_ids:
                self._backfill(
                    event=event,
                    clock=normalized_clock,
                    reason="final_snapshot_event_never_seen_in_prefix_journal",
                )
        self._state["current_decision"] = {"emitted": False, "signal": None}
        self._state["current_signals"] = []
        self._state["last_reconciliation_clock"] = normalized_clock
        self._persist()
        return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        payload = deepcopy(self._state)
        payload["open_setups"] = [
            setup
            for setup in (payload.get("setups") or {}).values()
            if str(setup.get("state") or "") not in TERMINAL_STATES
        ]
        payload.pop("setups", None)
        return payload


__all__ = ["OnlineBspOrchestrator", "current_observation_signals"]
