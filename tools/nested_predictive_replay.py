"""Consume closed-prefix evidence from the nested replay under its runner lock."""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from chan_bsp.online.journal import atomic_write_state
from chan_bsp.online.predictive_prefix import PredictiveMacdPrefix
from chan_bsp.online.predictive_window import PredictiveWindowObserver
from chan_bsp.online.predictive_window_evidence import RULES_REVISION, build_predictive_window_evidence
from mt5_sync_support.closed_bars import parse_kline_open_time, period_delta


_VISIBLE_NOTICE_SCHEMA = "predictive_visible_shadow_notice_v1"
_VISIBLE_NOTICE_ACTIONS = {
    "FORECAST_SHADOW_NOTICE": "observe_forecast",
    "LOCAL_TIMING_SHADOW_NOTICE": "observe_local_timing",
    "LOCAL_TIMING_REVISION_SHADOW_NOTICE": "revise_local_timing_anchor",
}
_TIMING_REVISION_FIELDS = {
    "original_notice_id",
    "replaces_event_id",
    "previous_anchor",
    "anchor",
    "previous_anchor_broken_at",
    "revision_no",
    "notification_key",
    "original_notification_key",
}


def _visible_notice_envelope(event):
    """Build the local, user-visible record for one shadow notice."""
    event_id = event.get("event_id")
    event_type = event.get("event_type")
    if not isinstance(event_id, str) or not re.fullmatch(r"vsh_[a-f0-9]{32}", event_id):
        raise ValueError("visible_shadow_notice_event_id_invalid")
    if event_type not in _VISIBLE_NOTICE_ACTIONS:
        raise ValueError("visible_shadow_notice_event_type_invalid")
    if event.get("mode") != "shadow" or event.get("execution_allowed") is not False:
        raise ValueError("visible_shadow_notice_permission_invalid")
    if event_type == "LOCAL_TIMING_REVISION_SHADOW_NOTICE":
        missing = sorted(_TIMING_REVISION_FIELDS - set(event))
        if missing:
            raise ValueError(
                "visible_shadow_timing_revision_fields_missing:" + ",".join(missing)
            )
        if not isinstance(event["revision_no"], int) or event["revision_no"] < 1:
            raise ValueError("visible_shadow_timing_revision_number_invalid")
    return {
        "schema_version": _VISIBLE_NOTICE_SCHEMA,
        "action": _VISIBLE_NOTICE_ACTIONS[event_type],
        "event": event,
    }


def _materialize_visible_notices(directory, events, *, on_written=None, delivery_for_new=None):
    """Persist new notices once, restoring a missing file after a ledger retry."""
    pending = []
    for event in events:
        if not str(event.get("event_type") or "").endswith("_SHADOW_NOTICE"):
            continue
        record = _visible_notice_envelope(event)
        dest = directory / "events" / (event["event_id"] + ".json")
        if dest.exists():
            existing = json.loads(dest.read_text(encoding="utf-8"))
            if delivery_for_new is not None:
                delivery = existing.pop("local_delivery", None) if isinstance(existing, dict) else None
                if not isinstance(delivery, dict) or delivery.get("local_message_id") != event["event_id"]:
                    raise ValueError("visible_shadow_notice_local_identity_mismatch")
            if existing != record:
                raise ValueError("visible_shadow_notice_materialization_conflict")
            continue
        if delivery_for_new is not None:
            record["local_delivery"] = delivery_for_new(record)
        pending.append((dest, record))
    written = []
    for dest, record in pending:
        atomic_write_state(dest, record)
        written.append(record)
        if on_written is not None:
            on_written(record)
    return written


def _visible_notice_message(record, symbol, base_level, *, recovered=False):
    event = record["event"]
    anchor = event.get("anchor")
    symbol_name = str(symbol).upper()
    code_name = {
        "1B": "一买", "1S": "一卖", "2B": "二买", "2S": "二卖",
        "3B": "三买", "3S": "三卖",
        "PZBC_B": "盘整背驰买", "PZBC_S": "盘整背驰卖",
    }.get(event.get("bsp_code"), str(event.get("bsp_code") or "买卖点"))

    def anchor_text(value):
        return f"{value[0]} {value[1]}"

    if record["action"] == "revise_local_timing_anchor":
        notice = (
            f"{code_name}择时第{event['revision_no']}次修正，"
            f"原端点 {anchor_text(event['previous_anchor'])} → "
            f"新端点 {anchor_text(anchor)}"
        )
    elif record["action"] == "observe_local_timing":
        notice = f"{code_name}首次择时，端点 {anchor_text(anchor)}"
    else:
        notice = f"{code_name}预警，端点 {anchor_text(anchor)}"
    prefix = (
        "[影子预测·恢复] 补齐先前已记录的影子通知："
        if recovered
        else "[影子预测] "
    )
    return (
        f"{prefix}{symbol_name} / {base_level}，"
        f"{event.get('market_cutoff')} 收盘，{notice}"
    )


def _announce_visible_notice(record, symbol, base_level, *, recovered=False):
    """Keep the local event durable when a narrow console cannot show Chinese."""
    message = (record.get("local_delivery") or {}).get("message") or _visible_notice_message(
        record, symbol, base_level, recovered=recovered
    )
    try:
        print(message, file=sys.stderr, flush=True)
    except UnicodeEncodeError:
        encoding = getattr(sys.stderr, "encoding", None) or "ascii"
        escaped = message.encode(encoding, errors="backslashreplace").decode(encoding)
        print(escaped, file=sys.stderr, flush=True)


def predictive_clock(open_time, close_time, source_revision, algorithm_revision, base_level):
    # Broker-time slots are not a conversion to UTC.
    opened = parse_kline_open_time(open_time)
    bar_seq = (opened - datetime(1970, 1, 1)) // period_delta(base_level)
    return {"as_of_bar_seq": bar_seq, "as_of_bar_close_time": close_time,
            "generation_seq": bar_seq, "snapshot_revision": source_revision,
            "rules_revision": algorithm_revision + "/" + RULES_REVISION}


def _frame_key(cutoff):
    return parse_kline_open_time(cutoff).strftime("%Y%m%dT%H%M%S")


class PredictiveReplay:
    """Write replay predictions and the optional separate visible-evidence ledger."""

    def __init__(self, output: Path, *, symbol: str, base_level: str, contraction_bars: int,
                 visible_shadow: bool = False, file_shadow: bool = False):
        if visible_shadow:
            from shadow_replay_output import isolated_path
            output = isolated_path(output)
        self.directory = output / "predictive_window"
        self.symbol = symbol
        self.base_level = base_level
        self.contraction_bars = contraction_bars
        self.indicators = PredictiveMacdPrefix()
        self.observer = None
        self.visible_shadow = visible_shadow
        self.file_shadow = file_shadow
        self.visible_observer = None
        self.visible_notice_reconciled = False
        self.visible_failure = None
        self.visible_frames = 0
        self.failure = None
        self.frames = 0
        self.timings = {"adapter": 0.0, "core_and_commit": 0.0, "views_and_ack": 0.0}

    def observe(self, prefix, visible, capture, bundle, contract, observation, prefix_received_at):
        if self.failure is not None:
            return
        try:
            self._observe(prefix, visible, capture, bundle, contract, observation, prefix_received_at)
        except Exception as exc:
            if self.file_shadow:
                raise
            # Continue the original replay. Signal a separate, visible failure
            # on exit, including an incompatible ledger or failed outbox write.
            self.failure = {"market_cutoff": prefix["closed_bar_time"],
                             "error": str(exc), "type": type(exc).__name__}

    def _open_predictive(self):
        if self.observer is None:
            self.observer = PredictiveWindowObserver(self.directory / "state.json",
                symbol=self.symbol, base_level=self.base_level, mode="shadow",
                contraction_bars=self.contraction_bars)

    @property
    def visible_directory(self):
        return self.directory.parent / "predictive_visible_shadow"

    def _open_visible(self):
        from chan_bsp.online.visible_shadow_observer import VisibleShadowObserver

        if self.visible_observer is None:
            self.visible_observer = VisibleShadowObserver(
                self.visible_directory, symbol=self.symbol, base_level=self.base_level,
                contraction_bars=self.contraction_bars,
            )

    def resume_file_watch(self, committed_clock, intent_clock):
        """Match all three persisted clocks before repairing either outbox."""
        from chan_bsp.online.predictive_observation_view import RULES_REVISION as VISIBLE_REVISION

        self._open_predictive()
        self._open_visible()
        primary = self.observer.snapshot()
        core = self.visible_observer.core.snapshot()
        visible = self.visible_observer.state

        def position(clock, *, independent):
            def expected(mark):
                if mark is None or not independent:
                    return mark
                return {**mark, "rules_revision": mark["rules_revision"] + "/" + VISIBLE_REVISION}

            if (clock or None) == expected(committed_clock):
                return 0
            if intent_clock is not None and clock == expected(intent_clock):
                return 1
            raise ValueError("file_shadow_ledger_clock_does_not_match_progress_or_intent")

        if not (
            position(primary.get("last_clock"), independent=False)
            >= position(core.get("last_clock"), independent=True)
            >= position(visible.get("last_clock"), independent=True)
        ):
            raise ValueError("file_shadow_ledger_commit_order_invalid")
        self._deliver(primary["event_journal"], ack=False)
        if primary["outbox"]:
            self.observer.acknowledge([event["event_id"] for event in primary["outbox"]])
        self._reconcile_visible_notices()

    def _notice_delivery(self, record, *, recovered):
        event = record["event"]
        frame_path = self.directory / "frames" / (_frame_key(event["market_cutoff"]) + ".json")
        frame = json.loads(frame_path.read_text(encoding="utf-8"))
        receipt = frame["file_shadow"]
        if (frame["market_cutoff"] != event["market_cutoff"]
            or frame["source_revision"] != event["source_revision"]):
            raise ValueError("file_shadow_notice_source_revision_mismatch")
        label = {
            "initial_warmup": "启动预热",
            "restart_backfill": "重启补算",
            "batch_backfill": "批量补算",
            "single_append_observed": "本地收到新收盘",
        }[receipt["receipt_kind"]]
        message = _visible_notice_message(record, self.symbol, self.base_level, recovered=recovered)
        return {
            "local_message_id": event["event_id"],
            "message": f"{message}（{label}）",
            "receipt_kind": receipt["receipt_kind"],
            "market_close_time": event["market_cutoff"],
            "read_at_utc": receipt["read_at_utc"],
            "processed_at_utc": frame["processed_at_utc"],
            "written_at_utc": datetime.now(timezone.utc).isoformat(),
            "recovered": recovered,
            "historical_delivery_claimed": False,
        }

    def _write_visible_notices(self, events, *, recovered=False):
        def delivery(record):
            return self._notice_delivery(record, recovered=recovered)

        _materialize_visible_notices(
            self.visible_directory, events, delivery_for_new=delivery if self.file_shadow else None,
            on_written=lambda notice: _announce_visible_notice(
                notice, self.symbol, self.base_level, recovered=recovered,
            ),
        )

    def _reconcile_visible_notices(self):
        if not self.visible_notice_reconciled:
            self._write_visible_notices(self.visible_observer.state.get("events", []), recovered=True)
            self.visible_notice_reconciled = True

    def _observe(self, prefix, visible, capture, bundle, contract, observation, prefix_received_at):
        started = time.perf_counter()
        self._open_predictive()
        cutoff = prefix["closed_bar_time"]
        source_revision = observation["source_revision"]
        clock = predictive_clock(
            visible[-1]["time"], cutoff, source_revision, observation["input"]["algorithm_revision"], self.base_level,
        )
        if capture and capture.get("rows"):
            self.indicators.bind(capture, visible, source_revision)
            evidence = build_predictive_window_evidence(
                bundle=bundle, terminal_source=prefix.get("terminal_source"),
                closed_klines=visible, macd_prefix=self.indicators, market_cutoff=cutoff,
                closed_bar_seq=clock["as_of_bar_seq"],
                source_revision=source_revision, symbol=self.symbol, base_level=self.base_level,
                contract=contract, legacy_observation=observation,
                replay_received_at_utc=prefix_received_at)
        else:
            if self.file_shadow:
                raise ValueError("nested_macd_closed_prefix_unavailable")
            evidence = {"status": "unavailable", "reason": "nested_macd_closed_prefix_unavailable",
                        "observations": [], "evaluations": []}
        adapted = time.perf_counter()
        result = self.observer.observe_frame(observations=evidence["observations"], clock=clock)
        if self.file_shadow and result.get("stale"):
            raise ValueError("file_shadow_prefix_precedes_predictive_ledger")
        committed = time.perf_counter()
        self._deliver(result.get("pending_events", []))
        frame_path = self.directory / "frames" / (_frame_key(cutoff) + ".json")
        if not result.get("stale") and (not result.get("duplicate") or not frame_path.exists()):
            event_ids = [event["event_id"] for event in result["new_events"]]
            if result.get("duplicate"):
                # A crash may have committed this prefix and its events before
                # its diagnostic frame reached disk. Restore the original links.
                event_ids = self.observer.snapshot()["last_frame_summary"]["new_event_ids"]
            frame = {
                "mode": "shadow", "execution_allowed": False,
                "symbol": self.symbol, "base_level": self.base_level,
                "bar_open_time": visible[-1]["time"], "market_cutoff": cutoff,
                "replay_received_at_utc": prefix_received_at,
                "processed_at_utc": observation["input"]["analysis_finished_at"], "closed_bar": visible[-1],
                "closure_proof": observation["input"]["closure_proof"],
                "source_revision": source_revision, "l0_revision": prefix["l0_revision"],
                "rules_revision": clock["rules_revision"], "macd_periods": self.indicators.periods,
                "evidence": evidence, "results": result["results"],
                "new_event_ids": event_ids,
            }
            if self.file_shadow:
                frame["file_shadow"] = observation["input"]["file_shadow"]
            atomic_write_state(frame_path, frame)
        self.frames += 1
        self.timings["adapter"] += adapted - started
        self.timings["core_and_commit"] += committed - adapted
        self.timings["views_and_ack"] += time.perf_counter() - committed

        if self.visible_shadow and self.visible_failure is None:
            self._observe_visible(prefix, visible, bundle, contract, observation, prefix_received_at, clock)

    def _observe_visible(self, prefix, visible, bundle, contract, observation, received_at, clock):
        directory = self.visible_directory
        cutoff = prefix["closed_bar_time"]
        try:
            from chan_bsp.online.predictive_observation_view import build_observation_view

            self._open_visible()
            self._reconcile_visible_notices()
            view = build_observation_view(
                bundle=bundle, terminal_source=prefix.get("terminal_source"), closed_klines=visible,
                macd_prefix=self.indicators, market_cutoff=cutoff, closed_bar_seq=clock["as_of_bar_seq"],
                source_revision=clock["snapshot_revision"], symbol=self.symbol, base_level=self.base_level,
                contract=contract, legacy_observation=observation, replay_received_at_utc=received_at,
            )
            result = self.visible_observer.observe(view, clock, visible[-1])
            # The ledger commits before this local projection. A retry of the
            # same close restores last_result, so a missing notice file can be
            # recreated without announcing an existing event twice.
            frame_result = (
                self.visible_observer.state["last_result"]
                if result.get("duplicate")
                else result
            )
            self._write_visible_notices(frame_result.get("new_events", []))
            path = directory / "frames" / (_frame_key(cutoff) + ".json")
            if not result.get("duplicate") or not path.exists():
                # A retry after a committed ledger can restore the original events.
                frame = {"evidence": view, "result": frame_result, "close": visible[-1]["close"]}
                if self.file_shadow:
                    frame.update(file_shadow=observation["input"]["file_shadow"],
                                 processed_at_utc=observation["input"]["analysis_finished_at"])
                atomic_write_state(path, frame)
            self.visible_frames += 1
        except Exception as exc:
            if self.file_shadow:
                raise
            self.visible_failure = {"market_cutoff": cutoff, "type": type(exc).__name__, "error": str(exc)}
            try:
                atomic_write_state(directory / "failure.json", self.visible_failure)
            except OSError as write_error:
                self.visible_failure["diagnostic_write_error"] = str(write_error)

    def _deliver(self, events, *, ack=True):
        if not events:
            return
        delivered = []
        for event in events:
            event_id = event["event_id"]
            if not re.fullmatch(r"pw_[a-f0-9]{32}", event_id):
                raise ValueError("predictive_event_id_invalid")
            dest = self.directory / "events" / (event_id + ".json")
            if dest.exists():
                if json.loads(dest.read_text(encoding="utf-8")) != event:
                    raise ValueError("predictive_event_materialization_conflict")
            else:
                atomic_write_state(dest, event)
            delivered.append(event_id)
        if ack:
            self.observer.acknowledge(delivered)

    def finish(self):
        summary = {"mode": "shadow", "symbol": self.symbol, "base_level": self.base_level,
                   "status": "blocked" if self.failure else "ok", "frames": self.frames,
                   "contraction_bars": self.contraction_bars, "error": self.failure,
                   "seconds": self.timings, "execution_allowed": False}
        atomic_write_state(self.directory / "verification.json", summary)
        if self.visible_shadow:
            error = self.visible_failure or self.failure
            visible_directory = self.directory.parent / "predictive_visible_shadow"
            notice_actions = {}
            for path in sorted((visible_directory / "events").glob("*.json")):
                record = json.loads(path.read_text(encoding="utf-8"))
                action = str(record.get("action") or "")
                notice_actions[action] = notice_actions.get(action, 0) + 1
            atomic_write_state(self.directory.parent / "predictive_visible_shadow" / "verification.json", {
                "mode": "shadow", "execution_allowed": False, "frames": self.visible_frames,
                "status": "blocked" if error else "ok", "error": error,
                "notice_count": sum(notice_actions.values()),
                "notice_actions": notice_actions,
            })
        if self.failure:
            raise SystemExit("Predictive shadow replay blocked: " + str(self.failure))
        if self.visible_failure:
            raise SystemExit("Predictive visible shadow replay blocked: " + str(self.visible_failure))
