"""Bounded recovery of Rust-native terminal evidence for MT5 observers.

This module never rebuilds L0.  It only accepts an evidence object whose
closed-prefix clock and persisted source identity can be proven against the
current market input.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence


_TIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y.%m.%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y.%m.%d %H:%M",
)
_PERIOD_MINUTES = {
    "1M": 1,
    "5M": 5,
    "15M": 15,
    "30M": 30,
    "60M": 60,
    "1H": 60,
    "4H": 240,
    "1D": 1440,
}


def _canonical_sha256(payload: Mapping[str, Any]) -> str:
    raw = json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _parse_time(value: Any) -> datetime:
    text = str(value or "").strip().replace("T", " ").replace("Z", "")
    for fmt in _TIME_FORMATS:
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    raise ValueError(f"invalid kline time: {value!r}")


def _period_minutes(base_level: str) -> int:
    level = str(base_level or "").strip().upper()
    if level.startswith("KL_TYPE_K_"):
        level = level.removeprefix("KL_TYPE_K_")
    minutes = _PERIOD_MINUTES.get(level)
    if minutes is None:
        raise ValueError(f"unsupported base level: {base_level!r}")
    return minutes


def _row_time(row: Mapping[str, Any]) -> datetime:
    return _parse_time(row.get("time") or row.get("time_key") or row.get("datetime") or row.get("timestamp"))


def _clock_matches(source: Mapping[str, Any], klines: Sequence[Mapping[str, Any]], base_level: str) -> bool:
    if not klines or not isinstance(klines[-1], Mapping):
        return False
    try:
        opened = _row_time(klines[-1])
        closed = opened + timedelta(minutes=_period_minutes(base_level))
        return (
            _parse_time(source.get("as_of_bar_time")) == opened
            and _parse_time(source.get("as_of_close_time")) == closed
        )
    except (TypeError, ValueError):
        return False


def _integer(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("boolean is not an index")
    return int(value)


def _fractal_bar_bounds(fractal: Mapping[str, Any]) -> tuple[int, int] | None:
    values: list[int] = []
    for key in ("formed_at_bar_idx", "raw_begin_bar_idx", "raw_end_bar_idx"):
        if fractal.get(key) is not None:
            values.append(_integer(fractal[key]))
    for role in ("left", "middle", "right"):
        member = fractal.get(role)
        if not isinstance(member, Mapping):
            continue
        for key in ("raw_begin_bar_idx", "raw_end_bar_idx", "bar_idx"):
            if member.get(key) is not None:
                values.append(_integer(member[key]))
    return (min(values), max(values)) if values else None


def compact_native_source(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Keep the last two native segments and their complete source evidence.

    Native indices and original bar coordinates are copied verbatim.  No
    renumbering or inferred geometry is allowed.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("native terminal source must be a mapping")
    segments = payload.get("segments")
    strokes = payload.get("strokes")
    fractals = payload.get("fractals")
    if not isinstance(segments, list) or not isinstance(strokes, list) or not isinstance(fractals, list):
        raise ValueError("native terminal source lists are missing")
    if not segments:
        raise ValueError("native terminal source contains no segments")

    segment_indices = [_integer(row.get("idx")) for row in segments if isinstance(row, Mapping)]
    if len(segment_indices) != len(segments) or len(set(segment_indices)) != len(segment_indices):
        raise ValueError("native segment indices are invalid")
    if any(right <= left for left, right in zip(segment_indices, segment_indices[1:])):
        raise ValueError("native segment indices are not strictly increasing")
    selected_segments = segments[-2:]

    required_strokes: list[int] = []
    for segment in selected_segments:
        members = segment.get("constituent_stroke_indices")
        if not isinstance(members, list) or not members:
            raise ValueError("native segment has no constituent strokes")
        required_strokes.extend(_integer(value) for value in members)
    if len(set(required_strokes)) != len(required_strokes):
        raise ValueError("native segment constituent strokes overlap")

    stroke_by_idx: dict[int, Mapping[str, Any]] = {}
    for stroke in strokes:
        if not isinstance(stroke, Mapping):
            raise ValueError("native stroke is not a mapping")
        idx = _integer(stroke.get("idx"))
        if idx in stroke_by_idx:
            raise ValueError("duplicate native stroke index")
        stroke_by_idx[idx] = stroke
    if any(idx not in stroke_by_idx for idx in required_strokes):
        raise ValueError("native segment constituent stroke is missing")
    selected_strokes = [stroke_by_idx[idx] for idx in required_strokes]

    bar_values: list[int] = []
    for row in [*selected_segments, *selected_strokes]:
        for key in ("begin_bar_idx", "end_bar_idx"):
            if row.get(key) is not None:
                bar_values.append(_integer(row[key]))
    if not bar_values:
        raise ValueError("native source has no original bar coordinates")
    first_bar = min(bar_values)

    selected_fractals: list[Mapping[str, Any]] = []
    prior_fractal_idx: int | None = None
    for fractal in fractals:
        if not isinstance(fractal, Mapping):
            raise ValueError("native fractal is not a mapping")
        bounds = _fractal_bar_bounds(fractal)
        if bounds is None:
            continue
        if bounds[1] >= first_bar:
            selected_fractals.append(fractal)
        else:
            prior_fractal_idx = len(selected_fractals)
    # A start endpoint can be represented by a fractal formed just before the
    # first retained raw bar.  Preserve that one predecessor as bounded context.
    if prior_fractal_idx is not None:
        preceding = next(
            (
                fractal
                for fractal in reversed(fractals)
                if isinstance(fractal, Mapping)
                and (_fractal_bar_bounds(fractal) or (first_bar, first_bar))[1] < first_bar
            ),
            None,
        )
        if preceding is not None:
            selected_fractals.insert(0, preceding)

    result = {
        "schema_version": deepcopy(payload.get("schema_version")),
        "as_of_bar_time": deepcopy(payload.get("as_of_bar_time")),
        "as_of_close_time": deepcopy(payload.get("as_of_close_time")),
        "segments": deepcopy(selected_segments),
        "strokes": deepcopy(selected_strokes),
        "fractals": deepcopy(selected_fractals),
    }
    # Force canonical serialization here so callers never persist an unstable
    # object containing NaN, non-JSON values, or mutated shared references.
    _canonical_sha256(result)
    return result


def cached_native_evidence(source: Mapping[str, Any], market_input_revision: str) -> dict[str, Any]:
    compact = compact_native_source(source)
    return {
        "schema_version": "mt5_cached_native_evidence_v1",
        "market_input_revision": str(market_input_revision or ""),
        "source_sha256": _canonical_sha256(compact),
        "terminal_source": compact,
    }


def _load_json_mapping(path: Path) -> dict[str, Any] | None:
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _numeric_equal(left: Any, right: Any) -> bool:
    try:
        a, b = float(left), float(right)
    except (TypeError, ValueError):
        return False
    return math.isfinite(a) and math.isfinite(b) and a == b


def _legacy_csv_matches_current_tail(path: Path, klines: Sequence[Mapping[str, Any]]) -> bool:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            required = {"time", "open", "high", "low", "close", "volume"}
            if not required.issubset(set(reader.fieldnames or [])):
                return False
            rows = list(reader)
    except (OSError, UnicodeError, csv.Error):
        return False
    if not rows or len(rows) > len(klines):
        return False

    previous: datetime | None = None
    for row in rows:
        try:
            current = _parse_time(row.get("time"))
        except ValueError:
            return False
        if previous is not None and current <= previous:
            return False
        previous = current

    current_tail = klines[-len(rows):]
    for legacy, current in zip(rows, current_tail):
        if not isinstance(current, Mapping):
            return False
        try:
            if _parse_time(legacy.get("time")) != _row_time(current):
                return False
        except ValueError:
            return False
        if any(not _numeric_equal(legacy.get(key), current.get(key)) for key in ("open", "high", "low", "close", "volume")):
            return False
    return True


def resolve_native_evidence(
    *,
    terminal_source: Mapping[str, Any] | None,
    klines: Sequence[Mapping[str, Any]],
    base_level: str,
    symbol_dir: Path,
    stub: str,
    market_input_revision: str,
) -> dict[str, Any] | None:
    """Resolve current native evidence without recomputing or mixing sources."""
    if terminal_source is not None:
        if not isinstance(terminal_source, Mapping) or not _clock_matches(terminal_source, klines, base_level):
            return None
        try:
            return compact_native_source(terminal_source)
        except (TypeError, ValueError):
            return None

    symbol_dir = Path(symbol_dir)
    state = _load_json_mapping(symbol_dir / f"{stub}_bsp_online_state.json")
    if state is None:
        return None
    if "cached_native_evidence" in state:
        cached = state.get("cached_native_evidence")
        if not isinstance(cached, Mapping):
            return None
        if str(cached.get("market_input_revision") or "") != str(market_input_revision or ""):
            return None
        source = cached.get("terminal_source")
        if not isinstance(source, Mapping) or not _clock_matches(source, klines, base_level):
            return None
        try:
            compact = compact_native_source(source)
        except (TypeError, ValueError):
            return None
        if str(cached.get("source_sha256") or "") != _canonical_sha256(compact):
            return None
        return compact

    # One-time legacy migration.  The old Rust output is accepted only when
    # its exact input CSV is a value-identical suffix of the current prefix.
    csv_path = symbol_dir / f"{stub}_klines.csv"
    if not _legacy_csv_matches_current_tail(csv_path, klines):
        return None
    rust_output = _load_json_mapping(symbol_dir / f"_{stub}_klines_l0.json")
    if rust_output is None:
        return None
    source = rust_output.get("terminal_source")
    if not isinstance(source, Mapping) or not _clock_matches(source, klines, base_level):
        return None
    try:
        return compact_native_source(source)
    except (TypeError, ValueError):
        return None


__all__ = [
    "cached_native_evidence",
    "compact_native_source",
    "resolve_native_evidence",
]
