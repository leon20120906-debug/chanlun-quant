from __future__ import annotations

import shutil
import sys
from datetime import datetime, timedelta
from typing import Any, Sequence

PROGRESS_INLINE_ACTIVE = False


def resolve_console_mode(requested_mode: str, *, stdout_is_tty: bool) -> str:
    mode = str(requested_mode or "auto").strip().lower()
    if mode == "auto":
        return "pretty" if stdout_is_tty else "json"
    return mode


def format_duration_text(seconds: float | int) -> str:
    value = max(0, int(seconds))
    if value < 60:
        return f"{value}s"
    minutes, sec = divmod(value, 60)
    if minutes < 60:
        return f"{minutes}m{sec:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m"


def build_progress_bar(completed: int, total: int, *, width: int = 24) -> str:
    total = max(1, int(total)); completed = min(max(0, int(completed)), total)
    filled = int(round(width * completed / total))
    return "█" * filled + "░" * max(0, width - filled)


def terminal_width(default: int = 120) -> int:
    try:
        return shutil.get_terminal_size((default, 20)).columns
    except OSError:
        return default


def clear_inline_progress() -> None:
    global PROGRESS_INLINE_ACTIVE
    if PROGRESS_INLINE_ACTIVE:
        sys.stdout.write("\r" + " " * max(1, terminal_width() - 1) + "\r")
        sys.stdout.flush()
        PROGRESS_INLINE_ACTIVE = False


def print_console_line(message: str = "") -> None:
    clear_inline_progress()
    print(message, flush=True)


def print_console_progress(message: str) -> None:
    global PROGRESS_INLINE_ACTIVE
    text = str(message)
    width = max(20, terminal_width() - 1)
    if len(text) > width:
        text = text[: max(0, width - 1)] + "…"
    sys.stdout.write("\r" + text.ljust(width))
    sys.stdout.flush()
    PROGRESS_INLINE_ACTIVE = True


def finalize_console_progress() -> None:
    clear_inline_progress()


def print_cycle_start_banner(*, cycle_index: int, symbols: Sequence[str], base_levels: Sequence[str], output_dir: Any, run_interval_seconds: int, max_workers: int, incremental_enabled: bool, incremental_tail_l2_segment_count: int, incremental_warmup_days: int) -> None:
    print_console_line("=" * 88)
    print_console_line(f"MT5 同步周期 #{cycle_index} | symbols={len(symbols)} | levels={','.join(base_levels)} | worker={max_workers}")
    print_console_line(f"输出 {output_dir} | 间隔 {format_duration_text(run_interval_seconds)} | incremental={incremental_enabled}")
    print_console_line(f"tail_l2={incremental_tail_l2_segment_count} | warmup_days={incremental_warmup_days}")
    print_console_line("按 Ctrl+C 可停止常驻同步。")
    print_console_line("=" * 88)


def print_job_progress_line(*, result: dict[str, Any], completed: int, total: int) -> None:
    ok = bool(result.get("ok"))
    symbol = str(result.get("symbol") or "")
    base_level = str(result.get("base_level") or "")
    manifest = dict(result.get("manifest") or {})
    counts = dict(manifest.get("segment_counts") or {})
    status = "OK" if ok else "FAIL"
    bar = build_progress_bar(completed, total)
    if ok:
        message = f"[{bar}] {completed}/{total} {status} {symbol} {base_level} L0={int(counts.get('L0_full') or 0):>5} L1={int(counts.get('L1_full') or 0):>4} L2={int(counts.get('L2_full') or 0):>4} {format_duration_text(result.get('duration_seconds') or 0)}"
    else:
        message = f"[{bar}] {completed}/{total} {status} {symbol} {base_level} {str(result.get('reason') or '')}"
    print_console_progress(message)
    if not ok:
        print_console_line()


def print_cycle_finish_banner(*, cycle_index: int, manifest: dict[str, Any], sleep_seconds: int | None, run_once: bool) -> None:
    finalize_console_progress()
    summary = dict(manifest.get("summary") or {})
    print_console_line("-" * 88)
    print_console_line(f"周期 #{cycle_index} 完成 | success={summary.get('success_count')} failure={summary.get('failure_count')} duration={format_duration_text(manifest.get('duration_seconds') or 0)}")
    if not run_once and sleep_seconds is not None:
        next_run_dt = datetime.now() + timedelta(seconds=max(0, int(sleep_seconds)))
        print_console_line(f"休眠 {format_duration_text(sleep_seconds)} | 预计下轮 {next_run_dt.strftime('%Y-%m-%d %H:%M:%S')}")
    print_console_line("-" * 88)
