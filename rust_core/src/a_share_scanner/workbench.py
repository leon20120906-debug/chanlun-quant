from __future__ import annotations

"""The stock workbench: closed 5M bars through the current official pipeline."""

import hashlib
import json
import os
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo

from chan_bsp.events import BSP_RULES_REVISION
from chan_bsp.live_generator import RULES_REVISION as LIVE_BSP_RULES_REVISION
from chan_recursive_engine.a_share.kline_cache import parse_datetime
from chan_recursive_engine.a_share.universe import load_universe_csv, normalize_cn_symbol
from chan_recursive_engine.pipeline import l0_whole_priority
from chan_recursive_engine.production_api import sidepath_algorithm_revision

from .scanner import _load_rows, _select_closed_rows, _candidate_sort_key, analyze_official_snapshot, extract_daily_candidates, l0_recommendation_candidates
from .l0_signals import l0_signal_revision, normalize_screening_policy
from .l0_watch import l0_watch_revision, reconcile_watch_state
from .position_ledger import filter_publishable_candidates, load_position_ledger
from .production_runtime import RunLock
from .workbench_notifications import (
    Notifier,
    configured_local_notifier,
    dispatch_live_notifications,
)
from .workbench_endpoint_warning import detect_workbench_endpoint_warning
from chan_bsp.endpoint_warning import reconcile_endpoint_warning

ROOT = Path(__file__).resolve().parents[3]
_LOCK = threading.RLock()
_SHANGHAI = ZoneInfo("Asia/Shanghai")
WORKBENCH_ANALYSIS_REVISION = "a_share_workbench_l1_formal_endpoint_v1"
_PATHS = (
    "cache_root", "output_root", "state_root", "rust_bin", "universe_path",
    "calendar_path", "position_ledger_path",
)


def _resolved_config(config: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(config)
    current_rule = l0_whole_priority.RULE_VERSION
    if result.get("rules_version", "current") not in {"current", current_rule}:
        raise ValueError(f"workbench_requires_current_rule: {current_rule}")
    if str(result.get("base_level", "5M")).upper() != "5M":
        raise ValueError("workbench_requires_5M")
    rec_level = str(result.get("recommendation_level", "L0")).upper()
    if rec_level not in {"L0", "L1"}:
        raise ValueError("workbench_requires_L0_or_L1_recommendations")
    if str(result.get("bar_time_semantics", "end")).lower() != "end":
        raise ValueError("TDX_workbench_requires_end_timestamp")
    for key in _PATHS:
        if result.get(key):
            path = Path(result[key])
            result[key] = str(path if path.is_absolute() else ROOT / path)
    result.update(base_level="5M", rules_version=current_rule, market="cn_sh_sz",
                  recommendation_level=rec_level, bar_time_semantics="end", strict_transient_fetch=True)
    result["l0_screening_policy"] = normalize_screening_policy(result.get("l0_screening_policy"))
    return result


def load_workbench_config(path: Path | None = None) -> dict[str, Any]:
    source = Path(path) if path is not None else ROOT / "config/a_share_workbench.json"
    if not source.is_absolute():
        source = ROOT / source
    return _resolved_config(json.loads(source.read_text(encoding="utf-8-sig")))


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _gate_online_holding_sells(
    online: Mapping[str, Any], ledger: Mapping[str, Any]
) -> tuple[dict[str, Any], int]:
    """Keep analysis internal while exposing only holding-backed live exits."""

    result = dict(online)
    analyzed_current = [
        dict(item) for item in result.get("confirmed") or []
        if isinstance(item, Mapping)
    ]
    published_current, current_gate = filter_publishable_candidates(
        analyzed_current, ledger
    )
    result["confirmed"] = published_current
    result["outbox"] = published_current
    result["position_gate"] = current_gate

    raw_snapshot = result.get("snapshot")
    if isinstance(raw_snapshot, Mapping):
        snapshot = dict(raw_snapshot)
        analyzed_history = [
            dict(item) for item in snapshot.get("outbox") or []
            if isinstance(item, Mapping)
        ]
        published_history, history_gate = filter_publishable_candidates(
            analyzed_history, ledger
        )
        snapshot["outbox"] = published_history
        snapshot["current_signals"] = published_current
        snapshot["current_decision"] = (
            {"emitted": True, "signal": dict(published_current[0])}
            if published_current
            else {"emitted": False, "signal": None}
        )
        snapshot["position_gate"] = history_gate
        result["snapshot"] = snapshot
    return result, len(analyzed_current)


@contextmanager
def _official_environment():
    with _LOCK:
        settings = {"CHAN_L0_RULESET": "ver9", "CHAN_L0_ENDPOINT_POLICY": "legacy_compatible"}
        previous = {key: os.environ.get(key) for key in settings}
        os.environ.update(settings)
        try:
            yield
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def expected_closed_bar(now: datetime, calendar_path: str | Path | None) -> datetime | None:
    """No weekday guessing: an unknown calendar date cannot assert freshness."""
    calendar = _read_json(Path(calendar_path)) if calendar_path else {}
    days = calendar.get("days", {})
    for offset in range(15):
        day = (now - timedelta(days=offset)).date()
        status = days.get(day.isoformat())
        if status not in {"OPEN", "CLOSED"}:
            return None
        if status == "CLOSED":
            continue
        for hour, minute in reversed([(9 + (35 + i * 5) // 60, (35 + i * 5) % 60) for i in range(24)] +
                                     [(13 + (5 + i * 5) // 60, (5 + i * 5) % 60) for i in range(24)]):
            candidate = datetime(day.year, day.month, day.day, hour, minute)
            if candidate <= now:
                return candidate
    return None


def _input_digest(rows: Sequence[Mapping[str, Any]], revision: str, config: Mapping[str, Any]) -> str:
    binary = Path(config["rust_bin"])
    binary_hash = hashlib.sha256(binary.read_bytes()).hexdigest() if binary.is_file() else "missing"
    settings = {key: config.get(key) for key in ("bsp_expire_minutes", "l0_screening_policy", "bar_time_semantics", "base_level", "lookback_days", "max_bars")}
    settings["workbench_analysis_revision"] = WORKBENCH_ANALYSIS_REVISION
    return hashlib.sha256(json.dumps([revision, BSP_RULES_REVISION, l0_signal_revision(), l0_watch_revision(), binary_hash, settings, rows], sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def run_workbench_scan(symbols: Sequence[str], config: Mapping[str, Any], *,
                       refresh: bool | None = None, mode: str = "snapshot",
                       as_of: str | None = None,
                       notifier: Notifier | None = None) -> dict[str, Any]:
    if config.get("analysis_enabled") is False:
        raise RuntimeError("A股工作台已停用")
    cfg = _resolved_config(config)
    if mode not in {"snapshot", "live"}:
        raise ValueError("mode_must_be_snapshot_or_live")
    if isinstance(symbols, str) or not symbols:
        raise ValueError("explicit_stock_symbols_required")
    normalized = []
    for raw in symbols:
        symbol = normalize_cn_symbol(raw)
        if not symbol:
            raise ValueError(f"unsupported_SH_SZ_stock: {raw}")
        if symbol not in normalized:
            normalized.append(symbol)
    clock = parse_datetime(as_of) if as_of else datetime.now(_SHANGHAI).replace(tzinfo=None)
    if clock is None:
        raise ValueError("invalid_as_of")
    cfg["refresh"] = bool(cfg.get("refresh", True)) if refresh is None else bool(refresh)
    # Historical analysis must not truncate the shared current-data cache by
    # fetching and saving only a past range. Replay always reads it offline.
    if as_of:
        cfg["refresh"] = False
    output = Path(cfg["output_root"])
    names = {}
    if cfg.get("universe_path") and Path(cfg["universe_path"]).is_file():
        names = {item.symbol: item.name for item in load_universe_csv(cfg["universe_path"])}
    generated = datetime.now(_SHANGHAI).isoformat(timespec="seconds")
    results = []
    candidates = []
    recommendations = []
    l0_watch = []
    effective_notifier = (
        notifier if notifier is not None else configured_local_notifier(cfg)
    )
    with RunLock(Path(cfg["state_root"]) / "workbench.lock"), _official_environment():
        revision = sidepath_algorithm_revision()
        expected_revision = cfg.get("expected_algorithm_revision")
        if expected_revision not in (None, "", "current", revision):
            raise ValueError("current_algorithm_fingerprint_mismatch")
        for symbol in normalized:
            destination = output / "stocks" / symbol.replace(".", "_")
            snapshot_path = destination / "latest.json"
            report_path = destination / "report.html"
            identity = {"symbol": symbol, "name": names.get(symbol, symbol),
                        "report_path": report_path.relative_to(output).as_posix(),
                        "snapshot_path": snapshot_path.relative_to(output).as_posix()}
            try:
                rows = _load_rows(symbol=symbol, config=cfg,
                                  start_dt=clock - timedelta(days=int(cfg.get("lookback_days", 183))),
                                  end_dt_exclusive=clock + timedelta(seconds=1), fetcher=None)
                closed = _select_closed_rows(rows, base_level="5M", now=clock, bar_time_semantics="end")
                for row in closed:
                    row["bar_time_semantics"] = "end"
                if len(closed) < int(cfg.get("min_kline_count", 800)):
                    raise ValueError(f"insufficient_closed_5M_bars: {len(closed)}")
                expected = expected_closed_bar(clock, cfg.get("calendar_path"))
                market_time = str(closed[-1]["closed_at"])
                stale = expected is None or parse_datetime(market_time) < expected
                digest = _input_digest(closed, revision, cfg)
                previous = _read_json(snapshot_path)
                reused = (previous.get("ok") is True and previous.get("input_digest") == digest
                          and previous.get("rule_version") == cfg["rules_version"])
                analysis = ({key: previous.get(key) for key in ("structure_bundle", "event_bundle", "l0_signal_bundle", "l0_watch_bundle", "l1_daily_signal_bundle", "live_endpoint_evidence", "live_bsp_snapshot", "right_edge_terminal_source", "level_counts", "contract_validation", "coverage")}
                            if reused else analyze_official_snapshot(
                                symbol=symbol, base_level="5M", klines=closed, rust_bin=cfg["rust_bin"],
                                rust_timeout_seconds=int(cfg.get("rust_timeout_seconds", 300)),
                                bsp_expire_minutes=int(cfg.get("bsp_expire_minutes", 30)),
                                l0_screening_policy=cfg["l0_screening_policy"],
                                include_structure_bundle=True, include_l0_signals=True,
                                include_l1_daily_signals=True,
                                include_live_endpoint_evidence=True))
                if cfg["recommendation_level"] == "L1":
                    daily_l1 = dict(analysis.get("l1_daily_signal_bundle") or {})
                    stock_recommendations = [
                        {**dict(item), "symbol": symbol, "name": identity["name"]}
                        for item in [
                            *(daily_l1.get("formal_signals") or []),
                            *(daily_l1.get("prediction_signals") or []),
                        ]
                        if isinstance(item, Mapping)
                    ]
                else:
                    stock_recommendations = l0_recommendation_candidates(
                        analysis.get("l0_signal_bundle") or {}, symbol=symbol, name=identity["name"])
                position_ledger = load_position_ledger(cfg.get("position_ledger_path"))
                publishable_recommendations, recommendation_position_gate = (
                    filter_publishable_candidates(stock_recommendations, position_ledger)
                )
                # A saved historical cutoff is useful for analysis, but does
                # not become a current stock recommendation on the home page.
                active_recommendations = (
                    [] if stale or as_of or cfg.get("_replay_mode")
                    else publishable_recommendations
                )
                watch_bundle = dict(analysis.get("l0_watch_bundle") or {})
                watch_state = None
                replay = bool(cfg.get("_replay_mode", False))
                watch_state_path = Path(cfg["state_root"]) / ("l0_watch_replay" if replay else "l0_watch") / (symbol.replace(".", "_") + ".json")
                if replay or (not stale and not as_of):
                    watch_state, watch_bundle = reconcile_watch_state(
                        _read_json(watch_state_path), watch_bundle,
                        confirmed=(analysis.get("l0_signal_bundle") or {}).get("events") or [],
                        rows=closed, strategy_revision=_input_digest([], revision, cfg),
                        observed_at=clock.isoformat(sep=" "), replay=replay)
                else:
                    watch_bundle["events"] = [{**event, "first_seen_at": None, "first_seen_market_time": None,
                                                "observation_basis": "historical_snapshot_without_prefix_ledger"}
                                               for event in watch_bundle.get("events") or []]
                stock_watch = [{**event, "symbol": symbol, "name": identity["name"]} for event in watch_bundle.get("events") or []]
                active_watch = [] if stale or as_of or replay else stock_watch
                online = {"status": "snapshot_only", "confirmed": [], "outbox": [],
                          "reason": "historical_snapshot_is_not_a_live_signal"}
                if mode == "live":
                    from .workbench_online import observe_live
                    online = observe_live(symbol=symbol, rows=closed, event_bundle=analysis["event_bundle"],
                                          config=cfg, algorithm_revision=revision, now=clock,
                                          fresh=not stale and not as_of,
                                          structure_bundle=analysis["structure_bundle"],
                                          formal_l1_candidates=list(
                                              dict(analysis.get("l1_daily_signal_bundle") or {}).get("formal_signals") or []
                                          ),
                                          strategy_revision=_input_digest([], revision, cfg),
                                          replay=bool(cfg.get("_replay_mode", False)))
                online, analyzed_confirmed_count = _gate_online_holding_sells(
                    online,
                    position_ledger,
                )
                endpoint_warning, endpoint_warning_reason = (
                    detect_workbench_endpoint_warning(
                        analysis=analysis, bars=closed, symbol=symbol, base_level="5M"
                    )
                    if mode == "live"
                    else (None, "snapshot_only")
                )
                warning_state_path = (
                    Path(cfg["state_root"]) / "endpoint_warning" /
                    (symbol.replace(".", "_") + ".json")
                )
                transition = {
                    "observing": "append",
                    "unchanged": "same",
                }.get(str(online.get("status") or ""), "reset")
                if mode == "live":
                    warning_state, endpoint_warnings = reconcile_endpoint_warning(
                        endpoint_warning,
                        prior=_read_json(warning_state_path),
                        transition=transition,
                        cutoff=market_time,
                        price=float(closed[-1]["close"]),
                        expire_minutes=max(1, int(cfg.get("bsp_expire_minutes", 30))),
                        formal=list(
                            dict(analysis.get("l1_daily_signal_bundle") or {}).get("formal_signals") or []
                        ),
                    )
                    atomic_write(warning_state_path, _json_text(warning_state))
                else:
                    warning_state, endpoint_warnings = {}, []
                endpoint_warnings = [
                    {**dict(item), "symbol": symbol, "name": identity["name"]}
                    for item in endpoint_warnings
                ]
                publishable_warnings, warning_position_gate = filter_publishable_candidates(
                    endpoint_warnings, position_ledger
                )
                online["endpoint_warnings"] = publishable_warnings
                online["endpoint_warning_diagnostics"] = {
                    "reason": endpoint_warning_reason,
                    "transition": transition,
                    "detected": endpoint_warning is not None,
                    "published_count": len(publishable_warnings),
                    "position_gate": warning_position_gate,
                    "state_path": str(warning_state_path),
                    "revocable": True,
                    "formal_bsp": False,
                }
                notification_delivery = dispatch_live_notifications(
                    signals=[
                        *(online.get("confirmed") or []),
                        *publishable_warnings,
                    ],
                    config=cfg,
                    notifier=effective_notifier,
                    live_current_batch=bool(
                        mode == "live"
                        and online.get("status") == "observing"
                        and not cfg.get("_replay_mode")
                    ),
                    now=clock,
                ) if mode == "live" else {
                    "status": "snapshot_only", "new_count": 0,
                    "delivered_count": 0, "failed_count": 0,
                    "uncertain_count": 0, "duplicate_count": 0,
                }
                online["notification_delivery"] = notification_delivery
                # A cached structure can outlive a change to the live signal rules.
                cached_live = analysis.get("live_bsp_snapshot")
                if reused and (not isinstance(cached_live, Mapping) or cached_live.get("rules_revision") != LIVE_BSP_RULES_REVISION):
                    analysis.pop("live_bsp_snapshot", None)
                if analysis.get("live_bsp_snapshot") is None and isinstance(analysis.get("structure_bundle"), Mapping):
                    try:
                        from chan_bsp.live_generator import generate_live_bsp_snapshot
                        cached_ts = (
                            analysis.get("right_edge_terminal_source")
                            or (analysis.get("live_endpoint_evidence") or {}).get("terminal_source")
                        )
                        analysis["live_bsp_snapshot"] = generate_live_bsp_snapshot(
                            bundle=analysis["structure_bundle"],
                            klines=closed,
                            terminal_source=cached_ts if isinstance(cached_ts, Mapping) else None,
                            symbol=symbol,
                            base_level="5M",
                        )
                    except Exception:
                        pass
                if isinstance(analysis.get("live_bsp_snapshot"), Mapping) and mode == "live" and not stale and not as_of:
                    try:
                        from chan_bsp.live_generator import reconcile_live_bsp_state
                        live_dir = Path(cfg["state_root"]) / "live_bsp"
                        sym_tok = symbol.replace(".", "_")
                        live_state_path = live_dir / f"{sym_tok}_state.json"
                        live_journal_path = live_dir / f"{sym_tok}_journal.jsonl"
                        live_rec = reconcile_live_bsp_state(
                            analysis["live_bsp_snapshot"],
                            prior_state=_read_json(live_state_path),
                            journal_path=live_journal_path,
                            state_path=live_state_path,
                        )
                        online["live_bsp_reconciliation"] = {
                            "transition": live_rec["transition"],
                            "emit_alert": live_rec["emit_alert"],
                            "alert_stage": live_rec["alert_stage"],
                            "setup_key": live_rec["setup_key"],
                        }
                    except Exception:
                        pass
                snapshot = {**analysis, "schema_version": "a_share_workbench_v1", **identity,
                            "base_level": "5M", "mode": "replay" if cfg.get("_replay_mode") else mode, "ok": True, "market_data_time": market_time,
                            "generated_at": generated, "as_of": clock.isoformat(sep=" "),
                            "kline_count": len(closed), "klines": closed, "online": online,
                            "recommendation_level": cfg["recommendation_level"], "recommendations": active_recommendations,
                            "structural_candidates": stock_recommendations,
                            "recommendation_position_gate": recommendation_position_gate,
                            "l0_watch_bundle": watch_bundle, "l0_watch": active_watch,
                            "rule_version": cfg["rules_version"], "algorithm_revision": revision,
                            "input_digest": digest, "reused_analysis": reused,
                            "stale": stale, "freshness": "unknown_calendar" if expected is None else ("stale" if stale else "current"),
                            "expected_market_data_time": expected.isoformat(sep=" ") if expected else None,
                            "data_source": {"provider": "tdx", "mode": "refresh" if cfg["refresh"] else "offline_cache",
                                            "bar_time_semantics": "end", "stale": stale}}
                from .workbench_report import render_stock_report
                rendered = render_stock_report(snapshot)
                atomic_write(report_path, rendered)
                atomic_write(snapshot_path, _json_text(snapshot))
                if watch_state is not None:
                    atomic_write(watch_state_path, _json_text(watch_state))
                historical_count = len(analysis["event_bundle"].get("historical_morphology_events") or [])
                watch_count = len(analysis["event_bundle"].get("prospective_tail_setups") or [])
                confirmed = online.get("confirmed") or []
                position_gate = dict(online.get("position_gate") or {})
                recommendations.extend(active_recommendations)
                l0_watch.extend(active_watch)
                candidates.extend({**event, "symbol": symbol, "name": identity["name"]} for event in confirmed)
                results.append({**identity, "ok": True, "reason": "", "market_data_time": market_time,
                                "stale": stale, "reused_analysis": reused, "online_status": online.get("status"),
                                "historical_count": historical_count, "watch_count": watch_count,
                                "recommendation_count": len(active_recommendations),
                                "l0_event_count": len((analysis.get("l0_signal_bundle") or {}).get("events") or []),
                                "l0_watch_count": len(stock_watch),
                                "analyzed_confirmed_count": analyzed_confirmed_count,
                                "confirmed_count": len(confirmed),
                                "held_sell_count": int(position_gate["held_sell_count"]),
                                "endpoint_warning_count": len(publishable_warnings),
                                "notification_new_count": int(notification_delivery.get("new_count") or 0),
                                "notification_delivered_count": int(notification_delivery.get("delivered_count") or 0),
                                "notification_failed_count": int(notification_delivery.get("failed_count") or 0),
                                "notification_uncertain_count": int(notification_delivery.get("uncertain_count") or 0)})
            except Exception as exc:
                if mode == "live":
                    from .workbench_online import block_live
                    block_live(symbol, cfg, f"workbench_scan_failed: {exc}")
                failure = {**identity, "ok": False, "reason": f"{type(exc).__name__}: {exc}",
                           "market_data_time": "", "generated_at": generated, "rule_version": cfg["rules_version"],
                           "schema_version": "a_share_workbench_v1", "mode": mode, "base_level": "5M"}
                from .workbench_report import render_stock_report
                atomic_write(report_path, render_stock_report(failure))
                atomic_write(snapshot_path, _json_text(failure))
                results.append(failure)
        scan = {"schema_version": "a_share_workbench_scan_v1", "generated_at": generated,
                "mode": "replay" if cfg.get("_replay_mode") else mode,
                "rule_version": cfg["rules_version"], "algorithm_revision": revision,
                "stock_count": len(results), "success_count": sum(item["ok"] for item in results),
                "failure_count": sum(not item["ok"] for item in results), "results": results, "candidates": candidates,
                "recommendation_level": cfg["recommendation_level"], "recommendations": sorted(recommendations, key=_candidate_sort_key), "l0_watch": l0_watch,
                **{key: sum(item.get(key, 0) for item in results) for key in (
                    "historical_count", "watch_count", "analyzed_confirmed_count",
                    "confirmed_count", "held_sell_count", "notification_new_count",
                    "endpoint_warning_count",
                    "notification_delivered_count", "notification_failed_count",
                    "notification_uncertain_count",
                )}}
        atomic_write(output / "latest_scan.json", _json_text(scan))
    return scan
