"""Bounded causal candidate-window pilot for XAUUSD 1M BSP replay.

This V8 script is a selector/orchestrator, not another BSP engine. Final official
artifacts are used only to choose a small audit window. The replay process is
fed K-lines plus a closure sentinel and its causal report is the sole pilot
evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import random
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
CORE = ROOT / "rust_core"
REPLAY_SCRIPT = SCRIPTS / "audit" / "replay_bsp_online_prefixes.py"
DEFAULT_DATA_DIR = ROOT / "artifacts" / "mt5_sync" / "XAUUSD_KL_TYPE_K_1M"
DEFAULT_RUNNER = CORE / "target" / "release" / "seg_runner.exe"
SUPPORTED_CODES = frozenset({"1B", "1S", "2B", "2S"})
REPLAY_BARS = 39
TARGET_PREFIX = 25
MAX_L0_SELECTION = 500
MAX_WINDOWS = 2
MAX_WARMUP = 12000
DEFAULT_BUDGET_SECONDS = 120.0

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def _parse_time(value: Any) -> datetime | None:
    text = str(value or "").strip().replace("T", " ").replace("Z", "")
    if not text:
        return None
    for candidate in (text, text[:19]):
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y.%m.%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
            try:
                return datetime.strptime(candidate, fmt)
            except ValueError:
                pass
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _canonical_time(value: Any) -> str:
    parsed = _parse_time(value)
    return parsed.strftime("%Y-%m-%d %H:%M:%S") if parsed else ""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _segments(payload: Any, *, level: str = "") -> list[dict[str, Any]]:
    if isinstance(payload, Mapping):
        direct = payload.get("segments")
        if isinstance(direct, list):
            return [dict(row) for row in direct if isinstance(row, Mapping)]
        levels = payload.get("levels")
        if isinstance(levels, Mapping) and isinstance(levels.get(level), Mapping):
            return _segments(levels[level], level=level)
    if isinstance(payload, Sequence) and not isinstance(payload, (str, bytes, bytearray)):
        return [dict(row) for row in payload if isinstance(row, Mapping)]
    return []


def _revision(payload: Any) -> str:
    if not isinstance(payload, Mapping):
        return ""
    for key in ("revision", "l0_revision", "level_revision", "center_revision", "generation_revision"):
        if payload.get(key):
            return str(payload[key])
    manifest = payload.get("manifest")
    return str(manifest.get("revision") or "") if isinstance(manifest, Mapping) else ""


def _event_roots(event: Mapping[str, Any]) -> list[int]:
    critical = event.get("critical_leg")
    values = critical.get("root_l0_segment_indices") or critical.get("root_l0_range") or [] if isinstance(critical, Mapping) else []
    roots: list[int] = []
    if isinstance(values, Sequence) and not isinstance(values, (str, bytes, bytearray)):
        for value in values:
            try:
                roots.append(int(value))
            except (TypeError, ValueError):
                pass
    if not roots:
        for key in ("marker_root_l0_idx", "as_of_root_l0_idx"):
            try:
                value = int(event.get(key))
            except (TypeError, ValueError):
                continue
            if value >= 0:
                roots.append(value)
                break
    return sorted(set(roots))


def _event_time(event: Mapping[str, Any]) -> str:
    return _canonical_time(event.get("event_time") or event.get("structure_time"))


def _compact_event(event: Mapping[str, Any]) -> dict[str, Any]:
    anchor = event.get("anchor_first_event")
    anchor_ref = dict(anchor) if isinstance(anchor, Mapping) else {}
    return {
        "event_id": str(event.get("event_id") or ""),
        "event_revision": str(event.get("event_revision") or ""),
        "bsp_code": str(event.get("bsp_code") or ""),
        "bsp_family": str(event.get("bsp_family") or ""),
        "event_time": _event_time(event),
        "critical_root_l0_segment_indices": _event_roots(event),
        "anchor_event_id": str(anchor_ref.get("event_id") or ""),
        "anchor_event_revision": str(anchor_ref.get("event_revision") or ""),
        "selection_source": "NON_CAUSAL_WINDOW_SELECTION_ONLY",
    }


def load_selection_inputs(
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    klines_path: Path | None = None,
    bsp_events_path: Path | None = None,
    l0_path: Path | None = None,
    l1_path: Path | None = None,
    centers_path: Path | None = None,
    symbol: str = "XAUUSD",
    base_level: str = "1M",
) -> dict[str, Any]:
    """Load final artifacts for selection and record immutable source facts."""
    if str(symbol).strip().upper() != "XAUUSD":
        raise ValueError("candidate-window pilot is hard-limited to XAUUSD")
    if str(base_level).strip().upper() != "1M":
        raise ValueError("candidate-window pilot is hard-limited to 1M")
    data_dir = Path(data_dir)
    prefix = "XAUUSD_KL_TYPE_K_1M"
    paths = {
        "klines": Path(klines_path or data_dir / f"{prefix}_combined_klines.json"),
        "bsp_events": Path(bsp_events_path or data_dir / f"{prefix}_bsp_events.json"),
        "l0": Path(l0_path or data_dir / f"{prefix}_L0.json"),
        "l1": Path(l1_path or data_dir / f"{prefix}_L1.json"),
        "centers": Path(centers_path or data_dir / f"{prefix}_L0_to_L4_full.json"),
    }
    missing = [name for name, path in paths.items() if not path.is_file()]
    if missing:
        raise FileNotFoundError(", ".join(f"{name}:{paths[name]}" for name in missing))
    payloads = {name: _load_json(path) for name, path in paths.items()}
    source_facts: dict[str, Any] = {}
    for name, path in paths.items():
        payload = payloads[name]
        facts: dict[str, Any] = {"path": str(path.resolve()), "sha256": _sha256_file(path), "revision": _revision(payload)}
        if name == "klines":
            rows = payload.get("rows") if isinstance(payload, Mapping) else payload
            facts["row_count"] = len(rows) if isinstance(rows, list) else 0
        elif name == "bsp_events":
            events = list(payload.get("events") or []) + list(payload.get("historical_morphology_events") or []) if isinstance(payload, Mapping) else []
            facts["event_count"] = len([row for row in events if isinstance(row, Mapping)])
        elif name in {"l0", "l1"}:
            facts["segment_count"] = len(_segments(payload, level=name.upper()))
        else:
            direct = payload.get("centers") if isinstance(payload, Mapping) else None
            by_level = payload.get("centers_by_level") if isinstance(payload, Mapping) else None
            if isinstance(direct, list):
                facts["center_count"] = len(direct)
            elif isinstance(by_level, Mapping):
                facts["center_count"] = sum(
                    len(value.get("centers") or [])
                    if isinstance(value, Mapping)
                    else len(value)
                    if isinstance(value, list)
                    else 0
                    for value in by_level.values()
                )
            else:
                facts["center_count"] = 0
        source_facts[name] = facts
    from replay_bsp_online_prefixes import _load_klines

    rows = _load_klines(paths["klines"])
    l0_segments = _segments(payloads["l0"], level="L0")
    l1_segments = _segments(payloads["l1"], level="L1")
    if not l0_segments or not l1_segments:
        raise ValueError("official L0 and L1 segment artifacts must be non-empty")
    final_events: list[dict[str, Any]] = []
    if isinstance(payloads["bsp_events"], Mapping):
        for key in ("events", "historical_morphology_events"):
            final_events.extend(dict(row) for row in (payloads["bsp_events"].get(key) or []) if isinstance(row, Mapping))
    return {
        "symbol": "XAUUSD", "base_level": "1M", "paths": {name: str(path.resolve()) for name, path in paths.items()},
        "source_facts": source_facts, "kline_rows": rows, "l0_segments": l0_segments,
        "l1_segments": l1_segments, "centers_payload": payloads["centers"], "final_events": final_events,
    }


def _event_row_index(event: Mapping[str, Any], time_index: Mapping[str, int]) -> int | None:
    for value in (event.get("event_time"), event.get("structure_time")):
        canonical = _canonical_time(value)
        if canonical and canonical in time_index:
            return int(time_index[canonical])
    return None


def _window_bounds(*, target_row_index: int, total_rows: int, warmup_bars: int, replay_bars: int, target_prefix: int) -> tuple[int, int] | None:
    start = int(target_row_index) - (int(warmup_bars) + int(target_prefix) - 1)
    end = start + int(warmup_bars) + int(replay_bars) - 1
    return (start, end) if start >= 0 and end < int(total_rows) else None


def _window_overlaps(candidate: Mapping[str, Any], selected: Sequence[Mapping[str, Any]]) -> bool:
    start, end = int(candidate["start_row_index"]), int(candidate["end_row_index"])
    return any(start <= int(row["end_row_index"]) and int(row["start_row_index"]) <= end for row in selected)


def select_candidate_windows(
    *,
    l0_segments: Sequence[Mapping[str, Any]],
    final_events: Sequence[Mapping[str, Any]],
    kline_rows: Sequence[Mapping[str, Any]],
    max_windows: int = MAX_WINDOWS,
    warmup_bars: int = MAX_WARMUP,
    replay_bars: int = REPLAY_BARS,
    target_prefix: int = TARGET_PREFIX,
    recent_l0_limit: int = MAX_L0_SELECTION,
    random_seed: int = 17,
) -> dict[str, Any]:
    """Select at most two windows; final history is never replay evidence."""
    max_windows, warmup_bars = min(MAX_WINDOWS, max(0, int(max_windows))), min(MAX_WARMUP, max(1, int(warmup_bars)))
    replay_bars, target_prefix = min(REPLAY_BARS, max(1, int(replay_bars))), max(1, min(int(target_prefix), int(replay_bars)))
    recent_l0_limit = min(MAX_L0_SELECTION, max(1, int(recent_l0_limit)))
    rows = [dict(row) for row in kline_rows if isinstance(row, Mapping)]
    time_index = {_canonical_time(row.get("time") or row.get("datetime") or row.get("timestamp")): index for index, row in enumerate(rows)}
    recent_start = max(0, len(l0_segments) - recent_l0_limit)
    event_by_id = {str(row.get("event_id") or ""): dict(row) for row in final_events if isinstance(row, Mapping) and row.get("event_id")}
    positive_candidates: list[dict[str, Any]] = []
    ineligible: list[dict[str, Any]] = []
    seen_event_ids: set[str] = set()
    for raw in final_events:
        if not isinstance(raw, Mapping) or str(raw.get("bsp_code") or "") not in SUPPORTED_CODES:
            continue
        code, event_id = str(raw.get("bsp_code") or ""), str(raw.get("event_id") or "")
        if not event_id or event_id in seen_event_ids:
            continue
        seen_event_ids.add(event_id)
        roots = _event_roots(raw)
        if not roots or max(roots) < recent_start:
            continue
        target_index, anchor_index, span_bars, span_l0, reason = _event_row_index(raw, time_index), None, None, None, ""
        if target_index is None:
            reason = "WINDOW_INELIGIBLE_TIME_MAPPING"
        elif code.startswith("2"):
            anchor_ref = raw.get("anchor_first_event")
            anchor_id = str(anchor_ref.get("event_id") or "") if isinstance(anchor_ref, Mapping) else ""
            anchor = event_by_id.get(anchor_id)
            anchor_roots = _event_roots(anchor) if anchor else []
            anchor_index = _event_row_index(anchor, time_index) if anchor else None
            if anchor is None or not str(anchor.get("bsp_code") or "").startswith("1") or anchor_index is None or not anchor_roots:
                reason = "WINDOW_INELIGIBLE_CAUSAL_CONTEXT"
            else:
                span_bars, span_l0 = target_index - anchor_index, max(roots) - max(anchor_roots)
                if span_bars < 0 or span_bars > 40 or span_l0 < 0 or span_l0 > 40:
                    reason = "WINDOW_INELIGIBLE_CAUSAL_CONTEXT"
        bounds = _window_bounds(target_row_index=target_index, total_rows=len(rows), warmup_bars=warmup_bars, replay_bars=replay_bars, target_prefix=target_prefix) if target_index is not None and not reason else None
        if bounds is None and not reason:
            reason = "WINDOW_INELIGIBLE_TIME_MAPPING"
        compact = _compact_event(raw)
        compact.update({"selection_kind": "positive", "target_row_index": target_index, "anchor_row_index": anchor_index, "causal_span_bars": span_bars, "causal_span_l0": span_l0})
        if reason:
            compact["reason"] = reason
            ineligible.append(compact)
            continue
        start, end = bounds  # type: ignore[misc]
        compact.update({"start_row_index": start, "end_row_index": end, "target_prefix": target_prefix, "candidate_time": _canonical_time(rows[target_index].get("time") or rows[target_index].get("datetime") or rows[target_index].get("timestamp")), "window_id": f"window_positive_{len(positive_candidates) + 1:02d}"})
        positive_candidates.append(compact)
    selected: list[dict[str, Any]] = []
    for candidate in sorted(positive_candidates, key=lambda row: (int(row.get("target_row_index") or 0), str(row.get("event_id") or ""))):
        if len(selected) >= max_windows or _window_overlaps(candidate, selected):
            continue
        selected.append(candidate)
    positive_selected_count = len(selected)
    three_indices = [_event_row_index(row, time_index) for row in final_events if isinstance(row, Mapping) and str(row.get("bsp_code") or "") in {"3B", "3S"}]
    points: list[tuple[int, int, str]] = []
    for local_index, segment in enumerate(l0_segments[recent_start:], start=recent_start):
        segment_time = _canonical_time(segment.get("t2") or segment.get("end_time"))
        target_index = time_index.get(segment_time)
        if target_index is None or _window_bounds(target_row_index=target_index, total_rows=len(rows), warmup_bars=warmup_bars, replay_bars=replay_bars, target_prefix=target_prefix) is None:
            continue
        distance = min((abs(target_index - value) for value in three_indices if value is not None), default=10**9)
        points.append((target_index, local_index, "hard_negative" if distance <= 120 else "random_negative"))
    hard = [point for point in points if point[2] == "hard_negative"]
    random_points = [point for point in points if point[2] == "random_negative"]
    random.Random(random_seed).shuffle(hard)
    random.Random(random_seed).shuffle(random_points)
    negative_mix_status = {
        "requested_hard_negative": 1,
        "requested_random_negative": 1,
        "selected_hard_negative": 0,
        "selected_random_negative": 0,
        "status": "NOT_REQUIRED" if positive_selected_count else "PENDING",
    }

    def append_negative(point: tuple[int, int, str]) -> bool:
        target_index, local_index, kind = point
        bounds = _window_bounds(target_row_index=target_index, total_rows=len(rows), warmup_bars=warmup_bars, replay_bars=replay_bars, target_prefix=target_prefix)
        if bounds is None:
            return False
        start, end = bounds
        candidate = {"window_id": f"window_negative_{len(selected) + 1:02d}", "selection_kind": kind, "target_row_index": target_index, "start_row_index": start, "end_row_index": end, "target_prefix": target_prefix, "candidate_time": _canonical_time(rows[target_index].get("time") or rows[target_index].get("datetime") or rows[target_index].get("timestamp")), "l0_selection_segment_index": local_index, "selection_source": "NON_CAUSAL_WINDOW_SELECTION_ONLY"}
        if _window_overlaps(candidate, selected):
            return False
        selected.append(candidate)
        negative_mix_status[f"selected_{kind}"] += 1
        return True

    if not positive_selected_count:
        # With no eligible 1/2 history, deliberately reserve one slot for each
        # negative class. If one class is unavailable, the status says so.
        for kind, pool in (("hard_negative", hard), ("random_negative", random_points)):
            for point in pool:
                if append_negative(point):
                    break
                if len(selected) >= max_windows:
                    break
    for target_index, local_index, kind in [*hard, *random_points]:
        if len(selected) >= max_windows:
            break
        if positive_selected_count or negative_mix_status[f"selected_{kind}"] == 0:
            append_negative((target_index, local_index, kind))
    if not positive_selected_count:
        missing = []
        if negative_mix_status["selected_hard_negative"] < 1:
            missing.append("hard_negative")
        if negative_mix_status["selected_random_negative"] < 1:
            missing.append("random_negative")
        negative_mix_status["status"] = "COMPLETE" if not missing else "MISSING_" + "_".join(missing).upper()
    for index, candidate in enumerate(selected, start=1):
        candidate["window_id"] = f"window_{index:02d}"
    return {"selection_status": "POSITIVE_TARGET_COVERAGE" if positive_selected_count else "NO_TARGET_COVERAGE", "selection_reason": "eligible_1_or_2_final_history_candidate" if positive_selected_count else "NO_TARGET_COVERAGE", "selection_semantics": "NON_CAUSAL_WINDOW_SELECTION_ONLY", "recent_l0_limit": recent_l0_limit, "recent_l0_count_used": min(recent_l0_limit, len(l0_segments)), "positive_candidates_considered": len(positive_candidates), "positive_windows_selected": positive_selected_count, "negative_mix_status": negative_mix_status, "ineligible_candidates": ineligible, "selected_windows": selected, "final_history_not_replay_input": True, "final_history_not_written_to_ledger": True}


def materialize_window(*, kline_rows: Sequence[Mapping[str, Any]], candidate: Mapping[str, Any], output_dir: Path) -> dict[str, Any]:
    start, end, target = int(candidate["start_row_index"]), int(candidate["end_row_index"]), int(candidate["target_row_index"])
    if start < 0 or end >= len(kline_rows) or not start <= target <= end:
        raise ValueError("candidate window row bounds are invalid")
    rows = [dict(row) for row in kline_rows[start : end + 1]]
    target_offset = target - start
    target_time = _canonical_time(rows[target_offset].get("time") or rows[target_offset].get("datetime") or rows[target_offset].get("timestamp"))
    if not target_time or (candidate.get("candidate_time") and target_time != _canonical_time(candidate.get("candidate_time"))):
        raise ValueError("candidate/window target timestamp mapping is not exact")
    last_time = _parse_time(rows[-1].get("time") or rows[-1].get("datetime") or rows[-1].get("timestamp"))
    if last_time is None:
        raise ValueError("window tail timestamp is invalid")
    sentinel = dict(rows[-1]); sentinel["time"] = (last_time + timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S"); sentinel.pop("datetime", None); sentinel.pop("timestamp", None)
    output_dir.mkdir(parents=True, exist_ok=True)
    input_path = output_dir / "klines_with_closure_sentinel.json"
    input_path.write_text(json.dumps({"symbol": "XAUUSD", "base_level": "1M", "rows": [*rows, sentinel]}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    materialization = {"schema_version": "chan_bsp_candidate_window_materialization_v1", "window_id": str(candidate.get("window_id") or ""), "selection_semantics": "NON_CAUSAL_WINDOW_SELECTION_ONLY", "input_path": str(input_path.resolve()), "input_sha256": _sha256_file(input_path), "source_row_start": start, "source_row_end": end, "target_row_index": target, "target_offset": target_offset, "target_prefix": int(candidate.get("target_prefix") or TARGET_PREFIX), "target_time": target_time, "closure_sentinel": True, "closure_sentinel_time": sentinel["time"], "final_history_payload_injected": False, "final_history_written_to_ledger": False}
    (output_dir / "materialization.json").write_text(json.dumps(materialization, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return materialization


def replay_report_contract_errors(report: Mapping[str, Any]) -> list[str]:
    """Fail-closed validation of the replay evidence accepted by the pilot."""
    if not isinstance(report, Mapping):
        return ["report_not_mapping"]
    errors: list[str] = []
    success_statuses = {"complete", "ok", "success"}
    if str(report.get("status") or "").lower() not in success_statuses:
        errors.append("report_status_not_success")
    metadata = report.get("metadata")
    if not isinstance(metadata, Mapping):
        return [*errors, "report_metadata_missing"]
    metadata_status = metadata.get("status")
    if metadata_status is not None and str(metadata_status).lower() not in success_statuses:
        errors.append("metadata_status_not_success")
    for key, expected in (("causal_status", "CAUSAL"), ("replay_mode", "causal-hybrid")):
        if str(report.get(key) or "") != expected:
            errors.append(f"report_{key}_invalid")
        if str(metadata.get(key) or report.get(key) or "") != expected:
            errors.append(f"metadata_{key}_invalid")
    try:
        observation_count = int(report["observation_count"])
        if observation_count < 0 or observation_count > REPLAY_BARS + 1:
            errors.append("observation_count_out_of_range")
    except (KeyError, TypeError, ValueError):
        errors.append("observation_count_missing_or_invalid")
    try:
        if int(report["future_function_violations"]) != 0:
            errors.append("future_function_violations_nonzero")
    except (KeyError, TypeError, ValueError):
        errors.append("future_function_violations_missing_or_invalid")
    if report.get("restart_idempotency_verified") is not True:
        errors.append("restart_idempotency_not_verified")
    if str(metadata.get("closure_proof") or "") != "strictly_later_source_row_exists":
        errors.append("closure_proof_invalid")
    try:
        excluded = int(metadata["excluded_unproven_tail_rows"])
        source = int(metadata["source_kline_total"])
        proven = int(metadata["proven_closed_kline_total"])
        selected = int(metadata["selected_closed_row_count"])
        selected_window = int(metadata["selected_window_bars"])
        if excluded != 1 or source != proven + excluded or selected != proven or selected_window != proven:
            errors.append("closed_row_counts_invalid")
    except (KeyError, TypeError, ValueError):
        errors.append("closed_row_counts_missing_or_invalid")
    return errors


def validate_replay_report_contract(report: Mapping[str, Any]) -> bool:
    return not replay_report_contract_errors(report)


def terminate_process_tree(process: Any) -> None:
    """Stop a timed-out replay and all descendants; never retry it."""
    try:
        if process.poll() is not None:
            return
    except Exception:
        pass
    pid = int(getattr(process, "pid", 0) or 0)
    if pid <= 0:
        return
    if os.name == "nt":
        try:
            result = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            taskkill_ok = int(getattr(result, "returncode", 1) or 0) == 0
        except Exception:
            taskkill_ok = False
        if taskkill_ok:
            try:
                process.wait(timeout=2)
                return
            except Exception:
                pass
        for method_name in ("terminate", "kill"):
            method = getattr(process, method_name, None)
            if not callable(method):
                continue
            try:
                method()
            except Exception:
                pass
            try:
                process.wait(timeout=1)
                return
            except Exception:
                continue
    else:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=2)
    except Exception:
        method = getattr(process, "kill", None)
        if callable(method):
            try:
                method()
            except Exception:
                pass
        try:
            process.wait(timeout=1)
        except Exception:
            pass


def run_replay_subprocess(command: Sequence[str], *, deadline: float, cwd: Path | None = None, popen_factory: Callable[..., Any] = subprocess.Popen) -> dict[str, Any]:
    remaining = float(deadline) - time.perf_counter()
    if remaining <= 0:
        return {"status": "timeout", "timed_out": True, "returncode": None}
    started = time.perf_counter()
    popen_kwargs = {"cwd": str(cwd) if cwd else None, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True, "encoding": "utf-8"}
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True
    try:
        process = popen_factory(list(command), **popen_kwargs)
    except TypeError:
        # Test/custom factories may expose only the historical subprocess
        # keyword set; real POSIX Popen still receives start_new_session.
        popen_kwargs.pop("start_new_session", None)
        process = popen_factory(list(command), **popen_kwargs)
    try:
        stdout, stderr = process.communicate(timeout=max(0.01, remaining))
    except subprocess.TimeoutExpired:
        terminate_process_tree(process)
        try:
            stdout, stderr = process.communicate(timeout=2)
        except Exception:
            kill = getattr(process, "kill", None)
            if callable(kill):
                try:
                    kill()
                except Exception:
                    pass
            try:
                process.wait(timeout=1)
            except Exception:
                pass
            stdout, stderr = "", ""
        try:
            process.wait(timeout=1)
        except Exception:
            pass
        return {"status": "timeout", "timed_out": True, "returncode": getattr(process, "returncode", None), "elapsed_seconds": round(time.perf_counter() - started, 6), "stdout_tail": str(stdout or "")[-2000:], "stderr_tail": str(stderr or "")[-2000:]}
    return {"status": "complete" if int(process.returncode or 0) == 0 else "failed", "timed_out": False, "returncode": int(process.returncode or 0), "elapsed_seconds": round(time.perf_counter() - started, 6), "stdout_tail": str(stdout or "")[-2000:], "stderr_tail": str(stderr or "")[-2000:]}


def _replay_evidence(report: Mapping[str, Any], *, window_id: str, elapsed: float) -> dict[str, Any]:
    return {"window_id": window_id, "status": str(report.get("status") or ""), "causal_status": str(report.get("causal_status") or ""), "replay_mode": str(report.get("replay_mode") or ""), "observation_count": int(report.get("observation_count") or 0), "future_function_violations": int(report.get("future_function_violations") or 0), "restart_idempotency_verified": report.get("restart_idempotency_verified") is True, "historical_annotation_count": int(report.get("historical_annotation_count") or 0), "outbox_count": int(report.get("outbox_count") or 0), "realtime_first_class_anchor_count": int(report.get("realtime_first_class_anchor_count") or 0), "realtime_l0_trend_turn_anchor_count": int(report.get("realtime_l0_trend_turn_anchor_count") or 0), "backfill_excluded_from_realtime_coverage": True, "elapsed_seconds": round(float(elapsed), 6)}


def render_index_html(*, output_dir: Path, pilot_summary: Mapping[str, Any], windows: Sequence[Mapping[str, Any]]) -> str:
    rows: list[str] = []
    for window in windows:
        window_id, status = html.escape(str(window.get("window_id") or "")), html.escape(str(window.get("status") or ""))
        review = Path(str(window.get("review_html") or "")); href = ""
        if review.is_file():
            try:
                href = os.path.relpath(review, output_dir).replace(os.sep, "/")
            except ValueError:
                href = ""
        link = f'<a href="{html.escape(href)}">在线人工审核</a>' if href else "无审核链接"
        rows.append(f"<tr><td>{window_id}</td><td>{status}</td><td>{link}</td></tr>")
    body = "\n".join(rows) or '<tr><td colspan="3">没有完成的窗口</td></tr>'
    status = html.escape(str(pilot_summary.get("status") or ""))
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>BSP候选窗口Pilot</title><style>body {{ font-family: 'KaiTi','楷体',serif; background:#0b1220; color:#e5eefb; margin:2rem; }} .latin, code, td:nth-child(1) {{ font-family: 'Times New Roman',serif; }} table {{ border-collapse:collapse; min-width:620px; }} th,td {{ border:1px solid #55708d; padding:.55rem .8rem; }} a {{ color:#67d5ff; }}</style></head><body><h1>BSP候选窗口 Pilot</h1><p>状态：<span class="latin">{status}</span></p><table><thead><tr><th>窗口</th><th>状态</th><th>人工审核</th></tr></thead><tbody>{body}</tbody></table></body></html>'''


def run_pilot(args: argparse.Namespace) -> dict[str, Any]:
    started = time.perf_counter()
    budget = min(DEFAULT_BUDGET_SECONDS, max(0.1, float(args.budget_seconds)))
    deadline = started + budget
    output_dir = Path(args.output_dir); output_dir.mkdir(parents=True, exist_ok=True)
    inputs = load_selection_inputs(data_dir=Path(args.data_dir), klines_path=Path(args.klines) if args.klines else None, bsp_events_path=Path(args.bsp_events) if args.bsp_events else None, l0_path=Path(args.l0) if args.l0 else None, l1_path=Path(args.l1) if args.l1 else None, centers_path=Path(args.centers) if args.centers else None, symbol=args.symbol, base_level=args.base_level)
    selection = select_candidate_windows(l0_segments=inputs["l0_segments"], final_events=inputs["final_events"], kline_rows=inputs["kline_rows"], max_windows=min(MAX_WINDOWS, int(args.max_windows)), warmup_bars=min(MAX_WARMUP, int(args.warmup_bars)), replay_bars=REPLAY_BARS, target_prefix=TARGET_PREFIX, recent_l0_limit=MAX_L0_SELECTION)
    candidate_payload = {"schema_version": "chan_bsp_candidate_windows_v1", "symbol": "XAUUSD", "base_level": "1M", "selection_semantics": "NON_CAUSAL_WINDOW_SELECTION_ONLY", "source_facts": inputs["source_facts"], "selection": selection, "replay_input_policy": {"final_history_payload_injected": False, "final_history_written_to_ledger": False, "replay_mode": "causal-hybrid", "strict_mode": "NOT_EVALUATED_PILOT_BUDGET"}}
    candidate_path = output_dir / "candidate_windows.json"; candidate_path.write_text(json.dumps(candidate_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    window_results: list[dict[str, Any]] = []; timed_out = False; runner = Path(args.seg_runner)
    for candidate in selection["selected_windows"]:
        if time.perf_counter() >= deadline:
            window_results.append({"window_id": candidate["window_id"], "status": "not_run_budget", "review_html": ""})
            timed_out = True
            break
        window_dir = output_dir / str(candidate["window_id"])
        try:
            materialization = materialize_window(kline_rows=inputs["kline_rows"], candidate=candidate, output_dir=window_dir)
        except Exception as exc:
            window_results.append({"window_id": candidate["window_id"], "status": "failed", "review_html": "", "error": f"materialization_failed: {exc}"})
            continue
        command = [sys.executable, str(REPLAY_SCRIPT), "--mode", "causal-hybrid", "--klines", str(materialization["input_path"]), "--output-dir", str(window_dir), "--symbol", "XAUUSD", "--base-level", "1M", "--warmup-bars", str(min(MAX_WARMUP, int(args.warmup_bars))), "--replay-bars", str(REPLAY_BARS), "--restart-at", "19", "--state-checkpoint-every", "10", "--seg-runner", str(runner)]
        process_result = run_replay_subprocess(command, deadline=deadline, cwd=ROOT)
        report_path = window_dir / "prefix_replay_report.json"
        if process_result["status"] == "timeout":
            window_results.append({"window_id": candidate["window_id"], "status": "timeout", "review_html": "", "materialization": str(window_dir / "materialization.json"), "process": process_result}); timed_out = True; break
        if process_result["status"] != "complete" or not report_path.is_file():
            window_results.append({"window_id": candidate["window_id"], "status": "failed", "review_html": "", "materialization": str(window_dir / "materialization.json"), "process": process_result}); continue
        try:
            report = _load_json(report_path)
        except Exception as exc:
            window_results.append({"window_id": candidate["window_id"], "status": "failed", "review_html": "", "materialization": str(window_dir / "materialization.json"), "error": str(exc), "process": process_result}); continue
        contract_errors = replay_report_contract_errors(report)
        if contract_errors:
            window_results.append({"window_id": candidate["window_id"], "status": "FAILED_CONTRACT", "review_html": "", "materialization": str(window_dir / "materialization.json"), "report_contract_errors": contract_errors, "process": process_result}); continue
        evidence = _replay_evidence(report, window_id=str(candidate["window_id"]), elapsed=float(process_result.get("elapsed_seconds") or 0.0)); review_path = window_dir / "online_manual_review.html"
        evidence.update({"status": "complete" if review_path.is_file() else "failed", "review_html": str(review_path.resolve()) if review_path.is_file() else "", "materialization": str(window_dir / "materialization.json"), "process": process_result}); window_results.append(evidence)
    if timed_out:
        for candidate in selection["selected_windows"][len(window_results):]:
            window_results.append({"window_id": candidate["window_id"], "status": "not_run_budget", "review_html": ""})
    elapsed = time.perf_counter() - started; complete_count = sum(row.get("status") == "complete" for row in window_results)
    pilot_summary = {"schema_version": "chan_bsp_candidate_window_pilot_summary_v1", "status": "timeout" if timed_out else ("complete" if complete_count == len(window_results) else "completed_with_failures"), "symbol": "XAUUSD", "base_level": "1M", "replay_mode": "causal-hybrid", "strict_evaluation": "NOT_EVALUATED_PILOT_BUDGET", "budget_seconds": budget, "elapsed_seconds": round(elapsed, 6), "max_windows": min(MAX_WINDOWS, int(args.max_windows)), "warmup_bars": min(MAX_WARMUP, int(args.warmup_bars)), "replay_bars": REPLAY_BARS, "checkpoint_every": 10, "windows": window_results, "real_time_coverage": {"completed_windows": complete_count, "future_function_violations": sum(int(row.get("future_function_violations") or 0) for row in window_results if row.get("status") == "complete"), "restart_verified_windows": sum(row.get("restart_idempotency_verified") is True for row in window_results if row.get("status") == "complete"), "backfill_excluded": True}, "evidence_source": "prefix_replay_report_only", "final_history_not_evidence": True}
    summary_path = output_dir / "pilot_summary.json"; summary_path.write_text(json.dumps(pilot_summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    index_path = output_dir / "index.html"; index_path.write_text(render_index_html(output_dir=output_dir, pilot_summary=pilot_summary, windows=window_results), encoding="utf-8")
    return {"candidate_windows": str(candidate_path.resolve()), "pilot_summary": str(summary_path.resolve()), "index": str(index_path.resolve()), "summary": pilot_summary}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR); parser.add_argument("--klines", type=Path); parser.add_argument("--bsp-events", type=Path); parser.add_argument("--l0", type=Path); parser.add_argument("--l1", type=Path); parser.add_argument("--centers", type=Path); parser.add_argument("--output-dir", type=Path, required=True); parser.add_argument("--symbol", default="XAUUSD"); parser.add_argument("--base-level", default="1M"); parser.add_argument("--max-windows", type=int, default=MAX_WINDOWS); parser.add_argument("--warmup-bars", type=int, default=MAX_WARMUP); parser.add_argument("--budget-seconds", type=float, default=DEFAULT_BUDGET_SECONDS); parser.add_argument("--seg-runner", type=Path, default=DEFAULT_RUNNER)
    return parser


if __name__ == "__main__":
    print(json.dumps(run_pilot(_parser().parse_args()), ensure_ascii=False, indent=2))
