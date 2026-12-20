"""Observe each newly proven close of one local OHLCV file; never publish or trade."""
from __future__ import annotations

import hashlib
import json
import time
from contextlib import closing, nullcontext
from copy import copy
from pathlib import Path

from audit.replay_bsp_online_prefixes import iter_l0_prefix_journal
from chan_bsp.online import third_class_forming_context, third_class_watch_evidence
from chan_bsp.online.journal import atomic_write_state
from chan_bsp.online.predictive_observation_view import RULES_REVISION as VISIBLE_REVISION
from chan_recursive_engine.production_api import sidepath_algorithm_revision
from chan_recursive_engine.signals.nested_bsp import capture_nested_macd
from chan_recursive_engine.signals.nested_live_journal import NestedLiveJournal
from mt5_sync_support.closed_bars import kline_close_time
from nested_predictive_replay import RULES_REVISION as PREDICTIVE_REVISION
from nested_predictive_replay import PredictiveReplay, predictive_clock
from shadow_replay_output import isolated_path


BASE_LEVEL = "1M"
PROGRESS_NAME = "file_shadow_progress.json"
SCHEMA = "nested_file_shadow_watch_v1"


def prepare_file_shadow_output(output, klines, published_root):
    output = isolated_path(output, published_root)
    if Path(klines).resolve().is_relative_to(output):
        raise ValueError("the watch output must not contain the K-line source")
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()) and not (output / PROGRESS_NAME).is_file():
        raise ValueError("the nonempty output is not a bound file shadow watch")
    for name in (PROGRESS_NAME, "runner.lock", "journal", "frozen_closed_klines.json",
                 "predictive_window", "predictive_visible_shadow"):
        path = output / name
        if path.is_symlink() or not path.resolve().is_relative_to(output):
            raise ValueError("file shadow artifacts must stay inside their output directory")
    return output


def _file_revision(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def _binding(args, output, mt5_feed=None):
    binding = {
        "input_path": str(args.klines), "output_path": str(output),
        "symbol": args.symbol, "base_level": BASE_LEVEL,
        "warmup_bars": args.warmup_bars, "direction_policy": args.direction_policy,
        "contraction_bars": args.predictive_contraction_bars,
        "algorithm_revision": sidepath_algorithm_revision(),
        "predictive_revision": PREDICTIVE_REVISION, "visible_revision": VISIBLE_REVISION,
        "third_watch_source_revisions": [
            _file_revision(module.__file__)
            for module in (third_class_forming_context, third_class_watch_evidence)
        ],
        "runner_path": str(args.rust_bin), "runner_revision": _file_revision(args.rust_bin),
    }
    if mt5_feed is not None:
        binding["mt5_close_feed"] = mt5_feed.binding
    return binding


def _load_progress(path, binding):
    if path.exists():
        value = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(value, dict) or value.get("schema") != SCHEMA
            or value.get("binding") != binding
            or not {"warmup_start", "warmup_prefix", "committed", "intent"} <= value.keys()):
            raise ValueError("file_shadow_output_binding_mismatch")
        return value
    if any(entry.name != "runner.lock" for entry in path.parent.iterdir()):
        raise ValueError("the nonempty output is not a bound file shadow watch")
    value = {
        "schema": SCHEMA, "binding": binding, "warmup_start": None, "warmup_prefix": None,
        "committed": None, "intent": None,
    }
    atomic_write_state(path, value)
    return value


def _bar_mark(closed, count, digest):
    if type(count) is not int or not 1 <= count <= len(closed):
        raise ValueError("file_shadow_proven_prefix_disappeared_or_rolled_back")
    latest = closed[count - 1]
    return {
        "bar_count": count, "bar_open_time": latest["time"],
        "market_close_time": kline_close_time(latest, base_level=BASE_LEVEL).strftime("%Y-%m-%d %H:%M:%S"),
        "ohlcv_revision": digest(closed[:count]),
    }


def _clock(mark, l0_revision, algorithm_revision, source_revision):
    return predictive_clock(
        mark["bar_open_time"], mark["market_close_time"],
        source_revision({"l0_revision": l0_revision}, mark["ohlcv_revision"]),
        algorithm_revision, BASE_LEVEL,
    )


def _verify_record(record, closed, *, count, algorithm, digest, source_revision):
    mark = _bar_mark(closed, count, digest)
    if record["prefix"] != mark:
        raise ValueError("file_shadow_committed_or_intended_ohlcv_changed")
    if record["clock"] != _clock(mark, record["l0_revision"], algorithm, source_revision):
        raise ValueError("file_shadow_progress_clock_mismatch")


def _fixed_rows(rows, progress, path, *, digest, source_revision):
    """Validate committed OHLCV and the in-flight close before opening either ledger."""
    warmup = progress["binding"]["warmup_bars"]
    start = progress["warmup_start"]
    committed, intent = progress["committed"], progress["intent"]
    algorithm = progress["binding"]["algorithm_revision"]
    if start is None:
        if any(value is not None for value in (progress["warmup_prefix"], committed, intent)):
            raise ValueError("file_shadow_warmup_binding_missing")
        if len(rows) <= warmup:
            return []
        rows = rows[-(warmup + 1):]
        start = rows[0]["time"]
        progress.update(warmup_start=start, warmup_prefix=_bar_mark(rows[:-1], warmup, digest))
        atomic_write_state(path, progress)
    else:
        offset = next((i for i, row in enumerate(rows) if row["time"] == start), None)
        if offset is None:
            raise ValueError("file_shadow_fixed_warmup_start_disappeared")
        rows = rows[offset:]

    # Strictly later timestamps have already been checked by the file reader.
    # The last row is proof only; its prices never enter either ledger's input.
    closed = rows[:-1]
    if committed is None:
        if progress["warmup_prefix"] != _bar_mark(closed, warmup, digest):
            raise ValueError("file_shadow_initial_warmup_ohlcv_changed")
        next_count = warmup
    else:
        count = committed["prefix"]["bar_count"]
        if type(count) is not int or count < warmup:
            raise ValueError("file_shadow_committed_count_invalid")
        _verify_record(committed, closed, count=count, algorithm=algorithm,
                       digest=digest, source_revision=source_revision)
        next_count = count + 1
    if intent is not None:
        _verify_record(intent, closed, count=next_count, algorithm=algorithm,
                       digest=digest, source_revision=source_revision)
    return rows


def _consume_batch(args, output, path, progress, rows, *, context, process_prefix,
                   digest, source_revision, now, read_at, restarting, packet=None, chart=None):
    closed = rows[:-1]
    committed = progress["committed"]
    first = committed["prefix"]["bar_count"] + 1 if committed else args.warmup_bars
    if first > len(closed):
        return
    if _file_revision(args.rust_bin) != progress["binding"]["runner_revision"]:
        raise ValueError("file_shadow_rust_runner_changed_during_watch")
    journal, predictive, structure_cache = context
    algorithm = progress["binding"]["algorithm_revision"]
    # Seed Rust from the original warmup start, but ask for snapshots only
    # from the next uncommitted bar. All closes discovered by this poll follow.
    with closing(iter_l0_prefix_journal(
        runner=args.rust_bin, rows=closed, warmup_count=first, replay_bars=len(closed) - first,
        base_level=BASE_LEVEL, input_path=output / "frozen_closed_klines.json",
    )) as prefixes:
        for count, prefix in enumerate(prefixes, first):
            mark = _bar_mark(closed, count, digest)
            terminal = prefix.get("terminal_source")
            if (prefix["prefix_bar_count"] != count or prefix["closed_bar_time"] != mark["market_close_time"]
                or not isinstance(terminal, dict) or terminal.get("schema_version") != 1
                or terminal.get("as_of_bar_time") != mark["bar_open_time"]
                or terminal.get("as_of_close_time") != mark["market_close_time"]):
                raise ValueError("file_shadow_rust_prefix_or_terminal_clock_mismatch")
            if sidepath_algorithm_revision() != algorithm:
                raise ValueError("file_shadow_rules_changed_during_watch")
            l0_revision = prefix["l0_revision"]
            frame_binding = {
                "prefix": mark, "l0_revision": l0_revision, "terminal_revision": digest(terminal),
                "clock": _clock(mark, l0_revision, algorithm, source_revision),
            }
            intent = progress["intent"]
            retrying_intent = intent is not None
            if intent is not None:
                if any(intent.get(key) != value for key, value in frame_binding.items()):
                    raise ValueError("file_shadow_retried_prefix_does_not_match_intent")
            else:
                receipt = {
                    "receipt_kind": (
                        "initial_warmup" if count == args.warmup_bars else
                        "restart_backfill" if restarting else
                        "batch_backfill" if first < len(closed) else "single_append_observed"
                    ),
                    "read_at_utc": read_at,
                    "first_process_started_at_utc": now(),
                    "market_close_time": mark["market_close_time"],
                    "proof_bar_open_time": rows[count]["time"],
                    "historical_delivery_claimed": False,
                }
                if packet is not None:
                    receipt["mt5_close_feed"] = packet
                intent = progress["intent"] = {**frame_binding, "receipt": receipt}
                atomic_write_state(path, progress)

            receipt = intent["receipt"]
            process_prefix(
                args, output, journal, prefix, closed[:count],
                capture=capture_nested_macd, predictive=predictive, lookback_bars=count,
                prefix_received_at=receipt["read_at_utc"], bars_revision=mark["ohlcv_revision"],
                file_receipt=receipt, structure_cache=structure_cache,
            )
            # The shared step returns only after both shadow ledgers, their
            # local events/outbox, and the per-close views have been persisted.
            progress.update(committed={**intent, "committed_at_utc": now()}, intent=None)
            atomic_write_state(path, progress)
            if chart is not None:
                chart.commit(progress["committed"], closed[count - 1], predictive, recovered=retrying_intent)
            print(json.dumps({
                "mode": "file_shadow_watch", "frame": count - args.warmup_bars + 1,
                "market_close_time": mark["market_close_time"], "receipt_kind": receipt["receipt_kind"],
                "read_at_utc": receipt["read_at_utc"], "committed_at_utc": progress["committed"]["committed_at_utc"],
                "execution_enabled": False,
            }), flush=True)


def run_file_shadow(args, output, *, process_prefix, read_klines, digest, source_revision, now, mt5_feed=None):
    """Run under the caller's runner_lock, without its ordinary/live error publisher."""
    args = copy(args)
    args.klines = mt5_feed.feed_path if mt5_feed is not None else args.klines.resolve()
    args.rust_bin = args.rust_bin.resolve()
    path = output / PROGRESS_NAME
    restarting = path.exists()
    progress = _load_progress(path, _binding(args, output, mt5_feed))
    chart = None
    if mt5_feed is not None:
        from mt5_close_feed import verified_feed_prefix
        from mt5_close_shadow import Mt5CloseShadow

        chart = Mt5CloseShadow(output, mt5_feed, warmup_count=args.warmup_bars, digest=digest, now=now)
        if progress["warmup_start"] is not None and "mt5_close_verified_feed" not in progress:
            raise ValueError("mt5_close_verified_feed_binding_missing")
    predictive = PredictiveReplay(
        output, symbol=args.symbol, base_level=BASE_LEVEL, visible_shadow=True, file_shadow=True,
        contraction_bars=args.predictive_contraction_bars,
    )
    context = (NestedLiveJournal(output / "journal"), predictive, {})
    cycle = 0
    resume_pending = True
    while True:
        started = time.perf_counter()
        packet = None
        ready = False
        try:
            if mt5_feed is None:
                rows = read_klines(args.klines, growing=True)
            else:
                rows, packet = mt5_feed.read()
        except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
            if isinstance(exc, json.JSONDecodeError) or (chart is not None and isinstance(exc, UnicodeDecodeError)):
                reason = "input_json_not_ready"
            elif isinstance(exc, FileNotFoundError):
                reason = "input_file_missing"
            elif getattr(exc, "winerror", None) in (32, 33):
                reason = "input_file_sharing_conflict"
            else:
                raise
            print(json.dumps({
                "mode": "file_shadow_watch", "status": "waiting", "reason": reason,
                "detail": str(exc), "execution_enabled": False,
            }), flush=True)
        else:
            ready = True
            read_at = now()
            with mt5_feed.chart_writer() if chart is not None else nullcontext():
                if chart is not None:
                    previous = progress.get("mt5_close_verified_feed")
                    verified = verified_feed_prefix(rows, packet, previous, digest)
                    if verified != previous:
                        progress["mt5_close_verified_feed"] = verified
                        atomic_write_state(path, progress)
                rows = _fixed_rows(rows, progress, path, digest=digest, source_revision=source_revision)
                if rows:
                    if resume_pending:
                        predictive.resume_file_watch(
                            (progress["committed"] or {}).get("clock"),
                            (progress["intent"] or {}).get("clock"),
                        )
                    if chart is not None:
                        chart.reconcile(progress["committed"], rows[:-1], predictive)
                    _consume_batch(
                        args, output, path, progress, rows, context=context, process_prefix=process_prefix,
                        digest=digest, source_revision=source_revision, now=now, read_at=read_at,
                        restarting=restarting and resume_pending, packet=packet, chart=chart,
                    )
                    resume_pending = False
                elif chart is not None:
                    chart.reconcile(progress["committed"], (), predictive)
                    print(json.dumps({
                        "mode": "file_shadow_watch", "status": "waiting",
                        "reason": "mt5_close_warmup_waiting", "execution_enabled": False,
                    }), flush=True)
        # Finite MT5 test/poll runs count a wait as a poll; preserve the
        # ordinary file watch's existing count of successfully read inputs.
        if ready or mt5_feed is not None:
            cycle += 1
            if args.cycles and cycle >= args.cycles:
                return
        time.sleep(max(0.1, args.interval - (time.perf_counter() - started)))
