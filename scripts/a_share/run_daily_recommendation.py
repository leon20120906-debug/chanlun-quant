from __future__ import annotations

if __name__ == "__main__":
    raise SystemExit("A股分析与推送已停用。")

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Repo-level A-share daily scanner using current rules and L0 recommendations.

The legacy A-share module remains the data adapter for universe/TDX/cache only.
Structure and BSP analysis are owned by ``a_share_scanner``:

current seg_runner Rust L0 -> official same-level L0-L4 -> official chan_bsp.
"""


import argparse
import hashlib
import html
import json
import os
import sys
import time
import traceback
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping, Sequence


SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from _paths import (  # noqa: E402
    OUTPUT_ROOT,
    REPO_ROOT,
    RUST_CORE_ROOT,
    VER5_RELEASE_ROOT,
    add_project_paths,
)

add_project_paths()

from a_share_scanner import (  # noqa: E402
    run_daily_scan,
    validate_current_second_class_causal_outbox,
    write_daily_reports,
)
from a_share_scanner.historical_ledger import (  # noqa: E402
    LedgerIntegrityError,
    build_historical_ledger_payload,
    historical_rules_fingerprint,
    load_ledger_snapshot,
    validate_ledger_proposal,
)
from a_share_scanner.production_runtime import now_shanghai, sha256_file  # noqa: E402
from a_share_scanner.position_ledger import (  # noqa: E402
    recheck_telegram_sell_holdings,
    telegram_notification_items,
)
from a_share_scanner.run_revision import (  # noqa: E402
    load_run_revision_evidence,
    validate_current_run_revision,
    validate_scan_result_revisions,
    worker_revision_expectation,
)
from chan_recursive_engine.a_share.universe import (  # noqa: E402
    dump_universe_csv,
    fetch_tdx_sh_sz_universe,
    load_universe_csv,
    normalize_cn_symbol,
)
from chan_recursive_engine.notify.telegram import (  # noqa: E402
    TelegramClient,
    load_telegram_config,
)


DEFAULT_CONFIG = RUST_CORE_ROOT / "config" / "a_share_daily_scanner.json"
DEFAULT_UNIVERSE = (
    VER5_RELEASE_ROOT / "config" / "a_share_full_universe.csv"
)
DEFAULT_OUTPUT_DIR = OUTPUT_ROOT / "a_share_daily"
DEFAULT_LOG_DIR = OUTPUT_ROOT / "a_share_daily_logs"
DEFAULT_RUST_BIN = (
    RUST_CORE_ROOT / "target" / "release" / "seg_runner.exe"
)


def _nonempty_ledger_fields(value: Any, path_text: str = "") -> list[str]:
    """Return paths of any injected causal/anchor ledger values."""
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, nested in value.items():
            field_path = f"{path_text}.{key}" if path_text else str(key)
            key_text = str(key).lower()
            if nested not in (None, "", [], {}) and key_text in {
                "ledger",
                "anchor_ledger",
                "first_class_anchor_ledger",
                "realtime_first_class_anchor_ledger",
            }:
                found.append(field_path)
            found.extend(_nonempty_ledger_fields(nested, field_path))
    elif isinstance(value, (list, tuple)):
        for index, nested in enumerate(value):
            found.extend(_nonempty_ledger_fields(nested, f"{path_text}[{index}]"))
    return found


_HISTORICAL_LANES = {
    "historical_morphology",
    "historical",
    "retrospective_bootstrap",
}


def _causal_outbox_verified(payload: Mapping[str, Any]) -> bool:
    try:
        validate_current_second_class_causal_outbox(payload)
    except Exception:
        return False
    return True


def _reject_unverified_current_second_class(payload: Mapping[str, Any]) -> None:
    """Fail closed at the direct daily entry, even if the scanner is bypassed."""
    try:
        validate_current_second_class_causal_outbox(payload)
    except Exception as exc:
        raise RuntimeError(str(exc)) from exc


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="run-a-share-daily-recommendation",
        description=(
            "沪深A股每日正式规则扫描：当前 Rust L0、official L0-L4、"
            "official chan_bsp。"
        ),
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--universe-csv", type=Path, default=DEFAULT_UNIVERSE)
    parser.add_argument("--telegram-config", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument(
        "--trade-date",
        "--end-date",
        dest="trade_date",
        default="",
    )
    parser.add_argument("--max-workers", type=int, default=None)
    parser.add_argument("--top-n", type=int, default=None)
    parser.add_argument("--watch-n", type=int, default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--no-send", action="store_true")
    parser.add_argument(
        "--historical-ledger-bootstrap",
        action="store_true",
        help="explicit retrospective historical-ledger bootstrap; requires --no-send",
    )
    parser.add_argument("--historical-ledger-enabled", action="store_true")
    parser.add_argument("--historical-ledger-path", type=Path, default=None)
    parser.add_argument("--historical-ledger-base-generation", default="")
    parser.add_argument("--historical-ledger-rules-fingerprint", default="")
    parser.add_argument(
        "--no-refresh",
        action="store_true",
        help="严格离线：只读已有缓存；缓存缺失时该股票失败，不访问网络。",
    )
    parser.add_argument("--refresh-universe", action="store_true")
    # Production supervisor annotations.  Legacy callers may omit all of
    # these and retain the existing CLI behavior.
    parser.add_argument("--run-id", default="", help="unique supervisor run identifier")
    parser.add_argument("--runtime-dir", type=Path, default=None, help="per-run runtime directory")
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=None,
        help="optional log directory override; omitted keeps the existing default",
    )
    parser.add_argument("--progress-path", type=Path, default=None, help="atomic JSON progress heartbeat path")
    parser.add_argument("--l0-end-state-generation", type=Path, default=None,
                        help="read-only previous successful L0 end observation generation")
    parser.add_argument("--cache-root", type=Path, default=None, help="override the kline cache root")
    parser.add_argument("--rust-bin", type=Path, default=None, help="override the Rust binary path")
    parser.add_argument(
        "--run-revision-evidence",
        type=Path,
        default=None,
        help="immutable current source/config revision captured by the local daily wrapper",
    )
    parser.add_argument("--base-level", default=None)
    parser.add_argument("--expected-stock-count", type=int, default=None)
    parser.add_argument(
        "--scoped-delivery-validation",
        action="store_true",
        help="explicit production delivery validation over a bounded stock slice",
    )
    parser.add_argument(
        "--production-expected-stock-count",
        type=int,
        default=None,
        help="full production universe count required by scoped delivery validation",
    )
    parser.add_argument("--strict-production-gate", action="store_true")
    parser.add_argument(
        "--test-mode",
        action="store_true",
        help="explicit small-pool maintenance mode; requires --no-send",
    )
    return parser.parse_args(argv)


def _read_config(path: str | Path) -> dict[str, Any]:
    payload = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError(f"config must be a JSON object: {path}")
    return dict(payload)


def _reject_scoped_historical_ledger_config(config: Mapping[str, Any]) -> None:
    ledger = config.get("historical_ledger")
    if not isinstance(ledger, Mapping):
        return
    forbidden: list[str] = []
    enabled = ledger.get("enabled")
    if not isinstance(enabled, bool) or enabled is not False:
        forbidden.append("historical_ledger.enabled")
    for key in ("path", "base_generation", "rules_fingerprint"):
        value = ledger.get(key)
        nonempty = bool(value.strip()) if isinstance(value, str) else value not in (None, [], {})
        if nonempty:
            forbidden.append(f"historical_ledger.{key}")
    if forbidden:
        raise RuntimeError(
            "scoped_delivery_validation rejects historical_ledger config: "
            + ", ".join(forbidden)
        )


def _resolve_path(
    value: Any,
    *,
    base: Path,
    default: Path,
) -> str:
    raw = str(value or "").strip()
    path = Path(raw) if raw else default
    if not path.is_absolute():
        path = base / path
    return str(path.resolve())


def resolve_daily_config(
    *,
    config_path: str | Path,
    output_dir: str | Path | None,
) -> dict[str, Any]:
    resolved: dict[str, Any] = {
        "market": "cn_sh_sz",
        "base_level": "5M",
        "recommendation_level": "L0",
        "lookback_days": 183,
        "data_source": "tdx",
        "cache_root": str(
            VER5_RELEASE_ROOT / "data" / "a_share" / "kline_cache"
        ),
        "output_dir": str(DEFAULT_OUTPUT_DIR),
        "rust_bin": str(DEFAULT_RUST_BIN),
        "rust_timeout_seconds": 300,
        "bsp_expire_minutes": 1_440,
        "max_workers": 8,
        "executor": "process",
        "top_n": 20,
        "watch_n": 80,
        "max_retry": 3,
        "scan_max_attempts": 3,
        "scan_retry_backoff_seconds": 1.0,
        "scan_retry_backoff_max_seconds": 30.0,
        "max_bars": 20_000,
        "min_kline_count": 800,
        "refresh_overlap_days": 5,
        "refresh": True,
        "require_trade_date_match": True,
        "require_session_close": True,
        "session_close_min_time": "15:00:00",
        "bar_time_semantics": "end",
        "min_success_ratio": 0.95,
        "max_failure_count": None,
        "include_sides": ["buy", "sell"],
        "telegram": {
            "enabled": True,
            "config_path": str(
                VER5_RELEASE_ROOT / "config" / "telegram.local.json"
            ),
            "send_html": False,
            "send_csv": False,
            "max_items_per_bucket": 20,
        },
        "historical_ledger": {
            "enabled": False,
            "path": "",
            "base_generation": "",
            "rules_fingerprint": "",
        },
    }
    resolved.update(_read_config(config_path))
    resolved["base_level"] = str(
        resolved.get("base_level") or "5M"
    ).upper()
    # Data cache and Telegram credentials intentionally stay on the existing
    # delivery-data roots; the strategy and binary are resolved from the V8 flat layout.
    resolved["cache_root"] = _resolve_path(
        resolved.get("cache_root"),
        base=VER5_RELEASE_ROOT,
        default=VER5_RELEASE_ROOT / "data" / "a_share" / "kline_cache",
    )
    chosen_output = (
        output_dir if output_dir is not None else resolved.get("output_dir")
    )
    resolved["output_dir"] = _resolve_path(
        chosen_output,
        base=REPO_ROOT,
        default=DEFAULT_OUTPUT_DIR,
    )
    resolved["rust_bin"] = _resolve_path(
        resolved.get("rust_bin"),
        base=RUST_CORE_ROOT,
        default=DEFAULT_RUST_BIN,
    )
    telegram = dict(resolved.get("telegram") or {})
    telegram.setdefault("enabled", True)
    telegram.setdefault("send_html", False)
    telegram.setdefault("send_csv", False)
    telegram.setdefault("max_items_per_bucket", 20)
    telegram["config_path"] = _resolve_path(
        telegram.get("config_path"),
        base=VER5_RELEASE_ROOT,
        default=VER5_RELEASE_ROOT / "config" / "telegram.local.json",
    )
    resolved["telegram"] = telegram
    ledger = dict(resolved.get("historical_ledger") or {})
    ledger.setdefault("enabled", False)
    ledger.setdefault("path", "")
    ledger.setdefault("base_generation", "")
    ledger.setdefault("rules_fingerprint", "")
    if ledger.get("path"):
        ledger["path"] = _resolve_path(
            ledger.get("path"),
            base=REPO_ROOT,
            default=REPO_ROOT / "var" / "a_share" / "state" / "historical_ledger.sqlite",
        )
    resolved["historical_ledger"] = ledger
    return resolved


def _load_or_refresh_universe(path: Path, *, refresh: bool):
    if path.exists() and not refresh:
        return load_universe_csv(path)
    rows = fetch_tdx_sh_sz_universe()
    dump_universe_csv(rows, path)
    return rows


def _slice_stocks(
    stocks: Sequence[Any],
    *,
    offset: int,
    limit: int | None,
) -> list[Any]:
    start = max(0, int(offset or 0))
    sliced = list(stocks)[start:]
    if limit is not None:
        sliced = sliced[: max(0, int(limit))]
    return sliced


def _stock_symbol(stock: Any) -> str:
    if isinstance(stock, Mapping):
        raw = stock.get("symbol") or stock.get("code")
    else:
        raw = getattr(stock, "symbol", "")
    return normalize_cn_symbol(raw)


def _scoped_symbols_sha256(symbols: Sequence[str]) -> str:
    payload = json.dumps(
        list(symbols),
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def bind_scoped_validation_scope(
    validation_scope: Mapping[str, Any],
    stocks: Sequence[Any],
    *,
    production_expected_stock_count: int,
) -> dict[str, Any]:
    """Bind a scoped run to the complete ordered universe and its slice."""
    scope = dict(validation_scope)
    expected = int(production_expected_stock_count)
    symbols = [_stock_symbol(stock) for stock in stocks]
    unique_count = len(set(symbols))
    if (
        len(symbols) != expected
        or unique_count != expected
        or any(not symbol for symbol in symbols)
    ):
        raise RuntimeError(
            "scoped full universe count/unique mismatch: "
            f"count={len(symbols)} unique={unique_count} expected={expected}"
        )
    offset = int(scope.get("offset", 0))
    limit = int(scope.get("limit", 0))
    if offset < 0 or limit <= 0 or offset + limit > expected:
        raise RuntimeError("scoped validation slice is outside full universe bounds")
    slice_symbols = symbols[offset : offset + limit]
    if len(slice_symbols) != limit:
        raise RuntimeError("scoped validation slice is incomplete")
    scope["symbols_sha256"] = _scoped_symbols_sha256(slice_symbols)
    return scope


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


_COVERAGE_GATE_FAILURE_FIELDS = (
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


def _coverage_gate_failure_context(
    scan_result: Mapping[str, Any],
    *,
    trade_date: str,
    run_id: str,
    run_revision_evidence: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """Return only the small, terminal coverage evidence safe for child logs."""

    gate_raw = scan_result.get("coverage_gate")
    if not isinstance(gate_raw, Mapping) or gate_raw.get("passed") is not False:
        return None
    gate = {
        key: gate_raw.get(key)
        for key in _COVERAGE_GATE_FAILURE_FIELDS
        if key in gate_raw
    }
    failure_classes = gate_raw.get("failure_classes")
    if not isinstance(failure_classes, Mapping):
        failure_classes = scan_result.get("failure_class_counts")
    failure_classes = dict(failure_classes or {})
    revision = scan_result.get("run_revision")
    revision_map = dict(revision) if isinstance(revision, Mapping) else {}
    evidence = dict(run_revision_evidence or {})
    counts = {
        "success_count": _as_int(scan_result.get("success_count")),
        "failure_count": _as_int(scan_result.get("failure_count")),
        "deterministic_failure_count": _as_int(
            gate_raw.get(
                "deterministic_failure_count",
                failure_classes.get("deterministic"),
            )
        ),
        "transient_failure_count": _as_int(
            gate_raw.get("transient_failure_count", failure_classes.get("transient"))
        ),
        "unknown_failure_count": _as_int(
            gate_raw.get("unknown_failure_count", failure_classes.get("unknown"))
        ),
        "retry_exhausted_count": _as_int(
            gate_raw.get(
                "retry_exhausted_count",
                scan_result.get("retry_exhausted_count"),
            )
        ),
    }
    return {
        "failure_stage": "coverage_gate",
        "run_identity": {
            "trade_date": str(trade_date),
            "run_id": str(run_id),
            "run_revision_id": str(
                revision_map.get("run_revision_id")
                or evidence.get("run_revision_id")
                or ""
            ),
            "rule_version": str(
                revision_map.get("rule_version")
                or evidence.get("rule_version")
                or ""
            ),
        },
        "metrics": {
            "stock_count": _as_int(scan_result.get("stock_count")),
            "success_ratio": scan_result.get("success_ratio"),
        },
        "counts": counts,
        "coverage_gate": gate,
    }


def _coverage_gate_runtime_reason(
    context: Mapping[str, Any], *, diagnostics: Path
) -> str:
    gate = dict(context.get("coverage_gate") or {})
    metrics = dict(context.get("metrics") or {})
    counts = dict(context.get("counts") or {})
    return (
        "scan coverage gate failed: "
        f"reason={gate.get('reason')} "
        f"success_ratio={metrics.get('success_ratio')} "
        f"min_success_ratio={gate.get('min_success_ratio')} "
        f"deterministic_failure_count={counts.get('deterministic_failure_count')} "
        f"deterministic_failure_ratio={gate.get('deterministic_failure_ratio')} "
        f"max_deterministic_failure_ratio={gate.get('max_deterministic_failure_ratio')} "
        f"transient_failure_count={counts.get('transient_failure_count')} "
        f"unknown_failure_count={counts.get('unknown_failure_count')} "
        f"diagnostics={diagnostics}"
    )


def _candidate_bucket(candidate: Mapping[str, Any]) -> str:
    value = str(candidate.get("candidate_bucket") or "").strip().lower()
    if value in {"confirmed", "watch"}:
        return value
    legacy = str(candidate.get("signal_bucket") or "").strip().lower()
    return "confirmed" if legacy == "enter" else "watch"


def _candidate_side(candidate: Mapping[str, Any]) -> str:
    side = str(candidate.get("side") or "").strip().lower()
    return side if side in {"buy", "sell"} else "buy"


def _candidate_label(candidate: Mapping[str, Any]) -> str:
    return str(
        candidate.get("bsp_label")
        or candidate.get("buy_label")
        or candidate.get("bsp_code")
        or candidate.get("buy_type")
        or ""
    )


def _historical_candidate_from_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Project an immutable ledger row into the report candidate contract."""

    raw = row.get("raw") if isinstance(row.get("raw"), Mapping) else {}
    raw_map = dict(raw)
    code = str(row.get("bsp_code") or raw_map.get("bsp_code") or "").upper()
    side = str(row.get("side") or raw_map.get("side") or "").lower()
    return {
        "rank": 0,
        "symbol": str(row.get("symbol") or raw_map.get("symbol") or ""),
        "name": str(row.get("name") or raw_map.get("name") or ""),
        "side": side,
        "side_label": "买" if side == "buy" else "卖",
        "bsp_code": code,
        "bsp_label": {"1B": "一买", "2B": "二买", "3B": "三买", "1S": "一卖", "2S": "二卖", "3S": "三卖"}.get(code, code),
        "bsp_family": str(row.get("bsp_family") or raw_map.get("bsp_family") or ""),
        "target_level": str(row.get("target_level") or raw_map.get("target_level") or "L1"),
        "candidate_bucket": "confirmed",
        "candidate_bucket_label": "历史形态确认",
        "analysis_lane": str(row.get("analysis_lane") or "historical_morphology"),
        "analysis_state": "MORPHOLOGY_CONFIRMED",
        "readiness_status": "HISTORICAL_ANALYSIS_ONLY",
        "trigger_status": "NOT_APPLICABLE",
        "actionability_status": "HISTORICAL_ANALYSIS_ONLY",
        "event_time": str(row.get("event_time") or raw_map.get("event_time") or ""),
        "event_price": row.get("event_price") or raw_map.get("event_price") or "",
        "formal_bsp": True,
        "is_prospective": False,
        "event_id": str(row.get("event_id") or raw_map.get("event_id") or ""),
        "event_revision": str(row.get("event_revision") or ""),
        "first_observed_trade_date": str(row.get("first_trade_date") or ""),
        "first_observed_at": str(row.get("first_observed_at") or ""),
        "first_observed_market_data_time": str(
            row.get("first_observed_market_data_time")
            or raw_map.get("market_data_time")
            or ""
        ),
        "observation_mode": str(row.get("observation_mode") or "production"),
        "historical_claim_revision": str(row.get("historical_claim_revision") or ""),
        "claim_fingerprint": str(row.get("claim_fingerprint") or ""),
        "historical_rules_fingerprint": str(row.get("rules_fingerprint") or ""),
        "official_engine": str(raw_map.get("official_engine") or "sidepath_same_level"),
        "bsp_rules_revision": str(
            dict(raw_map.get("revisions") or {}).get("bsp_rules_revision")
            or ""
        ),
        "readiness": {},
        "trigger": {"status": "NOT_APPLICABLE"},
        "invalidation": {},
        "event_reference": {
            "event_id": str(row.get("event_id") or ""),
            "event_revision": str(row.get("event_revision") or ""),
        },
    }


def _merge_historical_candidates(
    result: Mapping[str, Any],
    *,
    ledger_rows: Sequence[Mapping[str, Any]],
    proposal: Mapping[str, Any] | None,
    trade_date: str | None = None,
) -> list[dict[str, Any]]:
    if str(result.get("recommendation_level") or "").upper() == "L0":
        return [dict(row) for row in result.get("candidates") or [] if row.get("target_level") == "L0"]
    """Merge immutable baseline + current proposal without rewriting history."""

    effective_trade_date = str(
        trade_date
        or result.get("trade_date")
        or result.get("requested_trade_date")
        or ""
    ).strip()
    historical_rows = [
        row
        for row in ledger_rows
        if str(row.get("analysis_lane") or "").lower()
        in {"historical_morphology", "historical", "retrospective_bootstrap"}
    ]
    all_existing = {
        (str(row.get("symbol") or "").upper(), str(row.get("event_id") or ""))
        for row in historical_rows
    }
    rows: list[dict[str, Any]] = [
        _historical_candidate_from_row(row)
        for row in historical_rows
        if (
            not effective_trade_date
            or str(row.get("first_trade_date") or "") == effective_trade_date
        )
    ]
    existing = {
        (str(item.get("symbol") or "").upper(), str(item.get("event_id") or ""))
        for item in rows
    }
    for item in (proposal or {}).get("events") or []:
        if not isinstance(item, Mapping):
            continue
        raw = item.get("raw")
        if not isinstance(raw, Mapping):
            continue
        key = (
            str(item.get("symbol") or raw.get("symbol") or "").upper(),
            str(item.get("event_id") or raw.get("event_id") or ""),
        )
        if key in all_existing and key not in existing:
            # The identity was first observed on an earlier trade date.  A
            # later raw revision is an append-only observation, not a new
            # current-day historical candidate.
            continue
        if key not in existing:
            rows.append(
                _historical_candidate_from_row(
                    {
                        **dict(item),
                        "raw": dict(raw),
                        "analysis_lane": "historical_morphology",
                        "first_trade_date": raw.get("market_data_date") or raw.get("trade_date"),
                        "first_observed_at": raw.get("first_observed_at") or "",
                        "observation_mode": item.get("observation_mode") or "production",
                    }
                )
            )
            existing.add(key)
    current = [dict(item) for item in (result.get("candidates") or []) if isinstance(item, Mapping)]
    # Historical rows are a separate lane; a current event with the same stable
    # identity is rejected rather than silently replacing the frozen claim.
    current_ids = {
        (str(item.get("symbol") or "").upper(), str(item.get("event_id") or ""))
        for item in current
    }
    # Compare current candidates with every canonical historical identity, not
    # only rows whose first observation is today's date.  An old historical
    # identity must never re-enter the current lane on a later scan.
    overlap = current_ids & all_existing
    if overlap:
        raise LedgerIntegrityError(f"historical/current candidate identity overlap: {sorted(overlap)}")
    merged = rows + current
    lane_order = {"historical_morphology": 0, "historical": 0, "retrospective_bootstrap": 0, "current_growth": 1, "current": 1}
    merged.sort(
        key=lambda item: (
            lane_order.get(str(item.get("analysis_lane") or ""), 9),
            str(item.get("side") or ""),
            str(item.get("symbol") or ""),
            str(item.get("event_id") or ""),
        )
    )
    for index, item in enumerate(merged, 1):
        item["rank"] = index
    return merged


def _format_candidate_line(
    idx: int,
    candidate: Mapping[str, Any],
) -> str:
    symbol = html.escape(str(candidate.get("symbol") or ""))
    name = html.escape(str(candidate.get("name") or ""))
    label = html.escape(_candidate_label(candidate))
    state = html.escape(
        str(
            candidate.get("candidate_bucket_label")
            or (
                "结构确认"
                if _candidate_bucket(candidate) == "confirmed"
                else "尾部观察"
            )
        )
    )
    event_time = html.escape(
        str(candidate.get("event_time") or candidate.get("anchor_time") or "")
    )
    event_price = html.escape(
        str(candidate.get("event_price") or candidate.get("anchor_price") or "")
    )
    analysis_lane = html.escape(str(candidate.get("analysis_lane") or ""))
    invalidation = candidate.get("invalidation")
    invalidation_map = (
        dict(invalidation) if isinstance(invalidation, Mapping) else {}
    )
    invalid_price = html.escape(
        str(
            invalidation_map.get("price")
            or candidate.get("invalid_price")
            or ""
        )
    )
    return (
        f"{idx}. <b>{name}</b> {symbol}｜{label}｜{state}"
        f"[analysis_lane={analysis_lane}]"
        f"[first_observed_trade_date={html.escape(str(candidate.get('first_observed_trade_date') or ''))}]"
        f"[historical_claim_revision={html.escape(str(candidate.get('historical_claim_revision') or ''))}]"
        f"｜时间：{event_time}｜事件价：{event_price}｜失效价：{invalid_price}"
        f"｜层级：{html.escape(str(candidate.get('target_level') or ''))}"
        f"｜结构确认：{html.escape(str(candidate.get('confirmation_time') or '未记录'))}"
    )


def _telegram_candidate_groups(
    candidates: Sequence[Mapping[str, Any]],
) -> dict[str, list[Mapping[str, Any]]]:
    groups: dict[str, list[Mapping[str, Any]]] = {
        key: []
        for key in (
            "historical_confirmed_buy",
            "historical_confirmed_sell",
            "current_confirmed_buy",
            "current_confirmed_sell",
            "current_watch_buy",
            "current_watch_sell",
        )
    }
    for item in telegram_notification_items(candidates):
        lane = str(item.get("analysis_lane") or "").strip().lower()
        side = _candidate_side(item)
        if lane in _HISTORICAL_LANES:
            key = f"historical_confirmed_{side}"
        elif lane in {"current", "current_growth", "current_realtime", "current_prewatch", "causal", "online"}:
            key = f"current_{_candidate_bucket(item)}_{side}"
        else:
            raise LedgerIntegrityError(
                f"candidate has no publishable report zone: {lane or '<empty>'}"
            )
        groups[key].append(item)
    return groups


def build_telegram_message(
    *,
    trade_date: str,
    summary: Mapping[str, Any],
    candidates: Sequence[Mapping[str, Any]],
    max_enter_items: int = 20,
    max_watch_items: int = 30,
    max_items_per_bucket: int | None = None,
) -> str:
    limit_confirmed = max(
        0,
        int(
            max_items_per_bucket
            if max_items_per_bucket is not None
            else max_enter_items
        ),
    )
    limit_watch = max(
        0,
        int(
            max_items_per_bucket
            if max_items_per_bucket is not None
            else max_watch_items
        ),
    )
    groups = _telegram_candidate_groups(candidates)
    summary_data = dict(summary.get("summary") or summary)
    has_sells = any(items for zone, items in groups.items() if zone.endswith("_sell"))
    title = "沪深A股正式规则买卖点扫描" if has_sells else "沪深A股正式规则买点扫描"
    second_class = "二买/二卖" if has_sells else "二买"
    lines = [
        f"<b>{title} {html.escape(trade_date)}</b>",
        "口径：收盘后5M｜股票池：沪深（不含北交所）｜规则：official sidepath L0-L4 + chan_bsp",
        (
            f"成功：{_as_int(summary_data.get('success_count'))}"
            f"｜失败：{_as_int(summary_data.get('failure_count'))}"
            f"｜候选：{sum(map(len, groups.values()))}"
        ),
        f"口径：历史{second_class}按形态确认，不要求区间套；当下{second_class}仍须实时一类锚点和区间套确认。",
    ]
    section_meta = (
        ("historical_confirmed_buy", "historical_confirmed_buy | historical confirmed buy", limit_confirmed),
        ("historical_confirmed_sell", "historical_confirmed_sell | historical confirmed sell", limit_confirmed),
        ("current_confirmed_buy", "current_confirmed_buy | current confirmed buy", limit_confirmed),
        ("current_confirmed_sell", "current_confirmed_sell | current confirmed sell", limit_confirmed),
        ("current_watch_buy", "current_watch_buy | current watch buy", limit_watch),
        ("current_watch_sell", "current_watch_sell | current watch sell", limit_watch),
    )
    for zone, title, limit in section_meta:
        items = groups[zone]
        if zone.endswith("_sell") and not items:
            continue
        lines.extend(["", f"<b>[{title}]: {len(items)}</b>"])
        if items:
            lines.extend(
                _format_candidate_line(idx, item)
                for idx, item in enumerate(items[:limit], start=1)
            )
        else:
            lines.append("none")
    return "\n".join(lines)


def build_failure_message(
    *,
    trade_date: str,
    error_path: Path,
    reason: str,
) -> str:
    return "\n".join(
        [
            f"<b>沪深A股正式规则买卖点扫描失败 {html.escape(trade_date)}</b>",
            "未把空候选伪装成成功结果。",
            f"原因：{html.escape(str(reason)[:500])}",
            f"错误文件：{html.escape(str(error_path))}",
        ]
    )


def _write_json(path: Path, payload: Mapping[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(dict(payload), ensure_ascii=False, indent=2))
        handle.flush()
        os.fsync(handle.fileno())
    replace_error: OSError | None = None
    for attempt in range(20):
        try:
            os.replace(temp, path)
            replace_error = None
            break
        except PermissionError as exc:
            replace_error = exc
            # Windows can transiently hold the destination while another
            # writer atomically swaps it; retry without exposing a partial
            # progress file to the supervisor.
            time.sleep(0.005 * (attempt + 1))
    if replace_error is not None:
        temp.unlink(missing_ok=True)
        raise replace_error
    return path


def _send_telegram(
    config: Mapping[str, Any],
    *,
    telegram_config: Path | None,
    message: str,
) -> None:
    tg_conf = dict(config.get("telegram") or {})
    tg_path = telegram_config or Path(
        str(tg_conf.get("config_path") or "")
    )
    creds = load_telegram_config(tg_path)
    TelegramClient(
        bot_token=creds["bot_token"],
        chat_id=creds["chat_id"],
    ).send_message(message)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    started_at = now_shanghai()
    raw_trade_date = str(args.trade_date or started_at.strftime("%Y-%m-%d")).strip()
    try:
        trade_date = date.fromisoformat(raw_trade_date).isoformat()
    except ValueError as exc:
        # Do not create a date-derived runtime path for an ambiguous date.
        print(json.dumps({"ok": False, "reason": "invalid trade date", "trade_date": raw_trade_date}, ensure_ascii=False))
        return 2
    production_mode = bool(str(args.run_id or "").strip() or args.runtime_dir is not None)
    failure_run_id = str(
        args.run_id or os.environ.get("A_SHARE_SUPERVISOR_RUN_ID") or ""
    ).strip()
    runtime_dir = (Path(args.runtime_dir) if args.runtime_dir is not None else None)
    scoped_validation = bool(args.scoped_delivery_validation)
    validation_scope: dict[str, Any] | None = None
    if args.test_mode and not args.no_send:
        print(json.dumps({"ok": False, "reason": "test_mode_requires_no_send"}, ensure_ascii=False))
        return 2
    if args.historical_ledger_bootstrap and not args.no_send:
        print(json.dumps({"ok": False, "reason": "historical_ledger_bootstrap_requires_no_send"}, ensure_ascii=False))
        return 2
    if args.test_mode and args.expected_stock_count in (None, 5018):
        print(json.dumps({"ok": False, "reason": "test_mode_requires_explicit_small_expected_stock_count"}, ensure_ascii=False))
        return 2
    if scoped_validation:
        expected = args.expected_stock_count
        limit = args.limit
        production_expected = args.production_expected_stock_count
        if not production_mode:
            print(json.dumps({"ok": False, "reason": "scoped_delivery_validation_requires_production_mode"}, ensure_ascii=False))
            return 2
        if not args.no_send:
            print(json.dumps({"ok": False, "reason": "scoped_delivery_validation_requires_no_send"}, ensure_ascii=False))
            return 2
        if args.test_mode or args.historical_ledger_bootstrap:
            print(json.dumps({"ok": False, "reason": "scoped_delivery_validation_disallows_test_or_bootstrap"}, ensure_ascii=False))
            return 2
        if production_expected != 5018:
            print(json.dumps({"ok": False, "reason": "scoped_production_expected_stock_count_fixed_at_5018"}, ensure_ascii=False))
            return 2
        if args.historical_ledger_enabled or args.historical_ledger_path is not None:
            print(json.dumps({"ok": False, "reason": "scoped_delivery_validation_disallows_historical_ledger"}, ensure_ascii=False))
            return 2
        if limit is None or int(limit) <= 0:
            print(json.dumps({"ok": False, "reason": "scoped_delivery_validation_requires_positive_limit"}, ensure_ascii=False))
            return 2
        if expected is None or int(expected) in (0, 5018) or int(expected) != int(limit):
            print(json.dumps({"ok": False, "reason": "scoped_expected_stock_count_must_equal_limit"}, ensure_ascii=False))
            return 2
        if int(args.offset) < 0 or int(args.offset) + int(limit) > int(production_expected):
            print(json.dumps({"ok": False, "reason": "scoped_stock_slice_out_of_production_bounds"}, ensure_ascii=False))
            return 2
        validation_scope = {
            "mode": "scoped_delivery_validation",
            "offset": int(args.offset),
            "limit": int(limit),
            "scan_expected_stock_count": int(expected),
            "production_expected_stock_count": int(production_expected),
        }
    elif production_mode and args.expected_stock_count not in (None, 5018):
        print(json.dumps({"ok": False, "reason": "production_expected_stock_count_fixed_at_5018"}, ensure_ascii=False))
        return 2
    if production_mode:
        runtime_dir = (runtime_dir or (OUTPUT_ROOT / "var" / "a_share" / "runtime" / trade_date / str(args.run_id))).resolve()
        runtime_dir.mkdir(parents=True, exist_ok=True)
        log_dir = runtime_dir
    else:
        log_dir = (
            args.log_dir.resolve()
            if args.log_dir is not None
            else DEFAULT_LOG_DIR / trade_date
        )
    log_dir.mkdir(parents=True, exist_ok=True)
    progress_path = (Path(args.progress_path) if args.progress_path is not None else (log_dir / "progress.json" if production_mode else None))
    # Never delete a same-day latest artifact.  A new production run has its
    # own directory; legacy mode only overwrites the current pointer.
    scan_result: Mapping[str, Any] | None = None
    run_revision_evidence: dict[str, Any] | None = None
    try:
        config = resolve_daily_config(
            config_path=args.config,
            output_dir=args.output_dir,
        )
        if args.run_revision_evidence is not None:
            run_revision_evidence = load_run_revision_evidence(
                args.run_revision_evidence
            )
            validate_current_run_revision(
                run_revision_evidence,
                config_path=args.config,
            )
            config["run_revision_expectation"] = worker_revision_expectation(
                run_revision_evidence
            )
        if args.cache_root is not None:
            config["cache_root"] = str(args.cache_root.resolve())
        if args.rust_bin is not None:
            config["rust_bin"] = str(args.rust_bin.resolve())
        if args.base_level:
            config["base_level"] = str(args.base_level).upper()
        if args.expected_stock_count is not None:
            config["expected_stock_count"] = int(args.expected_stock_count)
        if args.strict_production_gate:
            config["strict_production_gate"] = True
        if validation_scope is not None:
            config["validation_scope"] = dict(validation_scope)
        if production_mode:
            config["output_dir"] = str(
                (args.output_dir if args.output_dir is not None else runtime_dir / "reports").resolve()
            )
        config["end_date"] = trade_date
        config["run_id"] = str(args.run_id or "")
        config["runtime_dir"] = str(runtime_dir) if runtime_dir is not None else ""
        if args.l0_end_state_generation is not None:
            config["l0_end_state_generation"] = str(args.l0_end_state_generation.resolve())
        if args.historical_ledger_bootstrap:
            config["historical_ledger_bootstrap"] = True
        if (
            args.historical_ledger_enabled
            or args.historical_ledger_path is not None
            or str(args.historical_ledger_base_generation or "").strip()
            or str(args.historical_ledger_rules_fingerprint or "").strip()
        ):
            ledger_override = dict(config.get("historical_ledger") or {})
            ledger_override["enabled"] = bool(args.historical_ledger_enabled)
            if args.historical_ledger_path is not None:
                ledger_override["path"] = str(args.historical_ledger_path.resolve())
            if args.historical_ledger_base_generation:
                ledger_override["base_generation"] = str(args.historical_ledger_base_generation)
            if args.historical_ledger_rules_fingerprint:
                ledger_override["rules_fingerprint"] = str(args.historical_ledger_rules_fingerprint)
            config["historical_ledger"] = ledger_override
        if scoped_validation:
            _reject_scoped_historical_ledger_config(config)
        # The daily entry point is a historical snapshot path.  An injected
        # first-class/causal anchor ledger would turn that snapshot into an
        # unverified current 2B/2S claim, so reject it in every mode rather
        # than only when the optional strict flag is present.
        forbidden_ledgers = _nonempty_ledger_fields(config)
        if forbidden_ledgers:
            raise RuntimeError(
                "daily entry rejects anchor ledgers: "
                + ", ".join(forbidden_ledgers)
            )
        if args.max_workers is not None:
            config["max_workers"] = int(args.max_workers)
        if args.top_n is not None:
            config["top_n"] = int(args.top_n)
        if args.watch_n is not None:
            config["watch_n"] = int(args.watch_n)
        if args.no_refresh:
            config["refresh"] = False

        rust_bin = Path(str(config.get("rust_bin") or ""))
        if not rust_bin.is_file():
            raise FileNotFoundError(
                f"current workspace seg_runner.exe not found: {rust_bin}"
            )

        stocks = _load_or_refresh_universe(
            args.universe_csv,
            refresh=bool(args.refresh_universe),
        )
        if validation_scope is not None:
            validation_scope = bind_scoped_validation_scope(
                validation_scope,
                stocks,
                production_expected_stock_count=int(production_expected),
            )
            config["validation_scope"] = dict(validation_scope)
        stocks = _slice_stocks(
            stocks,
            offset=args.offset,
            limit=args.limit,
        )
        if not stocks:
            raise RuntimeError("selected stock universe is empty")

        def _progress(payload: Mapping[str, Any]) -> None:
            if progress_path is None:
                return
            _write_json(
                progress_path,
                {
                    "schema_version": "a_share_scan_progress_v1",
                    "run_id": str(args.run_id or ""),
                    "trade_date": trade_date,
                    "heartbeat_at": now_shanghai().isoformat(timespec="seconds"),
                    **dict(payload),
                },
            )

        if progress_path is not None:
            _progress({"event": "scan_started", "stock_count": len(stocks)})
        result = run_daily_scan(
            stocks=stocks,
            config=config,
            progress_callback=_progress if progress_path is not None else None,
        )
        scan_result = result
        if run_revision_evidence is not None:
            worker_revision_validation = validate_scan_result_revisions(
                result,
                run_revision_evidence,
            )
            validate_current_run_revision(
                run_revision_evidence,
                config_path=args.config,
            )
            result = dict(result)
            result["run_revision"] = {
                **run_revision_evidence,
                "worker_validation": worker_revision_validation,
            }
            scan_result = result
        _reject_unverified_current_second_class(result)
        run_summary = {
            key: value
            for key, value in result.items()
            if key not in {"candidates", "results"}
        }
        if validation_scope is not None:
            run_summary["validation_scope"] = dict(validation_scope)
        if result.get("publishable") is not True:
            blocked_path = _write_json(
                log_dir / "blocked_scan_diagnostics.json",
                {
                    "schema_version": "a_share_daily_blocked_scan_v1",
                    "trade_date": trade_date,
                    "summary": run_summary,
                    "results": list(result.get("results") or []),
                },
            )
            gate_context = _coverage_gate_failure_context(
                result,
                trade_date=trade_date,
                run_id=failure_run_id,
                run_revision_evidence=run_revision_evidence,
            )
            if gate_context is None:
                raise RuntimeError("scan publishability failed without coverage gate evidence")
            raise RuntimeError(
                _coverage_gate_runtime_reason(
                    gate_context,
                    diagnostics=blocked_path,
                )
            )

        ledger_payload: dict[str, Any] | None = None
        ledger_rows: list[dict[str, Any]] = []
        ledger_config = dict(config.get("historical_ledger") or {})
        if bool(ledger_config.get("enabled")):
            base_generation = str(ledger_config.get("base_generation") or "").strip()
            rules_fingerprint = str(ledger_config.get("rules_fingerprint") or "").strip()
            if not base_generation or not rules_fingerprint:
                raise LedgerIntegrityError(
                    "historical_ledger requires explicit base_generation and rules_fingerprint"
                )
            if production_mode:
                actual_rules_fingerprint = historical_rules_fingerprint()
                if rules_fingerprint != actual_rules_fingerprint:
                    raise LedgerIntegrityError(
                        "historical_ledger.rules_fingerprint does not match the official code fingerprint"
                    )
            ledger_payload = build_historical_ledger_payload(
                result,
                trade_date=trade_date,
                run_id=str(args.run_id or ""),
                base_generation=base_generation,
                rules_fingerprint=rules_fingerprint,
                mode=("retrospective_bootstrap" if args.historical_ledger_bootstrap else "production"),
                bootstrap=bool(args.historical_ledger_bootstrap),
            )
            proposal_root = runtime_dir if production_mode and runtime_dir is not None else log_dir
            ledger_payload_path = _write_json(
                proposal_root / "historical_ledger_proposal.json",
                ledger_payload,
            )
            validate_ledger_proposal(
                ledger_payload,
                base_generation=base_generation,
                rules_fingerprint=rules_fingerprint,
                mode=(
                    "retrospective_bootstrap"
                    if args.historical_ledger_bootstrap
                    else "production"
                ),
            )
            ledger_path = Path(
                str(
                    ledger_config.get("path")
                    or REPO_ROOT / "var" / "a_share" / "state" / "historical_ledger.sqlite"
                )
            ).resolve()
            if ledger_path.exists():
                # The child only reads committed rows.  It never mutates the
                # durable store; supervisor commits after terminal success.
                ledger_rows = load_ledger_snapshot(
                    ledger_path,
                    rules_fingerprint=rules_fingerprint,
                )

        report_scan = dict(result)
        if validation_scope is not None:
            report_scan["validation_scope"] = dict(validation_scope)
        if ledger_payload is not None:
            report_scan["candidates"] = _merge_historical_candidates(
                result,
                ledger_rows=ledger_rows,
                proposal=ledger_payload,
                trade_date=trade_date,
            )
            report_scan["candidate_count"] = len(report_scan["candidates"])
            report_scan["selected_count"] = len(report_scan["candidates"])
            report_scan["analysis_lane_counts"] = {
                **dict(result.get("analysis_lane_counts") or {}),
                "historical_morphology": sum(
                    1
                    for item in report_scan["candidates"]
                    if str(item.get("analysis_lane") or "")
                    in {"historical_morphology", "historical", "retrospective_bootstrap"}
                ),
                "current_growth": sum(
                    1
                    for item in report_scan["candidates"]
                    if str(item.get("analysis_lane") or "")
                    in {"current_growth", "current"}
                ),
            }
            report_scan["historical_ledger"] = {
                "schema_version": ledger_payload.get("schema_version"),
                "mode": ledger_payload.get("mode"),
                "base_generation": ledger_payload.get("base_generation"),
                "rules_fingerprint": ledger_payload.get("rules_fingerprint"),
                "event_count": ledger_payload.get("event_count"),
                "current_growth_isolated": ledger_payload.get("current_growth_isolated"),
                "proposal_digest": ledger_payload.get("proposal_digest"),
                "digest_schema_version": ledger_payload.get("digest_schema_version"),
                "coverage_digest": ledger_payload.get("coverage_digest"),
                "causal_observer_capability": ledger_payload.get("causal_observer_capability"),
            }
        _reject_unverified_current_second_class(report_scan)
        files = write_daily_reports(
            scan=report_scan,
            output_dir=config["output_dir"],
            trade_date=trade_date,
            meta={
                "config_path": str(Path(args.config).resolve()),
                "universe_path": str(args.universe_csv.resolve()),
                "universe_sha256": sha256_file(args.universe_csv),
                "universe_stock_count": len(stocks),
                "universe_refreshed_this_run": bool(args.refresh_universe),
                "base_level": str(config.get("base_level") or "5M"),
                "rust_bin": str(rust_bin.resolve()),
                "analysis_source": (
                    "current_rust_l0_official_same_level_official_chan_bsp"
                ),
                "no_auto_trading": True,
                **(
                    {"validation_scope": dict(validation_scope)}
                    if validation_scope is not None
                    else {}
                ),
            },
        )
        tg_conf = dict(config.get("telegram") or {})
        send_enabled = not production_mode and not args.no_send and bool(tg_conf.get("enabled", True))
        notification_candidates = list(report_scan["candidates"])
        if send_enabled:
            notification_candidates = recheck_telegram_sell_holdings(
                notification_candidates, config.get("position_ledger_path"),
            )
        message = build_telegram_message(
            trade_date=trade_date,
            summary=report_scan,
            candidates=notification_candidates,
            max_items_per_bucket=_as_int(
                tg_conf.get("max_items_per_bucket"),
                20,
            ),
        )
        manifest_files = (
            {
                key: {
                    "path": str(path),
                    "sha256": sha256_file(path),
                }
                for key, path in files.items()
            }
            if production_mode
            else files
        )
        manifest_config = {
            "base_level": config.get("base_level"),
            "cache_root": config.get("cache_root"),
            "output_dir": config.get("output_dir"),
            "rust_bin": config.get("rust_bin"),
            "max_workers": config.get("max_workers"),
            "top_n": config.get("top_n"),
            "watch_n": config.get("watch_n"),
            "refresh": config.get("refresh"),
            "refresh_overlap_days": config.get(
                "refresh_overlap_days"
            ),
            "require_trade_date_match": config.get(
                "require_trade_date_match"
            ),
            "require_session_close": config.get(
                "require_session_close"
            ),
            "session_close_min_time": config.get(
                "session_close_min_time"
            ),
            "bar_time_semantics": config.get(
                "bar_time_semantics"
            ),
            "min_success_ratio": config.get(
                "min_success_ratio"
            ),
            "max_failure_count": config.get(
                "max_failure_count"
            ),
            "expected_stock_count": config.get("expected_stock_count"),
            "strict_production_gate": config.get("strict_production_gate"),
            "max_deterministic_failure_ratio": config.get("max_deterministic_failure_ratio"),
            "max_transient_failure_ratio": config.get("max_transient_failure_ratio"),
            # Persist the final message-shaping setting so the supervisor
            # can rebuild the exact semantic projection after a crash.
            "telegram": {
                "max_items_per_bucket": _as_int(
                    dict(config.get("telegram") or {}).get(
                        "max_items_per_bucket"
                    ),
                    20,
                ),
            },
        }
        if validation_scope is not None:
            manifest_config["validation_scope"] = dict(validation_scope)
        manifest = {
            "schema_version": "a_share_production_run_manifest_v3" if production_mode else "a_share_daily_run_manifest_v2",
            "run_id": str(args.run_id or ""),
            "runtime_dir": str(runtime_dir) if runtime_dir is not None else "",
            "ok": result.get("publishable") is True,
            "status": result.get("status"),
            "trade_date": trade_date,
            "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": now_shanghai().strftime("%Y-%m-%d %H:%M:%S"),
            "official_engine": result.get("official_engine"),
            "bsp_rules_revision": result.get("bsp_rules_revision"),
            "coverage": result.get("coverage"),
            "config": manifest_config,
            "summary": run_summary,
            "files": manifest_files,
            "telegram": {"sent": False, "reason": "no_send"},
        }
        if run_revision_evidence is not None:
            manifest["run_revision"] = dict(result.get("run_revision") or {})
        if validation_scope is not None:
            manifest["validation_scope"] = dict(validation_scope)
        if ledger_payload is not None:
            proposal_target = (
                runtime_dir if production_mode and runtime_dir is not None else log_dir
            ) / "historical_ledger_proposal.json"
            manifest["historical_ledger"] = {
                **{
                    key: ledger_payload.get(key)
                    for key in (
                        "schema_version", "mode", "base_generation", "rules_fingerprint",
                        "event_count", "current_growth_isolated", "proposal_digest",
                        "digest_schema_version", "coverage_digest", "causal_observer_capability",
                    )
                },
                "proposal_path": str(proposal_target),
                "proposal_sha256": sha256_file(proposal_target),
                "semantic_digest": str(ledger_payload.get("semantic_digest") or ledger_payload.get("proposal_digest") or ""),
            }
        (log_dir / "latest_message.html").write_text(
            message,
            encoding="utf-8",
        )

        if send_enabled:
            _send_telegram(
                config,
                telegram_config=args.telegram_config,
                message=message,
            )
            manifest["telegram"] = {"sent": True}
        manifest_path = log_dir / ("child_manifest.json" if production_mode else "latest_manifest.json")
        _write_json(manifest_path, manifest)
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        error_path = log_dir / ("child_error.json" if production_mode else "latest_error.json")
        failure = {
            "ok": False,
            "run_id": failure_run_id,
            "runtime_dir": str(runtime_dir) if runtime_dir is not None else "",
            "schema_version": "a_share_production_run_manifest_v3" if production_mode else "a_share_daily_failure_v1",
            "trade_date": trade_date,
            "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": now_shanghai().strftime("%Y-%m-%d %H:%M:%S"),
            "reason": str(exc),
            "traceback": traceback.format_exc(),
        }
        if validation_scope is not None:
            failure["validation_scope"] = dict(validation_scope)
        if isinstance(scan_result, Mapping):
            gate_context = _coverage_gate_failure_context(
                scan_result,
                trade_date=trade_date,
                run_id=failure_run_id,
                run_revision_evidence=run_revision_evidence,
            )
            if gate_context is not None:
                failure.update(gate_context)
            blocked = log_dir / "blocked_scan_diagnostics.json"
            if blocked.is_file():
                failure["artifacts"] = {
                    "blocked_diagnostics": {"path": str(blocked.resolve()), "sha256": sha256_file(blocked)},
                    "child_error": {"path": str(error_path.resolve())},
                }
            failure["terminal_binding"] = {
                "run_id": failure_run_id,
                "trade_date": trade_date,
                "run_revision_id": str(
                    dict(run_revision_evidence or {}).get("run_revision_id") or ""
                ),
                "reason": (
                    "coverage_gate" if gate_context is not None else "child_nonzero_exit"
                ),
            }
        _write_json(error_path, failure)
        if not production_mode and not args.no_send:
            try:
                config = resolve_daily_config(
                    config_path=args.config,
                    output_dir=args.output_dir,
                )
                if bool(
                    dict(config.get("telegram") or {}).get("enabled", True)
                ):
                    _send_telegram(
                        config,
                        telegram_config=args.telegram_config,
                        message=build_failure_message(
                            trade_date=trade_date,
                            error_path=error_path,
                            reason=str(exc),
                        ),
                    )
            except Exception:
                failure["telegram_failure_traceback"] = (
                    traceback.format_exc()
                )
                _write_json(error_path, failure)
        print(json.dumps(failure, ensure_ascii=False, indent=2))
        return 1
