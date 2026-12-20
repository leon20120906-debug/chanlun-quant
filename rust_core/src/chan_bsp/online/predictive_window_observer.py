"""Restart-safe SHADOW observer for predictive divergence windows.

The caller supplies current-prefix structural evidence.  This module neither
discovers A/B/C structures nor enters the formal BSP or order state machines.
State, immutable events and the pending shadow outbox are replaced atomically.

The existing per-output runner lock is the single-writer boundary.  This class
does not add another cross-process lock.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from .journal import atomic_write_state


STATE_SCHEMA = "chan_bsp_predictive_window_state_v1"
OBSERVATION_SCHEMA = "chan_bsp_predictive_window_observation_v1"
EVENT_SCHEMA = "chan_bsp_predictive_window_event_v1"
EVENT_CONTRACT = "predictive_window_event_contract_v1"
_STAGE_RANK = {"PREWATCH": 0, "WATCH": 1}


class PredictiveWindowError(ValueError):
    """Invalid, non-causal or incompatible predictive-window evidence."""


class PredictiveWindowConflict(PredictiveWindowError):
    """The same prefix or stable opportunity was rewritten."""


def _time(value: Any, field: str) -> datetime:
    text = str(value or "").strip()
    if not text:
        raise PredictiveWindowError(f"{field} must be a timestamp")
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise PredictiveWindowError(f"{field} must be an ISO timestamp") from exc


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise PredictiveWindowError(f"{field} must be numeric")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise PredictiveWindowError(f"{field} must be numeric") from exc
    if not math.isfinite(result):
        raise PredictiveWindowError(f"{field} must be finite")
    return result


def _same(left: float, right: float) -> bool:
    return math.isclose(left, right, rel_tol=1e-10, abs_tol=1e-8)


def _digest(payload: Any) -> str:
    try:
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise PredictiveWindowError("predictive evidence must be finite JSON") from exc
    return hashlib.sha256(encoded).hexdigest()


def _event_id(opportunity_id: str, kind: str) -> str:
    # Rules and mutable evidence revisions are deliberately excluded.
    raw = f"{EVENT_CONTRACT}|{opportunity_id}|{kind}".encode("utf-8")
    return f"pw_{hashlib.sha256(raw).hexdigest()[:32]}"


def _reset_phase(window: dict[str, Any]) -> None:
    window.update(
        active=False,
        last_bar=None,
        previous_directional_histogram=None,
        previous_histogram_delta=None,
        contraction_count=0,
        wave_prepared=False,
        prepared_anchor=None,
        closed_anchor=None,
        last_result=None,
    )


class PredictiveWindowObserver:
    """Persist forecast, local timing and hypothetical full eligibility."""

    def __init__(
        self,
        state_path: Path | str | None = None,
        *,
        symbol: str,
        base_level: str,
        contraction_bars: int = 2,
        mode: str = "shadow",
    ) -> None:
        if type(contraction_bars) is not int or contraction_bars < 1:
            raise ValueError("contraction_bars must be a positive integer")
        if mode not in {"off", "shadow"}:
            raise ValueError("predictive window mode must be off or shadow")
        self.symbol = str(symbol).strip().upper()
        self.base_level = str(base_level).strip().upper()
        if not self.symbol or not self.base_level:
            raise ValueError("symbol and base_level are required")
        self.state_path = Path(state_path) if state_path else None
        self.contraction_bars = contraction_bars
        self.mode = mode
        self._state, self._config_changed = self._load_or_initialize()

    def _load_or_initialize(self) -> tuple[dict[str, Any], bool]:
        if self.state_path and self.state_path.is_file():
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise PredictiveWindowError("predictive-window state must be an object")
            if payload.get("schema_version") != STATE_SCHEMA:
                raise PredictiveWindowError("unsupported predictive-window state schema")
            scope = payload.get("scope") or {}
            if (
                str(scope.get("symbol") or "").upper() != self.symbol
                or str(scope.get("base_level") or "").upper() != self.base_level
            ):
                raise PredictiveWindowError("predictive-window state scope mismatch")
            mappings = ("windows", "last_clock")
            sequences = (
                "event_journal", "outbox", "emitted_event_keys",
                "suppressed_event_keys", "consumed_action_opportunity_ids",
                "config_history",
            )
            if any(not isinstance(payload.get(field), dict) for field in mappings):
                raise PredictiveWindowError("predictive-window state mapping is missing")
            if any(not isinstance(payload.get(field), list) for field in sequences):
                raise PredictiveWindowError("predictive-window state ledger is missing")
            if "last_frame_key" not in payload or "last_frame_summary" not in payload:
                raise PredictiveWindowError("predictive-window frame checkpoint is missing")
            if not isinstance(payload.get("config"), Mapping):
                raise PredictiveWindowError("predictive-window config is missing")
            if payload["last_frame_key"] is not None and not isinstance(
                payload["last_frame_key"], Mapping
            ):
                raise PredictiveWindowError("predictive-window frame key is invalid")
            if payload["last_frame_summary"] is not None and not isinstance(
                payload["last_frame_summary"], Mapping
            ):
                raise PredictiveWindowError("predictive-window frame summary is invalid")
            saved = int(payload["config"].get("contraction_bars", 0))
            if saved < 1:
                raise PredictiveWindowError("saved predictive-window config is invalid")
            self._validate_loaded_ledgers(payload)
            return payload, saved != self.contraction_bars
        return {
            "schema_version": STATE_SCHEMA,
            "scope": {"symbol": self.symbol, "base_level": self.base_level},
            "config": {"contraction_bars": self.contraction_bars},
            "config_history": [],
            "last_clock": {},
            "last_frame_key": None,
            "last_frame_summary": None,
            "windows": {},
            "event_journal": [],
            "outbox": [],
            "emitted_event_keys": [],
            "suppressed_event_keys": [],
            "consumed_action_opportunity_ids": [],
        }, False

    @staticmethod
    def _validate_loaded_ledgers(payload: Mapping[str, Any]) -> None:
        emitted = payload["emitted_event_keys"]
        suppressed = payload["suppressed_event_keys"]
        consumed = payload["consumed_action_opportunity_ids"]
        if any(
            len(values) != len(set(values))
            or any(not isinstance(value, str) or not value for value in values)
            for values in (emitted, suppressed, consumed)
        ):
            raise PredictiveWindowError("predictive-window dedup ledger is invalid")
        if set(emitted).intersection(suppressed):
            raise PredictiveWindowError("predictive-window event ledgers overlap")
        journal = payload["event_journal"]
        outbox = payload["outbox"]
        if any(not isinstance(row, Mapping) for row in [*journal, *outbox]):
            raise PredictiveWindowError("predictive-window event row is invalid")
        event_ids = [str(row.get("event_id") or "") for row in journal]
        if any(not value for value in event_ids) or len(event_ids) != len(set(event_ids)):
            raise PredictiveWindowError("predictive-window event IDs are invalid")
        by_id = {str(row["event_id"]): dict(row) for row in journal}
        if any(
            str(row.get("event_id") or "") not in by_id
            or dict(row) != by_id[str(row["event_id"])]
            for row in outbox
        ):
            raise PredictiveWindowError("predictive-window outbox is inconsistent")
        journal_keys = {
            f"{row.get('opportunity_id')}|{row.get('event_type')}" for row in journal
        }
        if journal_keys != set(emitted):
            raise PredictiveWindowError("predictive-window emitted ledger is inconsistent")
        if any(
            row.get("schema_version") != EVENT_SCHEMA
            or row.get("execution_allowed") is not False
            or row.get("event_id")
            != _event_id(str(row.get("opportunity_id") or ""), str(row.get("event_type") or ""))
            for row in journal
        ):
            raise PredictiveWindowError("predictive-window event journal was modified")
        timing_consumed = {
            key.rsplit("|", 1)[0]
            for key in [*emitted, *suppressed]
            if key.endswith("|LOCAL_TIMING")
        }
        if timing_consumed != set(consumed):
            raise PredictiveWindowError("predictive-window action ledger is inconsistent")
        for opportunity_id, row in payload["windows"].items():
            if (
                not isinstance(opportunity_id, str)
                or not isinstance(row, Mapping)
                or row.get("opportunity_id") != opportunity_id
                or not isinstance(row.get("stable_contract"), Mapping)
                or type(row.get("active")) is not bool
                or not isinstance(row.get("last_source_revision"), str)
            ):
                raise PredictiveWindowError("predictive-window record is invalid")
            reference_area = _number(row.get("reference_area"), "state.reference_area")
            if reference_area <= 0:
                raise PredictiveWindowError("predictive-window reference area is invalid")
            if row["active"] and (
                not isinstance(row.get("last_bar"), Mapping)
                or not isinstance(row.get("last_result"), Mapping)
            ):
                raise PredictiveWindowError("active predictive-window record is incomplete")

    def _persist(self) -> None:
        if self.state_path:
            atomic_write_state(self.state_path, self._state)

    @staticmethod
    def _normalize_clock(raw: Mapping[str, Any]) -> dict[str, Any]:
        required = (
            "as_of_bar_seq",
            "as_of_bar_close_time",
            "generation_seq",
            "snapshot_revision",
            "rules_revision",
        )
        missing = [field for field in required if raw.get(field) in (None, "")]
        if missing:
            raise PredictiveWindowError(
                f"predictive-window clock missing fields: {', '.join(missing)}"
            )
        clock = {
            "as_of_bar_seq": int(raw["as_of_bar_seq"]),
            "as_of_bar_close_time": str(raw["as_of_bar_close_time"]),
            "generation_seq": int(raw["generation_seq"]),
            "snapshot_revision": str(raw["snapshot_revision"]),
            "rules_revision": str(raw["rules_revision"]),
        }
        _time(clock["as_of_bar_close_time"], "clock.as_of_bar_close_time")
        return clock

    def _normalize_observation(
        self,
        raw: Mapping[str, Any],
        *,
        clock: Mapping[str, Any],
    ) -> dict[str, Any]:
        row = deepcopy(dict(raw))
        if row.get("schema_version") != OBSERVATION_SCHEMA:
            raise PredictiveWindowError("unsupported predictive-window observation schema")
        strings = (
            "opportunity_id", "source_stage", "symbol", "base_level",
            "structure_level", "operation_level", "side",
            "comparison_fingerprint", "c_origin_fingerprint", "macd_revision",
            "area_unit", "source_revision", "closed_bar_open_time",
            "closed_bar_close_time", "current_extreme_time",
        )
        for field in strings:
            if not isinstance(row.get(field), str) or not row[field]:
                raise PredictiveWindowError(f"{field} must be a nonempty string")
        row["symbol"] = row["symbol"].strip().upper()
        row["base_level"] = row["base_level"].strip().upper()
        row["structure_level"] = row["structure_level"].strip().upper()
        row["operation_level"] = row["operation_level"].strip().upper()
        row["source_stage"] = row["source_stage"].strip().upper()
        row["side"] = row["side"].strip().lower()
        if row["symbol"] != self.symbol or row["base_level"] != self.base_level:
            raise PredictiveWindowError("predictive-window observation scope mismatch")
        if row["source_stage"] not in _STAGE_RANK:
            raise PredictiveWindowError("source_stage must be PREWATCH or WATCH")
        if row["side"] not in {"buy", "sell"}:
            raise PredictiveWindowError("side must be buy or sell")
        try:
            row["closed_bar_seq"] = int(row["closed_bar_seq"])
            row["period_seconds"] = int(row["period_seconds"])
        except (KeyError, TypeError, ValueError) as exc:
            raise PredictiveWindowError("closed bar sequence/period is invalid") from exc
        if row["period_seconds"] < 1:
            raise PredictiveWindowError("period_seconds must be positive")
        numeric = (
            "high", "low", "close", "histogram", "current_bar_directional_area",
            "a_directional_area", "c_struct_directional_area",
            "c_visible_directional_area", "current_extreme_price",
        )
        for field in numeric:
            row[field] = _number(row.get(field), field)
        periods = row.get("macd_periods")
        if not isinstance(periods, (Mapping, list, tuple)) or not periods:
            raise PredictiveWindowError("macd_periods must identify the indicator config")
        _digest(periods)
        # Keep the stable contract identical before and after JSON persistence.
        row["macd_periods"] = json.loads(
            json.dumps(periods, ensure_ascii=False, sort_keys=True, allow_nan=False)
        )
        if not row["low"] <= row["close"] <= row["high"]:
            raise PredictiveWindowError("closed bar OHLC range is invalid")
        if (
            row["a_directional_area"] <= 0
            or row["c_struct_directional_area"] < 0
            or row["c_visible_directional_area"] < row["c_struct_directional_area"]
            or row["current_bar_directional_area"] < 0
        ):
            raise PredictiveWindowError("directional area contract is invalid")
        for field in ("structure_ok", "price_position_ok", "fractal_valid", "full_context_ok"):
            if type(row.get(field)) is not bool:
                raise PredictiveWindowError(f"{field} must be an explicit boolean")
        if row.get("cost_gate_ok") is not None and type(row.get("cost_gate_ok")) is not bool:
            raise PredictiveWindowError("cost_gate_ok must be boolean or null")
        blockers = row.get("context_blockers")
        if not isinstance(blockers, list) or any(not isinstance(item, str) for item in blockers):
            raise PredictiveWindowError("context_blockers must be a list of strings")
        opened = _time(row["closed_bar_open_time"], "closed_bar_open_time")
        closed = _time(row["closed_bar_close_time"], "closed_bar_close_time")
        cutoff = _time(clock["as_of_bar_close_time"], "clock.as_of_bar_close_time")
        extreme = _time(row["current_extreme_time"], "current_extreme_time")
        try:
            if closed != opened + timedelta(seconds=row["period_seconds"]):
                raise PredictiveWindowError("closed bar period does not match its timestamps")
            if closed != cutoff:
                raise PredictiveWindowError("observation is not bound to the frame cutoff")
            if extreme > opened:
                raise PredictiveWindowError("current extreme comes from a future bar")
        except TypeError as exc:
            raise PredictiveWindowError("timestamp timezone conventions are inconsistent") from exc
        fractal_fields = (
            "fractal_extreme_time", "fractal_extreme_price", "fractal_confirmed_at",
        )
        presence = [row.get(field) is not None for field in fractal_fields]
        if any(presence) and not all(presence):
            raise PredictiveWindowError("fractal binding must be complete or absent")
        if row["fractal_valid"] and not all(presence):
            raise PredictiveWindowError("valid fractal evidence is missing its causal binding")
        if all(presence):
            fractal_time = _time(row["fractal_extreme_time"], "fractal_extreme_time")
            confirmed = _time(row["fractal_confirmed_at"], "fractal_confirmed_at")
            row["fractal_extreme_price"] = _number(
                row["fractal_extreme_price"], "fractal_extreme_price"
            )
            try:
                if fractal_time > opened or confirmed < fractal_time or confirmed > cutoff:
                    raise PredictiveWindowError("fractal evidence is non-causal")
            except TypeError as exc:
                raise PredictiveWindowError("fractal timestamp timezone is inconsistent") from exc
        row.setdefault("received_at", None)
        return row

    @staticmethod
    def _content_for_revision(row: Mapping[str, Any]) -> dict[str, Any]:
        return {
            key: deepcopy(value)
            for key, value in row.items()
            if key not in {
                "source_revision", "source_revisions", "received_at",
                "source_stage", "source_stages",
            }
        }

    def _coalesce(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        clock: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for raw in rows:
            normalized = self._normalize_observation(raw, clock=clock)
            grouped.setdefault(normalized["opportunity_id"], []).append(normalized)
        coalesced = []
        for opportunity_id, candidates in sorted(grouped.items()):
            ordered = sorted(candidates, key=lambda row: _STAGE_RANK[row["source_stage"]])
            selected = deepcopy(ordered[-1])
            same_rank = [
                row for row in ordered
                if _STAGE_RANK[row["source_stage"]] == _STAGE_RANK[selected["source_stage"]]
            ]
            if len({_digest(self._content_for_revision(row)) for row in same_rank}) != 1:
                raise PredictiveWindowConflict(
                    f"conflicting evidence for opportunity {opportunity_id}"
                )
            selected["source_stages"] = sorted({row["source_stage"] for row in candidates})
            selected["source_revisions"] = sorted({row["source_revision"] for row in candidates})
            coalesced.append(selected)
        return coalesced

    def _emit(
        self,
        *,
        observation: Mapping[str, Any],
        result: Mapping[str, Any],
        kind: str,
        clock: Mapping[str, Any],
        warmup: bool,
        new_events: list[dict[str, Any]],
    ) -> None:
        opportunity_id = str(observation["opportunity_id"])
        event_key = f"{opportunity_id}|{kind}"
        known = set(self._state["emitted_event_keys"]) | set(
            self._state["suppressed_event_keys"]
        )
        if event_key in known:
            return
        action_event = kind == "LOCAL_TIMING"
        if (
            action_event
            and opportunity_id in self._state["consumed_action_opportunity_ids"]
        ):
            return
        if warmup:
            self._state["suppressed_event_keys"].append(event_key)
            if action_event:
                self._state["consumed_action_opportunity_ids"].append(opportunity_id)
            return
        event = {
            "schema_version": EVENT_SCHEMA,
            "event_id": _event_id(opportunity_id, kind),
            "event_type": kind,
            "delivery_class": "action" if action_event else "diagnostic",
            "opportunity_id": opportunity_id,
            "symbol": self.symbol,
            "base_level": self.base_level,
            "side": observation["side"],
            "market_cutoff": clock["as_of_bar_close_time"],
            "closed_bar_seq": observation["closed_bar_seq"],
            "source_stages": deepcopy(observation["source_stages"]),
            "current_extreme_time": observation["current_extreme_time"],
            "current_extreme_price": observation["current_extreme_price"],
            "projected_area_ratio": result["projected_area_ratio"],
            "rules_revision": clock["rules_revision"],
            "source_revision": observation["source_revision"],
            "mode": "shadow",
            "execution_allowed": False,
        }
        self._state["emitted_event_keys"].append(event_key)
        if action_event:
            self._state["consumed_action_opportunity_ids"].append(opportunity_id)
        self._state["event_journal"].append(deepcopy(event))
        self._state["outbox"].append(deepcopy(event))
        new_events.append(event)

    def _process(
        self,
        observation: Mapping[str, Any],
        *,
        clock: Mapping[str, Any],
        warmup: bool,
        new_events: list[dict[str, Any]],
        first_phase_seed: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        opportunity_id = str(observation["opportunity_id"])
        windows = self._state["windows"]
        window = deepcopy(windows.get(opportunity_id) or {})
        first_seen = not window
        stable = {
            key: observation[key]
            for key in (
                "side", "structure_level", "operation_level",
                "comparison_fingerprint", "c_origin_fingerprint",
                "macd_periods", "area_unit", "period_seconds",
            )
        }
        if window:
            if (
                window.get("stable_contract") != stable
                or not _same(
                    float(window.get("reference_area")),
                    observation["a_directional_area"],
                )
            ):
                raise PredictiveWindowConflict(
                    "stable comparison changed without a new opportunity identity"
                )
        else:
            window = {
                "opportunity_id": opportunity_id,
                "stable_contract": stable,
                "reference_area": observation["a_directional_area"],
                "active": False,
                "last_bar": None,
                "previous_directional_histogram": None,
                "previous_histogram_delta": None,
                "contraction_count": 0,
                "wave_prepared": False,
                "prepared_anchor": None,
                "closed_anchor": None,
                "last_source_revision": "",
                "last_result": None,
            }
        content_digest = _digest(self._content_for_revision(observation))
        prior_bar = dict(window.get("last_bar") or {})
        gap = False
        if window.get("active") and prior_bar:
            if observation["closed_bar_seq"] == int(prior_bar["seq"]):
                if content_digest != prior_bar["content_digest"]:
                    raise PredictiveWindowConflict(
                        "same closed bar was revised; replay from an earlier state"
                    )
                duplicate = deepcopy(window["last_result"])
                duplicate.update(duplicate=True, new_events=[])
                return duplicate
            if observation["closed_bar_seq"] < int(prior_bar["seq"]):
                raise PredictiveWindowError("opportunity bars moved backwards")
            previous_open = _time(
                prior_bar["open_time"], "window.last_bar.open_time"
            )
            current_open = _time(
                observation["closed_bar_open_time"], "closed_bar_open_time"
            )
            try:
                gap = bool(
                    observation["closed_bar_seq"] != int(prior_bar["seq"]) + 1
                    or current_open - previous_open
                    != timedelta(seconds=observation["period_seconds"])
                )
            except TypeError as exc:
                raise PredictiveWindowError(
                    "bar timestamp timezone is inconsistent"
                ) from exc
            if not gap:
                actual_increment = (
                    observation["c_visible_directional_area"]
                    - float(prior_bar["c_visible_directional_area"])
                )
                if actual_increment < -1e-8:
                    raise PredictiveWindowConflict("visible C area decreased")
                if not _same(
                    actual_increment, observation["current_bar_directional_area"]
                ):
                    raise PredictiveWindowConflict(
                        "visible C area increment does not match the current closed bar"
                    )
        if gap or not window.get("active"):
            window.update(
                previous_directional_histogram=None,
                previous_histogram_delta=None,
                contraction_count=0,
                wave_prepared=False,
                prepared_anchor=None,
                closed_anchor=None,
            )
        seed_applied = False
        if first_seen and first_phase_seed is not None:
            seed = dict(first_phase_seed)
            if (
                seed.get("opportunity_id") != opportunity_id
                or seed.get("current_open_time") != observation["closed_bar_open_time"]
                or not _same(
                    _number(
                        seed.get("current_directional_histogram"),
                        "first_phase_seed.current_directional_histogram",
                    ),
                    observation["histogram"]
                    * (1 if observation["side"] == "sell" else -1),
                )
            ):
                raise PredictiveWindowError("first visible momentum seed binding mismatch")
            previous_seed = _number(
                seed.get("previous_directional_histogram"),
                "first_phase_seed.previous_directional_histogram",
            )
            delta_seed = seed.get("previous_histogram_delta")
            if delta_seed is not None:
                delta_seed = _number(
                    delta_seed, "first_phase_seed.previous_histogram_delta"
                )
            try:
                raw_count_seed = seed["contraction_count"]
                if type(raw_count_seed) is not int:
                    raise TypeError
                count_seed = raw_count_seed
            except (KeyError, TypeError, ValueError) as exc:
                raise PredictiveWindowError(
                    "first visible momentum seed count is invalid"
                ) from exc
            if (
                previous_seed <= 0
                or count_seed < 0
                or seed.get("historical_event_allowed") is not False
                or seed.get("prepared_anchor_allowed") is not False
            ):
                raise PredictiveWindowError("first visible momentum seed is unsafe")
            window.update(
                previous_directional_histogram=previous_seed,
                previous_histogram_delta=delta_seed,
                contraction_count=count_seed,
                wave_prepared=False,
                prepared_anchor=None,
                closed_anchor=None,
            )
            seed_applied = True
        directional = observation["histogram"] * (
            1 if observation["side"] == "sell" else -1
        )
        previous = window["previous_directional_histogram"]
        previous_delta = window["previous_histogram_delta"]
        delta = (
            None
            if previous is None or previous <= 0 or directional <= 0
            else directional - previous
        )
        contraction_count = 0
        if directional > 0:
            if previous is None or previous <= 0:
                window.update(
                    wave_prepared=False,
                    prepared_anchor=None,
                    closed_anchor=None,
                )
            if delta is not None and delta < 0:
                phase = "CONTRACTING"
                contraction_count = int(window["contraction_count"]) + 1
            elif (
                delta is not None
                and delta > 0
                and previous_delta is not None
                and 0 < delta < previous_delta
            ):
                phase = "SLOWING"
            else:
                phase = "EXTENDING"
        else:
            phase = "CLOSED"
            if previous is not None and previous > 0:
                window["closed_anchor"] = (
                    deepcopy(window["prepared_anchor"])
                    if window["wave_prepared"]
                    else None
                )
        anchor = [
            observation["current_extreme_time"],
            observation["current_extreme_price"],
        ]
        projected_ratio = (
            2.0
            * observation["c_visible_directional_area"]
            / observation["a_directional_area"]
        )
        price_fresh = (
            observation["high"] <= observation["current_extreme_price"] + 1e-8
            if observation["side"] == "sell"
            else observation["low"] >= observation["current_extreme_price"] - 1e-8
        )
        base_ready = bool(
            observation["structure_ok"]
            and observation["price_position_ok"]
            and price_fresh
            and projected_ratio < 1.0
        )
        forecast = bool(base_ready and phase in {"SLOWING", "CONTRACTING"})
        if forecast:
            window["wave_prepared"] = True
            window["prepared_anchor"] = deepcopy(anchor)
        closed_ready = bool(
            base_ready
            and phase == "CLOSED"
            and window["closed_anchor"] == anchor
        )
        momentum_ready = bool(
            base_ready
            and (
                (
                    phase == "CONTRACTING"
                    and contraction_count >= self.contraction_bars
                )
                or closed_ready
            )
        )
        fractal_matches = bool(
            observation["fractal_valid"]
            and observation.get("fractal_confirmed_at")
            and observation.get("fractal_extreme_time")
            == observation["current_extreme_time"]
            and _same(
                float(observation["fractal_extreme_price"]),
                observation["current_extreme_price"],
            )
        )
        local_timing = bool(momentum_ready and fractal_matches)
        context_passes = bool(
            observation["full_context_ok"] and not observation["context_blockers"]
        )
        hypothetical = bool(
            local_timing
            and context_passes
            and observation["cost_gate_ok"] is True
        )
        blockers = []
        if not observation["structure_ok"]:
            blockers.append("local_structure_not_qualified")
        if not observation["price_position_ok"]:
            blockers.append("price_position_not_qualified")
        if not price_fresh:
            blockers.append("current_extreme_stale")
        if projected_ratio >= 1.0:
            blockers.append("area_projection_not_supported")
        if not momentum_ready:
            blockers.append("momentum_timing_not_ready")
        if not fractal_matches:
            blockers.append("endpoint_fractal_missing_or_stale")
        if not context_passes:
            blockers.append("full_context_blocked")
        if observation["cost_gate_ok"] is None:
            blockers.append("cost_unknown")
        elif observation["cost_gate_ok"] is False:
            blockers.append("cost_gate_failed")
        if gap:
            blockers.append("bar_gap_phase_reset")
        blockers.extend(observation["context_blockers"])
        result = {
            "opportunity_id": opportunity_id,
            "mode": "shadow",
            "state": (
                "LOCAL_TIMING_READY"
                if local_timing
                else "WAIT_ENDPOINT"
                if momentum_ready
                else "FORECAST"
                if forecast
                else "SUSPENDED"
                if window["wave_prepared"]
                else "WATCH"
            ),
            "phase": phase,
            "contraction_count": contraction_count,
            "projected_area_ratio": projected_ratio,
            "forecast_ready": bool(forecast or closed_ready),
            "local_timing_ready": local_timing,
            "would_be_execution_eligible": hypothetical,
            "execution_allowed": False,
            "endpoint_fractal_valid": fractal_matches,
            "source_stages": deepcopy(observation["source_stages"]),
            "blockers": list(dict.fromkeys(blockers)),
            "duplicate": False,
            "new_events": [],
        }
        if seed_applied:
            result["first_visible_momentum_seed_applied"] = True
        before = len(new_events)
        if forecast:
            self._emit(
                observation=observation,
                result=result,
                kind="FORECAST_OPENED",
                clock=clock,
                warmup=warmup,
                new_events=new_events,
            )
        if local_timing:
            self._emit(
                observation=observation,
                result=result,
                kind="LOCAL_TIMING",
                clock=clock,
                warmup=warmup,
                new_events=new_events,
            )
        if hypothetical:
            self._emit(
                observation=observation,
                result=result,
                kind="SHADOW_EXECUTION_ELIGIBLE",
                clock=clock,
                warmup=warmup,
                new_events=new_events,
            )
        result["new_events"] = deepcopy(new_events[before:])
        window.update(
            active=True,
            last_source_revision=str(observation["source_revision"]),
            previous_directional_histogram=directional,
            previous_histogram_delta=delta,
            contraction_count=contraction_count,
            last_bar={
                "seq": observation["closed_bar_seq"],
                "open_time": observation["closed_bar_open_time"],
                "close_time": observation["closed_bar_close_time"],
                "c_visible_directional_area": observation[
                    "c_visible_directional_area"
                ],
                "content_digest": content_digest,
            },
            last_result=deepcopy(result),
        )
        windows[opportunity_id] = window
        return result

    def observe_frame(
        self,
        *,
        observations: Sequence[Mapping[str, Any]],
        clock: Mapping[str, Any],
        warmup: bool = False,
    ) -> dict[str, Any]:
        """Run one atomic in-memory and on-disk reconciliation transaction."""
        before = deepcopy(self._state)
        config_changed_before = self._config_changed
        try:
            return self._observe_frame(
                observations=observations,
                clock=clock,
                warmup=warmup,
            )
        except BaseException:
            self._state = before
            self._config_changed = config_changed_before
            raise

    def _observe_frame_with_causal_seeds(
        self,
        *,
        observations: Sequence[Mapping[str, Any]],
        clock: Mapping[str, Any],
        first_phase_seeds: Mapping[str, Mapping[str, Any]],
        warmup: bool = False,
    ) -> dict[str, Any]:
        """Internal visible-shadow entry point for verified first-seen history.

        Ordinary callers cannot activate this path by adding fields to an
        observation.  The visible adapter must separately validate and pass
        the causal seeds.
        """
        before = deepcopy(self._state)
        config_changed_before = self._config_changed
        try:
            return self._observe_frame(
                observations=observations,
                clock=clock,
                warmup=warmup,
                first_phase_seeds=first_phase_seeds,
            )
        except BaseException:
            self._state = before
            self._config_changed = config_changed_before
            raise

    def _observe_frame(
        self,
        *,
        observations: Sequence[Mapping[str, Any]],
        clock: Mapping[str, Any],
        warmup: bool = False,
        first_phase_seeds: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Reconcile one closed-bar frame and atomically persist shadow output."""
        if self.mode == "off":
            return {
                "schema_version": STATE_SCHEMA,
                "mode": "off",
                "results": [],
                "new_events": [],
                "pending_events": [],
                "execution_allowed": False,
            }
        if not isinstance(observations, Sequence) or isinstance(
            observations, (str, bytes, bytearray)
        ):
            raise PredictiveWindowError("observations must be a sequence")
        normalized_clock = self._normalize_clock(clock)
        coalesced = self._coalesce(observations, clock=normalized_clock)
        seeds = dict(first_phase_seeds or {})
        coalesced_ids = {row["opportunity_id"] for row in coalesced}
        if (
            any(
                not isinstance(key, str) or not isinstance(value, Mapping)
                for key, value in seeds.items()
            )
            or not set(seeds).issubset(coalesced_ids)
        ):
            raise PredictiveWindowError("first visible momentum seed set is invalid")
        frame_digest = _digest(
            [self._content_for_revision(row) for row in coalesced]
        )
        frame_key = {
            "as_of_bar_seq": normalized_clock["as_of_bar_seq"],
            "as_of_bar_close_time": normalized_clock["as_of_bar_close_time"],
            "rules_revision": normalized_clock["rules_revision"],
            "frame_digest": frame_digest,
            "empty_snapshot_revision": (
                normalized_clock["snapshot_revision"] if not coalesced else ""
            ),
        }
        previous_key = self._state.get("last_frame_key")
        if previous_key == frame_key:
            return {
                "schema_version": STATE_SCHEMA,
                "mode": "shadow",
                "duplicate": True,
                "stale": False,
                "results": [
                    deepcopy(row["last_result"])
                    for row in self._state["windows"].values()
                    if row.get("active") and row.get("last_result")
                ],
                "new_events": [],
                "pending_events": deepcopy(self._state["outbox"]),
                "execution_allowed": False,
            }
        previous_clock = dict(self._state.get("last_clock") or {})
        if previous_clock:
            current_time = _time(
                normalized_clock["as_of_bar_close_time"],
                "clock.as_of_bar_close_time",
            )
            previous_time = _time(
                previous_clock["as_of_bar_close_time"],
                "state.last_clock.as_of_bar_close_time",
            )
            if (
                normalized_clock["as_of_bar_seq"] < int(previous_clock["as_of_bar_seq"])
                or current_time < previous_time
            ):
                return {
                    "schema_version": STATE_SCHEMA,
                    "mode": "shadow",
                    "duplicate": False,
                    "stale": True,
                    "reason": "historical_frame_already_advanced",
                    "results": [],
                    "new_events": [],
                    "pending_events": deepcopy(self._state["outbox"]),
                    "execution_allowed": False,
                }
            if (
                normalized_clock["as_of_bar_seq"] <= int(previous_clock["as_of_bar_seq"])
                or normalized_clock["generation_seq"] <= int(previous_clock["generation_seq"])
                or current_time <= previous_time
            ):
                raise PredictiveWindowConflict(
                    "predictive-window frame rewrote an existing prefix"
                )
        rules_changed = bool(
            previous_clock
            and previous_clock.get("rules_revision")
            != normalized_clock["rules_revision"]
        )
        if self._config_changed or rules_changed:
            for window in self._state["windows"].values():
                _reset_phase(window)
            self._state["config_history"].append(
                {
                    "at": normalized_clock["as_of_bar_close_time"],
                    "previous": deepcopy(self._state.get("config") or {}),
                    "current": {"contraction_bars": self.contraction_bars},
                    "reason": (
                        "config_changed"
                        if self._config_changed
                        else "rules_revision_changed"
                    ),
                    "event_locks_preserved": True,
                }
            )
            self._state["config"] = {
                "contraction_bars": self.contraction_bars
            }
            self._config_changed = False
        active_ids = {row["opportunity_id"] for row in coalesced}
        # Only current momentum state is retained. Permanent notification
        # identity lives in the compact event and consumption ledgers.
        for opportunity_id in list(self._state["windows"]):
            if opportunity_id not in active_ids:
                del self._state["windows"][opportunity_id]
        new_events: list[dict[str, Any]] = []
        results = [
            self._process(
                row,
                clock=normalized_clock,
                warmup=warmup,
                new_events=new_events,
                first_phase_seed=seeds.get(row["opportunity_id"]),
            )
            for row in coalesced
        ]
        self._state["last_clock"] = normalized_clock
        self._state["last_frame_key"] = frame_key
        self._state["last_frame_summary"] = {
            "as_of_bar_seq": normalized_clock["as_of_bar_seq"],
            "as_of_bar_close_time": normalized_clock["as_of_bar_close_time"],
            "frame_digest": frame_digest,
            "active_opportunity_ids": sorted(active_ids),
            "new_event_ids": [row["event_id"] for row in new_events],
            "warmup": bool(warmup),
        }
        self._persist()
        return {
            "schema_version": STATE_SCHEMA,
            "mode": "shadow",
            "duplicate": False,
            "stale": False,
            "results": results,
            "new_events": deepcopy(new_events),
            "pending_events": deepcopy(self._state["outbox"]),
            "execution_allowed": False,
        }

    def acknowledge(self, event_ids: Sequence[str]) -> dict[str, Any]:
        """Remove idempotently consumed shadow events from the durable outbox."""
        before = deepcopy(self._state)
        wanted = {str(event_id) for event_id in event_ids if str(event_id)}
        self._state["outbox"] = [
            event
            for event in self._state["outbox"]
            if str(event.get("event_id") or "") not in wanted
        ]
        try:
            self._persist()
        except BaseException:
            self._state = before
            raise
        return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        return deepcopy(self._state)


__all__ = [
    "EVENT_CONTRACT",
    "EVENT_SCHEMA",
    "OBSERVATION_SCHEMA",
    "PredictiveWindowConflict",
    "PredictiveWindowError",
    "PredictiveWindowObserver",
    "STATE_SCHEMA",
]
