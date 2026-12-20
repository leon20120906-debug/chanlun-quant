"""Small, conservative synchronization receipt for exact no-op probes.

The receipt is deliberately independent of the large combined K-line cache and
sidepath state.  It is only a fast-path hint; any probe, binding, or stat
mismatch falls through to the normal causal pipeline.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from chan_bsp.live_generator.common import RULES_REVISION as BSP_RULES_REVISION

from .closed_bars import parse_kline_open_time, period_delta, select_proven_closed_rows

SCHEMA_VERSION = "mt5_sync_receipt_v1"
TAIL_ROWS = 16


def receipt_path(symbol_dir: Path, stub: str) -> Path:
    return Path(symbol_dir) / f"{stub}_sync_receipt.json"


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def closed_tail_fingerprint(
    rows: Sequence[Mapping[str, Any]],
    *,
    base_level: str,
    rows_are_proven_closed: bool = False,
) -> tuple[str, str, int]:
    closed = list(rows) if rows_are_proven_closed else select_proven_closed_rows(rows, base_level=base_level)
    return _fingerprint_closed_rows(closed)


def _fingerprint_closed_rows(closed: Sequence[Mapping[str, Any]]) -> tuple[str, str, int]:
    tail = [dict(row) for row in closed[-TAIL_ROWS:]]
    latest = str(tail[-1].get("time") or "") if tail else ""
    digest = "sha256:" + hashlib.sha256(_canonical(tail).encode("utf-8")).hexdigest()
    return digest, latest, len(tail)


def closed_tail_fingerprint_through(
    rows: Sequence[Mapping[str, Any]],
    *,
    base_level: str,
    through_time: Any,
) -> tuple[str, str, int, bool]:
    """Fingerprint the persisted tail and separately flag newer closed bars."""
    closed = select_proven_closed_rows(rows, base_level=base_level)
    cutoff = _parse_time(through_time)
    if cutoff is None:
        return "", "", 0, True
    newer = False
    bounded: list[dict[str, Any]] = []
    for row in closed:
        opened = _parse_time(row.get("time") or row.get("datetime") or row.get("timestamp"))
        if opened is None:
            return "", "", 0, True
        if opened > cutoff:
            newer = True
        else:
            bounded.append(row)
    fingerprint, latest, count = _fingerprint_closed_rows(bounded)
    return fingerprint, latest, count, newer


def load_receipt(symbol_dir: Path, stub: str) -> dict[str, Any] | None:
    path = receipt_path(symbol_dir, stub)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None
    return dict(payload) if isinstance(payload, Mapping) else None


def _parse_time(value: Any) -> datetime | None:
    try:
        return parse_kline_open_time(value)
    except (TypeError, ValueError):
        return None


def probe_window(
    receipt: Mapping[str, Any],
    *,
    base_level: str,
    end_dt_exclusive: datetime | None = None,
) -> tuple[datetime, datetime] | None:
    latest = _parse_time(receipt.get("latest_closed_time"))
    if latest is None:
        return None
    # Broker-normalized persisted K-line times are UTC text.  Keep that basis
    # explicit for direct MetaTrader5 probes; the broker-client adapter below
    # converts the same instants to its legacy local-naive boundary contract.
    latest = latest.replace(tzinfo=timezone.utc)
    # Check through the current fetch boundary, not a fixed interval after the
    # old tail: a session/weekend gap can otherwise hide every subsequent bar
    # forever.  Retain the overlapping tail for historical revision checks.
    end = end_dt_exclusive or datetime.now(timezone.utc) + timedelta(days=1)
    end = end.astimezone(timezone.utc)
    if end <= latest:
        return None
    start = latest - period_delta(base_level) * (TAIL_ROWS + 2)
    return start, end


def required_stats(symbol_dir: Path, mt5_dir: Path, names: Sequence[str]) -> dict[str, dict[str, int]] | None:
    stats: dict[str, dict[str, int]] = {}
    for raw in names:
        scope, name = str(raw).split(":", 1) if ":" in str(raw) else ("local", str(raw))
        root = Path(mt5_dir) if scope == "mt5" else Path(symbol_dir)
        path = root / name
        try:
            stat = path.stat()
        except OSError:
            return None
        stats[f"{scope}:{name}"] = {"size": int(stat.st_size), "mtime_ns": int(stat.st_mtime_ns)}
    return stats


def build_receipt(
    *,
    symbol: str,
    base_level: str,
    stub: str,
    result: Mapping[str, Any],
    merged_rows: Sequence[Mapping[str, Any]],
    algorithm_revision: str,
    generation_revision: str,
    manifest_revision: str,
    state_revision: str,
    publication_revision: str,
    symbol_dir: Path,
    mt5_dir: Path,
    required_names: Sequence[str],
    proven_closed_rows: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    fingerprint, latest, tail_count = closed_tail_fingerprint(
        proven_closed_rows if proven_closed_rows is not None else merged_rows,
        base_level=base_level,
        rows_are_proven_closed=proven_closed_rows is not None,
    )
    stats = required_stats(symbol_dir, mt5_dir, required_names) or {}
    # Do not retain the full result/diagnostics.  This object is read before
    # any large cache and must stay small and deterministic.
    result_hint = {
        key: result.get(key)
        for key in (
            "symbol", "base_level", "status", "ok", "mode", "reason", "bars", "total_bars",
            "L0", "L1", "L2", "L3", "L4", "higher_level_engine",
            "authoritative_higher_level_engine", "high_level_engine_status",
            "high_level_engine_manifest_path", "high_level_update_mode",
            "high_level_requires_full_audit", "high_level_current_bundle_source",
            "high_level_rollback_method", "high_level_cache_proof",
            "market_input_revision", "high_level_engine_quality_gate",
        )
        if key in result
    }
    from mt5_sync_support.fractal_publication import ANALYSIS_PATH
    from mt5_sync_support.live_bsp_publication import live_signal_revision
    from mt5_sync_support.native_evidence import publication_evidence_revision
    return {
        "schema_version": SCHEMA_VERSION,
        "bsp_rules_revision": BSP_RULES_REVISION,
        "bsp_analysis_path": ANALYSIS_PATH,
        "signal_evidence_pending": result.get("auxiliary_status") == "warning",
        "fractal_signal_revision": publication_evidence_revision(live_signal_revision()),
        "symbol": symbol,
        "base_level": base_level,
        "stub": stub,
        "algorithm_revision": str(algorithm_revision or ""),
        "generation_revision": str(generation_revision or ""),
        "manifest_revision": str(manifest_revision or ""),
        "state_revision": str(state_revision or ""),
        "publication_revision": str(publication_revision or ""),
        "latest_closed_time": latest,
        "closed_tail_rows": tail_count,
        "closed_tail_fingerprint": fingerprint,
        "required_stats": stats,
        "result_hint": result_hint,
    }


__all__ = [
    "SCHEMA_VERSION",
    "TAIL_ROWS",
    "build_receipt",
    "closed_tail_fingerprint",
    "closed_tail_fingerprint_through",
    "load_receipt",
    "probe_window",
    "receipt_path",
    "required_stats",
]
