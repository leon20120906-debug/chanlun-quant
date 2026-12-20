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


def compact_native_source(
    payload: Mapping[str, Any],
    *,
    max_segments: int = 2,
) -> dict[str, Any]:
    """Keep the last ``max_segments`` native segments and their complete source evidence.

    Default ``max_segments=2`` preserves legacy MT5 observer cache compatibility.
    Native indices and original bar coordinates are copied verbatim.  No
    renumbering or inferred geometry is allowed.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("native terminal source must be a mapping")
    keep_count = _integer(max_segments)
    if keep_count < 1:
        raise ValueError("max_segments must be >= 1")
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
    selected_segments = segments[-keep_count:]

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


def cached_native_evidence(
    source: Mapping[str, Any],
    market_input_revision: str,
    *,
    min_segments: int | None = None,
    earliest_time: str | None = None,
) -> dict[str, Any]:
    compact = (
        compact_native_source(source)
        if min_segments is None and earliest_time is None
        else select_right_edge_native_source(
            source,
            min_segments=min_segments or 2,
            earliest_time=earliest_time,
        )
    )
    return {
        "schema_version": "mt5_cached_native_evidence_v1",
        "market_input_revision": str(market_input_revision or ""),
        "source_sha256": _canonical_sha256(compact),
        "terminal_source": compact,
        "selection": {
            "min_segments": int(min_segments or 2),
            "earliest_time": str(earliest_time or ""),
            "segment_count": len(compact["segments"]),
        },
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


def publication_evidence_revision(signal_revision: str) -> str:
    """Expire clipped display receipts once without resetting live signal journals."""
    return _canonical_sha256({"signals": signal_revision, "native_window": "terminal_l0_span_v1"})


def active_native_start(snapshot: Mapping[str, Any]) -> str:
    steps = (snapshot.get("dimension_3_interval_nesting") or {}).get("steps") or []
    if len(steps) < 3:
        return ""
    evidence = steps[2].get("evidence") or {}
    return str(evidence.get("terminal_l0_start") or "")


def recover_short_window(source, snapshot, *, closed_rows, base_level, loader):
    """A short incremental input or an older verified cache may miss the target.

    Replace the entire observer source from the same proven closed bars. Never
    splice strokes from different Rust runs or change the official L0 chain.
    """
    start = active_native_start(snapshot)
    if not source or not start or not loader or not closed_rows:
        return source
    target = _parse_time(start)
    strokes = source.get("strokes") or []
    if strokes and _parse_time(strokes[0]["t1"]) <= target:
        return source
    if target < _row_time(closed_rows[0]):
        raise ValueError("native_target_before_proven_history")
    result = loader()
    recovered = result.get("terminal_source")
    if (result.get("bar_count") != len(closed_rows) or not isinstance(recovered, Mapping)
            or not _clock_matches(recovered, closed_rows, base_level)
            or not recovered.get("strokes")
            or _parse_time(recovered["strokes"][0]["t1"]) > target):
        raise ValueError("native_target_recovery_unverified")
    return select_right_edge_native_source(recovered, min_segments=16, earliest_time=start)


def resolve_native_evidence(
    *,
    terminal_source: Mapping[str, Any] | None,
    klines: Sequence[Mapping[str, Any]],
    base_level: str,
    symbol_dir: Path,
    stub: str,
    market_input_revision: str,
    min_segments: int | None = None,
    preserve_full_current: bool = False,
) -> dict[str, Any] | None:
    """Resolve current native evidence without recomputing or mixing sources."""
    def current_window(source):
        if preserve_full_current:
            segments = source.get("segments") if isinstance(source, Mapping) else None
            strokes = source.get("strokes") if isinstance(source, Mapping) else None
            fractals = source.get("fractals") if isinstance(source, Mapping) else None
            if (
                not isinstance(segments, list)
                or not segments
                or not isinstance(strokes, list)
                or not isinstance(fractals, list)
            ):
                raise ValueError("native terminal source contains no segments")
            # The current process's Rust result is already bound to the
            # proven closed-prefix clock above. Avoid copying or serializing
            # the complete native history. The caller consumes it read-only
            # and persists only the active terminal-L0 window after that
            # range is known.
            return source
        if min_segments is not None:
            return select_right_edge_native_source(source, min_segments=min_segments)
        return compact_native_source(source)

    if terminal_source is not None:
        if not isinstance(terminal_source, Mapping) or not _clock_matches(terminal_source, klines, base_level):
            return None
        try:
            return current_window(terminal_source)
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
        selection = cached.get("selection")
        if isinstance(selection, Mapping) and int(
            selection.get("segment_count") or 0
        ) != len(source.get("segments") or []):
            return None
        try:
            # The cache already owns the source window chosen for the active
            # structure.  Revalidate that exact bounded window.  Trimming it
            # again to the default minimum can drop strokes needed by the
            # target L0 and would also invalidate its stored source digest.
            segments = source.get("segments")
            if not isinstance(segments, list) or not segments:
                return None
            compact = select_right_edge_native_source(
                source,
                min_segments=len(segments),
            )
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
        return current_window(source)
    except (TypeError, ValueError):
        return None


def select_right_edge_native_source(
    payload: Mapping[str, Any],
    *,
    min_segments: int = 12,
    earliest_time: str | None = None,
) -> dict[str, Any]:
    """Retain a right-edge native L0/stroke/fractal window for 5-layer nesting.

    Unlike the legacy 2-segment ``compact_native_source`` window, this keeps at
    least ``min_segments`` native L0 segments (and expands further back to cover
    ``earliest_time`` when provided) so L1 -> L0 -> stroke -> fractal nesting
    never loses strokes inside an active multi-L0 forming L1 leg.
    """
    segments = payload.get("segments") if isinstance(payload, Mapping) else None
    if not isinstance(segments, list) or not segments:
        raise ValueError("native terminal source contains no segments")
    keep = max(2, _integer(min_segments))
    if earliest_time:
        target_dt = _parse_time(earliest_time)
        first_matching = len(segments) - 1
        for pos, seg in enumerate(segments):
            if not isinstance(seg, Mapping):
                continue
            try:
                seg_t2 = _parse_time(seg.get("t2") or seg.get("t1"))
            except ValueError:
                continue
            if seg_t2 >= target_dt:
                first_matching = pos
                break
        needed = len(segments) - first_matching
        keep = max(keep, needed)
    keep = min(len(segments), keep)
    return compact_native_source(payload, max_segments=keep)


__all__ = [
    "cached_native_evidence",
    "compact_native_source",
    "resolve_native_evidence",
    "select_right_edge_native_source",
]
