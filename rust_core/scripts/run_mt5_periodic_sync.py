"""V8 periodic MT5 sync runner; legacy display helpers remain compatibility-only."""
import sys, json, time, argparse, os, threading
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
DELIVERY_SRC = ROOT.parent / "delivery" / "src"
for _path in (SRC, DELIVERY_SRC):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from mt5_sync_engine import build_symbol_level_stub, load_config, run_cycle, resolve_mt5_files_dir
from mt5_sync_support.runtime_lock import Mt5RuntimeLock
from mt5_sync_support.runtime_diagnostics import ConsoleProgressFallback
try:
    from mt5_sync_support.console_progress import ConsoleProgress
except Exception:
    ConsoleProgress = ConsoleProgressFallback
from validate_mt5_json_contracts import validate as validate_mt5_json_contracts
from chan_recursive_engine.mt5_sync.signal_push import apply_signal_push_to_cycle_manifest

HIGHER_LEVEL_ENGINE_CHOICES = ("sidepath",)
AUTHORITATIVE_HIGHER_LEVEL_ENGINE_BY_MODE = {
    "sidepath": "sidepath_same_level",
}
DEFAULT_REST_BETWEEN_CYCLES_SECONDS = 30 * 60


class CycleJobFailure(RuntimeError):
    """A persisted authoritative-sidepath cycle failed at the job level."""

    def __init__(
        self,
        message: str,
        *,
        cycle_index: int,
        manifest_path: Path,
        failed_count: int,
        failure_class: str = "",
    ) -> None:
        super().__init__(message)
        self.cycle_index = int(cycle_index)
        self.manifest_path = Path(manifest_path)
        self.failed_count = int(failed_count)
        self.failure_class = str(failure_class)


class _TeeLogState:
    """Shared log sink that disables itself after the first log I/O failure."""

    def __init__(self, log_stream, error_stream) -> None:
        self.log_stream = log_stream
        self.error_stream = error_stream
        self.lock = threading.RLock()
        self.warning_emitted = False

    def _disable(self, exc: OSError) -> None:
        failed_stream = self.log_stream
        self.log_stream = None
        if failed_stream is not None:
            try:
                failed_stream.close()
            except OSError:
                pass
        if not self.warning_emitted:
            self.warning_emitted = True
            self.error_stream.write(
                f"MT5 sync log mirror disabled after log I/O failure: {exc}\n"
            )
            self.error_stream.flush()

    def write(self, text: str) -> None:
        if self.log_stream is None:
            return
        try:
            self.log_stream.write(text)
            self.log_stream.flush()
        except OSError as exc:
            self._disable(exc)

    def flush(self) -> None:
        if self.log_stream is None:
            return
        try:
            self.log_stream.flush()
        except OSError as exc:
            self._disable(exc)


class _TeeTextIO:
    """Write text to the original console stream and an UTF-8 log stream."""

    def __init__(self, console, log_state: _TeeLogState) -> None:
        self._console = console
        self._log_state = log_state

    def write(self, text: str) -> int:
        with self._log_state.lock:
            written = self._console.write(text)
            self._log_state.write(text)
            return written

    def flush(self) -> None:
        with self._log_state.lock:
            self._console.flush()
            self._log_state.flush()

    def __getattr__(self, name: str):
        return getattr(self._console, name)


def _install_optional_log_tee() -> None:
    """Mirror stdout/stderr to MT5_SYNC_LOG_FILE for this process lifetime."""
    raw_path = str(os.environ.get("MT5_SYNC_LOG_FILE") or "").strip()
    if not raw_path:
        return
    log_path = Path(raw_path)
    original_stderr = sys.stderr
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_stream = open(log_path, "a", encoding="utf-8", buffering=1)
    except OSError as exc:
        original_stderr.write(
            f"MT5 sync log mirror unavailable; continuing without file log: {exc}\n"
        )
        original_stderr.flush()
        return
    log_state = _TeeLogState(log_stream, original_stderr)
    sys.stdout = _TeeTextIO(sys.stdout, log_state)
    sys.stderr = _TeeTextIO(original_stderr, log_state)


def _prepare_cycle_manifest_paths(manifest: dict, output_dir: Path, cycle_index: int) -> tuple[Path, Path]:
    """Assign the compatible latest path and one unique per-cycle snapshot path."""
    manifest_path = output_dir / "manifest.json"
    cycles_dir = output_dir / "logs" / "cycles"
    cycles_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    cycle_path = cycles_dir / f"manifest_{stamp}_cycle{int(cycle_index):04d}.json"
    suffix = 1
    while cycle_path.exists():
        cycle_path = cycles_dir / (
            f"manifest_{stamp}_cycle{int(cycle_index):04d}_{suffix:02d}.json"
        )
        suffix += 1
    manifest["manifest_path"] = str(manifest_path)
    manifest["latest_manifest_path"] = str(manifest_path)
    manifest["cycle_manifest_path"] = str(cycle_path)
    manifest["periodic_cycle_index"] = int(cycle_index)
    result_path = os.environ.get("MT5_SYNC_CYCLE_RESULT_FILE")
    if result_path:
        manifest["scheduler_result_path"] = result_path
        manifest["scheduler_launch_token"] = os.environ.get("MT5_SYNC_LAUNCH_TOKEN", "")
        manifest["scheduler_cycle_index"] = int(os.environ["MT5_SYNC_SCHEDULER_CYCLE"])
        manifest["runner_pid"] = os.getpid()
    return manifest_path, cycle_path


def _persist_cycle_manifest(manifest: dict) -> None:
    """Persist both the latest compatible manifest and its cycle snapshot."""
    text = json.dumps(manifest, indent=2, ensure_ascii=False)
    # Preserve the immutable cycle evidence first; ``manifest.json`` becomes
    # the latest pointer only after that snapshot is durable.
    keys = ["cycle_manifest_path", "manifest_path"]
    if manifest.get("scheduler_result_path"):
        keys.append("scheduler_result_path")
    for key in keys:
        path = Path(str(manifest[key]))
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(
            f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp"
        )
        try:
            with temporary.open("x", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def _cycle_failure_class(manifest: dict) -> str:
    if manifest.get("mt5_json_contract_errors"):
        return "deterministic_contract"
    rows = list(manifest.get("results") or []) + list(manifest.get("failed_jobs") or [])
    if any(row.get("failure_class") == "deterministic_contract" for row in rows):
        return "deterministic_contract"
    return ""


def _broker_fatal_messages(manifest: dict) -> list[str]:
    """Return de-duplicated broker fatal errors from the engine manifest."""
    messages: list[str] = []

    def add(value: object) -> None:
        message = str(value or "").strip()
        if message and message not in messages:
            messages.append(message)

    add(manifest.get("broker_fatal_error"))
    for value in manifest.get("broker_fatal_errors") or []:
        add(value)
    for row in manifest.get("failed_jobs") or []:
        if row.get("broker_fatal") or row.get("broker_fatal_error"):
            add(row.get("broker_fatal_error") or row.get("error"))
    return messages


def _raise_if_broker_fatal(manifest: dict) -> None:
    messages = _broker_fatal_messages(manifest)
    if messages:
        raise RuntimeError(f"MT5 broker fatal error: {'; '.join(messages)}")


def _normalize_rest_between_cycles_seconds(value: object) -> int:
    """Return a strictly positive integer cycle-rest interval."""
    if isinstance(value, bool):
        raise ValueError("rest_between_cycles_seconds must be a positive integer")
    if isinstance(value, int):
        seconds = value
    elif isinstance(value, str) and value.strip().isdigit():
        seconds = int(value.strip())
    else:
        raise ValueError("rest_between_cycles_seconds must be a positive integer")
    if seconds <= 0:
        raise ValueError("rest_between_cycles_seconds must be a positive integer")
    return seconds


# ============================================================
# LEGACY-COMPATIBLE DISPLAY HELPERS
# ============================================================
def _format_duration_text(seconds: float | int) -> str:
    total = max(0, int(round(float(seconds))))
    h, remainder = divmod(total, 3600)
    m, s = divmod(remainder, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _build_progress_bar(completed: int, total: int, *, width: int = 24) -> str:
    safe_total = max(1, int(total))
    safe_completed = min(max(0, int(completed)), safe_total)
    filled = int(round(width * safe_completed / safe_total))
    filled = min(width, max(0, filled))
    return "\u2588" * filled + "\u2591" * (width - filled)


def _normalize_higher_level_engine(value: object, *, field_name: str) -> str:
    engine = str(value or "").strip().lower()
    if engine not in HIGHER_LEVEL_ENGINE_CHOICES:
        allowed = "|".join(HIGHER_LEVEL_ENGINE_CHOICES)
        raise ValueError(f"{field_name} must be one of {allowed}, got: {value!r}")
    return engine


def _resolve_higher_level_engine(cfg: dict, args: argparse.Namespace) -> str:
    if bool(getattr(args, "enable_l0_l4_sidepath", False)):
        raise ValueError("CLI --enable-l0-l4-sidepath has been removed; sidepath is always authoritative")
    if "sidepath_l0_to_l4_enabled" in cfg:
        raise ValueError("config sidepath_l0_to_l4_enabled has been removed; sidepath is always authoritative")
    cli_override = getattr(args, "higher_level_engine", None)
    if cli_override:
        return _normalize_higher_level_engine(cli_override, field_name="CLI --higher-level-engine")
    if "higher_level_engine" in cfg:
        return _normalize_higher_level_engine(cfg.get("higher_level_engine"), field_name="config higher_level_engine")
    return "sidepath"


def _authoritative_higher_level_engine(higher_level_engine: str) -> str:
    engine = _normalize_higher_level_engine(higher_level_engine, field_name="higher_level_engine")
    return AUTHORITATIVE_HIGHER_LEVEL_ENGINE_BY_MODE[engine]


def _run_periodically(
    run_once,
    *,
    rest_seconds: int = DEFAULT_REST_BETWEEN_CYCLES_SECONDS,
    sleeper=None,
    now_fn=None,
    start_cycle: int = 1,
    max_cycles: int | None = None,
) -> None:
    """Run one cycle immediately, then sleep a fixed interval after completion."""
    rest = _normalize_rest_between_cycles_seconds(rest_seconds)
    sleep = time.sleep if sleeper is None else sleeper
    now = datetime.now if now_fn is None else now_fn
    cycle = int(start_cycle)
    completed = 0
    while max_cycles is None or completed < int(max_cycles):
        try:
            run_once(cycle)
        except CycleJobFailure as exc:
            if exc.failure_class == "deterministic_contract":
                print(f"确定性契约失败，停止自动重跑；manifest={exc.manifest_path}", flush=True)
                raise
            print(
                f"第 {cycle} 轮失败 | authoritative sidepath 失败任务 {exc.failed_count} 个 | "
                f"manifest={exc.manifest_path}",
                flush=True,
            )
            print(
                "本轮失败已记录；本进程将在原定休眠后开始下一轮，"
                "后续运行按现有事务恢复流程处理。",
                flush=True,
            )
        completed += 1
        if max_cycles is not None and completed >= int(max_cycles):
            break
        next_dt = now() + timedelta(seconds=rest)
        print(
            f"等待 {_format_duration_text(rest)} 后开始下一轮 | "
            f"预计下轮时间 {next_dt.strftime('%Y-%m-%d %H:%M:%S')}",
            flush=True,
        )
        sleep(rest)
        cycle += 1


# ============================================================
# MAIN
# ============================================================
def main():
    parser = argparse.ArgumentParser(description="V8 MT5 periodic sync")
    parser.add_argument("--config", type=Path, default=ROOT / "config" / "mt5_sync.defaults.json")
    parser.add_argument("--run-once", action="store_true")
    parser.add_argument("--rust-bin", type=str, default="target/release/seg_runner.exe")
    parser.add_argument("--symbols", nargs="+", help="Override config symbols for a one-off/smoke run")
    parser.add_argument("--base-levels", nargs="+", help="Override config base_levels for a one-off/smoke run")
    parser.add_argument("--skip-contract-validation", action="store_true", help="Skip MQ5 JSON contract validation after each cycle")
    parser.add_argument("--higher-level-engine", choices=HIGHER_LEVEL_ENGINE_CHOICES, help="Override higher-level engine (sidepath only)")
    args = parser.parse_args()

    cfg = load_config(args.config)
    rust_bin = str(ROOT / args.rust_bin)

    symbols = list(args.symbols) if args.symbols else cfg["symbols"]
    base_levels = list(args.base_levels) if args.base_levels else cfg["base_levels"]
    output_dir = Path(cfg["output_dir"])
    if not output_dir.is_absolute():
        output_dir = ROOT / output_dir

    mt5_dir_raw = cfg.get("mt5_files_dir", "AUTO")
    if str(mt5_dir_raw).strip().upper() == "AUTO":
        mt5_dir = resolve_mt5_files_dir(None)
        msg = f"mt5_files_dir=AUTO -> resolved: {mt5_dir}"
    else:
        mt5_dir = Path(mt5_dir_raw)
        if not mt5_dir.is_absolute():
            mt5_dir = ROOT / mt5_dir
        msg = f"mt5_files_dir: {mt5_dir}"
    print(msg, flush=True)

    broker_mt5_dir = mt5_dir
    broker_dir_raw = str(cfg.get("mt5_broker_files_dir") or "").strip()
    if broker_dir_raw:
        broker_mt5_dir = Path(broker_dir_raw)
        if not broker_mt5_dir.is_absolute():
            broker_mt5_dir = ROOT / broker_mt5_dir
        broker_mt5_dir = broker_mt5_dir.resolve()
        if not broker_mt5_dir.is_dir():
            raise RuntimeError(f"MT5 broker terminal Files directory does not exist: {broker_mt5_dir}")
        print(f"MT5 broker terminal Files: {broker_mt5_dir}", flush=True)

    max_workers = min(3, max(1, int(cfg.get("max_workers", 3) or 3)))
    rest_seconds = _normalize_rest_between_cycles_seconds(
        os.environ.get("MT5_REST_BETWEEN_CYCLES_SECONDS")
        or cfg.get("rest_between_cycles_seconds", DEFAULT_REST_BETWEEN_CYCLES_SECONDS)
    )
    rust_timeout_seconds = cfg.get("rust_timeout_seconds", 300)
    job_timeout_seconds = cfg.get("job_timeout_seconds", 0)
    broker_enabled = bool(cfg.get("mt5_broker_enabled", True))
    # The periodic runner is the production entry point.  A disabled broker
    # would silently route every analysis worker back to the legacy direct
    # MetaTrader5 import path, which is precisely the multi-process hang this
    # supervisor is meant to prevent.  Keep any direct-fetch seam explicit to
    # lower-level tests only; production config fails closed instead.
    if not broker_enabled:
        raise RuntimeError(
            "production MT5 sync requires mt5_broker_enabled=true; "
            "legacy direct fetch is disabled"
        )
    fetch_chunk_timeout = cfg.get("fetch_chunk_timeout_seconds", 120)
    stage_read_timeout = float(cfg.get("stage_read_timeout_seconds", 120) or 120)
    final_job_wall_timeout = float(cfg.get("final_job_wall_timeout_seconds", 1800) or 1800)
    auxiliary_enabled = bool(cfg.get("auxiliary_enabled", False))
    center_recent_l2_count = int(cfg.get("center_recent_l2_count", 10) or 10)
    mt5_display_enabled = bool(cfg.get("mt5_display_enabled", True))
    mt5_display_l0_recent_count = int(cfg.get("mt5_display_l0_recent_count", 500) or 0)
    mt5_display_l1_recent_count = int(cfg.get("mt5_display_l1_recent_count", 0) or 0)
    mt5_display_l2_recent_count = int(cfg.get("mt5_display_l2_recent_count", 0) or 0)
    mt5_display_center_recent_count = int(cfg.get("mt5_display_center_recent_count", 20) or 0)
    mt5_display_bsp_recent_count = int(cfg.get("mt5_display_bsp_recent_count", 5) or 0)
    validate_contracts_enabled = bool(cfg.get("validate_mt5_json_contracts", True)) and not args.skip_contract_validation
    signal_push_enabled = bool(cfg.get("signal_push_enabled", False))
    signal_push_config_path = Path(str(cfg.get("signal_push_config_path") or "config/mt5_signal_push.json"))
    if not signal_push_config_path.is_absolute():
        signal_push_config_path = ROOT / signal_push_config_path
    higher_level_engine = _resolve_higher_level_engine(cfg, args)
    authoritative_higher_level_engine = _authoritative_higher_level_engine(higher_level_engine)
    total_jobs = len(symbols) * len(base_levels)

    def _print_header(cycle_index: int) -> None:
        now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        symbol_preview = ", ".join(str(item) for item in symbols[:5])
        if len(symbols) > 5:
            symbol_preview += f" ... (+{len(symbols) - 5})"

        print(f"\n{'=' * 88}", flush=True)
        print(f"[{now_text}] 开始第 {cycle_index} 轮 MT5 同步", flush=True)
        print(
            f"配置: {len(symbols)} 个品种 | 周期 {', '.join(str(b) for b in base_levels)} | "
            f"完成后休眠 {_format_duration_text(rest_seconds)} | worker={max_workers}",
            flush=True,
        )
        print(
            f"政策: 同规则只更新生成中，共用最近 {os.environ.get('CHAN_PENDING_WINDOW_L2_COUNT', '2')} 条L2窗口；"
            f"规则变化须核验后全历史重算，实际模式以各品种计划为准。",
            flush=True,
        )
        print(f"品种: {symbol_preview}", flush=True)
        print(f"输出目录: {output_dir}", flush=True)
        print(
            f"高级别引擎: {higher_level_engine} | authoritative={authoritative_higher_level_engine}",
            flush=True,
        )
        print(f"{'-' * 88}", flush=True)

    def _print_job_progress(result: dict, completed: int, total: int) -> None:
        bar = _build_progress_bar(completed, total)
        sym = str(result.get("symbol", "?"))
        bl = str(result.get("base_level", "?"))
        if result.get("status") == "ok":
            mode = str(result.get("mode", "?"))
            dur = _format_duration_text(float(result.get("elapsed", 0)))
            bars = int(result.get("bars", 0))
            l0 = int(result.get("L0", 0))
            l1 = int(result.get("L1", 0))
            l2 = int(result.get("L2", 0))
            line = (
                f"[{bar}] {completed:>2}/{total:<2}  OK   {sym}/{bl}  "
                f"mode={mode:<11}  dur={dur:>8}  "
                f"分析K={bars:>6}  "
                f"L0={l0:>4}  L1={l1:>4}  L2={l2:>4}"
            )
        else:
            dur = _format_duration_text(float(result.get("elapsed", 0)))
            err = str(result.get("error", "?") or "?")
            line = (
                f"[{bar}] {completed:>2}/{total:<2}  FAIL {sym}/{bl}  "
                f"dur={dur:>8}  "
                f"reason={err}"
            )
        print(line, flush=True)

    def _print_summary(manifest: dict, elapsed: float, cycle_index: int) -> None:
        ok_count = int(manifest.get("ok", 0))
        failed_count = int(manifest.get("failed", 0))
        total_bars = int(manifest.get("total_bars", 0))
        results = list(manifest.get("results", []))

        # Aggregate mode counts and segment totals
        mode_counts: dict[str, int] = {}
        total_l0 = 0
        total_l1 = 0
        total_l2 = 0
        for r in results:
            if r.get("status") == "ok":
                m = str(r.get("mode", "unknown"))
                mode_counts[m] = mode_counts.get(m, 0) + 1
                total_l0 += int(r.get("L0", 0))
                total_l1 += int(r.get("L1", 0))
                total_l2 += int(r.get("L2", 0))

        failed_jobs = manifest.get("failed_jobs") or [
            r for r in results if r.get("status") != "ok"
        ]

        print(f"{'-' * 88}", flush=True)
        print(
            f"第 {cycle_index} 轮完成 | 用时 {_format_duration_text(elapsed)} | "
            f"成功 {ok_count} | 失败 {failed_count}",
            flush=True,
        )
        if mode_counts:
            mode_text = ", ".join(f"{k}={v}" for k, v in sorted(mode_counts.items()))
            print(
                f"结果: 模式[{mode_text}] | 分析K线总数={total_bars} | "
                f"显示线段汇总 L0={total_l0}, L1={total_l1}, L2={total_l2}",
                flush=True,
            )
        if failed_jobs:
            print("失败项:", flush=True)
            for item in failed_jobs:
                s = str(item.get("symbol", "?"))
                b = str(item.get("base_level", "?"))
                e = str(item.get("error", "?") or "?")
                print(f"  - {s}/{b}: {e}", flush=True)

    def _run_with_panel(cycle_index: int, panel: ConsoleProgress) -> dict:
        _print_header(cycle_index)
        t0 = time.monotonic()
        manifest = run_cycle(
            symbols=symbols, base_levels=base_levels,
            output_dir=output_dir, mt5_dir=mt5_dir, rust_bin=rust_bin,
            window_days=cfg["window_days"], overlap_days=cfg["overlap_days"],
            fetch_chunk_days=cfg["fetch_chunk_days"],
            max_depth=cfg["max_depth"],
            start_date=cfg["start_date"], end_date=cfg.get("end_date", ""),
            max_workers=max_workers,
            rust_timeout_seconds=rust_timeout_seconds,
            fetch_chunk_timeout_seconds=fetch_chunk_timeout,
            job_timeout_seconds=job_timeout_seconds,
            auxiliary_enabled=auxiliary_enabled,
            center_recent_l2_count=center_recent_l2_count,
            mt5_display_enabled=mt5_display_enabled,
            mt5_display_l0_recent_count=mt5_display_l0_recent_count,
            mt5_display_l1_recent_count=mt5_display_l1_recent_count,
            mt5_display_l2_recent_count=mt5_display_l2_recent_count,
            mt5_display_center_recent_count=mt5_display_center_recent_count,
            mt5_display_bsp_recent_count=mt5_display_bsp_recent_count,
            higher_level_engine=higher_level_engine,
            broker_enabled=broker_enabled,
            broker_mt5_files_dir=broker_mt5_dir,
            stage_read_timeout_seconds=stage_read_timeout,
            final_job_wall_timeout_seconds=final_job_wall_timeout,
            progress_callback=panel.event,
        )
        panel.phase("各品种处理已结束，正在核验整轮结果")
        elapsed = time.monotonic() - t0
        manifest["wall_clock_seconds"] = round(elapsed, 1)
        manifest["periodic_runner_version"] = "ver7"  # compatibility protocol field; do not rename
        manifest["higher_level_engine"] = higher_level_engine
        manifest["authoritative_higher_level_engine"] = authoritative_higher_level_engine

        engine_rows = [
            row for row in manifest.get("results", [])
            if row.get("higher_level_engine") == "sidepath"
        ]
        manifest["l0_to_l4_sidepath"] = {
            "enabled": True,
            "execution": "inside_each_symbol_job",
            "higher_level_engine": higher_level_engine,
            "authoritative_higher_level_engine": authoritative_higher_level_engine,
            "job_count": len(engine_rows),
            "status": "healthy" if len(engine_rows) == len(symbols) * len(base_levels) and not manifest.get("failed") else "error",
            "alert_required": bool(manifest.get("failed")),
        }

        # Process results through the legacy-compatible display lane
        results = manifest.get("results", [])
        for idx, result in enumerate(results):
            _print_job_progress(result, idx + 1, len(results))

        _manifest_path, cycle_manifest_path = _prepare_cycle_manifest_paths(
            manifest,
            output_dir,
            cycle_index,
        )
        manifest["cycle_failure_class"] = _cycle_failure_class(manifest)
        _persist_cycle_manifest(manifest)
        if validate_contracts_enabled:
            panel.phase("正在核验 MT5 发布文件，尚未确认整轮成功")
            ok_results = [r for r in manifest.get("results", []) if r.get("status") == "ok"]
            stubs = [
                build_symbol_level_stub(str(r.get("symbol")), str(r.get("base_level")))
                for r in ok_results
            ]
            validation_errors, validation_summary = validate_mt5_json_contracts(
                mt5_dir,
                stubs,
                profile="sidepath",
            )
            manifest["mt5_json_contract_validation"] = validation_summary
            if validation_errors:
                manifest["mt5_json_contract_errors"] = validation_errors
                manifest["cycle_failure_class"] = "deterministic_contract"
                _persist_cycle_manifest(manifest)
                print("MT5 JSON CONTRACT_ERRORS:", flush=True)
                for error in validation_errors:
                    print(f"  - {error}", flush=True)
                raise RuntimeError("MT5 JSON contract validation failed")
            print(f"MT5 JSON CONTRACT_OK: {validation_summary.get('complete_count', 0)}/{validation_summary.get('stub_count', 0)} stubs", flush=True)

        panel.phase("正在完成运行记录与收尾")
        apply_signal_push_to_cycle_manifest(
            manifest=manifest,
            enabled=signal_push_enabled,
            config_path=signal_push_config_path,
        )

        _persist_cycle_manifest(manifest)

        elapsed = time.monotonic() - t0
        manifest["wall_clock_seconds"] = round(elapsed, 1)
        _persist_cycle_manifest(manifest)
        _print_summary(manifest, elapsed, cycle_index)
        configuration_failure_count = int(manifest.get("configuration_failure_count") or 0)
        if configuration_failure_count > 0:
            print(
                f"CONFIGURATION_FAILURES: {configuration_failure_count}; cycle marked failed",
                flush=True,
            )
            raise RuntimeError(
                f"cycle configuration validation failed for {configuration_failure_count} job(s)"
            )
        _raise_if_broker_fatal(manifest)
        if int(manifest.get("failed") or 0) > 0:
            raise CycleJobFailure(
                "authoritative sidepath failed for one or more symbol jobs; legacy fallback is forbidden",
                cycle_index=cycle_index,
                manifest_path=cycle_manifest_path,
                failed_count=int(manifest.get("failed") or 0),
                failure_class=str(manifest.get("cycle_failure_class") or ""),
            )

        panel.finish(manifest)
        print(f"{'=' * 88}\n", flush=True)
        return manifest

    def _run(cycle_index: int) -> dict:
        from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION
        from chan_recursive_engine.production_api import sidepath_algorithm_revision
        try:
            panel = ConsoleProgress(
                symbols, base_levels, output_dir=output_dir, cycle_index=cycle_index,
                max_workers=max_workers, rule_revision=sidepath_algorithm_revision(),
                rule_version=RULE_VERSION, log_path=os.environ.get("MT5_SYNC_LOG_FILE", ""),
                analysis_timeout=float(job_timeout_seconds or 600),
                window_l2_count=int(os.environ.get("CHAN_PENDING_WINDOW_L2_COUNT", "2")),
            )
        except Exception:
            panel = ConsoleProgressFallback()
        try:
            with panel.capture():
                panel.start()
                try:
                    return _run_with_panel(cycle_index, panel)
                except KeyboardInterrupt:
                    panel.phase("本轮已中断，尚未确认整轮成功")
                    raise
                except Exception as exc:
                    if isinstance(exc, CycleJobFailure):
                        message = f"本轮未全部成功：{exc.failed_count}个品种失败，详见下方异常"
                    elif str(exc) == "MT5 JSON contract validation failed":
                        message = "最终发布文件校验失败，不能确认本轮成功；详情已写入日志"
                    else:
                        message = "本轮失败：" + str(exc).split("\n", 1)[0][:100]
                    panel.phase(message)
                    raise
        finally:
            panel.close()

    runtime_lock = Mt5RuntimeLock(mt5_dir)
    if not runtime_lock.acquire():
        print(f"MT5 runtime already running or locked: {mt5_dir}", flush=True)
        # Distinguish duplicate launch from a completed successful cycle.
        raise SystemExit(10)
    try:
        # The replacement launcher accepts only this child's proof of lock ownership.
        ready_file = os.environ.get("MT5_SYNC_READY_FILE")
        launch_token = os.environ.get("MT5_SYNC_LAUNCH_TOKEN")
        if ready_file:
            if not launch_token:
                raise RuntimeError("replacement launch token is missing")
            ready_path = Path(ready_file)
            ready_temp = ready_path.with_name(ready_path.name + ".tmp")
            ready_temp.write_text(json.dumps({"runner_pid": os.getpid(), "launch_token": launch_token}), encoding="utf-8")
            os.replace(ready_temp, ready_path)
        if args.run_once:
            _run(int(os.environ.get("MT5_SYNC_SCHEDULER_CYCLE", "1")))
            return

        _run_periodically(
            lambda cycle_index: _run(cycle_index),
            rest_seconds=rest_seconds,
            start_cycle=1,
        )
    finally:
        runtime_lock.release()


if __name__ == "__main__":
    _install_optional_log_tee()
    try:
        main()
    except Exception:
        import traceback
        log_state = getattr(sys.stderr, "_log_state", None)
        if log_state is None or log_state.log_stream is None:
            raise
        log_state.write(traceback.format_exc())
        print("本轮未全部成功。完整错误已写入日志：" + os.environ.get("MT5_SYNC_LOG_FILE", ""), flush=True)
        raise SystemExit(1)
