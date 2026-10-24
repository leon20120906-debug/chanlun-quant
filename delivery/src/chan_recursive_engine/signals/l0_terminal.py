from __future__ import annotations

from datetime import datetime, timedelta
from functools import lru_cache
import hashlib
import json
import math
from typing import Any, Mapping, Sequence

from .indicators.macd import compute_macd_rows, parse_time_key
from .macd_divergence import (
    aggregate_leg_macd_metrics,
    build_segment_macd_metrics_by_idx,
    compare_leg_macd_divergence,
    leg_macd_value_evidence,
)


TERMINAL_SCHEMA_VERSION = 1
MACD_WARMUP_BARS = 70


def _float(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@lru_cache(maxsize=1_000_000)
def _time_text(value: str) -> datetime | None:
    parsed = parse_time_key(value)
    return parsed.replace(tzinfo=None) if parsed is not None else None


def _time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    return _time_text(str(value or ""))


def _direction(row: Mapping[str, Any]) -> str:
    direction = str(row.get("direction") or row.get("dir") or "").strip().lower()
    if direction in {"up", "down"}:
        return direction
    p1, p2 = _float(row.get("p1")), _float(row.get("p2"))
    if p1 is None or p2 is None:
        return "unknown"
    return "up" if p2 > p1 else "down" if p2 < p1 else "unknown"


def _same_price(left: Any, right: Any) -> bool:
    a, b = _float(left), _float(right)
    if a is None or b is None:
        return False
    return math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-8)


def l0_terminal_identity(segment: Mapping[str, Any]) -> str:
    """Return the stable L0 identity used across tail redraws.

    The end point is deliberately excluded: a growing L0 keeps the same
    identity while its terminal stroke and candidate extreme move.
    """
    t1 = str(segment.get("t1") or "")
    p1 = _float(segment.get("p1"))
    payload = {
        "direction": _direction(segment),
        "p1": format(p1, ".12g") if p1 is not None else "",
        "t1": t1,
    }
    digest = hashlib.sha256(
        json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:20]
    return f"l0-terminal:{digest}"


def _segment_payload(segment: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "idx": _int(segment.get("idx")) or 0,
        "t1": str(segment.get("t1") or ""),
        "t2": str(segment.get("t2") or ""),
        "p1": _float(segment.get("p1")),
        "p2": _float(segment.get("p2")),
        "direction": _direction(segment),
        "is_sure": bool(segment.get("is_sure")),
    }


def _source_indices(segment: Mapping[str, Any]) -> list[int]:
    values = segment.get("constituent_stroke_indices")
    if values is None:
        values = segment.get("stroke_indices")
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes)):
        return []
    result: list[int] = []
    for value in values:
        parsed = _int(value)
        if parsed is not None:
            result.append(parsed)
    return result


def _prepare_klines(
    klines: Sequence[Mapping[str, Any]],
    *,
    as_of_bar: datetime,
    as_of_close: datetime,
    market_time: datetime,
) -> tuple[list[dict[str, Any]], dict[datetime, datetime], list[str]]:
    errors: list[str] = []
    rows: list[dict[str, Any]] = []
    seen: set[datetime] = set()
    for raw in klines:
        row = dict(raw)
        opened = _time(row.get("time_key") or row.get("time"))
        if opened is None:
            errors.append("kline_time_invalid")
            continue
        if opened in seen:
            errors.append("kline_time_duplicate")
            continue
        seen.add(opened)
        row["time_key"] = opened
        rows.append(row)
    rows.sort(key=lambda item: item["time_key"])
    if not rows:
        return [], {}, sorted(set(errors + ["closed_klines_missing"]))
    if rows[-1]["time_key"] != as_of_bar:
        errors.append("as_of_bar_time_mismatch")
    if as_of_close != as_of_bar + timedelta(minutes=1):
        errors.append("as_of_close_time_mismatch")
    close_times: dict[datetime, datetime] = {}
    for row in rows:
        opened = row["time_key"]
        closed = opened + timedelta(minutes=1)
        if closed <= opened:
            errors.append("kline_close_order_invalid")
            continue
        close_times[opened] = closed
    if as_of_close > market_time:
        errors.append("terminal_source_after_market_time")
    cutoff = min(as_of_close, market_time)
    closed_rows = [row for row in rows if close_times.get(row["time_key"], cutoff + timedelta(1)) <= cutoff]
    return closed_rows, close_times, sorted(set(errors))


def _validate_segment_sources(
    segment: Mapping[str, Any],
    strokes: Sequence[Mapping[str, Any]],
    stroke_positions: Mapping[int, int],
) -> tuple[list[dict[str, Any]], list[str]]:
    missing: list[str] = []
    indices = _source_indices(segment)
    if not indices:
        return [], ["constituent_stroke_indices_missing"]
    if len(indices) != len(set(indices)):
        missing.append("constituent_stroke_indices_duplicate")
    positions = [stroke_positions.get(index) for index in indices]
    if any(position is None for position in positions):
        return [], sorted(set(missing + ["constituent_stroke_missing"]))
    numeric_positions = [int(position) for position in positions if position is not None]
    if numeric_positions != list(range(numeric_positions[0], numeric_positions[0] + len(numeric_positions))):
        missing.append("constituent_strokes_not_contiguous")
    source = [dict(strokes[position]) for position in numeric_positions]
    directions = [_direction(row) for row in source]
    if any(direction not in {"up", "down"} for direction in directions):
        missing.append("constituent_stroke_direction_invalid")
    if any(left == right for left, right in zip(directions, directions[1:])):
        missing.append("constituent_strokes_not_alternating")
    if source:
        if (
            str(source[0].get("t1") or "") != str(segment.get("t1") or "")
            or not _same_price(source[0].get("p1"), segment.get("p1"))
            or str(source[-1].get("t2") or "") != str(segment.get("t2") or "")
            or not _same_price(source[-1].get("p2"), segment.get("p2"))
            or _direction(source[-1]) != _direction(segment)
        ):
            missing.append("segment_geometry_source_mismatch")
    return source, sorted(set(missing))


def _metrics_ready(
    previous: Mapping[str, Any],
    current: Mapping[str, Any],
    metrics: Mapping[int, Mapping[str, Any]],
    kline_times: Sequence[datetime],
) -> tuple[bool, list[str]]:
    missing: list[str] = []
    for stroke in (previous, current):
        idx = _int(stroke.get("idx"))
        metric = metrics.get(idx or 0)
        if idx is None or not isinstance(metric, Mapping) or float(metric.get("bar_count") or 0.0) <= 0.0:
            missing.append(f"macd_stroke_{idx if idx is not None else 'unknown'}_missing")
    start = min(filter(None, (_time(previous.get("t1")), _time(current.get("t1")))), default=None)
    end = max(filter(None, (_time(previous.get("t2")), _time(current.get("t2")))), default=None)
    times = kline_times
    if start is None or end is None:
        missing.append("stroke_time_invalid")
    elif not times or times[0] > start or times[-1] < end:
        missing.append("ohlc_interval_not_fully_covered")
    elif sum(1 for value in times if value <= start) < MACD_WARMUP_BARS:
        missing.append("macd_warmup_insufficient")
    return not missing, sorted(set(missing))


def _fractal_matches(
    fractal: Mapping[str, Any], *, direction: str, candidate_time: datetime, candidate_price: float
) -> bool:
    kind = str(fractal.get("type") or fractal.get("kind") or "").strip().lower()
    if direction == "down" and kind not in {"bottom", "bottom_fractal", "底分型"}:
        return False
    if direction == "up" and kind not in {"top", "top_fractal", "顶分型"}:
        return False
    middle = fractal.get("middle")
    if not isinstance(middle, Mapping):
        return False
    begin = _time(middle.get("time_begin") or middle.get("t1") or middle.get("time"))
    end = _time(middle.get("time_end") or middle.get("t2") or middle.get("time"))
    if begin is None or end is None or not (begin <= candidate_time <= end):
        return False
    extreme = middle.get("low") if direction == "down" else middle.get("high")
    return _same_price(extreme, candidate_price)


def _local_reversal(
    *,
    direction: str,
    candidate_time: datetime,
    candidate_price: float,
    break_level: float,
    fractals: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
    close_times: Mapping[datetime, datetime],
    cutoff: datetime,
) -> tuple[
    bool,
    datetime | None,
    float | None,
    bool,
    datetime | None,
    dict[str, Any] | None,
    list[str],
]:
    matching: list[tuple[datetime, dict[str, Any]]] = []
    future_match = False
    for raw in fractals:
        fractal = dict(raw)
        if not _fractal_matches(
            fractal, direction=direction, candidate_time=candidate_time, candidate_price=candidate_price
        ):
            continue
        formed_at = _time(fractal.get("formed_at_time"))
        if formed_at is None:
            continue
        if formed_at > cutoff:
            future_match = True
            continue
        matching.append((formed_at, fractal))
    if not matching:
        reason = "confirmed_local_fractal_future" if future_match else "confirmed_local_fractal_missing"
        return False, None, None, False, None, None, [reason]
    formed_at, fractal = min(matching, key=lambda item: item[0])
    trigger_time: datetime | None = None
    trigger_price: float | None = None
    broken_at: datetime | None = None
    for row in klines:
        opened = _time(row.get("time_key") or row.get("time"))
        if opened is None or opened <= candidate_time:
            continue
        closed = close_times.get(opened)
        if closed is None or closed < formed_at or closed > cutoff:
            continue
        low, high = _float(row.get("low")), _float(row.get("high"))
        broke_candidate = bool(
            (direction == "down" and low is not None and low < candidate_price)
            or (direction == "up" and high is not None and high > candidate_price)
        )
        if broke_candidate and broken_at is None:
            broken_at = closed
        close = _float(row.get("close"))
        if close is None:
            continue
        crossed = close > break_level if direction == "down" else close < break_level
        if crossed and trigger_time is None and broken_at is None:
            trigger_time, trigger_price = closed, close
    missing: list[str] = []
    if broken_at is not None:
        missing.append("candidate_extreme_broken")
    if trigger_time is None:
        missing.append("closed_bar_break_missing")
    return (
        trigger_time is not None,
        trigger_time,
        trigger_price,
        broken_at is not None,
        broken_at,
        fractal,
        missing,
    )


def _native_end(
    segment: Mapping[str, Any], termination: Mapping[str, Any], cutoff: datetime
) -> tuple[bool, datetime | None, list[str]]:
    formal_ended = bool(segment.get("is_sure"))
    if not formal_ended:
        return False, None, ["native_formal_end_missing"]
    known_at = _time(termination.get("native_end_known_at"))
    reliable = bool(
        str(termination.get("reason") or termination.get("native_reason") or "")
        and termination.get("all_constituent_strokes_sure") is True
        and termination.get("element_inside_is_sure") is True
        and termination.get("retained_eigen_third_was_sure") is True
    )
    missing: list[str] = []
    if known_at is None:
        missing.append("native_end_known_at_missing")
    elif known_at > cutoff:
        missing.append("native_end_evidence_future")
        known_at = None
    if not reliable:
        missing.append("native_end_reliable_evidence_missing")
        known_at = None
    return True, known_at, missing


def _empty_observation(segment: Mapping[str, Any], missing: Sequence[str]) -> dict[str, Any]:
    termination = segment.get("termination") if isinstance(segment.get("termination"), Mapping) else {}
    return {
        "identity": l0_terminal_identity(segment),
        "segment": _segment_payload(segment),
        "weakening_candidate": None,
        "local_reversal_triggered": False,
        "formal_ended": bool(segment.get("is_sure")),
        "timing_ready": False,
        "phase": "unknown",
        "missing_evidence": sorted(set(str(item) for item in missing)),
        "candidate_extreme": None,
        "local_invalidation": None,
        "trigger_evidence_at": None,
        "trigger_price": None,
        "local_reversal_at": None,
        "local_reversal_price": None,
        "termination": dict(termination),
        "source_stroke_indices": _source_indices(segment),
    }


def analyze_l0_terminals(
    terminal_source: Mapping[str, Any],
    *,
    klines: Sequence[Mapping[str, Any]],
    market_time: Any,
    current_price: float | None = None,
    macd_rows: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Analyze weakening and local reversal evidence inside each exported L0.

    ``terminal_source`` is the native exporter contract.  This function never
    changes the formal segmentation and never uses a live quote to create a
    structural confirmation.
    """
    errors: list[str] = []
    if not isinstance(terminal_source, Mapping):
        return {"by_identity": {}, "observations": [], "errors": ["terminal_source_invalid"]}
    if _int(terminal_source.get("schema_version")) != TERMINAL_SCHEMA_VERSION:
        errors.append("terminal_source_schema_unsupported")
    as_of_bar = _time(terminal_source.get("as_of_bar_time"))
    as_of_close = _time(terminal_source.get("as_of_close_time"))
    market = _time(market_time)
    if as_of_bar is None:
        errors.append("as_of_bar_time_invalid")
    if as_of_close is None:
        errors.append("as_of_close_time_invalid")
    if market is None:
        errors.append("market_time_invalid")
    strokes_raw = terminal_source.get("strokes")
    segments_raw = terminal_source.get("segments")
    fractals_raw = terminal_source.get("fractals")
    if not isinstance(strokes_raw, Sequence) or isinstance(strokes_raw, (str, bytes)):
        errors.append("terminal_strokes_invalid")
        strokes_raw = []
    if not isinstance(segments_raw, Sequence) or isinstance(segments_raw, (str, bytes)):
        errors.append("terminal_segments_invalid")
        segments_raw = []
    if not isinstance(fractals_raw, Sequence) or isinstance(fractals_raw, (str, bytes)):
        errors.append("terminal_fractals_invalid")
        fractals_raw = []
    if as_of_bar is None or as_of_close is None or market is None:
        observations = [_empty_observation(dict(item), errors) for item in segments_raw if isinstance(item, Mapping)]
        return {
            "by_identity": {item["identity"]: item for item in observations},
            "observations": observations,
            "errors": sorted(set(errors)),
        }

    closed_klines, close_times, time_errors = _prepare_klines(
        klines, as_of_bar=as_of_bar, as_of_close=as_of_close, market_time=market
    )
    errors.extend(time_errors)
    cutoff = min(as_of_close, market)
    strokes: list[dict[str, Any]] = [dict(item) for item in strokes_raw if isinstance(item, Mapping)]
    stroke_positions: dict[int, int] = {}
    for position, stroke in enumerate(strokes):
        idx = _int(stroke.get("idx"))
        if idx is None or idx in stroke_positions:
            errors.append("terminal_stroke_idx_invalid")
            continue
        stroke_positions[idx] = position
    metric_strokes: list[dict[str, Any]] = []
    metric_ids_to_native: dict[int, int] = {}
    for metric_idx, stroke in enumerate(strokes, 1):
        native_idx = _int(stroke.get("idx"))
        if native_idx is None:
            continue
        metric_stroke = dict(stroke)
        metric_stroke["idx"] = metric_idx
        metric_strokes.append(metric_stroke)
        metric_ids_to_native[metric_idx] = native_idx
    if macd_rows is None:
        macd_rows = compute_macd_rows(closed_klines, fast=24, slow=52, signal=18)
    else:
        # A supplied slice keeps the full-prefix EMA history. Bind every row
        # to this exact closed slice; malformed/future evidence cannot trigger.
        if len(macd_rows) != len(closed_klines) or any(
            _time(m.get("time_key") or m.get("time")) != _time(k.get("time_key") or k.get("time"))
            or any(not math.isfinite(float(m.get(key, math.nan))) for key in ("macd", "dif", "dea"))
            for m, k in zip(macd_rows, closed_klines)
        ):
            errors.append("supplied_macd_prefix_mismatch")
            macd_rows = []
    calculated_metrics = build_segment_macd_metrics_by_idx(
        segments=metric_strokes, klines=closed_klines, macd_rows=macd_rows
    )
    metrics = {
        metric_ids_to_native[metric_idx]: metric
        for metric_idx, metric in calculated_metrics.items()
        if metric_idx in metric_ids_to_native
    }
    closed_kline_times = [row["time_key"] for row in closed_klines]
    observations: list[dict[str, Any]] = []
    quote = _float(current_price)
    segments = [dict(item) for item in segments_raw if isinstance(item, Mapping)]
    if len(segments) != len(segments_raw):
        errors.append("terminal_segment_item_invalid")

    for segment in segments:
        source, source_missing = _validate_segment_sources(segment, strokes, stroke_positions)
        observation = _empty_observation(segment, source_missing)
        missing = list(source_missing)
        if time_errors:
            missing.extend(time_errors)
        if len(source) < 3:
            missing.append("terminal_three_strokes_missing")
            observation["missing_evidence"] = sorted(set(missing))
            observations.append(observation)
            continue
        previous, response, current = source[-3], source[-2], source[-1]
        direction = _direction(segment)
        current_t2 = _time(current.get("t2"))
        previous_price, current_extreme = _float(previous.get("p2")), _float(current.get("p2"))
        break_level = _float(response.get("p2"))
        if (
            _direction(previous) != direction
            or _direction(current) != direction
            or _direction(response) == direction
        ):
            missing.append("terminal_same_direction_stroke_sequence_missing")
        if current_t2 is None or current_t2 > as_of_bar:
            missing.append("terminal_stroke_time_future_or_invalid")
        if previous_price is None or current_extreme is None or break_level is None:
            missing.append("terminal_stroke_price_invalid")
        source_valid = not source_missing and not any(
            item in missing
            for item in (
                "terminal_same_direction_stroke_sequence_missing",
                "terminal_stroke_time_future_or_invalid",
                "terminal_stroke_price_invalid",
            )
        )
        new_extreme = False
        if source_valid:
            new_extreme = (
                current_extreme < previous_price if direction == "down" else current_extreme > previous_price
            )
            if not new_extreme:
                missing.append("terminal_price_new_extreme_missing")
            ready, metric_missing = _metrics_ready(previous, current, metrics, closed_kline_times)
            missing.extend(metric_missing)
            if ready:
                previous_macd = aggregate_leg_macd_metrics(
                    [previous], direction=direction, macd_metrics_by_segment_idx=metrics
                )
                current_macd = aggregate_leg_macd_metrics(
                    [current], direction=direction, macd_metrics_by_segment_idx=metrics
                )
                comparison = compare_leg_macd_divergence(
                    previous_macd=previous_macd, current_macd=current_macd, direction=direction
                )
                weakening = bool(new_extreme and comparison.get("strict_macd_divergence"))
                observation["weakening_candidate"] = weakening
                observation["macd"] = {
                    **comparison,
                    **leg_macd_value_evidence(previous_macd=previous_macd, current_macd=current_macd),
                }
                if not comparison.get("strict_macd_divergence"):
                    missing.append("terminal_macd_weakening_missing")
            else:
                weakening = None
        else:
            weakening = None

        if current_t2 is not None and current_extreme is not None:
            observation["candidate_extreme"] = {
                "time": str(current.get("t2") or ""),
                "price": current_extreme,
                "stroke_idx": _int(current.get("idx")) or 0,
            }
            observation["local_invalidation"] = {
                "price": current_extreme,
                "comparison": "lt" if direction == "down" else "gt",
            }
        observation.update(
            {
                "source_stroke_indices": [_int(item.get("idx")) or 0 for item in source],
                "previous_stroke_idx": _int(previous.get("idx")) or 0,
                "response_stroke_idx": _int(response.get("idx")) or 0,
                "current_stroke_idx": _int(current.get("idx")) or 0,
                "current_stroke_complete": bool(current.get("is_sure")),
                "current_stroke_virtual": bool(current.get("is_virtual")),
                "break_level": break_level,
                "compared_strokes": [
                    {
                        "idx": _int(item.get("idx")) if _int(item.get("idx")) is not None else 0,
                        "t1": str(item.get("t1") or ""),
                        "t2": str(item.get("t2") or ""),
                        "p1": _float(item.get("p1")),
                        "p2": _float(item.get("p2")),
                        "direction": _direction(item),
                        "is_sure": bool(item.get("is_sure")),
                        "is_virtual": bool(item.get("is_virtual")),
                    }
                    for item in (previous, response, current)
                ],
            }
        )

        local_triggered = False
        local_time: datetime | None = None
        trigger_price: float | None = None
        closed_extreme_invalidated = False
        closed_extreme_invalidated_at: datetime | None = None
        if new_extreme and source_valid and current_t2 is not None and current_extreme is not None and break_level is not None:
            (
                local_triggered,
                local_time,
                trigger_price,
                closed_extreme_invalidated,
                closed_extreme_invalidated_at,
                fractal,
                local_missing,
            ) = _local_reversal(
                direction=direction,
                candidate_time=current_t2,
                candidate_price=current_extreme,
                break_level=break_level,
                fractals=[dict(item) for item in fractals_raw if isinstance(item, Mapping)],
                klines=closed_klines,
                close_times=close_times,
                cutoff=cutoff,
            )
            missing.extend(local_missing)
            if fractal is not None:
                observation["local_fractal"] = dict(fractal)

        termination = segment.get("termination") if isinstance(segment.get("termination"), Mapping) else {}
        formal_ended, native_time, native_missing = _native_end(segment, termination, cutoff)
        observation["formal_ended"] = formal_ended
        observation["native_end_diagnostics"] = list(native_missing) if formal_ended else []
        if formal_ended and native_time is None and local_time is None:
            missing.extend(native_missing)
        available_times = [value for value in (local_time, native_time) if value is not None]
        evidence_time = min(available_times) if available_times else None
        timing_ready = bool(
            weakening is True
            and evidence_time is not None
            and not errors
            and not closed_extreme_invalidated
        )
        quote_invalidated = False
        if quote is not None and current_extreme is not None:
            quote_invalidated = quote < current_extreme if direction == "down" else quote > current_extreme
            if quote_invalidated:
                timing_ready = False
                missing.append("live_quote_broke_candidate_extreme")
        invalidation_time = closed_extreme_invalidated_at
        if invalidation_time is None and quote_invalidated:
            invalidation_time = market
        if observation.get("local_invalidation") is not None:
            observation["local_invalidation"].update(
                {
                    "triggered": bool(closed_extreme_invalidated or quote_invalidated),
                    "triggered_at": (
                        invalidation_time.strftime("%Y-%m-%d %H:%M:%S") if invalidation_time else None
                    ),
                }
            )
        observation.update(
            {
                "local_reversal_triggered": bool(local_triggered),
                "timing_ready": timing_ready,
                "quote_invalidated": quote_invalidated,
                "closed_extreme_invalidated": closed_extreme_invalidated,
                "trigger_evidence_at": evidence_time.strftime("%Y-%m-%d %H:%M:%S") if evidence_time else None,
                "trigger_price": trigger_price if local_time is not None and evidence_time == local_time else None,
                "local_reversal_at": local_time.strftime("%Y-%m-%d %H:%M:%S") if local_time else None,
                "local_reversal_price": trigger_price if local_time else None,
            }
        )
        if quote_invalidated or closed_extreme_invalidated:
            phase = "invalidated"
        elif timing_ready:
            phase = "triggered"
        elif weakening is True:
            phase = "prewatch"
        elif weakening is False:
            phase = "observed"
        else:
            phase = "unknown"
        observation["phase"] = phase
        observation["missing_evidence"] = sorted(set(missing))
        observations.append(observation)

    observations.sort(key=lambda item: (str(item["segment"].get("t1") or ""), item["identity"]))
    by_identity = {item["identity"]: item for item in observations}
    if len(by_identity) != len(observations):
        errors.append("terminal_identity_duplicate")
        for observation in observations:
            observation["timing_ready"] = False
            observation["phase"] = "unknown"
            observation["missing_evidence"] = sorted(
                set(observation["missing_evidence"] + ["terminal_identity_duplicate"])
            )
    return {"by_identity": by_identity, "observations": observations, "errors": sorted(set(errors))}


__all__ = ["TERMINAL_SCHEMA_VERSION", "analyze_l0_terminals", "l0_terminal_identity"]
