"""Audit the current-hash authoritative L0 -> L1 result over full history.

This is an audit adapter, not another partitioner.  It deliberately executes
the public production seam once on a cold/full root-L0 input before opening any
manual JSON.  Manual material is used only after that artifact has been
persisted, and is never passed to the production classifier.

The default input is the 5,727-row XAUUSD M1 L0 export used by the current
review artifacts.  The default manual 1,500-row source is normalized to
4229--5717 exactly as supplied: 4228, 5718--5727, and the abstention interval
5634--5639 are excluded, not repaired or bridged.

``--prefix-mode labelled-checkpoints`` adds a bounded, deterministic replay of
label-derived prefixes.  Each selected prefix receives both a cold/full call
and an append/incremental call in short-lived child processes.  The comparison
is a structural L0 -> L1 semantic signature; runtime labels, timings, state and
diagnostics are not part of that signature.  Only the next_state JSON crosses
the process boundary.  A fallback-full incremental result is retained and
reported explicitly rather than being presented as an incremental pass.
``--selected-checkpoints`` may narrow that replay to an explicit comma-separated
subset; selected targets still advance through one sequential disk-state chain.

The output directory is keyed by the official algorithm hash and is created
with exclusive semantics.  Existing artifacts are never overwritten.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import html
import json
import math
import os
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
DELIVERY_SRC = ROOT / "delivery" / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(DELIVERY_SRC) not in sys.path:
    sys.path.insert(0, str(DELIVERY_SRC))


DEFAULT_INPUT = Path(os.environ.get("MT5_FILES_DIR") or ROOT / "artifacts" / "mt5_sync_v24" / "XAUUSD_KL_TYPE_K_1M") / "XAUUSD_KL_TYPE_K_1M_L0.json"
DEFAULT_MANUAL = ROOT / "rengong" / "xauusd_l0_manual_partition_1500 (2).json"
DEFAULT_CONFLICT = ROOT / "rengong" / "xauusd_l0_center_conflict_manual_review.json"
DEFAULT_INDEPENDENCE = (
    ROOT / "rengong" / "xauusd_l0_center_independence_role_annotations_v2.json"
)
DEFAULT_ROLE_RESIDUAL = (
    ROOT / "rengong" / "xauusd_l0_center_role_residual_annotations_v1.json"
)
DEFAULT_NEUTRAL = (
    ROOT / "rengong" / "xauusd_l0_three_walk_three_seg_neutral_annotations_v1.json"
)
DEFAULT_OUTPUT_ROOT = ROOT / "output" / "l0_l1_review_current_rules" / "full_history_current_hash"

SYMBOL = "XAUUSD"
BASE_LEVEL = "1M"
MANUAL_DOMAIN = (4229, 5717)
MANUAL_EFFECTIVE_RANGES = ((4229, 5633), (5640, 5717))
EXCLUDED_MANUAL_RANGES = ((4228, 4228), (5634, 5639), (5718, 5727))
DEFAULT_CHECKPOINT_LIMIT = 48
SCHEMA_VERSION = "l0_l1_current_hash_full_history_audit_v1"

# This is the exact ordered file list used by the official production hash in
# same_level_delivery.sidepath_algorithm_revision().  Keep this list in lock
# step with that production path: the audit must fail closed before a cold
# replay when a rule-owning source is missing or its hash coverage drifts.
OFFICIAL_ALGORITHM_FILES = (
    "delivery/src/chan_recursive_engine/pipeline/l0_movement_classifier.py",
    "delivery/src/chan_recursive_engine/pipeline/l0_same_level_partition_solver.py",
    "delivery/src/chan_recursive_engine/pipeline/final_walk_audit.py",
    "delivery/src/chan_recursive_engine/pipeline/final_walk_repair.py",
    "delivery/src/chan_recursive_engine/pipeline/formal_walk_confirmation.py",
    "delivery/src/chan_recursive_engine/pipeline/same_level_recursive.py",
    "delivery/src/chan_recursive_engine/pipeline/same_level_delivery.py",
)
FORMAL_CONFIRMATION_FILE = (
    "delivery/src/chan_recursive_engine/pipeline/formal_walk_confirmation.py"
)

class AuditFailure(RuntimeError):
    """A fail-closed audit setup or production execution error."""


def _json_ready(value: Any) -> Any:
    """Make an evidence object strict-JSON serializable without hiding NaN."""
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_ready(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def _canonical(value: Any) -> str:
    return json.dumps(
        _json_ready(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_value(value: Any) -> str:
    return _sha256_bytes(_canonical(value).encode("utf-8"))


def _peak_working_set_bytes() -> int | None:
    """Return this process's peak working set when the host exposes it."""
    try:
        if sys.platform.startswith("win"):
            from ctypes import wintypes

            class _ProcessMemoryCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = _ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_ProcessMemoryCounters),
                wintypes.DWORD,
            ]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), counters.cb
            ):
                return int(counters.PeakWorkingSetSize)
        else:
            import resource

            value = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
            # Linux reports KiB; macOS reports bytes.
            return value if sys.platform == "darwin" else value * 1024
    except Exception:
        return None
    return None


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise AuditFailure(f"cannot read JSON {path}: {type(exc).__name__}") from exc
    if not isinstance(value, dict):
        raise AuditFailure(f"expected JSON object: {path}")
    return value


def _write_new(path: Path, value: Any) -> None:
    """Write exactly once; never replace an existing evidence artifact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(
            _json_ready(value),
            handle,
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
        handle.write("\n")


def _write_text_new(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(str(value))


def _parse_html_payload(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    match = re.search(
        r'<script\s+id=["\']payload["\']\s+type=["\']application/json["\']>(.*?)</script>',
        text,
        re.DOTALL | re.IGNORECASE,
    )
    if match is None:
        raise AuditFailure(f"input HTML has no payload script: {path}")
    try:
        value = json.loads(html.unescape(match.group(1)))
    except json.JSONDecodeError as exc:
        raise AuditFailure(f"input HTML payload is invalid: {path}") from exc
    if not isinstance(value, dict):
        raise AuditFailure(f"input HTML payload is not an object: {path}")
    return value


def _number(value: Any, *, field: str, row_number: int) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise AuditFailure(f"input row {row_number} has invalid {field}") from exc
    if not math.isfinite(result):
        raise AuditFailure(f"input row {row_number} has non-finite {field}")
    return result


def _load_root_rows(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Normalize source rows to the production one-based root identity."""
    raw_bytes = path.read_bytes()
    if path.suffix.lower() in {".html", ".htm"}:
        payload = _parse_html_payload(path)
    else:
        try:
            payload = json.loads(raw_bytes.decode("utf-8-sig"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise AuditFailure(f"input source is not valid JSON: {path}") from exc
    raw_rows = payload.get("segments") if isinstance(payload, Mapping) else None
    if not isinstance(raw_rows, list) or not raw_rows:
        raw_rows = payload.get("l0") if isinstance(payload, Mapping) else None
    if not isinstance(raw_rows, list) or not raw_rows:
        raise AuditFailure(f"input source has no segments list: {path}")

    rows: list[dict[str, Any]] = []
    raw_indices: list[int] = []
    for position, raw in enumerate(raw_rows, start=1):
        if not isinstance(raw, Mapping):
            raise AuditFailure(f"input row {position} is not an object")
        raw_idx = raw.get("idx", raw.get("global_idx"))
        if raw_idx is not None:
            try:
                raw_indices.append(int(raw_idx))
            except (TypeError, ValueError):
                pass
        p1 = _number(raw.get("p1"), field="p1", row_number=position)
        p2 = _number(raw.get("p2"), field="p2", row_number=position)
        row = dict(raw)
        # The production seam canonicalizes root indices by sequence position.
        # This preserves the source order and avoids treating a display-local
        # index as a different root identity.
        row["idx"] = int(position)
        row["name"] = f"seg{position}"
        row["p1"] = p1
        row["p2"] = p2
        row["high"] = _number(
            raw.get("high", max(p1, p2)), field="high", row_number=position
        )
        row["low"] = _number(
            raw.get("low", min(p1, p2)), field="low", row_number=position
        )
        direction = str(raw.get("direction") or raw.get("dir") or "").strip().lower()
        if direction not in {"up", "down"}:
            direction = "up" if p2 >= p1 else "down"
        row["direction"] = direction
        row["dir"] = direction.upper()
        rows.append(row)
    expected = list(range(1, len(rows) + 1))
    if [int(row["idx"]) for row in rows] != expected:
        raise AuditFailure("normalized root L0 indices are not continuous")
    return rows, {
        "path": str(path),
        "sha256": _sha256_bytes(raw_bytes),
        "byte_count": len(raw_bytes),
        "raw_schema_version": payload.get("schema_version") if isinstance(payload, Mapping) else None,
        "raw_declared_revision": payload.get("revision") if isinstance(payload, Mapping) else None,
        "raw_row_count": len(raw_rows),
        "normalized_row_count": len(rows),
        "raw_idx_min": min(raw_indices) if raw_indices else None,
        "raw_idx_max": max(raw_indices) if raw_indices else None,
        "normalized_index_base": 1,
        "normalization": "source_order_one_based; production canonical root identity",
    }


def _git_info() -> dict[str, Any]:
    def run(*args: str) -> tuple[str, int, str]:
        command = ["git", f"-c", f"safe.directory={ROOT.as_posix()}", *args]
        result = subprocess.run(
            command,
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return result.stdout, int(result.returncode), result.stderr

    head, head_code, head_error = run("rev-parse", "HEAD")
    status, status_code, status_error = run("status", "--porcelain=v1", "--untracked-files=all")
    status_lines = [line for line in status.splitlines() if line.strip()]
    changed_paths = []
    for line in status_lines:
        changed_paths.append(line[3:] if len(line) >= 4 else line)
    return {
        "head": head.strip() if head_code == 0 else None,
        "head_command_status": head_code,
        "head_error": head_error.strip() or None,
        "dirty": bool(status_lines) if status_code == 0 else None,
        "status_command_status": status_code,
        "status_error": status_error.strip() or None,
        "changed_path_count": len(changed_paths),
        "changed_paths": changed_paths,
        "status_porcelain_sha256": _sha256_bytes(status.encode("utf-8")),
    }


def _source_manifest(official_algorithm_hash: str) -> dict[str, Any]:
    official_records: list[dict[str, Any]] = []
    all_records: list[dict[str, Any]] = []
    # ``FORMAL_CONFIRMATION_FILE`` is already an official input.  Iterate the
    # canonical list once so the manifest cannot contain a duplicate record
    # which differs from the production digest's coverage.
    for relative in OFFICIAL_ALGORITHM_FILES:
        path = ROOT / relative
        record = {
            "relative_path": relative,
            "absolute_path": str(path),
            "exists": path.exists(),
            "byte_count": path.stat().st_size if path.exists() else None,
            "sha256": _sha256_file(path) if path.exists() else None,
            "official_algorithm_hash_input": relative in OFFICIAL_ALGORITHM_FILES,
            "formal_confirmation_file": relative == FORMAL_CONFIRMATION_FILE,
        }
        all_records.append(record)
        if record["official_algorithm_hash_input"]:
            official_records.append(record)
    missing = [record["relative_path"] for record in all_records if not record["exists"]]
    independent_digest = hashlib.sha256()
    # ``sidepath_algorithm_revision`` hashes the basename (not the repository
    # relative path) before each file's bytes.  Reproduce that exact contract
    # so a warning means a real coverage/hash drift, not an audit-adapter
    # encoding difference.
    for relative in OFFICIAL_ALGORITHM_FILES:
        path = ROOT / relative
        if not path.exists():
            continue
        independent_digest.update(path.name.encode("utf-8"))
        independent_digest.update(path.read_bytes())
    independent_hash = "sha256:" + independent_digest.hexdigest()
    warnings: list[str] = []
    if len(set(OFFICIAL_ALGORITHM_FILES)) != len(OFFICIAL_ALGORITHM_FILES):
        warnings.append("official_algorithm_hash_coverage_duplicate")
    if missing:
        warnings.append("source_manifest_missing_file")
    if independent_hash != str(official_algorithm_hash):
        warnings.append("official_algorithm_hash_recomputation_mismatch")
    if FORMAL_CONFIRMATION_FILE not in OFFICIAL_ALGORITHM_FILES:
        warnings.append("formal_walk_confirmation_not_covered_by_official_algorithm_hash")
    return {
        "official_algorithm_hash": str(official_algorithm_hash),
        "independent_official_algorithm_hash": independent_hash,
        "official_algorithm_files": official_records,
        "full_source_manifest": all_records,
        "formal_confirmation_file": FORMAL_CONFIRMATION_FILE,
        "formal_confirmation_in_official_algorithm_hash": FORMAL_CONFIRMATION_FILE in OFFICIAL_ALGORITHM_FILES,
        "hash_coverage_warnings": warnings,
    }


def _production_entry():
    from chan_recursive_engine.production_api import (  # noqa: PLC0415
        build_authoritative_sidepath_outcome,
        sidepath_algorithm_revision,
    )

    return build_authoritative_sidepath_outcome, sidepath_algorithm_revision


def _call_production(
    rows: Sequence[Mapping[str, Any]],
    *,
    previous_state: Mapping[str, Any] | None = None,
    force_full: bool,
) -> dict[str, Any]:
    builder, _ = _production_entry()
    try:
        outcome = builder(
            rows,
            symbol=SYMBOL,
            base_level=BASE_LEVEL,
            previous_state=previous_state,
            force_full=bool(force_full),
        )
    except Exception as exc:  # retain caller context and fail closed
        raise AuditFailure(
            f"authoritative production call failed ({'full' if force_full else 'incremental'}): {type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(outcome, Mapping) or not isinstance(outcome.get("report"), Mapping):
        raise AuditFailure("authoritative production call returned no report")
    return dict(outcome)


def _l0_entry(outcome: Mapping[str, Any]) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    report = outcome.get("report")
    if not isinstance(report, Mapping):
        raise AuditFailure("production outcome report is not an object")
    for level in report.get("levels") or []:
        if isinstance(level, Mapping) and str(level.get("level") or "") == "L0":
            payload = level.get("payload")
            if not isinstance(payload, Mapping):
                raise AuditFailure("production L0 entry has no payload")
            return level, payload
    raise AuditFailure("production report has no L0 level")


def _range_from_unit(unit: Mapping[str, Any]) -> tuple[int, int] | None:
    try:
        start = int(unit.get("start_seg_idx", unit.get("global_start")))
        end = int(unit.get("end_seg_idx", unit.get("global_end")))
    except (TypeError, ValueError):
        return None
    return (start, end) if end >= start else None


def _geometry_direction(
    indices: Sequence[int], by_idx: Mapping[int, Mapping[str, Any]]
) -> str:
    if not indices:
        return ""
    first = by_idx.get(int(indices[0])) or {}
    last = by_idx.get(int(indices[-1])) or {}
    try:
        return "up" if float(last.get("p2")) >= float(first.get("p1")) else "down"
    except (TypeError, ValueError):
        return ""


def _center_indices(center: Mapping[str, Any]) -> list[int]:
    values = (
        center.get("member_global_indices")
        or center.get("member_segment_indices")
        or center.get("segment_indices")
        or center.get("member_indices")
        or []
    )
    result: list[int] = []
    for value in values:
        try:
            result.append(int(value))
        except (TypeError, ValueError):
            continue
    return sorted(set(result))


def _center_envelope(
    center: Mapping[str, Any],
    by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[float, float] | None:
    try:
        if center.get("dd") is not None and center.get("gg") is not None:
            dd, gg = float(center["dd"]), float(center["gg"])
            if math.isfinite(dd) and math.isfinite(gg):
                return (min(dd, gg), max(dd, gg))
    except (TypeError, ValueError):
        pass
    members = _center_indices(center)
    rows = [by_idx[idx] for idx in members if idx in by_idx]
    if not rows:
        return None
    lows = [float(row["low"]) for row in rows if row.get("low") is not None]
    highs = [float(row["high"]) for row in rows if row.get("high") is not None]
    if not lows or not highs:
        return None
    return min(lows), max(highs)


def _fallback_layer(value: Any) -> bool:
    text = str(value or "").lower()
    return "fallback" in text or "repair" in text or "repartition" in text


def _audit_l0_structure(
    outcome: Mapping[str, Any],
    *,
    expected_input_count: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    level, payload = _l0_entry(outcome)
    raw_segments = [
        dict(row) for row in payload.get("segments") or [] if isinstance(row, Mapping)
    ]
    if len(raw_segments) != expected_input_count:
        raise AuditFailure(
            f"production L0 payload count {len(raw_segments)} != input {expected_input_count}"
        )
    by_idx = {int(row.get("idx")): row for row in raw_segments if row.get("idx") is not None}
    if sorted(by_idx) != list(range(1, expected_input_count + 1)):
        raise AuditFailure("production L0 payload indices are not one-based continuous")

    final_units = [
        dict(row) for row in payload.get("final_units") or [] if isinstance(row, Mapping)
    ]
    occurrence: Counter[int] = Counter()
    malformed_units: list[int] = []
    unit_ranges: list[tuple[int, int, int]] = []
    for ordinal, unit in enumerate(final_units):
        unit_id = int(unit.get("final_unit_id", ordinal))
        indices: list[int] = []
        for value in unit.get("segment_indices") or []:
            try:
                indices.append(int(value))
            except (TypeError, ValueError):
                malformed_units.append(unit_id)
        if not indices:
            unit_range = _range_from_unit(unit)
            if unit_range is not None:
                indices = list(range(unit_range[0], unit_range[1] + 1))
            else:
                malformed_units.append(unit_id)
        for idx in indices:
            occurrence[idx] += 1
        if indices:
            unit_ranges.append((min(indices), max(indices), unit_id))

    expected_indices = set(range(1, expected_input_count + 1))
    missing = sorted(expected_indices - set(occurrence))
    duplicates = sorted(idx for idx, count in occurrence.items() if count > 1)
    unknown = sorted(idx for idx in occurrence if idx not in expected_indices)
    ordered_ranges = sorted(unit_ranges)
    range_gaps: list[list[int]] = []
    range_overlaps: list[list[int]] = []
    previous_end: int | None = None
    for start, end, _ in ordered_ranges:
        if previous_end is not None:
            if start > previous_end + 1:
                range_gaps.append([previous_end + 1, start - 1])
            elif start <= previous_end:
                range_overlaps.append([start, min(previous_end, end)])
        previous_end = max(previous_end or end, end)

    try:
        from chan_recursive_engine.pipeline.final_walk_audit import (  # noqa: PLC0415
            audit_final_same_level_walks,
        )

        final_audit = dict(audit_final_same_level_walks(payload))
    except Exception as exc:
        final_audit = {
            "status": "unavailable",
            "error": f"{type(exc).__name__}: {exc}",
            "unit_audits": [],
        }
    audit_by_id = {
        int(row["final_unit_id"]): dict(row)
        for row in final_audit.get("unit_audits") or []
        if isinstance(row, Mapping) and row.get("final_unit_id") is not None
    }

    walk_records: list[dict[str, Any]] = []
    walk_lengths: Counter[str] = Counter()
    walk_directions: Counter[str] = Counter()
    hard_issue_counts: Counter[str] = Counter()
    fallback_layers: Counter[str] = Counter()
    center_count = 0
    connector_count = 0
    leave_count = 0
    projected_source_ids: set[int] = set()

    formal_rows = [
        dict(row)
        for row in (level.get("formal_next_segments") or payload.get("formal_next_segments") or [])
        if isinstance(row, Mapping)
    ]
    for row in formal_rows:
        try:
            projected_source_ids.add(int(row["source_final_unit_id"]))
        except (KeyError, TypeError, ValueError):
            pass

    for ordinal, unit in enumerate(final_units):
        unit_id = int(unit.get("final_unit_id", ordinal))
        if str(unit.get("unit_type") or "") != "walk":
            if _fallback_layer(unit.get("source_layer")):
                fallback_layers[str(unit.get("source_layer") or "<empty>")] += 1
            continue
        raw_indices = []
        for value in unit.get("segment_indices") or []:
            try:
                raw_indices.append(int(value))
            except (TypeError, ValueError):
                pass
        indices = raw_indices
        if not indices:
            unit_range = _range_from_unit(unit)
            indices = list(range(unit_range[0], unit_range[1] + 1)) if unit_range else []
        length = len(indices)
        declared_direction = str(unit.get("direction") or "").lower()
        geometric_direction = _geometry_direction(indices, by_idx)
        audit_row = audit_by_id.get(unit_id, {})
        centers = [
            dict(center)
            for center in (audit_row.get("centers") or unit.get("centers") or [])
            if isinstance(center, Mapping)
        ]
        center_facts: list[dict[str, Any]] = []
        for center in centers:
            members = _center_indices(center)
            connectors = {
                int(value)
                for value in (center.get("connector_global_indices") or center.get("connector_segment_indices") or [])
                if str(value).lstrip("-").isdigit()
            }
            leaves = {
                int(value)
                for value in (center.get("leave_global_indices") or center.get("leave_segment_indices") or [])
                if str(value).lstrip("-").isdigit()
            }
            envelope = _center_envelope(center, by_idx)
            center_facts.append(
                {
                    "center_id": center.get("center_id"),
                    "member_indices": members,
                    "member_count": len(members),
                    "extension_indices": [
                        int(value)
                        for value in (center.get("extension_global_indices") or [])
                        if str(value).lstrip("-").isdigit()
                    ],
                    "connector_indices": sorted(connectors),
                    "leave_indices": sorted(leaves),
                    "dd": envelope[0] if envelope else None,
                    "gg": envelope[1] if envelope else None,
                    "member_intersects_connector_or_leave": bool(
                        set(members).intersection(connectors | leaves)
                    ),
                }
            )
            connector_count += len(connectors)
            leave_count += len(leaves)
        center_count += len(center_facts)

        local_hard_issues = [
            str(value)
            for value in (
                audit_row.get("structure_violations")
                or audit_row.get("issue_types")
                or []
            )
        ]
        own_issues: list[str] = []
        if not indices or indices != list(range(indices[0], indices[-1] + 1)):
            own_issues.append("walk_indices_not_continuous")
        if length < 3:
            own_issues.append("walk_length_lt_3")
        if length % 2 == 0:
            own_issues.append("walk_length_even")
        if declared_direction not in {"up", "down"}:
            own_issues.append("walk_direction_missing")
        elif geometric_direction and declared_direction != geometric_direction:
            own_issues.append("walk_direction_geometry_mismatch")
        for center in center_facts:
            if center["member_count"] >= 9:
                own_issues.append("center_segment_count_gte_9")
            if center["member_intersects_connector_or_leave"]:
                own_issues.append("center_member_includes_connector_or_leave")
        for left_pos, left in enumerate(center_facts):
            if left["dd"] is None or left["gg"] is None:
                continue
            for right in center_facts[left_pos + 1 :]:
                if right["dd"] is None or right["gg"] is None:
                    continue
                if max(left["dd"], right["dd"]) <= min(left["gg"], right["gg"]) + 1e-9:
                    own_issues.append("center_dd_gg_overlap")
        hard_issues = list(dict.fromkeys(local_hard_issues + own_issues))
        for issue in hard_issues:
            hard_issue_counts[issue] += 1
        source_layer = str(unit.get("source_layer") or "")
        if _fallback_layer(source_layer):
            fallback_layers[source_layer or "<empty>"] += 1
        walk_lengths[str(length)] += 1
        walk_directions[declared_direction or "<missing>"] += 1
        walk_records.append(
            {
                "final_unit_id": unit_id,
                "range": [min(indices), max(indices)] if indices else None,
                "segment_count": length,
                "continuous": bool(indices and indices == list(range(min(indices), max(indices) + 1))),
                "odd_ge3": bool(length >= 3 and length % 2 == 1),
                "direction": declared_direction,
                "geometric_direction": geometric_direction,
                "direction_matches_geometry": bool(
                    declared_direction in {"up", "down"}
                    and declared_direction == geometric_direction
                ),
                "source_layer": source_layer,
                "fallback_or_repair_layer": _fallback_layer(source_layer),
                "status": str(unit.get("status") or ""),
                "projects_to_formal_l1": unit_id in projected_source_ids,
                "center_count": len(center_facts),
                "centers": center_facts,
                "hard_structure_issues": hard_issues,
            }
        )

    all_walks_ok = all(
        bool(row["continuous"] and row["odd_ge3"])
        for row in walk_records
    )
    direction_ok = all(bool(row["direction_matches_geometry"]) for row in walk_records)
    hard_rule_ok = not any(
        issue in hard_issue_counts
        for issue in ("center_segment_count_gte_9", "center_dd_gg_overlap", "center_member_includes_connector_or_leave")
    )
    structural_ok = bool(
        len(raw_segments) == expected_input_count
        and not malformed_units
        and not missing
        and not duplicates
        and not unknown
        and all_walks_ok
        and hard_rule_ok
    )

    structural = {
        "input_segment_count": expected_input_count,
        "payload_segment_count": len(raw_segments),
        "final_unit_count": len(final_units),
        "walk_count": len(walk_records),
        "walk_length_counts": dict(sorted(walk_lengths.items(), key=lambda item: int(item[0]) if item[0].isdigit() else item[0])),
        "walk_direction_counts": dict(sorted(walk_directions.items())),
        "coverage": {
            "all_final_units_cover_exactly_once": not missing and not duplicates and not unknown,
            "missing_segment_indices": missing,
            "duplicate_segment_indices": duplicates,
            "unknown_segment_indices": unknown,
            "malformed_unit_ids": sorted(set(malformed_units)),
            "range_gaps": range_gaps,
            "range_overlaps": range_overlaps,
        },
        "odd_ge3": {
            "all_walks_pass": all_walks_ok,
            "bad_walk_ids": [
                row["final_unit_id"] for row in walk_records if not row["odd_ge3"] or not row["continuous"]
            ],
        },
        "direction": {
            "all_walks_match_endpoint_geometry": direction_ok,
            "mismatch_walk_ids": [
                row["final_unit_id"] for row in walk_records if not row["direction_matches_geometry"]
            ],
        },
        "center_hard_rules": {
            "pass": hard_rule_ok,
            "center_count": center_count,
            "connector_count_from_centers": connector_count,
            "leave_count_from_centers": leave_count,
            "issue_counts": dict(sorted(hard_issue_counts.items())),
            "rules": {
                "effective_member_count": "center member indices only; connector/leave excluded",
                "max_center_member_count": "strictly less than 9",
                "pair_dd_gg": "any two centers in one L0 walk may not overlap or touch",
                "connector_leave_overlap_input": "connector/leave may not enter the member-only envelope",
            },
        },
        "walk_records": walk_records,
        "fallback": {
            "fallback_or_repair_walk_count": sum(
                1 for row in walk_records if row["fallback_or_repair_layer"]
            ),
            "source_layer_counts": dict(sorted(fallback_layers.items())),
            "payload_fallback_repair_keys": sorted(
                str(key) for key in (payload.get("fallback_repair") or {}).keys()
            )
            if isinstance(payload.get("fallback_repair"), Mapping)
            else [],
            "final_assembly_repair_count": len(payload.get("final_assembly_repairs") or []),
        },
        "audit_final_same_level_walks": {
            "status": "available" if final_audit.get("unit_audits") is not None else "unavailable",
            "summary": {
                key: final_audit.get(key)
                for key in (
                    "final_unit_count",
                    "audited_walk_count",
                    "pass_count",
                    "fail_count",
                    "pending_count",
                    "excluded_count",
                    "issue_counts",
                )
            },
        },
        "overall_pass": structural_ok,
    }

    projection = {
        "input_level": "L0",
        "output_level": "L1",
        "next_segments_count": len(
            level.get("next_segments") or payload.get("next_segments") or []
        ),
        "formal_l1_count": len(formal_rows),
        "formal_source_unit_ids": sorted(projected_source_ids),
        "formal_source_count_matches_formal_rows": len(projected_source_ids) == len(formal_rows),
        "walk_count": len(walk_records),
        "confirmed_unblocked_walk_count": sum(
            1 for row in walk_records if row["projects_to_formal_l1"]
        ),
        "not_projected_walk_ids": [
            row["final_unit_id"] for row in walk_records if not row["projects_to_formal_l1"]
        ],
        "formal_contract": {
            "only_confirmed_unblocked_walks_project": True,
            "blocked_or_pending_diagnostics_not_projected": True,
            "formal_l1_rows": [
                {
                    "idx": row.get("idx"),
                    "source_final_unit_id": row.get("source_final_unit_id"),
                    "source_range": [
                        min(
                            int(value)
                            for value in (
                                row.get("source_root_l0_segment_indices")
                                or row.get("source_level_local_indices")
                                or []
                            )
                        ),
                        max(
                            int(value)
                            for value in (
                                row.get("source_root_l0_segment_indices")
                                or row.get("source_level_local_indices")
                                or []
                            )
                        ),
                    ]
                    if (
                        row.get("source_root_l0_segment_indices")
                        or row.get("source_level_local_indices")
                    )
                    else None,
                    "confirmation_status": row.get("confirmation_status"),
                    "is_sure": row.get("is_sure"),
                }
                for row in formal_rows
            ],
        },
    }
    return structural, projection


_SEMANTIC_GEOMETRY_KEYS = ("p1", "p2", "high", "low", "start_price", "end_price")


def _semantic_direction(row: Mapping[str, Any]) -> Any:
    """Return direction while making the public ``direction``/``dir`` aliases stable."""
    direction = row.get("direction")
    short_direction = row.get("dir")
    normalized_direction = (
        str(direction).lower() if direction is not None else None
    )
    normalized_short = (
        str(short_direction).lower() if short_direction is not None else None
    )
    if normalized_direction is None:
        return normalized_short
    if normalized_short is None or normalized_short == normalized_direction:
        return normalized_direction
    # A disagreement between two public aliases is itself structural.  Keep
    # both values so a diagnostic cannot be hidden by alias precedence.
    return {"direction": normalized_direction, "dir": normalized_short}


def _semantic_index_list(value: Any) -> Any:
    if not isinstance(value, (list, tuple)):
        return _json_ready(value)
    normalized: list[Any] = []
    for item in value:
        try:
            normalized.append(int(item))
        except (TypeError, ValueError):
            normalized.append(_json_ready(item))
    return normalized


def _semantic_confirmation(row: Mapping[str, Any]) -> Any:
    """Canonicalize the public confirmation aliases without dropping drift."""
    direct = row.get("confirmation")
    status = row.get("confirmation_status")
    state = row.get("confirmation_state")
    present = [value for value in (direct, status, state) if value is not None]
    if present and all(value == present[0] for value in present):
        return _json_ready(present[0])
    if not present:
        return None
    return {
        "value": _json_ready(direct),
        "status": _json_ready(status),
        "state": _json_ready(state),
    }


def _semantic_geometry(row: Mapping[str, Any]) -> dict[str, Any]:
    geometry = row.get("geometry")
    source = geometry if isinstance(geometry, Mapping) else row
    return {
        key: _json_ready(source.get(key))
        for key in _SEMANTIC_GEOMETRY_KEYS
        if key in source
    }


def _semantic_derived_range(indices: Any) -> Any:
    if not isinstance(indices, (list, tuple)) or not indices:
        return None
    try:
        values = [int(value) for value in indices]
    except (TypeError, ValueError):
        return None
    return [min(values), max(values)]


def _semantic_source_components(row: Mapping[str, Any]) -> dict[str, Any]:
    """Keep root and level-local provenance as separate public components."""
    root_indices = _semantic_index_list(row.get("source_root_l0_segment_indices"))
    local_indices = _semantic_index_list(row.get("source_level_local_indices"))
    root_range = None
    for key in ("source_root_range", "root_range", "source_range"):
        if row.get(key) is not None:
            root_range = _semantic_index_list(row.get(key))
            break
    local_range = None
    for key in ("source_level_range", "source_local_range", "level_range"):
        if row.get(key) is not None:
            local_range = _semantic_index_list(row.get(key))
            break
    if root_range is None:
        root_range = _semantic_derived_range(row.get("source_root_l0_segment_indices"))
    if local_range is None:
        local_range = _semantic_derived_range(row.get("source_level_local_indices"))
    if root_range is None and local_range is None:
        start = row.get("source_start_seg_idx", row.get("start_seg_idx"))
        end = row.get("source_end_seg_idx", row.get("end_seg_idx"))
        if start is not None and end is not None:
            try:
                root_range = [int(start), int(end)]
            except (TypeError, ValueError):
                root_range = [_json_ready(start), _json_ready(end)]
    return {
        "source_root_l0_segment_indices": root_indices,
        "source_root_range": root_range,
        "source_level_local_indices": local_indices,
        "source_level_range": local_range,
    }


def _semantic_final_unit(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "unit_type": _json_ready(row.get("unit_type")),
        "start": _json_ready(row.get("start_seg_idx", row.get("start"))),
        "end": _json_ready(row.get("end_seg_idx", row.get("end"))),
        "start_price": _json_ready(row.get("start_price")),
        "end_price": _json_ready(row.get("end_price")),
        "segment_indices": _semantic_index_list(row.get("segment_indices")),
        "count": _json_ready(row.get("segment_count", row.get("count"))),
        "direction": _semantic_direction(row),
        "is_sure": _json_ready(row.get("is_sure")),
        "confirmation": _semantic_confirmation(row),
        "status": _json_ready(row.get("status")),
        "recursive_projection_blocked": _json_ready(
            row.get("recursive_projection_blocked")
        ),
    }


def _semantic_projection_segment(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        **_semantic_source_components(row),
        "geometry": _semantic_geometry(row),
        "segment_count": _json_ready(row.get("segment_count", row.get("count"))),
        "direction": _semantic_direction(row),
        "is_sure": _json_ready(row.get("is_sure")),
        "confirmation": _semantic_confirmation(row),
    }


def _semantic_level(level: Mapping[str, Any]) -> dict[str, Any]:
    payload = level.get("payload")
    payload = payload if isinstance(payload, Mapping) else {}
    final_units = [
        _semantic_final_unit(row)
        for row in payload.get("final_units") or []
        if isinstance(row, Mapping)
    ]
    next_segments = [
        _semantic_projection_segment(row)
        for row in level.get("next_segments") or []
        if isinstance(row, Mapping)
    ]
    formal_next_segments = [
        _semantic_projection_segment(row)
        for row in level.get("formal_next_segments") or []
        if isinstance(row, Mapping)
    ]
    counts = {
        "input_segment_count": _json_ready(level.get("input_segment_count")),
        "output_segment_count": _json_ready(level.get("output_segment_count")),
        "payload_segment_count": _json_ready(payload.get("segment_count")),
        "final_unit_count": len(final_units),
        "next_segment_count": len(next_segments),
        "formal_next_segment_count": len(formal_next_segments),
    }
    return {
        "level": str(level.get("level") or ""),
        "count": counts,
        "final_units": final_units,
        "next_segments": next_segments,
        "formal_next_segments": formal_next_segments,
    }


def _semantic_signature(
    outcome: Mapping[str, Any], *, include_projection: bool = True
) -> dict[str, Any]:
    """Return a whitelist-only public business signature for L0 -> L1 parity.

    The report contains classifier frontiers, repair/audit diagnostics and
    state-seam metadata that may legitimately differ between cold and
    incremental calls.  Only the published final-unit structure and the
    projected segment semantics are hashed here.
    """
    report = outcome.get("report")
    if not isinstance(report, Mapping):
        return {
            "available": False,
            "sha256": None,
            "component_sha256": {},
            "projection": None,
        }
    levels: list[dict[str, Any]] = []
    for level in report.get("levels") or []:
        if not isinstance(level, Mapping):
            continue
        if str(level.get("level") or "") not in {"L0", "L1"}:
            continue
        levels.append(_semantic_level(level))
    projection = {"semantic_scope": "L0_to_L1", "levels": levels}
    component_sha256: dict[str, str] = {}
    for level in levels:
        level_name = str(level.get("level") or "")
        component_sha256[level_name] = _sha256_value(level)
        for component in ("count", "final_units", "next_segments", "formal_next_segments"):
            component_sha256[f"{level_name}.{component}"] = _sha256_value(
                level.get(component)
            )
    result = {
        "available": bool(levels),
        "sha256": _sha256_value(projection) if levels else None,
        "component_sha256": component_sha256,
    }
    if include_projection:
        result["projection"] = projection
    return result


def _normalize_manual_source(
    path: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Normalize supplied manual ranges without clipping or filling gaps."""
    raw_bytes = path.read_bytes()
    payload = _read_json(path)
    raw_rows = payload.get("segments")
    if not isinstance(raw_rows, list):
        raise AuditFailure("manual source has no segments list")
    included: list[dict[str, Any]] = []
    excluded_rows: list[dict[str, Any]] = []
    malformed = 0
    for ordinal, raw in enumerate(raw_rows):
        if not isinstance(raw, Mapping):
            malformed += 1
            continue
        try:
            start = int(raw["start_seg_idx"])
            end = int(raw["end_seg_idx"])
        except (KeyError, TypeError, ValueError):
            malformed += 1
            continue
        if end < start:
            malformed += 1
            continue
        reasons: list[str] = []
        if start < MANUAL_DOMAIN[0] or end > MANUAL_DOMAIN[1]:
            if start <= 4228 <= end:
                reasons.append("left_residue_4228")
            if end >= 5718:
                reasons.append("right_residue_5718_5727")
            if not reasons:
                reasons.append("outside_manual_domain")
        if start <= EXCLUDED_MANUAL_RANGES[1][0] and end >= EXCLUDED_MANUAL_RANGES[1][1]:
            # This branch is intentionally not used for the generic mask; it
            # protects against a malformed row that spans the abstention.
            reasons.append("abstain_5634_5639")
        if start <= 5639 and end >= 5634:
            reasons.append("abstain_5634_5639")
        row = {
            "ordinal": ordinal,
            "manual_segment_id": raw.get("manual_segment_id"),
            "start": start,
            "end": end,
            "length": end - start + 1,
            "declared_segment_count": raw.get("segment_count"),
            "movement_type": raw.get("movement_type"),
        }
        if reasons:
            excluded_rows.append({**row, "exclusion_reasons": sorted(set(reasons))})
            continue
        declared_count = raw.get("segment_count")
        if declared_count is not None:
            try:
                row["declared_count_matches_range"] = int(declared_count) == row["length"]
            except (TypeError, ValueError):
                row["declared_count_matches_range"] = False
        row["odd_ge3"] = row["length"] >= 3 and row["length"] % 2 == 1
        included.append(row)

    included.sort(key=lambda row: (int(row["start"]), int(row["end"])))
    expected_indices = {
        idx
        for start, end in MANUAL_EFFECTIVE_RANGES
        for idx in range(start, end + 1)
    }
    covered: Counter[int] = Counter()
    for row in included:
        for idx in range(int(row["start"]), int(row["end"]) + 1):
            covered[idx] += 1
    missing = sorted(expected_indices - set(covered))
    duplicate = sorted(idx for idx, count in covered.items() if count > 1)
    interval_continuous = not missing and not duplicate
    normalised = {
        "schema_version": "manual_l0_partition_normalized_for_current_hash_audit_v1",
        "source_schema_version": payload.get("schema_version"),
        "source_path": str(path),
        "source_sha256": _sha256_bytes(raw_bytes),
        "source_byte_count": len(raw_bytes),
        "source_declared_range": [
            (payload.get("source") or {}).get("global_start", 4228),
            (payload.get("source") or {}).get("global_end", 5727),
        ],
        "target_domain": list(MANUAL_DOMAIN),
        "effective_ranges": [list(item) for item in MANUAL_EFFECTIVE_RANGES],
        "excluded_ranges": [list(item) for item in EXCLUDED_MANUAL_RANGES],
        "exclusion_policy": "exclude whole supplied row; never clip, bridge, or correct",
        "raw_row_count": len(raw_rows),
        "included_row_count": len(included),
        "excluded_row_count": len(excluded_rows),
        "malformed_row_count": malformed,
        "included_segment_count": len(covered),
        "expected_effective_segment_count": len(expected_indices),
        "coverage": {
            "effective_ranges_continuous": interval_continuous,
            "missing_indices": missing,
            "duplicate_indices": duplicate,
        },
        "odd_ge3": {
            "all_included_rows_pass": all(bool(row["odd_ge3"]) for row in included),
            "bad_manual_segment_ids": [
                row.get("manual_segment_id")
                for row in included
                if not bool(row["odd_ge3"])
            ],
        },
        "included_ranges": included,
        "excluded_rows": excluded_rows,
    }
    return normalised, payload


def _manual_boundary_comparison(
    manual: Mapping[str, Any],
    structural: Mapping[str, Any],
    *,
    domain: tuple[int, int] = MANUAL_DOMAIN,
) -> dict[str, Any]:
    rows = [
        dict(row)
        for row in manual.get("included_ranges") or []
        if isinstance(row, Mapping)
    ]
    walk_ranges = {
        tuple(row["range"])
        for row in structural.get("walk_records") or []
        if row.get("range")
        and int(row["range"][1]) >= domain[0] - 1
        and int(row["range"][1]) <= domain[1]
    }
    walk_ends = sorted(end for _, end in walk_ranges)
    records: list[dict[str, Any]] = []
    category_counts: Counter[str] = Counter()
    for row in rows:
        start, end = int(row["start"]), int(row["end"])
        nearest = min((abs(end - candidate) for candidate in walk_ends), default=None)
        if nearest == 0:
            category = "exact"
        elif nearest == 1:
            category = "plus_minus_1"
        elif nearest == 2:
            category = "plus_minus_2"
        else:
            category = "other"
        internal = [value for value in walk_ends if start <= value < end]
        exact_left = (start - 1) in walk_ends
        exact_right = end in walk_ends
        exact_range = (start, end) in walk_ranges
        records.append(
            {
                "manual_segment_id": row.get("manual_segment_id"),
                "range": [start, end],
                "length": end - start + 1,
                "full_range_exact": exact_range,
                "nearest_end_distance": nearest,
                "nearest_end_category": category,
                "exact_start_boundary": exact_left,
                "exact_end_boundary": exact_right,
                "internal_algorithm_end_count": len(internal),
                "internal_algorithm_ends": internal,
            }
        )
        category_counts[category] += 1
    exact = int(category_counts["exact"])
    pm1 = int(category_counts["plus_minus_1"])
    pm2 = int(category_counts["plus_minus_2"])
    return {
        "domain": list(domain),
        "manual_effective_range_count": len(rows),
        "algorithm_walk_count_in_domain": len(walk_ranges),
        "algorithm_walk_ranges_in_domain": [list(item) for item in sorted(walk_ranges)],
        "exact_range_count": sum(1 for row in records if row["full_range_exact"]),
        "boundary_exact_count": exact,
        "boundary_plus_minus_1_count": pm1,
        "boundary_plus_minus_2_count": pm2,
        "boundary_within_plus_minus_2_count": exact + pm1 + pm2,
        "boundary_other_count": int(category_counts["other"]),
        "boundary_within_plus_minus_2_rate": (
            (exact + pm1 + pm2) / len(records) if records else None
        ),
        "records": records,
    }


def _boundary_strata(
    manual: Mapping[str, Any],
    comparison: Mapping[str, Any],
) -> dict[str, Any]:
    records = [row for row in comparison.get("records") or [] if isinstance(row, Mapping)]
    strata: dict[str, dict[str, Any]] = {}
    lengths = sorted({int(row.get("length")) for row in records if row.get("length") is not None})
    for length in lengths:
        selected = [row for row in records if int(row.get("length")) == length]
        exact = sum(row.get("nearest_end_category") == "exact" for row in selected)
        pm1 = sum(row.get("nearest_end_category") == "plus_minus_1" for row in selected)
        pm2 = sum(row.get("nearest_end_category") == "plus_minus_2" for row in selected)
        strata[str(length)] = {
            "manual_range_count": len(selected),
            "exact_range_count": sum(bool(row.get("full_range_exact")) for row in selected),
            "boundary_exact_count": exact,
            "boundary_plus_minus_1_count": pm1,
            "boundary_plus_minus_2_count": pm2,
            "boundary_within_plus_minus_2_count": exact + pm1 + pm2,
            "boundary_within_plus_minus_2_rate": (
                (exact + pm1 + pm2) / len(selected) if selected else None
            ),
        }
    return {
        "basis": "manual effective range length; abstain/residue rows excluded",
        "by_manual_length": strata,
    }


def _load_annotation_manifest(paths: Mapping[str, Path]) -> dict[str, Any]:
    records: dict[str, Any] = {}
    for name, path in paths.items():
        if not path.exists():
            records[name] = {"path": str(path), "available": False}
            continue
        raw = path.read_bytes()
        value = _read_json(path)
        records[name] = {
            "path": str(path),
            "available": True,
            "sha256": _sha256_bytes(raw),
            "byte_count": len(raw),
            "schema_version": value.get("schema_version"),
            "progress": value.get("progress"),
        }
    return records


def _case_ranges(cases: Iterable[Any]) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for case in cases:
        if not isinstance(case, Mapping):
            continue
        for field in ("range", "disputed_range", "corrected_range", "scope", "red_range", "main_range"):
            value = case.get(field)
            if isinstance(value, (list, tuple)) and len(value) == 2:
                try:
                    start, end = int(value[0]), int(value[1])
                except (TypeError, ValueError):
                    continue
                if end >= start:
                    result.append((start, end))
        for field in ("walk_ranges", "derived_split_ranges"):
            values = case.get(field)
            if isinstance(values, list):
                result.extend(_case_ranges([{"range": item} for item in values]))
    return result


def _annotation_summary(
    *,
    conflict: Mapping[str, Any],
    independence: Mapping[str, Any],
    role_residual: Mapping[str, Any],
    neutral: Mapping[str, Any],
) -> dict[str, Any]:
    def role_counts(cases: Sequence[Any]) -> dict[str, int]:
        counter: Counter[str] = Counter()
        for case in cases:
            if not isinstance(case, Mapping):
                continue
            for row in case.get("segment_roles") or []:
                if isinstance(row, Mapping):
                    counter[str(row.get("role") or "unmarked")] += 1
        return dict(sorted(counter.items()))

    def progress(value: Mapping[str, Any]) -> dict[str, Any]:
        raw = value.get("progress")
        return dict(raw) if isinstance(raw, Mapping) else {}

    conflict_cases = list(conflict.get("cases") or [])
    independence_cases = list(independence.get("cases") or [])
    residual_cases = list(role_residual.get("cases") or [])
    neutral_cases = list(neutral.get("cases") or [])
    residual_judgement = Counter(
        str(case.get("structure_judgement") or "")
        for case in residual_cases
        if isinstance(case, Mapping)
    )
    conflict_choices = Counter(
        str(case.get("choice") or "")
        for case in conflict_cases
        if isinstance(case, Mapping)
    )
    neutral_decisions = Counter(
        str(case.get("decision") or "")
        for case in neutral_cases
        if isinstance(case, Mapping)
    )
    return {
        "role_residual_11": {
            "case_count": len(residual_cases),
            "progress": progress(role_residual),
            "structure_judgement_counts": dict(sorted(residual_judgement.items())),
            "all_confirmed": all(bool(case.get("confirmed")) for case in residual_cases if isinstance(case, Mapping)),
            "all_manual_boundaries_valid_after_role_correction": bool(
                residual_cases
                and all(
                    str(case.get("structure_judgement") or "")
                    == "manual_partition_valid_after_role_correction"
                    for case in residual_cases
                    if isinstance(case, Mapping)
                )
            ),
            "role_counts": role_counts(residual_cases),
            "manual_center_count": sum(
                len(case.get("manual_centers") or [])
                for case in residual_cases
                if isinstance(case, Mapping)
            ),
        },
        "three_seg_neutral_9": {
            "case_count": len(neutral_cases),
            "progress": progress(neutral),
            "decision_counts": dict(sorted(neutral_decisions.items())),
            "all_confirmed": all(bool(case.get("confirmed")) for case in neutral_cases if isinstance(case, Mapping)),
            "split_case_count": sum(
                bool(case.get("split_after_segment_indices"))
                for case in neutral_cases
                if isinstance(case, Mapping)
            ),
        },
        "center_conflict_62": {
            "case_count": len(conflict_cases),
            "progress": progress(conflict),
            "choice_counts": dict(sorted(conflict_choices.items())),
            "reviewed_case_count": sum(
                bool(str(case.get("choice") or "").strip())
                for case in conflict_cases
                if isinstance(case, Mapping)
            ),
            "unreviewed_case_count": sum(
                not bool(str(case.get("choice") or "").strip())
                for case in conflict_cases
                if isinstance(case, Mapping)
            ),
        },
        "center_independence_roles_9": {
            "case_count": len(independence_cases),
            "progress": progress(independence),
            "all_confirmed": all(bool(case.get("confirmed")) for case in independence_cases if isinstance(case, Mapping)),
            "role_counts": role_counts(independence_cases),
            "manual_center_count": sum(
                len(case.get("manual_centers") or [])
                for case in independence_cases
                if isinstance(case, Mapping)
            ),
        },
        "source_semantics": {
            "manual_labels_loaded_after_cold_full": True,
            "manual_json_passed_to_production": False,
            "annotations_are_diagnostic_evidence_not_production_rules": True,
        },
    }


def _checkpoint_candidates(
    manual: Mapping[str, Any],
    annotations: Mapping[str, Mapping[str, Any]],
    *,
    max_prefix: int,
    selected_checkpoints: Sequence[int] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    by_prefix: dict[int, set[str]] = {}

    def add(prefix: Any, source: str) -> None:
        try:
            value = int(prefix)
        except (TypeError, ValueError):
            return
        if 1 <= value <= max_prefix:
            by_prefix.setdefault(value, set()).add(source)

    for row in manual.get("included_ranges") or []:
        if isinstance(row, Mapping):
            add(row.get("end"), "manual_effective_range_end")
    for name, document in annotations.items():
        for case in document.get("cases") or []:
            if not isinstance(case, Mapping):
                continue
            for start, end in _case_ranges([case]):
                add(end, f"{name}_case_range_end")
            for field in ("boundary_after_segment_indices", "split_after_segment_indices", "revised_boundary_after_segment_indices"):
                for value in case.get(field) or []:
                    add(value, f"{name}_{field}")

    candidates = [
        {"prefix": prefix, "sources": sorted(sources)}
        for prefix, sources in sorted(by_prefix.items())
    ]
    if selected_checkpoints is not None:
        requested = {int(prefix) for prefix in selected_checkpoints}
        selected_rows = [
            row for row in candidates if int(row["prefix"]) in requested
        ]
        omitted_rows = [
            row for row in candidates if int(row["prefix"]) not in requested
        ]
        return selected_rows, omitted_rows
    if len(candidates) <= DEFAULT_CHECKPOINT_LIMIT:
        return candidates, []

    # Keep every range endpoint from the two newest role-oriented reviews;
    # fill the remaining slots with evenly spaced labelled endpoints.  The
    # omitted list is retained so bounded replay is auditable.
    mandatory_prefixes: set[int] = set()
    for name in ("role_residual", "neutral"):
        document = annotations.get(name) or {}
        for case in document.get("cases") or []:
            if isinstance(case, Mapping):
                for _, end in _case_ranges([case]):
                    mandatory_prefixes.add(int(end))
    mandatory_prefixes &= set(by_prefix)
    target = min(DEFAULT_CHECKPOINT_LIMIT, len(candidates))
    selected = {prefix for prefix in mandatory_prefixes}
    remaining = [row for row in candidates if int(row["prefix"]) not in selected]
    slots = max(0, target - len(selected))
    if slots and remaining:
        if slots >= len(remaining):
            selected.update(int(row["prefix"]) for row in remaining)
        else:
            for position in range(slots):
                index = round(position * (len(remaining) - 1) / max(1, slots - 1))
                selected.add(int(remaining[index]["prefix"]))
    selected_rows = [row for row in candidates if int(row["prefix"]) in selected]
    omitted_rows = [row for row in candidates if int(row["prefix"]) not in selected]
    return selected_rows, omitted_rows


def _parse_selected_checkpoints(raw: str | None) -> tuple[int, ...] | None:
    """Parse an optional explicit checkpoint subset without touching inputs."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        raise AuditFailure("selected_checkpoints_empty")
    values: list[int] = []
    seen: set[int] = set()
    for token in text.split(","):
        token = token.strip()
        if not token:
            raise AuditFailure("selected_checkpoints_empty_token")
        try:
            value = int(token)
        except ValueError as exc:
            raise AuditFailure(f"selected_checkpoint_not_integer:{token}") from exc
        if value < 1:
            raise AuditFailure(f"selected_checkpoint_not_positive:{value}")
        if value in seen:
            raise AuditFailure(f"selected_checkpoint_duplicate:{value}")
        seen.add(value)
        values.append(value)
    return tuple(values)


def _checkpoint_child_main(args: argparse.Namespace) -> int:
    """Run one production call in a short-lived process.

    The child deliberately writes only a compact semantic signature and the
    next state.  The complete production outcome dies with the child process,
    so a long checkpoint replay cannot accumulate every prefix in the parent.
    """
    result_path = Path(args.checkpoint_result)
    state_path = Path(args.checkpoint_next_state)
    started = time.perf_counter()
    force_full = bool(args.checkpoint_force_full)
    save_next_state = bool(args.checkpoint_write_state)
    prefix = int(args.checkpoint_prefix)
    result: dict[str, Any] = {
        "status": "failed",
        "pid": os.getpid(),
        "prefix": prefix,
        "force_full": force_full,
        "input_path": str(Path(args.input_path)),
        "state_input_path": str(args.checkpoint_state_input or "") or None,
        "state_output_path": str(state_path),
    }
    exit_code = 1
    try:
        root_rows, _ = _load_root_rows(Path(args.input_path))
        if prefix < 1 or prefix > len(root_rows):
            raise AuditFailure(
                f"checkpoint prefix {prefix} outside root input 1..{len(root_rows)}"
            )
        previous_state = None
        if args.checkpoint_state_input:
            previous_state = _read_json(Path(args.checkpoint_state_input))
        outcome = _call_production(
            root_rows[:prefix], previous_state=previous_state, force_full=force_full
        )
        semantic = _semantic_signature(outcome, include_projection=False)
        next_state_serialized = False
        if save_next_state:
            next_state = outcome.get("next_state")
            if not isinstance(next_state, Mapping):
                raise AuditFailure("next_state_missing")
            try:
                _write_new(state_path, next_state)
            except Exception as exc:
                raise AuditFailure(
                    f"next_state_serialization_failed:{type(exc).__name__}:{exc}"
                ) from exc
            next_state_serialized = True
        result.update(
            {
                "status": "ok",
                "update_mode": outcome.get("update_mode"),
                "requires_full_audit": outcome.get("requires_full_audit"),
                "semantic_signature": semantic,
                "next_state_serialized": next_state_serialized,
                "next_state_sha256": _sha256_file(state_path)
                if next_state_serialized
                else None,
                "next_state_byte_count": state_path.stat().st_size
                if next_state_serialized
                else None,
            }
        )
        exit_code = 0
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        failure_category = "production_call_failed"
        if "next_state_serialization_failed" in str(exc):
            failure_category = "next_state_serialization_failed"
        elif "next_state_missing" in str(exc):
            failure_category = "next_state_missing"
        result.update(
            {
                "status": "failed",
                "error": message,
                "failure_category": failure_category,
                "next_state_serialized": False,
            }
        )
    finally:
        result["elapsed_seconds"] = round(time.perf_counter() - started, 3)
        result["peak_working_set_bytes"] = _peak_working_set_bytes()
        try:
            _write_new(result_path, result)
        except Exception as exc:
            print(
                f"checkpoint child could not write result: {type(exc).__name__}: {exc}",
                file=sys.stderr,
                flush=True,
            )
            return 1
    return exit_code


def _run_isolated_checkpoint(
    input_path: Path,
    *,
    prefix: int,
    force_full: bool,
    save_next_state: bool,
    state_input_path: Path | None,
    step_dir: Path,
) -> tuple[dict[str, Any], Path | None]:
    """Invoke one child and return only its compact result plus state path."""
    step_dir.mkdir(parents=True, exist_ok=True)
    result_path = step_dir / "result.json"
    state_path = step_dir / "next_state.json"
    command = [
        sys.executable,
        "-u",
        str(Path(__file__).resolve()),
        "--_checkpoint-child",
        "--input-json",
        str(input_path.resolve()),
        "--checkpoint-prefix",
        str(int(prefix)),
        "--checkpoint-result",
        str(result_path),
        "--checkpoint-next-state",
        str(state_path),
    ]
    if force_full:
        command.append("--checkpoint-force-full")
    if save_next_state:
        command.append("--checkpoint-write-state")
    if state_input_path is not None:
        command.extend(["--checkpoint-state-input", str(state_input_path)])
    started = time.perf_counter()
    child_stdout = ""
    child_stderr = ""
    exit_code: int | None = None
    try:
        completed = subprocess.run(
            command,
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        exit_code = int(completed.returncode)
        child_stdout = str(completed.stdout or "")[-4000:]
        child_stderr = str(completed.stderr or "")[-4000:]
    except Exception as exc:
        child_stderr = f"{type(exc).__name__}: {exc}"

    if result_path.exists():
        try:
            result = _read_json(result_path)
        except Exception as exc:
            result = {
                "status": "failed",
                "failure_category": "child_result_unreadable",
                "error": f"{type(exc).__name__}: {exc}",
            }
    else:
        result = {
            "status": "failed",
            "failure_category": "child_result_missing",
            "error": "checkpoint child produced no result artifact",
        }
    if exit_code not in (None, 0):
        result["status"] = "failed"
        result.setdefault("failure_category", "child_exit_nonzero")
    result.update(
        {
            "child_exit_code": exit_code,
            "parent_elapsed_seconds": round(time.perf_counter() - started, 3),
            "child_stdout_tail": child_stdout,
            "child_stderr_tail": child_stderr,
            "result_artifact": str(result_path),
            "state_artifact": str(state_path),
        }
    )
    usable_state = (
        result.get("status") == "ok"
        and bool(result.get("next_state_serialized"))
        and state_path.exists()
    )
    return result, state_path if usable_state else None


_FULL_FALLBACK_MODES = frozenset(
    {"fallback_full", "full_recompute", "forced_full_recompute"}
)


def _replay_signature_comparison(
    full_result: Mapping[str, Any], candidate_result: Mapping[str, Any]
) -> dict[str, Any]:
    """Classify signature equality without treating a fallback as incremental."""
    full_signature = full_result.get("semantic_signature") or {}
    candidate_signature = candidate_result.get("semantic_signature") or {}
    signature_equal = bool(
        full_result.get("status") == "ok"
        and candidate_result.get("status") == "ok"
        and isinstance(full_signature, Mapping)
        and isinstance(candidate_signature, Mapping)
        and full_signature.get("available")
        and candidate_signature.get("available")
        and full_signature.get("sha256") == candidate_signature.get("sha256")
    )
    update_mode = str(candidate_result.get("update_mode") or "")
    candidate_ok = candidate_result.get("status") == "ok"
    full_ok = full_result.get("status") == "ok"
    true_incremental = bool(
        full_ok
        and candidate_ok
        and update_mode == "incremental"
        and candidate_result.get("requires_full_audit") is not True
    )
    fallback_full = bool(
        full_ok
        and candidate_ok
        and (
            update_mode in _FULL_FALLBACK_MODES
            or (
                candidate_result.get("requires_full_audit") is True
                and update_mode != "incremental"
            )
        )
    )
    return {
        "signature_equal": signature_equal,
        "update_mode": update_mode,
        "true_incremental": true_incremental,
        "fallback_full": fallback_full,
        "true_incremental_parity": bool(true_incremental and signature_equal),
        "fallback_full_equality": bool(fallback_full and signature_equal),
    }


def _incremental_consistency_summary(
    *, true_incremental_count: int, true_incremental_parity_count: int
) -> str:
    if true_incremental_count <= 0:
        return "not_verified_no_true_incremental_samples"
    if true_incremental_parity_count == true_incremental_count:
        return f"verified_for_{true_incremental_count}_true_incremental_samples"
    return (
        "not_verified_true_incremental_mismatch_"
        f"{true_incremental_count - true_incremental_parity_count}"
    )


def _endpoint_fallback_replay(
    *,
    input_path: Path,
    run_dir: Path,
    root_count: int,
) -> dict[str, Any]:
    """Use the minimum authoritative endpoint chain after state transport fails."""
    endpoint_dir = run_dir / "endpoint_fallback"
    first_prefix = MANUAL_DOMAIN[1]
    final_prefix = root_count
    records: dict[str, Any] = {}
    calls = {"cold_full_5717": 0, "incremental_5727": 0, "cold_full_5727": 0}
    print("[endpoint-fallback] cold full @5717 start", flush=True)

    first, first_state = _run_isolated_checkpoint(
        input_path,
        prefix=first_prefix,
        force_full=True,
        save_next_state=True,
        state_input_path=None,
        step_dir=endpoint_dir / f"cold_full_{first_prefix}",
    )
    calls["cold_full_5717"] += 1
    records["cold_full_5717"] = first

    if first_state is not None:
        print("[endpoint-fallback] incremental @5727 start", flush=True)
        incremental, _ = _run_isolated_checkpoint(
            input_path,
            prefix=final_prefix,
            force_full=False,
            save_next_state=False,
            state_input_path=first_state,
            step_dir=endpoint_dir / f"incremental_{final_prefix}",
        )
        calls["incremental_5727"] += 1
    else:
        incremental = {
            "status": "unavailable",
            "failure_category": "state_transport_unavailable_at_5717",
            "error": "cold full @5717 produced no disk-serializable next_state",
        }
    records["incremental_5727"] = incremental

    print("[endpoint-fallback] independent cold full @5727 start", flush=True)
    final_full, _ = _run_isolated_checkpoint(
        input_path,
        prefix=final_prefix,
        force_full=True,
        save_next_state=False,
        state_input_path=None,
        step_dir=endpoint_dir / f"cold_full_{final_prefix}",
    )
    calls["cold_full_5727"] += 1
    records["cold_full_5727"] = final_full

    comparison = _replay_signature_comparison(final_full, incremental)
    signature_equal = bool(comparison["signature_equal"])
    true_incremental = bool(comparison["true_incremental"])
    fallback_full = bool(comparison["fallback_full"])
    true_incremental_parity = bool(comparison["true_incremental_parity"])
    fallback_full_equality = bool(comparison["fallback_full_equality"])
    failures: list[str] = []
    if incremental.get("status") != "ok":
        failures.append(str(incremental.get("failure_category") or "endpoint_incremental_failed"))
    if final_full.get("status") != "ok":
        failures.append("endpoint_cold_full_5727_failed")
    if incremental.get("status") == "ok" and final_full.get("status") == "ok":
        if true_incremental and not signature_equal:
            failures.append("endpoint_incremental_full_semantic_signature_mismatch")
        elif fallback_full and not signature_equal:
            failures.append("endpoint_fallback_full_cold_signature_mismatch")
        elif not true_incremental and not fallback_full:
            failures.append("endpoint_incremental_mode_unclassified")
    true_incremental_count = int(true_incremental)
    fallback_full_count = int(fallback_full)
    return {
        "mode": "endpoint-fallback",
        "status": "degraded" if not failures else "audit_failed",
        "coverage_degraded": True,
        "coverage_note": (
            "Normal labelled checkpoints were abandoned after cross-process next_state "
            "transport failed; only cold full @5717 -> incremental @5727 and independent "
            "cold full @5727 were compared."
        ),
        "failure_categories": list(dict.fromkeys(failures)),
        "calls": calls,
        "endpoints": records,
        "parity": {
            "incremental_5727_vs_cold_full_5727": true_incremental_parity,
            "signature_equal_with_cold_full": signature_equal,
            "true_incremental_sample_count": true_incremental_count,
            "true_incremental_parity_count": int(true_incremental_parity),
            "true_incremental_mismatch_count": int(
                true_incremental and not signature_equal
            ),
            "fallback_full_sample_count": fallback_full_count,
            "fallback_full_equality_count": int(fallback_full_equality),
            "fallback_full_mismatch_count": int(
                fallback_full and not signature_equal
            ),
            # Kept for consumers of the previous artifact schema.  This is
            # deliberately the strict true-incremental count only.
            "semantic_signature_equal_count": int(true_incremental_parity),
            "semantic_signature_mismatch_count": int(
                true_incremental and not signature_equal
            ),
        },
        "manual_json_passed_to_production": False,
        "resource_isolation": {
            "method": "short_lived_subprocess_per_endpoint",
            "parent_retained_full_outcomes": False,
        },
        "temporal_safety": {
            "prefix_input_bounded": True,
            "future_data_leakage": "not_proven_for_upstream_Kline_to_L0",
            "repainting": "not_proven; frozen root-L0 replay only",
            "state_contamination": "only endpoint predecessor state was used; normal chain was abandoned",
            "true_incremental_sample_count": true_incremental_count,
            "true_incremental_parity_count": int(true_incremental_parity),
            "fallback_full_sample_count": fallback_full_count,
            "fallback_full_equality_count": int(fallback_full_equality),
            "incremental_full_consistency": _incremental_consistency_summary(
                true_incremental_count=true_incremental_count,
                true_incremental_parity_count=int(true_incremental_parity),
            ),
        },
    }


def _run_labelled_checkpoints(
    root_rows: Sequence[Mapping[str, Any]],
    manual: Mapping[str, Any],
    annotations: Mapping[str, Mapping[str, Any]],
    *,
    input_path: Path,
    run_dir: Path,
    selected_checkpoints: Sequence[int] | None = None,
) -> dict[str, Any]:
    selected, omitted = _checkpoint_candidates(
        manual,
        annotations,
        max_prefix=len(root_rows),
        selected_checkpoints=selected_checkpoints,
    )
    requested = (
        tuple(int(prefix) for prefix in selected_checkpoints)
        if selected_checkpoints is not None
        else None
    )
    available_prefixes = {
        int(row["prefix"])
        for row in [*selected, *omitted]
        if isinstance(row, Mapping) and row.get("prefix") is not None
    }
    missing_requested = (
        sorted(set(requested).difference(available_prefixes))
        if requested is not None
        else []
    )
    selection_metadata = {
        "selection_mode": "explicit_subset" if requested is not None else "default_bounded",
        "requested_checkpoints": list(requested) if requested is not None else None,
        "missing_requested_checkpoints": missing_requested,
        "bridge_policy": (
            "selected checkpoints are processed in ascending order through one cold seed "
            "and the prior disk next_state; no checkpoint is presented as an independent incremental"
            if requested is not None
            else "default bounded labelled checkpoint selection"
        ),
    }
    if missing_requested:
        return {
            "mode": "labelled-checkpoints-isolated",
            "status": "unavailable",
            "reason": "requested_checkpoints_not_labelled_candidates",
            "selection": selection_metadata,
            "selected_checkpoints": selected,
            "omitted_checkpoints": omitted,
            "selected_checkpoint_count": len(selected),
            "omitted_checkpoint_count": len(omitted),
            "calls": {"seed_force_full": 0, "force_full": 0, "incremental": 0},
            "manual_json_passed_to_production": False,
        }
    if not selected:
        return {
            "mode": "labelled-checkpoints-isolated",
            "status": "unavailable",
            "reason": "no_labelled_prefix_candidates",
            "selection": selection_metadata,
            "selected_checkpoints": [],
            "omitted_checkpoints": omitted,
            "calls": {"seed_force_full": 0, "force_full": 0, "incremental": 0},
            "manual_json_passed_to_production": False,
        }

    selected_prefixes = [int(row["prefix"]) for row in selected]
    seed_prefix = max(1, min(selected_prefixes) - 1)
    replay_rows: list[dict[str, Any]] = []
    previous_state_path: Path | None = None
    failures: list[str] = []
    calls = {"seed_force_full": 0, "force_full": 0, "incremental": 0}
    peak_working_set = 0
    child_exit_codes: Counter[str] = Counter()
    seed_started = time.perf_counter()
    seed_result, previous_state_path = _run_isolated_checkpoint(
        input_path,
        prefix=seed_prefix,
        force_full=True,
        save_next_state=True,
        state_input_path=None,
        step_dir=run_dir / "checkpoint_steps" / "seed",
    )
    calls["seed_force_full"] += 1
    seed_result["parent_elapsed_seconds"] = round(time.perf_counter() - seed_started, 3)
    seed_record = {"prefix": seed_prefix, **seed_result}
    if seed_result.get("child_exit_code") is not None:
        child_exit_codes[str(seed_result.get("child_exit_code"))] += 1
    peak_working_set = max(peak_working_set, int(seed_result.get("peak_working_set_bytes") or 0))
    if previous_state_path is None:
        failures.append("seed_next_state_transport_failed")

    state_transport_failed = previous_state_path is None
    for position, selected_row in enumerate(selected, start=1):
        prefix = int(selected_row["prefix"])
        print(
            f"[labelled-checkpoint {position}/{len(selected)}] prefix={prefix} start",
            flush=True,
        )
        record: dict[str, Any] = {
            "prefix": prefix,
            "sources": list(selected_row.get("sources") or []),
            "force_full": {},
            "incremental": {},
        }
        force_result, _ = _run_isolated_checkpoint(
            input_path,
            prefix=prefix,
            force_full=True,
            save_next_state=False,
            state_input_path=None,
            step_dir=run_dir / "checkpoint_steps" / f"{position:03d}_{prefix}" / "force_full",
        )
        calls["force_full"] += 1
        record["force_full"] = force_result
        if force_result.get("child_exit_code") is not None:
            child_exit_codes[str(force_result.get("child_exit_code"))] += 1
        peak_working_set = max(peak_working_set, int(force_result.get("peak_working_set_bytes") or 0))

        if previous_state_path is None:
            incremental_result = {
                "status": "unavailable",
                "failure_category": "state_transport_unavailable",
                "error": "incremental call skipped because predecessor next_state was unavailable",
            }
            state_transport_failed = True
        else:
            incremental_result, next_state_path = _run_isolated_checkpoint(
                input_path,
                prefix=prefix,
                force_full=False,
                save_next_state=True,
                state_input_path=previous_state_path,
                step_dir=run_dir / "checkpoint_steps" / f"{position:03d}_{prefix}" / "incremental",
            )
            calls["incremental"] += 1
            if incremental_result.get("child_exit_code") is not None:
                child_exit_codes[str(incremental_result.get("child_exit_code"))] += 1
            peak_working_set = max(
                peak_working_set,
                int(incremental_result.get("peak_working_set_bytes") or 0),
            )
            if next_state_path is None:
                state_transport_failed = True
            else:
                previous_state_path = next_state_path
        record["incremental"] = incremental_result

        comparison = _replay_signature_comparison(force_result, incremental_result)
        signature_equal = bool(comparison["signature_equal"])
        true_incremental = bool(comparison["true_incremental"])
        fallback_full = bool(comparison["fallback_full"])
        true_incremental_parity = bool(comparison["true_incremental_parity"])
        fallback_full_equality = bool(comparison["fallback_full_equality"])
        # ``parity_with_cold_full`` remains a strict incremental claim for
        # compatibility.  A fallback result gets its own field and is never
        # counted as incremental parity even when its output equals cold full.
        record["signature_equal_with_cold_full"] = signature_equal
        record["parity_with_cold_full"] = true_incremental_parity
        record["true_incremental_parity"] = true_incremental_parity
        record["fallback_full_equality"] = fallback_full_equality
        record["comparison_mode"] = (
            "true_incremental"
            if true_incremental
            else "fallback_full"
            if fallback_full
            else "unclassified"
        )
        if true_incremental and not signature_equal:
            failures.append(f"semantic_signature_mismatch_at_{prefix}")
        elif fallback_full and not signature_equal:
            failures.append(f"fallback_full_cold_signature_mismatch_at_{prefix}")
        elif not true_incremental and not fallback_full and incremental_result.get("status") == "ok":
            failures.append(f"incremental_mode_unclassified_at_{prefix}")
        if force_result.get("status") != "ok":
            failures.append(f"force_full_failed_at_{prefix}")
        if incremental_result.get("status") != "ok":
            failures.append(
                f"incremental_failed_at_{prefix}:{incremental_result.get('failure_category', 'unknown')}"
            )
        print(
            f"[labelled-checkpoint {position}/{len(selected)}] prefix={prefix} "
            f"exit={incremental_result.get('child_exit_code')} "
            f"true_incremental_parity={true_incremental_parity} "
            f"fallback_full_equality={fallback_full_equality}",
            flush=True,
        )
        replay_rows.append(record)

        # A failed disk state bridge cannot be repaired by retaining an
        # in-memory outcome.  Stop normal replay and use the documented
        # endpoint fallback instead.
        if state_transport_failed:
            failures.append(f"state_transport_failed_at_{prefix}")
            break

    true_incremental_count = sum(
        str(row.get("comparison_mode") or "") == "true_incremental"
        for row in replay_rows
    )
    true_incremental_parity_count = sum(
        bool(row.get("true_incremental_parity")) for row in replay_rows
    )
    fallback_count = sum(
        str(row.get("comparison_mode") or "") == "fallback_full"
        for row in replay_rows
    )
    fallback_equality_count = sum(
        bool(row.get("fallback_full_equality")) for row in replay_rows
    )
    true_incremental_mismatch_count = (
        true_incremental_count - true_incremental_parity_count
    )
    fallback_mismatch_count = fallback_count - fallback_equality_count
    if state_transport_failed:
        endpoint = _endpoint_fallback_replay(
            input_path=input_path,
            run_dir=run_dir,
            root_count=len(root_rows),
        )
        return {
            "mode": "labelled-checkpoints-isolated",
            "status": "degraded",
            "coverage_degraded": True,
            "selection": selection_metadata,
            "failure_categories": list(dict.fromkeys(failures)),
            "seed": seed_record,
            "selected_checkpoints": selected,
            "omitted_checkpoints": omitted,
            "selected_checkpoint_count": len(selected),
            "omitted_checkpoint_count": len(omitted),
            "completed_normal_checkpoint_count": len(replay_rows),
            "calls": {
                **calls,
                "expected_force_full": len(selected),
                "expected_incremental": len(selected),
            },
            "parity": {
                "true_incremental_sample_count": true_incremental_count,
                "true_incremental_parity_count": true_incremental_parity_count,
                "true_incremental_mismatch_count": true_incremental_mismatch_count,
                "fallback_full_sample_count": fallback_count,
                "fallback_full_equality_count": fallback_equality_count,
                "fallback_full_mismatch_count": fallback_mismatch_count,
                "semantic_signature_equal_count": true_incremental_parity_count,
                "semantic_signature_mismatch_count": true_incremental_mismatch_count,
                "fallback_incremental_count": fallback_count,
            },
            "replays": replay_rows,
            "endpoint_fallback": endpoint,
            "resource_isolation": {
                "method": "short_lived_subprocess_per_checkpoint",
                "state_transport": "disk_json_next_state",
                "parent_retained_full_outcomes": False,
                "peak_child_working_set_bytes": peak_working_set or None,
                "child_exit_code_counts": dict(sorted(child_exit_codes.items())),
            },
            "manual_json_passed_to_production": False,
            "temporal_safety": {
                "prefix_input_bounded": True,
                "future_data_leakage": "not_proven_for_upstream_Kline_to_L0",
                "repainting": "not_proven; frozen root-L0 replay only",
                "state_contamination": "normal chain stopped at transport failure; endpoint chain recorded separately",
                "true_incremental_sample_count": true_incremental_count,
                "true_incremental_parity_count": true_incremental_parity_count,
                "fallback_full_sample_count": fallback_count,
                "fallback_full_equality_count": fallback_equality_count,
                "incremental_full_consistency": _incremental_consistency_summary(
                    true_incremental_count=true_incremental_count,
                    true_incremental_parity_count=true_incremental_parity_count,
                ),
            },
        }

    status = "passed" if not failures else "audit_failed"
    return {
        "mode": "labelled-checkpoints-isolated",
        "status": status,
        "coverage_degraded": False,
        "selection": selection_metadata,
        "failure_categories": list(dict.fromkeys(failures)),
        "seed": seed_record,
        "selected_checkpoints": selected,
        "omitted_checkpoints": omitted,
        "selected_checkpoint_count": len(selected),
        "omitted_checkpoint_count": len(omitted),
        "completed_normal_checkpoint_count": len(replay_rows),
        "calls": {
            **calls,
            "expected_force_full": len(selected),
            "expected_incremental": len(selected),
        },
        "parity": {
            "true_incremental_sample_count": true_incremental_count,
            "true_incremental_parity_count": true_incremental_parity_count,
            "true_incremental_mismatch_count": true_incremental_mismatch_count,
            "fallback_full_sample_count": fallback_count,
            "fallback_full_equality_count": fallback_equality_count,
            "fallback_full_mismatch_count": fallback_mismatch_count,
            "semantic_signature_equal_count": true_incremental_parity_count,
            "semantic_signature_mismatch_count": true_incremental_mismatch_count,
            "fallback_incremental_count": fallback_count,
            "all_selected_signature_comparisons_equal": all(
                bool(row.get("signature_equal_with_cold_full"))
                for row in replay_rows
            ),
            "all_true_incremental_signatures_equal": bool(
                true_incremental_count > 0
                and true_incremental_parity_count == true_incremental_count
            ),
            # Compatibility alias deliberately scoped to true incremental
            # calls; fallback equality never turns it into a positive result.
            "all_selected_signatures_equal": bool(
                true_incremental_count > 0
                and true_incremental_parity_count == true_incremental_count
            ),
            "all_calls_incremental_without_fallback": fallback_count == 0,
        },
        "replays": replay_rows,
        "resource_isolation": {
            "method": "short_lived_subprocess_per_checkpoint",
            "state_transport": "disk_json_next_state",
            "parent_retained_full_outcomes": False,
            "peak_child_working_set_bytes": peak_working_set or None,
            "child_exit_code_counts": dict(sorted(child_exit_codes.items())),
        },
        "manual_json_passed_to_production": False,
        "temporal_safety": {
            "prefix_input_bounded": True,
            "future_data_leakage": "not_proven_for_upstream_Kline_to_L0",
            "repainting": "not_proven; frozen root-L0 replay only",
            "state_contamination": "incremental predecessor chain used; see per-prefix state",
            "true_incremental_sample_count": true_incremental_count,
            "true_incremental_parity_count": true_incremental_parity_count,
            "fallback_full_sample_count": fallback_count,
            "fallback_full_equality_count": fallback_equality_count,
            "incremental_full_consistency": _incremental_consistency_summary(
                true_incremental_count=true_incremental_count,
                true_incremental_parity_count=true_incremental_parity_count,
            ),
        },
    }


def _build_analysis_payload(
    outcome: Mapping[str, Any], *, expected_input_count: int
) -> dict[str, Any]:
    level, payload = _l0_entry(outcome)
    segments = []
    for row in payload.get("segments") or []:
        if not isinstance(row, Mapping):
            continue
        idx = int(row.get("idx"))
        segments.append(
            {
                **dict(row),
                "global_idx": idx,
                "local_idx": idx,
                "idx": idx,
            }
        )
    if len(segments) != expected_input_count:
        raise AuditFailure("cannot build manual comparison payload from production L0")
    units: list[dict[str, Any]] = []
    for row in payload.get("final_units") or []:
        if not isinstance(row, Mapping):
            continue
        unit = dict(row)
        range_value = _range_from_unit(unit)
        if range_value is None:
            continue
        unit["global_start"], unit["global_end"] = range_value
        unit["global_indices"] = [
            int(value) for value in unit.get("segment_indices") or range(range_value[0], range_value[1] + 1)
        ]
        unit["length"] = len(unit["global_indices"])
        units.append(unit)
    return {
        "schema_version": outcome.get("report", {}).get("schema_version"),
        "l0": segments,
        "units": units,
        "final_assembly_repairs": [
            dict(row)
            for row in payload.get("final_assembly_repairs") or []
            if isinstance(row, Mapping)
        ],
        "repair_events": [
            dict(row)
            for row in payload.get("final_assembly_repairs") or []
            if isinstance(row, Mapping)
        ],
    }


def _manual_compare(
    manual_payload: Mapping[str, Any],
    outcome: Mapping[str, Any],
    *,
    manual_path: Path,
    input_path: Path,
    structural: Mapping[str, Any],
    expected_input_count: int,
) -> dict[str, Any]:
    normalised, _ = _normalize_manual_source(manual_path)
    direct = _manual_boundary_comparison(normalised, structural)
    result: dict[str, Any] = {
        "normalization": normalised,
        "direct_boundary_comparison": direct,
        "boundary_strata": _boundary_strata(normalised, direct),
        "analyzer": {"status": "not_run"},
    }
    try:
        from scripts.audit.analyze_l0_manual_gold_partition import (  # noqa: PLC0415
            analyze,
        )

        analysis_payload = _build_analysis_payload(
            outcome, expected_input_count=expected_input_count
        )
        comparison = analyze(
            manual_payload,
            analysis_payload,
            manual_path=manual_path,
            html_path=input_path,
            domain_start=MANUAL_DOMAIN[0],
            domain_end=MANUAL_DOMAIN[1],
            train_start=MANUAL_DOMAIN[0],
            train_end=MANUAL_DOMAIN[1],
            holdout_start=MANUAL_DOMAIN[1] + 1,
            low_confidence_ranges=((5634, 5639),),
        )
        all_comparison = (comparison.get("comparisons") or {}).get("all")
        result["analyzer"] = {
            "status": "available" if isinstance(all_comparison, Mapping) else "unavailable",
            "schema_version": comparison.get("schema_version"),
            "manual_summary": comparison.get("manual_summary"),
            "comparison_all": all_comparison,
        }
    except Exception as exc:
        result["analyzer"] = {
            "status": "unavailable",
            "error": f"{type(exc).__name__}: {exc}",
        }
    return result


def _build_failure_report(
    *,
    status: str,
    error: str,
    started_at: float,
    run_dir: Path,
    official_algorithm_hash: str | None,
    source_manifest: Mapping[str, Any] | None,
    git_info: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "production_eligible": False,
        "error": error,
        "run": {
            "output_dir": str(run_dir),
            "elapsed_seconds": round(time.perf_counter() - started_at, 3),
            "official_algorithm_hash": official_algorithm_hash,
        },
        "source_manifest": dict(source_manifest or {}),
        "git": dict(git_info),
        "temporal_safety": {
            "future_data_leakage": "not_proven",
            "repainting": "not_proven",
            "temporal_alignment": "not_proven",
            "state_contamination": "not_proven",
            "incremental_full_consistency": "not_run",
            "upstream_kline_to_l0_causality": "not_proven",
        },
    }


def _audit_adapter_sha256() -> str:
    """Hash this adapter so reruns never collide with an older audit layout."""
    return _sha256_file(Path(__file__).resolve())


def run_audit(
    *,
    input_path: Path = DEFAULT_INPUT,
    manual_path: Path = DEFAULT_MANUAL,
    conflict_path: Path = DEFAULT_CONFLICT,
    independence_path: Path = DEFAULT_INDEPENDENCE,
    role_residual_path: Path = DEFAULT_ROLE_RESIDUAL,
    neutral_path: Path = DEFAULT_NEUTRAL,
    output_root: Path = DEFAULT_OUTPUT_ROOT,
    prefix_mode: str = "none",
    selected_checkpoints: Sequence[int] | None = None,
) -> tuple[dict[str, Any], Path, int]:
    started_at = time.perf_counter()
    try:
        _, sidepath_hash = _production_entry()
        official_hash = str(sidepath_hash())
    except Exception as exc:
        raise AuditFailure(f"cannot resolve official algorithm hash: {type(exc).__name__}: {exc}") from exc
    digest_token = official_hash.split(":", 1)[-1]
    audit_adapter_sha256 = _audit_adapter_sha256()
    run_token = f"{digest_token}_audit_{audit_adapter_sha256[:16]}"
    run_dir = Path(output_root) / run_token
    run_dir.parent.mkdir(parents=True, exist_ok=True)
    try:
        run_dir.mkdir()
    except FileExistsError as exc:
        raise AuditFailure(
            f"refusing to overwrite existing current-hash audit directory: {run_dir}"
        ) from exc

    git_info = _git_info()
    source_manifest = _source_manifest(official_hash)
    _write_new(
        run_dir / "run_started.json",
        {
            "schema_version": SCHEMA_VERSION,
            "status": "running",
            "started_at_epoch": time.time(),
            "official_algorithm_hash": official_hash,
            "audit_adapter_sha256": audit_adapter_sha256,
            "run_token": run_token,
            "input_path": str(input_path),
            "manual_paths_loaded": False,
            "git": git_info,
        },
    )
    _write_new(run_dir / "source_manifest.json", source_manifest)

    # The cold replay is evidence, not a way to discover a broken audit
    # binding.  Refuse to execute it when the source manifest cannot reproduce
    # the production revision or has a missing/omitted hash input.
    hash_coverage_warnings = list(source_manifest.get("hash_coverage_warnings") or [])
    if hash_coverage_warnings:
        failure = _build_failure_report(
            status="failed_before_cold_full",
            error="source_manifest_not_proven:" + ",".join(hash_coverage_warnings),
            started_at=started_at,
            run_dir=run_dir,
            official_algorithm_hash=official_hash,
            source_manifest=source_manifest,
            git_info=git_info,
        )
        _write_new(run_dir / "audit_failure.json", failure)
        print(
            json.dumps(
                {
                    "status": failure["status"],
                    "output_dir": str(run_dir),
                    "error": failure["error"],
                },
                ensure_ascii=False,
            )
        )
        return failure, run_dir, 1

    # ---- Cold full production call.  No manual file is opened above this line. ----
    try:
        root_rows, input_facts = _load_root_rows(Path(input_path))
        _write_new(run_dir / "input_manifest.json", input_facts)
        cold_started = time.perf_counter()
        cold_outcome = _call_production(root_rows, previous_state=None, force_full=True)
        cold_elapsed = round(time.perf_counter() - cold_started, 3)
        # Persist the complete cold result before opening any human JSON.
        _write_new(run_dir / "cold_full_outcome.json", cold_outcome)
        cold_structural, cold_projection = _audit_l0_structure(
            cold_outcome, expected_input_count=len(root_rows)
        )
        _write_new(
            run_dir / "cold_full_summary.json",
            {
                "status": "complete",
                "elapsed_seconds": cold_elapsed,
                "update_mode": cold_outcome.get("update_mode"),
                "requires_full_audit": cold_outcome.get("requires_full_audit"),
                "semantic_signature": _semantic_signature(cold_outcome),
                "structure": cold_structural,
                "l0_to_l1": cold_projection,
            },
        )
    except Exception as exc:
        failure = _build_failure_report(
            status="failed_before_manual_load",
            error=f"{type(exc).__name__}: {exc}",
            started_at=started_at,
            run_dir=run_dir,
            official_algorithm_hash=official_hash,
            source_manifest=source_manifest,
            git_info=git_info,
        )
        _write_new(run_dir / "audit_failure.json", failure)
        print(json.dumps({"status": failure["status"], "output_dir": str(run_dir), "error": failure["error"]}, ensure_ascii=False))
        return failure, run_dir, 1

    # ---- Human files are opened only after cold_full_outcome is persisted. ----
    annotation_paths = {
        "conflict": Path(conflict_path),
        "independence": Path(independence_path),
        "role_residual": Path(role_residual_path),
        "neutral": Path(neutral_path),
    }
    manual_loaded_at = time.time()
    try:
        manual_normalized, manual_payload = _normalize_manual_source(Path(manual_path))
        annotations = {
            name: _read_json(path) if path.exists() else {}
            for name, path in annotation_paths.items()
        }
        human_manifest = _load_annotation_manifest(
            {"manual": Path(manual_path), **annotation_paths}
        )
        manual_compare = _manual_compare(
            manual_payload,
            cold_outcome,
            manual_path=Path(manual_path),
            input_path=Path(input_path),
            structural=cold_structural,
            expected_input_count=len(root_rows),
        )
        human_summary = _annotation_summary(
            conflict=annotations.get("conflict") or {},
            independence=annotations.get("independence") or {},
            role_residual=annotations.get("role_residual") or {},
            neutral=annotations.get("neutral") or {},
        )
        _write_new(
            run_dir / "human_input_manifest.json",
            {
                "loaded_after_cold_full": True,
                "loaded_at_epoch": manual_loaded_at,
                "files": human_manifest,
                "manual_normalization_sha256": _sha256_value(manual_normalized),
            },
        )
        _write_new(run_dir / "manual_comparison.json", manual_compare)
    except Exception as exc:
        failure = _build_failure_report(
            status="failed_after_cold_full_before_human_audit",
            error=f"{type(exc).__name__}: {exc}",
            started_at=started_at,
            run_dir=run_dir,
            official_algorithm_hash=official_hash,
            source_manifest=source_manifest,
            git_info=git_info,
        )
        failure["cold_full_artifact"] = str(run_dir / "cold_full_outcome.json")
        _write_new(run_dir / "audit_failure.json", failure)
        print(json.dumps({"status": failure["status"], "output_dir": str(run_dir), "error": failure["error"]}, ensure_ascii=False))
        return failure, run_dir, 1

    prefix_report: dict[str, Any] = {
        "mode": "disabled",
        "status": "not_run",
        "manual_json_passed_to_production": False,
    }
    if str(prefix_mode) == "labelled-checkpoints":
        prefix_report = _run_labelled_checkpoints(
            root_rows,
            manual_normalized,
            annotations,
            input_path=Path(input_path),
            run_dir=run_dir,
            selected_checkpoints=selected_checkpoints,
        )
        _write_new(run_dir / "labelled_checkpoint_replay.json", prefix_report)
    elif str(prefix_mode) not in {"none", ""}:
        prefix_report = {
            "mode": str(prefix_mode),
            "status": "unavailable",
            "reason": "unsupported_prefix_mode",
            "manual_json_passed_to_production": False,
        }

    structural_pass = bool(cold_structural.get("overall_pass"))
    comparison_status = str((manual_compare.get("analyzer") or {}).get("status") or "")
    direct_comparison = manual_compare.get("direct_boundary_comparison") or {}
    manual_data_pass = bool(
        manual_normalized.get("coverage", {}).get("effective_ranges_continuous")
        and manual_normalized.get("odd_ge3", {}).get("all_included_rows_pass")
    )
    prefix_pass = prefix_report.get("status") in {"not_run", "passed"}
    prefix_parity = prefix_report.get("parity")
    prefix_parity = prefix_parity if isinstance(prefix_parity, Mapping) else {}
    prefix_temporal = prefix_report.get("temporal_safety")
    prefix_temporal = prefix_temporal if isinstance(prefix_temporal, Mapping) else {}
    true_incremental_sample_count = int(
        prefix_parity.get("true_incremental_sample_count") or 0
    )
    true_incremental_parity_count = int(
        prefix_parity.get("true_incremental_parity_count") or 0
    )
    fallback_full_sample_count = int(
        prefix_parity.get("fallback_full_sample_count") or 0
    )
    fallback_full_equality_count = int(
        prefix_parity.get("fallback_full_equality_count") or 0
    )
    incremental_full_consistency = prefix_temporal.get(
        "incremental_full_consistency"
    )
    if not incremental_full_consistency:
        incremental_full_consistency = (
            "not_run"
            if prefix_report.get("status") == "not_run"
            else _incremental_consistency_summary(
                true_incremental_count=true_incremental_sample_count,
                true_incremental_parity_count=true_incremental_parity_count,
            )
        )
    final_status = "passed" if structural_pass and manual_data_pass and prefix_pass else "audit_failed"
    report = {
        "schema_version": SCHEMA_VERSION,
        "status": final_status,
        "production_eligible": False,
        "run": {
            "output_dir": str(run_dir),
            "official_algorithm_hash": official_hash,
            "audit_adapter_sha256": audit_adapter_sha256,
            "run_token": run_token,
            "elapsed_seconds": round(time.perf_counter() - started_at, 3),
            "cold_full_elapsed_seconds": cold_elapsed,
            "cold_full_completed_before_manual_load": True,
            "manual_loaded_at_epoch": manual_loaded_at,
            "prefix_mode": str(prefix_mode),
            "selected_checkpoints": (
                [int(prefix) for prefix in selected_checkpoints]
                if selected_checkpoints is not None
                else None
            ),
        },
        "git": git_info,
        "source_manifest": source_manifest,
        "input": input_facts,
        "human_inputs": human_manifest,
        "cold_full": {
            "artifact": str(run_dir / "cold_full_outcome.json"),
            "summary_artifact": str(run_dir / "cold_full_summary.json"),
            "update_mode": cold_outcome.get("update_mode"),
            "requires_full_audit": cold_outcome.get("requires_full_audit"),
            "semantic_signature": _semantic_signature(cold_outcome),
            "structure": cold_structural,
            "l0_to_l1": cold_projection,
        },
        "manual_1500": {
            "comparison_artifact": str(run_dir / "manual_comparison.json"),
            "normalization": manual_compare.get("normalization"),
            "boundary_comparison": direct_comparison,
            "boundary_strata": manual_compare.get("boundary_strata"),
            "analyzer": manual_compare.get("analyzer"),
            "exact_range_and_boundary_pm1_pm2": {
                "exact_range_count": direct_comparison.get("exact_range_count"),
                "boundary_exact_count": direct_comparison.get("boundary_exact_count"),
                "boundary_plus_minus_1_count": direct_comparison.get("boundary_plus_minus_1_count"),
                "boundary_plus_minus_2_count": direct_comparison.get("boundary_plus_minus_2_count"),
                "analyzer_status": comparison_status,
            },
        },
        "annotations": human_summary,
        "labelled_checkpoint_replay": prefix_report,
        "hash_coverage_warnings": source_manifest.get("hash_coverage_warnings") or [],
        "temporal_safety": {
            "future_data_leakage": "not_proven_for_upstream_Kline_to_L0; root L0 is frozen input",
            "repainting": "not_proven; cold full snapshot plus selected prefix replay",
            "temporal_alignment": "root L0 normalized in source order to one-based indices",
            "state_contamination": "cold full uses no previous state; incremental uses only prior production next_state",
            "true_incremental_sample_count": true_incremental_sample_count,
            "true_incremental_parity_count": true_incremental_parity_count,
            "fallback_full_sample_count": fallback_full_sample_count,
            "fallback_full_equality_count": fallback_full_equality_count,
            "incremental_full_consistency": incremental_full_consistency,
            "upstream_kline_to_l0_causality": "not_proven by this audit",
            "manual_labels_attached_after_feature_generation": True,
            "manual_json_passed_to_production": False,
        },
        "quality_gate": {
            "cold_structural_pass": structural_pass,
            "manual_normalization_pass": manual_data_pass,
            "prefix_replay_pass_or_not_run": prefix_pass,
            "overall_pass": final_status == "passed",
            "audit_failures_are_preserved": True,
        },
    }
    _write_new(run_dir / "audit_report.json", report)
    _write_new(
        run_dir / "audit_complete.json",
        {
            "schema_version": SCHEMA_VERSION,
            "status": final_status,
            "completed_at_epoch": time.time(),
            "elapsed_seconds": report["run"]["elapsed_seconds"],
            "audit_report": str(run_dir / "audit_report.json"),
            "cold_full_artifact": str(run_dir / "cold_full_outcome.json"),
        },
    )
    print(
        json.dumps(
            {
                "status": final_status,
                "output_dir": str(run_dir),
                "elapsed_seconds": report["run"]["elapsed_seconds"],
                "cold_full_elapsed_seconds": cold_elapsed,
                "manual_effective_rows": manual_normalized.get("included_row_count"),
                "walk_count": cold_structural.get("walk_count"),
                "manual_exact_range_count": direct_comparison.get("exact_range_count"),
                "manual_boundary_within_pm2": direct_comparison.get("boundary_within_plus_minus_2_count"),
                "checkpoint_status": prefix_report.get("status"),
                "hash_coverage_warnings": source_manifest.get("hash_coverage_warnings") or [],
            },
            ensure_ascii=False,
        )
    )
    return report, run_dir, 0 if final_status == "passed" else 2


def self_check() -> dict[str, Any]:
    """Cheap setup check; it intentionally does not load manual JSON."""
    checks: dict[str, Any] = {}
    errors: list[str] = []
    try:
        _, sidepath_hash = _production_entry()
        official_hash = str(sidepath_hash())
        checks["official_algorithm_hash"] = official_hash
        manifest = _source_manifest(official_hash)
        checks["source_manifest"] = manifest
        if manifest.get("hash_coverage_warnings"):
            checks["hash_coverage_warnings"] = manifest["hash_coverage_warnings"]
    except Exception as exc:
        errors.append(f"algorithm_import:{type(exc).__name__}:{exc}")
    checks["input_exists"] = DEFAULT_INPUT.exists()
    checks["manual_path_exists_without_loading"] = DEFAULT_MANUAL.exists()
    checks["output_root"] = str(DEFAULT_OUTPUT_ROOT)
    checks["manual_load_performed"] = False
    if not checks["input_exists"]:
        errors.append("default_input_missing")
    if not checks["manual_path_exists_without_loading"]:
        errors.append("default_manual_missing")
    checks["git"] = _git_info()
    checks["pass"] = not errors
    checks["errors"] = errors
    return checks


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-json", "--input", dest="input_path", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--manual", "--manual-json", dest="manual_path", type=Path, default=DEFAULT_MANUAL)
    parser.add_argument("--conflict-review", type=Path, default=DEFAULT_CONFLICT)
    parser.add_argument("--independence-annotations", type=Path, default=DEFAULT_INDEPENDENCE)
    parser.add_argument("--role-residual-annotations", type=Path, default=DEFAULT_ROLE_RESIDUAL)
    parser.add_argument("--neutral-annotations", type=Path, default=DEFAULT_NEUTRAL)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument(
        "--prefix-mode",
        choices=("none", "labelled-checkpoints"),
        default="none",
        help="optional prefix replay mode; labelled-checkpoints loads human labels only after cold full",
    )
    parser.add_argument(
        "--selected-checkpoints",
        default=None,
        help=(
            "optional comma-separated labelled checkpoint prefixes; when supplied, "
            "only these targets are reported and processed through one sequential state chain"
        ),
    )
    parser.add_argument("--self-check", action="store_true", help="check setup without running production or reading manual JSON")
    parser.add_argument("--_checkpoint-child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--checkpoint-prefix", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--checkpoint-result", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--checkpoint-next-state", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--checkpoint-state-input", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--checkpoint-force-full", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--checkpoint-write-state", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args._checkpoint_child:
        if (
            args.checkpoint_prefix is None
            or args.checkpoint_result is None
            or args.checkpoint_next_state is None
        ):
            print(
                json.dumps(
                    {"status": "checkpoint_child_invalid_arguments"},
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 1
        return _checkpoint_child_main(args)
    try:
        selected_checkpoints = _parse_selected_checkpoints(args.selected_checkpoints)
    except AuditFailure as exc:
        print(
            json.dumps(
                {"status": "invalid_selected_checkpoints", "error": str(exc)},
                ensure_ascii=False,
            )
        )
        return 1
    if args.self_check:
        result = self_check()
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("pass") else 1
    try:
        _, _, status = run_audit(
            input_path=args.input_path,
            manual_path=args.manual_path,
            conflict_path=args.conflict_review,
            independence_path=args.independence_annotations,
            role_residual_path=args.role_residual_annotations,
            neutral_path=args.neutral_annotations,
            output_root=args.output_root,
            prefix_mode=args.prefix_mode,
            selected_checkpoints=selected_checkpoints,
        )
        return status
    except Exception as exc:
        # A failure before the hash directory can be created has no safe place
        # to write an artifact.  Print a machine-readable terminal status.
        print(
            json.dumps(
                {"status": "failed_before_artifact_directory", "error": f"{type(exc).__name__}: {exc}"},
                ensure_ascii=False,
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
