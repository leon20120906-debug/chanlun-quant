"""V8 periodic MT5 sync runner; legacy display helpers remain compatibility-only."""
import sys, json, time, argparse, os, threading, inspect, hashlib, re, uuid
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
while str(SRC) in sys.path:
    sys.path.remove(str(SRC))
sys.path.insert(0, str(SRC))

from mt5_rule_source import activate_mt5_rule_source

DELIVERY_SRC = activate_mt5_rule_source(ROOT.parent)

from mt5_sync_engine import build_symbol_level_stub, load_config, run_cycle, resolve_mt5_files_dir
from mt5_sync_support.io import resolve_mt5_terminal_executable
from mt5_sync_support.mt5_broker import Mt5BrokerError
from mt5_sync_support.failure_classification import (
    MARKET_FRONTIER_BLOCKED,
    RUNTIME_SOURCE_DRIFT,
    classify_failure_row,
    cycle_failure_class,
    retry_policy,
)
from mt5_sync_support.runtime_lock import Mt5RuntimeLock
from mt5_sync_support.runtime_diagnostics import ConsoleProgressFallback
from mt5_sync_support.local_marker_notifications import (
    apply_local_marker_notifications_to_cycle_manifest,
    notify_committed_local_markers,
)
try:
    from mt5_sync_support.console_progress import ConsoleProgress
except Exception:
    ConsoleProgress = ConsoleProgressFallback
from validate_mt5_json_contracts import validate as validate_mt5_json_contracts
from chan_recursive_engine.mt5_sync.signal_push import apply_signal_push_to_cycle_manifest
from chan_recursive_engine.production_api import MT5_L2_OUTPUT_SCOPE, mt5_sidepath_algorithm_revision

HIGHER_LEVEL_ENGINE_CHOICES = ("sidepath",)
AUTHORITATIVE_HIGHER_LEVEL_ENGINE_BY_MODE = {
    "sidepath": "sidepath_same_level",
}
DEFAULT_REST_BETWEEN_CYCLES_SECONDS = 30 * 60


def _local_marker_delivery_context(
    args: argparse.Namespace,
    *,
    config_path: Path,
    configured_symbols: list[str],
    selected_symbols: list[str],
    selected_base_levels: list[str],
    delivery_source: Path,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Authorize local delivery for one bound desktop scheduler child."""
    if not bool(getattr(args, "run_once", False)):
        return {"allowed": True, "source": "direct_periodic"}

    env = os.environ if environ is None else environ
    parent_mode = str(env.get("MT5_SYNC_PARENT_RUN_MODE") or "").strip().lower()
    if parent_mode == "once":
        return {"allowed": False, "source": "manual_run_once"}

    token = str(env.get("MT5_SYNC_LAUNCH_TOKEN") or "")
    cycle_text = str(env.get("MT5_SYNC_SCHEDULER_CYCLE") or "")
    try:
        cycle = int(cycle_text)
    except ValueError:
        cycle = 0
    scheduler_log_dir = (ROOT.parent / "artifacts" / "mt5_sync" / "logs").resolve()
    ready_path = Path(str(env.get("MT5_SYNC_READY_FILE") or ""))
    result_path = Path(str(env.get("MT5_SYNC_CYCLE_RESULT_FILE") or ""))
    expected_delivery = scheduler_log_dir / f".rule_src_{token}"
    fixed_config = (ROOT / "config" / "mt5_sync.18.json").resolve()
    algorithm_revision = str(env.get("CHAN_EXPECTED_ALGORITHM_REVISION") or "")
    rule_version = str(env.get("CHAN_EXPECTED_RULE_VERSION") or "")

    identity_valid = bool(
        parent_mode == "periodic"
        and re.fullmatch(r"[0-9a-f]{32}", token)
        and cycle > 0
        and ready_path.is_absolute()
        and result_path.is_absolute()
        and ready_path.resolve().parent == scheduler_log_dir
        and result_path.resolve().parent == scheduler_log_dir
        and ready_path.name == f".ready_{token}.json"
        and result_path.name == f".cycle_{token}.json"
        and Path(delivery_source).resolve() == expected_delivery.resolve()
        and Path(config_path).resolve() == fixed_config
        and list(configured_symbols) == list(selected_symbols)
        and list(getattr(args, "symbols", None) or []) == list(configured_symbols)
        and getattr(args, "base_levels", None) is None
        and list(selected_base_levels) == ["1M"]
        and getattr(args, "skip_contract_validation", False) is False
        and re.fullmatch(r"sha256:[0-9a-f]{64}", algorithm_revision)
        and bool(rule_version)
    )
    return {
        "allowed": identity_valid,
        "source": (
            "verified_scheduler_periodic"
            if identity_valid
            else "unverified_run_once"
        ),
    }


def _minute_feed_root(*, enabled: bool, delivery_context: Mapping[str, Any],
                      output_dir: Path) -> Path | None:
    """Use the same authenticated periodic authority as local notifications."""
    return (
        Path(output_dir) / "_minute_feed"
        if enabled and delivery_context.get("allowed") is True
        else None
    )


def _hold_minute_feed(broker, result: Path, cycle: int, exit_code: int) -> None:
    """Keep the cycle's sole MT5 connection alive while the parent owns the lease."""
    if not result.is_file() or not broker.is_alive:
        return
    lease = result.with_suffix(".feeding")
    handoff = {
        "cycle": cycle, "runner_pid": os.getpid(), "exit_code": exit_code,
        "launch_token": os.environ["MT5_SYNC_LAUNCH_TOKEN"],
    }
    tmp = lease.with_suffix(".feeding.tmp")
    tmp.write_text(json.dumps(handoff), encoding="utf-8")
    os.replace(tmp, lease)
    # The scheduler renews the lease once a second; never leave an orphan
    # publisher behind if its window is closed or the coordinator exits.
    last_reply = time.monotonic()
    next_ping = last_reply
    while broker.is_alive:
        try:
            if time.time() - lease.stat().st_mtime > 30:
                return
        except FileNotFoundError:
            return
        now = time.monotonic()
        try:
            if now >= next_ping:
                broker.submit({"op": "minute_ping"})
                next_ping = now + 5
            for msg in broker.poll_broker_messages():
                if msg.get("kind") == "minute_pong" and msg.get("generation") == broker.generation:
                    last_reply = now
        except (Mt5BrokerError, EOFError, OSError):
            # The worker can close between is_alive and send. Release this
            # lease before the scheduler starts another generation.
            print("Minute feed connection closed; handing back to scheduler", flush=True)
            return
        if now - last_reply > 45:
            print("Minute feed broker did not respond; ending the idle interval", flush=True)
            return
        time.sleep(0.25)


def _current_notification_source_fingerprint() -> dict[str, str]:
    import mt5_sync_engine
    from mt5_sync_support import higher_level, live_bsp_publication, local_marker_notifications

    def source_sha(module) -> str:
        path = Path(module.__file__).resolve()
        return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()

    return {
        "sidepath_algorithm_revision": mt5_sidepath_algorithm_revision(),
        "fractal_signal_revision": live_bsp_publication.live_signal_revision(),
        "engine_source_revision": source_sha(mt5_sync_engine),
        "higher_level_source_revision": source_sha(higher_level),
        "notification_source_revision": source_sha(local_marker_notifications),
        "periodic_source_revision": "sha256:" + hashlib.sha256(
            Path(__file__).resolve().read_bytes()
        ).hexdigest(),
    }


class _ImmediateLocalMarkerResultCallback:
    """Notify one independently committed job without weakening cycle gates."""

    def __init__(
        self,
        *,
        mt5_dir: Path,
        state_path: Path,
        contract_validator: Callable[..., tuple[list[str], dict[str, Any]]],
        notification_consumer: Callable[..., dict[str, Any]],
        source_fingerprint: Callable[[], Mapping[str, str]],
    ) -> None:
        self.mt5_dir = Path(mt5_dir)
        self.state_path = Path(state_path)
        self.contract_validator = contract_validator
        self.notification_consumer = notification_consumer
        self.source_fingerprint = source_fingerprint
        self.initial_source = dict(source_fingerprint())

    def __call__(self, raw_result: Mapping[str, Any]) -> dict[str, Any]:
        result = dict(raw_result or {})
        scope = f"{result.get('symbol', '')}|{result.get('base_level', '')}"
        if result.get("status") != "ok" or result.get("ok") is not True:
            return {
                "delivery": "deferred_to_cycle_end",
                "scope": scope,
                "reason": "job_not_independently_successful",
            }
        if dict(self.source_fingerprint()) != self.initial_source:
            return {
                "delivery": "deferred_to_cycle_end",
                "scope": scope,
                "reason": RUNTIME_SOURCE_DRIFT,
            }
        try:
            stub = build_symbol_level_stub(
                str(result.get("symbol") or ""),
                str(result.get("base_level") or ""),
            )
            errors, summary = self.contract_validator(
                self.mt5_dir, [stub], profile="sidepath"
            )
        except Exception as exc:
            return {
                "delivery": "deferred_to_cycle_end",
                "scope": scope,
                "reason": "per_symbol_contract_validation_failed",
                "failure": f"{type(exc).__name__}: {exc}",
            }
        if errors:
            return {
                "delivery": "deferred_to_cycle_end",
                "scope": scope,
                "reason": "per_symbol_contract_validation_failed",
                "contract_errors": list(errors),
                "contract_summary": summary,
            }
        notification = self.notification_consumer(
            manifest={"results": [result]},
            state_path=self.state_path,
        )
        scan_failures = list(notification.get("scan_failures") or [])
        if scan_failures:
            return {
                "delivery": "deferred_to_cycle_end",
                "scope": scope,
                "reason": "committed_receipt_validation_failed",
                "notification": notification,
            }
        return {
            "delivery": "attempted_immediately",
            "scope": scope,
            "reason": str(notification.get("reason") or "completed"),
            "notification": notification,
        }


def _build_immediate_local_marker_result_callback(
    *,
    enabled: bool,
    allow_delivery: bool,
    validate_contracts: bool,
    mt5_dir: Path,
    state_path: Path,
    contract_validator=validate_mt5_json_contracts,
    notification_consumer=notify_committed_local_markers,
    source_fingerprint=_current_notification_source_fingerprint,
):
    if not enabled or not allow_delivery or not validate_contracts:
        return None
    return _ImmediateLocalMarkerResultCallback(
        mt5_dir=mt5_dir,
        state_path=state_path,
        contract_validator=contract_validator,
        notification_consumer=notification_consumer,
        source_fingerprint=source_fingerprint,
    )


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
        failed_jobs: list[dict] | None = None,
        results: list[dict] | None = None,
    ) -> None:
        super().__init__(message)
        self.cycle_index = int(cycle_index)
        self.manifest_path = Path(manifest_path)
        self.failed_count = int(failed_count)
        self.failure_class = str(failure_class)
        self.failed_jobs = [dict(row) for row in (failed_jobs or [])]
        self.results = [dict(row) for row in (results or [])]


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
        manifest["scheduler_parent_run_mode"] = os.environ.get(
            "MT5_SYNC_PARENT_RUN_MODE", ""
        )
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
    return cycle_failure_class(rows)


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


def _base_bar_period_seconds(base_levels: list[str]) -> int:
    values: list[int] = []
    for raw in base_levels:
        text = str(raw).strip().upper()
        if not text.endswith("M") or not text[:-1].isdigit() or int(text[:-1]) <= 0:
            raise ValueError(f"base-bar close scheduling does not support {raw!r}")
        values.append(int(text[:-1]) * 60)
    if not values:
        raise ValueError("base-bar close scheduling requires base_levels")
    return min(values)


def _latest_ready_bar_slot(
    value: datetime, *, period_seconds: int, grace_seconds: int
) -> datetime:
    shifted = value - timedelta(seconds=grace_seconds)
    epoch = datetime(1970, 1, 1, tzinfo=shifted.tzinfo)
    elapsed = int((shifted - epoch).total_seconds())
    return epoch + timedelta(seconds=(elapsed // period_seconds) * period_seconds)


def _next_bar_ready_time(
    value: datetime, *, period_seconds: int, grace_seconds: int
) -> tuple[datetime, datetime]:
    latest = _latest_ready_bar_slot(
        value, period_seconds=period_seconds, grace_seconds=grace_seconds
    )
    slot = latest + timedelta(seconds=period_seconds)
    return slot, slot + timedelta(seconds=grace_seconds)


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
    symbols: list[str] | None = None,
    bar_close_period_seconds: int = 0,
    bar_close_grace_seconds: int = 5,
) -> None:
    """Dispatch all configured symbols on each scheduled cycle."""
    rest = _normalize_rest_between_cycles_seconds(rest_seconds)
    sleep = time.sleep if sleeper is None else sleeper
    now = datetime.now if now_fn is None else now_fn
    cycle = int(start_cycle)
    completed = 0
    configured_symbols = list(dict.fromkeys(str(item) for item in (symbols or [])))
    close_period = int(bar_close_period_seconds or 0)
    close_grace = int(bar_close_grace_seconds or 0)
    if close_period < 0 or close_grace < 0:
        raise ValueError("bar-close schedule values must be nonnegative")
    scheduled_slot: datetime | None = None
    legacy_transient_failure_count = 0
    signature = inspect.signature(run_once)
    parameters = list(signature.parameters.values())
    accepts_symbols = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in parameters) or len([
        p for p in parameters
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]) >= 2

    def invoke(current_cycle: int):
        if configured_symbols and accepts_symbols:
            return run_once(current_cycle, list(configured_symbols))
        return run_once(current_cycle)

    if close_period > 0:
        scheduled_slot, first_ready = _next_bar_ready_time(
            now(), period_seconds=close_period, grace_seconds=close_grace
        )
        initial_delay = max(0.0, (first_ready - now()).total_seconds())
        print(
            f"等待下一根基础K线收盘后 {close_grace} 秒开始首轮 | "
            f"预计时间 {first_ready.strftime('%Y-%m-%d %H:%M:%S')}",
            flush=True,
        )
        if initial_delay > 0:
            sleep(initial_delay)

    while max_cycles is None or completed < int(max_cycles):
        backoff_multiplier = 1
        cycle_failed = False
        try:
            invoke(cycle)
            legacy_transient_failure_count = 0
        except CycleJobFailure as exc:
            cycle_failed = True
            if exc.failure_class == RUNTIME_SOURCE_DRIFT:
                print("规则源码已变化，当前 Python 进程须退出并由 CMD 重新预检。", flush=True)
                raise
            if configured_symbols and exc.failed_jobs:
                legacy_transient_failure_count = 0
                market_frontier_blocked = {
                    str(row["symbol"])
                    for row in exc.failed_jobs
                    if row.get("symbol") in configured_symbols
                    and classify_failure_row(row) == MARKET_FRONTIER_BLOCKED
                }
                if market_frontier_blocked:
                    blocked_names = ", ".join(sorted(market_frontier_blocked))
                    print(
                        f"当前尾部未通过结构校验：{blocked_names}。"
                        "已保留失败结果，下个正常轮次重新检查。",
                        flush=True,
                    )
            else:
                # Compatibility for callers that do not provide per-symbol
                # rows. Production passes symbols and structured failures.
                if exc.failure_class == MARKET_FRONTIER_BLOCKED:
                    legacy_transient_failure_count = 0
                    print(
                        "当前尾部未通过结构校验。已保留失败结果，下个正常轮次重新检查。",
                        flush=True,
                    )
                else:
                    policy = retry_policy(exc.failure_class)
                    if not policy["retry"]:
                        print(f"失败类别 {exc.failure_class or 'unknown'} 不允许自动重跑；manifest={exc.manifest_path}", flush=True)
                        raise
                    legacy_transient_failure_count += 1
                    if legacy_transient_failure_count > int(policy["max_attempts"]):
                        print(f"暂时错误已达到有界重试上限 {policy['max_attempts']}；停止自动重跑。", flush=True)
                        raise
                    backoff_multiplier = 2 ** max(0, legacy_transient_failure_count - 1)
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
        if close_period > 0:
            current = now()
            latest_ready = _latest_ready_bar_slot(
                current, period_seconds=close_period, grace_seconds=close_grace
            )
            if not cycle_failed and scheduled_slot is not None and latest_ready > scheduled_slot:
                scheduled_slot = latest_ready
                print(
                    "本轮跨过新的基础K线收盘，立即按最新闭合前缀开始下一轮。",
                    flush=True,
                )
                cycle += 1
                continue
            # Failed cycles never spin on the same close.  Backoff advances by
            # complete bar slots and retains the close+grace alignment.
            step = max(1, backoff_multiplier if cycle_failed else 1)
            base_slot = max(latest_ready, scheduled_slot or latest_ready)
            scheduled_slot = base_slot + timedelta(seconds=close_period * step)
            next_dt = scheduled_slot + timedelta(seconds=close_grace)
            delay = max(0.0, (next_dt - current).total_seconds())
            print(
                f"等待下一根基础K线闭合后开始下一轮 | "
                f"预计下轮时间 {next_dt.strftime('%Y-%m-%d %H:%M:%S')}",
                flush=True,
            )
            if delay > 0:
                sleep(delay)
            cycle += 1
            continue
        backoff = rest * backoff_multiplier
        next_dt = now() + timedelta(seconds=backoff)
        print(
            f"等待 {_format_duration_text(backoff)} 后开始下一轮 | "
            f"预计下轮时间 {next_dt.strftime('%Y-%m-%d %H:%M:%S')}",
            flush=True,
        )
        sleep(backoff)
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

    if os.name == "nt" and not os.environ.get("TMPDIR"):
        runtime_temp = ROOT.parent / "var" / "tmp"
        runtime_temp.mkdir(parents=True, exist_ok=True)
        temp_path = str(runtime_temp)
        os.environ.update(TMPDIR=temp_path, TEMP=temp_path, TMP=temp_path)
        tempfile.tempdir = temp_path

    cfg = load_config(args.config)
    config_path_resolved = args.config.expanduser().resolve()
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
    terminal_raw = str(cfg.get("mt5_terminal_executable") or "").strip()
    if terminal_raw and terminal_raw.upper() != "AUTO":
        terminal_path = Path(terminal_raw)
        if not terminal_path.is_absolute():
            terminal_path = ROOT / terminal_path
        broker_terminal_executable = resolve_mt5_terminal_executable(terminal_path)
    else:
        broker_terminal_executable = None
    print(
        "MT5 terminal executable: " + (str(broker_terminal_executable) if broker_terminal_executable else "AUTO (post-initialize identity validation)"),
        flush=True,
    )

    max_workers = min(3, max(1, int(cfg.get("max_workers", 3) or 3)))
    rest_seconds = _normalize_rest_between_cycles_seconds(
        os.environ.get("MT5_REST_BETWEEN_CYCLES_SECONDS")
        or cfg.get("rest_between_cycles_seconds", DEFAULT_REST_BETWEEN_CYCLES_SECONDS)
    )
    schedule_on_base_bar_close = bool(cfg.get("schedule_on_base_bar_close", False))
    base_bar_close_grace_seconds = int(cfg.get("base_bar_close_grace_seconds", 5) or 0)
    if base_bar_close_grace_seconds < 0:
        raise ValueError("base_bar_close_grace_seconds must be nonnegative")
    base_bar_period_seconds = (
        _base_bar_period_seconds(list(base_levels))
        if schedule_on_base_bar_close
        else 0
    )
    analysis_timeouts_enabled = cfg.get("analysis_timeouts_enabled", True)
    if type(analysis_timeouts_enabled) is not bool:
        raise ValueError("analysis_timeouts_enabled must be a boolean")
    rust_timeout_seconds = cfg.get("rust_timeout_seconds", 300)
    job_timeout_seconds = cfg.get("job_timeout_seconds", 0)
    sidepath_timeout_seconds = float(cfg.get("sidepath_l0_to_l4_timeout_seconds") or 0)
    if sidepath_timeout_seconds <= 0:
        raise ValueError("sidepath_l0_to_l4_timeout_seconds must be positive")
    if float(job_timeout_seconds or 0) > 0 and sidepath_timeout_seconds > float(job_timeout_seconds):
        raise ValueError("sidepath_l0_to_l4_timeout_seconds cannot exceed job_timeout_seconds")
    sidepath_budgets = {
        "cold_full": float(cfg.get("sidepath_cold_full_budget_seconds") or sidepath_timeout_seconds),
        "rebaseline": float(cfg.get("sidepath_rebaseline_budget_seconds") or sidepath_timeout_seconds),
        "incremental": float(cfg.get("sidepath_incremental_budget_seconds") or sidepath_timeout_seconds),
    }
    sidepath_postprocess_reserve = float(cfg.get("sidepath_postprocess_reserve_seconds") or 0)
    if any(value <= 0 or value > sidepath_timeout_seconds for value in sidepath_budgets.values()):
        raise ValueError("sidepath mode budgets must be positive and no greater than sidepath timeout")
    if sidepath_postprocess_reserve < 0 or sidepath_postprocess_reserve >= sidepath_timeout_seconds:
        raise ValueError("sidepath_postprocess_reserve_seconds must be nonnegative and less than sidepath timeout")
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
    if not analysis_timeouts_enabled:
        job_timeout_seconds = 0
        sidepath_timeout_seconds = 0.0
        sidepath_budgets = {mode: 0.0 for mode in sidepath_budgets}
        sidepath_postprocess_reserve = 0.0
        final_job_wall_timeout = 0.0
    auxiliary_enabled = bool(cfg.get("auxiliary_enabled", False))
    center_recent_l2_count = int(cfg.get("center_recent_l2_count", 10) or 10)
    mt5_display_enabled = bool(cfg.get("mt5_display_enabled", True))
    mt5_display_l0_recent_count = int(cfg.get("mt5_display_l0_recent_count", 500) or 0)
    mt5_display_l1_recent_count = int(cfg.get("mt5_display_l1_recent_count", 0) or 0)
    mt5_display_l2_recent_count = int(cfg.get("mt5_display_l2_recent_count", 0) or 0)
    mt5_display_center_recent_count = int(cfg.get("mt5_display_center_recent_count", 20) or 0)
    validate_contracts_enabled = bool(cfg.get("validate_mt5_json_contracts", True)) and not args.skip_contract_validation
    signal_push_enabled = bool(cfg.get("signal_push_enabled", False))
    signal_push_config_path = Path(str(cfg.get("signal_push_config_path") or "config/mt5_signal_push.json"))
    if not signal_push_config_path.is_absolute():
        signal_push_config_path = ROOT / signal_push_config_path
    local_marker_notifications_enabled = bool(
        cfg.get("local_marker_notifications_enabled", False)
    )
    local_marker_notification_state_path = Path(
        str(
            cfg.get("local_marker_notification_state_path")
            or "../artifacts/mt5_local_marker_notification_state.json"
        )
    )
    if not local_marker_notification_state_path.is_absolute():
        local_marker_notification_state_path = ROOT / local_marker_notification_state_path
    local_marker_delivery_context = _local_marker_delivery_context(
        args,
        config_path=config_path_resolved,
        configured_symbols=list(cfg["symbols"]),
        selected_symbols=list(symbols),
        selected_base_levels=list(base_levels),
        delivery_source=DELIVERY_SRC,
    )
    allow_local_marker_delivery = bool(local_marker_delivery_context["allowed"] and validate_contracts_enabled)
    minute_feed_root = _minute_feed_root(
        enabled=bool(cfg.get("minute_signals_enabled", False)),
        delivery_context=local_marker_delivery_context, output_dir=output_dir,
    )
    retained_brokers = []
    keep_feed = bool(
        minute_feed_root and args.run_once and local_marker_delivery_context["allowed"]
        and os.environ.get("MT5_SYNC_HOLD_MINUTE_FEED") == "1"
    )
    minute_feed_session_id = str(
        os.environ.get("MT5_MINUTE_SCHEDULER_SESSION")
        or ("direct_" + uuid.uuid4().hex)
    )
    higher_level_engine = _resolve_higher_level_engine(cfg, args)
    authoritative_higher_level_engine = _authoritative_higher_level_engine(higher_level_engine)
    def _print_header(cycle_index: int, run_symbols: list[str]) -> None:
        now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        symbol_preview = ", ".join(str(item) for item in run_symbols[:5])
        if len(run_symbols) > 5:
            symbol_preview += f" ... (+{len(run_symbols) - 5})"

        print(f"\n{'=' * 88}", flush=True)
        print(f"[{now_text}] 开始第 {cycle_index} 轮 MT5 同步", flush=True)
        print(
            f"配置: {len(run_symbols)} 个品种 | 周期 {', '.join(str(b) for b in base_levels)} | "
            + (
                f"按基础K线收盘+{base_bar_close_grace_seconds}秒调度"
                if schedule_on_base_bar_close
                else f"完成后休眠 {_format_duration_text(rest_seconds)}"
            )
            + f" | worker={max_workers}",
            flush=True,
        )
        print(
            f"政策: 同规则只更新生成中，共用最近 {os.environ.get('CHAN_PENDING_WINDOW_L2_COUNT', '2')} 条L2窗口；"
            f"规则变化须核验后全历史重算，实际模式以各品种计划为准。",
            flush=True,
        )
        print(f"品种: {symbol_preview}", flush=True)
        print(f"输出目录: {output_dir}", flush=True)
        print(f"解释器: {sys.executable}", flush=True)
        print(f"配置: {config_path_resolved}", flush=True)
        print(
            f"有效超时: fetch_chunk={fetch_chunk_timeout}s | rust={rust_timeout_seconds}s | "
            f"sidepath={sidepath_timeout_seconds}s | analysis={job_timeout_seconds}s | "
            f"stage_read={stage_read_timeout}s | wall={final_job_wall_timeout}s",
            flush=True,
        )
        if not analysis_timeouts_enabled:
            print("计算总限时：已关闭，持续计算至完成；行情连接和读取故障超时保留。", flush=True)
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
        elif result.get("status") == "waiting":
            dur = _format_duration_text(float(result.get("elapsed", 0)))
            line = (
                f"[{bar}] {completed:>2}/{total:<2}  WAIT {sym}/{bl}  "
                f"dur={dur:>8}  reason={result.get('waiting_reason') or result.get('reason', '')}"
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
        waiting_count = int(manifest.get("waiting", 0))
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
            r for r in results if r.get("status") not in {"ok", "waiting"}
        ]

        print(f"{'-' * 88}", flush=True)
        print(
            f"第 {cycle_index} 轮完成 | 用时 {_format_duration_text(elapsed)} | "
            f"成功 {ok_count} | 待定 {waiting_count} | 失败 {failed_count}",
            flush=True,
        )
        if mode_counts:
            mode_text = ", ".join(f"{k}={v}" for k, v in sorted(mode_counts.items()))
            print(
                f"结果: 模式[{mode_text}] | 分析K线总数={total_bars} | "
                f"显示线段汇总 L0={total_l0}, L1={total_l1}, L2={total_l2}",
                flush=True,
            )
        if waiting_count:
            print("待定项（保留上次有效结果，本轮未生成通过的新结果）:", flush=True)
            for item in manifest.get("waiting_jobs") or []:
                print(f"  - {item.get('symbol')}/{item.get('base_level')}: {item.get('waiting_reason') or item.get('reason')}", flush=True)
        if failed_jobs:
            print("失败项:", flush=True)
            for item in failed_jobs:
                s = str(item.get("symbol", "?"))
                b = str(item.get("base_level", "?"))
                e = str(item.get("error", "?") or "?")
                print(f"  - {s}/{b}: {e}", flush=True)

    def _run_with_panel(cycle_index: int, panel: ConsoleProgress, run_symbols: list[str]) -> dict:
        _print_header(cycle_index, run_symbols)
        t0 = time.monotonic()
        immediate_result_callback = _build_immediate_local_marker_result_callback(
            enabled=local_marker_notifications_enabled,
            allow_delivery=allow_local_marker_delivery,
            validate_contracts=validate_contracts_enabled,
            mt5_dir=mt5_dir,
            state_path=local_marker_notification_state_path,
        )
        manifest = run_cycle(
            symbols=run_symbols, base_levels=base_levels,
            output_dir=output_dir, mt5_dir=mt5_dir, rust_bin=rust_bin,
            window_days=cfg["window_days"], overlap_days=cfg["overlap_days"],
            fetch_chunk_days=cfg["fetch_chunk_days"],
            max_depth=cfg["max_depth"],
            start_date=cfg["start_date"], end_date=cfg.get("end_date", ""),
            max_workers=max_workers,
            rust_timeout_seconds=rust_timeout_seconds,
            fetch_chunk_timeout_seconds=fetch_chunk_timeout,
            job_timeout_seconds=job_timeout_seconds,
            analysis_timeouts_enabled=analysis_timeouts_enabled,
            sidepath_l0_to_l4_timeout_seconds=sidepath_timeout_seconds,
            sidepath_cold_full_budget_seconds=sidepath_budgets["cold_full"],
            sidepath_rebaseline_budget_seconds=sidepath_budgets["rebaseline"],
            sidepath_incremental_budget_seconds=sidepath_budgets["incremental"],
            sidepath_postprocess_reserve_seconds=sidepath_postprocess_reserve,
            sidepath_checkpoint_root=output_dir / "_sidepath_search_checkpoints",
            auxiliary_enabled=auxiliary_enabled,
            center_recent_l2_count=center_recent_l2_count,
            mt5_display_enabled=mt5_display_enabled,
            mt5_display_l0_recent_count=mt5_display_l0_recent_count,
            mt5_display_l1_recent_count=mt5_display_l1_recent_count,
            mt5_display_l2_recent_count=mt5_display_l2_recent_count,
            mt5_display_center_recent_count=mt5_display_center_recent_count,
            higher_level_engine=higher_level_engine,
            broker_enabled=broker_enabled,
            broker_mt5_files_dir=broker_mt5_dir,
            broker_mt5_terminal_executable=broker_terminal_executable,
            stage_read_timeout_seconds=stage_read_timeout,
            final_job_wall_timeout_seconds=final_job_wall_timeout,
            progress_callback=panel.event,
            result_callback=immediate_result_callback,
            minute_feed_root=minute_feed_root,
            minute_feed_session_id=minute_feed_session_id,
            retain_minute_broker=retained_brokers.append if keep_feed else None,
        )
        reconcile = getattr(panel, "reconcile_results", None)
        if callable(reconcile):
            reconcile(manifest)
        panel.phase("各品种处理已结束，正在核验整轮结果")
        elapsed = time.monotonic() - t0
        manifest["wall_clock_seconds"] = round(elapsed, 1)
        manifest["periodic_runner_version"] = "ver7"  # compatibility protocol field; do not rename
        from chan_recursive_engine._release import PROJECT_VERSION, R4F_RULE
        from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION as active_rule_version

        manifest["runtime_identity"] = {
            "project_version": PROJECT_VERSION,
            "command": " ".join(sys.argv),
            "python": sys.executable,
            "config": str(config_path_resolved),
            "output_dir": str(output_dir.resolve()),
            "run_mode": "once" if args.run_once else "periodic",
            "local_marker_delivery_source": local_marker_delivery_context["source"],
            "active_symbols": list(run_symbols),
            "rule_version": active_rule_version,
            "algorithm_revision": os.environ.get("CHAN_EXPECTED_ALGORITHM_REVISION") or mt5_sidepath_algorithm_revision(),
            "output_scope": MT5_L2_OUTPUT_SCOPE,
            "delivery_source": str(DELIVERY_SRC),
            "effective_timeouts": {
                "fetch_chunk_timeout_seconds": float(fetch_chunk_timeout),
                "rust_timeout_seconds": float(rust_timeout_seconds),
                "sidepath_l0_to_l4_timeout_seconds": float(sidepath_timeout_seconds),
                "sidepath_cold_full_budget_seconds": sidepath_budgets["cold_full"],
                "sidepath_rebaseline_budget_seconds": sidepath_budgets["rebaseline"],
                "sidepath_incremental_budget_seconds": sidepath_budgets["incremental"],
                "sidepath_postprocess_reserve_seconds": sidepath_postprocess_reserve,
                "job_timeout_seconds": float(job_timeout_seconds),
                "stage_read_timeout_seconds": float(stage_read_timeout),
                "final_job_wall_timeout_seconds": float(final_job_wall_timeout),
            },
        }
        manifest["higher_level_engine"] = higher_level_engine
        manifest["authoritative_higher_level_engine"] = authoritative_higher_level_engine
        manifest["immediate_local_marker_notifications"] = list(
            manifest.get("result_callback_outcomes") or []
        )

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
            "status": ("waiting" if manifest.get("waiting") else "healthy") if len(engine_rows) == len(run_symbols) * len(base_levels) and not manifest.get("failed") else "error",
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
        failed_rows = list(manifest.get("failed_jobs") or [])
        # A shared runtime failure cannot establish a symbol-specific cursor.
        policy_rows = [] if manifest["cycle_failure_class"] == RUNTIME_SOURCE_DRIFT else failed_rows
        continuation_rows = [
            row for row in policy_rows
            if classify_failure_row(row) == "timeout_or_budget" and bool(row.get("resumable"))
        ]
        market_frontier_rows = [
            row for row in policy_rows
            if classify_failure_row(row) == MARKET_FRONTIER_BLOCKED
        ]
        manifest["failure_policy"] = {
            "classes": sorted({classify_failure_row(row) for row in failed_rows}),
            "quarantined_jobs": [],
            "retryable_jobs": [
                {"symbol": row.get("symbol"), "base_level": row.get("base_level"),
                 "failure_class": classify_failure_row(row)}
                for row in policy_rows if retry_policy(classify_failure_row(row))["retry"]
            ],
            "continuation_jobs": [
                {"symbol": row.get("symbol"), "base_level": row.get("base_level"),
                 "failure_class": classify_failure_row(row),
                 "checkpoint_path": row.get("checkpoint_path"),
                 "checkpoint_progress": row.get("checkpoint_progress")}
                for row in continuation_rows
            ],
            "market_frontier_blocked_jobs": [
                {"symbol": row.get("symbol"), "base_level": row.get("base_level"),
                 "failure_class": classify_failure_row(row)}
                for row in market_frontier_rows
            ],
            "market_frontier_waiting_jobs": [
                {"symbol": row.get("symbol"), "base_level": row.get("base_level"),
                 "waiting_evidence_path": row.get("waiting_evidence_path"),
                 "waiting_evidence_revision": row.get("waiting_evidence_revision")}
                for row in manifest.get("waiting_jobs") or []
            ],
        }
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
                manifest["execution_status"] = "failed"
                manifest["all_analyses_passed"] = False
                _persist_cycle_manifest(manifest)
                print("MT5 JSON CONTRACT_ERRORS:", flush=True)
                for error in validation_errors:
                    print(f"  - {error}", flush=True)
                raise RuntimeError("MT5 JSON contract validation failed")
            print(f"MT5 JSON CONTRACT_OK: {validation_summary.get('complete_count', 0)}/{validation_summary.get('stub_count', 0)} stubs", flush=True)

        panel.phase("正在完成运行记录与收尾")
        if manifest["cycle_failure_class"] == RUNTIME_SOURCE_DRIFT:
            manifest["signal_push"] = {
                "enabled": signal_push_enabled, "sent": False, "reason": RUNTIME_SOURCE_DRIFT,
            }
        else:
            apply_signal_push_to_cycle_manifest(
                manifest=manifest,
                enabled=signal_push_enabled,
                config_path=signal_push_config_path,
            )

        immediate_source_drift = any(
            str((row.get("callback_result") or {}).get("reason") or "")
            == RUNTIME_SOURCE_DRIFT
            for row in manifest.get("result_callback_outcomes") or []
            if isinstance(row, Mapping)
        )
        if immediate_source_drift:
            manifest["local_marker_notifications"] = {
                "enabled": local_marker_notifications_enabled,
                "notified": False,
                "reason": RUNTIME_SOURCE_DRIFT,
            }
        else:
            apply_local_marker_notifications_to_cycle_manifest(
                manifest=manifest,
                enabled=local_marker_notifications_enabled,
                state_path=local_marker_notification_state_path,
                # The desktop scheduler also invokes a bound child with
                # --run-once. Manual one-shots and replays stay silent.
                allow_delivery=allow_local_marker_delivery,
            )

        # Chart-only and strictly downstream of publication and notifications.
        # Never merge a provisional box into the structural or BSP inputs.
        if (mt5_display_enabled and validate_contracts_enabled and not immediate_source_drift
                and manifest["cycle_failure_class"] != RUNTIME_SOURCE_DRIFT
                and manifest["runtime_identity"]["rule_version"] == R4F_RULE):
            try:
                from mt5_sync_support.forming_centers import publish_forming_centers
                forming = publish_forming_centers(
                    results, output_dir, mt5_dir, manifest["runtime_identity"]["algorithm_revision"],
                )
                manifest["forming_centers"] = forming
                missing = [name for name, item in forming.items() if item["status"] != "ok"]
                print(f"生成中观察框 {sum(item.get('count', 0) for item in forming.values())} 个，"
                      f"核验通过 {len(forming)-len(missing)}/{len(forming)}，未通过 {missing}", flush=True)
            except Exception as exc:
                manifest["forming_center_error"] = type(exc).__name__
                print(f"生成中观察框不可用 {type(exc).__name__}", flush=True)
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
            raise CycleJobFailure(
                f"cycle configuration validation failed for {configuration_failure_count} job(s)",
                cycle_index=cycle_index,
                manifest_path=cycle_manifest_path,
                failed_count=int(manifest.get("failed") or configuration_failure_count),
                failure_class=str(manifest.get("cycle_failure_class") or "configuration"),
                failed_jobs=list(manifest.get("failed_jobs") or []),
                results=list(manifest.get("results") or []),
            )
        _raise_if_broker_fatal(manifest)
        if int(manifest.get("failed") or 0) > 0:
            raise CycleJobFailure(
                "authoritative sidepath failed for one or more symbol jobs; legacy fallback is forbidden",
                cycle_index=cycle_index,
                manifest_path=cycle_manifest_path,
                failed_count=int(manifest.get("failed") or 0),
                failure_class=str(manifest.get("cycle_failure_class") or ""),
                failed_jobs=list(manifest.get("failed_jobs") or []),
                results=list(manifest.get("results") or []),
            )

        panel.finish(manifest)
        print(f"{'=' * 88}\n", flush=True)
        return manifest

    def _run(cycle_index: int, selected_symbols: list[str] | None = None) -> dict:
        from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION
        run_symbols = list(selected_symbols or symbols)
        try:
            panel = ConsoleProgress(
                run_symbols, base_levels, output_dir=output_dir, cycle_index=cycle_index,
                max_workers=max_workers, rule_revision=mt5_sidepath_algorithm_revision(),
                rule_version=RULE_VERSION, log_path=os.environ.get("MT5_SYNC_LOG_FILE", ""),
                analysis_timeout=(float(job_timeout_seconds or 600) if analysis_timeouts_enabled else 0.0),
                window_l2_count=int(os.environ.get("CHAN_PENDING_WINDOW_L2_COUNT", "2")),
            )
        except Exception:
            panel = ConsoleProgressFallback()
        try:
            with panel.capture():
                panel.start()
                try:
                    return _run_with_panel(cycle_index, panel, run_symbols)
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
            ready_temp.write_text(json.dumps({
                "runner_pid": os.getpid(),
                "launch_token": launch_token,
                "parent_run_mode": os.environ.get("MT5_SYNC_PARENT_RUN_MODE", ""),
            }), encoding="utf-8")
            os.replace(ready_temp, ready_path)
        if args.run_once:
            cycle = int(os.environ.get("MT5_SYNC_SCHEDULER_CYCLE", "1"))
            try:
                _run(cycle)
            except CycleJobFailure:
                if retained_brokers:
                    _hold_minute_feed(retained_brokers[0], Path(os.environ["MT5_SYNC_CYCLE_RESULT_FILE"]), cycle, 1)
                raise
            else:
                if retained_brokers:
                    _hold_minute_feed(retained_brokers[0], Path(os.environ["MT5_SYNC_CYCLE_RESULT_FILE"]), cycle, 0)
            finally:
                for broker in retained_brokers:
                    broker.stop()
            return

        _run_periodically(
            lambda cycle_index, selected: _run(cycle_index, selected),
            rest_seconds=rest_seconds,
            start_cycle=1,
            symbols=list(symbols),
            bar_close_period_seconds=base_bar_period_seconds,
            bar_close_grace_seconds=base_bar_close_grace_seconds,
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
