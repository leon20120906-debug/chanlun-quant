"""Best-effort console status panel for the periodic MT5 runner.

The panel is deliberately outside the trading/rule packages.  Observability
must never decide whether a job runs, succeeds, or publishes output.
"""
from __future__ import annotations

import ctypes
import json
import math
import os
import re
import shutil
import statistics
import sys
import threading
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence, TextIO


HISTORY_SCHEMA = "mt5_console_timing_v1"
HISTORY_PER_KEY_LIMIT = 8
HISTORY_TOTAL_LIMIT = 512
PLAIN_REFRESH_SECONDS = 60.0


_STAGE_LABELS = {
    "start": "启动分析",
    "rule_change_rebaseline": "检查规则变化后的历史基线",
    "plan": "确定本轮分析范围",
    "fetch_start": "准备获取历史行情",
    "fetch_window_start": "获取历史行情",
    "fetch_window_result": "核验已获取行情",
    "fetch": "行情获取完成",
    "cache_analysis_start": "整理行情并确定分析切片",
    "cache_analysis": "行情切片准备完成",
    "rust_l0_start": "生成基础线段",
    "rust_l0": "基础线段生成完成",
    "python_l1l2": "计算 L1/L2 走势",
    "stitch_display": "合并增量分析结果",
    "main_writes": "写入主要分析文件",
    "l0_movement_sidecar": "生成 L0 走势结果",
    "auxiliary_exports": "生成辅助分析结果",
    "mt5_display_export": "准备 MT5 显示数据",
    "sidepath_l0_to_l4_start": "计算 L0→L4 权威走势链",
    "sidepath_market_revision": "核验行情版本",
    "sidepath_baseline_contract_validation": "核验已有分析基线",
    "sidepath_authoritative_outcome": "计算各级走势",
    "sidepath_compact_contract_validation": "核验增量分析结果",
    "sidepath_contract_validation": "校验分析结果",
    "sidepath_contract_failure_diagnostic": "保存走势校验失败证据",
    "sidepath_audit_stage": "生成审计记录",
    "sidepath_signal_payloads": "处理交易信号",
    "sidepath_online_observers": "更新观察信号",
    "sidepath_state_prepare": "准备发布状态",
    "sidepath_official_publish": "写入正式分析结果",
    "sidepath_state_commit": "提交分析状态",
    "sidepath_receipt": "核验发布回执",
    "sidepath_cleanup": "清理临时发布文件",
    "sidepath_l0_to_l4": "L0→L4 分析完成",
    "sidepath_shadow": "影子分析完成",
    "complete": "子任务分析完成",
    "failed": "子任务分析失败",
    "timeout": "子任务分析超时",
}


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def format_duration(seconds: float | int | None) -> str:
    """Format a non-negative duration without implying sub-second precision."""
    total = max(0, int(round(_safe_float(seconds))))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}小时{minutes:02d}分{secs:02d}秒"
    if minutes:
        return f"{minutes}分{secs:02d}秒"
    return f"{secs}秒"


def translate_stage(
    stage: Any,
    *,
    router_phase: Any = "",
    fetch_state: Any = "",
) -> str:
    """Translate worker facts without claiming that a live process is healthy."""
    fetch = str(fetch_state or "").strip().lower()
    if fetch == "active":
        return "正在获取历史行情"
    if fetch == "queued":
        return "等待行情接口"
    raw = str(stage or "").strip()
    if raw in _STAGE_LABELS:
        return _STAGE_LABELS[raw]
    if raw.startswith("sidepath_"):
        return "计算并校验 L0→L4 走势"
    phase = str(router_phase or "").strip().lower()
    if phase == "fetch":
        return "等待行情接口状态"
    if phase == "stage_read":
        return "读取并核验行情数据"
    if phase == "analysis":
        return "执行分析"
    if phase == "unknown":
        return "等待新的阶段信息"
    return "等待任务启动" if not raw else f"处理中（{raw}）"


def display_width(text: str) -> int:
    """Return a safe terminal-cell width for mixed Chinese/ASCII text."""
    width = 0
    for character in str(text):
        if unicodedata.combining(character):
            continue
        width += 2 if unicodedata.east_asian_width(character) in {"W", "F"} else 1
    return width


def truncate_display(text: Any, width: int) -> str:
    """Truncate by terminal cells and never split an escape sequence (none accepted)."""
    value = str(text).replace("\r", " ").replace("\n", " ").replace("\x1b", "")
    limit = max(1, int(width))
    if display_width(value) <= limit:
        return value
    suffix = "…"
    target = max(0, limit - display_width(suffix))
    output: list[str] = []
    used = 0
    for character in value:
        size = 0 if unicodedata.combining(character) else (
            2 if unicodedata.east_asian_width(character) in {"W", "F"} else 1
        )
        if used + size > target:
            break
        output.append(character)
        used += size
    return "".join(output) + suffix


def _mode_from_payload(payload: Mapping[str, Any] | None) -> str:
    if not isinstance(payload, Mapping):
        return ""
    values = {
        str(payload.get("status") or "").lower(),
        str(payload.get("update_mode") or "").lower(),
        str(payload.get("high_level_update_mode") or "").lower(),
        str(payload.get("high_level_engine_status") or "").lower(),
        str(payload.get("signal_status") or "").lower(),
        str(payload.get("reason") or "").lower(),
    }
    if "cache_hit" in values or "stable_noop" in values or any(
        value.endswith("stable_noop") for value in values
    ):
        return "cache"
    if bool(payload.get("rule_change_rebaseline")):
        return "full"
    mode = str(payload.get("mode") or "").strip().lower()
    if mode in {"full", "incremental"}:
        return mode
    return ""


def _mode_label(mode: str, *, rule_change: bool = False, tentative: bool = False) -> str:
    if mode == "cache":
        label = "复用已核验结果"
    elif mode == "full":
        label = "全历史重算（规则变化）" if rule_change else "全历史重算"
    elif mode == "incremental":
        label = "生成中增量"
    else:
        label = "模式判定中"
    return f"{label}（暂估）" if tentative and mode else label


def _history_key(row: Mapping[str, Any]) -> tuple[str, str, str, str, str]:
    return (
        str(row.get("rule_revision") or ""),
        str(row.get("symbol") or ""),
        str(row.get("base_level") or ""),
        str(row.get("mode") or ""),
        str(row.get("kind") or "job"),
    )


def _bounded_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str, str, str, str], list[dict[str, Any]]] = {}
    for raw in rows:
        if not isinstance(raw, Mapping):
            continue
        row = dict(raw)
        grouped.setdefault(_history_key(row), []).append(row)
    bounded: list[dict[str, Any]] = []
    for values in grouped.values():
        values.sort(key=lambda item: str(item.get("recorded_at") or ""))
        bounded.extend(values[-HISTORY_PER_KEY_LIMIT:])
    bounded.sort(key=lambda item: str(item.get("recorded_at") or ""))
    return bounded[-HISTORY_TOTAL_LIMIT:]


def _job_history_samples(
    history: Mapping[str, Any],
    job: Mapping[str, Any],
    *,
    rule_revision: str,
) -> list[dict[str, Any]]:
    mode = str(job.get("mode") or "")
    if mode not in {"full", "incremental", "cache"}:
        return []
    matches = [
        dict(row)
        for row in history.get("samples", [])
        if isinstance(row, Mapping)
        and str(row.get("kind") or "job") == "job"
        and str(row.get("rule_revision") or "") == rule_revision
        and str(row.get("symbol") or "") == str(job.get("symbol") or "")
        and str(row.get("base_level") or "") == str(job.get("base_level") or "")
        and str(row.get("mode") or "") == mode
        and _safe_float(row.get("elapsed")) > 0
    ]
    bars = _safe_int(job.get("analysis_bars"), 0)
    if bars > 0:
        close = [
            row for row in matches
            if _safe_int(row.get("analysis_bars"), 0) > 0
            and 0.5 <= _safe_int(row.get("analysis_bars"), 0) / bars <= 2.0
        ]
        if len(close) >= 2:
            matches = close
    return matches[-HISTORY_PER_KEY_LIMIT:]


def _duration_range(
    job: Mapping[str, Any],
    samples: Sequence[Mapping[str, Any]],
    *,
    now_monotonic: float,
) -> tuple[float, float] | None:
    if len(samples) < 2:
        return None
    current_bars = _safe_int(job.get("analysis_bars"), 0)
    totals: list[float] = []
    for row in samples:
        elapsed = _safe_float(row.get("elapsed"))
        sample_bars = _safe_int(row.get("analysis_bars"), 0)
        if elapsed <= 0:
            continue
        if current_bars > 0 and sample_bars > 0:
            ratio = min(2.0, max(0.5, current_bars / sample_bars))
            elapsed *= ratio
        totals.append(elapsed)
    if len(totals) < 2:
        return None
    median = statistics.median(totals)
    lower_total = max(1.0, min(totals) * 0.85, median * 0.75)
    upper_total = max(max(totals) * 1.15, median * 1.4, lower_total + 1.0)
    if str(job.get("state") or "") == "running":
        started = _safe_float(job.get("started_monotonic"), now_monotonic)
        observed = max(_safe_float(job.get("elapsed")), now_monotonic - started)
    else:
        observed = 0.0
    if observed >= upper_total:
        # History was exceeded.  Expand from observed time instead of showing
        # a misleading zero-minute countdown indefinitely.
        return max(30.0, observed * 0.15), max(120.0, observed * 0.60)
    return max(0.0, lower_total - observed), max(1.0, upper_total - observed)


def estimate_remaining_range(
    jobs: Sequence[Mapping[str, Any]],
    history: Mapping[str, Any],
    *,
    rule_revision: str,
    max_workers: int,
    finalization_pending: bool,
    now_monotonic: float,
    finalization_elapsed: float = 0.0,
) -> dict[str, Any]:
    """Estimate the cycle makespan from isolated successful timing samples.

    The function returns ``known=False`` whenever any unfinished task lacks a
    defensible sample set.  A partial estimate would look precise while hiding
    the slowest unknown task.
    """
    if not jobs:
        return {"known": False, "reason": "等待任务清单与运行模式"}
    unfinished = [job for job in jobs if str(job.get("state") or "") != "finished"]
    if not unfinished and not finalization_pending:
        return {"known": True, "low": 0.0, "high": 0.0, "basis": "整轮已完成"}

    known_modes = {
        str(job.get("mode") or "")
        for job in jobs
        if str(job.get("mode") or "") in {"full", "incremental", "cache"}
    }
    inferred_mode = next(iter(known_modes)) if len(known_modes) == 1 else ""
    prepared: list[dict[str, Any]] = []
    for raw in unfinished:
        job = dict(raw)
        if not job.get("mode") and str(job.get("state") or "") == "queued" and inferred_mode:
            job["mode"] = inferred_mode
            job["mode_tentative"] = True
        samples = _job_history_samples(history, job, rule_revision=rule_revision)
        duration = _duration_range(job, samples, now_monotonic=now_monotonic)
        if duration is None:
            return {
                "known": False,
                "reason": "正在收集同规则、同品种、同模式耗时样本",
            }
        job["remaining_low"], job["remaining_high"] = duration
        prepared.append(job)

    workers = max(1, int(max_workers))
    active = [job for job in prepared if str(job.get("state") or "") == "running"]
    queued = [job for job in prepared if str(job.get("state") or "") != "running"]

    def makespan(field: str) -> float:
        loads = [0.0 for _ in range(workers)]
        for index, job in enumerate(active[:workers]):
            loads[index] = _safe_float(job.get(field))
        for job in queued:
            slot = min(range(workers), key=lambda index: loads[index])
            loads[slot] += _safe_float(job.get(field))
        return max(loads or [0.0])

    low = makespan("remaining_low")
    high = makespan("remaining_high")
    final_samples = [
        _safe_float(row.get("elapsed"))
        for row in history.get("samples", [])
        if isinstance(row, Mapping)
        and str(row.get("kind") or "") == "finalization"
        and str(row.get("rule_revision") or "") == rule_revision
        and _safe_int(row.get("job_count"), -1) == len(jobs)
        and _safe_float(row.get("elapsed")) > 0
    ]
    if finalization_pending:
        if len(final_samples) < 2:
            return {"known": False, "reason": "整轮校验耗时样本不足"}
        final_elapsed = max(0.0, _safe_float(finalization_elapsed))
        final_range = _duration_range(
            {"state": "running", "elapsed": final_elapsed,
             "started_monotonic": now_monotonic - final_elapsed},
            [{"elapsed": value} for value in final_samples[-HISTORY_PER_KEY_LIMIT:]],
            now_monotonic=now_monotonic,
        )
        low += final_range[0]
        high += final_range[1]
    return {
        "known": True,
        "low": max(0.0, low),
        "high": max(low, high),
        "basis": "同规则、同品种、同模式历史耗时",
        "confidence": "low" if any(job.get("mode_tentative") for job in prepared) else "medium",
    }


def _is_error_text(text: str) -> bool:
    lowered = str(text or "").lower()
    return any(word in lowered for word in ("失败", "异常", "错误", "error", "failed", "fatal"))


def _failure_reason(result: Mapping[str, Any], raw_reason: str) -> str:
    """Return a bounded Chinese category; detailed errors stay in the log."""
    raw = str(result.get("error") or result.get("reason") or raw_reason or "")
    lowered = raw.lower()
    timeout_phase = str(result.get("timeout_phase") or "").lower()
    if (
        result.get("broker_fatal")
        or result.get("broker_timeout")
        or timeout_phase in {"fetch", "stage_read", "broker_start", "broker_bootstrap"}
        or ("broker" in lowered and timeout_phase != "analysis" and not result.get("timed_out"))
    ):
        return "行情服务异常，详见日志"
    if result.get("timed_out") or result.get("timeout_phase") or "timeout" in lowered:
        return "分析超时，详见日志"
    if result.get("broker_fatal") or "broker" in lowered:
        return "行情服务异常，详见日志"
    if "pending_only_stitch_validation_failed:" in lowered:
        return "尾部衔接校验失败，详见日志"
    if any(token in lowered for token in ("configuration", "duplicate", "output_identity")):
        return "配置冲突，详见日志"
    if "coverage" in lowered or "source_cover" in lowered:
        return "来源覆盖校验失败，详见日志"
    if "contract" in lowered:
        return "结果契约校验失败，详见日志"
    code = raw.split()[0].strip(";,.()[]{}") if raw else ""
    if code and len(code) <= 60 and re.fullmatch(r"[A-Za-z0-9_.:-]+", code):
        return f"分析失败，详见日志（{code}）"
    return "分析失败，详见日志"


def _is_waiting_result(result: Mapping[str, Any]) -> bool:
    return str(result.get("status") or "").lower() == "waiting" or bool(result.get("waiting"))


def _waiting_reason(result: Mapping[str, Any], raw_reason: str) -> str:
    reason = str(result.get("waiting_reason") or result.get("reason") or raw_reason or "").strip()
    return reason or "行情前沿证据不足，本轮保留为待定"


def format_panel(snapshot: Mapping[str, Any], *, width: int = 100) -> str:
    """Pure text renderer used by both ANSI and plain-console lanes."""
    safe_width = max(12, int(width))
    lines: list[str] = []
    phase = str(snapshot.get("phase") or "准备启动")
    counts = dict(snapshot.get("counts") or {})
    error_phase = bool(snapshot.get("phase_is_error")) or _safe_int(counts.get("failed")) > 0
    if error_phase:
        lines.append(f"异常：{phase}")
    levels = ",".join(str(value) for value in snapshot.get("base_levels", []) if value) or "?"
    rule_raw = str(snapshot.get("rule_version") or snapshot.get("rule_revision") or "?")
    version_match = re.search(r"(?<![A-Za-z0-9])v(\d+)(?!\d)", rule_raw, flags=re.IGNORECASE)
    rule = f"V{version_match.group(1)}" if version_match else rule_raw
    if len(rule) > 24:
        rule = rule[:21] + "..."
    lines.append(
        f"MT5 分析｜第{_safe_int(snapshot.get('cycle_index'), 1)}轮｜周期 {levels}｜规则 {rule}"
    )
    if not error_phase:
        lines.append(f"本轮状态：{phase}")
    lines.append(f"本轮模式：{snapshot.get('cycle_mode_label') or '模式判定中'}")
    lines.append(
        "已结束 {finished}/{total}：成功{success} 待定{waiting} 失败{failed}｜正在运行{running}｜排队{queued}".format(
            finished=_safe_int(counts.get("finished")),
            total=_safe_int(counts.get("total")),
            success=_safe_int(counts.get("success")),
            waiting=_safe_int(counts.get("waiting")),
            failed=_safe_int(counts.get("failed")),
            running=_safe_int(counts.get("running")),
            queued=_safe_int(counts.get("queued")),
        )
    )
    lines.append(f"已运行：{format_duration(snapshot.get('cycle_elapsed'))}")
    eta = dict(snapshot.get("eta") or {})
    if bool(snapshot.get("ended_with_failure")):
        lines.append("预计剩余：本轮已结束，未全部成功")
    elif bool(snapshot.get("finished")):
        waiting_count = _safe_int(counts.get("waiting"))
        suffix = f"（{waiting_count}个待定）" if waiting_count else ""
        lines.append(f"预计剩余：已完成{suffix}")
    elif eta.get("known"):
        low = _safe_float(eta.get("low"))
        high = max(low, _safe_float(eta.get("high")))
        finish_low = str(eta.get("finish_low") or "")
        finish_high = str(eta.get("finish_high") or "")
        suffix = f"｜预计结束：{finish_low}～{finish_high}" if finish_low and finish_high else ""
        lines.append(f"预计剩余：{format_duration(low)}～{format_duration(high)}{suffix}")
        confidence = "低可信，排队任务模式暂估" if eta.get("confidence") == "low" else "中等可信"
        lines.append(f"估时依据：{eta.get('basis') or '历史耗时'}｜{confidence}")
    else:
        lines.append(f"预计剩余：待估（{eta.get('reason') or '正在收集耗时依据'}）")
    timeout = _safe_float(snapshot.get("analysis_timeout"))
    if timeout > 0:
        lines.append(f"单任务分析超时上限：{format_duration(timeout)}（这是上限，不是预计耗时）")

    active = list(snapshot.get("active") or [])
    if active:
        lines.append("")
        lines.append("正在处理")
        for row in active:
            identity = f"{row.get('symbol', '?')}/{row.get('base_level', '?')}"
            stage = str(row.get("stage_label") or "等待阶段信息")
            age = format_duration(row.get("stage_elapsed"))
            activity = ""
            if row.get("process_alive"):
                stale = format_duration(row.get("event_age"))
                activity = f"｜进程存在｜距阶段更新 {stale}"
            lines.append(f"{identity:<18} {stage}｜阶段 {age}{activity}")

    failures = list(snapshot.get("failures") or [])
    if failures:
        lines.append("")
        lines.append("异常任务")
        for row in failures[-3:]:
            identity = f"{row.get('symbol', '?')}/{row.get('base_level', '?')}"
            reason = str(row.get("reason") or "未知错误")
            lines.append(f"{identity}：{reason}")

    waitings = list(snapshot.get("waitings") or [])
    if waitings:
        lines.append("")
        lines.append("待定任务")
        for row in waitings[-3:]:
            identity = f"{row.get('symbol', '?')}/{row.get('base_level', '?')}"
            reason = str(row.get("reason") or "行情前沿证据不足，本轮保留为待定")
            lines.append(f"{identity}：{reason}")

    recent = list(snapshot.get("recent") or [])
    if recent:
        lines.append("")
        lines.append("最近完成")
        for row in recent[-3:]:
            status = "成功" if row.get("success") else ("待定" if row.get("waiting") else "失败")
            mode = str(row.get("mode_label") or "")
            mode_suffix = f"，{mode}" if mode and row.get("success") else ""
            lines.append(
                f"{row.get('finished_at', '')}  {row.get('symbol', '?')}/{row.get('base_level', '?')}："
                f"{status}{mode_suffix}，用时 {format_duration(row.get('elapsed'))}"
            )
    log_path = str(snapshot.get("log_path") or "").strip()
    if log_path:
        lines.append("")
        lines.append(f"详细日志：{log_path}")
        lines.append("子任务详情：输出目录 logs/workers")
    return "\n".join(truncate_display(line, safe_width) if line else "" for line in lines)


@dataclass
class _JobState:
    job_id: str
    symbol: str = "?"
    base_level: str = "?"
    state: str = "queued"
    worker_pid: int | None = None
    started_monotonic: float | None = None
    last_event_monotonic: float | None = None
    stage_started_monotonic: float | None = None
    stage: str = ""
    router_phase: str = ""
    fetch_state: str = ""
    process_alive: bool = False
    mode: str = ""
    reason: str = ""
    rule_change_rebaseline: bool = False
    analysis_bars: int | None = None
    elapsed: float = 0.0
    result: dict[str, Any] = field(default_factory=dict)
    finished_at: str = ""
    finished_order: int = 0
    progress_token: tuple[Any, ...] | None = None


class _CapturedTextIO:
    """Send detail output to an existing Tee log while leaving the panel intact."""

    def __init__(self, original: TextIO) -> None:
        self._original = original
        self._log_state = getattr(original, "_log_state", None)

    def _has_sink(self) -> bool:
        return self._log_state is not None and getattr(self._log_state, "log_stream", None) is not None

    def write(self, text: str) -> int:
        value = str(text)
        if self._has_sink():
            state = self._log_state
            try:
                with state.lock:
                    state.write(value)
            except Exception:
                return self._original.write(value)
            if self._has_sink():
                return len(value)
        return self._original.write(value)

    def flush(self) -> None:
        if self._has_sink():
            state = self._log_state
            try:
                with state.lock:
                    state.flush()
                return
            except Exception:
                pass
        self._original.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._original, name)


class ConsoleProgress:
    """Thread-safe, failure-isolated status panel for one periodic cycle."""

    def __init__(
        self,
        symbols,
        base_levels,
        *,
        output_dir: Path,
        cycle_index: int,
        max_workers: int,
        rule_revision: str,
        rule_version: str,
        log_path: str,
        analysis_timeout: float,
        window_l2_count: int = 2,
    ) -> None:
        self.symbols = [str(value) for value in symbols]
        self.base_levels = [str(value) for value in base_levels]
        self.output_dir = Path(output_dir)
        self.cycle_index = int(cycle_index)
        self.max_workers = max(1, int(max_workers))
        self.rule_revision = str(rule_revision or "")
        self.rule_version = str(rule_version or "")
        self.log_path = str(log_path or "")
        self.analysis_timeout = max(0.0, _safe_float(analysis_timeout))
        self.window_l2_count = max(1, _safe_int(window_l2_count, 2))
        self.history_path = self.output_dir / "logs" / "console_timing.json"

        self._lock = threading.RLock()
        self._render_lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._jobs: dict[str, _JobState] = {}
        self._job_order: list[str] = []
        self._configuration_failures: list[dict[str, Any]] = []
        self._expected_total = len(self.symbols) * len(self.base_levels)
        self._phase = "准备启动"
        self._phase_is_error = False
        self._started_monotonic: float | None = None
        self._all_jobs_finished_monotonic: float | None = None
        self._finished = False
        self._finish_counter = 0
        self._closed = False
        self._dirty = True
        self._last_plain_render = 0.0
        self._last_plain_text = ""
        self._screen_started = False
        self._capture_depth = 0
        self._capture_originals: tuple[TextIO, TextIO] | None = None
        self._history = self._load_history()

        stdout = sys.stdout
        self._console = getattr(stdout, "_console", stdout)
        self._tty = bool(self._safe_isatty(self._console))
        self._vt = False  # Live display uses carriage-return overwrite, not ANSI screen clearing.
        self._shown_failures: set[str] = set()
        self._shown_waitings: set[str] = set()
        self._summary_written = False

    @staticmethod
    def _safe_isatty(stream: Any) -> bool:
        try:
            return bool(stream.isatty())
        except Exception:
            return False

    @staticmethod
    def _enable_vt_if_needed(stream: Any) -> bool:
        if os.name != "nt":
            return True
        try:
            handle = ctypes.windll.kernel32.GetStdHandle(-11)
            mode = ctypes.c_uint()
            if handle in (0, -1) or not ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                return False
            return bool(ctypes.windll.kernel32.SetConsoleMode(handle, mode.value | 0x0004))
        except Exception:
            return False

    def _load_history(self) -> dict[str, Any]:
        try:
            payload = json.loads(self.history_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or payload.get("schema_version") != HISTORY_SCHEMA:
                return {"schema_version": HISTORY_SCHEMA, "samples": []}
            payload["samples"] = _bounded_rows(payload.get("samples", []))
            return payload
        except (OSError, ValueError, TypeError):
            return {"schema_version": HISTORY_SCHEMA, "samples": []}

    @contextmanager
    def capture(self):
        """Hide parent detail prints from the panel while preserving Tee logs."""
        installed = False
        try:
            with self._lock:
                if self._capture_depth == 0:
                    original_out, original_err = sys.stdout, sys.stderr
                    self._capture_originals = (original_out, original_err)
                    sys.stdout = _CapturedTextIO(original_out)
                    sys.stderr = _CapturedTextIO(original_err)
                    installed = True
                self._capture_depth += 1
        except Exception:
            installed = False
        try:
            yield self
        finally:
            try:
                with self._lock:
                    self._capture_depth = max(0, self._capture_depth - 1)
                    if self._capture_depth == 0 and self._capture_originals is not None:
                        original_out, original_err = self._capture_originals
                        if isinstance(sys.stdout, _CapturedTextIO):
                            sys.stdout = original_out
                        if isinstance(sys.stderr, _CapturedTextIO):
                            sys.stderr = original_err
                        self._capture_originals = None
            except Exception:
                if installed:
                    pass

    def start(self) -> None:
        try:
            with self._lock:
                if self._thread is not None:
                    return
                self._started_monotonic = time.monotonic()
                self._phase = "正在启动子任务"
                self._dirty = True
                self._thread = threading.Thread(
                    target=self._refresh_loop,
                    name="mt5-console-progress",
                    daemon=True,
                )
                self._thread.start()
            self._render_once(force=True)
        except Exception:
            return

    def close(self) -> None:
        try:
            with self._lock:
                if self._closed:
                    return
                self._closed = True
                self._stop.set()
                thread = self._thread
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=2.0)
            self._render_once(force=True)
        except Exception:
            return

    def phase(self, text: str) -> None:
        try:
            with self._lock:
                self._phase = str(text or "").strip() or "处理中"
                self._phase_is_error = _is_error_text(self._phase)
                self._dirty = True
            self._render_once()
        except Exception:
            return

    def event(self, event: dict) -> None:
        """Accept a router event without console or filesystem I/O.

        This callback runs beside deadline checks.  Rendering is intentionally
        left to the one-second refresh thread so a slow terminal cannot delay
        worker supervision.
        """
        try:
            if not isinstance(event, Mapping):
                return
            now = time.monotonic()
            event_type = str(event.get("type") or "")
            with self._lock:
                if event_type == "cycle_jobs":
                    changed = self._accept_cycle_jobs(event, now)
                elif event_type == "job_started":
                    changed = self._accept_started(event, now)
                elif event_type == "job_progress":
                    changed = self._accept_progress(event, now)
                elif event_type == "job_finished":
                    changed = self._accept_finished(event, now)
                else:
                    return
                if changed:
                    self._dirty = True
        except Exception:
            return

    def _job(self, event: Mapping[str, Any]) -> _JobState | None:
        job_id = str(event.get("job_id") or "").strip()
        if not job_id:
            return None
        job = self._jobs.get(job_id)
        if job is None:
            job = _JobState(
                job_id=job_id,
                symbol=str(event.get("symbol") or "?"),
                base_level=str(event.get("base_level") or "?"),
            )
            self._jobs[job_id] = job
            self._job_order.append(job_id)
            self._expected_total = max(self._expected_total, len(self._jobs))
        return job

    def _accept_cycle_jobs(self, event: Mapping[str, Any], now: float) -> bool:
        for raw in event.get("jobs") or []:
            if not isinstance(raw, Mapping):
                continue
            job = self._job(raw)
            if job is None:
                continue
            job.symbol = str(raw.get("symbol") or job.symbol)
            job.base_level = str(raw.get("base_level") or job.base_level)
        failures = [dict(row) for row in event.get("configuration_failures") or [] if isinstance(row, Mapping)]
        for index, result in enumerate(failures):
            synthetic = {
                "job_id": str(result.get("job_id") or f"configuration:{index}"),
                "symbol": result.get("symbol", "?"),
                "base_level": result.get("base_level", "?"),
                "result": result,
                "elapsed": result.get("elapsed", 0),
            }
            self._accept_finished(synthetic, now)
        self._configuration_failures = failures
        self._expected_total = max(len(self._jobs), len(event.get("jobs") or []) + len(failures))
        return True

    def _accept_started(self, event: Mapping[str, Any], now: float) -> bool:
        job = self._job(event)
        if job is None or job.state in {"running", "finished"}:
            return False
        job.state = "running"
        job.worker_pid = _safe_int(event.get("worker_pid"), 0) or None
        started = _safe_float(event.get("started_monotonic"), now)
        job.started_monotonic = started if started > 0 else now
        job.last_event_monotonic = now
        job.stage_started_monotonic = now
        job.process_alive = True
        return True

    def _accept_progress(self, event: Mapping[str, Any], now: float) -> bool:
        job = self._job(event)
        if job is None or job.state == "finished":
            return False
        display_before = (
            job.state, job.stage, job.router_phase, job.fetch_state,
            job.process_alive, job.mode, job.rule_change_rebaseline,
            job.analysis_bars, job.progress_token,
        )
        if job.state == "queued":
            job.state = "running"
            job.started_monotonic = now
        progress = event.get("progress")
        progress = dict(progress) if isinstance(progress, Mapping) else {}
        new_stage = str(progress.get("stage") or event.get("phase") or "")
        new_router_phase = str(event.get("phase") or "")
        new_fetch_state = str(event.get("fetch_state") or "")
        stage_changed = (new_stage, new_router_phase, new_fetch_state) != (
            job.stage, job.router_phase, job.fetch_state
        )
        if stage_changed:
            job.stage_started_monotonic = now
        job.stage = new_stage
        job.router_phase = new_router_phase
        job.fetch_state = new_fetch_state
        job.worker_pid = _safe_int(event.get("worker_pid"), 0) or job.worker_pid
        job.process_alive = bool(event.get("process_alive"))
        progress_token = (
            progress.get("worker_pid"), progress.get("updated_at"),
            progress.get("stage"), progress.get("elapsed"),
            progress.get("window_index"), progress.get("mode"),
            progress.get("reason"), progress.get("rule_change_rebaseline"),
            progress.get("analysis_bars"),
        )
        if stage_changed or (progress and progress_token != job.progress_token):
            job.last_event_monotonic = now
            job.progress_token = progress_token
        job.elapsed = max(job.elapsed, _safe_float(event.get("elapsed")), _safe_float(progress.get("elapsed")))
        mode = _mode_from_payload(progress)
        if mode:
            job.mode = mode
        job.reason = str(progress.get("reason") or job.reason)
        job.rule_change_rebaseline = bool(
            progress.get("rule_change_rebaseline") or job.rule_change_rebaseline
        )
        bars = progress.get("analysis_bars")
        if isinstance(bars, (int, float)) and not isinstance(bars, bool):
            job.analysis_bars = max(0, int(bars))
        display_after = (
            job.state, job.stage, job.router_phase, job.fetch_state,
            job.process_alive, job.mode, job.rule_change_rebaseline,
            job.analysis_bars, job.progress_token,
        )
        return display_after != display_before

    def _accept_finished(self, event: Mapping[str, Any], now: float) -> bool:
        job = self._job(event)
        if job is None or job.state == "finished":
            return False
        result = event.get("result")
        result = dict(result) if isinstance(result, Mapping) else {}
        job.state = "finished"
        job.process_alive = False
        job.result = result
        job.elapsed = max(
            job.elapsed,
            _safe_float(event.get("elapsed")),
            _safe_float(result.get("elapsed")),
            max(0.0, now - job.started_monotonic) if job.started_monotonic else 0.0,
        )
        job.last_event_monotonic = now
        job.finished_at = datetime.now().strftime("%H:%M:%S")
        self._finish_counter += 1
        job.finished_order = self._finish_counter
        mode = _mode_from_payload(result)
        if mode:
            job.mode = mode
        job.reason = str(result.get("error") or result.get("reason") or job.reason)
        if isinstance(result.get("bars"), (int, float)):
            job.analysis_bars = max(0, int(result["bars"]))
        if self._jobs and all(value.state == "finished" for value in self._jobs.values()):
            self._all_jobs_finished_monotonic = now
        return True

    def reconcile_results(self, manifest: Mapping[str, Any]) -> None:
        """Refresh terminal job payloads from the cycle's final authoritative results."""
        try:
            final_results = manifest.get("results") if isinstance(manifest, Mapping) else None
            if not isinstance(final_results, list):
                return
            changed = False
            with self._lock:
                for result in final_results:
                    if not isinstance(result, Mapping):
                        continue
                    job = self._jobs.get(str(result.get("job_id") or ""))
                    final_result = dict(result)
                    if job is not None and job.state == "finished" and job.result != final_result:
                        job.result = final_result
                        changed = True
                if changed:
                    self._dirty = True
        except Exception:
            return

    def finish(self, manifest: dict) -> None:
        try:
            payload = dict(manifest) if isinstance(manifest, Mapping) else {}
            self.reconcile_results(payload)
            failed = _safe_int(payload.get("failed"), 0)
            contract_errors = bool(payload.get("mt5_json_contract_errors"))
            success = failed == 0 and not contract_errors
            waiting_jobs = payload.get("waiting_jobs")
            manifest_waiting = max(
                _safe_int(payload.get("waiting"), 0),
                len(waiting_jobs) if isinstance(waiting_jobs, list) else 0,
            )
            with self._lock:
                observed_waiting = sum(
                    1 for job in self._jobs.values() if _is_waiting_result(job.result)
                )
            waiting = max(manifest_waiting, observed_waiting)
            now = time.monotonic()
            if success:
                self._persist_history(now)
            with self._lock:
                self._finished = success
                self._phase = (
                    f"本轮完成，{waiting}个待定"
                    if success and waiting
                    else ("整轮检查完成" if success else "整轮检查结束：存在失败")
                )
                self._phase_is_error = not success
                self._dirty = True
            self._render_once(force=True)
        except Exception:
            return

    def _persist_history(self, now: float) -> None:
        with self._lock:
            recorded_at = datetime.now().isoformat(timespec="seconds")
            additions: list[dict[str, Any]] = []
            for job in self._jobs.values():
                if str(job.result.get("status") or "").lower() != "ok":
                    continue
                mode = job.mode or _mode_from_payload(job.result)
                if mode not in {"full", "incremental", "cache"} or job.elapsed <= 0:
                    continue
                additions.append({
                    "kind": "job",
                    "rule_revision": self.rule_revision,
                    "symbol": job.symbol,
                    "base_level": job.base_level,
                    "mode": mode,
                    "analysis_bars": job.analysis_bars,
                    "elapsed": round(job.elapsed, 3),
                    "recorded_at": recorded_at,
                })
            if self._all_jobs_finished_monotonic is not None:
                finalization = max(0.0, now - self._all_jobs_finished_monotonic)
                if finalization > 0:
                    additions.append({
                        "kind": "finalization",
                        "rule_revision": self.rule_revision,
                        "symbol": "*",
                        "base_level": "*",
                        "mode": "finalization",
                        "job_count": len(self._jobs),
                        "elapsed": round(finalization, 3),
                        "recorded_at": recorded_at,
                    })
            rows = _bounded_rows([*(self._history.get("samples") or []), *additions])
            next_history = {"schema_version": HISTORY_SCHEMA, "samples": rows}
        try:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.history_path.with_name(
                f".{self.history_path.name}.{os.getpid()}.{time.time_ns()}.tmp"
            )
            try:
                with temporary.open("x", encoding="utf-8") as handle:
                    json.dump(next_history, handle, ensure_ascii=False, indent=2)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, self.history_path)
            finally:
                temporary.unlink(missing_ok=True)
            with self._lock:
                self._history = next_history
        except Exception:
            return

    def snapshot(self, *, now_monotonic: float | None = None) -> dict[str, Any]:
        """Return a detached status snapshot for rendering and focused tests."""
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        with self._lock:
            jobs: list[dict[str, Any]] = []
            for job_id in self._job_order:
                job = self._jobs.get(job_id)
                if job is None:
                    continue
                result_status = str(job.result.get("status") or "").lower()
                waiting = job.state == "finished" and _is_waiting_result(job.result)
                success = job.state == "finished" and result_status == "ok" and not waiting
                jobs.append({
                    "job_id": job.job_id,
                    "symbol": job.symbol,
                    "base_level": job.base_level,
                    "state": job.state,
                    "success": success,
                    "waiting": waiting,
                    "worker_pid": job.worker_pid,
                    "started_monotonic": job.started_monotonic,
                    "elapsed": job.elapsed,
                    "last_event_monotonic": job.last_event_monotonic,
                    "stage_started_monotonic": job.stage_started_monotonic,
                    "stage": job.stage,
                    "stage_label": translate_stage(
                        job.stage,
                        router_phase=job.router_phase,
                        fetch_state=job.fetch_state,
                    ),
                    "stage_elapsed": max(0.0, now - (job.stage_started_monotonic or now)),
                    "event_age": max(0.0, now - (job.last_event_monotonic or now)),
                    "process_alive": job.process_alive,
                    "mode": job.mode,
                    "reason": (
                        _waiting_reason(job.result, job.reason)
                        if waiting else (
                            _failure_reason(job.result, job.reason)
                            if job.state == "finished" and not success else job.reason
                        )
                    ),
                    "waiting_evidence_path": str(job.result.get("waiting_evidence_path") or ""),
                    "rule_change_rebaseline": job.rule_change_rebaseline,
                    "analysis_bars": job.analysis_bars,
                    "finished_at": job.finished_at,
                    "finished_order": job.finished_order,
                })
            state = {
                "expected_total": self._expected_total,
                "history": {
                    "schema_version": self._history.get("schema_version"),
                    "samples": [dict(row) for row in self._history.get("samples", [])],
                },
                "phase": self._phase,
                "phase_is_error": self._phase_is_error,
                "started_monotonic": self._started_monotonic,
                "finished": self._finished,
                "closed": self._closed,
                "all_jobs_finished_monotonic": self._all_jobs_finished_monotonic,
            }

        # Estimation and formatting run after the state lock is released.  The
        # router callback therefore never waits on history scanning or display
        # calculations.
        finished_rows = [job for job in jobs if job["state"] == "finished"]
        success_count = sum(1 for job in finished_rows if job["success"])
        waiting_count = sum(1 for job in finished_rows if job["waiting"])
        failed_count = len(finished_rows) - success_count - waiting_count
        running_count = sum(1 for job in jobs if job["state"] == "running")
        total = max(_safe_int(state["expected_total"]), len(jobs))
        queued_count = max(0, total - len(finished_rows) - running_count)
        observed_modes = {
            str(job.get("mode") or "")
            for job in jobs
            if str(job.get("mode") or "") in {"full", "incremental", "cache"}
        }
        if len(observed_modes) == 1:
            only_mode = next(iter(observed_modes))
            cycle_mode = _mode_label(
                only_mode,
                rule_change=any(bool(job.get("rule_change_rebaseline")) for job in jobs),
            )
        elif len(observed_modes) > 1:
            cycle_mode = "混合任务"
        else:
            cycle_mode = "模式判定中"
        ended_with_failure = bool(state["closed"] and not state["finished"])
        if ended_with_failure:
            eta = {"known": False, "reason": "本轮已结束，未全部成功"}
        elif failed_count:
            eta = {"known": False, "reason": "本轮已有失败，等待结束处理"}
        else:
            eta = estimate_remaining_range(
                jobs,
                state["history"],
                rule_revision=self.rule_revision,
                max_workers=self.max_workers,
                finalization_pending=not state["finished"],
                now_monotonic=now,
                finalization_elapsed=(
                    max(0.0, now - state["all_jobs_finished_monotonic"])
                    if state["all_jobs_finished_monotonic"] is not None else 0.0
                ),
            )
        if eta.get("known") and not state["finished"]:
            low = _safe_float(eta.get("low"))
            high = max(low, _safe_float(eta.get("high")))
            eta["finish_low"] = (datetime.now() + timedelta(seconds=low)).strftime("%H:%M")
            eta["finish_high"] = (datetime.now() + timedelta(seconds=high)).strftime("%H:%M")
        for job in finished_rows:
            job["mode_label"] = _mode_label(
                str(job.get("mode") or ""),
                rule_change=bool(job.get("rule_change_rebaseline")),
            )
        finished_rows.sort(key=lambda job: _safe_int(job.get("finished_order")))
        failures = [job for job in finished_rows if not job["success"] and not job["waiting"]]
        waitings = [job for job in finished_rows if job["waiting"]]
        return {
            "cycle_index": self.cycle_index,
            "base_levels": list(self.base_levels),
            "rule_revision": self.rule_revision,
            "rule_version": self.rule_version,
            "window_l2_count": self.window_l2_count,
            "phase": state["phase"],
            "phase_is_error": state["phase_is_error"] or failed_count > 0,
            "cycle_mode_label": cycle_mode,
            "counts": {
                "total": total,
                "finished": len(finished_rows),
                "success": success_count,
                "waiting": waiting_count,
                "failed": failed_count,
                "running": running_count,
                "queued": queued_count,
            },
            "cycle_elapsed": max(0.0, now - (state["started_monotonic"] or now)),
            "analysis_timeout": self.analysis_timeout,
            "active": [job for job in jobs if job["state"] == "running"][: self.max_workers],
            "failures": failures,
            "waitings": waitings,
            "recent": finished_rows[-3:],
            "eta": eta,
            "finished": state["finished"],
            "ended_with_failure": ended_with_failure,
            "log_path": self.log_path,
            "jobs": jobs,
        }

    def _refresh_loop(self) -> None:
        while not self._stop.wait(1.0):
            try:
                self._render_once()
            except Exception:
                continue

    def _terminal_size(self) -> os.terminal_size:
        try:
            return shutil.get_terminal_size(fallback=(100, 30))
        except Exception:
            return os.terminal_size((100, 30))

    def _render_once(self, *, force: bool = False) -> None:
        """Overwrite one console line; redirected output gets at most one line/minute."""
        try:
            now = time.monotonic()
            snap = self.snapshot(now_monotonic=now)
            count = snap["counts"]
            eta = snap["eta"]
            if snap["ended_with_failure"]:
                estimate = "已结束，未全部成功"
            elif snap["finished"]:
                estimate = (
                    f"本轮完成，{count['waiting']}个待定"
                    if count["waiting"] else "整轮完成"
                )
            elif eta.get("known"):
                estimate = (f"剩{format_duration(eta['low'])}～{format_duration(eta['high'])}"
                            f" 约{eta.get('finish_high', '?')}结束")
            else:
                estimate = "剩余待估"
            line = (f"MT5 第{self.cycle_index}轮 {count['finished']}/{count['total']} "
                    f"成功{count['success']} 待定{count['waiting']} 失败{count['failed']} "
                    f"运行{count['running']} 排队{count['queued']} "
                    f"已用{format_duration(snap['cycle_elapsed'])} | {estimate}")
            active = snap.get("active") or []
            detail = "; ".join(f"{row['symbol']}:{row['stage_label']}" for row in active)
            line += " | " + (detail or snap["phase"])
            width = max(1, self._terminal_size().columns - 1)
            with self._render_lock:
                if self._summary_written:
                    return
                # Error summaries are important events, not repeated heartbeat data.
                for failure in snap.get("failures") or []:
                    key = str(failure["job_id"])
                    if key in self._shown_failures:
                        continue
                    self._shown_failures.add(key)
                    if self._tty:
                        self._console.write("\r" + " " * width + "\r")
                    message = f"失败 {failure['symbol']}：{failure['reason']}"
                    self._console.write(truncate_display(message, width) + "\n")
                for waiting in snap.get("waitings") or []:
                    key = str(waiting["job_id"])
                    if key in self._shown_waitings:
                        continue
                    self._shown_waitings.add(key)
                    if self._tty:
                        self._console.write("\r" + " " * width + "\r")
                    message = f"待定 {waiting['symbol']}：{waiting['reason']}"
                    self._console.write(truncate_display(message, width) + "\n")
                if self._tty:
                    text = truncate_display(line, width)
                    self._console.write("\r" + text + " " * max(0, width - display_width(text)))
                elif force or self._closed or now - self._last_plain_render >= PLAIN_REFRESH_SECONDS:
                    # Dirty stage events cannot bypass the rate limit.
                    self._console.write(line.replace("\n", " ") + "\n")
                    self._last_plain_render = now
                if self._closed:
                    if self._tty:
                        self._console.write("\n")
                    if self.log_path:
                        self._console.write(f"详细日志：{self.log_path}\n")
                    self._summary_written = True
                self._console.flush()
        except Exception:
            return


__all__ = [
    "ConsoleProgress",
    "display_width",
    "estimate_remaining_range",
    "format_duration",
    "format_panel",
    "translate_stage",
    "truncate_display",
]
