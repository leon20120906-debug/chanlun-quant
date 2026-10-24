"""Evolving nested BSP observation; raw-bar replay and read-only MT5 polling."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import math
import os
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for part in (ROOT / "delivery/src", ROOT / "rust_core/src", ROOT / "scripts"):
    sys.path.insert(0, str(part))
os.environ.setdefault("CHAN_L0_RULESET", "ver9")
os.environ.setdefault("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
from chan_recursive_engine.production_api import (
    analyze_nested_live, build_authoritative_sidepath_outcome,
    sidepath_algorithm_revision, validate_l0_to_l4_sidepath_bundle,
)
from chan_recursive_engine.signals.nested_live_journal import NestedLiveJournal
from mt5_sync_support.closed_bars import select_proven_closed_rows, kline_close_time, parse_kline_open_time
from mt5_sync_support.runtime import run_rust_l0
from nested_live_report import render_report


@contextmanager
def runner_lock(output):
    # OS advisory lock is released on process death; no stale PID-file bypass.
    with (output / "runner.lock").open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"1")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Another observer already owns this output directory") from exc
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return "sha256:" + hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def atomic_json(path, data):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    os.replace(tmp, path)


def read_klines(path):
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
    else:
        rows = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(rows, dict):
            rows = rows.get("rows", rows.get("klines", rows.get("data")))
    return normalize_rows(rows)


def normalize_rows(rows):
    if not isinstance(rows, list) or len(rows) < 2:
        raise ValueError("At least two ordered OHLC rows are required")
    out = []
    previous = None
    for row in rows:
        stamp = parse_kline_open_time(row.get("time"))
        if previous is not None and stamp <= previous:
            raise ValueError("OHLC timestamps must be strictly increasing")
        previous = stamp
        item = {"time": stamp.strftime("%Y-%m-%d %H:%M:%S")}
        for key in ("open", "high", "low", "close", "volume"):
            item[key] = float(row.get(key, 0))
            if not math.isfinite(item[key]):
                raise ValueError("OHLC fields must be finite")
        if item["low"] > min(item["open"], item["close"]) or item["high"] < max(item["open"], item["close"]) or item["low"] > item["high"]:
            raise ValueError("Invalid OHLC price range")
        out.append(item)
    return out


def read_mt5(symbol, count, broker_offset=None):
    # Reads only. No orders, publication, subscriptions or terminal file writes.
    import MetaTrader5 as mt5
    if not mt5.initialize():
        raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
    try:
        rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M1, 0, count)
        tick = mt5.symbol_info_tick(symbol)
        if rates is None or len(rates) < 2 or tick is None:
            raise RuntimeError(f"MT5 market data unavailable: {mt5.last_error()}")
        rows = [{"time": datetime.fromtimestamp(int(r["time"]), timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                 **{k: float(r[k]) for k in ("open", "high", "low", "close")},
                 "volume": float(r["tick_volume"])} for r in rates]
        epoch = float(tick.time_msc) / 1000 if tick.time_msc else float(tick.time)
        # MT5 charts use bid OHLC. Preserve the same price basis for invalidation.
        quote = {"symbol": symbol, "price": float(tick.bid),
                 "market_time": datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                 "observed_at": now(), "price_basis": "bid", "broker_utc_offset_minutes": broker_offset}
        if broker_offset is not None:
            quote["source_tick_epoch"] = epoch - broker_offset * 60
        return normalize_rows(rows), quote
    finally:
        mt5.shutdown()


def validate_quote(quote, *, symbol, observed_at, max_age, broker_offset=None):
    if not isinstance(quote, dict) or quote.get("symbol") != symbol:
        raise ValueError("Quote symbol does not match structure")
    price = float(quote["price"])
    if not math.isfinite(price) or price <= 0:
        raise ValueError("Quote price must be finite and positive")
    received = datetime.fromisoformat(quote["observed_at"].replace("Z", "+00:00"))
    if received.tzinfo is None:
        raise ValueError("Quote observed_at needs an explicit UTC offset")
    observation = datetime.fromisoformat(observed_at)
    receipt_age = (observation - received).total_seconds()
    market = parse_kline_open_time(quote["market_time"])
    source_epoch = quote.get("source_tick_epoch")
    if source_epoch is None and broker_offset is not None:
        source_epoch = market.replace(tzinfo=timezone.utc).timestamp() - broker_offset * 60
    if source_epoch is not None and not math.isfinite(float(source_epoch)):
        raise ValueError("Source tick epoch must be finite")
    source_age = observation.timestamp() - float(source_epoch) if source_epoch is not None else None
    if receipt_age < -2 or source_age is not None and source_age < -2:
        raise ValueError("Quote is from the future")
    age = max(receipt_age, source_age) if source_age is not None else receipt_age
    return price, source_age is not None and age <= max_age, age



def build_bundle(segments, symbol):
    outcome = build_authoritative_sidepath_outcome(segments, symbol=symbol, base_level="1M", force_full=True)
    bundle = outcome["bundle"]
    contract = validate_l0_to_l4_sidepath_bundle(bundle)
    return bundle, contract


def check_bundle(bundle):
    if bundle.get("manifest", {}).get("algorithm_revision") != sidepath_algorithm_revision():
        raise ValueError("Bundle algorithm revision differs from current V24")
    return validate_l0_to_l4_sidepath_bundle(bundle)


def observe(bundle, rows, *, output, journal, market_time, price, mode, revision,
            policy, freshness, contract, source, elapsed=0, terminal_source=None):
    analysis_started = time.perf_counter()
    observation = analyze_nested_live(bundle, klines=rows, observed_at=now(), market_time=market_time,
        current_price=price, direction_policy=policy, mode=mode, source_revision=revision,
        terminal_source=terminal_source)
    analysis_elapsed = time.perf_counter() - analysis_started
    freshness = dict(freshness)
    if freshness.get("reason") == "quote_and_closed_bar_clock_check":
        output_age = float(freshness.get("quote_age_seconds") or 0) + analysis_elapsed
        output_close_lag = float(freshness.get("closed_bar_lag_seconds") or 0) + analysis_elapsed
        freshness.update(quote_age_at_output_seconds=output_age, closed_bar_lag_at_output_seconds=output_close_lag)
        freshness["passed"] = bool(freshness.get("passed") and
            output_age <= float(freshness.get("max_quote_age_seconds", 30)) and output_close_lag <= 120)
    observation["input"] = {**source, "freshness": freshness, "contract_passed": bool(contract.get("passed")),
        "contract_errors": contract.get("errors", []), "algorithm_revision": sidepath_algorithm_revision(),
        "structure_compute_seconds": elapsed, "analysis_compute_seconds": analysis_elapsed,
        "analysis_finished_at": now(), "time_domain": "broker_wall_clock; observed_at_is_UTC"}
    if not contract.get("passed") or freshness.get("reason") == "quote_and_closed_bar_clock_check" and not freshness.get("passed"):
        observation["quality_blocked"] = True
    for h in observation.get("hypotheses", []):
        h["execution_enabled"] = False
        if mode != "live_observation" or not freshness.get("passed") or observation.get("quality_blocked"):
            h["operation_eligible"] = False
            h.setdefault("missing_evidence", []).append("fresh_live_evidence_required")
    state, events = journal.observe(observation)
    for h in observation.get("hypotheses", []):
        recorded = state.get("hypotheses", {}).get(h["id"], {})
        h["structure_operation_eligible"] = h.get("operation_eligible", False)
        h["operation_eligible"] = bool(recorded.get("operation_eligible", False))
        h["journal_status"] = recorded.get("trigger_classification") or recorded.get("lifecycle", recorded.get("stage"))
        h["journal_lifecycle"] = recorded.get("lifecycle")
        h["frozen_invalidation"] = recorded.get("frozen_invalidation")
        h["frozen_local_invalidation"] = recorded.get("frozen_local_invalidation")
        h["recorded_trigger_price"] = recorded.get("trigger_price")
        h["recorded_triggered_at"] = recorded.get("triggered_at")
    atomic_json(output / "current.json", {"observation": observation, "state": state, "events": events})
    if (output / "error.json").exists():
        atomic_json(output / "error.json", {"resolved_at": now(), "status": "observation_resumed"})
    # The append-only journal is authoritative; the HTML is a replaceable view.
    frames_path = output / "frames.jsonl"
    with frames_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"observation": observation, "state": state, "events": events}, ensure_ascii=False, allow_nan=False) + "\n")
    (output / "report.html").write_text(render_report(output), encoding="utf-8")
    return observation, state, events


def recover_frame_tail(output):
    path = output / "frames.jsonl"
    if not path.exists() or path.stat().st_size == 0:
        return
    with path.open("r+b") as handle:
        handle.seek(-1, os.SEEK_END)
        if handle.read(1) == b"\n":
            return
        handle.seek(0)
        data = handle.read()
        boundary = data.rfind(b"\n") + 1
        tail = data[boundary:]
        try:
            json.loads(tail)
        except (ValueError, UnicodeDecodeError):
            quarantine = output / ("frames.incomplete." + str(time.time_ns()) + ".bin")
            quarantine.write_bytes(tail)
            handle.seek(boundary)
            handle.truncate()
        else:
            handle.seek(0, os.SEEK_END)
            handle.write(b"\n")
        handle.flush()
        os.fsync(handle.fileno())


def run_replay(args, output, journal):
    from audit.replay_bsp_online_prefixes import iter_l0_prefix_journal
    rows = read_klines(args.klines)
    closed = select_proven_closed_rows(rows, base_level="1M")
    count = args.warmup_bars + args.replay_bars
    if len(closed) < count:
        raise ValueError(f"Need {count} proven closed bars, got {len(closed)}")
    closed = closed[-count:]
    total = 0
    for prefix in iter_l0_prefix_journal(runner=args.rust_bin, rows=closed,
            warmup_count=args.warmup_bars, replay_bars=args.replay_bars, base_level="1M",
            input_path=output / "frozen_closed_klines.json"):
        started = time.perf_counter()
        n = prefix["prefix_bar_count"]
        visible = closed[:n]
        bundle, contract = build_bundle(prefix["segments"], args.symbol)
        elapsed = time.perf_counter() - started
        observation, state, events = observe(bundle, visible, output=output, journal=journal,
            market_time=prefix["closed_bar_time"], price=visible[-1]["close"], mode="raw_bar_prefix_replay",
            revision=digest({"l0": prefix["l0_revision"], "bars": digest(visible)}), policy=args.direction_policy,
            freshness={"passed": False, "reason": "historical_reconstruction_not_live"}, contract=contract,
            source={"path": str(args.klines.resolve()), "prefix_bar_count": n, "lookback_bars": len(closed),
                "closure_proof": "later_source_bar_exists", "replay_clock": prefix["closed_bar_time"],
                "historical_known_at_claimed": False, "l0_rebuilt_per_prefix": True}, elapsed=elapsed,
            terminal_source=prefix.get("terminal_source"))
        total += 1
        print(json.dumps({"frame": total, "market_time": observation["market_time"],
            "hypotheses": len(observation["hypotheses"]), "quality_blocked": observation["quality_blocked"],
            "compute_seconds": round(elapsed, 3)}, ensure_ascii=False), flush=True)
    atomic_json(output / "verification.json", {"mode": "raw_bar_prefix_replay", "frames": total,
        "expected_frames": args.replay_bars + 1, "algorithm_revision": sidepath_algorithm_revision(),
        "historical_known_at_claimed": False, "execution_enabled": False})


def run_live(args, output, journal):
    previous_revision = None
    bundle = None
    terminal_source = None
    contract = None
    completed = 0
    while True:
        started = time.perf_counter()
        quote = None
        if args.mt5_symbol:
            rows, quote = read_mt5(args.mt5_symbol, args.lookback_bars + 1, args.broker_utc_offset_minutes)
        else:
            rows = read_klines(args.klines) if args.klines else []
        if args.quote:
            quote = json.loads(args.quote.read_text(encoding="utf-8-sig"))
        closed = select_proven_closed_rows(rows, base_level="1M")[-args.lookback_bars:] if rows else []
        if args.bundle:
            raw = args.bundle.read_bytes()
            revision = "sha256:" + hashlib.sha256(raw).hexdigest()
            if revision != previous_revision:
                bundle = json.loads(raw.decode("utf-8-sig"))
                contract = check_bundle(bundle)
                terminal_source = bundle.get("terminal_source")
        else:
            revision = digest(closed)
            if revision != previous_revision:
                data = run_rust_l0(closed, output / "current_closed_klines.csv", str(args.rust_bin), timeout_seconds=args.timeout)
                bundle, contract = build_bundle(data["segments"], args.symbol)
                terminal_source = data.get("terminal_source")
        if bundle is None:
            raise ValueError("Structure input is required")
        symbol = str(bundle.get("symbol", args.symbol))
        market_time = kline_close_time(closed[-1], base_level="1M").strftime("%Y-%m-%d %H:%M:%S") if closed else None
        price = closed[-1]["close"] if closed else None
        if args.bundle and price is None:
            reference_rows = bundle.get("watch_segments_by_level", {}).get("L0", []) or bundle.get("levels", {}).get("L0", {}).get("segments", [])
            if not reference_rows:
                raise ValueError("Snapshot has no L0 reference price")
            reference = max(reference_rows, key=lambda row: parse_kline_open_time(row["t2"]))
            price, market_time = float(reference["p2"]), str(reference["t2"])
        fresh = {"passed": False, "reason": "no_timestamped_quote"}
        if quote:
            price, ok, age = validate_quote(quote, symbol=symbol, observed_at=now(), max_age=args.max_quote_age, broker_offset=args.broker_utc_offset_minutes)
            market_time = quote["market_time"]
            close_lag = (parse_kline_open_time(market_time) - kline_close_time(closed[-1], base_level="1M")).total_seconds() if closed else None
            fresh = {"passed": bool(ok and close_lag is not None and 0 <= close_lag <= 120 and (not args.mt5_symbol or args.broker_utc_offset_minutes is not None)),
                     "quote_age_seconds": age, "max_quote_age_seconds": args.max_quote_age, "closed_bar_lag_seconds": close_lag,
                     "broker_utc_offset_minutes": args.broker_utc_offset_minutes,
                     "reason": "quote_and_closed_bar_clock_check"}
        mode = "snapshot_review" if args.bundle else "live_observation"
        obs, _, events = observe(bundle, closed, output=output, journal=journal, market_time=market_time,
            price=price, mode=mode, revision=revision, policy=args.direction_policy, freshness=fresh,
            contract=contract, source={"path": str(args.bundle or args.klines or "MT5:" + args.mt5_symbol),
                "lookback_bars": len(closed), "closure_proof": "later_source_bar_exists",
                "price_basis": (quote or {}).get("price_basis", "source_ohlc"),
                "structure_recomputed": previous_revision != revision,
                "terminal_source_available": terminal_source is not None}, elapsed=time.perf_counter() - started,
            terminal_source=terminal_source)
        previous_revision = revision
        completed += 1
        print(json.dumps({"cycle": completed, "market_time": obs["market_time"],
            "hypotheses": len(obs["hypotheses"]), "events": len(events), "freshness": obs["input"]["freshness"],
            "analysis_seconds": obs["input"]["analysis_compute_seconds"],
            "report": str((output / "report.html").resolve())}, ensure_ascii=False), flush=True)
        if not args.watch or (args.cycles and completed >= args.cycles):
            return
        time.sleep(max(0.1, args.interval - (time.perf_counter() - started)))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--klines", type=Path, help="CSV/JSON raw OHLC, newest row is excluded until a later row exists")
    source.add_argument("--mt5-symbol", help="Read-only MT5 M1 feed")
    source.add_argument("--bundle", type=Path, help="Snapshot review only; never live eligible")
    p.add_argument("--quote", type=Path, help="JSON symbol,price,market_time,observed_at; same broker clock as OHLC")
    p.add_argument("--symbol", default="XAUUSD")
    p.add_argument("--broker-utc-offset-minutes", type=int, help="Explicit broker wall clock offset; absent MT5 age remains unverified")
    p.add_argument("--output", type=Path, default=ROOT / "var/nested_live")
    p.add_argument("--rust-bin", type=Path, default=ROOT / "rust_core/target/release/seg_runner.exe")
    p.add_argument("--direction-policy", choices=["with_trend", "allow_reversal", "annotate_only"], default="with_trend")
    p.add_argument("--replay-bars", type=int, default=0)
    p.add_argument("--warmup-bars", type=int, default=10000)
    p.add_argument("--lookback-bars", type=int, default=12000)
    p.add_argument("--watch", action="store_true")
    p.add_argument("--interval", type=float, default=5)
    p.add_argument("--cycles", type=int, default=0, help="0 means continuous when --watch")
    p.add_argument("--max-quote-age", type=float, default=30)
    p.add_argument("--timeout", type=int, default=120)
    args = p.parse_args()
    if args.mt5_symbol:
        args.symbol = args.mt5_symbol
    if args.replay_bars < 0 or args.warmup_bars < 100 or args.lookback_bars < 100 or args.cycles < 0 or args.interval <= 0 or args.max_quote_age <= 0:
        p.error("Invalid replay/window/polling values")
    if args.broker_utc_offset_minutes is not None and not -840 <= args.broker_utc_offset_minutes <= 840:
        p.error("Broker offset outside valid timezone range")
    if args.replay_bars and (not args.klines or args.watch or args.quote):
        p.error("Raw-bar replay requires --klines and cannot mix watch/quote")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    journal = NestedLiveJournal(output / "journal")
    with runner_lock(output):
        recover_frame_tail(output)
        try:
            if args.replay_bars:
                run_replay(args, output, journal)
            else:
                run_live(args, output, journal)
        except KeyboardInterrupt:
            print("Observation stopped; journal retained.")
        except Exception as exc:
            fault = {"observed_at": now(), "error": str(exc), "execution_enabled": False}
            atomic_json(output / "error.json", fault)
            if (output / "current.json").exists():
                current = json.loads((output / "current.json").read_text(encoding="utf-8"))
                observation = current["observation"]
                observation.update(observed_at=now(), quality_blocked=True, hypotheses=[])
                observation.setdefault("diagnostics", {})["runtime_error"] = str(exc)
                try:
                    state, events = journal.observe(observation)
                    current.update(observation=observation, state=state, events=events)
                    atomic_json(output / "current.json", current)
                    with (output / "frames.jsonl").open("a", encoding="utf-8") as f:
                        f.write(json.dumps(current, ensure_ascii=False) + "\n")
                    (output / "report.html").write_text(render_report(output), encoding="utf-8")
                except Exception as journal_error:
                    fault["journal_error"] = str(journal_error)
                    atomic_json(output / "error.json", fault)
            raise



if __name__ == "__main__":
    main()
