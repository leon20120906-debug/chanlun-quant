"""Causal, observe-only evaluation for unconfirmed L0 end predictions.

This module deliberately evaluates one episode per native L0 origin.  Repeated
prefix snapshots are state transitions, not additional samples.  OHLC can
describe a deterministic price-path scenario, but it cannot prove that an
order was executable; the latter therefore remains UNKNOWN.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from chan_recursive_engine.a_share.kline_cache import (
    cache_path_for_symbol,
    load_cached_klines,
    parse_datetime,
)


SCHEMA_VERSION = "a_share_internal_prediction_evaluation_v1"
PROTOCOL_REVISION = "causal_native_origin_episode_ohlc_scenario_v1"


@dataclass(frozen=True)
class EvaluationConfig:
    commission_bps_each_side: float = 3.0
    min_commission: float = 5.0
    position_cash: float = 10_000.0
    slippage_bps_each_side: float = 5.0
    stamp_tax_sell_bps: float = 5.0
    transfer_bps_each_side: float = 0.1
    reward_r_multiple: float = 2.0
    max_holding_trade_days: int = 5
    max_candidate_age_bars: int = 48
    min_completed_independent_episodes: int = 30

    def validate(self) -> None:
        for name in (
            "commission_bps_each_side", "min_commission", "position_cash",
            "slippage_bps_each_side", "stamp_tax_sell_bps",
            "transfer_bps_each_side", "reward_r_multiple",
        ):
            value = float(getattr(self, name))
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be a finite non-negative number")
        if self.position_cash <= 0 or self.reward_r_multiple <= 0:
            raise ValueError("position_cash and reward_r_multiple must be positive")
        for name in ("max_holding_trade_days", "max_candidate_age_bars",
                     "min_completed_independent_episodes"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer")
        if self.max_candidate_age_bars != 48:
            raise ValueError("max_candidate_age_bars is a fixed V33 hard rule and must equal 48")
        if self.max_holding_trade_days < 2:
            raise ValueError("max_holding_trade_days must be at least 2 for T+1")
        if self.min_completed_independent_episodes <= 0:
            raise ValueError("min_completed_independent_episodes must be positive")


def read_transcript(path: str | Path) -> list[dict[str, Any]]:
    """Read either JSONL steps or a JSON list/object containing ``steps``."""
    source = Path(path)
    text = source.read_text(encoding="utf-8-sig")
    stripped = text.lstrip()
    if not stripped:
        return []
    if stripped[0] in "[{":
        try:
            value = json.loads(text)
        except json.JSONDecodeError:
            value = None
        if isinstance(value, list):
            return [dict(row) for row in value if isinstance(row, Mapping)]
        if isinstance(value, Mapping) and isinstance(value.get("steps"), list):
            return [dict(row) for row in value["steps"] if isinstance(row, Mapping)]
        if value is not None:
            return [dict(value)] if isinstance(value, Mapping) else []
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid transcript JSONL at line {line_number}: {exc}") from exc
        if not isinstance(value, Mapping):
            raise ValueError(f"transcript line {line_number} is not an object")
        rows.append(dict(value))
    return rows


def _bar_time(row: Mapping[str, Any]) -> str:
    return str(row.get("closed_at") or row.get("time") or "")


def cache_prefix_sha256(rows: Sequence[Mapping[str, Any]], prefix_rows: int) -> str:
    """Match the observer's immutable closed-OHLCV prefix proof."""
    values = [[_bar_time(row), *(row.get(name) for name in
                                 ("open", "high", "low", "close", "volume"))]
              for row in rows[:prefix_rows]]
    encoded = json.dumps(values, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=True).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _validate_step_binding(step: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> tuple[int | None, list[str]]:
    problems: list[str] = []
    if step.get("contract_passed") is not True:
        problems.append("contract_not_passed")
    try:
        prefix_rows = int(step.get("prefix_rows"))
    except (TypeError, ValueError):
        prefix_rows = None
    if prefix_rows is None or prefix_rows <= 0 or prefix_rows > len(rows):
        problems.append("prefix_rows_out_of_cache_range")
        return prefix_rows, problems
    if str(step.get("market_cutoff") or "") != _bar_time(rows[prefix_rows - 1]):
        problems.append("market_cutoff_does_not_bind_prefix")
    expected_hash = step.get("cache_prefix_sha256")
    if expected_hash is not None and str(expected_hash) != cache_prefix_sha256(rows, prefix_rows):
        problems.append("cache_prefix_sha256_mismatch")
    return prefix_rows, problems


def _finite_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _origin(event: Mapping[str, Any]) -> dict[str, Any] | None:
    raw = event.get("native_origin")
    if not isinstance(raw, Mapping):
        return None
    t1 = str(raw.get("t1") or "")
    p1 = _finite_number(raw.get("p1"))
    if not t1 or p1 is None:
        return None
    result = {"t1": t1, "p1": p1}
    if raw.get("begin_bar_idx") is not None:
        try:
            result["begin_bar_idx"] = int(raw["begin_bar_idx"])
        except (TypeError, ValueError):
            pass
    return result


def _episode_key(symbol: str, origin: Mapping[str, Any]) -> tuple[str, str, str]:
    # V33/root numbering and event ids may move during a prefix replay.  The
    # physical native origin is the stable identity required by the protocol.
    return symbol, str(origin["t1"]), format(float(origin["p1"]), ".12g")


def _index_for_time(rows: Sequence[Mapping[str, Any]], value: Any) -> int | None:
    parsed = parse_datetime(value)
    if parsed is None:
        return None
    for idx, row in enumerate(rows):
        if parse_datetime(_bar_time(row)) == parsed:
            return idx
    return None


def _one_price(row: Mapping[str, Any]) -> bool:
    values = [_finite_number(row.get(name)) for name in ("open", "high", "low", "close")]
    return None not in values and max(values) - min(values) <= 1e-12


def _not_tradable(row: Mapping[str, Any]) -> str | None:
    status = row.get("tradestatus")
    if status is not None and str(status).strip().lower() in {"0", "false", "suspended"}:
        return "TRADE_STATUS_SUSPENDED"
    volume = _finite_number(row.get("volume"))
    if volume is not None and volume <= 0:
        return "NON_POSITIVE_VOLUME"
    return None


def _native_confirmation_value(event: Mapping[str, Any], step: Mapping[str, Any]) -> bool | None:
    proof = event.get("native_segment_end") or event.get("native_end")
    if not isinstance(proof, Mapping) or not isinstance(proof.get("confirmed"), bool):
        return None
    confirmed = bool(proof["confirmed"])
    if confirmed:
        try:
            expected_idx = int(step.get("prefix_rows")) - 1
            knowledge_idx = int(proof.get("knowledge_bar_idx"))
        except (TypeError, ValueError):
            return None
        if (knowledge_idx != expected_idx
                or str(proof.get("knowledge_time") or "")
                != str(step.get("market_cutoff") or "")):
            return None
    else:
        observed_now = (bool(str(proof.get("observed_at") or ""))
                        and str(proof.get("observed_at"))
                        == str(step.get("actually_processed_at") or ""))
        try:
            raw_bound_now = (
                int(proof.get("knowledge_bar_idx")) == int(step.get("prefix_rows")) - 1
                and str(proof.get("knowledge_time") or "")
                == str(step.get("market_cutoff") or "")
            )
        except (TypeError, ValueError):
            raw_bound_now = False
        if not (observed_now or raw_bound_now):
            # Ended prediction records retain their last native proof.  A stale
            # false copied into a later prefix is not a new native withdrawal.
            return None
    return confirmed


def _explicit_native_withdrawal(event: Mapping[str, Any], step: Mapping[str, Any]) -> bool:
    for transition in event.get("transitions") or []:
        if not isinstance(transition, Mapping) or transition.get("kind") != "NATIVE_END_WITHDRAWN":
            continue
        if str(transition.get("observed_at") or "") == str(step.get("actually_processed_at") or ""):
            return True
    return False


def _is_star_symbol(symbol: str) -> bool:
    normalized = symbol.lower().replace("_", ".")
    code = normalized.split(".")[-1]
    return code.startswith("688")


def _scenario_quantity(symbol: str, entry: float, position_cash: float) -> tuple[int | None, str | None]:
    affordable = int(position_cash // entry)
    if _is_star_symbol(symbol):
        if affordable < 200:
            return None, "POSITION_CASH_BELOW_STAR_MARKET_MINIMUM_200_SHARES"
        return affordable, None  # STAR: at least 200 shares, then one-share increments.
    quantity = (affordable // 100) * 100
    if quantity < 100:
        return None, "POSITION_CASH_BELOW_BOARD_LOT_100_SHARES"
    return quantity, None


def _scenario_costs(symbol: str, entry: float, exit_price: float,
                    config: EvaluationConfig) -> dict[str, Any]:
    quantity, reason = _scenario_quantity(symbol, entry, config.position_cash)
    if quantity is None:
        return {"status": "UNKNOWN", "reason": reason, "quantity_shares": None}
    buy_notional = quantity * entry
    sell_notional = quantity * exit_price
    buy_commission = max(config.min_commission, buy_notional * config.commission_bps_each_side / 10_000)
    sell_commission = max(config.min_commission, sell_notional * config.commission_bps_each_side / 10_000)
    transfer = (buy_notional + sell_notional) * config.transfer_bps_each_side / 10_000
    slippage = (buy_notional + sell_notional) * config.slippage_bps_each_side / 10_000
    stamp_tax = sell_notional * config.stamp_tax_sell_bps / 10_000
    total = buy_commission + sell_commission + transfer + slippage + stamp_tax
    gross_cash = quantity * (exit_price - entry)
    net_cash = gross_cash - total
    return {
        "status": "ASSUMPTION_SCENARIO_ONLY",
        "quantity_shares": quantity,
        "lot_policy": "STAR_688_MIN_200_THEN_1_SHARE_INCREMENT" if _is_star_symbol(symbol) else "BOARD_LOT_100_SHARES",
        "buy_notional": buy_notional,
        "sell_notional": sell_notional,
        "components_cash": {
            "buy_commission": buy_commission,
            "sell_commission": sell_commission,
            "transfer_fee": transfer,
            "slippage": slippage,
            "sell_stamp_tax": stamp_tax,
        },
        "total_cost_cash": total,
        "gross_pnl_cash": gross_cash,
        "net_scenario_pnl_cash": net_cash,
        "gross_return": gross_cash / config.position_cash,
        "net_scenario_return": net_cash / config.position_cash,
    }


def _price_path_scenario(
    *, rows: Sequence[Mapping[str, Any]], signal_prefix_rows: int,
    symbol: str, stop: float, config: EvaluationConfig,
) -> dict[str, Any]:
    entry_idx = int(signal_prefix_rows)
    if entry_idx >= len(rows):
        return {"status": "CENSORED", "outcome": "CENSORED_NO_ENTRY_BAR",
                "reason": "no_future_bar_after_first_seen_prefix"}
    entry_bar = rows[entry_idx]
    entry = _finite_number(entry_bar.get("open"))
    if entry is None or entry <= 0:
        return {"status": "UNKNOWN", "outcome": "NO_FILL_DATA_GAP",
                "reason": "next_bar_open_missing_or_invalid", "entry_bar_idx": entry_idx}
    if (untradable := _not_tradable(entry_bar)) is not None:
        return {"status": "UNKNOWN", "outcome": "SUSPENDED_NO_FILL",
                "reason": untradable, "entry_bar_idx": entry_idx,
                "entry_time": _bar_time(entry_bar)}
    if _one_price(entry_bar):
        return {"status": "UNKNOWN", "outcome": "LIMIT_LIQUIDITY_UNKNOWN",
                "reason": "next_bar_is_one_price_and_fill_is_unproven", "entry_bar_idx": entry_idx,
                "entry_time": _bar_time(entry_bar)}
    if stop <= 0 or entry <= stop:
        return {"status": "UNKNOWN", "outcome": "INVALID_RISK_GEOMETRY",
                "reason": "entry_open_is_not_above_candidate_low", "entry_price": entry,
                "stop_price": stop, "entry_bar_idx": entry_idx}
    quantity, quantity_reason = _scenario_quantity(symbol, entry, config.position_cash)
    if quantity is None:
        return {"status": "UNKNOWN", "outcome": "POSITION_SIZE_UNKNOWN",
                "reason": quantity_reason, "entry_bar_idx": entry_idx,
                "entry_price": entry, "position_cash": config.position_cash}

    risk = entry - stop
    target = entry + config.reward_r_multiple * risk
    entry_time = parse_datetime(_bar_time(entry_bar))
    if entry_time is None:
        return {"status": "UNKNOWN", "outcome": "NO_FILL_DATA_GAP",
                "reason": "entry_bar_time_invalid", "entry_bar_idx": entry_idx}

    session_dates: list[Any] = []
    for row in rows[entry_idx:]:
        when = parse_datetime(_bar_time(row))
        if when is not None and when.date() not in session_dates:
            session_dates.append(when.date())
    allowed_dates = session_dates[: config.max_holding_trade_days]
    sell_dates = set(allowed_dates[1:])  # A shares: entry day cannot be sold.
    exit_price: float | None = None
    exit_idx: int | None = None
    exit_reason = ""
    for idx in range(entry_idx + 1, len(rows)):
        row = rows[idx]
        when = parse_datetime(_bar_time(row))
        if when is None or when.date() not in sell_dates:
            continue
        opened = _finite_number(row.get("open"))
        high = _finite_number(row.get("high"))
        low = _finite_number(row.get("low"))
        if None in (opened, high, low):
            return {"status": "UNKNOWN", "outcome": "DATA_GAP",
                    "reason": "future_ohlc_missing", "entry_bar_idx": entry_idx,
                    "affected_bar_idx": idx}
        stop_hit = low <= stop
        target_hit = high >= target
        if not (stop_hit or target_hit):
            continue
        if (untradable := _not_tradable(row)) is not None:
            return {"status": "UNKNOWN", "outcome": "SUSPENDED_EXIT_UNKNOWN",
                    "reason": untradable, "entry_bar_idx": entry_idx,
                    "affected_bar_idx": idx}
        if _one_price(row):
            return {"status": "UNKNOWN", "outcome": "LIMIT_LIQUIDITY_UNKNOWN",
                    "reason": "trigger_bar_is_one_price_and_exit_fill_is_unproven",
                    "entry_bar_idx": entry_idx, "affected_bar_idx": idx}
        # Conservative scenario rule: a same-bar stop/target conflict is
        # priced as the stop.  This is a scenario convention, not actual path.
        if stop_hit:
            exit_price = opened if opened < stop else stop
            exit_reason = "STOP_GAP" if opened < stop else (
                "STOP_PRIORITY_SAME_BAR" if target_hit else "STOP")
        else:
            exit_price = target
            exit_reason = "TARGET_2R"
        exit_idx = idx
        break

    if exit_price is None:
        if len(allowed_dates) < config.max_holding_trade_days:
            return {"status": "CENSORED", "outcome": "CENSORED_HORIZON",
                    "reason": "cache_does_not_cover_full_holding_horizon",
                    "entry_bar_idx": entry_idx, "covered_trade_days": len(allowed_dates)}
        final_date = allowed_dates[-1]
        possible = [(idx, row) for idx, row in enumerate(rows[entry_idx:], start=entry_idx)
                    if (parse_datetime(_bar_time(row)) or datetime.min).date() == final_date]
        if not possible:
            return {"status": "UNKNOWN", "outcome": "DATA_GAP",
                    "reason": "holding_horizon_close_missing", "entry_bar_idx": entry_idx}
        exit_idx, exit_row = possible[-1]
        final_time = parse_datetime(_bar_time(exit_row))
        if not (exit_row.get("session_complete") is True
                or (final_time is not None and final_time.hour == 15 and final_time.minute == 0)):
            return {"status": "CENSORED", "outcome": "CENSORED_HORIZON",
                    "reason": "fifth_session_is_not_proven_closed_at_15_00",
                    "entry_bar_idx": entry_idx, "affected_bar_idx": exit_idx}
        if (untradable := _not_tradable(exit_row)) is not None:
            return {"status": "UNKNOWN", "outcome": "SUSPENDED_EXIT_UNKNOWN",
                    "reason": untradable, "entry_bar_idx": entry_idx,
                    "affected_bar_idx": exit_idx}
        exit_price = _finite_number(exit_row.get("close"))
        if exit_price is None:
            return {"status": "UNKNOWN", "outcome": "DATA_GAP",
                    "reason": "holding_horizon_close_invalid", "entry_bar_idx": entry_idx}
        if _one_price(exit_row):
            return {"status": "UNKNOWN", "outcome": "LIMIT_LIQUIDITY_UNKNOWN",
                    "reason": "horizon_exit_bar_is_one_price_and_fill_is_unproven",
                    "entry_bar_idx": entry_idx, "affected_bar_idx": exit_idx}
        exit_reason = "MAX_HOLDING_CLOSE"

    costs = _scenario_costs(symbol, entry, exit_price, config)
    if costs.get("status") == "UNKNOWN":
        return {"status": "UNKNOWN", "outcome": "POSITION_SIZE_UNKNOWN",
                "reason": costs.get("reason"), "entry_bar_idx": entry_idx,
                "entry_price": entry, "exit_bar_idx": exit_idx,
                "exit_price": exit_price}
    gross = float(costs["gross_pnl_cash"])
    net = float(costs["net_scenario_pnl_cash"])
    gross_outcome = "WIN" if gross > 0 else "LOSS" if gross < 0 else "FLAT"
    outcome = "WIN" if net > 0 else "LOSS" if net < 0 else "FLAT"
    return {
        "status": "OBSERVED_OHLC_SCENARIO",
        "outcome": outcome,
        "net_scenario_outcome": outcome,
        "gross_outcome": gross_outcome,
        "exit_reason": exit_reason,
        "entry_bar_idx": entry_idx,
        "entry_time": _bar_time(entry_bar),
        "entry_price": entry,
        "stop_price": stop,
        "target_price": target,
        "planned_reward_r_multiple": config.reward_r_multiple,
        "exit_bar_idx": exit_idx,
        "exit_time": _bar_time(rows[exit_idx]) if exit_idx is not None else None,
        "exit_price": exit_price,
        "realized_gross_r_multiple": (exit_price - entry) / risk,
        "holding_trade_days_policy": (
            "entry_session_counts_as_day_1; exits are inspected from the next "
            "observed trading session; close on day max_holding_trade_days"
        ),
        "costs": costs,
    }


def _cache_info(cache_root: Path, symbol: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    path = cache_path_for_symbol(cache_root, symbol, "5M")
    if not path.is_file():
        return [], {"path": str(path), "sha256": None, "status": "MISSING"}
    raw = path.read_bytes()
    payload = json.loads(raw.decode("utf-8-sig"))
    provenance = payload.get("data_provenance") if isinstance(payload, Mapping) else None
    validated = list(load_cached_klines(cache_root, symbol, "5M", bar_time_semantics="end"))
    raw_rows = payload.get("rows") if isinstance(payload, Mapping) else None
    rows: list[dict[str, Any]] = []
    for idx, validated_row in enumerate(validated):
        item = dict(validated_row)
        if isinstance(raw_rows, list) and idx < len(raw_rows) and isinstance(raw_rows[idx], Mapping):
            for name in ("tradestatus", "session_complete"):
                if name in raw_rows[idx]:
                    item[name] = raw_rows[idx][name]
        rows.append(item)
    return rows, {
        "path": str(path.resolve()), "sha256": hashlib.sha256(raw).hexdigest(),
        "row_count": len(rows), "bar_time_semantics": "end",
        "data_provenance": dict(provenance or {}), "status": "LOADED",
    }


def evaluate_prediction_steps(
    steps: Sequence[Mapping[str, Any]], *, cache_root: str | Path,
    config: EvaluationConfig | None = None,
) -> dict[str, Any]:
    """Evaluate causal prefix steps without sending or touching production state."""
    cfg = config or EvaluationConfig()
    cfg.validate()
    root = Path(cache_root)
    cache_by_symbol: dict[str, tuple[list[dict[str, Any]], dict[str, Any]]] = {}
    appearances: dict[tuple[str, str, str], list[tuple[int, Mapping[str, Any], Mapping[str, Any]]]] = {}
    rejected: list[dict[str, Any]] = []

    for step_index, raw_step in enumerate(steps):
        step = dict(raw_step)
        symbol = str(step.get("symbol") or "").strip()
        if step.get("contract_passed") is not True:
            rejected.append({"step_index": step_index, "symbol": symbol,
                             "reason": "contract_not_passed"})
            continue
        if not symbol:
            rejected.append({"step_index": step_index, "reason": "symbol_missing"})
            continue
        candidates = step.get("prediction_candidates")
        if not isinstance(candidates, list):
            rejected.append({"step_index": step_index, "symbol": symbol,
                             "reason": "prediction_candidates_missing"})
            continue
        for event in candidates:
            if not isinstance(event, Mapping):
                continue
            origin = _origin(event)
            if origin is None:
                rejected.append({"step_index": step_index, "symbol": symbol,
                                 "event_id": event.get("event_id"), "reason": "native_origin_missing"})
                continue
            appearances.setdefault(_episode_key(symbol, origin), []).append((step_index, step, event))

    episodes: list[dict[str, Any]] = []
    for key, candidate_records in appearances.items():
        candidate_records.sort(key=lambda item: item[0])
        step_index, first_step, first_event = candidate_records[0]
        symbol = key[0]
        if symbol not in cache_by_symbol:
            cache_by_symbol[symbol] = _cache_info(root, symbol)
        rows, cache = cache_by_symbol[symbol]
        # An episode is admitted only by prediction_candidates.  Once admitted,
        # prediction_followups is the canonical current-state stream and can
        # retain ended/withdrawn records that no longer appear as candidates.
        records_by_step: dict[int, tuple[int, Mapping[str, Any], Mapping[str, Any]]] = {}
        followup_rejections: list[dict[str, Any]] = []
        for later_index, later_step_raw in enumerate(steps):
            if later_index < step_index or str(later_step_raw.get("symbol") or "").strip() != symbol:
                continue
            for field in ("prediction_candidates", "prediction_followups"):
                values = later_step_raw.get(field)
                if not isinstance(values, list):
                    continue
                for later_event in values:
                    if not isinstance(later_event, Mapping):
                        continue
                    later_origin = _origin(later_event)
                    if later_origin is None or _episode_key(symbol, later_origin) != key:
                        continue
                    _prefix, binding_problems = _validate_step_binding(later_step_raw, rows)
                    if binding_problems:
                        followup_rejections.append({"step_index": later_index, "source": field,
                                                    "reasons": binding_problems})
                        continue
                    # Followups overwrite a duplicate candidate from the same
                    # step because they carry the full current/ended state.
                    records_by_step[later_index] = (later_index, later_step_raw, later_event)
        records = [records_by_step[index] for index in sorted(records_by_step)]
        problems: list[str] = []
        prefix_rows, first_binding_problems = _validate_step_binding(first_step, rows)
        problems.extend(first_binding_problems)
        prefix_rows = int(prefix_rows) if prefix_rows is not None else -1
        if not rows:
            problems.append("cache_missing_or_empty")
        cutoff = str(first_step.get("market_cutoff") or "")
        if str(first_event.get("first_seen_market_time") or "") != cutoff:
            problems.append("first_seen_market_time_was_backfilled_or_prefix_missing")
        if str(first_event.get("first_seen_at") or "") != str(first_step.get("actually_processed_at") or ""):
            problems.append("first_seen_processing_time_does_not_bind_step")
        event_time = str(first_event.get("event_time") or "")
        event_idx = _index_for_time(rows, event_time) if rows else None
        if event_idx is None:
            problems.append("event_time_not_in_cache")
            age = None
        else:
            age = prefix_rows - 1 - event_idx
            if age < 0:
                problems.append("event_time_is_in_future")
            elif age > cfg.max_candidate_age_bars:
                problems.append("candidate_age_exceeded_48_closed_bars")
        stop = _finite_number(first_event.get("candidate_low"))
        if stop is None or stop <= 0:
            problems.append("candidate_low_missing_or_invalid")

        episode = {
            "symbol": symbol,
            "episode_key": {"symbol": key[0], "native_origin_t1": key[1], "native_origin_p1": key[2]},
            "event_id_first_seen": first_event.get("event_id"),
            "native_origin": _origin(first_event),
            "first_seen_step_index": step_index,
            "first_seen_market_time": first_event.get("first_seen_market_time"),
            "first_seen_at": first_event.get("first_seen_at"),
            "event_time": event_time,
            "event_price": first_event.get("event_price"),
            "candidate_low": stop,
            "candidate_age_bars_at_first_seen": age,
            "repeated_prefix_observations": len(records),
            "followup_rejections": followup_rejections,
            "causal_eligibility": "ELIGIBLE" if not problems else "REJECTED",
            "causal_rejection_reasons": problems,
            "cache_sha256": cache.get("sha256"),
        }
        if problems:
            episode.update({
                "ohlc_price_path_scenario": {"status": "UNKNOWN", "outcome": "NOT_EVALUATED",
                                             "reason": "causal_contract_failed"},
                "native_end_success": {"status": "UNKNOWN", "value": None,
                                       "reason": "causal_contract_failed"},
            })
            episodes.append(episode)
            continue

        scenario = _price_path_scenario(rows=rows, signal_prefix_rows=prefix_rows,
                                        symbol=symbol, stop=float(stop), config=cfg)
        first_idx = prefix_rows - 1
        native_states: list[dict[str, Any]] = []
        candidate_end_records: list[dict[str, Any]] = []
        for later_step_index, later_step, later_event in records:
            candidate_state = str(later_event.get("state") or "").upper()
            if candidate_state in {"WITHDRAWN", "INVALIDATED", "EXPIRED"}:
                candidate_end_records.append({
                    "step_index": later_step_index,
                    "market_time": str(later_step.get("market_cutoff") or ""),
                    "state": candidate_state,
                    "reason": later_event.get("reason"),
                })
            current_value = _native_confirmation_value(later_event, later_step)
            explicit_withdrawal = _explicit_native_withdrawal(later_event, later_step)
            if current_value is None and not explicit_withdrawal:
                continue
            try:
                later_prefix = int(later_step.get("prefix_rows"))
            except (TypeError, ValueError):
                continue
            native_states.append({
                "step_index": later_step_index,
                "prefix_end_idx": later_prefix - 1,
                "market_time": str(later_step.get("market_cutoff") or ""),
                "confirmed_current": current_value,
                "explicit_native_withdrawal": explicit_withdrawal,
            })
        observed_prefix_ends: list[int] = []
        for _record_index, record_step, _record_event in records:
            try:
                observed_prefix_ends.append(int(record_step.get("prefix_rows") or 0) - 1)
            except (TypeError, ValueError):
                continue
        observed_until = min(len(rows) - 1, max(observed_prefix_ends or [first_idx]))
        native_window_end = min(len(rows) - 1, event_idx + cfg.max_candidate_age_bars)
        low_scan_end = min(observed_until, native_window_end)
        broken_at = next((idx for idx in range(event_idx + 1, low_scan_end + 1)
                          if (_finite_number(rows[idx].get("low")) or math.inf) < float(stop)), None)
        in_window_confirmations = [state for state in native_states
                                   if state["confirmed_current"] is True
                                   and state["prefix_end_idx"] - event_idx <= cfg.max_candidate_age_bars]
        first_confirmation = in_window_confirmations[0] if in_window_confirmations else None
        withdrawal = None
        if first_confirmation is not None:
            withdrawal = next((state for state in native_states
                               if state["step_index"] > first_confirmation["step_index"]
                               and (state["confirmed_current"] is False
                                    or state["explicit_native_withdrawal"])), None)
        observed_confirmation = {
            "status": "OBSERVED" if first_confirmation is not None else "NOT_OBSERVED",
            "value": first_confirmation is not None,
            "first_confirmed_at": first_confirmation.get("market_time") if first_confirmation else None,
            "confirmation_age_bars": (first_confirmation["prefix_end_idx"] - event_idx
                                      if first_confirmation else None),
            "later_withdrawal_observed": withdrawal is not None,
            "withdrawn_at": withdrawal.get("market_time") if withdrawal else None,
            "current_proof_history": native_states,
            "limitation": "Rust native confirmation is current-prefix evidence and can later withdraw",
        }
        if broken_at is not None:
            native_result = {"status": "UNKNOWN", "value": None,
                             "outcome": "PREDICTION_INVALIDATED_BY_NEW_LOW",
                             "reason": "new_low_prevents_a_durable_native_end_success_claim",
                             "invalidated_at": _bar_time(rows[broken_at])}
        elif withdrawal is not None:
            native_result = {"status": "UNKNOWN", "value": None,
                             "outcome": "OBSERVED_NATIVE_CONFIRMATION_LATER_WITHDRAWN",
                             "reason": "current-prefix confirmation was not durable",
                             "withdrawn_at": withdrawal.get("market_time")}
        elif first_confirmation is not None:
            native_result = {"status": "UNKNOWN", "value": None,
                             "outcome": "CURRENT_NATIVE_CONFIRMATION_OBSERVED_DURABILITY_UNKNOWN",
                             "reason": "a current true proof cannot be promoted to terminal durable success"}
        elif observed_until >= native_window_end:
            native_result = {"status": "UNKNOWN", "value": None,
                             "outcome": "NATIVE_END_NOT_CONFIRMED_IN_OBSERVED_48",
                             "reason": "absence_of_proof_is_not_proof_of_failure"}
        else:
            native_result = {"status": "UNKNOWN", "value": None,
                             "outcome": "FOLLOWUP_WINDOW_INCOMPLETE",
                             "reason": "transcript_does_not_cover_48_bars_or_confirmation"}
        episode.update({
            "ohlc_price_path_scenario": scenario,
            "candidate_episode_end": ({"status": "ENDED", **candidate_end_records[0]}
                                      if candidate_end_records else {"status": "ACTIVE_OR_UNOBSERVED"}),
            "observed_native_confirmation": observed_confirmation,
            "native_end_success": native_result,
            "actual_trade_status": "UNKNOWN",
            "actual_trade_outcome": None,
            "actual_trade_unknown_reasons": [
                "OHLC_HAS_NO_ORDER_BOOK_OR_LIMIT_LIQUIDITY_PROOF",
                "SUSPENSION_AND_TRADE_STATUS_NOT_BOUND_TO_EACH_BAR",
                "PRICE_ADJUSTMENT_CONTINUITY_NOT_PROVEN_FOR_EXECUTION",
                "ACCOUNT_COMMISSION_AND_ACTUAL_FILL_ARE_UNKNOWN",
            ],
        })
        episodes.append(episode)

    eligible = [row for row in episodes if row["causal_eligibility"] == "ELIGIBLE"]
    scenario_completed = [row for row in eligible
                          if row["ohlc_price_path_scenario"].get("outcome") in {"WIN", "LOSS"}]
    wins = [row for row in scenario_completed if row["ohlc_price_path_scenario"]["outcome"] == "WIN"]
    losses = [row for row in scenario_completed if row["ohlc_price_path_scenario"]["outcome"] == "LOSS"]
    enough_samples = len(scenario_completed) >= cfg.min_completed_independent_episodes
    raw_win_rate = len(wins) / len(scenario_completed) if enough_samples else None
    average_win = (sum(row["ohlc_price_path_scenario"]["costs"]["net_scenario_return"] for row in wins)
                   / len(wins)) if wins else None
    average_loss = (sum(row["ohlc_price_path_scenario"]["costs"]["net_scenario_return"] for row in losses)
                    / len(losses)) if losses else None
    raw_payoff = (average_win / abs(average_loss)
                  if enough_samples and average_win is not None and average_loss not in (None, 0) else None)
    unknown_reasons = ["TARGETED_SELECTION_IS_NOT_REPRESENTATIVE"]
    if len(scenario_completed) < cfg.min_completed_independent_episodes:
        unknown_reasons.append(
            f"COMPLETED_INDEPENDENT_EPISODES_BELOW_MINIMUM_{cfg.min_completed_independent_episodes}")
    if any(row.get("actual_trade_status") != "KNOWN" for row in eligible):
        unknown_reasons.append("ACTUAL_TRADE_EXECUTION_IS_UNKNOWN")

    outcome_counts: dict[str, int] = {}
    gross_outcome_counts: dict[str, int] = {}
    for row in eligible:
        outcome = str(row["ohlc_price_path_scenario"].get("outcome") or "UNKNOWN")
        outcome_counts[outcome] = outcome_counts.get(outcome, 0) + 1
        gross_outcome = str(row["ohlc_price_path_scenario"].get("gross_outcome") or "UNKNOWN")
        gross_outcome_counts[gross_outcome] = gross_outcome_counts.get(gross_outcome, 0) + 1
    result = {
        "schema_version": SCHEMA_VERSION,
        "protocol_revision": PROTOCOL_REVISION,
        "no_send": True,
        "production_state_written": False,
        "protocol": {
            "sample_unit": "one symbol plus physical native L0 origin episode",
            "deduplication": "repeated prefixes, stages, event ids and V33 root renumbering do not add samples",
            "signal_age": "first seen must be within 48 closed 5M bars of event_time",
            "entry": "next observed 5M bar open, scenario only",
            "sell_eligibility": "T+1; entry-session exits are ignored",
            "stop": "candidate_low; open below stop uses worse open",
            "target": f"{cfg.reward_r_multiple:g}R",
            "same_bar_conflict": "conservative OHLC scenario uses stop first",
            "holding_horizon": f"{cfg.max_holding_trade_days} observed trading sessions including entry session",
            "native_end": "requires later transcript-visible native confirmation within 48 bars and no earlier new low",
            "actual_probability": "UNKNOWN: targeted sample and OHLC do not prove execution",
        },
        "cost_config": {**asdict(cfg), "status": "ASSUMPTION_SCENARIO_ONLY",
                        "actual_account_cost_status": "UNKNOWN"},
        "cache_evidence": {symbol: info for symbol, (_rows, info) in cache_by_symbol.items()},
        "input_step_count": len(steps),
        "independent_episode_count": len(episodes),
        "eligible_episode_count": len(eligible),
        "rejected": rejected,
        "episodes": episodes,
        "descriptive_scenario_statistics": {
            "status": "DESCRIPTIVE_ONLY_NOT_A_PROBABILITY",
            "outcome_basis": "net_scenario_pnl_after_assumed_costs",
            "outcome_counts": outcome_counts,
            "gross_outcome_counts": gross_outcome_counts,
            "completed_win_loss_count": len(scenario_completed),
            "win_count": len(wins), "loss_count": len(losses),
            "observed_win_rate_raw": raw_win_rate,
            "average_win_net_scenario_return_raw": average_win,
            "average_loss_net_scenario_return_raw": average_loss,
            "observed_payoff_ratio_raw": raw_payoff,
        },
        "success_rate": {"status": "UNKNOWN", "value": None, "reasons": unknown_reasons},
        "payoff_ratio": {"status": "UNKNOWN", "value": None,
                         "reasons": unknown_reasons + (["ZERO_WIN_OR_LOSS_DENOMINATOR"]
                                                       if raw_payoff is None else [])},
        "actual_net_return": {"status": "UNKNOWN", "value": None,
                              "reason": "scenario cost settings are assumptions, not account records"},
    }
    return result


def write_evaluation(path: str | Path, payload: Mapping[str, Any]) -> Path:
    """Atomically write an isolated report; no production pointer is touched."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target
