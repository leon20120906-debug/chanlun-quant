"""Offline full-history benchmark through the actual MT5 production pipeline.

Examples, from the repository root::

    python scripts/benchmark_mt5_full_pipeline.py saved_combined_klines.json
    python scripts/benchmark_mt5_full_pipeline.py analysis.csv --symbol XAUUSD --all-bars-closed

The input is never shortened by date or size.  The default final-bar exclusion
is the production later-row closure rule; use --all-bars-closed only for an
already-closed analysis CSV.  The 1200-second target is a reporting threshold,
not a search timeout.  All publication files go into a fresh offline directory;
no MT5 discovery, market fetch, notification or order entry is called.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import sys
import threading
import time
import traceback
from types import SimpleNamespace


ENVIRONMENT_KEYS = (
    "CHAN_L0_RULESET", "CHAN_L0_ENDPOINT_POLICY", "CHAN_INCREMENTAL_SCOPE",
    "CHAN_PENDING_WINDOW_L2_COUNT", "CHAN_ANALYSIS_GC_THRESHOLD0",
    "CHAN_DISABLE_PYO3_L0", "CHAN_BSP_ANCHOR_REPLAY_MAX_PREFIXES",
    "CHAN_BSP_ANCHOR_REPLAY_BUDGET_SECONDS", "CHAN_BSP_ANCHOR_RETRY_ERRORS",
)


def _write_json(path: Path, payload) -> None:
    temporary = path.with_name(path.name + ".next")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2,
                                    allow_nan=False, default=str) + "\n", encoding="utf-8")
    temporary.replace(path)


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return "sha256:" + hashlib.file_digest(handle, "sha256").hexdigest()


def _install_source_paths(root: Path) -> None:
    for source in (root / "delivery/src", root / "rust_core/src"):
        if not source.is_dir():
            raise FileNotFoundError(f"source directory is missing: {source}")
        while str(source) in sys.path:
            sys.path.remove(str(source))
        sys.path.insert(0, str(source))


def _load_services(root: Path):
    _install_source_paths(root)
    from chan_recursive_engine import production_api
    from chan_recursive_engine.pipeline.same_level_delivery import sidepath_rule_revision
    from mt5_sync_support import closed_bars, kline_cache_store, runtime, stitching
    from mt5_sync_support.higher_level import run_sidepath_high_level
    from mt5_sync_support.naming import build_symbol_level_stub
    return SimpleNamespace(
        api=production_api, rule_revision=sidepath_rule_revision,
        closed_bars=closed_bars, cache=kline_cache_store, runtime=runtime,
        stitching=stitching, run_high_level=run_sidepath_high_level,
        build_stub=build_symbol_level_stub,
    )


def _read_input(path: Path):
    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            required = {"time", "open", "high", "low", "close"}
            if not required.issubset(set(reader.fieldnames or ())):
                raise ValueError("CSV needs time,open,high,low,close[,volume] columns")
            return list(reader), {}
    with path.open("r", encoding="utf-8-sig") as handle:
        payload = json.load(handle)
    if isinstance(payload, list):
        return payload, {}
    if not isinstance(payload, dict) or not isinstance(payload.get("rows"), list):
        raise ValueError("JSON needs the complete combined_klines rows array")
    metadata = {key: payload.get(key) for key in ("symbol", "base_level", "kline_count")}
    return payload["rows"], metadata


def _normalize_klines(rows, parser):
    normalized = []
    previous = None
    for index, raw in enumerate(rows):
        if not isinstance(raw, dict):
            raise ValueError(f"kline {index} is not an object")
        opened = parser(raw.get("time") or raw.get("datetime") or raw.get("timestamp"))
        if previous is not None and opened <= previous:
            raise ValueError(f"kline {index}: timestamps must be strictly increasing; no silent sorting/deduplication")
        previous = opened
        row = {"time": opened.strftime("%Y-%m-%d %H:%M:%S")}
        for field in ("open", "high", "low", "close", "volume"):
            value = raw.get(field, 0.0) if field == "volume" else raw[field]
            if field == "volume" and value in (None, ""):
                value = 0.0
            if isinstance(value, bool):
                raise ValueError(f"kline {index}: {field} must be numeric")
            row[field] = float(value)
            if not math.isfinite(row[field]):
                raise ValueError(f"kline {index}: {field} is not finite")
        if row["high"] < max(row["open"], row["close"], row["low"]) or row["low"] > min(row["open"], row["close"], row["high"]):
            raise ValueError(f"kline {index}: OHLC bounds are inconsistent")
        normalized.append(row)
    if not normalized:
        raise ValueError("input contains no Klines")
    return normalized


class Progress:
    def __init__(self, directory: Path, started: float):
        self.directory, self.started = directory, started
        self.lock = threading.Lock()
        self.stage = "starting"
        self.events = []
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._heartbeat, daemon=True)

    def emit(self, stage: str, **extra):
        with self.lock:
            self.stage = stage
            event = {"stage": stage, "elapsed_seconds": round(time.perf_counter() - self.started, 6), **extra}
            self.events.append(event)
            with (self.directory / "events.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
            _write_json(self.directory / "progress.json", event)
            print(f"[{event['elapsed_seconds']:9.1f}s] {stage}", flush=True)

    def _heartbeat(self):
        while not self.done.wait(15):
            with self.lock:
                print(f"[{time.perf_counter() - self.started:9.1f}s] running: {self.stage}", flush=True)

    def stop(self):
        self.done.set()
        if self.thread.is_alive():
            self.thread.join(timeout=1)


def _default_rust_bin(root: Path) -> Path:
    directory = root / "rust_core/target/release"
    preferred = directory / ("seg_runner.exe" if os.name == "nt" else "seg_runner")
    other = directory / ("seg_runner" if os.name == "nt" else "seg_runner.exe")
    return preferred if preferred.is_file() or not other.is_file() else other


def run(args) -> tuple[dict, int]:
    started = time.perf_counter()
    root, input_path = args.source_root.resolve(), args.input.resolve(strict=True)
    rust_bin = (args.rust_bin or _default_rust_bin(root)).resolve()
    # Match production launcher defaults only when they were not supplied by
    # the caller. These settings affect this offline process, not any .cmd/config.
    for key, value in (("CHAN_L0_RULESET", "ver9"), ("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible"),
                       ("CHAN_INCREMENTAL_SCOPE", "pending_only"), ("CHAN_PENDING_WINDOW_L2_COUNT", "2")):
        os.environ.setdefault(key, value)
    directory = args.output.resolve() if args.output else root / "artifacts/offline_full_analysis" / datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    if directory.exists() and any(directory.iterdir()):
        raise FileExistsError(f"output must be a new or empty directory: {directory}")
    directory.mkdir(parents=True, exist_ok=True)
    progress = Progress(directory, started)
    progress.thread.start()
    timings = {}
    summary = {
        "schema_version": "offline_mt5_full_pipeline_benchmark_v1",
        "status": "running", "output_directory": str(directory),
        "input_path": str(input_path), "source_root": str(root),
        "target_seconds": args.target_seconds, "target_is_timeout": False,
        "full_history": True, "fresh_output": True, "previous_state": None,
        "force_full": True, "network_fetch_executed": False,
        "real_mt5_publication_executed": False,
        "timing_scope": "input loading/validation + Rust Kline-to-L0 + canonicalization + production L0-to-L4 + MACD/BSP/observers + full local publication + output contract validation; no market download",
        "python": sys.version, "platform": platform.platform(),
        "runtime_environment": {key: os.environ.get(key) for key in ENVIRONMENT_KEYS},
        "stage_seconds": timings,
    }
    exit_code = 2
    try:
        progress.emit("preflight")
        phase_started = time.perf_counter()
        if not rust_bin.is_file():
            raise FileNotFoundError(f"Rust executable is missing: {rust_bin}; use --rust-bin with the compiled seg_runner")
        services = _load_services(root)
        summary["rust_binary"] = {"path": str(rust_bin), "sha256": _sha256(rust_bin)}
        summary["rule_revision"] = services.rule_revision()
        summary["algorithm_revision"] = services.api.sidepath_algorithm_revision()
        version = root / "VERSION"
        summary["version"] = version.read_text(encoding="utf-8").strip() if version.is_file() else "unknown"
        timings["preflight"] = time.perf_counter() - phase_started

        progress.emit("load_and_validate_full_input")
        phase_started = time.perf_counter()
        before = input_path.stat()
        input_hash = _sha256(input_path)
        raw_rows, metadata = _read_input(input_path)
        symbol = str(args.symbol or metadata.get("symbol") or "").strip()
        if not symbol:
            raise ValueError("--symbol is required when the input does not declare its symbol")
        if args.symbol and metadata.get("symbol") and symbol.upper() != str(metadata["symbol"]).upper():
            raise ValueError("--symbol differs from the JSON symbol")
        base_level = str(args.base_level or metadata.get("base_level") or "1M").upper()
        if args.base_level and metadata.get("base_level") and base_level != str(metadata["base_level"]).upper():
            raise ValueError("--base-level differs from the JSON base_level")
        services.closed_bars.period_delta(base_level)
        stub = services.build_stub(symbol, base_level)
        if Path(stub).name != stub or any(c in stub for c in '<>:"/\\|?*'):
            raise ValueError("symbol cannot form a valid output filename")
        cache_snapshot = None
        if input_path.name.endswith("_combined_klines.json"):
            cache_stub = input_path.name.removesuffix("_combined_klines.json")
            generation = services.cache.generation_path(input_path.parent, cache_stub)
            if generation.is_file():
                cache_snapshot = services.cache.load_logical_snapshot(
                    input_path, symbol_dir=input_path.parent, stub=cache_stub,
                    symbol=symbol, base_level=base_level, strict=True,
                )
                if cache_snapshot is None:
                    raise ValueError("local cache generation could not be verified; export a complete stable snapshot")
                raw_rows = cache_snapshot.rows
                summary["input_cache_generation_revision"] = cache_snapshot.generation_revision
        if cache_snapshot is None and metadata.get("kline_count") is not None and int(metadata["kline_count"]) != len(raw_rows):
            raise ValueError("JSON kline_count differs from the number of input rows")
        rows = _normalize_klines(raw_rows, services.closed_bars.parse_kline_open_time)
        after = input_path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise RuntimeError("input changed while it was being read; retry with a stable snapshot")
        closed = rows if args.all_bars_closed else rows[:-1]
        if not closed:
            raise ValueError("no proven closed bars remain; a single unverified bar is not an analysis input")
        summary.update(symbol=symbol, base_level=base_level, stub=stub,
                       input_sha256=input_hash, input_bar_count=len(rows), analysis_bar_count=len(closed),
                       excluded_unproven_tail_rows=len(rows) - len(closed),
                       closed_bar_policy="caller_declared_all_closed" if args.all_bars_closed else "production_later_row_proof",
                       input_first_time=rows[0]["time"], input_last_time=rows[-1]["time"],
                       analysis_first_time=closed[0]["time"], analysis_last_time=closed[-1]["time"])
        # A full symbol may contain hundreds of thousands of bars. The
        # normalized view is now authoritative; do not retain a second full
        # set of decoded JSON dictionaries throughout recursive analysis.
        del raw_rows, cache_snapshot
        timings["load_and_validate_input"] = time.perf_counter() - phase_started
        symbol_dir, mt5_preview = directory / "local", directory / "mt5_preview"
        symbol_dir.mkdir()
        mt5_preview.mkdir()
        _write_json(directory / "run_manifest.json", summary)

        progress.emit("rust_kline_to_l0", analysis_bar_count=len(closed))
        phase_started = time.perf_counter()
        native = services.runtime.run_rust_l0(
            closed, symbol_dir / f"{stub}_klines.csv", str(rust_bin),
            base_level=base_level, timeout_seconds=args.rust_timeout_seconds,
        )
        timings["rust_kline_to_l0_including_csv_io"] = time.perf_counter() - phase_started
        if int(native.get("bar_count", -1)) != len(closed):
            raise RuntimeError("Rust bar_count does not match the complete closed input")
        if not isinstance(native.get("segments"), list) or not native["segments"]:
            raise RuntimeError("Rust produced no L0 segments")
        if not isinstance(native.get("terminal_source"), dict):
            raise RuntimeError("Rust lacks terminal_source evidence required by the current signal pipeline; rebuild seg_runner")
        summary["rust_completed"] = True
        summary["rust_bar_count"] = int(native["bar_count"])
        summary["rust_dispatch"] = "existing_production_run_rust_l0; optional installed PyO3 follows production policy"

        progress.emit("canonicalize_full_l0")
        phase_started = time.perf_counter()
        sources = services.stitching.canonicalize_sidepath_root_l0_indices(
            services.stitching.normalize_sidepath_root_l0_segments(native["segments"]), rows,
        )
        if len(sources) != len(native["segments"]) or [r["idx"] for r in sources] != list(range(1, len(sources) + 1)):
            raise RuntimeError("canonicalization changed the root count/order")
        if any(type(row.get("is_sure")) is not bool for row in sources):
            raise RuntimeError("every Rust L0 segment must retain an explicit boolean confirmation flag")
        for row in sources:
            for index_key, time_key in (("begin_idx", "t1"), ("end_idx", "t2")):
                index = row.get(index_key)
                if type(index) is not int or not 0 <= index < len(closed) or rows[index]["time"] != row[time_key]:
                    raise RuntimeError(f"root {row['idx']} has an unbound {index_key}")
        _write_json(directory / "recursive_l0_input.json", {"symbol": symbol, "base_level": base_level, "segments": sources})
        summary["root_l0_count"] = len(sources)
        timings["canonicalize_and_record_l0"] = time.perf_counter() - phase_started

        progress.emit("production_l0_to_l4_signals_and_publication")
        phase_started = time.perf_counter()
        result = services.run_high_level(
            sources, symbol=symbol, base_level=base_level, stub=stub,
            symbol_dir=symbol_dir, mt5_dir=mt5_preview, mode="sidepath",
            klines=closed, terminal_source=native["terminal_source"],
            _closed_klines_proven=True,
            update_mode="full", force_full=True, previous_state=None,
            _progress_callback=progress.emit,
        )
        timings["production_l0_to_l4_signals_and_publication"] = time.perf_counter() - phase_started
        summary["sidepath_stage_seconds"] = dict(result.get("sidepath_stage_timing") or {})
        summary["counts"] = dict(result.get("counts") or {})
        summary["quality_gate"] = dict(result.get("quality_gate") or {})
        summary["signal_status"] = result.get("signal_status")
        summary["signal_failures"] = dict(result.get("signal_failures") or {})
        summary["update_mode"] = result.get("update_mode")
        summary["requires_full_audit"] = result.get("requires_full_audit")
        summary["published_paths"] = dict(result.get("published_paths") or {})
        progress.emit("verify_exported_contracts")
        phase_started = time.perf_counter()
        errors, contract = services.api.validate_mt5_output_contract(mt5_preview, [stub])
        summary["export_contract"] = {"passed": not errors, "errors": errors, "summary": contract}
        _write_json(directory / "contract_validation.json", summary["export_contract"])
        timings["export_contract_validation"] = time.perf_counter() - phase_started
        gate = summary["quality_gate"]
        passed = bool(result.get("status") == "published" and result.get("requires_full_audit") is True
                      and gate.get("structural_validation_passed") is True
                      and gate.get("strict_zero_audit_failure") is True
                      and gate.get("sidepath_production_ready") is True
                      and not errors and result.get("signal_status") == "ok"
                      and not result.get("signal_failures"))
        summary["pipeline_validation_passed"] = passed
        summary["status"] = "completed" if passed else "validation_failed"
        exit_code = 0 if passed else 2
    except BaseException as exc:
        summary.update(status="failed", failed_stage=progress.stage,
                       error=f"{type(exc).__name__}: {exc}", traceback=traceback.format_exc(),
                       pipeline_validation_passed=False)
        exit_code = 130 if isinstance(exc, KeyboardInterrupt) else 2
    finally:
        progress.stop()
        total = time.perf_counter() - started
        summary["total_wall_seconds"] = total
        summary["total_wall_minutes"] = total / 60
        summary["elapsed_within_target"] = total <= args.target_seconds
        summary["timing_target_met"] = bool(summary.get("pipeline_validation_passed") and summary["elapsed_within_target"])
        summary["acceptance_passed"] = summary["timing_target_met"]
        summary["summary_path"] = str(directory / "summary.json")
        # Non-overlapping stage intervals expose signal/fractal work that is
        # not covered by the production adapter's smaller named sub-timers.
        summary["progress_intervals"] = [
            {"stage": a["stage"], "seconds": b["elapsed_seconds"] - a["elapsed_seconds"]}
            for a, b in zip(progress.events, progress.events[1:])
        ]
        _write_json(directory / "summary.json", summary)
    if exit_code == 0 and not summary["timing_target_met"]:
        exit_code = 3
    print(f"\n总耗时：{summary['total_wall_minutes']:.2f} 分钟；目标：{args.target_seconds / 60:g} 分钟", flush=True)
    print(f"完整流程校验：{'通过' if summary.get('pipeline_validation_passed') else '未通过'}；用时目标：{'达到' if summary['timing_target_met'] else '未达到'}", flush=True)
    if summary.get("error"):
        print(summary["error"], flush=True)
    print(f"结果：{summary['summary_path']}", flush=True)
    return summary, exit_code


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    result.add_argument("input", type=Path, help="完整 combined_klines.json 或 time/open/high/low/close/volume CSV")
    result.add_argument("--symbol", help="品种名；JSON自带symbol时可省略")
    result.add_argument("--base-level", help="K线周期；默认使用JSON值，否则1M")
    result.add_argument("--rust-bin", type=Path, help="已有的seg_runner.exe/seg_runner；默认当前源码目录target/release")
    result.add_argument("--source-root", type=Path, default=Path(__file__).resolve().parents[1])
    result.add_argument("--output", type=Path, help="全新或空的离线结果目录")
    result.add_argument("--all-bars-closed", action="store_true", help="仅用于确认全部K线已收盘的分析CSV/快照；否则按生产规则排除末条未获证明K线")
    result.add_argument("--target-seconds", type=float, default=1200, help="计时验收目标，不是中止时限（默认1200）")
    result.add_argument("--rust-timeout-seconds", type=int, default=300, help="沿用生产Rust调用默认超时300秒；不限制Python完整分析")
    return result


def main() -> int:
    args = parser().parse_args()
    if not math.isfinite(args.target_seconds) or args.target_seconds <= 0 or args.rust_timeout_seconds <= 0:
        raise SystemExit("target/rust timeout must be positive")
    try:
        _, code = run(args)
        return code
    except Exception as exc:
        print(f"无法启动离线计时：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
