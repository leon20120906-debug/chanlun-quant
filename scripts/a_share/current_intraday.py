"""One trading day of silent 5M first-point and first-return observations."""
from __future__ import annotations

import sys
import time
from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from math import ceil
from pathlib import Path

CODE = Path(__file__).resolve().parents[2]
for directory in ("scripts", "delivery/src", "rust_core/src"):
    if str(CODE / directory) not in sys.path:
        sys.path.insert(0, str(CODE / directory))

from a_share.current_daily import (
    CALENDAR, DAILY, INTRADAY, SHARDS, _authorize, _clock, _read,
)
from a_share.current_diagnostics import expire_intraday, prepare_diagnostics
from a_share.daily_code_bundle import verify_bundle
from a_share_scanner.current_l0 import REVISION, _prior_anchors, analyze_current_l0, can_scan_sell
from a_share_scanner.current_priority import TIER_NAMES, watch_tier
from a_share_scanner.current_scan import _SESSION_ENDS, _load_ledger, _read_state, expected_closed_5m
from a_share_scanner.production_runtime import RunLock, TradingCalendar, atomic_write_json
from chan_recursive_engine.a_share.kline_cache import (
    KlineBatch, KlineValidationError, combine_kline_batches, fetch_symbol_klines,
    load_cached_klines, parse_datetime, validate_kline_rows,
)
from chan_recursive_engine.io.data_sources import TdxNoDataError, TdxTransportError
from chan_recursive_engine.a_share.universe import load_universe_csv


def _grouped(ranks):
    return {str(i): sorted(s for s, tier in ranks.items() if tier == i) for i in TIER_NAMES}


def write_priority(root, payload):
    # A scheduling hint only. No price, side, signal or anchor is imported.
    as_of = payload["expected_bar_time"]
    tiers = _grouped({r["symbol"]: tier for r in payload["results"]
                      if r.get("as_of_time") == as_of and (tier := watch_tier(r)) is not None})
    names = [s for group in tiers.values() for s in group]
    atomic_write_json(root / INTRADAY / "priority.json",
                      dict(as_of=as_of, tiers=tiers, symbols=names))


def _minute_extension(symbol, overlap, cutoff, anchor):
    """Recreate the entire extension from closed TDX minutes, including the overlap bar."""
    calendar = TradingCalendar(CODE / CALENDAR)
    expected = []
    for offset in range((cutoff.date() - overlap.date()).days + 1):
        day = overlap.date() + timedelta(days=offset)
        if calendar.status(day) == "UNKNOWN":
            raise ValueError("unknown_minute_grid_date")
        if calendar.is_open(day):
            expected.extend(t for t in _schedule(day) if overlap <= t <= cutoff)
    if not expected or expected[0] != overlap or expected[-1] != cutoff:
        raise ValueError("minute_grid_boundary")
    minutes = fetch_symbol_klines(
        symbol=symbol, base_level="1M", start_dt=overlap - timedelta(minutes=4),
        end_dt_exclusive=cutoff + timedelta(seconds=1), max_retry=2, max_bars=5 * len(expected))
    if len(minutes) != 5 * len(expected):
        raise ValueError("minute_grid_count")
    bars = []
    for index, end in enumerate(expected):
        group = minutes[index * 5:index * 5 + 5]
        if any(row["symbol"] != symbol or parse_datetime(row["time"]) != end - timedelta(minutes=4-i)
               for i, row in enumerate(group)):
            raise ValueError("minute_grid_mismatch")
        bars.append(dict(time=str(end), symbol=symbol, open=group[0]["open"], close=group[-1]["close"],
                         high=max(r["high"] for r in group), low=min(r["low"] for r in group),
                         volume=sum(r["volume"] for r in group)))
    if any(bars[0][k] != anchor[k] for k in ("open", "high", "low", "close", "volume")):
        raise ValueError("minute_grid_overlap")
    return KlineBatch(validate_kline_rows(bars), dict(minutes.provenance, aggregated_from="1M"))


def _market_rows(root, symbol, cutoff):
    """Refresh the latest bars without writing the daily scanner's cache."""
    start = cutoff.replace(hour=15, minute=0) - timedelta(days=183)
    end = cutoff + timedelta(seconds=1)
    cached = load_cached_klines(root / "var/a_share/cache", symbol, "5M",
                                bar_time_semantics="end", market="cn_sh_sz")
    source = getattr(cached, "provenance", {})
    overlap = parse_datetime(cached[-1]["time"]) if cached else None
    if (len(cached) >= 800 and source.get("provider") == "tdx" and overlap
            and cutoff - timedelta(days=10) <= overlap < cutoff):
        # Some intraday 5M servers emit 13:00 in place of 11:30. Never shift
        # a timestamp or reuse a rejected batch. Keep the normal 5M path as fallback.
        if cutoff.hour >= 13:
            try:
                fresh = _minute_extension(symbol, overlap, cutoff, cached[-1])
                rows = combine_kline_batches(cached, fresh, start_dt=start, end_dt_exclusive=end,
                                             require_source_binding=True)
                if len(rows) >= 800 and parse_datetime(rows[-1]["time"]) == cutoff:
                    return rows
            except (ValueError, KlineValidationError, TdxNoDataError, TdxTransportError):
                pass
        fresh = fetch_symbol_klines(symbol=symbol, start_dt=overlap, end_dt_exclusive=end,
                                     max_bars=800, max_retry=2)
        if fresh and fresh[0]["time"] == cached[-1]["time"]:
            rows = combine_kline_batches(cached, fresh, start_dt=start, end_dt_exclusive=end,
                                         require_source_binding=True)
        else:
            # Missing overlap cannot be spliced. Request a complete fresh window.
            rows = fetch_symbol_klines(symbol=symbol, start_dt=start, end_dt_exclusive=end, max_retry=2)
    else:
        rows = fetch_symbol_klines(symbol=symbol, start_dt=start, end_dt_exclusive=end, max_retry=2)
    if len(rows) < 800 or parse_datetime(rows[-1]["time"]) != cutoff:
        raise ValueError("current_closed_bar_unavailable")
    return rows


def _state_path(root, symbol, code):
    folder = "state" if code == "1B" else "held_state"
    return root / INTRADAY / folder / (symbol.replace(".", "_") + ".json")


def _previous(root, symbol, rows, cutoff, held):
    anchors = {}
    for code in ("1B", "1S") if held else ("1B",):
        state = _read_state(_state_path(root, symbol, code))
        if state.get("as_of_time", "") > str(cutoff):
            raise ValueError("intraday_clock_regressed")
        first = _prior_anchors(state, symbol, rows, held).get(code)
        if first and first["observed_at"] <= str(cutoff):
            anchors[code] = first
    return dict(symbol=symbol, revision=REVISION, anchors=anchors)


def _capture(root, symbol, rows, result, cutoff):
    """Commit verified evidence only. A second signal cannot create its own first."""
    pick = result.get("recommendation") or {}
    state = result.get("state") or {}
    held = result.get("sell_enabled") is True
    verified = _prior_anchors(state, symbol, rows, held)
    recorded = False
    writes = []
    for code in ("1B", "1S"):
        path = _state_path(root, symbol, code)
        if not path.exists() and code not in verified and pick.get("bsp_code") != code:
            continue
        old_state = _read_state(path)
        if old_state.get("as_of_time", "") > str(cutoff):
            raise ValueError("intraday_clock_regressed")
        old = _prior_anchors(old_state, symbol, rows, held).get(code)
        first = verified.get(code)
        if first and old and all(old.get(k) == first.get(k) for k in (
                "leg_start", "leg_end", "price", "start_price", "holding_key")):
            first = old
        elif first or pick.get("bsp_code") == code:
            buy = code == "1B"
            strength = pick.get("internal_divergence") or {}
            if not (first and result.get("symbol") == symbol and result.get("status") == "TRIGGERED"
                    and pick.get("bsp_code") == code and pick.get("side") == ("buy" if buy else "sell")
                    and (buy or (held and pick.get("holding_exit_only") and first.get("holding_key")))
                    and pick.get("target_level") == "L0" and strength.get("confirmed") is True
                    and strength.get("price_extended") is True
                    and first.get("direction") == ("down" if buy else "up")
                    and first.get("price") == pick.get("price") and first.get("leg_end") == pick.get("anchor_time")
                    and first.get("fractal_time") == pick.get("fractal_time")
                    and first.get("observed_at") == pick.get("confirmation_time") == result.get("as_of_time")
                    == rows[-1]["time"] == str(cutoff)):
                raise ValueError("unverified_intraday_first")
            recorded = True
        if first or old_state.get("anchors"):
            writes.append((path, dict(symbol=symbol, revision=REVISION, as_of_time=str(cutoff),
                                      anchors={code: first} if first else {})))
    for path, payload in writes:
        atomic_write_json(path, payload)
    return recorded


def _observe(job):
    root, symbol, cutoff = job[:3]
    ledger_path = job[3] if len(job) > 3 else None
    deadline = cutoff + timedelta(minutes=5)
    try:
        if not cutoff <= _clock() < deadline:
            return symbol, "expired", None, None
        rows = _market_rows(root, symbol, cutoff)
        now = _clock()
        if not cutoff <= now < deadline:
            return symbol, "expired", None, None
        ledger, _ = _load_ledger(ledger_path, now=now)
        held = can_scan_sell(symbol=symbol, ledger=ledger, bar_time=str(cutoff), now=now)
        previous = _previous(root, symbol, rows, cutoff, held)
        row = analyze_current_l0(symbol=symbol, rows=rows, previous=previous, ledger=ledger, now=now,
                                 work_dir=root / INTRADAY / "work" / symbol.replace(".", "_"))
        done = _clock()
        if not cutoff <= done < deadline:
            return symbol, "expired", None, None
        if held:
            final, _ = _load_ledger(ledger_path, now=done)
            if (ledger["ledger_revision"] != final["ledger_revision"]
                    or not can_scan_sell(symbol=symbol, ledger=final, bar_time=str(cutoff), now=done)):
                _drop_sell(row)
        recorded = _capture(root, symbol, rows, row, cutoff)
        snapshot = None
        if row.get("second_tracks") or row.get("current_sublevel_candidate"):
            snapshot = {k: row.get(k) for k in (
                "symbol", "status", "sell_enabled", "as_of_time",
                "second_tracks", "current_sublevel_candidate",
            )}
            if row.get("sell_enabled"):
                snapshot["_ledger"] = ledger["ledger_revision"]
        status = "confirmed" if recorded else "checked"
        if getattr(rows, "provenance", {}).get("aggregated_from") == "1M":
            status += "_from_1m"
        return symbol, status, watch_tier(row), snapshot
    except Exception as exc:
        reason = type(exc).__name__
        if str(exc) == "current_closed_bar_unavailable":
            reason = "current_closed_bar_unavailable"
        elif isinstance(exc, KlineValidationError):
            context = getattr(exc, "failure_context", {}) or {}
            if str(context.get("invalid_time", "")).endswith("T13:00:00"):
                reason = "invalid_1300"
        return symbol, "failed_" + reason, None, None


def _drop_sell(row):
    row["sell_enabled"] = False
    row["second_tracks"] = [t for t in row.get("second_tracks", []) if t["code"] != "2S"]
    if (row.get("current_sublevel_candidate") or {}).get("side") == "sell":
        row.pop("current_sublevel_candidate", None)
    if (row.get("recommendation") or {}).get("side") == "sell":
        row.update(status="HOLDING_CHANGED", recommendation=None)
    if row.get("state"):
        row["state"]["anchors"].pop("1S", None)


def _tracked(root, universe):
    # File names only schedule a check. Each pass validates the actual proof against the bars.
    symbols = set()
    for folder, code in (("state", "1B"), ("held_state", "1S")):
        for path in (root / INTRADAY / folder).glob("*.json"):
            state = _read_state(path)
            symbol = state.get("symbol")
            if (isinstance(symbol, str) and symbol in universe and state.get("revision") == REVISION
                    and path == _state_path(root, symbol, code)
                    and isinstance(state.get("anchors"), dict) and state["anchors"].get(code)):
                symbols.add(symbol)
    return symbols


def _held_symbols(path, universe, cutoff):
    if not path:
        return set()
    now = _clock()
    ledger, _ = _load_ledger(path, now=now)
    codes = {p["symbol"] for p in ledger["positions"]}
    return {s for s in universe if s[-6:] in codes
            and can_scan_sell(symbol=s, ledger=ledger, bar_time=str(cutoff), now=now)}


def _publish_local(root, day, cutoff, current, names, ledger_path, unavailable):
    from a_share_scanner.current_watch import write_second_watch

    now = _clock()
    ledger, _ = _load_ledger(ledger_path, now=now)
    valid = []
    for snapshot in current:
        row = dict(snapshot)
        if (row["as_of_time"] != str(cutoff) or now >= cutoff + timedelta(minutes=5)):
            unavailable += 1
            continue
        revision = row.pop("_ledger", None)
        if row["sell_enabled"] and (ledger["ledger_revision"] != revision
                or not can_scan_sell(symbol=row["symbol"], ledger=ledger, bar_time=str(cutoff), now=now)):
            _drop_sell(row)
        if row.get("second_tracks") or row.get("current_sublevel_candidate"):
            valid.append(dict(row, name=names.get(row["symbol"], "")))
    payload = dict(expected_bar_time=str(cutoff), generated_at=str(now),
                   unavailable_count=unavailable, results=valid)
    folder = root / INTRADAY / str(day)
    atomic_write_json(folder / "second_watch.json", payload)
    write_second_watch(payload, folder)
    return {code: sum(t["active"] and t["code"] == code for r in valid for t in r["second_tracks"])
            for code in ("2B", "2S")}


def _schedule(day):
    # 15:00 is a local follow-up only. The 16:00 job still evaluates the full close.
    return [datetime.combine(day, t) for t in _SESSION_ENDS]


def _session(root, day, calendar, report, ledger_path=None):
    source = root / DAILY / "current_universe.csv"
    if not source.exists():
        source = root / "var/a_share/daily_buy_universe.csv"
    stocks = list(load_universe_csv(source))
    symbols = [s.symbol for s in stocks]
    names = {s.symbol: getattr(s, "name", "") for s in stocks}
    universe = set(symbols)
    if not symbols or len(set(symbols)) != len(symbols):
        raise ValueError("invalid_intraday_pool")
    previous = expected_closed_5m(datetime.combine(day, datetime.min.time()), calendar)
    hint = _read_state(root / INTRADAY / "priority.json")
    priority = {}
    if hint.get("as_of") == str(previous) and isinstance(hint.get("tiers"), dict):
        for rank in TIER_NAMES:
            group = hint["tiers"].get(str(rank))
            if isinstance(group, list):
                for symbol in group:
                    if isinstance(symbol, str) and symbol in universe:
                        priority.setdefault(symbol, rank)
    following = _tracked(root, universe)
    queue = deque(s for s in symbols if s not in priority and s not in following)
    times = _schedule(day)
    rotations = sum(t.time() != _SESSION_ENDS[-1] for t in times)
    totals, seen, retry = Counter(), set(), deque()
    minute_batches = 0
    report("RUNNING", pool=len(symbols), priority=len(priority), unique_checked=0,
           watch_as_of=str(previous), watch_tiers=_grouped(priority), follow_queue=len(following))
    with ProcessPoolExecutor(max_workers=SHARDS) as pool:
        for i, cutoff in enumerate(times):
            due = cutoff + timedelta(seconds=15)
            if _clock() < due:
                time.sleep(max(0.0, (due - _clock()).total_seconds()))
            if not due <= _clock() < cutoff + timedelta(minutes=5):
                continue  # Never replay a missed close after sleep, lunch or a late launch.
            # A first's next close takes precedence even if it left the three watch tiers.
            held = _held_symbols(ledger_path, universe, cutoff)
            urgent = following | held
            close_only = cutoff.time() == _SESSION_ENDS[-1]
            count = 0 if close_only else min(
                ceil(len(queue) / (rotations - i)), ceil(len(symbols) / rotations))
            # Give up to one new, later observation to a transient failure. No same-bar retry.
            extra = [] if close_only else [retry.popleft() for _ in range(min(len(retry), SHARDS))]
            batch = sorted(urgent)
            if not close_only:
                batch.extend(sorted(priority.keys() - urgent, key=lambda s: (priority[s], s)))
                batch.extend(queue.popleft() for _ in range(count))
                batch.extend(extra)
            batch = list(dict.fromkeys(batch))
            current = Counter()
            refreshed = {}
            snapshots = []
            jobs = ((root, s, cutoff, ledger_path) for s in batch)
            for index, (symbol, status, rank, snapshot) in enumerate(pool.map(_observe, jobs), 1):
                if status.endswith("_from_1m"):
                    status = status.removesuffix("_from_1m")
                    minute_batches += 1
                current[status] += 1
                if status in {"checked", "confirmed"}:
                    seen.add(symbol)
                    if snapshot:
                        snapshots.append(snapshot)
                    if snapshot and (
                            any(t["active"] for t in snapshot.get("second_tracks") or [])
                            or snapshot.get("current_sublevel_candidate")):
                        following.add(symbol)
                    else:
                        following.discard(symbol)
                    if type(rank) is int and rank in TIER_NAMES:
                        priority[symbol] = refreshed[symbol] = rank
                    else:
                        priority.pop(symbol, None)
                elif symbol not in urgent and symbol not in priority and symbol not in extra:
                    retry.append(symbol)
                # Publish the existing trackers before slow rotating symbols. The
                # final pass adds fresh firsts without re-running any decisions.
                if index == len(urgent) and index < len(batch):
                    unavailable = sum(n for k, n in current.items() if k not in {"checked", "confirmed"})
                    _publish_local(root, day, cutoff, snapshots, names, ledger_path, unavailable)
            unavailable = sum(n for k, n in current.items() if k not in {"checked", "confirmed"})
            counts = _publish_local(root, day, cutoff, snapshots, names, ledger_path, unavailable)
            totals.update(current)
            report("RUNNING", last_closed=str(cutoff), last_counts=dict(current), totals=dict(totals),
                   verified_minute_batches=minute_batches,
                   unique_checked=len(seen), priority=len(priority),
                   watch_as_of=str(cutoff), watch_tiers=_grouped(refreshed),
                   second_active=counts, follow_queue=len(following))
    report("COMPLETE" if seen else "NO_CURRENT_DATA", unobserved=len(symbols) - len(seen))
    return bool(seen)


def worker(run_dir: Path):
    request = _read(run_dir / "request.json")
    own = _authorize(run_dir, request)
    receipt = dict(run_id=request["run_id"], trade_date=request["trade_date"], stock_revision=REVISION,
                   bundle_id=request["bundle_id"], worker=own, started_at=str(_clock()))

    def report(status, **fields):
        receipt.update(status=status, updated_at=str(_clock()), **fields)
        atomic_write_json(run_dir / "run_receipt.json", receipt)

    try:
        bundle = verify_bundle(CODE, request["manifest_path"], expected_id=request["bundle_id"])
        root = Path(bundle["source_origin"]).resolve()
        day = _clock().date()
        if (request.get("stock_revision") != REVISION or request.get("purpose") != "intraday" or str(CODE) != request["bundle_root"]
                or request["trade_date"] != str(day) or run_dir != root / INTRADAY / str(day)):
            raise ValueError("invalid_intraday_context")
        calendar = TradingCalendar(CODE / CALENDAR)
        calendar.require_open(day)
        configured = _read(CODE / "rust_core/config/a_share_daily_scanner.json").get("position_ledger_path")
        ledger_path = (root / configured).resolve() if configured else None
        with RunLock(root / INTRADAY / ".monitor.lock"):
            prepare_diagnostics(run_dir)
            if not _session(root, day, calendar, report, ledger_path):
                return 2
            expire_intraday(root, _clock())
            return 0
    except Exception as error:
        report("FAILED", error_type=type(error).__name__)
        return 2


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1].startswith("-"):
        raise SystemExit(2)
    raise SystemExit(worker(Path(sys.argv[1]).resolve()))
