"""Durable evidence for interrupted first-time MT5 initialization.

Market-cache files are deliberately excluded from formal-history identity.  A
cache can survive Rust or contract failure and is useful on retry, but it does
not prove that a publish transaction ever committed.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

NO_CACHE_NO_FORMAL = "no_cache_no_formal"
CACHE_ONLY_NO_FORMAL = "cache_only_no_formal"
VALID_FORMAL_BASELINE = "valid_formal_baseline"
DAMAGED_FORMAL_HISTORY = "damaged_formal_history"
VALID_FORMAL_NO_L2 = "valid_formal_no_l2"


def formal_evidence_paths(symbol_dir: Path, stub: str) -> dict[str, Path]:
    root = Path(symbol_dir)
    audit = root / "sidepath_audit"
    return {
        "state": root / f"{stub}_L0_to_L4_sidepath_state.json",
        "manifest": root / f"{stub}_L0_to_L4_manifest.json",
        "receipt": root / f"{stub}_L0_to_L4_publication_receipt.json",
        "baseline": audit / f"{stub}_L0_to_L4_sidepath_full.json",
        "audit_manifest": audit / f"{stub}_L0_to_L4_sidepath_manifest.json",
    }


def formal_evidence_inventory(symbol_dir: Path, stub: str) -> dict[str, Any]:
    root = Path(symbol_dir)
    audit = root / "sidepath_audit"
    paths = formal_evidence_paths(symbol_dir, stub)
    existing = sorted(name for name, path in paths.items() if path.is_file())
    # These are formal publication/history traces, not sufficient proof by
    # themselves. Their presence prevents an incomplete or manually damaged
    # publication from being reclassified as a harmless market-cache-only
    # first run. Kline cache_summary, combined_klines and .kline_cache
    # generations are intentionally absent: they may legally survive a failed
    # first initialization and are handled by the cache-only recovery lane.
    trace_paths = {
        "sync_receipt": root / f"{stub}_sync_receipt.json",
        "official_generation": root / f"{stub}_generation.json",
        "root_full": root / f"{stub}_L0_to_L4_full.json",
        "provenance": root / f"{stub}_L0_to_L4_provenance.json",
        "anomalies": root / f"{stub}_L0_to_L4_anomalies.json",
        "combined": root / f"{stub}_combined.json",
        "combined_full": root / f"{stub}_combined_full.json",
        **{
            f"{level}{suffix or '_current'}": root / f"{stub}_{level}{suffix}.json"
            for level in ("L0", "L1", "L2", "L3", "L4")
            for suffix in ("", "_full", "_centers")
        },
    }
    trace_existing = sorted(
        name for name, path in trace_paths.items() if path.is_file()
    )
    audit_traces = sorted(
        str(path)
        for path in audit.glob(f"{stub}_*")
        if path.is_file()
    ) if audit.is_dir() else []
    return {
        "paths": {name: str(path) for name, path in paths.items()},
        "existing": existing,
        "missing": sorted(set(paths) - set(existing)),
        "trace_paths": {name: str(path) for name, path in trace_paths.items()},
        "trace_existing": trace_existing,
        "audit_traces": audit_traces,
        "formal_evidence_present": bool(existing or trace_existing or audit_traces),
    }


def _journal_path(symbol_dir: Path, stub: str) -> Path:
    return Path(symbol_dir) / "logs" / f"{stub}_initialization_attempts.jsonl"


def read_initialization_journal(symbol_dir: Path, stub: str) -> list[dict[str, Any]]:
    path = _journal_path(symbol_dir, stub)
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    try:
        with path.open("rb") as stream:
            for index, line in enumerate(stream):
                try:
                    # An interrupted UTF-8 write must not hide earlier durable rows.
                    value = json.loads(line.decode("utf-8-sig" if index == 0 else "utf-8"))
                except (TypeError, ValueError):
                    continue
                if isinstance(value, dict):
                    rows.append(value)
    except OSError:
        return []
    return rows


def _open_initialization_failure_ids(symbol_dir: Path, stub: str) -> dict[str, None]:
    # Recovery closes every occurrence of an ID. A later failure with the
    # same ID reopens it at the end, as in the original journal order.
    open_ids: dict[str, None] = {}
    for row in read_initialization_journal(symbol_dir, stub):
        failure_id = str(row.get("failure_id") or "")
        if str(row.get("event") or "") == "failed" and failure_id:
            open_ids[failure_id] = None
        recovered = str(row.get("recovery_of_failure_id") or "")
        if str(row.get("event") or "") == "recovered" and recovered:
            open_ids.pop(recovered, None)
    return open_ids


def open_initialization_failure_id(symbol_dir: Path, stub: str) -> str:
    return next(iter(_open_initialization_failure_ids(symbol_dir, stub)), "")


def append_initialization_event(
    symbol_dir: Path,
    stub: str,
    *,
    event: str,
    stage: str,
    initialization_state: str,
    exception: BaseException | None = None,
    details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Append one fsynced event without replacing the original failure."""
    open_failure = (
        open_initialization_failure_id(symbol_dir, stub)
        if event in {"recovery_started", "recovered"} else ""
    )
    return _write_initialization_event(
        symbol_dir, stub, event=event, stage=stage,
        initialization_state=initialization_state, exception=exception,
        details=details, open_failure=open_failure,
    )


def recover_initialization_failures(
    symbol_dir: Path,
    stub: str,
    *,
    stage: str,
    initialization_state: str,
    details: Mapping[str, Any] | None = None,
) -> None:
    """Close outstanding attempts in order after commit, under the symbol guard."""
    while pending := _open_initialization_failure_ids(symbol_dir, stub):
        for position, failure_id in enumerate(pending):
            _write_initialization_event(
                symbol_dir, stub, event="recovered", stage=stage,
                initialization_state=initialization_state, exception=None,
                details=details, open_failure=failure_id, check_line_end=position == 0,
            )
        # A failure recorded while closing this batch is picked up by the next scan.


def _write_initialization_event(
    symbol_dir: Path,
    stub: str,
    *,
    event: str,
    stage: str,
    initialization_state: str,
    exception: BaseException | None,
    details: Mapping[str, Any] | None,
    open_failure: str,
    check_line_end: bool = True,
) -> dict[str, Any]:
    path = _journal_path(symbol_dir, stub)
    path.parent.mkdir(parents=True, exist_ok=True)
    failure_id = (
        f"init-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')}-{uuid.uuid4().hex[:10]}"
        if event == "failed"
        else ""
    )
    row: dict[str, Any] = {
        "schema_version": "mt5_initialization_attempt_journal_v1",
        "event": str(event),
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
        "failure_id": failure_id,
        "recovery_of_failure_id": open_failure if event in {"recovery_started", "recovered"} else "",
        "stage": str(stage),
        "initialization_state": str(initialization_state),
        "process_id": os.getpid(),
        "details": dict(details or {}),
    }
    if exception is not None:
        row.update(exception_type=type(exception).__name__, error=str(exception))
    encoded = (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    with path.open("a+b" if check_line_end else "ab") as stream:
        # Under the per-symbol writer guard, one tail check protects the batch.
        # Keep the bytes of a torn record and give the next record its own line.
        if check_line_end and stream.seek(0, os.SEEK_END):
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b"\n":
                stream.seek(0, os.SEEK_END)
                stream.write(b"\n")
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())
    return row


__all__ = [
    "NO_CACHE_NO_FORMAL", "CACHE_ONLY_NO_FORMAL", "VALID_FORMAL_BASELINE",
    "DAMAGED_FORMAL_HISTORY", "VALID_FORMAL_NO_L2", "formal_evidence_paths",
    "formal_evidence_inventory", "read_initialization_journal",
    "open_initialization_failure_id", "append_initialization_event",
    "recover_initialization_failures",
]
