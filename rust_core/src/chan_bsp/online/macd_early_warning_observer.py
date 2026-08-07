"""Independent journal for revocable MACD area-estimate warnings.

This observer is intentionally not a subclass of, or input to, the formal BSP
orchestrator.  It has no outbox and no first-class anchor ledger.
"""
from __future__ import annotations

import hashlib
import json
import math
from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping

from .clock import validate_observation_clock
from .journal import atomic_write_state
from .macd_early_warning import (
    MACD_EARLY_WARNING_RULES_REVISION,
    MACD_PREWATCH_WARNING_RULES_REVISION,
    MACD_WARNING_BSP_CONTRACT,
    macd_early_warning_revision,
)


_ACTIVE_STATE = "PREDICTION_VISIBLE"
_TERMINAL_STATES = {"PREDICTION_REVOKED", "PREDICTION_EXPIRED"}


def _alert_id(
    prediction_id: str,
    episode_seq: int,
    *,
    prefix: str = "macdalert",
) -> str:
    digest = hashlib.sha256(
        f"{prediction_id}|episode:{int(episode_seq)}".encode("utf-8")
    ).hexdigest()
    return f"{prefix}_{digest[:32]}"


class MacdEarlyWarningObserver:
    """Persist first visibility and later revocation without formal delivery."""

    STATE_SCHEMA = "chan_bsp_macd_early_warning_state_v1"
    OBSERVATION_SCHEMA = "chan_bsp_macd_early_warning_v1"
    OBSERVATION_KEY = "macd_early_warning_observations"
    RULES_REVISION = MACD_EARLY_WARNING_RULES_REVISION
    RULES_REVISION_KEY = "macd_early_warning_rules_revision"
    DISPLAY_SUFFIX = "?"
    RESEARCH_LAYER = "macd_area_estimate"
    ACTIONABILITY_STATUS = "LOCAL_AUDIT_EARLY_WARNING"
    PREDICTION_RECORD_SCHEMA = "chan_bsp_macd_prediction_record_v1"
    BLOCKED_OBSERVATION_SCHEMA = (
        "chan_bsp_macd_early_warning_blocked_observation_v1"
    )
    ALERT_SCHEMA = "chan_bsp_macd_early_warning_alert_v1"
    ALERT_PREFIX = "macdalert"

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
            if (
                str(payload.get("schema_version") or "")
                != self.STATE_SCHEMA
            ):
                raise ValueError("unsupported MACD early-warning state schema")
            scope = dict(payload.get("scope") or {})
            if (
                str(scope.get("symbol") or "").upper() != self.symbol
                or str(scope.get("base_level") or "").upper()
                != self.base_level
            ):
                raise ValueError("MACD early-warning state scope mismatch")
            payload.setdefault("predictions", {})
            payload.setdefault("journal", [])
            payload.setdefault("alerts", [])
            payload.setdefault("emitted_alert_ids", [])
            payload.setdefault("blocked_observations", [])
            payload.setdefault("pending_blocked_gap_recovery", False)
            for prediction in payload["predictions"].values():
                if isinstance(prediction, dict):
                    prediction.setdefault("episode_seq", 1)
            payload.setdefault(
                "current_advisory",
                {
                    "alerted": False,
                    "alert": None,
                    "visible_prediction_ids": [],
                },
            )
            return payload
        return {
            "schema_version": self.STATE_SCHEMA,
            "scope": {
                "symbol": self.symbol,
                "base_level": self.base_level,
            },
            "last_clock": {},
            "predictions": {},
            "journal": [],
            "alerts": [],
            "emitted_alert_ids": [],
            "blocked_observations": [],
            "pending_blocked_gap_recovery": False,
            "current_advisory": {
                "alerted": False,
                "alert": None,
                "visible_prediction_ids": [],
            },
        }

    def _persist(self) -> None:
        if self.state_path:
            atomic_write_state(self.state_path, self._state)

    def _append_transition(
        self,
        *,
        prediction: dict[str, Any],
        to_state: str,
        clock: Mapping[str, Any],
        reason: str,
    ) -> None:
        from_state = str(prediction.get("state") or "")
        prediction["state"] = str(to_state)
        prediction["decision_cutoff_time"] = str(
            clock["as_of_bar_close_time"]
        )
        prediction["last_generation"] = int(clock["generation_seq"])
        self._state["journal"].append(
            {
                "journal_seq": len(self._state["journal"]) + 1,
                "prediction_id": str(prediction["prediction_id"]),
                "episode_seq": int(prediction.get("episode_seq") or 1),
                "prediction_revision": str(
                    prediction.get("prediction_revision") or ""
                ),
                "from_state": from_state,
                "to_state": str(to_state),
                "reason": str(reason),
                "as_of_bar_seq": int(clock["as_of_bar_seq"]),
                "decision_cutoff_time": str(
                    clock["as_of_bar_close_time"]
                ),
                "generation_seq": int(clock["generation_seq"]),
                "snapshot_revision": str(clock["snapshot_revision"]),
                "rules_revision": str(clock["rules_revision"]),
            }
        )

    def _validate_bundle(
        self,
        event_bundle: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        if (
            str(event_bundle.get("schema_version") or "")
            != "chan_bsp_events_v1"
        ):
            raise ValueError("unsupported official BSP event bundle schema")
        if str(event_bundle.get("status") or "") != "ok":
            raise ValueError("official BSP event bundle must have status=ok")
        if (
            str(event_bundle.get("official_engine") or "")
            != "sidepath_same_level"
        ):
            raise ValueError("MACD warning observer accepts official sidepath only")
        if dict(event_bundle.get("input_validation") or {}).get("passed") is not True:
            raise ValueError("official sidepath contract validation must pass")
        if str(event_bundle.get("symbol") or "").upper() != self.symbol:
            raise ValueError("MACD warning bundle symbol mismatch")
        if str(event_bundle.get("base_level") or "").upper() != self.base_level:
            raise ValueError("MACD warning bundle base level mismatch")
        observations = [
            deepcopy(dict(row))
            for row in (
                event_bundle.get(self.OBSERVATION_KEY) or []
            )
            if isinstance(row, Mapping)
        ]
        ids: set[str] = set()
        for row in observations:
            if (
                str(row.get("schema_version") or "")
                != self.OBSERVATION_SCHEMA
            ):
                raise ValueError("unsupported MACD early-warning observation schema")
            prediction_id = str(row.get("prediction_id") or "")
            if not prediction_id or prediction_id in ids:
                raise ValueError("MACD early-warning prediction ID is missing or duplicated")
            ids.add(prediction_id)
            if (
                not str(row.get("prediction_revision") or "")
                or str(row.get("prediction_revision") or "")
                != macd_early_warning_revision(row)
            ):
                raise ValueError("MACD early-warning revision is invalid")
            if (
                str(row.get("target_level") or "").upper() != "L1"
                or str(row.get("locator_level") or "").upper() != "L0"
                or str(row.get("symbol") or "").upper() != self.symbol
                or str(row.get("base_level") or "").upper()
                != self.base_level
                or not str(row.get("source_hypothesis_id") or "")
                or not str(row.get("source_event_id") or "")
                or str(row.get("bsp_family") or "")
                not in {"first", "second", "third"}
                or str(row.get("side") or "") not in {"buy", "sell"}
                or str(row.get("bsp_code") or "")
                not in MACD_WARNING_BSP_CONTRACT
                or str(row.get("display_code") or "")
                != f"{row.get('bsp_code')}{self.DISPLAY_SUFFIX}"
                or str(row.get("status") or "") != "READY"
                or row.get("formal_bsp") is not False
                or row.get("is_prospective") is not True
                or str(row.get("research_layer") or "")
                != self.RESEARCH_LAYER
                or row.get("can_enter_formal_state_machine") is not False
                or row.get("can_seed_realtime_first_class_anchor_ledger")
                is not False
                or row.get("revocable") is not True
                or str(dict(row.get("trigger") or {}).get("status") or "")
                != "BLOCKED"
                or str(dict(row.get("delivery") or {}).get("status") or "")
                != "BLOCKED"
                or str(
                    dict(row.get("execution_authorization") or {}).get(
                        "status"
                    )
                    or ""
                )
                != "BLOCKED"
                or dict(row.get("execution_authorization") or {}).get(
                    "ea_export_allowed"
                )
                is not False
                or str(dict(row.get("actionability") or {}).get("status") or "")
                != self.ACTIONABILITY_STATUS
                or dict(row.get("semantic_mapping") or {}).get(
                    "claims_original_text_equivalence"
                )
                is not False
                or not self._lane_contract_is_valid(row)
            ):
                raise ValueError("MACD warning violated advisory isolation contract")
            expected_family, expected_side = MACD_WARNING_BSP_CONTRACT[
                str(row.get("bsp_code") or "")
            ]
            if (
                str(row.get("bsp_family") or "") != expected_family
                or str(row.get("side") or "") != expected_side
            ):
                raise ValueError(
                    "MACD warning family/side/code mapping mismatch"
                )
            revisions = dict(row.get("revisions") or {})
            if (
                str(
                    revisions.get(self.RULES_REVISION_KEY) or ""
                )
                != self.RULES_REVISION
            ):
                raise ValueError("MACD warning rules revision mismatch")
        return observations

    def _lane_contract_is_valid(self, row: Mapping[str, Any]) -> bool:
        return True

    def _missing_observation_reason(
        self,
        *,
        prediction: Mapping[str, Any],
        event_bundle: Mapping[str, Any],
    ) -> str:
        return "warning_absent_from_next_prefix"

    @staticmethod
    def _validate_causal_binding(
        *,
        event_bundle: Mapping[str, Any],
        clock: Mapping[str, Any],
        observations: list[dict[str, Any]],
    ) -> None:
        bundle_revision = str(event_bundle.get("snapshot_revision") or "")
        if not bundle_revision or bundle_revision != str(
            clock.get("snapshot_revision") or ""
        ):
            raise ValueError("MACD warning bundle/clock snapshot mismatch")
        try:
            bundle_cutoff = int(event_bundle.get("as_of_root_l0_idx"))
        except (TypeError, ValueError):
            raise ValueError("MACD warning bundle root cutoff is missing") from None
        from chan_recursive_engine.signals.indicators.macd import parse_time_key

        decision_cutoff = parse_time_key(
            clock.get("as_of_bar_close_time")
        )
        if decision_cutoff is None:
            raise ValueError("MACD warning decision cutoff time is invalid")
        for row in observations:
            try:
                event_price = float(row.get("event_price"))
            except (TypeError, ValueError):
                raise ValueError(
                    "MACD warning event price is invalid"
                ) from None
            if not math.isfinite(event_price):
                raise ValueError("MACD warning event price is invalid")
            as_of = dict(row.get("as_of") or {})
            if (
                as_of.get("verified") is not True
                or int(as_of.get("root_l0_idx") or -1) != bundle_cutoff
                or str(as_of.get("snapshot_revision") or "")
                != bundle_revision
            ):
                raise ValueError("MACD warning evidence is not bound to bundle cutoff")
            marker = row.get("marker_root_l0_idx")
            if marker in (None, "") or int(marker) != bundle_cutoff:
                raise ValueError(
                    "MACD warning marker must equal the current root cutoff"
                )
            evidence = dict(row.get("evidence") or {})
            evidence_root = evidence.get(
                "evidence_complete_at_root_l0_idx"
            )
            if evidence_root in (None, "") or int(evidence_root) != bundle_cutoff:
                raise ValueError(
                    "MACD warning evidence root must equal the current root cutoff"
                )
            terminal_leg = dict(row.get("terminal_leg") or {})
            terminal_roots = [
                int(root)
                for root in (
                    terminal_leg.get("root_l0_segment_indices") or []
                )
            ]
            if not terminal_roots or max(terminal_roots) != bundle_cutoff:
                raise ValueError(
                    "MACD warning terminal leg is not the current root tail"
                )
            revisions = dict(row.get("revisions") or {})
            macd_revision = str(evidence.get("macd_revision") or "")
            if (
                str(revisions.get("snapshot_revision") or "")
                != bundle_revision
                or not macd_revision
                or str(revisions.get("macd_revision") or "")
                != macd_revision
                or str(evidence.get("status") or "") != "READY"
                or str(evidence.get("terminal_leg_state") or "")
                != "ACTIVE_CURRENT_PREFIX"
                or evidence.get("is_current_snapshot_tail") is not True
            ):
                raise ValueError(
                    "MACD warning current-tail evidence contract mismatch"
                )
            try:
                area_multiplier = float(evidence.get("area_multiplier"))
                reference_area = float(
                    evidence.get("reference_directional_area")
                )
                current_area = float(
                    evidence.get("current_directional_area")
                )
                estimated_area = float(
                    evidence.get("estimated_total_directional_area")
                )
                estimated_ratio = float(
                    evidence.get("estimated_area_ratio")
                )
                reference_peak = float(
                    evidence.get("reference_directional_peak")
                )
                current_peak = float(
                    evidence.get("current_directional_peak")
                )
                latest_histogram = float(
                    evidence.get("latest_directional_histogram_abs")
                )
            except (TypeError, ValueError):
                raise ValueError(
                    "MACD warning area estimate contract is incomplete"
                ) from None
            numeric = (
                area_multiplier,
                reference_area,
                current_area,
                estimated_area,
                estimated_ratio,
                reference_peak,
                current_peak,
                latest_histogram,
            )
            if (
                any(not math.isfinite(value) for value in numeric)
                or str(evidence.get("formula") or "")
                != (
                    "2 * current_directional_area < "
                    "reference_directional_area"
                )
                or not math.isclose(area_multiplier, 2.0)
                or reference_area <= 0.0
                or current_area <= 0.0
                or not math.isclose(
                    estimated_area,
                    area_multiplier * current_area,
                    rel_tol=1e-9,
                    abs_tol=1e-10,
                )
                or not estimated_area < reference_area
                or not math.isclose(
                    estimated_ratio,
                    estimated_area / reference_area,
                    rel_tol=1e-9,
                    abs_tol=1e-10,
                )
                or not estimated_ratio < 1.0
                or evidence.get("price_extreme_extended") is not True
                or evidence.get("histogram_peak_rolled_over") is not True
                or evidence.get(
                    "current_peak_smaller_than_reference"
                )
                is not True
                or not 0.0 <= latest_histogram < current_peak
                or not current_peak < reference_peak
            ):
                raise ValueError(
                    "MACD warning area estimate contract mismatch"
                )
            nested_times = {
                "event_time": row.get("event_time"),
                "structure_time": row.get("structure_time"),
                "terminal_leg.t1": terminal_leg.get("t1"),
                "terminal_leg.t2": terminal_leg.get("t2"),
                "evidence.structure_terminal_time": evidence.get(
                    "structure_terminal_time"
                ),
                "evidence.current_histogram_peak_time": evidence.get(
                    "current_histogram_peak_time"
                ),
                "evidence.latest_histogram_time": evidence.get(
                    "latest_histogram_time"
                ),
            }
            parsed_nested: dict[str, Any] = {}
            for field, value in nested_times.items():
                parsed = parse_time_key(value)
                if parsed is None:
                    raise ValueError(
                        f"MACD warning nested time is invalid: {field}"
                    )
                if parsed > decision_cutoff:
                    raise ValueError(
                        f"MACD warning nested time exceeds cutoff: {field}"
                    )
                parsed_nested[field] = parsed
            if (
                parsed_nested["terminal_leg.t1"]
                >= parsed_nested["terminal_leg.t2"]
                or parsed_nested["evidence.current_histogram_peak_time"]
                > parsed_nested["evidence.latest_histogram_time"]
                or parsed_nested["evidence.latest_histogram_time"]
                != parsed_nested["terminal_leg.t2"]
                or parsed_nested["event_time"]
                != parsed_nested["terminal_leg.t2"]
            ):
                raise ValueError(
                    "MACD warning nested time ordering/binding mismatch"
                )

    def _new_prediction(
        self,
        *,
        observation: Mapping[str, Any],
        clock: Mapping[str, Any],
        is_backfilled: bool,
    ) -> dict[str, Any]:
        return {
            "schema_version": self.PREDICTION_RECORD_SCHEMA,
            "prediction_id": str(observation.get("prediction_id") or ""),
            "prediction_revision": str(
                observation.get("prediction_revision") or ""
            ),
            "episode_seq": 1,
            "state": "",
            "first_seen_time": str(clock["as_of_bar_close_time"]),
            "first_seen_generation": int(clock["generation_seq"]),
            "last_generation": int(clock["generation_seq"]),
            "decision_cutoff_time": str(clock["as_of_bar_close_time"]),
            "is_backfilled": bool(is_backfilled),
            "revision_history": [
                {
                    "prediction_revision": str(
                        observation.get("prediction_revision") or ""
                    ),
                    "first_seen_time": str(clock["as_of_bar_close_time"]),
                    "first_seen_generation": int(clock["generation_seq"]),
                }
            ],
            "last_observation": deepcopy(dict(observation)),
        }

    def _cancel_visible(
        self,
        *,
        clock: Mapping[str, Any],
        reason: str,
    ) -> list[str]:
        cancelled: list[str] = []
        for prediction_id, prediction in self._state["predictions"].items():
            if str(prediction.get("state") or "") != _ACTIVE_STATE:
                continue
            self._append_transition(
                prediction=prediction,
                to_state="PREDICTION_REVOKED",
                clock=clock,
                reason=reason,
            )
            cancelled.append(str(prediction_id))
        return cancelled

    def record_blocked_observation(
        self,
        *,
        clock: Mapping[str, Any],
        reason: str,
        details: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        previous_clock = dict(self._state.get("last_clock") or {})
        normalized = validate_observation_clock(
            clock,
            previous_clock=previous_clock or None,
            events=(),
        )
        cancelled = self._cancel_visible(
            clock=normalized,
            reason="blocked_official_bundle_contract_failure",
        )
        self._state["blocked_observations"].append(
            {
                "schema_version": (
                    self.BLOCKED_OBSERVATION_SCHEMA
                ),
                **normalized,
                "reason": str(reason),
                "details": deepcopy(dict(details or {})),
                "revoked_prediction_ids": cancelled,
                "barrier_active": True,
            }
        )
        self._state["pending_blocked_gap_recovery"] = True
        self._state["current_advisory"] = {
            "alerted": False,
            "alert": None,
            "visible_prediction_ids": [],
        }
        self._state["last_clock"] = normalized
        self._persist()
        return self.snapshot()

    def observe(
        self,
        *,
        event_bundle: Mapping[str, Any],
        clock: Mapping[str, Any],
        warmup: bool = False,
    ) -> dict[str, Any]:
        observations = self._validate_bundle(event_bundle)
        previous_clock = dict(self._state.get("last_clock") or {})
        normalized = validate_observation_clock(
            clock,
            previous_clock=previous_clock or None,
            events=observations,
        )
        if str(normalized["rules_revision"]) != self.RULES_REVISION:
            raise ValueError("MACD warning clock rules revision mismatch")
        self._validate_causal_binding(
            event_bundle=event_bundle,
            clock=normalized,
            observations=observations,
        )
        rules_changed = bool(
            previous_clock
            and str(previous_clock.get("rules_revision") or "")
            != str(normalized["rules_revision"])
        )
        blocked_gap_recovery = bool(
            self._state.get("pending_blocked_gap_recovery")
        )
        if rules_changed:
            self._cancel_visible(
                clock=normalized,
                reason="macd_early_warning_rules_revision_changed",
            )
        forced_warmup = bool(
            warmup or not previous_clock or rules_changed or blocked_gap_recovery
        )
        self._state["current_advisory"] = {
            "alerted": False,
            "alert": None,
            "visible_prediction_ids": [],
        }
        seen: set[str] = set()
        for observation in observations:
            prediction_id = str(observation["prediction_id"])
            seen.add(prediction_id)
            prediction = self._state["predictions"].get(prediction_id)
            starts_episode = False
            if prediction is None:
                prediction = self._new_prediction(
                    observation=observation,
                    clock=normalized,
                    is_backfilled=forced_warmup,
                )
                self._state["predictions"][prediction_id] = prediction
                starts_episode = True
            elif str(prediction.get("state") or "") in _TERMINAL_STATES:
                prediction["episode_seq"] = (
                    int(prediction.get("episode_seq") or 1) + 1
                )
                prediction["prediction_revision"] = str(
                    observation.get("prediction_revision") or ""
                )
                prediction["first_seen_time"] = str(
                    normalized["as_of_bar_close_time"]
                )
                prediction["first_seen_generation"] = int(
                    normalized["generation_seq"]
                )
                prediction["last_generation"] = int(
                    normalized["generation_seq"]
                )
                prediction["decision_cutoff_time"] = str(
                    normalized["as_of_bar_close_time"]
                )
                prediction["is_backfilled"] = bool(forced_warmup)
                prediction["last_observation"] = deepcopy(observation)
                revision = str(
                    observation.get("prediction_revision") or ""
                )
                history = prediction.setdefault("revision_history", [])
                if not any(
                    str(row.get("prediction_revision") or "") == revision
                    for row in history
                    if isinstance(row, Mapping)
                ):
                    history.append(
                        {
                            "prediction_revision": revision,
                            "first_seen_time": str(
                                normalized["as_of_bar_close_time"]
                            ),
                            "first_seen_generation": int(
                                normalized["generation_seq"]
                            ),
                        }
                    )
                starts_episode = True
            if starts_episode:
                self._append_transition(
                    prediction=prediction,
                    to_state=_ACTIVE_STATE,
                    clock=normalized,
                    reason=(
                        "initial_or_recovery_warmup_existing_warning"
                        if forced_warmup
                        else (
                            "macd_area_estimate_reappeared"
                            if int(prediction.get("episode_seq") or 1) > 1
                            else "macd_area_estimate_first_visible"
                        )
                    ),
                )
                if not forced_warmup:
                    episode_seq = int(
                        prediction.get("episode_seq") or 1
                    )
                    alert_id = _alert_id(
                        prediction_id,
                        episode_seq,
                        prefix=self.ALERT_PREFIX,
                    )
                    if alert_id not in self._state["emitted_alert_ids"]:
                        alert = {
                            "schema_version": (
                                self.ALERT_SCHEMA
                            ),
                            "alert_id": alert_id,
                            "prediction_id": prediction_id,
                            "episode_seq": episode_seq,
                            "prediction_revision": str(
                                observation.get("prediction_revision") or ""
                            ),
                            "bsp_code": str(observation.get("bsp_code") or ""),
                            "display_code": str(
                                observation.get("display_code") or ""
                            ),
                            "side": str(observation.get("side") or ""),
                            "event_time": str(
                                observation.get("event_time") or ""
                            ),
                            "event_price": observation.get("event_price"),
                            "marker_root_l0_idx": observation.get(
                                "marker_root_l0_idx"
                            ),
                            "first_seen_time": str(
                                normalized["as_of_bar_close_time"]
                            ),
                            "warning_time": str(
                                normalized["as_of_bar_close_time"]
                            ),
                            "decision_cutoff_time": str(
                                normalized["as_of_bar_close_time"]
                            ),
                            "first_seen_generation": int(
                                normalized["generation_seq"]
                            ),
                            "is_backfilled": False,
                            "local_audit_only": True,
                            "execution_allowed": False,
                            "observation": deepcopy(observation),
                        }
                        self._state["emitted_alert_ids"].append(alert_id)
                        self._state["alerts"].append(alert)
                        self._state["current_advisory"] = {
                            "alerted": True,
                            "alert": deepcopy(alert),
                            "visible_prediction_ids": [],
                        }
            else:
                revision = str(observation.get("prediction_revision") or "")
                if str(prediction.get("prediction_revision") or "") != revision:
                    history = prediction.setdefault("revision_history", [])
                    if not any(
                        str(row.get("prediction_revision") or "") == revision
                        for row in history
                        if isinstance(row, Mapping)
                    ):
                        history.append(
                            {
                                "prediction_revision": revision,
                                "first_seen_time": str(
                                    normalized["as_of_bar_close_time"]
                                ),
                                "first_seen_generation": int(
                                    normalized["generation_seq"]
                                ),
                            }
                        )
                prediction["prediction_revision"] = revision
                prediction["last_observation"] = deepcopy(observation)
                prediction["last_generation"] = int(
                    normalized["generation_seq"]
                )
                prediction["decision_cutoff_time"] = str(
                    normalized["as_of_bar_close_time"]
                )

        for prediction_id, prediction in self._state["predictions"].items():
            if (
                prediction_id not in seen
                and str(prediction.get("state") or "") == _ACTIVE_STATE
            ):
                self._append_transition(
                    prediction=prediction,
                    to_state="PREDICTION_REVOKED",
                    clock=normalized,
                    reason=self._missing_observation_reason(
                        prediction=prediction,
                        event_bundle=event_bundle,
                    ),
                )
        if blocked_gap_recovery:
            self._state["pending_blocked_gap_recovery"] = False
            for blocked in self._state["blocked_observations"]:
                if blocked.get("barrier_active") is not True:
                    continue
                blocked["barrier_active"] = False
                blocked["recovered_at"] = str(
                    normalized["as_of_bar_close_time"]
                )
                blocked["recovered_generation"] = int(
                    normalized["generation_seq"]
                )
        visible_ids = [
            str(prediction_id)
            for prediction_id, prediction in self._state["predictions"].items()
            if str(prediction.get("state") or "") == _ACTIVE_STATE
        ]
        self._state["current_advisory"]["visible_prediction_ids"] = visible_ids
        self._state["last_clock"] = normalized
        self._persist()
        return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        payload = deepcopy(self._state)
        payload["open_predictions"] = [
            prediction
            for prediction in payload["predictions"].values()
            if str(prediction.get("state") or "") == _ACTIVE_STATE
        ]
        payload.pop("predictions", None)
        return payload


class MacdPrewatchWarningObserver(MacdEarlyWarningObserver):
    """Persist the weaker PREWATCH warning lane in a separate journal."""

    STATE_SCHEMA = "chan_bsp_macd_prewatch_warning_state_v1"
    OBSERVATION_SCHEMA = "chan_bsp_macd_prewatch_warning_v1"
    OBSERVATION_KEY = "macd_prewatch_warning_observations"
    RULES_REVISION = MACD_PREWATCH_WARNING_RULES_REVISION
    RULES_REVISION_KEY = "macd_prewatch_warning_rules_revision"
    DISPLAY_SUFFIX = "~"
    RESEARCH_LAYER = "macd_area_estimate_prewatch"
    ACTIONABILITY_STATUS = "LOCAL_AUDIT_PREWATCH_WARNING"
    PREDICTION_RECORD_SCHEMA = (
        "chan_bsp_macd_prewatch_prediction_record_v1"
    )
    BLOCKED_OBSERVATION_SCHEMA = (
        "chan_bsp_macd_prewatch_warning_blocked_observation_v1"
    )
    ALERT_SCHEMA = "chan_bsp_macd_prewatch_warning_alert_v1"
    ALERT_PREFIX = "macdprealert"

    def _lane_contract_is_valid(self, row: Mapping[str, Any]) -> bool:
        eligibility = dict(row.get("watch_stage_eligibility") or {})
        return bool(
            str(row.get("warning_stage") or "") == "PREWATCH"
            and str(row.get("warning_lane") or "") == "macd_prewatch"
            and str(eligibility.get("status") or "") == "PREWATCH"
            and str(eligibility.get("reason") or "")
            == "official_l0_movement_not_formed"
        )

    def _missing_observation_reason(
        self,
        *,
        prediction: Mapping[str, Any],
        event_bundle: Mapping[str, Any],
    ) -> str:
        source_hypothesis_id = str(
            dict(prediction.get("last_observation") or {}).get(
                "source_hypothesis_id"
            )
            or ""
        )
        watch_hypotheses = {
            str(dict(row).get("source_hypothesis_id") or "")
            for row in (
                event_bundle.get("macd_early_warning_observations") or []
            )
            if isinstance(row, Mapping)
        }
        if source_hypothesis_id and source_hypothesis_id in watch_hypotheses:
            return "graduated_to_watch_stage"
        return "prewatch_warning_absent_from_next_prefix"


__all__ = ["MacdEarlyWarningObserver", "MacdPrewatchWarningObserver"]
