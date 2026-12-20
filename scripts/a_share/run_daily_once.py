from __future__ import annotations

"""One foreground, restart-safe daily A-share scan and Telegram delivery."""

if __name__ == "__main__":
    raise SystemExit("A股分析与推送已停用。")

import argparse
import hashlib
import html
import json
import os
import shutil
import sys
import urllib.error
import uuid
from datetime import date, datetime, time
from pathlib import Path
from time import sleep
from typing import Any, Callable, Mapping, Sequence


SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from _paths import REPO_ROOT, RUST_CORE_ROOT, add_project_paths  # noqa: E402

add_project_paths()

from a_share_scanner.production_runtime import (  # noqa: E402
    LockHeldError,
    RunLock,
    TradingCalendar,
    atomic_write_json,
    iso_now,
    now_shanghai,
    run_process_with_timeout,
    sha256_file,
)
from a_share_scanner.fractal_bsp import fractal_signal_verified  # noqa: E402
from a_share_scanner.l0_end_observer import SCHEMA as L0_END_STATE_SCHEMA  # noqa: E402
from a_share_scanner.l0_predictions import prediction_event_verified  # noqa: E402
from a_share_scanner.buy_notification_policy import (  # noqa: E402
    NOTIFICATION_POLICY,
    buy_notification_items,
)
from a_share_scanner.run_revision import (  # noqa: E402
    capture_run_revision,
    validate_current_run_revision,
    validate_scan_result_revisions,
)
from a_share_scanner.telegram_delivery import (  # noqa: E402
    _delivery_error_context,
    DeliveryState,
    DeliveryUncertain,
    TelegramDelivery,
    TelegramDeliveryStore,
    chunk_message,
    derive_receipt_hmac_key,
    receipt_hmac_key_id,
    stable_delivery_key,
)
from a_share_scanner.telegram_document_delivery import deliver_html_document  # noqa: E402
from chan_recursive_engine.a_share.universe import (  # noqa: E402
    dump_universe_csv,
    fetch_tdx_sh_sz_universe,
    load_universe_csv,
)
from chan_recursive_engine.notify.telegram import (  # noqa: E402
    TelegramClient,
    load_telegram_config,
)


BSP_CODES = ("1B", "2B", "3B", "1S", "2S", "3S")
BUY_NOTIFICATION_CODES = ("1B", "2B", "3B")
DELIVERY_KIND = "a_share_daily_six_class_report"
FAILURE_DELIVERY_KIND = "a_share_daily_failure_summary"
DEFAULT_CONFIG = RUST_CORE_ROOT / "config" / "a_share_daily_scanner.json"
DEFAULT_CALENDAR = RUST_CORE_ROOT / "config" / "a_share_trading_calendar_2026.json"
DEFAULT_UNIVERSE = REPO_ROOT / "var" / "a_share" / "daily_buy_universe.csv"
DEFAULT_CACHE = REPO_ROOT / "var" / "a_share" / "cache"
DEFAULT_OUTPUT = REPO_ROOT / "var" / "a_share" / "reports" / "daily_once"
DEFAULT_STATE = REPO_ROOT / "var" / "a_share" / "state"
DEFAULT_RUNTIME = REPO_ROOT / "var" / "a_share" / "runtime" / "daily_once"
DEFAULT_TELEGRAM = REPO_ROOT / "config" / "telegram.local.json"
CHILD_ENTRY = REPO_ROOT / "scripts" / "a_share" / "run_daily_recommendation.py"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run-a-share-daily-once",
        description=(
            "单次运行沪深A股每日扫描；按正式配置计算，收盘后推送确认及临近确认买点与图册。"
        ),
    )
    parser.add_argument("--trade-date", default="", help="补算日期 YYYY-MM-DD；缺省为上海当日")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--calendar", type=Path, default=DEFAULT_CALENDAR)
    parser.add_argument("--universe-csv", type=Path, default=DEFAULT_UNIVERSE)
    parser.add_argument("--cache-root", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--state-root", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--runtime-root", type=Path, default=DEFAULT_RUNTIME)
    parser.add_argument("--telegram-config", type=Path, default=DEFAULT_TELEGRAM)
    parser.add_argument("--max-workers", type=int, default=None)
    parser.add_argument("--limit", type=int, default=None, help="小样本验收；自动强制 --no-send")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--no-refresh", action="store_true", help="隔离验收：不刷新股票池或行情")
    parser.add_argument("--no-send", action="store_true", help="只产报告，不发送Telegram")
    parser.add_argument("--preflight", action="store_true", help="只检查配置、规则和路径；不扫描、不发送")
    parser.add_argument("--timeout-seconds", type=float, default=8 * 60 * 60)
    parser.add_argument("--max-items-per-class", type=int, default=0,
                        help="每类每通道明细上限；0 表示全部（默认）")
    return parser


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"JSON root must be an object: {path}")
    return payload


def _nonempty_historical_anchor(value: Any, prefix: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, nested in value.items():
            field = f"{prefix}.{key}" if prefix else str(key)
            key_text = str(key).lower()
            if nested not in (None, "", [], {}) and (
                "historical_ledger" in key_text
                or key_text in {"ledger", "anchor_ledger", "first_class_anchor_ledger"}
            ):
                found.append(field)
            found.extend(_nonempty_historical_anchor(nested, field))
    elif isinstance(value, (list, tuple)):
        for index, nested in enumerate(value):
            found.extend(_nonempty_historical_anchor(nested, f"{prefix}[{index}]"))
    return found


def validate_daily_config(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"scanner config missing: {path}")
    config = _read_json(path)
    if str(config.get("base_level") or "").upper() != "5M":
        raise RuntimeError("daily config must use base_level=5M")
    if str(config.get("recommendation_level") or "").upper() not in {"L0", "L1"}:
        raise RuntimeError("daily config must use recommendation_level in {L0, L1}")
    codes = {str(item).upper() for item in config.get("include_bsp_codes") or []}
    if codes != set(BSP_CODES):
        raise RuntimeError("daily config must contain exactly 1B/2B/3B/1S/2S/3S")
    sides = {str(item).lower() for item in config.get("include_sides") or []}
    if sides != {"buy", "sell"}:
        raise RuntimeError("daily config must include both buy and sell")
    publication_policy = str(config.get("publication_policy") or "coverage_thresholds")
    if publication_policy not in {"coverage_thresholds", "successful_stocks"}:
        raise RuntimeError("unsupported daily publication_policy")
    if publication_policy == "coverage_thresholds" and float(config.get("min_success_ratio", 0.0)) < 0.95:
        raise RuntimeError("daily config cannot lower min_success_ratio below 0.95")
    if config.get("require_trade_date_match") is not True or config.get("require_session_close") is not True:
        raise RuntimeError("daily config must require matching trade date and session close")
    anchors = _nonempty_historical_anchor(config)
    if anchors:
        raise RuntimeError("daily-once entry rejects historical/anchor ledger: " + ", ".join(anchors))
    return config


def _event_line(index: int, item: Mapping[str, Any]) -> str:
    symbol = html.escape(str(item.get("symbol") or item.get("code") or "?"))
    name = html.escape(str(item.get("name") or ""))
    event_time = html.escape(str(item.get("event_time") or item.get("confirmation_time") or "-"))
    target = item.get("structural_target") or {}
    price = target.get("reference_price", item.get("current_price"))
    price_text = "-" if price in (None, "") else str(price)
    target_price = target.get("target_price")
    space = target.get("target_space_pct")
    if target_price is not None and space is not None:
        direction = "上行空间" if item.get("side") == "buy" else "下行空间"
        selected = target.get("selected_evidence") or {}
        if selected.get("kind") == "final_center_level":
            level_label = "L1" if target.get("schema_version") == "a_share_l1_structural_target_v1" else ""
            basis = level_label + "末中枢" + str(selected.get("field") or "")
        elif target.get("schema_version") == "a_share_l1_structural_target_v1":
            basis = str(target.get("basis") or "L1结构参考")
        else:
            basis = "已确认前高复测" if item.get("side") == "buy" else "已确认前低复测"
        target_text = f"目标 {float(target_price):g}｜{direction} {float(space):.2f}%｜{html.escape(basis)}"
    else:
        reason = str(target.get("unavailable_reason") or "")
        note = "暂无正向结构空间" if reason == "NO_POSITIVE_DIRECTIONAL_SPACE" else "结构目标待定"
        target_text = note
    label = f"{name} " if name else ""
    readiness = item.get("prediction_readiness")
    pending = ("｜待底分型确认" if readiness == "ENDPOINT_FRACTAL_PENDING" else
               "｜待正式登记" if readiness == "FORMAL_REGISTRATION_PENDING" else "")
    return f"{index}. {label}{symbol}｜{event_time}｜参考收盘 {html.escape(price_text)}｜{target_text}{pending}"


def _buy_notification_items(
    items: Sequence[Mapping[str, Any]], *, predictions: bool = False,
) -> list[dict[str, Any]]:
    return buy_notification_items(items, predictions=predictions)


def build_six_class_message(
    *,
    trade_date: str,
    predictions: Sequence[Mapping[str, Any]],
    formal_signals: Sequence[Mapping[str, Any]],
    summary: Mapping[str, Any],
    max_items_per_class: int = 0,
) -> str:
    """Render confirmed and near-confirmed daily buy notifications."""
    prediction_groups = {code: [] for code in BUY_NOTIFICATION_CODES}
    formal_groups = {code: [] for code in BUY_NOTIFICATION_CODES}
    for item in _buy_notification_items(predictions, predictions=True):
        code = str(item.get("bsp_code") or "").upper()
        if code in prediction_groups:
            prediction_groups[code].append(item)
    for item in _buy_notification_items(formal_signals):
        code = str(item.get("bsp_code") or "").upper()
        if code in formal_groups:
            formal_groups[code].append(item)
    recommendation_level = str(summary.get("recommendation_level") or "L0").upper()
    if recommendation_level not in {"L0", "L1"}:
        raise ValueError("unsupported buy notification level")
    lines = [
        f"<b>沪深A股买点 {html.escape(trade_date)}</b>",
        f"口径：5M / {recommendation_level}；买点分正式确认与临近确认。",
        "临近确认：内部结构与背驰等条件已通过，仅缺同端点底分型或正式登记；仍未正式确认。",
        "结构目标仅为参考位，上行空间按报告收盘价计算。",
        (
            f"成功 {int(summary.get('success_count') or 0)}｜失败 {int(summary.get('failure_count') or 0)}"
            f"｜覆盖率 {float(summary.get('success_ratio') or 0.0):.2%}"
        ),
    ]
    if dict(summary.get("coverage_gate") or {}).get("publication_policy") == "successful_stocks":
        lines.append("仅列分析通过的股票；失败股票不进入信号清单，成功率和失败比例不限制本轮发布。")
        if int(summary.get("failure_count") or 0):
            lines.append("本轮为部分分析结果；失败明细见本地报告。")
    limit = max(0, int(max_items_per_class))
    for code in BUY_NOTIFICATION_CODES:
        predicted = prediction_groups[code]
        formal = formal_groups[code]
        lines.extend(
            [
                "",
                f"<b>[{code}] 临近确认 {len(predicted)}｜正式 {len(formal)}</b>",
                "临近确认预测（未正式确认）：",
            ]
        )
        lines.extend(
            [_event_line(index, item) for index, item in enumerate(predicted[:limit] if limit else predicted, 1)]
            or ["0"]
        )
        lines.append("正式确认：")
        lines.extend(
            [_event_line(index, item) for index, item in enumerate(formal[:limit] if limit else formal, 1)]
            or ["0"]
        )
    return "\n".join(lines)


def _hash_manifest(paths: Mapping[str, Path]) -> dict[str, dict[str, str]]:
    manifest: dict[str, dict[str, str]] = {}
    for name, path in paths.items():
        if not path.is_file():
            raise RuntimeError(f"required report missing: {path}")
        manifest[name] = {"path": str(path.resolve()), "sha256": sha256_file(path)}
    return manifest


def _notification_semantic_digest(
    *,
    trade_date: str,
    run_revision_id: str,
    message_sha256: str,
    predictions: Sequence[Mapping[str, Any]],
    formal_signals: Sequence[Mapping[str, Any]],
) -> str:
    """Stable delivery identity with no run path or generated-at bytes."""
    events = []
    for lane, rows in (("prediction", predictions), ("formal", formal_signals)):
        for item in rows:
            events.append(
                {
                    "lane": lane,
                    "symbol": str(item.get("symbol") or ""),
                    "bsp_code": str(item.get("bsp_code") or ""),
                    "event_id": str(item.get("event_id") or ""),
                    "revision": str(
                        item.get("event_revision")
                        or item.get("prediction_revision")
                        or item.get("state_record_id")
                        or ""
                    ),
                }
            )
    payload = json.dumps(
        {
            "schema_version": "a_share_daily_notification_semantics_v1",
            "trade_date": str(trade_date),
            "run_revision_id": str(run_revision_id),
            "message_sha256": str(message_sha256),
            "events": sorted(
                events,
                key=lambda item: (
                    item["lane"], item["bsp_code"], item["symbol"],
                    item["event_id"], item["revision"],
                ),
            ),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _failure_semantic_digest(*, trade_date: str, rule_revision: str, reason: str) -> str:
    payload = json.dumps(
        {
            "schema_version": "a_share_daily_failure_semantics_v1",
            "trade_date": str(trade_date),
            "rule_revision": str(rule_revision),
            "reason": str(reason),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


_CHILD_COVERAGE_GATE_FIELDS = (
    "publication_policy",
    "partial_results",
    "failure_ratio_gate_applied",
    "exact_once_results_passed",
    "passed",
    "reason",
    "classification",
    "min_success_ratio",
    "max_failure_count",
    "expected_stock_count",
    "actual_stock_count",
    "unique_stock_count",
    "expected_count_passed",
    "strict_production_gate",
    "deterministic_failure_ratio",
    "max_deterministic_failure_ratio",
    "transient_failure_ratio",
    "max_transient_failure_ratio",
    "deterministic_failure_count",
    "transient_failure_count",
    "unknown_failure_count",
    "retry_exhausted_count",
)
_CHILD_COVERAGE_COUNT_FIELDS = (
    "success_count",
    "failure_count",
    "deterministic_failure_count",
    "transient_failure_count",
    "unknown_failure_count",
    "retry_exhausted_count",
)


def _read_child_coverage_failure(
    path: Path,
    *,
    trade_date: str,
    run_id: str,
    run_revision_id: str,
) -> dict[str, Any] | None:
    """Read only bounded coverage evidence bound to this supervisor run."""

    try:
        if not path.is_file() or path.stat().st_size > 64 * 1024:
            return None
        payload = _read_json(path)
        identity_raw = payload.get("run_identity")
        gate_raw = payload.get("coverage_gate")
        metrics_raw = payload.get("metrics")
        counts_raw = payload.get("counts")
        if (
            str(payload.get("trade_date") or "") != trade_date
            or str(payload.get("run_id") or "") != run_id
            or str(payload.get("failure_stage") or "") != "coverage_gate"
            or not isinstance(identity_raw, Mapping)
            or not isinstance(gate_raw, Mapping)
            or gate_raw.get("passed") is not False
            or not isinstance(metrics_raw, Mapping)
            or not isinstance(counts_raw, Mapping)
        ):
            return None
        identity = dict(identity_raw)
        if (
            str(identity.get("trade_date") or "") != trade_date
            or str(identity.get("run_id") or "") != run_id
            or str(identity.get("run_revision_id") or "") != run_revision_id
        ):
            return None
        gate = {
            key: gate_raw.get(key)
            for key in _CHILD_COVERAGE_GATE_FIELDS
            if key in gate_raw
        }
        metrics = {
            "stock_count": metrics_raw.get("stock_count"),
            "success_ratio": metrics_raw.get("success_ratio"),
        }
        counts = {
            key: counts_raw.get(key)
            for key in _CHILD_COVERAGE_COUNT_FIELDS
        }
        required = (
            gate.get("reason"),
            gate.get("deterministic_failure_ratio"),
            gate.get("transient_failure_ratio"),
            metrics.get("stock_count"),
            metrics.get("success_ratio"),
            counts.get("success_count"),
            counts.get("failure_count"),
            counts.get("deterministic_failure_count"),
            counts.get("transient_failure_count"),
            counts.get("unknown_failure_count"),
        )
        if gate.get("publication_policy") == "successful_stocks":
            required += (gate.get("exact_once_results_passed"),)
            if gate.get("failure_ratio_gate_applied") is not False:
                return None
        else:
            required += (
                gate.get("min_success_ratio"),
                gate.get("max_deterministic_failure_ratio"),
                gate.get("max_transient_failure_ratio"),
            )
        if any(value is None for value in required):
            return None
        return {
            "failure_stage": "coverage_gate",
            "run_identity": {
                "trade_date": trade_date,
                "run_id": run_id,
                "run_revision_id": run_revision_id,
                "rule_version": str(identity.get("rule_version") or ""),
            },
            "metrics": metrics,
            "counts": counts,
            "coverage_gate": gate,
            "child_error": {"path": str(path.resolve())},
        }
    except (OSError, RuntimeError, TypeError, ValueError, json.JSONDecodeError):
        return None


def _format_percent(value: Any) -> str:
    try:
        return f"{float(value) * 100:.4f}%"
    except (TypeError, ValueError, OverflowError):
        return "未知"


def _coverage_failure_message_lines(details: Mapping[str, Any]) -> list[str]:
    gate = dict(details.get("coverage_gate") or {})
    metrics = dict(details.get("metrics") or {})
    counts = dict(details.get("counts") or {})
    if str(details.get("failure_stage") or "") != "coverage_gate":
        return []
    if gate.get("publication_policy") == "successful_stocks":
        return [
            "发布检查失败：" + html.escape(str(gate.get("reason") or "unknown")),
            f"成功 {counts.get('success_count')}｜失败 {counts.get('failure_count')}｜总数 {metrics.get('stock_count')}",
            "本模式未启用成功率或失败比例门；仍须完整核账且至少一只股票分析成功。",
        ]
    return [
        "门控原因：coverage_gate / "
        + html.escape(str(gate.get("reason") or "unknown")),
        "扫描结果：成功 "
        f"{html.escape(str(counts.get('success_count')))}｜失败 "
        f"{html.escape(str(counts.get('failure_count')))}｜总数 "
        f"{html.escape(str(metrics.get('stock_count')))}",
        "成功率："
        f"{_format_percent(metrics.get('success_ratio'))}｜最低 "
        f"{_format_percent(gate.get('min_success_ratio'))}",
        "确定性失败："
        f"{html.escape(str(counts.get('deterministic_failure_count')))}｜比例 "
        f"{_format_percent(gate.get('deterministic_failure_ratio'))}｜上限 "
        f"{_format_percent(gate.get('max_deterministic_failure_ratio'))}",
        "暂态失败："
        f"{html.escape(str(counts.get('transient_failure_count')))}｜比例 "
        f"{_format_percent(gate.get('transient_failure_ratio'))}｜上限 "
        f"{_format_percent(gate.get('max_transient_failure_ratio'))}｜重试耗尽 "
        f"{html.escape(str(counts.get('retry_exhausted_count')))}",
        "未知失败：" + html.escape(str(counts.get("unknown_failure_count"))),
    ]


def _telegram_preflight(path: Path) -> dict[str, str]:
    credentials = load_telegram_config(path)
    token = str(credentials.get("bot_token") or "").strip()
    chat_id = str(credentials.get("chat_id") or "").strip()
    if not token or not chat_id:
        raise RuntimeError("Telegram config requires non-empty bot_token and chat_id")
    # Construction validates the client contract without making a network call.
    TelegramClient(bot_token=token, chat_id=chat_id)
    return {"bot_token": token, "chat_id": chat_id}


class TelegramNetworkPreflightError(RuntimeError):
    def __init__(self, error_context: Mapping[str, Any]) -> None:
        super().__init__("Telegram getMe network preflight failed")
        self.error_context = dict(error_context)


def _telegram_network_error_context(
    exc: BaseException,
    *,
    attempts: int,
) -> dict[str, Any]:
    cause = exc.__cause__
    root = cause or exc
    context: dict[str, Any] = {
        **_delivery_error_context(exc, stage="getMe"),
        "schema_version": "telegram_network_preflight_error_v1",
        "stage": "getMe",
        "attempts": int(attempts),
        "exception_type": type(exc).__name__,
        "cause_type": type(cause).__name__ if cause is not None else None,
    }
    if isinstance(root, urllib.error.HTTPError):
        status = root.code
        if isinstance(status, int) and not isinstance(status, bool):
            context["http_status"] = int(status)
    elif isinstance(root, urllib.error.URLError):
        reason = root.reason
        context["url_error_reason_type"] = type(reason).__name__
        for attribute, field in (
            ("errno", "url_error_reason_errno"),
            ("winerror", "url_error_reason_winerror"),
        ):
            value = getattr(reason, attribute, None)
            if isinstance(value, int) and not isinstance(value, bool):
                context[field] = int(value)
    elif isinstance(root, OSError):
        for attribute, field in (
            ("errno", "os_error_errno"),
            ("winerror", "os_error_winerror"),
        ):
            value = getattr(root, attribute, None)
            if isinstance(value, int) and not isinstance(value, bool):
                context[field] = int(value)
    return context


def _telegram_network_retryable(exc: BaseException) -> bool:
    root = exc.__cause__ or exc
    if isinstance(root, urllib.error.HTTPError):
        return False
    return isinstance(root, (urllib.error.URLError, TimeoutError, OSError))


def _telegram_network_preflight(
    path: Path,
    *,
    credentials: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    values = dict(credentials or _telegram_preflight(path))
    client = TelegramClient(
        bot_token=str(values["bot_token"]),
        chat_id=str(values["chat_id"]),
        timeout=10,
    )
    recovered_errors: list[dict[str, Any]] = []
    for attempt in range(1, 4):
        try:
            response = client._request_json("getMe", {})
            if not isinstance(response, Mapping) or response.get("ok") is not True:
                raise RuntimeError("Telegram getMe acknowledgement is invalid")
            health: dict[str, Any] = {"status": "READY", "attempts": attempt, "timeout_seconds": 10}
            if recovered_errors:
                health["recovered_errors"] = recovered_errors
            return health
        except Exception as exc:
            context = _telegram_network_error_context(exc, attempts=attempt)
            if attempt < 3 and _telegram_network_retryable(exc):
                recovered_errors.append(context)
                # getMe is read-only. Give a reconnecting local proxy time
                # to recover instead of consuming all probes in one burst.
                sleep((2.0, 8.0)[attempt - 1])
                continue
            raise TelegramNetworkPreflightError(context) from exc
    raise AssertionError("unreachable Telegram preflight loop")


def _persist_receipt(
    *,
    receipt: Mapping[str, Any],
    run_receipt: Path,
    last_run: Path,
    latest_success: Path | None = None,
) -> None:
    atomic_write_json(run_receipt, receipt)
    atomic_write_json(last_run, receipt)
    if latest_success is not None:
        atomic_write_json(latest_success, receipt)


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _same_number(left: Any, right: Any) -> bool:
    try:
        return abs(float(left) - float(right)) <= 1e-8
    except (TypeError, ValueError, OverflowError):
        return left in (None, "") and right in (None, "")


def _time_key(value: Any) -> str:
    return str(value or "").strip().replace("T", " ")[:19]


def _formal_export_matches_source(exported: Mapping[str, Any], source: Mapping[str, Any]) -> bool:
    if any(
        str(exported.get(field) or "") != str(source.get(field) or "")
        for field in ("symbol", "event_id", "event_revision", "bsp_code", "bsp_family", "side")
    ):
        return False
    if _time_key(exported.get("event_time")) != _time_key(source.get("event_time")):
        return False
    if not _same_number(exported.get("event_price"), source.get("event_price")):
        return False
    exported_invalid = dict(exported.get("invalidation") or {})
    source_invalid = dict(source.get("invalidation") or {})
    if any(
        str(exported_invalid.get(field) or "") != str(source_invalid.get(field) or "")
        for field in ("operator", "rule")
    ):
        return False
    return _same_number(exported_invalid.get("price"), source_invalid.get("price"))


def _previous_end_state(pointer: Path) -> Path | None:
    if not pointer.is_file():
        return None
    try:
        payload = _read_json(pointer)
        if (
            str(payload.get("status") or "") != "SUCCEEDED"
            or str(dict(payload.get("delivery") or {}).get("status") or "") != "SENT"
        ):
            return None
        state = dict(payload.get("l0_end_state") or {})
        directory = Path(str(state.get("path") or ""))
        files = dict(state.get("files") or {})
        if not directory.is_dir() or not files:
            return None
        actual_names = {path.name for path in directory.glob("*.json")}
        if actual_names != set(files):
            return None
        for name, expected_sha in files.items():
            path = directory / str(name)
            if not path.is_file() or sha256_file(path) != str(expected_sha):
                return None
        return directory.resolve()
    except Exception:
        return None


def _stage_end_states(*, report_dir: Path, previous_dir: Path | None) -> dict[str, Any]:
    results_path = report_dir / "scan_results.json"
    rows = json.loads(results_path.read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list):
        raise RuntimeError("scan results are unavailable for L0 end-state staging")
    generation = report_dir / "l0_end_state"
    generation.mkdir(parents=False, exist_ok=False)
    if previous_dir is not None:
        for path in previous_dir.glob("*.json"):
            shutil.copyfile(path, generation / path.name)
    for row in rows:
        if not isinstance(row, Mapping) or row.get("ok") is not True:
            continue
        proposal = row.get("l0_end_state_proposal")
        symbol = str(row.get("symbol") or "")
        if not isinstance(proposal, Mapping):
            raise RuntimeError("successful stock is missing L0 end-state proposal")
        if (
            proposal.get("schema_version") != L0_END_STATE_SCHEMA
            or str(proposal.get("symbol") or "") != symbol
            or proposal.get("replay") is not False
        ):
            raise RuntimeError("L0 end-state proposal binding is invalid")
        atomic_write_json(generation / f"{symbol.replace('.', '_')}.json", proposal)
    files = {
        path.name: sha256_file(path)
        for path in sorted(generation.glob("*.json"), key=lambda item: item.name)
    }
    if not files:
        raise RuntimeError("L0 end-state generation is empty")
    return {"path": str(generation.resolve()), "files": files}


def _validate_report_set(
    *,
    report_dir: Path,
    trade_date: str,
    revision: Mapping[str, Any],
    universe_csv: Path,
    limit: int | None,
    offset: int,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, str]]]:
    paths = {
        "daily_candidates_json": report_dir / "daily_candidates.json",
        "daily_candidates_csv": report_dir / "daily_candidates.csv",
        "daily_candidates_html": report_dir / "daily_candidates.html",
        "daily_formal_signals_json": report_dir / "daily_formal_signals.json",
        "daily_formal_signals_csv": report_dir / "daily_formal_signals.csv",
        "daily_formal_signals_html": report_dir / "daily_formal_signals.html",
        "daily_predictions_json": report_dir / "daily_predictions.json",
        "daily_predictions_csv": report_dir / "daily_predictions.csv",
        "daily_sell_signals_json": report_dir / "daily_sell_signals.json",
        "daily_sell_signals_csv": report_dir / "daily_sell_signals.csv",
        "scan_summary_json": report_dir / "scan_summary.json",
        "scan_results_json": report_dir / "scan_results.json",
        "scan_failures_csv": report_dir / "scan_failures.csv",
    }
    buy_charts_path = report_dir / "daily_buy_charts.html"
    if buy_charts_path.is_file():
        paths["daily_buy_charts_html"] = buy_charts_path
    files = _hash_manifest(paths)
    summary = _read_json(paths["scan_summary_json"])
    if summary.get("publishable") is not True or dict(summary.get("coverage_gate") or {}).get("passed") is not True:
        raise RuntimeError("report coverage gate is not publishable")
    if str(summary.get("requested_trade_date") or "") != trade_date:
        raise RuntimeError("report trade date does not match requested trade date")
    publication_config = _read_json(Path(str(revision["config"]["path"])))
    publication_policy = str(publication_config.get("publication_policy") or "coverage_thresholds")
    gate = dict(summary.get("coverage_gate") or {})
    if str(gate.get("publication_policy") or "coverage_thresholds") != publication_policy:
        raise RuntimeError("report publication policy does not match captured config")
    if publication_policy != "successful_stocks" and float(summary.get("success_ratio") or 0.0) < 0.95:
        raise RuntimeError("report success ratio is below 95%")
    run_revision = dict(summary.get("run_revision") or {})
    if str(run_revision.get("run_revision_id") or "") != str(revision.get("run_revision_id") or ""):
        raise RuntimeError("report run revision does not match captured revision")
    if dict(run_revision.get("worker_validation") or {}).get("passed") is not True:
        raise RuntimeError("worker revision validation did not pass")
    results_payload = json.loads(paths["scan_results_json"].read_text(encoding="utf-8-sig"))
    if not isinstance(results_payload, list):
        raise RuntimeError("scan_results.json must contain a list")
    results = [dict(item) for item in results_payload if isinstance(item, Mapping)]
    validate_scan_result_revisions({"results": results}, revision)
    validate_current_run_revision(revision, config_path=Path(str(revision["config"]["path"])))
    universe = load_universe_csv(universe_csv)
    universe_count = len(universe)
    expected_count = (
        max(0, min(int(limit), max(0, universe_count - int(offset))))
        if limit is not None
        else universe_count
    )
    if int(summary.get("stock_count") or -1) != expected_count:
        raise RuntimeError(
            f"dynamic universe count mismatch: report={summary.get('stock_count')} expected={expected_count}"
        )
    selected_universe = universe[int(offset):int(offset) + int(limit)] if limit is not None else universe
    _validate_publication_counts(summary, results, [str(item.symbol) for item in selected_universe])
    predictions_payload = _read_json(paths["daily_predictions_json"])
    formal_payload = _read_json(paths["daily_formal_signals_json"])
    candidates_payload = _read_json(paths["daily_candidates_json"])
    if str(predictions_payload.get("trade_date") or "") != trade_date or str(formal_payload.get("trade_date") or "") != trade_date:
        raise RuntimeError("prediction/formal report date mismatch")
    predictions = [dict(item) for item in predictions_payload.get("predictions") or [] if isinstance(item, Mapping)]
    formal = [dict(item) for item in formal_payload.get("signals") or [] if isinstance(item, Mapping)]
    main_predictions = [
        dict(item)
        for item in candidates_payload.get("predictions") or []
        if isinstance(item, Mapping)
    ]
    if _canonical(main_predictions) != _canonical(predictions):
        raise RuntimeError("main candidate report predictions differ from independent prediction report")
    actual_prediction_counts = {
        code: sum(str(item.get("bsp_code") or "").upper() == code for item in predictions)
        for code in BSP_CODES
    }
    declared_counts = {
        code: int(dict(predictions_payload.get("counts") or {}).get(code) or 0)
        for code in BSP_CODES
    }
    if declared_counts != actual_prediction_counts:
        raise RuntimeError("prediction counts do not match verified prediction rows")
    successful_symbols = {str(row.get("symbol") or "") for row in results if row.get("ok") is True}
    for item in predictions:
        if (
            str(item.get("symbol") or "") not in successful_symbols
            or not prediction_event_verified(item)
            or str(item.get("state") or "") != "WATCH"
            or item.get("formal_bsp") is not False
            or item.get("signal_confirmed") is not False
            or item.get("formal_completion") is not False
            or item.get("execution_claimed") is not False
        ):
            raise RuntimeError("prediction report contains an unverified or formal row")

    source_signals: dict[tuple[str, str], dict[str, Any]] = {}
    for row in results:
        if row.get("ok") is not True:
            continue
        symbol = str(row.get("symbol") or "")
        bundle = row.get("l0_signal_bundle")
        if not isinstance(bundle, Mapping):
            continue
        for raw in bundle.get("signals") or []:
            if not isinstance(raw, Mapping):
                continue
            event = dict(raw)
            event_id = str(event.get("event_id") or "")
            if event_id and fractal_signal_verified(event):
                source_signals[(symbol, event_id)] = event
    for item in formal:
        key = (str(item.get("symbol") or ""), str(item.get("event_id") or ""))
        source = source_signals.get(key)
        if (
            item.get("formal_bsp") is not True
            or item.get("signal_confirmed") is not True
            or source is None
            or source.get("formal_bsp") is not True
            or source.get("signal_confirmed") is not True
            or not _formal_export_matches_source(item, source)
        ):
            raise RuntimeError("formal report row is not bound to verified source evidence")
    _validate_report_structural_targets(
        results,
        [*predictions, *formal, *[
            dict(item) for item in candidates_payload.get("candidates") or []
            if isinstance(item, Mapping)
        ]],
    )
    return summary, predictions, formal, files


def _validate_report_structural_targets(
    results: Sequence[Mapping[str, Any]],
    exported: Sequence[Mapping[str, Any]],
) -> None:
    """Rebuild financial annotations from bound signals and snapshot prices."""
    from a_share_scanner.structural_targets import attach_structural_target

    needed = {(str(item.get("symbol") or ""), str(item.get("event_id") or "")) for item in exported}
    contexts = {}
    sources = {}
    for row in results:
        if row.get("ok") is not True:
            continue
        symbol = str(row.get("symbol") or "")
        contexts[symbol] = (row.get("latest_close"), row.get("market_data_time"))
        bundle = row.get("l0_signal_bundle") or {}
        for source in [*(bundle.get("signals") or []), *(bundle.get("predictions") or [])]:
            if not isinstance(source, Mapping):
                continue
            key = (symbol, str(source.get("event_id") or ""))
            if key in needed:
                sources[key] = source
    for item in exported:
        symbol = str(item.get("symbol") or "")
        key = (symbol, str(item.get("event_id") or ""))
        if key not in sources or symbol not in contexts:
            raise RuntimeError("structural target source context is missing")
        price, cutoff = contexts[symbol]
        displayed_price = item.get("current_price")
        if (isinstance(displayed_price, bool) or isinstance(price, bool)
                or not _same_number(displayed_price, price)):
            raise RuntimeError("structural target display price differs from snapshot close")
        expected = attach_structural_target(
            item, source_event=sources[key], reference_price=price, reference_time=cutoff,
        )
        for field in ("structural_target", "target_price", "target_space_pct", "target_basis"):
            if field not in item or _canonical(item.get(field)) != _canonical(expected.get(field)):
                raise RuntimeError("structural target does not match source evidence: " + field)


def _validate_publication_counts(
    summary: Mapping[str, Any],
    results: Sequence[Mapping[str, Any]],
    expected_symbols: Sequence[str],
) -> None:
    """A partial report must still account for the entire requested universe."""
    symbols = [str(row.get("symbol") or "") for row in results]
    if sorted(symbols) != sorted(expected_symbols) or len(set(symbols)) != len(symbols):
        raise RuntimeError("report results do not account for the selected universe exactly once")
    successful = sum(row.get("ok") is True for row in results)
    if (
        successful == 0
        or int(summary.get("success_count") or 0) != successful
        or int(summary.get("failure_count") or 0) != len(results) - successful
        or int(summary.get("stock_count") or 0) != len(results)
    ):
        raise RuntimeError("report success/failure counts do not match per-stock results")


def _safe_delivery_error_context(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    allowed = {
        "schema_version",
        "stage",
        "exception_type",
        "cause_type",
        "http_status",
        "url_error_reason_type",
        "url_error_reason_errno",
        "url_error_reason_winerror",
    }
    context = {key: value.get(key) for key in allowed if key in value}
    frames = value.get("url_error_reason_traceback")
    if isinstance(frames, Sequence) and not isinstance(frames, (str, bytes)):
        safe_frames = []
        for frame in frames[:12]:
            if not isinstance(frame, Mapping):
                continue
            safe_frames.append(
                {
                    key: frame.get(key)
                    for key in ("file_basename", "function", "line")
                    if key in frame
                }
            )
        if safe_frames:
            context["url_error_reason_traceback"] = safe_frames
    return context or None


def _deliver_message(
    *,
    trade_date: str,
    run_id: str,
    message: str,
    report_sha256: str,
    reports_digest: str,
    telegram_config: Path,
    state_root: Path,
    kind: str = DELIVERY_KIND,
    verify_network: bool = False,
) -> dict[str, Any]:
    try:
        credentials = _telegram_preflight(telegram_config)
        client = TelegramClient(bot_token=credentials["bot_token"], chat_id=credentials["chat_id"],
                                pre_request_connect_attempts=3)
        receipt_key = derive_receipt_hmac_key(credentials["bot_token"])
        key_id = receipt_hmac_key_id(receipt_key)
        chat_hash = hashlib.sha256(str(credentials["chat_id"]).encode("utf-8")).hexdigest()
        store_path = state_root / "telegram_delivery.json"
        delivery = TelegramDelivery(store_path)
        if verify_network:
            effective_digest = reports_digest or hashlib.sha256(message.encode("utf-8")).hexdigest()
            existing = [delivery.store.get(stable_delivery_key(
                trade_date=trade_date, run_id=run_id, chunk_index=index,
                chunk_text=chunk, report_sha256=report_sha256, chat_hash=chat_hash,
                kind=str(kind), canonical_reports_digest=effective_digest,
            )) for index, chunk in enumerate(chunk_message(message))]
            states = [str(item.get("state") or "") if item else None for item in existing]
            scope_unresolved = delivery.store.unresolved_for_identity(
                trade_date=trade_date, chat_hash=chat_hash, kind=str(kind), run_id=run_id,
            )
            # Existing facts and unresolved barriers are checked offline by
            # deliver(). Network readiness matters only for a new request.
            offline_only = (
                all(state == DeliveryState.SENT.value for state in states)
                or any(state not in {None, DeliveryState.SENT.value, DeliveryState.PREPARED.value} for state in states)
                or bool(scope_unresolved)
            )
            if not offline_only:
                _telegram_network_preflight(telegram_config, credentials=credentials)
    except DeliveryUncertain as exc:
        return {"status": "UNCERTAIN", "reason": type(exc).__name__, "receipt_keys": []}
    except TelegramNetworkPreflightError as exc:
        return {
            "status": "NOT_SENT",
            "reason": "telegram_preflight_failed",
            "failure_stage": "telegram_preflight",
            "error_context": dict(exc.error_context),
            "receipt_keys": [],
        }
    except Exception as exc:
        return {"status": "NOT_SENT", "reason": type(exc).__name__, "receipt_keys": []}
    try:
        def send_chunk(chunk: str) -> Any:
            response = client.send_message(chunk)
            # Full signal lists can span several messages in the same chat.
            # Pace acknowledged chunks; ambiguous requests are never retried.
            sleep(1.1)
            return response

        records = delivery.deliver(
            trade_date=trade_date,
            run_id=run_id,
            message=message,
            send=send_chunk,
            report_sha256=report_sha256,
            chat_hash=chat_hash,
            kind=str(kind),
            canonical_reports_digest=reports_digest,
            target_chat_id=credentials["chat_id"],
            provider_hmac_key=receipt_key,
            provider_key_id=key_id,
        )
    except Exception as exc:
        return {"status": "UNCERTAIN", "reason": type(exc).__name__, "receipt_keys": []}
    keys = [str(item.get("delivery_key") or "") for item in records]
    states = {str(item.get("state") or "").upper() for item in records}
    if not records or states != {DeliveryState.SENT.value}:
        unresolved = next(
            (
                item
                for item in records
                if str(item.get("state") or "").upper()
                != DeliveryState.SENT.value
            ),
            {},
        )
        context = _safe_delivery_error_context(unresolved.get("error_context"))
        stage = str(dict(context or {}).get("stage") or "")
        result = {
            "status": "UNCERTAIN",
            "reason": "incomplete_or_unresolved_receipt_set",
            "receipt_keys": keys,
        }
        if context is not None:
            result["error_context"] = context
            result["failure_stage"] = {
                "send_request": "telegram_send_request",
                "provider_ack": "telegram_provider_ack",
            }.get(stage, "telegram_delivery")
        return result
    store = TelegramDeliveryStore(store_path)
    try:
        for key in keys:
            store.verify_provider_success(
                key,
                provider_hmac_key=receipt_key,
                provider_key_id=key_id,
                run_id=run_id,
            )
    except Exception as exc:
        return {"status": "UNCERTAIN", "reason": type(exc).__name__, "receipt_keys": keys}
    return {
        "status": "SENT",
        "receipt_keys": keys,
        "store_path": str(store_path.resolve()),
        "provider_key_id": key_id,
        "chat_hash": chat_hash,
    }


def _delivery_terminal(status: str) -> tuple[str, int]:
    normalized = str(status).upper()
    if normalized in {"SENT", "NO_SEND"}:
        return "SUCCEEDED", 0
    if normalized == "NOT_SENT":
        return "FAILED", 1
    return "DELIVERY_UNCERTAIN", 4


def _deliver_buy_chart_attachment(
    *, receipt: Mapping[str, Any], args: argparse.Namespace,
) -> dict[str, Any]:
    artifact = dict(dict(receipt.get("reports") or {}).get("daily_buy_charts_html") or {})
    if not artifact:
        return {"status": "NOT_SENT", "stage": "chart_artifact", "reason": "buy_chart_html_missing"}
    try:
        credentials = _telegram_preflight(args.telegram_config)
        client = TelegramClient(
            bot_token=credentials["bot_token"], chat_id=credentials["chat_id"],
            timeout=180, pre_request_connect_attempts=3,
        )
        return deliver_html_document(
            html_path=Path(str(artifact["path"])), expected_sha256=str(artifact["sha256"]),
            trade_date=str(receipt["trade_date"]), run_id=str(receipt["run_id"]),
            state_root=args.state_root, client=client,
        )
    except Exception as exc:
        return {"status": "UNCERTAIN", "stage": "chart_attachment", "error_type": type(exc).__name__}


def _chart_pending_pointer(
    *, path: Path, receipt_path: Path, receipt: Mapping[str, Any], phase: str,
) -> None:
    atomic_write_json(path, {
        "schema_version": "a_share_pending_buy_chart_v1",
        "status": phase, "trade_date": receipt["trade_date"],
        "run_id": receipt["run_id"], "source_receipt_path": str(receipt_path.resolve()),
        "run_revision_id": receipt.get("run_revision_id"), "updated_at": iso_now(),
    })


def _complete_chart_attachment(
    *, args: argparse.Namespace, receipt: Mapping[str, Any],
    checkpoint_path: Path, pending_path: Path,
) -> tuple[dict[str, Any], int]:
    pending = {**receipt, "status": "DELIVERY_UNCERTAIN",
               "failure_stage": "telegram_buy_chart_pending", "buy_chart_delivery": {"status": "PENDING"}}
    atomic_write_json(checkpoint_path, pending)
    _chart_pending_pointer(path=pending_path, receipt_path=checkpoint_path,
                           receipt=pending, phase="ATTACHMENT_PENDING")
    document = _deliver_buy_chart_attachment(receipt=pending, args=args)
    successful = document.get("status") in {"SENT", "ALREADY_SENT"}
    status = "SUCCEEDED" if successful else "DELIVERY_UNCERTAIN"
    completed = {**pending, "status": status, "buy_chart_delivery": document, "finished_at": iso_now()}
    if successful:
        completed.pop("failure_stage", None)
    else:
        completed["failure_stage"] = "telegram_buy_chart_attachment"
    atomic_write_json(checkpoint_path, completed)
    return completed, 0 if successful else 4


def _recover_body_receipt(receipt: Mapping[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    """Read signed acknowledgements only after a crash between body and chart."""
    credentials = _telegram_preflight(args.telegram_config)
    key = derive_receipt_hmac_key(credentials["bot_token"])
    key_id = receipt_hmac_key_id(key)
    chat_hash = hashlib.sha256(credentials["chat_id"].encode("utf-8")).hexdigest()
    artifact = dict(receipt["message"])
    path = Path(str(artifact["path"]))
    if sha256_file(path) != str(artifact["sha256"]):
        raise RuntimeError("pending body artifact changed")
    store_path = args.state_root / "telegram_delivery.json"
    store = TelegramDeliveryStore(store_path)
    keys = []
    for index, chunk in enumerate(chunk_message(path.read_text(encoding="utf-8"))):
        delivery_key = stable_delivery_key(
            trade_date=str(receipt["trade_date"]), run_id=str(receipt["run_id"]),
            chunk_index=index, chunk_text=chunk, report_sha256=str(artifact["sha256"]),
            chat_hash=chat_hash, kind=DELIVERY_KIND,
            canonical_reports_digest=str(receipt["notification_semantic_digest"]),
        )
        store.verify_provider_success(delivery_key, provider_hmac_key=key,
                                      provider_key_id=key_id, run_id=str(receipt["run_id"]))
        keys.append(delivery_key)
    if not keys:
        raise RuntimeError("pending body has no signed acknowledgements")
    return {"status": "SENT", "receipt_keys": keys, "store_path": str(store_path.resolve()),
            "provider_key_id": key_id, "chat_hash": chat_hash}


def _finish_failure(
    *,
    args: argparse.Namespace,
    base_receipt: Mapping[str, Any],
    run_receipt: Path,
    last_run: Path,
    reason: str,
    status: str = "FAILED",
    exit_code: int = 1,
    rule_revision: str = "",
    alert_ready: bool = False,
    lock_held: bool = False,
    details: Mapping[str, Any] | None = None,
) -> int:
    delivery: dict[str, Any] = {"status": "NOT_SENT", "reason": "send_disabled_or_unavailable"}
    failure_details = dict(details or {})
    receipt = {
        **dict(base_receipt),
        "status": str(status),
        "reason": str(reason),
        "rule_version": str(rule_revision),
        "delivery": delivery,
        "finished_at": iso_now(),
        **failure_details,
    }
    # The failure fact must survive even if notification setup or provider
    # acknowledgement fails after a long scan.
    _persist_receipt(receipt=receipt, run_receipt=run_receipt, last_run=last_run)
    if args.preflight:
        delivery = {"status": "NOT_SENT", "reason": "preflight_never_sends"}
    elif alert_ready and not args.no_send and args.limit is None:
        message_lines = [
            f"<b>沪深A股每日扫描失败 {html.escape(str(base_receipt.get('trade_date') or ''))}</b>",
            "本轮未产生可发送的正式推荐，旧成功结果未被覆盖。",
            f"失败阶段：{html.escape(str(reason))}",
        ]
        message_lines.extend(_coverage_failure_message_lines(failure_details))
        message = "\n".join(message_lines)
        message_sha = hashlib.sha256(message.encode("utf-8")).hexdigest()

        def send_failure() -> dict[str, Any]:
            return _deliver_message(
                trade_date=str(base_receipt.get("trade_date") or ""),
                run_id=str(base_receipt.get("run_id") or ""),
                message=message,
                report_sha256=message_sha,
                reports_digest=_failure_semantic_digest(
                    trade_date=str(base_receipt.get("trade_date") or ""),
                    rule_revision=str(rule_revision),
                    reason=str(reason),
                ),
                telegram_config=args.telegram_config,
                state_root=args.state_root,
                kind=FAILURE_DELIVERY_KIND,
            )

        try:
            if lock_held:
                delivery = send_failure()
            else:
                with RunLock(args.state_root / "a_share_daily_scan.lock"):
                    delivery = send_failure()
        except LockHeldError:
            delivery = {"status": "NOT_SENT", "reason": "run_lock_held"}
        except Exception as exc:
            delivery = {"status": "NOT_SENT", "reason": type(exc).__name__}
    receipt = {**receipt, "delivery": delivery, "finished_at": iso_now()}
    _persist_receipt(receipt=receipt, run_receipt=run_receipt, last_run=last_run)
    print(json.dumps(receipt, ensure_ascii=False))
    return int(exit_code)


def _already_sent(
    *,
    pointer: Path,
    trade_date: str,
    revision: Mapping[str, Any],
    telegram_config: Path,
    allow_pending_document: bool = False,
) -> dict[str, Any] | None:
    if not pointer.is_file():
        return None
    try:
        payload = _read_json(pointer)
        if (
            str(payload.get("status") or "") not in (
                {"SUCCEEDED", "DELIVERY_UNCERTAIN"} if allow_pending_document else {"SUCCEEDED"}
            )
            or str(payload.get("trade_date") or "") != trade_date
            or str(payload.get("run_revision_id") or "") != str(revision.get("run_revision_id") or "")
            or str(payload.get("runner_sha256") or "") != sha256_file(Path(__file__))
            or str(dict(payload.get("delivery") or {}).get("status") or "") != "SENT"
        ):
            return None
        for artifact in dict(payload.get("reports") or {}).values():
            path = Path(str(artifact.get("path") or ""))
            if not path.is_file() or sha256_file(path) != str(artifact.get("sha256") or ""):
                return None
        credentials = _telegram_preflight(telegram_config)
        receipt_key = derive_receipt_hmac_key(credentials["bot_token"])
        delivery = dict(payload.get("delivery") or {})
        current_chat_hash = hashlib.sha256(str(credentials["chat_id"]).encode("utf-8")).hexdigest()
        if str(delivery.get("chat_hash") or "") != current_chat_hash:
            return None
        store = TelegramDeliveryStore(Path(str(delivery.get("store_path") or "")))
        for key in delivery.get("receipt_keys") or []:
            record = store.verify_provider_success(
                str(key),
                provider_hmac_key=receipt_key,
                provider_key_id=str(delivery.get("provider_key_id") or ""),
                run_id=str(payload.get("run_id") or ""),
            )
            if (
                str(record.get("trade_date") or "") != trade_date
                or str(record.get("kind") or "") != DELIVERY_KIND
                or str(record.get("chat_hash") or "") != current_chat_hash
                or str(record.get("report_sha256") or "")
                != str(dict(payload.get("message") or {}).get("sha256") or "")
                or str(record.get("canonical_reports_digest") or "")
                != str(payload.get("notification_semantic_digest") or "")
            ):
                return None
        if not delivery.get("receipt_keys"):
            return None
        return payload
    except Exception:
        return None


def _resume_chart_report(
    *, args: argparse.Namespace, source: Mapping[str, Any], checkpoint_path: Path,
    pending_path: Path, base_receipt: Mapping[str, Any], run_receipt: Path,
    last_run: Path, latest_success: Path,
) -> int:
    completed, code = _complete_chart_attachment(
        args=args, receipt=source, checkpoint_path=checkpoint_path, pending_path=pending_path,
    )
    if code == 0:
        atomic_write_json(latest_success, completed)
    receipt = {
        **base_receipt,
        **{key: completed[key] for key in (
            "coverage", "analysis_status", "publication_policy", "coverage_gate",
            "prediction_counts", "formal_counts", "notification_scope", "reports",
            "notification_semantic_digest", "message", "delivery", "buy_chart_delivery",
        ) if key in completed},
        "status": "ALREADY_SENT" if code == 0 else "DELIVERY_UNCERTAIN",
        "prior_run_id": source["run_id"], "prior_run_receipt": str(checkpoint_path.resolve()),
        "run_revision_id": source["run_revision_id"], "finished_at": iso_now(),
    }
    if code:
        receipt["failure_stage"] = "telegram_buy_chart_attachment"
    _persist_receipt(receipt=receipt, run_receipt=run_receipt, last_run=last_run)
    if code == 0:
        _chart_pending_pointer(path=pending_path, receipt_path=checkpoint_path,
                               receipt=completed, phase="RESOLVED")
    print(json.dumps(receipt, ensure_ascii=False))
    return code


def _child_command(
    args: argparse.Namespace,
    *,
    trade_date: str,
    output_dir: Path,
    revision_path: Path,
    progress_path: Path,
    child_log_dir: Path,
    expected_stock_count: int,
    previous_end_state: Path | None,
) -> list[str]:
    command = [
        sys.executable,
        str(CHILD_ENTRY),
        "--config",
        str(args.config.resolve()),
        "--universe-csv",
        str(args.universe_csv.resolve()),
        "--telegram-config",
        str(args.telegram_config.resolve()),
        "--output-dir",
        str(output_dir.resolve()),
        "--trade-date",
        trade_date,
        "--cache-root",
        str(args.cache_root.resolve()),
        "--progress-path",
        str(progress_path.resolve()),
        "--log-dir",
        str(child_log_dir.resolve()),
        "--run-revision-evidence",
        str(revision_path.resolve()),
        "--expected-stock-count",
        str(expected_stock_count),
        "--no-send",
    ]
    if args.max_workers is not None:
        command.extend(["--max-workers", str(args.max_workers)])
    if previous_end_state is not None:
        command.extend(["--l0-end-state-generation", str(previous_end_state.resolve())])
    if args.limit is not None:
        command.extend(["--limit", str(args.limit), "--offset", str(args.offset)])
    if args.no_refresh:
        command.append("--no-refresh")
    return command


def run_once(args: argparse.Namespace) -> int:
    args.config = args.config.resolve()
    args.calendar = args.calendar.resolve()
    args.universe_csv = args.universe_csv.resolve()
    args.cache_root = args.cache_root.resolve()
    args.output_root = args.output_root.resolve()
    args.state_root = args.state_root.resolve()
    args.runtime_root = args.runtime_root.resolve()
    args.telegram_config = args.telegram_config.resolve()
    current = now_shanghai()
    raw_trade_date = str(args.trade_date or current.date().isoformat())
    try:
        trade_date = date.fromisoformat(raw_trade_date).isoformat()
        invalid_trade_date = False
    except ValueError:
        trade_date = current.date().isoformat()
        invalid_trade_date = True
    run_id = f"{trade_date.replace('-', '')}-{current.strftime('%H%M%S')}-{uuid.uuid4().hex[:8]}"
    sample = args.limit is not None
    pointer_root = args.state_root / ("daily_once_sample" if sample else "daily_once")
    latest_success = pointer_root / "latest_success.json"
    last_run = pointer_root / "last_run.json"
    pending_chart = pointer_root / "pending_buy_chart.json"
    run_dir = args.runtime_root / ("samples" if sample else "full") / trade_date / run_id
    run_receipt = run_dir / "run_receipt.json"
    delivery_checkpoint = run_dir / "delivery_checkpoint.json"
    run_dir.mkdir(parents=True, exist_ok=True)
    base_receipt = {
        "schema_version": "a_share_daily_once_receipt_v1",
        "run_id": run_id,
        "trade_date": trade_date,
        "created_at": iso_now(current),
        "sample": sample,
        "limit": args.limit,
        "offset": args.offset,
    }
    launch_id = str(getattr(args, "_daily_launch_id", "") or "").strip()
    if launch_id:
        base_receipt["launch_id"] = launch_id
    failure_context = {
        "base_receipt": base_receipt,
        "run_receipt": run_receipt,
        "last_run": last_run,
        "alert_ready": False,
        "rule_revision": "",
    }
    setattr(args, "_daily_once_failure_context", failure_context)
    running_receipt = {**base_receipt, "status": "RUNNING"}
    _persist_receipt(
        receipt=running_receipt,
        run_receipt=run_receipt,
        last_run=last_run,
    )
    on_receipt_created = getattr(args, "_daily_on_receipt_created", None)
    if callable(on_receipt_created):
        on_receipt_created(run_receipt)
        setattr(args, "_daily_on_receipt_created", None)
    alert_ready = False
    telegram_credentials: dict[str, str] | None = None
    if invalid_trade_date:
        return _finish_failure(
            args=args, base_receipt=base_receipt, run_receipt=run_receipt,
            last_run=last_run, reason="invalid_trade_date", status="FAILED_PREFLIGHT",
            exit_code=2,
        )
    if args.limit is not None:
        if args.limit <= 0 or args.offset < 0:
            return _finish_failure(
                args=args, base_receipt=base_receipt, run_receipt=run_receipt,
                last_run=last_run, reason="invalid_sample_scope", status="FAILED_PREFLIGHT",
                exit_code=2,
            )
        args.no_send = True
    if trade_date > current.date().isoformat():
        return _finish_failure(
            args=args, base_receipt=base_receipt, run_receipt=run_receipt,
            last_run=last_run, reason="future_trade_date", status="NOT_READY",
            exit_code=3,
        )
    try:
        if not args.no_send:
            if not args.telegram_config.is_file():
                raise FileNotFoundError("Telegram config missing")
            telegram_credentials = _telegram_preflight(args.telegram_config)
            alert_ready = True
            failure_context["alert_ready"] = True
        config = validate_daily_config(args.config)
        if not CHILD_ENTRY.is_file():
            raise FileNotFoundError("daily scanner child missing")
        if not args.universe_csv.is_file():
            raise FileNotFoundError("universe CSV missing")
        if not args.cache_root.is_dir():
            raise FileNotFoundError("cache root missing")
        calendar = TradingCalendar(args.calendar)
    except Exception as exc:
        return _finish_failure(
            args=args, base_receipt=base_receipt, run_receipt=run_receipt,
            last_run=last_run, reason="preflight_validation_failed",
            status="FAILED_PREFLIGHT", exit_code=2, alert_ready=alert_ready,
            details={"error_type": type(exc).__name__},
        )
    calendar_status = calendar.status(trade_date)

    if calendar_status == "CLOSED":
        receipt = {**base_receipt, "status": "SKIPPED", "reason": "market_closed"}
        _persist_receipt(receipt=receipt, run_receipt=run_receipt, last_run=last_run)
        print(json.dumps(receipt, ensure_ascii=False))
        return 0
    if calendar_status != "OPEN":
        return _finish_failure(
            args=args, base_receipt=base_receipt, run_receipt=run_receipt,
            last_run=last_run, reason=f"calendar_{calendar_status.lower()}",
            status="FAILED_PREFLIGHT", exit_code=2, alert_ready=alert_ready,
        )
    close_text = str(config.get("session_close_min_time") or "15:00:00")
    close_time = time.fromisoformat(close_text)
    if trade_date == current.date().isoformat() and current.time().replace(tzinfo=None) < close_time:
        receipt = {**base_receipt, "status": "NOT_READY", "reason": "market_not_closed"}
        _persist_receipt(receipt=receipt, run_receipt=run_receipt, last_run=last_run)
        print(json.dumps(receipt, ensure_ascii=False))
        return 3

    environment = os.environ.copy()
    if os.name == "nt" and not environment.get("TMPDIR"):
        runtime_temp = args.runtime_root / "tmp"
        runtime_temp.mkdir(parents=True, exist_ok=True)
        temp_path = str(runtime_temp)
        environment.update(TMPDIR=temp_path, TEMP=temp_path, TMP=temp_path)
    environment.update(
        {
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "CHAN_L0_RULESET": "ver9",
            "CHAN_L0_ENDPOINT_POLICY": "legacy_compatible",
            "CHAN_INCREMENTAL_SCOPE": "off",
            "A_SHARE_SUPERVISOR_RUN_ID": run_id,
        }
    )
    os.environ.update(
        {
            "CHAN_L0_RULESET": "ver9",
            "CHAN_L0_ENDPOINT_POLICY": "legacy_compatible",
            "CHAN_INCREMENTAL_SCOPE": "off",
        }
    )
    try:
        revision = capture_run_revision(config_path=args.config)
    except Exception as exc:
        return _finish_failure(
            args=args, base_receipt=base_receipt, run_receipt=run_receipt,
            last_run=last_run, reason="revision_capture_failed",
            status="FAILED_PREFLIGHT", exit_code=2, alert_ready=alert_ready,
            details={"error_type": type(exc).__name__},
        )
    revision_path = run_dir / "run_revision.json"
    failure_context["rule_revision"] = str(revision.get("rule_version") or "")
    atomic_write_json(revision_path, revision)
    if args.preflight:
        telegram_health: dict[str, Any] = {
            "status": "NOT_CHECKED",
            "reason": "send_disabled",
        }
        if not args.no_send:
            try:
                telegram_health = _telegram_network_preflight(
                    args.telegram_config,
                    credentials=telegram_credentials,
                )
            except TelegramNetworkPreflightError as exc:
                return _finish_failure(
                    args=args,
                    base_receipt=base_receipt,
                    run_receipt=run_receipt,
                    last_run=last_run,
                    reason="telegram_preflight",
                    status="FAILED_PREFLIGHT",
                    exit_code=2,
                    rule_revision=str(revision.get("rule_version") or ""),
                    alert_ready=False,
                    details={
                        "failure_stage": "telegram_preflight",
                        "alert_ready": False,
                        "error_context": dict(exc.error_context),
                        "run_revision_id": revision.get("run_revision_id"),
                    },
                )
        receipt = {
            **base_receipt,
            "status": "PREFLIGHT_OK",
            "rule_version": revision.get("rule_version"),
            "run_revision_id": revision.get("run_revision_id"),
            "send_enabled": not args.no_send,
            "telegram_health": telegram_health,
        }
        _persist_receipt(receipt=receipt, run_receipt=run_receipt, last_run=last_run)
        print(json.dumps(receipt, ensure_ascii=False))
        return 0

    with RunLock(args.state_root / "a_share_daily_scan.lock"):
        if not args.no_send and not sample:
            if pending_chart.is_file():
                pending = _read_json(pending_chart)
                if (pending.get("trade_date") == trade_date
                        and pending.get("status") in {"BODY_PENDING", "ATTACHMENT_PENDING"}):
                    try:
                        source_path = Path(str(pending["source_receipt_path"]))
                        source = _read_json(source_path)
                        if (source.get("run_id") != pending.get("run_id")
                                or source.get("run_revision_id") != pending.get("run_revision_id")):
                            raise RuntimeError("pending chart source binding mismatch")
                        if pending.get("status") == "BODY_PENDING":
                            source["delivery"] = _recover_body_receipt(source, args)
                            atomic_write_json(source_path, source)
                        prior = _already_sent(
                            pointer=source_path, trade_date=trade_date, revision=revision,
                            telegram_config=args.telegram_config, allow_pending_document=True,
                        )
                        if prior is None:
                            raise RuntimeError("pending chart report verification failed")
                    except Exception as exc:
                        return _finish_failure(
                            args=args, base_receipt=base_receipt, run_receipt=run_receipt,
                            last_run=last_run, reason="pending_buy_chart_not_verified",
                            status="DELIVERY_UNCERTAIN", exit_code=4, alert_ready=False,
                            lock_held=True, details={"failure_stage": "telegram_buy_chart_recovery",
                                                     "error_type": type(exc).__name__,
                                                     "pending_receipt": str(pending_chart)},
                        )
                    failure_context["alert_ready"] = False
                    failure_context["delivery_checkpoint_path"] = str(source_path)
                    return _resume_chart_report(
                        args=args, source=prior, checkpoint_path=source_path,
                        pending_path=pending_chart, base_receipt=base_receipt,
                        run_receipt=run_receipt, last_run=last_run, latest_success=latest_success,
                    )
            prior = _already_sent(
                pointer=latest_success,
                trade_date=trade_date,
                revision=revision,
                telegram_config=args.telegram_config,
            )
            if prior is not None:
                if "daily_buy_charts_html" in dict(prior.get("reports") or {}):
                    failure_context["alert_ready"] = False
                    failure_context["delivery_checkpoint_path"] = str(run_dir / "prior_report_receipt.json")
                    return _resume_chart_report(
                        args=args, source=prior,
                        checkpoint_path=run_dir / "prior_report_receipt.json",
                        pending_path=pending_chart, base_receipt=base_receipt,
                        run_receipt=run_receipt, last_run=last_run, latest_success=latest_success,
                    )
                receipt = {
                    **base_receipt,
                    "status": "ALREADY_SENT",
                    "prior_run_id": prior.get("run_id"),
                    "run_revision_id": revision.get("run_revision_id"),
                }
                _persist_receipt(receipt=receipt, run_receipt=run_receipt, last_run=last_run)
                print(json.dumps(receipt, ensure_ascii=False))
                return 0
            try:
                telegram_health = _telegram_network_preflight(
                    args.telegram_config,
                    credentials=telegram_credentials,
                )
                atomic_write_json(run_dir / "telegram_preflight.json", telegram_health)
            except TelegramNetworkPreflightError as exc:
                alert_ready = False
                failure_context["alert_ready"] = False
                return _finish_failure(
                    args=args,
                    base_receipt=base_receipt,
                    run_receipt=run_receipt,
                    last_run=last_run,
                    reason="telegram_preflight",
                    status="FAILED",
                    exit_code=1,
                    rule_revision=str(revision.get("rule_version") or ""),
                    alert_ready=False,
                    lock_held=True,
                    details={
                        "failure_stage": "telegram_preflight",
                        "alert_ready": False,
                        "error_context": dict(exc.error_context),
                        "run_revision_id": revision.get("run_revision_id"),
                    },
                )

        previous_end_state = _previous_end_state(latest_success) if not sample else None
        output_dir = args.output_root / ("samples" if sample else "full") / trade_date / run_id
        progress_path = run_dir / "progress.json"
        if not args.no_refresh:
            refreshed_universe = fetch_tdx_sh_sz_universe()
            if not refreshed_universe:
                raise RuntimeError("refreshed Shanghai/Shenzhen universe is empty")
            dump_universe_csv(refreshed_universe, args.universe_csv)
        universe_count = len(load_universe_csv(args.universe_csv))
        expected_stock_count = (
            max(0, min(int(args.limit), max(0, universe_count - int(args.offset))))
            if args.limit is not None
            else universe_count
        )
        if expected_stock_count <= 0:
            raise RuntimeError("selected stock universe is empty")
        child_log_dir = run_dir / "child_logs"
        command = _child_command(
            args,
            trade_date=trade_date,
            output_dir=output_dir,
            revision_path=revision_path,
            progress_path=progress_path,
            child_log_dir=child_log_dir,
            expected_stock_count=expected_stock_count,
            previous_end_state=previous_end_state,
        )
        stdout_path = run_dir / "child.stdout.log"
        stderr_path = run_dir / "child.stderr.log"

        def heartbeat() -> None:
            atomic_write_json(
                run_dir / "heartbeat.json",
                {"run_id": run_id, "trade_date": trade_date, "heartbeat_at": iso_now()},
            )

        try:
            with stdout_path.open("w", encoding="utf-8", newline="\n") as stdout, stderr_path.open(
                "w", encoding="utf-8", newline="\n"
            ) as stderr:
                code, timed_out = run_process_with_timeout(
                    command,
                    timeout_seconds=args.timeout_seconds,
                    cwd=REPO_ROOT,
                    env=environment,
                    stdout=stdout,
                    stderr=stderr,
                    heartbeat=heartbeat,
                    poll_seconds=5.0,
                )
        except Exception as exc:
            return _finish_failure(
                args=args, base_receipt=base_receipt, run_receipt=run_receipt,
                last_run=last_run, reason="child_launch_failed",
                rule_revision=str(revision.get("rule_version") or ""),
                alert_ready=alert_ready,
                lock_held=True,
                details={
                    "error_type": type(exc).__name__,
                    "run_revision_id": revision.get("run_revision_id"),
                    "logs": {"stdout": str(stdout_path), "stderr": str(stderr_path), "progress": str(progress_path)},
                },
            )
        if code != 0 or timed_out:
            child_error_path = child_log_dir / "latest_error.json"
            coverage_failure = (
                None
                if timed_out
                else _read_child_coverage_failure(
                    child_error_path,
                    trade_date=trade_date,
                    run_id=run_id,
                    run_revision_id=str(revision.get("run_revision_id") or ""),
                )
            )
            failure_reason = (
                "child_timeout"
                if timed_out
                else "coverage_gate"
                if coverage_failure is not None
                else "child_nonzero_exit"
            )
            failure_details: dict[str, Any] = {
                "child_exit_code": code,
                "run_revision_id": revision.get("run_revision_id"),
                "logs": {
                    "stdout": str(stdout_path),
                    "stderr": str(stderr_path),
                    "progress": str(progress_path),
                    "child_error": str(child_error_path),
                },
            }
            if coverage_failure is not None:
                failure_details.update(coverage_failure)
            return _finish_failure(
                args=args, base_receipt=base_receipt, run_receipt=run_receipt,
                last_run=last_run,
                reason=failure_reason,
                rule_revision=str(revision.get("rule_version") or ""),
                alert_ready=alert_ready,
                lock_held=True,
                details=failure_details,
            )

        try:
            summary, predictions, formal, reports = _validate_report_set(
                report_dir=output_dir,
                trade_date=trade_date,
                revision=revision,
                universe_csv=args.universe_csv,
                limit=args.limit,
                offset=args.offset,
            )
        except Exception as exc:
            return _finish_failure(
                args=args, base_receipt=base_receipt, run_receipt=run_receipt,
                last_run=last_run, reason="report_validation_failed",
                rule_revision=str(revision.get("rule_version") or ""),
                alert_ready=alert_ready,
                lock_held=True,
                details={
                    "error_type": type(exc).__name__,
                    "run_revision_id": revision.get("run_revision_id"),
                    "logs": {"stdout": str(stdout_path), "stderr": str(stderr_path), "progress": str(progress_path)},
                },
            )
        notification_predictions = _buy_notification_items(predictions, predictions=True)
        notification_formal = _buy_notification_items(formal)
        message = build_six_class_message(
            trade_date=trade_date,
            predictions=notification_predictions,
            formal_signals=notification_formal,
            summary=summary,
            max_items_per_class=args.max_items_per_class,
        )
        message_path = run_dir / "telegram_message.html"
        message_path.write_text(message, encoding="utf-8", newline="\n")
        message_sha = sha256_file(message_path)
        notification_digest = _notification_semantic_digest(
            trade_date=trade_date,
            run_revision_id=str(revision.get("run_revision_id") or ""),
            message_sha256=message_sha,
            predictions=notification_predictions,
            formal_signals=notification_formal,
        )
        try:
            end_state = _stage_end_states(
                report_dir=output_dir,
                previous_dir=previous_end_state,
            )
        except Exception as exc:
            return _finish_failure(
                args=args, base_receipt=base_receipt, run_receipt=run_receipt,
                last_run=last_run, reason="end_state_validation_failed",
                rule_revision=str(revision.get("rule_version") or ""),
                alert_ready=alert_ready,
                lock_held=True,
                details={
                    "error_type": type(exc).__name__,
                    "run_revision_id": revision.get("run_revision_id"),
                },
            )
        receipt = {
            **base_receipt,
            "status": "DELIVERY_UNCERTAIN",
            "rule_version": revision.get("rule_version"),
            "run_revision_id": revision.get("run_revision_id"),
            "runner_sha256": sha256_file(Path(__file__)),
            "coverage": {
                "stock_count": summary.get("stock_count"),
                "success_count": summary.get("success_count"),
                "failure_count": summary.get("failure_count"),
                "success_ratio": summary.get("success_ratio"),
            },
            "analysis_status": summary.get("status"),
            "publication_policy": dict(summary.get("coverage_gate") or {}).get("publication_policy", "coverage_thresholds"),
            "coverage_gate": dict(summary.get("coverage_gate") or {}),
            "prediction_counts": {code: sum(str(item.get("bsp_code") or "").upper() == code for item in predictions) for code in BSP_CODES},
            "formal_counts": {code: sum(str(item.get("bsp_code") or "").upper() == code for item in formal) for code in BSP_CODES},
            "notification_scope": {
                "recommendation_level": str(summary.get("recommendation_level") or "L0").upper(),
                "prediction_policy": NOTIFICATION_POLICY,
                "sides": ["buy"],
                "bsp_codes": list(BUY_NOTIFICATION_CODES),
                "prediction_counts": {code: sum(str(item.get("bsp_code") or "").upper() == code for item in notification_predictions) for code in BUY_NOTIFICATION_CODES},
                "formal_counts": {code: sum(str(item.get("bsp_code") or "").upper() == code for item in notification_formal) for code in BUY_NOTIFICATION_CODES},
            },
            "reports": reports,
            "notification_semantic_digest": notification_digest,
            "message": {"path": str(message_path), "sha256": message_sha},
            "l0_end_state": end_state,
            "delivery": {"status": "PENDING", "receipt_keys": []},
            "logs": {"stdout": str(stdout_path), "stderr": str(stderr_path), "progress": str(progress_path)},
            "finished_at": iso_now(),
        }
        if args.no_send:
            delivery = {"status": "NO_SEND", "receipt_keys": []}
        else:
            receipt["failure_stage"] = "telegram_body_pending"
            receipt["buy_chart_delivery"] = {"status": "PENDING"}
            failure_context["alert_ready"] = False
            failure_context["delivery_checkpoint_path"] = str(delivery_checkpoint)
            atomic_write_json(delivery_checkpoint, receipt)
            _persist_receipt(receipt=receipt, run_receipt=run_receipt, last_run=last_run)
            _chart_pending_pointer(path=pending_chart, receipt_path=delivery_checkpoint,
                                   receipt=receipt, phase="BODY_PENDING")
            delivery = _deliver_message(
                trade_date=trade_date, run_id=run_id, message=message,
                report_sha256=message_sha, reports_digest=notification_digest,
                telegram_config=args.telegram_config, state_root=args.state_root,
                verify_network=True,
            )
        status, exit_code = _delivery_terminal(str(delivery.get("status") or ""))
        receipt.update(status=status, delivery=delivery, finished_at=iso_now())
        if delivery.get("status") in {"SENT", "NO_SEND"}:
            receipt.pop("failure_stage", None)
        if delivery.get("status") == "SENT":
            receipt, exit_code = _complete_chart_attachment(
                args=args, receipt=receipt, checkpoint_path=delivery_checkpoint, pending_path=pending_chart,
            )
        if str(delivery.get("failure_stage") or ""):
            receipt["failure_stage"] = str(delivery["failure_stage"])
        delivery_error_context = _safe_delivery_error_context(
            delivery.get("error_context")
        )
        if delivery_error_context is not None:
            receipt["error_context"] = delivery_error_context
        success_pointer = latest_success if receipt["status"] == "SUCCEEDED" and delivery.get("status") == "SENT" and not sample else None
        _persist_receipt(
            receipt=receipt,
            run_receipt=run_receipt,
            last_run=last_run,
            latest_success=success_pointer,
        )
        if success_pointer is not None:
            _chart_pending_pointer(path=pending_chart, receipt_path=delivery_checkpoint,
                                   receipt=receipt, phase="RESOLVED")
        print(json.dumps(receipt, ensure_ascii=False))
        return exit_code


def main(
    argv: list[str] | None = None,
    *,
    launch_id: str | None = None,
    on_receipt_created: Callable[[Path], None] | None = None,
) -> int:
    args = _parser().parse_args(argv)
    setattr(args, "_daily_launch_id", str(launch_id or "").strip())
    setattr(args, "_daily_on_receipt_created", on_receipt_created)
    try:
        return run_once(args)
    except LockHeldError as exc:
        context = getattr(args, "_daily_once_failure_context", None)
        if isinstance(context, Mapping):
            return _finish_failure(
                args=args,
                base_receipt=dict(context["base_receipt"]),
                run_receipt=Path(context["run_receipt"]),
                last_run=Path(context["last_run"]),
                reason="run_lock_held",
                status="LOCKED",
                exit_code=5,
                alert_ready=False,
                details={"error_type": type(exc).__name__},
            )
        print(json.dumps({"status": "LOCKED", "reason": "run_lock_held"}, ensure_ascii=False))
        return 5
    except Exception as exc:
        context = getattr(args, "_daily_once_failure_context", None)
        if isinstance(context, Mapping):
            checkpoint_name = str(context.get("delivery_checkpoint_path") or "")
            if checkpoint_name:
                try:
                    checkpoint = _read_json(Path(checkpoint_name))
                except Exception:
                    checkpoint = {}
                base = dict(context["base_receipt"])
                receipt = {
                    **checkpoint, **base, "status": "DELIVERY_UNCERTAIN",
                    "failure_stage": "telegram_delivery_checkpoint",
                    "error_type": type(exc).__name__,
                    "delivery_checkpoint_path": checkpoint_name, "finished_at": iso_now(),
                }
                if checkpoint.get("run_id") and checkpoint.get("run_id") != base.get("run_id"):
                    receipt["prior_run_id"] = checkpoint["run_id"]
                try:
                    _persist_receipt(
                        receipt=receipt, run_receipt=Path(context["run_receipt"]),
                        last_run=Path(context["last_run"]),
                    )
                except Exception as persist_error:
                    receipt["receipt_persist_error_type"] = type(persist_error).__name__
                print(json.dumps(receipt, ensure_ascii=False))
                return 4
            return _finish_failure(
                args=args,
                base_receipt=dict(context["base_receipt"]),
                run_receipt=Path(context["run_receipt"]),
                last_run=Path(context["last_run"]),
                reason="unexpected_runtime_failure",
                status="FAILED",
                exit_code=1,
                rule_revision=str(context.get("rule_revision") or ""),
                alert_ready=bool(context.get("alert_ready")),
                details={"error_type": type(exc).__name__},
            )
        print(
            json.dumps(
                {"status": "FAILED_PREFLIGHT", "reason": "argument_or_path_initialization_failed", "error_type": type(exc).__name__},
                ensure_ascii=False,
            )
        )
        return 2
