"""Evolving nested BSP observation; raw-bar replay and read-only MT5 polling."""
from __future__ import annotations
if __name__ == "__main__":
    raise SystemExit("历史买卖点和旧版分析入口已停用。当前分析请使用 V70。")

import argparse
import csv
import hashlib
import json
import math
import os
import shutil
import sys
import time
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for part in (ROOT / "delivery/src", ROOT / "rust_core/src", ROOT / "scripts"):
    sys.path.insert(0, str(part))
os.environ.setdefault("CHAN_L0_RULESET", "ver9")
os.environ.setdefault("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
from chan_recursive_engine.production_api import (
    analyze_nested_live, build_authoritative_sidepath_outcome,
    sidepath_algorithm_revision, validate_l0_to_l4_sidepath_bundle,
)
from chan_recursive_engine.signals.nested_live_journal import NestedLiveJournal
from mt5_sync_support.closed_bars import select_proven_closed_rows, kline_close_time, parse_kline_open_time
from mt5_sync_support.fractal_publication import (
    ANALYSIS_PATH as SHARED_L1_ANALYSIS_PATH,
    validate_fractal_bsp_display,
)
from mt5_sync_support.runtime import run_rust_l0
from nested_live_report import render_report


@contextmanager
def runner_lock(output):
    # OS advisory lock is released on process death; no stale PID-file bypass.
    with (output / "runner.lock").open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"1")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Another observer already owns this output directory") from exc
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return "sha256:" + hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def atomic_json(path, data):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    os.replace(tmp, path)


def _read_json_object(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def load_shared_l1_publication(root, symbol):
    """Read one committed MT5 publication without invoking another BSP engine."""
    normalized = str(symbol or "").strip().upper()
    stub = f"{normalized}_KL_TYPE_K_1M"
    directory = Path(root) / stub
    generation_path = directory / f"{stub}_generation.json"
    signal_path = directory / f"{stub}_fractal_bsp.json"
    generation_before = _read_json_object(generation_path)
    signal = _read_json_object(signal_path)
    generation_after = _read_json_object(generation_path)
    reason = ""
    generation_revision = ""
    if not generation_before or not generation_after or not signal:
        reason = "shared_l1_publication_not_ready"
    elif generation_before != generation_after:
        reason = "shared_l1_publication_changed_during_read"
    elif (
        generation_after.get("schema_version") != "sidepath_mt5_generation_v1"
        or str(generation_after.get("symbol") or "").upper() != normalized
        or str(generation_after.get("base_level") or "").upper() != "1M"
    ):
        reason = "shared_l1_generation_contract_invalid"
    else:
        generation_revision = str(generation_after.get("revision") or "")
        errors = validate_fractal_bsp_display(
            signal,
            generation_revision,
            expected_symbol=normalized,
            expected_base_level="1M",
        )
        if errors:
            reason = "shared_l1_signal_contract_invalid: " + "; ".join(errors)
    if reason:
        return {
            "status": "unavailable", "reason": reason, "symbol": normalized,
            "base_level": "1M", "analysis_path": SHARED_L1_ANALYSIS_PATH,
            "source_generation_revision": generation_revision,
            "markers": [], "near_markers": [],
            "source_files": [str(generation_path), str(signal_path)],
        }
    return {
        **signal,
        "source_files": [str(generation_path), str(signal_path)],
        "published_file_mtime_utc": datetime.fromtimestamp(
            signal_path.stat().st_mtime, timezone.utc
        ).isoformat(),
    }


def _shared_marker_hypothesis(marker, *, near):
    code = str(marker.get("bsp_code") or "")
    return {
        "id": str(marker.get("event_id") or ""),
        "kind": code[-1:] + code[:1] if code else "",
        "side": str(marker.get("side") or ""),
        "temporal_scope": "current",
        "stage": "prewatch" if near else "confirmed",
        "journal_lifecycle": "active",
        "anchor": {
            "time": marker.get("event_time"),
            "price": marker.get("event_price"),
        },
        "operation_eligible": False,
        "execution_enabled": False,
        "missing_evidence": list(marker.get("missing_confirmation") or []),
        "structure_evidence": {
            "freshness": "current_published_shared_l1",
            "target_level": "L1",
            "confirmation_time": marker.get("confirmation_time"),
        },
        "published_signal_time": marker.get("signal_time"),
        "published_signal_price": marker.get("signal_price"),
        "formal_bsp": not near,
    }


def _preserve_legacy_live_views(output):
    current = output / "current.json"
    report = output / "report.html"
    current_payload = _read_json_object(current)
    current_is_shared = bool(
        current_payload
        and dict(current_payload.get("observation") or {}).get("schema_version")
        == "mt5_shared_l1_live_reader_v1"
    )
    if current_is_shared:
        return
    for source, retained in (
        (current, output / "current.legacy_nested_live.preserved.json"),
        (report, output / "report.legacy_nested_live.preserved.html"),
    ):
        if source.is_file() and not retained.exists():
            shutil.copy2(source, retained)


def publish_shared_l1_observation(snapshot, output):
    formal = list(snapshot.get("markers") or [])
    near = list(snapshot.get("near_markers") or [])
    hypotheses = [
        *(_shared_marker_hypothesis(row, near=False) for row in formal),
        *(_shared_marker_hypothesis(row, near=True) for row in near),
    ]
    market_times = [
        str(row.get("signal_time") or row.get("event_time") or "")
        for row in [*formal, *near]
        if row.get("signal_time") or row.get("event_time")
    ]
    observation = {
        "schema_version": "mt5_shared_l1_live_reader_v1",
        "symbol": snapshot.get("symbol"),
        "mode": "published_shared_l1",
        "analysis_path": SHARED_L1_ANALYSIS_PATH,
        "status": snapshot.get("status"),
        "reason": snapshot.get("reason", ""),
        "market_time": max(market_times) if market_times else "",
        "observed_at": now(),
        "published_at": snapshot.get("published_file_mtime_utc", ""),
        "source_generation_revision": snapshot.get("source_generation_revision", ""),
        "source_files": list(snapshot.get("source_files") or []),
        "hypotheses": hypotheses,
        "formal_markers": formal,
        "near_markers": near,
        "quality_blocked": snapshot.get("status") != "ok",
        "input": {
            "source": "committed_shared_l1_publication",
            "polling_does_not_recompute_analysis": True,
        },
    }
    frame = {"observation": observation, "state": {}, "events": []}
    _preserve_legacy_live_views(output)
    atomic_json(output / "current.shared_l1.json", frame)
    atomic_json(output / "current.json", frame)
    shared_error = output / "error.shared_l1.json"
    if shared_error.exists() and snapshot.get("status") == "ok":
        atomic_json(shared_error, {"resolved_at": now(), "status": "publication_resumed"})
    frames_path = output / "frames.shared_l1.jsonl"
    with frames_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(frame, ensure_ascii=False, allow_nan=False) + "\n")
    rendered = render_report(output, frames_name=frames_path.name)
    (output / "report.shared_l1.html").write_text(rendered, encoding="utf-8")
    (output / "report.html").write_text(rendered, encoding="utf-8")
    return observation


def _open_windows_klines(filename, flags):
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    )
    create_file.restype = wintypes.HANDLE
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    invalid_handle_value = wintypes.HANDLE(-1).value
    handle = create_file(
        os.fspath(filename),
        0x80000000,  # GENERIC_READ
        0x1 | 0x2 | 0x4,  # FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE
        None,
        3,  # OPEN_EXISTING
        0,
        None,
    )
    if handle == invalid_handle_value:
        # Keep the native sharing error distinct from ordinary permission errors.
        raise ctypes.WinError(ctypes.get_last_error())

    try:
        return msvcrt.open_osfhandle(handle, flags)
    except BaseException:
        close_handle(handle)
        raise


def read_klines(path, *, growing=False):
    is_csv = path.suffix.lower() == ".csv"
    opener = _open_windows_klines if growing and os.name == "nt" else None
    with open(path, encoding="utf-8-sig", newline="" if is_csv else None, opener=opener) as f:
        rows = list(csv.DictReader(f)) if is_csv else json.load(f)
    if not is_csv and isinstance(rows, dict):
        rows = rows.get("rows", rows.get("klines", rows.get("data")))
    return normalize_rows(rows, growing=growing)


def normalize_rows(rows, *, growing=False):
    if not isinstance(rows, list) or (not growing and len(rows) < 2):
        raise ValueError("At least two ordered OHLC rows are required")
    out = []
    previous = None
    for index, row in enumerate(rows):
        if growing and not isinstance(row, dict):
            raise ValueError("Growing K-line file must contain row objects")
        stamp = parse_kline_open_time(row.get("time"))
        if previous is not None and stamp <= previous:
            raise ValueError("OHLC timestamps must be strictly increasing")
        if growing and previous is not None and stamp - previous < timedelta(minutes=1):
            raise ValueError("Growing K-line file contains overlapping 1M bars")
        previous = stamp
        item = {"time": stamp.strftime("%Y-%m-%d %H:%M:%S")}
        if growing and index == len(rows) - 1:
            # A later open proves the previous close; this bar is still forming.
            out.append(item)
            break
        for key in ("open", "high", "low", "close", "volume"):
            value = row.get(key, None if growing and key != "volume" else 0)
            if growing and (value in (None, "") or isinstance(value, bool)):
                raise ValueError(f"Growing K-line file is missing a numeric {key} field")
            item[key] = float(value)
            if not math.isfinite(item[key]):
                raise ValueError("OHLC fields must be finite")
        if item["low"] > min(item["open"], item["close"]) or item["high"] < max(item["open"], item["close"]) or item["low"] > item["high"]:
            raise ValueError("Invalid OHLC price range")
        out.append(item)
    return out


def validate_quote(quote, *, symbol, observed_at, max_age, broker_offset=None):
    if not isinstance(quote, dict) or quote.get("symbol") != symbol:
        raise ValueError("Quote symbol does not match structure")
    price = float(quote["price"])
    if not math.isfinite(price) or price <= 0:
        raise ValueError("Quote price must be finite and positive")
    received = datetime.fromisoformat(quote["observed_at"].replace("Z", "+00:00"))
    if received.tzinfo is None:
        raise ValueError("Quote observed_at needs an explicit UTC offset")
    observation = datetime.fromisoformat(observed_at)
    receipt_age = (observation - received).total_seconds()
    market = parse_kline_open_time(quote["market_time"])
    source_epoch = quote.get("source_tick_epoch")
    if source_epoch is None and broker_offset is not None:
        source_epoch = market.replace(tzinfo=timezone.utc).timestamp() - broker_offset * 60
    if source_epoch is not None and not math.isfinite(float(source_epoch)):
        raise ValueError("Source tick epoch must be finite")
    source_age = observation.timestamp() - float(source_epoch) if source_epoch is not None else None
    if receipt_age < -2 or source_age is not None and source_age < -2:
        raise ValueError("Quote is from the future")
    age = max(receipt_age, source_age) if source_age is not None else receipt_age
    return price, source_age is not None and age <= max_age, age



def build_bundle(segments, symbol):
    outcome = build_authoritative_sidepath_outcome(segments, symbol=symbol, base_level="1M", force_full=True)
    bundle = outcome["bundle"]
    contract = validate_l0_to_l4_sidepath_bundle(bundle)
    return bundle, contract


def check_bundle(bundle):
    if bundle.get("manifest", {}).get("algorithm_revision") != sidepath_algorithm_revision():
        raise ValueError("Bundle algorithm revision differs from current V24")
    return validate_l0_to_l4_sidepath_bundle(bundle)


def observe(bundle, rows, *, output, journal, market_time, price, mode, revision,
            policy, freshness, contract, source, elapsed=0, terminal_source=None,
            write_views=True, journal_observed_at=None):
    analysis_started = time.perf_counter()
    observation = analyze_nested_live(bundle, klines=rows, observed_at=now(), market_time=market_time,
        current_price=price, direction_policy=policy, mode=mode, source_revision=revision,
        terminal_source=terminal_source)
    analysis_elapsed = time.perf_counter() - analysis_started
    freshness = dict(freshness)
    if freshness.get("reason") == "quote_and_closed_bar_clock_check":
        output_age = float(freshness.get("quote_age_seconds") or 0) + analysis_elapsed
        output_close_lag = float(freshness.get("closed_bar_lag_seconds") or 0) + analysis_elapsed
        freshness.update(quote_age_at_output_seconds=output_age, closed_bar_lag_at_output_seconds=output_close_lag)
        freshness["passed"] = bool(freshness.get("passed") and
            output_age <= float(freshness.get("max_quote_age_seconds", 30)) and output_close_lag <= 120)
    observation["input"] = {**source, "freshness": freshness, "contract_passed": bool(contract.get("passed")),
        "contract_errors": contract.get("errors", []), "algorithm_revision": sidepath_algorithm_revision(),
        "structure_compute_seconds": elapsed, "analysis_compute_seconds": analysis_elapsed,
        "analysis_finished_at": now(), "time_domain": "broker_wall_clock; observed_at_is_UTC"}
    if not contract.get("passed") or freshness.get("reason") == "quote_and_closed_bar_clock_check" and not freshness.get("passed"):
        observation["quality_blocked"] = True
    for h in observation.get("hypotheses", []):
        h["execution_enabled"] = False
        if mode != "live_observation" or not freshness.get("passed") or observation.get("quality_blocked"):
            h["operation_eligible"] = False
            h.setdefault("missing_evidence", []).append("fresh_live_evidence_required")
    if journal_observed_at is not None:
        # The original attempt owns this receipt even if analysis must be retried.
        observation["observed_at"] = journal_observed_at
    state, events = journal.observe(observation)
    for h in observation.get("hypotheses", []):
        recorded = state.get("hypotheses", {}).get(h["id"], {})
        h["structure_operation_eligible"] = h.get("operation_eligible", False)
        h["operation_eligible"] = bool(recorded.get("operation_eligible", False))
        h["journal_status"] = recorded.get("trigger_classification") or recorded.get("lifecycle", recorded.get("stage"))
        h["journal_lifecycle"] = recorded.get("lifecycle")
        h["frozen_invalidation"] = recorded.get("frozen_invalidation")
        h["frozen_local_invalidation"] = recorded.get("frozen_local_invalidation")
        h["recorded_trigger_price"] = recorded.get("trigger_price")
        h["recorded_triggered_at"] = recorded.get("triggered_at")
    if not write_views:
        return observation, state, events
    atomic_json(output / "current.json", {"observation": observation, "state": state, "events": events})
    if (output / "error.json").exists():
        atomic_json(output / "error.json", {"resolved_at": now(), "status": "observation_resumed"})
    # The append-only journal is authoritative; the HTML is a replaceable view.
    frames_path = output / "frames.jsonl"
    with frames_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"observation": observation, "state": state, "events": events}, ensure_ascii=False, allow_nan=False) + "\n")
    (output / "report.html").write_text(render_report(output), encoding="utf-8")
    return observation, state, events


def recover_frame_tail(output):
    path = output / "frames.jsonl"
    if not path.exists() or path.stat().st_size == 0:
        return
    with path.open("r+b") as handle:
        handle.seek(-1, os.SEEK_END)
        if handle.read(1) == b"\n":
            return
        handle.seek(0)
        data = handle.read()
        boundary = data.rfind(b"\n") + 1
        tail = data[boundary:]
        try:
            json.loads(tail)
        except (ValueError, UnicodeDecodeError):
            quarantine = output / ("frames.incomplete." + str(time.time_ns()) + ".bin")
            quarantine.write_bytes(tail)
            handle.seek(boundary)
            handle.truncate()
        else:
            handle.seek(0, os.SEEK_END)
            handle.write(b"\n")
        handle.flush()
        os.fsync(handle.fileno())


def replay_source_revision(prefix, bars_revision):
    return digest({"l0": prefix["l0_revision"], "bars": bars_revision})


def process_replay_prefix(args, output, journal, prefix, visible, *, capture, predictive,
                          lookback_bars, prefix_received_at, bars_revision=None,
                          file_receipt=None, structure_cache=None):
    """Analyze only this Rust prefix; never borrow the terminal source of a later frame."""
    started = time.perf_counter()
    l0_revision = prefix["l0_revision"]
    if structure_cache is not None and structure_cache.get("l0_revision") == l0_revision:
        bundle, contract = structure_cache["result"]
    else:
        bundle, contract = build_bundle(prefix["segments"], args.symbol)
        if structure_cache is not None:
            structure_cache.update(l0_revision=l0_revision, result=(bundle, contract))
    elapsed = time.perf_counter() - started
    source = {
        "path": str(args.klines.resolve()), "prefix_bar_count": prefix["prefix_bar_count"],
        "lookback_bars": lookback_bars, "closure_proof": "later_source_bar_exists",
        "replay_clock": prefix["closed_bar_time"], "historical_known_at_claimed": False,
        "l0_rebuilt_per_prefix": True,
    }
    options = {}
    if file_receipt is not None:
        source["file_shadow"] = file_receipt
        options = {"write_views": False,
                   "journal_observed_at": file_receipt["first_process_started_at_utc"]}
    with capture() as indicator_capture:
        observation, _, _ = observe(
            bundle, visible, output=output, journal=journal,
            market_time=prefix["closed_bar_time"], price=visible[-1]["close"], mode="raw_bar_prefix_replay",
            revision=replay_source_revision(prefix, bars_revision or digest(visible)),
            policy=args.direction_policy,
            freshness={"passed": False, "reason": "historical_reconstruction_not_live"},
            contract=contract, source=source, elapsed=elapsed, terminal_source=prefix.get("terminal_source"),
            **options,
        )
    if predictive is not None:
        predictive.observe(prefix, visible, indicator_capture, bundle, contract,
                           observation, prefix_received_at)
    return observation, elapsed


def run_replay(args, output, journal):
    from audit.replay_bsp_online_prefixes import iter_l0_prefix_journal
    rows = read_klines(args.klines)
    closed = select_proven_closed_rows(rows, base_level="1M")
    count = args.warmup_bars + args.replay_bars
    if len(closed) < count:
        raise ValueError(f"Need {count} proven closed bars, got {len(closed)}")
    closed = closed[-count:]
    total = 0
    predictive = None
    capture = nullcontext
    if args.predictive_window == "shadow":
        from nested_predictive_replay import PredictiveReplay
        from chan_recursive_engine.signals.nested_bsp import capture_nested_macd
        predictive = PredictiveReplay(output, symbol=args.symbol, base_level="1M",
                                      contraction_bars=args.predictive_contraction_bars,
                                      visible_shadow=getattr(args, "predictive_visible_shadow", False))
        capture = capture_nested_macd
    for prefix in iter_l0_prefix_journal(runner=args.rust_bin, rows=closed,
            warmup_count=args.warmup_bars, replay_bars=args.replay_bars, base_level="1M",
            input_path=output / "frozen_closed_klines.json"):
        prefix_received_at = now() if predictive is not None else None
        n = prefix["prefix_bar_count"]
        observation, elapsed = process_replay_prefix(
            args, output, journal, prefix, closed[:n], capture=capture, predictive=predictive,
            lookback_bars=len(closed), prefix_received_at=prefix_received_at,
        )
        total += 1
        print(json.dumps({"frame": total, "market_time": observation["market_time"],
            "hypotheses": len(observation["hypotheses"]), "quality_blocked": observation["quality_blocked"],
            "compute_seconds": round(elapsed, 3)}, ensure_ascii=False), flush=True)
    verification = {"mode": "raw_bar_prefix_replay", "frames": total,
        "expected_frames": args.replay_bars + 1, "algorithm_revision": sidepath_algorithm_revision(),
        "historical_known_at_claimed": False, "execution_enabled": False}
    if predictive is not None and predictive.visible_shadow:
        error = predictive.visible_failure or predictive.failure
        verification["predictive_visible_shadow"] = {
            "status": "blocked" if error else "ok", "frames": predictive.visible_frames, "error": error,
        }
    atomic_json(output / "verification.json", verification)
    if predictive is not None:
        predictive.finish()


def run_live(args, output, journal):
    if args.mt5_symbol:
        return run_published_mt5(args, output)
    previous_revision = None
    bundle = None
    terminal_source = None
    contract = None
    completed = 0
    while True:
        started = time.perf_counter()
        quote = None
        rows = read_klines(args.klines) if args.klines else []
        if args.quote:
            quote = json.loads(args.quote.read_text(encoding="utf-8-sig"))
        closed = select_proven_closed_rows(rows, base_level="1M")[-args.lookback_bars:] if rows else []
        if args.bundle:
            raw = args.bundle.read_bytes()
            revision = "sha256:" + hashlib.sha256(raw).hexdigest()
            if revision != previous_revision:
                bundle = json.loads(raw.decode("utf-8-sig"))
                contract = check_bundle(bundle)
                terminal_source = bundle.get("terminal_source")
        else:
            revision = digest(closed)
            if revision != previous_revision:
                data = run_rust_l0(closed, output / "current_closed_klines.csv", str(args.rust_bin), timeout_seconds=args.timeout)
                bundle, contract = build_bundle(data["segments"], args.symbol)
                terminal_source = data.get("terminal_source")
        if bundle is None:
            raise ValueError("Structure input is required")
        symbol = str(bundle.get("symbol", args.symbol))
        market_time = kline_close_time(closed[-1], base_level="1M").strftime("%Y-%m-%d %H:%M:%S") if closed else None
        price = closed[-1]["close"] if closed else None
        if args.bundle and price is None:
            reference_rows = bundle.get("watch_segments_by_level", {}).get("L0", []) or bundle.get("levels", {}).get("L0", {}).get("segments", [])
            if not reference_rows:
                raise ValueError("Snapshot has no L0 reference price")
            reference = max(reference_rows, key=lambda row: parse_kline_open_time(row["t2"]))
            price, market_time = float(reference["p2"]), str(reference["t2"])
        fresh = {"passed": False, "reason": "no_timestamped_quote"}
        if quote:
            price, ok, age = validate_quote(quote, symbol=symbol, observed_at=now(), max_age=args.max_quote_age, broker_offset=args.broker_utc_offset_minutes)
            market_time = quote["market_time"]
            close_lag = (parse_kline_open_time(market_time) - kline_close_time(closed[-1], base_level="1M")).total_seconds() if closed else None
            fresh = {"passed": bool(ok and close_lag is not None and 0 <= close_lag <= 120 and (not args.mt5_symbol or args.broker_utc_offset_minutes is not None)),
                     "quote_age_seconds": age, "max_quote_age_seconds": args.max_quote_age, "closed_bar_lag_seconds": close_lag,
                     "broker_utc_offset_minutes": args.broker_utc_offset_minutes,
                     "reason": "quote_and_closed_bar_clock_check"}
        mode = "snapshot_review" if args.bundle else "live_observation"
        obs, _, events = observe(bundle, closed, output=output, journal=journal, market_time=market_time,
            price=price, mode=mode, revision=revision, policy=args.direction_policy, freshness=fresh,
            contract=contract, source={"path": str(args.bundle or args.klines or "MT5:" + args.mt5_symbol),
                "lookback_bars": len(closed), "closure_proof": "later_source_bar_exists",
                "price_basis": (quote or {}).get("price_basis", "source_ohlc"),
                "structure_recomputed": previous_revision != revision,
                "terminal_source_available": terminal_source is not None}, elapsed=time.perf_counter() - started,
            terminal_source=terminal_source)
        previous_revision = revision
        completed += 1
        print(json.dumps({"cycle": completed, "market_time": obs["market_time"],
            "hypotheses": len(obs["hypotheses"]), "events": len(events), "freshness": obs["input"]["freshness"],
            "analysis_seconds": obs["input"]["analysis_compute_seconds"],
            "report": str((output / "report.html").resolve())}, ensure_ascii=False), flush=True)
        if not args.watch or (args.cycles and completed >= args.cycles):
            return
        time.sleep(max(0.1, args.interval - (time.perf_counter() - started)))


def run_published_mt5(args, output):
    """Poll the already-committed shared L1 result for display only."""
    completed = 0
    while True:
        started = time.perf_counter()
        snapshot = load_shared_l1_publication(args.published_root, args.mt5_symbol)
        observation = publish_shared_l1_observation(snapshot, output)
        completed += 1
        print(json.dumps({
            "cycle": completed,
            "symbol": observation["symbol"],
            "analysis_path": observation["analysis_path"],
            "status": observation["status"],
            "reason": observation["reason"],
            "latest_published_analysis_time": observation["market_time"],
            "polled_at": observation["observed_at"],
            "formal": len(observation["formal_markers"]),
            "near": len(observation["near_markers"]),
            "report": str((output / "report.shared_l1.html").resolve()),
        }, ensure_ascii=False), flush=True)
        if not args.watch or (args.cycles and completed >= args.cycles):
            return
        time.sleep(max(0.1, args.interval - (time.perf_counter() - started)))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--klines", type=Path, help="CSV/JSON raw OHLC, newest row is excluded until a later row exists")
    source.add_argument("--mt5-symbol", help="Read-only MT5 M1 feed")
    source.add_argument("--mt5-shadow-files", type=Path, metavar="FILES_ROOT",
                        help="Watch a ChanCloseShadow M1 feed and write display-only chart markers")
    source.add_argument("--bundle", type=Path, help="Snapshot review only; never live eligible")
    p.add_argument("--quote", type=Path, help="JSON symbol,price,market_time,observed_at; same broker clock as OHLC")
    p.add_argument("--symbol", help="Original broker symbol (required for --mt5-shadow-files; otherwise defaults to XAUUSD)")
    p.add_argument("--broker-utc-offset-minutes", type=int, help="Explicit broker wall clock offset; absent MT5 age remains unverified")
    p.add_argument("--output", type=Path, default=ROOT / "var/nested_live")
    p.add_argument(
        "--published-root", type=Path,
        default=ROOT / "artifacts/mt5_sync_v24",
        help="Committed shared L1 publication root used by --mt5-symbol",
    )
    p.add_argument("--rust-bin", type=Path, default=ROOT / "rust_core/target/release/seg_runner.exe")
    p.add_argument("--direction-policy", choices=["with_trend", "allow_reversal", "annotate_only"], default="with_trend")
    p.add_argument("--replay-bars", type=int, default=0)
    p.add_argument("--predictive-window", choices=("off", "shadow"), default="shadow",
                   help="Additional predictive window for raw closed-bar replay (default: shadow)")
    p.add_argument("--predictive-visible-shadow", action="store_true",
                   help="Opt-in visible L1 shadow for offline replay or a closed-bar file watch")
    p.add_argument("--predictive-contraction-bars", type=int, default=2,
                   help="Consecutive contracting bars for the shadow window (experimental default: 2)")
    p.add_argument("--warmup-bars", type=int, default=10000)
    p.add_argument("--lookback-bars", type=int, default=12000)
    p.add_argument("--watch", action="store_true")
    p.add_argument("--interval", type=float, default=5)
    p.add_argument("--cycles", type=int, default=0, help="0 means continuous when --watch")
    p.add_argument("--max-quote-age", type=float, default=30)
    p.add_argument("--timeout", type=int, default=120)
    args = p.parse_args()
    mt5_shadow = args.mt5_shadow_files is not None
    if mt5_shadow and not (
        args.watch and args.predictive_visible_shadow and args.symbol is not None
        and args.predictive_window == "shadow" and args.replay_bars == 0
        and args.quote is None and args.broker_utc_offset_minutes is None
    ):
        p.error("--mt5-shadow-files requires --watch --predictive-visible-shadow --symbol and no quote, offset or replay")
    if args.symbol is None:
        args.symbol = "XAUUSD"
    file_shadow = (args.predictive_visible_shadow and args.predictive_window == "shadow"
                   and (args.klines is not None or mt5_shadow) and args.watch and args.replay_bars == 0
                   and args.quote is None)
    if args.predictive_visible_shadow and not file_shadow and (
        args.predictive_window != "shadow" or args.replay_bars <= 0
    ):
        p.error("--predictive-visible-shadow requires offline raw-bar replay or local --klines --watch without a quote")
    if args.predictive_contraction_bars < 1:
        p.error("--predictive-contraction-bars must be positive")
    if args.mt5_symbol:
        args.symbol = args.mt5_symbol
    if args.replay_bars < 0 or args.warmup_bars < 100 or args.lookback_bars < 100 or args.cycles < 0 or args.interval <= 0 or args.max_quote_age <= 0:
        p.error("Invalid replay/window/polling values")
    if args.broker_utc_offset_minutes is not None and not -840 <= args.broker_utc_offset_minutes <= 840:
        p.error("Broker offset outside valid timezone range")
    if args.replay_bars and (not args.klines or args.watch or args.quote):
        p.error("Raw-bar replay requires --klines and cannot mix watch/quote")
    output = args.output
    mt5_feed = None
    if file_shadow:
        from nested_file_shadow_watch import prepare_file_shadow_output, run_file_shadow

        try:
            if mt5_shadow:
                from mt5_close_feed import Mt5CloseFeed, prepare_output

                mt5_feed = Mt5CloseFeed(
                    args.mt5_shadow_files, args.symbol, normalize=normalize_rows,
                    opener=_open_windows_klines if os.name == "nt" else None,
                )
                args.klines = mt5_feed.feed_path
                output = prepare_output(output, args.published_root, mt5_feed.files_root)
            output = prepare_file_shadow_output(output, args.klines, args.published_root)
        except (ValueError, OSError) as exc:
            p.error(f"--predictive-visible-shadow needs an isolated file watch --output directory: {exc}")
    elif args.predictive_visible_shadow:
        from shadow_replay_output import new_shadow_directory
        try:
            output = new_shadow_directory(output, args.published_root)
        except (ValueError, OSError) as exc:
            p.error(f"--predictive-visible-shadow requires a new isolated --output directory: {exc}")
    else:
        output = output.resolve()
        output.mkdir(parents=True, exist_ok=True)
    with runner_lock(output):
        if file_shadow:
            try:
                run_file_shadow(
                    args, output, process_prefix=process_replay_prefix, read_klines=read_klines,
                    digest=digest, source_revision=replay_source_revision, now=now,
                    mt5_feed=mt5_feed,
                )
            except KeyboardInterrupt:
                print("File shadow watch stopped; committed progress retained.")
            return
        journal = None if args.mt5_symbol else NestedLiveJournal(output / "journal")
        if journal is not None:
            recover_frame_tail(output)
        try:
            if args.replay_bars:
                run_replay(args, output, journal)
            else:
                run_live(args, output, journal)
        except KeyboardInterrupt:
            print("Observation stopped; journal retained.")
        except Exception as exc:
            fault = {"observed_at": now(), "error": str(exc), "execution_enabled": False}
            error_path = output / ("error.shared_l1.json" if args.mt5_symbol else "error.json")
            atomic_json(error_path, fault)
            if args.mt5_symbol:
                publish_shared_l1_observation({
                    "status": "unavailable",
                    "reason": f"shared_l1_reader_failed: {type(exc).__name__}: {exc}",
                    "symbol": str(args.mt5_symbol).upper(),
                    "base_level": "1M",
                    "analysis_path": SHARED_L1_ANALYSIS_PATH,
                    "source_generation_revision": "",
                    "markers": [],
                    "near_markers": [],
                    "source_files": [],
                }, output)
            if journal is not None and (output / "current.json").exists():
                current = json.loads((output / "current.json").read_text(encoding="utf-8"))
                observation = current["observation"]
                observation.update(observed_at=now(), quality_blocked=True, hypotheses=[])
                observation.setdefault("diagnostics", {})["runtime_error"] = str(exc)
                try:
                    state, events = journal.observe(observation)
                    current.update(observation=observation, state=state, events=events)
                    atomic_json(output / "current.json", current)
                    with (output / "frames.jsonl").open("a", encoding="utf-8") as f:
                        f.write(json.dumps(current, ensure_ascii=False) + "\n")
                    (output / "report.html").write_text(render_report(output), encoding="utf-8")
                except Exception as journal_error:
                    fault["journal_error"] = str(journal_error)
                    atomic_json(error_path, fault)
            raise
