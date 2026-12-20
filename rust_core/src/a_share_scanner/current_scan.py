"""Current-L0 A-share scan orchestration.

This module owns market-data, universe, state and holdings I/O only.  The
actual decision is delegated to :mod:`a_share_scanner.current_l0` so the scan
cannot fall back to the retired historical A-share signal engines.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from zoneinfo import ZoneInfo

from chan_recursive_engine.a_share.kline_cache import (
    load_cached_klines,
    load_or_fetch_symbol_klines,
    parse_datetime,
    trim_lookback_rows,
)
from chan_recursive_engine.a_share.universe import load_universe_csv, normalize_cn_symbol

from .position_ledger import PositionLedgerError, load_position_ledger
from .production_runtime import RunLock, TradingCalendar
from .current_watch import write_current_watch


SCAN_SCHEMA = "a_share_current_l0_scan_v1"
_SESSION_ENDS = tuple(
    [time(9, 35 + step * 5) for step in range(5)]
    + [time(10, minute) for minute in range(0, 60, 5)]
    + [time(11, minute) for minute in range(0, 31, 5)]
    + [time(13, minute) for minute in range(5, 60, 5)]
    + [time(14, minute) for minute in range(0, 60, 5)]
    + [time(15, 0)]
)


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _read_state(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return dict(value) if isinstance(value, Mapping) else {}


def _public_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _public_value(item)
            for key, item in value.items()
            if str(key) not in {"anchors", "expectation_first_anchors"}
            and (str(key) != "state" or (isinstance(item, str) and item in ("PASS", "WAIT", "FAIL")))
            and not str(key).startswith("_")
        }
    if isinstance(value, list):
        return [_public_value(item) for item in value]
    if isinstance(value, tuple):
        return [_public_value(item) for item in value]
    return value


def _with_intraday_first(previous, path, symbol, rows, code="1B"):
    """Import only a real, earlier first whose candle evidence still matches."""
    from .current_l0 import REVISION, _prior_anchors
    live = _read_state(path)
    if live.get("symbol") != symbol or live.get("revision") != REVISION:
        return previous
    stamp = rows[-1]["time"]
    if live.get("as_of_time", "") > stamp:
        return previous
    first = _prior_anchors(live, symbol, rows, code == "1S").get(code)
    local = _prior_anchors(previous, symbol, rows, True)
    if not first:
        # A later explicit exit supersedes an older manual copy of this first.
        if (code in local and live.get("anchors") == {}
                and live.get("as_of_time", "") >= local[code]["observed_at"]):
            local.pop(code)
            return {"revision": REVISION, "symbol": symbol, "anchors": local}
        return previous
    if first["observed_at"] < stamp and first["observed_at"] > local.get(code, {}).get("observed_at", ""):
        local[code] = first
        return {"revision": REVISION, "symbol": symbol, "anchors": local}
    return previous


def expected_closed_5m(now: datetime, calendar: TradingCalendar) -> datetime:
    """Return the latest known closed A-share 5M bar, failing on unknown dates."""
    if now.tzinfo is not None:
        raise ValueError("now must be a naive Asia/Shanghai clock")
    for offset in range(370):
        day = (now - timedelta(days=offset)).date()
        status = calendar.status(day)
        if status == "UNKNOWN":
            raise ValueError(f"trading calendar date is UNKNOWN: {day.isoformat()}")
        if status != "OPEN":
            continue
        ceiling = now if offset == 0 else datetime.combine(day, time(23, 59, 59))
        candidates = [datetime.combine(day, item) for item in _SESSION_ENDS]
        available = [item for item in candidates if item <= ceiling]
        if available:
            return available[-1]
    raise ValueError("trading calendar has no prior OPEN day")


def _load_ledger(
    path: str | Path | None, *, now: datetime
) -> tuple[dict[str, Any], str | None]:
    if path in {None, ""}:
        return load_position_ledger(None), "未提供持仓账本，本次只查买点。"
    try:
        ledger = load_position_ledger(path)
    except (PositionLedgerError, UnicodeError):
        empty = load_position_ledger(None)
        return empty, "持仓文件无效，本次只查买点。"
    valid_from = parse_datetime(ledger.get("valid_from") or ledger.get("as_of"))
    valid_until = parse_datetime(ledger.get("valid_until") or ledger.get("as_of"))
    if valid_from is None or valid_until is None or not (valid_from <= now <= valid_until):
        return ledger, "持仓账本已过期或尚未生效，本次只查买点。"
    sellable = [
        item for item in ledger.get("positions") or []
        if isinstance(item, Mapping)
        and float(item.get("remaining_quantity") or 0) > 0
        and float(item.get("sellable_quantity") or 0) > 0
    ]
    if not sellable:
        return ledger, "持仓账本没有有效可卖仓位，本次只查买点。"
    return ledger, None


def _symbols(universe_path: Path, requested: Sequence[str]) -> tuple[list[str], dict[str, str]]:
    universe = load_universe_csv(universe_path)
    names = {item.symbol: item.name for item in universe}
    if not requested:
        return [item.symbol for item in universe], names
    normalized: list[str] = []
    for raw in requested:
        symbol = normalize_cn_symbol(raw)
        if not symbol:
            raise ValueError(f"unsupported_SH_SZ_stock: {raw}")
        if symbol not in normalized:
            normalized.append(symbol)
    return normalized, names


def _report(payload: Mapping[str, Any], names: Mapping[str, str]) -> str:
    lines = [
        "# A股 5分钟当下 L0 买卖点",
        "",
        f"分析时点 {payload['generated_at']}",
        f"推荐对应的 5 分钟收盘时点 {payload['expected_bar_time']}",
        "",
        "只分析当前 L0 走势和末段 L0 内部背驰。全市场只推荐买点，卖点只检查已验证持仓。",
        "",
    ]
    if payload["earlier_bar_count"]:
        lines.extend([f"扫描跨过新收盘，有 {payload['earlier_bar_count']} 只的初筛早于上述时点。"
                      "入选股票已复核，未覆盖初筛后才出现的新买点。", ""])
    warning = payload.get("position_warning")
    if warning:
        lines.extend([f"持仓提示 {warning}", ""])
    recommendations = list(payload.get("recommendations") or [])
    buys = [item for item in recommendations if item.get("side") == "buy"]
    sells = [item for item in recommendations if item.get("side") == "sell"]

    def append_items(title: str, items: Sequence[Mapping[str, Any]]) -> None:
        if not items:
            return
        lines.extend([title, ""])
        for item in items:
            symbol = str(item.get("symbol") or "")
            lines.append(
                f"- {symbol} {names.get(symbol, symbol)}　{item.get('bsp_code', '')}　"
                f"位置参考价 {item.get('price', '')}　当前收盘价 {item.get('current_price', '')}　"
                f"分型确认 {item.get('fractal_time', '')}　本次判定 {item.get('confirmation_time', '')}"
            )
        lines.append("")

    append_items("## 当下买点", buys)
    append_items("## 持仓退出", sells)
    if not recommendations and payload.get("success_count", 0):
        lines.extend(["当前没有符合严格条件的推荐。", ""])
    elif not payload.get("success_count", 0):
        lines.extend(["本次没有有效分析数据，不能判断为“无买点”。", ""])
    lines.append(
        f"完成 {payload.get('success_count', 0)} 只，失败 {payload.get('failure_count', 0)} 只，"
        f"无当下点位 {payload.get('no_signal_count', 0)} 只。"
    )
    return "\n".join(lines) + "\n"


def run_current_scan(
    *,
    repo_root: str | Path,
    output_dir: str | Path,
    now: datetime | None = None,
    symbols: Sequence[str] = (),
    offline: bool = False,
    positions_path: str | Path | None = None,
    universe_path: str | Path | None = None,
    cache_root: str | Path | None = None,
    calendar_path: str | Path | None = None,
    lookback_days: int = 183,
    min_kline_count: int = 800,
    max_bars: int = 20_000,
    final_now: datetime | None = None,
    progress: Callable[[int, int], None] | None = None,
    render_watch: bool = True,
    scheduled_close: bool = False,
) -> dict[str, Any]:
    """Run one local current-only scan.  This function never sends a message."""
    from .current_l0 import analyze_current_l0, can_scan_sell

    root = Path(repo_root).resolve()
    output = Path(output_dir).resolve()
    pools = (
        root / "var/output/a_share_current_l0/daily/current_universe.csv",
        root / "var/a_share/daily_buy_universe.csv",
        root / "delivery/config/a_share_full_universe.csv",
    )
    universe_file = Path(universe_path or next((p for p in pools if p.is_file()), pools[-1])).resolve()
    cache = Path(cache_root or root / "var/a_share/cache").resolve()
    calendar_file = Path(calendar_path or root / "rust_core/config/a_share_trading_calendar_2026.json").resolve()
    calendar = TradingCalendar(calendar_file)
    selected, names = _symbols(universe_file, symbols)
    if not selected:
        raise ValueError("empty_stock_universe")
    intraday_root = root / "var/output/a_share_current_l0/intraday/state"
    if scheduled_close and (offline or positions_path or now is None or now.time() != time(15, 0)):
        raise ValueError("scheduled_close_requires_online_buy_only_close")
    # The 15:00 decision must also be the next session's starting point. An
    # empty state after invalidation must not revive a superseded shard copy.
    state_root = intraday_root if scheduled_close else output / "state"
    work_root = output / "work"
    minimum = max(800, int(min_kline_count))
    ledger_revisions = {}

    def clock() -> datetime:
        return now or datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)

    def scan_one(symbol: str) -> dict[str, Any]:
        at = clock()
        cutoff = expected_closed_5m(at, calendar)
        # The full-session fallback takes an exclusive calendar date. Intraday
        # requests must remain bounded by the latest actual closed candle.
        end = (datetime.combine(cutoff.date() + timedelta(days=1), time.min)
               if scheduled_close else cutoff + timedelta(seconds=1))
        start = at - timedelta(days=max(1, int(lookback_days)))
        window = dict(start_dt=datetime.combine(start.date(), time.min) if scheduled_close else start,
                      end_dt_exclusive=end)
        state_path = state_root / f"{symbol.replace('.', '_')}.json"
        try:
            if offline:
                cached = load_cached_klines(cache, symbol, "5M", bar_time_semantics="end", market="cn_sh_sz")
                rows = trim_lookback_rows(cached, **window)
                if not rows:
                    raise ValueError("offline_cache_miss")
            else:
                rows = load_or_fetch_symbol_klines(
                    symbol=symbol, cache_root=cache, base_level="5M", **window,
                    data_source="tdx", max_retry=2, max_bars=max(800, int(max_bars)),
                    refresh=True, min_rows_for_cache=minimum, bar_time_semantics="end",
                    market="cn_sh_sz", fallback_data_source="baostock", fallback_timeout_seconds=45,
                )
                if scheduled_close:
                    rows = [bar for bar in rows if bar["time"] >= str(start)]
            if len(rows) < minimum:
                raise ValueError(f"insufficient_closed_5M_bars: {len(rows)}")
            if parse_datetime(rows[-1].get("time")) != cutoff:
                raise ValueError("latest_closed_5M_mismatch")
            at = clock()
            ledger, _ = _load_ledger(positions_path, now=at)
            ledger_revisions[symbol] = ledger["ledger_revision"]
            previous = _read_state(state_path)
            if not scheduled_close and not offline and intraday_root.is_dir():
                previous = _with_intraday_first(previous, intraday_root / state_path.name, symbol, rows)
                if can_scan_sell(symbol=symbol, ledger=ledger, bar_time=str(cutoff), now=at):
                    held_path = intraday_root.parent / "held_state" / state_path.name
                    previous = _with_intraday_first(previous, held_path, symbol, rows, "1S")
            if scheduled_close and previous.get("as_of_time", "") > str(cutoff):
                raise ValueError("current_stock_clock_regressed")
            result = analyze_current_l0(
                symbol=symbol, rows=rows, ledger=ledger, now=at,
                previous=previous, work_dir=work_root / symbol.replace(".", "_"),
            )
            state = result.pop("state")
            if state.get("anchors") or state_path.exists():
                _atomic_json(state_path, state)
            return dict(_public_value(result), name=names.get(symbol, symbol))
        except Exception as exc:
            return {"symbol": symbol, "name": names.get(symbol, symbol), "status": "FAILED",
                    "error_type": type(exc).__name__, "error": str(exc), "recommendation": None}

    with RunLock(output / ".current_l0.lock"):
        results = []
        for index, symbol in enumerate(selected, 1):
            results.append(scan_one(symbol))
            if progress and (index == 1 or index % 25 == 0 or index == len(selected)):
                progress(index, len(selected))
        # A full-market pass can span more than one close. Refresh shortlisted
        # stocks once, then drop any result that has aged during that last pass.
        latest = expected_closed_5m(final_now or clock(), calendar)
        for i, item in enumerate(results):
            if item["recommendation"] and parse_datetime(item.get("as_of_time")) != latest:
                results[i] = scan_one(item["symbol"])
        final_clock = final_now or clock()
        expected = expected_closed_5m(final_clock, calendar)
        final_ledger, position_warning = _load_ledger(positions_path, now=final_clock)
        final_revision = final_ledger["ledger_revision"]
        recommendations = []
        earlier = 0
        for item in results:
            if item["status"] == "FAILED":
                continue
            symbol, signal = item["symbol"], item["recommendation"]
            if parse_datetime(item["as_of_time"]) != expected:
                earlier += 1
                item.pop("first_buy_watch", None)
                item.pop("second_tracks", None)
                item.update(status="EARLIER_BAR", recommendation=None, diagnostic=None)
                continue
            sell = signal and signal["side"] == "sell"
            if (sell or any(t["code"] == "2S" for t in item.get("second_tracks", []))) and (
                (sell and not signal.get("holding_exit_only")) or ledger_revisions[symbol] != final_revision
                or not can_scan_sell(symbol=symbol, ledger=final_ledger, bar_time=item["as_of_time"], now=final_clock)
            ):
                item["second_tracks"] = [t for t in item.get("second_tracks", []) if t["code"] != "2S"]
                item["sell_enabled"] = False
                path = state_root / f"{symbol.replace('.', '_')}.json"
                value = _read_state(path)
                if (value.get("anchors") or {}).pop("1S", None):
                    _atomic_json(path, value)
                position_warning = "持仓已变化或不再有效，已撤下相应卖点。"
                if sell:
                    item.update(status="HOLDING_CHANGED", recommendation=None, diagnostic=None)
                    continue
            if not signal:
                continue
            recommendations.append(dict(signal, symbol=symbol))
        failures = sum(item["status"] == "FAILED" for item in results)
        payload = {
            "schema_version": SCAN_SCHEMA, "generated_at": str(final_clock.replace(microsecond=0)),
            "expected_bar_time": str(expected), "base_level": "5M", "target_level": "L0",
            "historical_bsp_scan": False, "offline": bool(offline),
            "position_ledger_revision": final_revision, "position_warning": position_warning,
            "symbol_count": len(selected), "success_count": len(selected) - failures,
            "failure_count": failures, "earlier_bar_count": earlier,
            "no_signal_count": len(selected) - failures - earlier - len(recommendations),
            "recommendations": recommendations, "results": results,
        }
        _atomic_json(output / "latest.json", payload)
        if render_watch:
            write_current_watch(payload, output)
        report_path = output / "latest.md"
        temporary = report_path.with_name(f".{report_path.name}.{uuid.uuid4().hex}.tmp")
        try:
            text = _report(payload, names)
            if render_watch:
                text += "\n[逐股查看判断依据和等待条件](watch.html)\n"
            temporary.write_text(text, encoding="utf-8")
            os.replace(temporary, report_path)
        finally:
            temporary.unlink(missing_ok=True)
        return payload


__all__ = ["SCAN_SCHEMA", "expected_closed_5m", "run_current_scan"]
