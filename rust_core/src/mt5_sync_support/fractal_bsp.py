"""MT5 adapter for the shared V40 six-class structure/fractal proof.

This module owns only MT5 coordinates, causal first-observation state, and a
flat display contract.  Structure recognition remains in
``a_share_scanner.fractal_bsp`` so the two products cannot drift into separate
definitions of the same buy/sell point.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping as MappingABC, Sequence as SequenceABC
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from a_share_scanner import fractal_bsp as shared_fractal_bsp
from a_share_scanner import internal_trend_proof
from a_share_scanner import fractal_history
from a_share_scanner import fractal_anchor_replay
from a_share_scanner.fractal_bsp import (
    derive_fractal_bsp_events,
    fractal_signal_verified,
)
from chan_bsp import macd, outer_intervals
from chan_recursive_engine.pipeline import l0_third_bsp, l0_whole_priority
from chan_recursive_engine.production_api import canonical_revision
from chan_recursive_engine.signals import macd_divergence

from .closed_bars import parse_kline_open_time, period_delta


STATE_SCHEMA = "mt5_fractal_bsp_state_v1"
DISPLAY_SCHEMA = "mt5_fractal_bsp_v1"


def _canonical_hash(payload: Any) -> str:
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def fractal_signal_revision() -> str:
    """Hash this adapter and the shared rule sources that decide its signals."""
    digest = hashlib.sha256()
    for source in (
        __file__,
        shared_fractal_bsp.__file__,
        internal_trend_proof.__file__,
        fractal_history.__file__,
        fractal_anchor_replay.__file__,
        macd.__file__,
        outer_intervals.__file__,
        l0_third_bsp.__file__,
        l0_whole_priority.__file__,
        macd_divergence.__file__,
    ):
        digest.update(Path(source).read_bytes())
    return "sha256:" + digest.hexdigest()


def _time_text(value: Any) -> str:
    return parse_kline_open_time(value).strftime("%Y-%m-%d %H:%M:%S")


def _open_time(row: Mapping[str, Any]) -> datetime:
    return parse_kline_open_time(
        row.get("time") or row.get("datetime") or row.get("timestamp")
    )


class _ClosedRowView(MappingABC[str, Any]):
    __slots__ = ("_raw", "_time", "_closed_at")

    def __init__(self, raw: Mapping[str, Any], opened: datetime, closed: datetime) -> None:
        self._raw = raw
        self._time = opened.strftime("%Y-%m-%d %H:%M:%S")
        self._closed_at = closed.strftime("%Y-%m-%d %H:%M:%S")

    def __getitem__(self, key: str) -> Any:
        if key == "time":
            return self._time
        if key == "closed_at":
            return self._closed_at
        return self._raw[key]

    def __iter__(self) -> Iterator[str]:
        yield "time"
        yield "closed_at"
        for key in self._raw:
            if key not in {"time", "closed_at"}:
                yield key

    def __len__(self) -> int:
        return len(self._raw) + int("time" not in self._raw) + int(
            "closed_at" not in self._raw
        )


class _ClosedKlineView(SequenceABC[Mapping[str, Any]]):
    """Read-only close-clock overlay without copying the complete OHLC prefix."""

    __slots__ = ("_rows", "_delta", "_base_level")

    def __init__(self, rows: Sequence[Mapping[str, Any]], *, base_level: str) -> None:
        self._rows = rows
        self._delta = period_delta(base_level)
        self._base_level = str(base_level).strip().upper()
        previous: datetime | None = None
        for raw in rows:
            if not isinstance(raw, Mapping):
                raise ValueError("mt5_fractal_kline_not_mapping")
            opened = _open_time(raw)
            if previous is not None and opened <= previous:
                raise ValueError("mt5_fractal_klines_not_strictly_increasing")
            previous = opened

    def __len__(self) -> int:
        return len(self._rows)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[position] for position in range(*index.indices(len(self)))]
        position = int(index)
        if position < 0:
            position += len(self)
        if position < 0 or position >= len(self):
            raise IndexError(index)
        raw = self._rows[position]
        opened = _open_time(raw)
        return _ClosedRowView(raw, opened, opened + self._delta)


def _closed_kline_view(
    klines: Sequence[Mapping[str, Any]], *, base_level: str
) -> _ClosedKlineView:
    normalized_level = str(base_level).strip().upper()
    if isinstance(klines, _ClosedKlineView) and klines._base_level == normalized_level:
        return klines
    return _ClosedKlineView(klines, base_level=base_level)


def _native_anchor_rows(source: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    result: list[tuple[str, Mapping[str, Any]]] = []
    for lane in ("segments", "strokes"):
        rows = source.get(lane)
        if not isinstance(rows, list):
            raise ValueError(f"native_{lane}_missing")
        for row in rows:
            if not isinstance(row, Mapping):
                raise ValueError(f"native_{lane}_row_not_mapping")
            result.append((lane, row))
    return result


def _bar_index(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("native_bar_index_boolean")
    result = int(value)
    if result < 0:
        raise ValueError("native_bar_index_negative")
    return result


def _shift_bar_coordinates(value: Any, offset: int) -> Any:
    if isinstance(value, Mapping):
        shifted: dict[str, Any] = {}
        for key, member in value.items():
            if member is not None and (key == "bar_idx" or key.endswith("_bar_idx")):
                shifted[key] = _bar_index(member) + offset
            else:
                shifted[key] = _shift_bar_coordinates(member, offset)
        return shifted
    if isinstance(value, list):
        return [_shift_bar_coordinates(member, offset) for member in value]
    return deepcopy(value)


def align_terminal_source_to_klines(
    *,
    terminal_source: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]],
    base_level: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Rebase one native tail window onto the complete MT5 K-line window.

    Native segment/stroke identities and confirmation flags are untouched.
    Every available ``t1/begin_bar_idx`` and ``t2/end_bar_idx`` pair must
    independently prove the same offset; a single contradictory anchor fails
    closed rather than silently mixing local and global coordinates.
    """
    if not isinstance(terminal_source, Mapping) or not klines:
        raise ValueError("native_source_or_klines_missing")
    view = _closed_kline_view(klines, base_level=base_level)
    time_to_positions: dict[datetime, list[int]] = {}
    for index, row in enumerate(view):
        time_to_positions.setdefault(_open_time(row), []).append(index)

    offsets: list[int] = []
    object_keys: set[tuple[str, int]] = set()
    anchors: list[dict[str, Any]] = []
    for lane, row in _native_anchor_rows(terminal_source):
        try:
            native_id = int(row["idx"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("native_identity_invalid") from exc
        for time_key, index_key in (("t1", "begin_bar_idx"), ("t2", "end_bar_idx")):
            if row.get(time_key) is None or row.get(index_key) is None:
                continue
            stamp = parse_kline_open_time(row[time_key])
            positions = time_to_positions.get(stamp) or []
            if len(positions) != 1:
                raise ValueError("native_anchor_time_not_unique")
            local_index = _bar_index(row[index_key])
            offset = positions[0] - local_index
            offsets.append(offset)
            object_keys.add((lane, native_id))
            anchors.append({
                "lane": lane,
                "native_idx": native_id,
                "time_field": time_key,
                "bar_field": index_key,
                "global_bar_index": positions[0],
                "local_bar_index": local_index,
                "offset": offset,
            })
    if len(offsets) < 4 or len(object_keys) < 2:
        raise ValueError("native_bar_offset_evidence_insufficient")
    if len(set(offsets)) != 1:
        raise ValueError("native_bar_offset_conflict")
    offset = offsets[0]
    if offset < 0:
        raise ValueError("native_bar_offset_negative")

    aligned = _shift_bar_coordinates(terminal_source, offset)
    last_open = _open_time(view[-1])
    if parse_kline_open_time(aligned.get("as_of_bar_time")) != last_open:
        raise ValueError("native_source_snapshot_open_mismatch")
    if aligned.get("as_of_close_time") is not None:
        expected_close = parse_kline_open_time(view[-1]["closed_at"])
        if parse_kline_open_time(aligned["as_of_close_time"]) != expected_close:
            raise ValueError("native_source_snapshot_close_mismatch")

    for _lane, row in _native_anchor_rows(aligned):
        for time_key, index_key in (("t1", "begin_bar_idx"), ("t2", "end_bar_idx")):
            if row.get(time_key) is None or row.get(index_key) is None:
                continue
            index = _bar_index(row[index_key])
            if index >= len(view) or parse_kline_open_time(row[time_key]) != _open_time(view[index]):
                raise ValueError("native_aligned_anchor_mismatch")

    proof = {
        "schema_version": "mt5_native_bar_coordinate_proof_v1",
        "offset": offset,
        "anchor_count": len(anchors),
        "anchor_object_count": len(object_keys),
        "anchors": anchors,
    }
    proof["revision"] = canonical_revision(proof)
    return aligned, proof


def _root_segments(l0_segments: Sequence[Mapping[str, Any]], row_count: int) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for position, raw in enumerate(l0_segments, 1):
        if not isinstance(raw, Mapping) or int(raw.get("idx", -1)) != position:
            raise ValueError("mt5_root_l0_identity_not_one_based_contiguous")
        item = deepcopy(dict(raw))
        start, end = _bar_index(item.get("begin_idx")), _bar_index(item.get("end_idx"))
        if not 0 <= start < end < row_count:
            raise ValueError("mt5_root_l0_bar_range_invalid")
        output.append(item)
    if not output:
        raise ValueError("mt5_root_l0_missing")
    return output


def _row_digest(rows: Sequence[Mapping[str, Any]], count: int | None = None) -> str:
    limit = len(rows) if count is None else int(count)
    if not 0 <= limit <= len(rows):
        raise ValueError("mt5_fractal_digest_count_invalid")
    digest = hashlib.sha256()
    digest.update(b"mt5-fractal-prefix-v1\x00")
    digest.update(limit.to_bytes(8, "big", signed=False))
    for index in range(limit):
        row = rows[index]
        encoded = json.dumps(
            {
                key: row.get(key)
                for key in (
                    "time", "closed_at", "open", "high", "low", "close", "volume"
                )
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
            default=str,
        ).encode("utf-8")
        digest.update(len(encoded).to_bytes(8, "big", signed=False))
        digest.update(encoded)
    return "sha256:" + digest.hexdigest()


def _generation_revision(bundle: Mapping[str, Any]) -> str:
    generation = bundle.get("mt5_generation") or {}
    if isinstance(generation, Mapping):
        return str(generation.get("revision") or "")
    return ""


def _price_breach_time(
    record: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]
) -> str | None:
    try:
        endpoint = parse_kline_open_time(record.get("event_time"))
        boundary = float((record.get("invalidation") or {}).get("price", record.get("event_price")))
        side = str(record.get("side"))
    except (TypeError, ValueError):
        return str(rows[-1]["closed_at"]) if rows else None
    for row in rows:
        opened = _open_time(row)
        if opened <= endpoint:
            continue
        try:
            breached = (
                float(row["low"]) < boundary
                if side == "buy"
                else float(row["high"]) > boundary
            )
        except (KeyError, TypeError, ValueError):
            return str(row.get("closed_at") or row.get("time") or "")
        if breached:
            return str(row["closed_at"])
    return None


def _same_fixed_signal(record: Mapping[str, Any], event: Mapping[str, Any]) -> bool:
    return (
        record.get("event_id") == event.get("event_id")
        and record.get("bsp_code") == event.get("bsp_code")
        and record.get("event_time") == event.get("event_time")
        and record.get("event_price") == event.get("event_price")
    )


def _display_marker(event: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "event_id": event.get("event_id"),
        "bsp_code": event.get("bsp_code"),
        "side": event.get("side"),
        "signal_time": event.get("signal_time"),
        "signal_price": event.get("signal_price"),
        "event_time": event.get("event_time"),
        "event_price": event.get("event_price"),
        "fractal_confirmation_time": event.get("fractal_confirmation_time"),
        "state": event.get("state"),
        "formal_bsp": True,
        "formal_completion": False,
        "execution_allowed": False,
        "execution_claimed": False,
        "replay_only": event.get("replay_only") is True,
    }


def build_mt5_fractal_signals(
    *,
    bundle: Mapping[str, Any],
    terminal_source: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]],
    l0_segments: Sequence[Mapping[str, Any]],
    symbol: str,
    base_level: str,
    previous_state: Mapping[str, Any] | None = None,
    observed_at: str | None = None,
    expire_minutes: int = 30,
    replay: bool = False,
) -> dict[str, Any]:
    """Return actual MT5 1B/1S/2B/2S/3B/3S signals and next state."""
    rows = _closed_kline_view(klines, base_level=base_level)
    if not rows:
        raise ValueError("mt5_fractal_closed_klines_missing")
    aligned_source, coordinate_proof = align_terminal_source_to_klines(
        terminal_source=terminal_source,
        klines=rows,
        base_level=base_level,
    )
    roots = _root_segments(l0_segments, len(rows))
    rust_payload = {"segments": roots, "terminal_source": aligned_source}
    prior = dict(previous_state or {})
    scope = {
        "symbol": str(symbol).strip().upper(),
        "base_level": str(base_level).strip().upper(),
    }
    expiry = max(1, int(expire_minutes or 30))
    source_rule_revision = fractal_signal_revision()
    manifest = bundle.get("manifest") or {}
    algorithm_revision = (
        str(manifest.get("algorithm_revision") or "")
        if isinstance(manifest, Mapping)
        else ""
    )
    strategy_revision = canonical_revision({
        "source_rule_revision": source_rule_revision,
        "algorithm_revision": algorithm_revision,
        "scope": scope,
        "expire_minutes": expiry,
    })
    previous_count = prior.get("source_row_count")
    same_prefix = bool(
        prior.get("schema_version") == STATE_SCHEMA
        and prior.get("strategy_revision") == strategy_revision
        and prior.get("replay") is bool(replay)
        and isinstance(previous_count, int)
        and 0 <= previous_count <= len(rows)
        and prior.get("source_prefix_digest") == _row_digest(rows, previous_count)
    )
    previous_records = dict(prior.get("records") or {}) if same_prefix else {}
    anchor_recovery = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol=scope["symbol"], base_level=scope["base_level"],
        previous_history=prior.get("first_class_history"),
        previous_replay=prior.get("first_class_history_replay"),
        prefix_verified=same_prefix,
    )
    produced = derive_fractal_bsp_events(
        bundle=bundle, rust_payload=rust_payload, klines=rows,
        symbol=scope["symbol"], base_level=scope["base_level"],
        first_class_anchors=fractal_history.verified_first_class_anchors(
            anchor_recovery["history"], rows=rows, prefix_verified=True),
    )
    raw_events = [deepcopy(dict(event))
                  for event in produced.get("events") or []
                  if isinstance(event, Mapping) and fractal_signal_verified(event)]
    epoch = int(prior.get("epoch") or 0) if same_prefix else int(prior.get("epoch") or 0) + 1
    now = str(observed_at or datetime.now(timezone.utc).isoformat())
    cutoff = str(rows[-1]["closed_at"])
    current = {str(event["event_id"]): event for event in raw_events if event.get("event_id")}
    records: dict[str, dict[str, Any]] = {}
    actual_events: list[dict[str, Any]] = []

    for event_id, event in current.items():
        old = dict(previous_records.get(event_id) or {})
        if old and old.get("state") != "ACTIVE":
            records[event_id] = old
            continue
        retained = bool(old and _same_fixed_signal(old, event))
        first_time = str(old.get("first_signal_time") or cutoff) if retained else cutoff
        first_price = old.get("first_signal_price", rows[-1].get("close")) if retained else rows[-1].get("close")
        first_observed = str(old.get("first_observed_at") or now) if retained else now
        current_fractal_time = event.get("fractal_confirmation_time")
        current_fractal_evidence = deepcopy(
            (event.get("signal_evidence") or {}).get("fractal") or {}
        )
        first_fractal_time = (
            old.get("first_fractal_confirmation_time", current_fractal_time)
            if retained
            else current_fractal_time
        )
        first_fractal_evidence = deepcopy(
            old.get("first_trigger_fractal_evidence", current_fractal_evidence)
            if retained
            else current_fractal_evidence
        )
        record = {
            "event_id": event_id,
            "state": "ACTIVE",
            "bsp_code": event.get("bsp_code"),
            "side": event.get("side"),
            "event_time": event.get("event_time"),
            "event_price": event.get("event_price"),
            "invalidation": deepcopy(dict(event.get("invalidation") or {})),
            "first_signal_time": first_time,
            "first_signal_price": first_price,
            "first_observed_at": first_observed,
            "first_fractal_confirmation_time": first_fractal_time,
            "first_trigger_fractal_evidence": first_fractal_evidence,
            "first_source_generation_revision": (
                old.get("first_source_generation_revision")
                if retained
                else _generation_revision(bundle)
            ),
            "first_proof_revision": (
                old.get("first_proof_revision")
                if retained
                else (event.get("signal_evidence") or {}).get("evidence_revision")
            ),
            "current_proof_revision": (event.get("signal_evidence") or {}).get(
                "evidence_revision"
            ),
            "last_signal_time": cutoff,
            "last_observed_at": now,
        }
        breach = _price_breach_time(record, rows)
        age_minutes = max(
            0.0,
            (
                parse_kline_open_time(cutoff) - parse_kline_open_time(first_time)
            ).total_seconds()
            / 60.0,
        )
        if breach:
            record.update(state="INVALIDATED", ended_at_market_time=breach, ended_at=now)
            records[event_id] = record
            continue
        if age_minutes > expiry:
            record.update(state="EXPIRED", ended_at_market_time=cutoff, ended_at=now)
            records[event_id] = record
            continue
        records[event_id] = record
        actual = deepcopy(event)
        actual.update(
            schema_version=DISPLAY_SCHEMA,
            state="REPLAY_ONLY" if replay else "TRIGGERED",
            analysis_state="REPLAY_ONLY" if replay else "TRIGGERED",
            signal_confirmed=True,
            signal_time=first_time,
            signal_price=first_price,
            signal_price_basis=(
                f"first_processed_closed_{str(base_level).strip().upper()}_bar_close_not_fill"
            ),
            first_observed_at=first_observed,
            observed_at=now,
            fractal_confirmation_time=first_fractal_time,
            current_fractal_confirmation_time=current_fractal_time,
            first_trigger_fractal_evidence=first_fractal_evidence,
            replay_only=bool(replay),
            formal_bsp=True,
            formal_completion=False,
            movement_complete_required=False,
            execution_allowed=False,
            execution_claimed=False,
            execution_authorization={
                "ea_export_allowed": False,
                "automatic_trading_allowed": False,
                "reason": "analysis_marker_only",
            },
            recommendation_status="replay_only" if replay else "actual",
            current_proof_revision=record["current_proof_revision"],
            source_generation_revision=_generation_revision(bundle),
            freshness={
                "fresh": True,
                "age_minutes": round(age_minutes, 6),
                "expire_minutes": expiry,
                "latest_market_time": cutoff,
            },
        )
        actual["event_revision"] = canonical_revision({
            "event_id": event_id,
            "signal_time": first_time,
            "signal_price": first_price,
            "proof_revision": record["current_proof_revision"],
            "source_generation_revision": _generation_revision(bundle),
            "replay_only": bool(replay),
        })
        actual_events.append(actual)

    for event_id, old_raw in previous_records.items():
        if event_id in records:
            continue
        old = dict(old_raw or {})
        if old.get("state") != "ACTIVE":
            records[event_id] = old
            continue
        breach = _price_breach_time(old, rows)
        old.update(
            state="INVALIDATED" if breach else "WITHDRAWN",
            ended_at_market_time=breach or cutoff,
            ended_at=now,
        )
        records[event_id] = old

    state = {
        "schema_version": STATE_SCHEMA,
        "epoch": epoch,
        "previous_prefix_verified": same_prefix,
        "epoch_reset_reason": (
            None
            if same_prefix
            else "initial_state"
            if not previous_state
            else "strategy_or_source_prefix_changed"
        ),
        "strategy_revision": strategy_revision,
        "source_rule_revision": source_rule_revision,
        "algorithm_revision": algorithm_revision,
        "scope": scope,
        "expire_minutes": expiry,
        "source_generation_revision": _generation_revision(bundle),
        "source_row_count": len(rows),
        "source_prefix_digest": _row_digest(rows),
        "market_cutoff": cutoff,
        "observed_at": now,
        "replay": bool(replay),
        "records": records,
        "first_class_history": fractal_history.reconcile_first_class_history(
            anchor_recovery["history"], raw_events, rows=rows,
            prefix_verified=True),
        "first_class_history_replay": anchor_recovery["replay"],
    }
    state["revision"] = canonical_revision(state)
    markers = [_display_marker(event) for event in actual_events]
    display = {
        "schema_version": DISPLAY_SCHEMA,
        "status": "ok",
        "symbol": str(symbol).strip().upper(),
        "base_level": str(base_level).strip().upper(),
        "source_generation_revision": _generation_revision(bundle),
        "execution_allowed": False,
        "markers": markers,
    }
    display["revision"] = canonical_revision(display)
    diagnostics = {
        "status": "ok",
        "first_class_anchor_recovery": anchor_recovery["diagnostics"],
        "coordinate_proof": coordinate_proof,
        "shared_producer": deepcopy(dict(produced.get("diagnostics") or {})),
        "raw_event_count": len(raw_events),
        "actual_event_count": len(actual_events),
        "active_record_count": sum(
            1 for record in records.values() if record.get("state") == "ACTIVE"
        ),
        "terminal_record_counts": {
            status: sum(1 for record in records.values() if record.get("state") == status)
            for status in ("WITHDRAWN", "INVALIDATED", "EXPIRED")
        },
    }
    return {
        "events": actual_events,
        "state": state,
        "display": display,
        "diagnostics": diagnostics,
    }


__all__ = [
    "DISPLAY_SCHEMA",
    "STATE_SCHEMA",
    "align_terminal_source_to_klines",
    "build_mt5_fractal_signals",
    "fractal_signal_revision",
]
