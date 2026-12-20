"""One display-only M1 snapshot, written by the scheduler's minute monitor."""
from __future__ import annotations

import hashlib
import json
import math
import time
from datetime import datetime
from pathlib import Path

from .local_marker_notifications import _validate_committed_display
from .minute_monitor import STATE_SCHEMA, _atomic_json, _load, _state_path
from .naming import build_symbol_level_stub

FILENAME = "ChanBspDashboard_M1.json"
SCHEMA = "chan_bsp_dashboard_m1_v1"
MAX_AGE = 150
_PRIORITY = {"formal": 0, "warning": 1, "near": 2,
             "stale_formal": 3, "stale_warning": 4,
             "invalid": 5, "wait": 6, "error": 7,
             "connection_lost": 8, "reconnecting": 8, "connection_unknown": 8,
             "monitor_stopped": 8, "stale": 9, "pending": 10}


def _stamp(path):
    try:
        info = path.stat()
        return info.st_mtime_ns, info.st_size
    except FileNotFoundError:
        return 0, 0


def _text(value):
    return " ".join(str(value or "").replace('"', "”").replace("\\", "/").split())[:180]


def _row(symbol, stage, detail="", *, clock="", source="", panel=None, code="", side="",
         point_time="", point_price=None, signal_time="", limit=None, generation="",
         stale=False, original_stage=""):
    panel = panel or {}
    return dict(symbol=symbol, stage=stage, source=source, clock=clock, code=code, side=side,
                point_time=point_time, point_price=point_price, signal_time=signal_time, limit=limit,
                l2=_text(panel.get("trend_l2_cn")), l1=_text(panel.get("trend_l1_cn")),
                progress=_text(panel.get("nesting_progress")), generation=generation,
                stale=bool(stale), original_stage=str(original_stage or ""),
                detail=_text(detail or panel.get("headline_cn") or panel.get("stage_cn")))


def _stale_row(row, close, *, reason="行情已过期"):
    """Retain a verified signal as historical display evidence, never as current."""
    stage = str(row.get("stage") or "")
    if stage in {"invalid", "error"}:
        return row
    if stage not in {"formal", "warning"}:
        return _row(row.get("symbol"), "stale", "行情未更新或品种休市",
                    clock=close, stale=True, original_stage=stage)
    original = str(row.get("signal_time") or row.get("clock") or close)
    label = "正式点" if stage == "formal" else "预警"
    detail = f"{reason}；原{label}时间 {original}"
    if row.get("detail"):
        detail += f"；{row['detail']}"
    return {
        **row,
        "stage": f"stale_{stage}",
        "clock": original,
        "stale": True,
        "original_stage": stage,
        "detail": _text(detail),
    }


def _connection_row(symbol, row, frame, status):
    """Hide current candidates while retaining explicitly historical evidence."""
    labels = {
        "disconnected": ("connection_lost", "行情连接中断，等待自动恢复"),
        "reconnecting": ("reconnecting", "行情正在自动重连"),
        "starting": ("reconnecting", "行情连接正在启动"),
        "stopped": ("connection_unknown", "行情连接已停止"),
        "unavailable": ("connection_unknown", "行情连接状态不可用"),
    }
    stage, detail = labels.get(status, labels["unavailable"])
    current_stage = str(row.get("stage") or "")
    close = str(frame.get("as_of") or row.get("clock") or "")
    if current_stage in {"formal", "warning"}:
        return _stale_row(row, close, reason=detail)
    if current_stage in {"stale_formal", "stale_warning", "invalid", "error"}:
        return {**row, "detail": _text(f"{detail}；{row.get('detail') or ''}")}
    return _row(symbol, stage, detail, clock=close, stale=True)


def _committed_row(symbol, payload, frame):
    panel = payload.get("live_bsp_panel") or {}
    clock = panel.get("as_of_time") or ""
    generation = payload["source_generation_revision"]
    common = dict(clock=clock, source="full", panel=panel, generation=generation)
    if not clock or payload.get("status") != "ok":
        return _row(symbol, "error", "完整计算暂不可用")
    for stage, lane in (("formal", "markers"), ("warning", "warning_markers"), ("near", "near_markers")):
        for item in payload.get(lane) or []:
            if item.get("status") != "ACTIVE":
                continue
            limit, side = item.get("invalidation_price"), item["side"]
            # A later closed bar may invalidate an older published expectation.
            for bar in frame.get("recent") or []:
                if bar["time"] >= clock and limit is not None and (
                    bar["low"] <= limit if side == "buy" else bar["high"] >= limit
                ):
                    return _row(symbol, "invalid", "已触及失效线", clock=frame["as_of"], source="minute")
            if limit is not None and frame.get("history_from", "") > clock:
                return _row(symbol, "pending", "失效线核对范围不足", clock=frame["as_of"], source="minute")
            point = payload.get("pivot") if stage == "formal" else None
            return _row(symbol, stage, item.get("warning_reason") or item.get("headline_cn"), **common,
                        code=item["bsp_code"], side=side, limit=limit, signal_time=item["signal_time"],
                        point_time=point["time"] if point else item["signal_time"],
                        point_price=point["price"] if point else item["signal_price"])
    stage = "invalid" if panel.get("stage") == "INVALIDATED" else "wait"
    if panel.get("stage") == "WATCH_ZONE" and panel.get("bsp_type") not in (None, "", "WAIT"):
        stage = "near"
    return _row(symbol, stage, **common, code=panel.get("bsp_type") or "",
                side=panel.get("side") or "", limit=panel.get("invalidation_price"))


def select_row(symbol, frame, payload, full_mtime, now):
    """Market times order bars. Only host timestamps measure data freshness."""
    close = frame.get("as_of", "")
    if not close:
        return _row(symbol, "pending", "等待本次监控的行情")
    stale = bool(frame and not 0 <= now - frame["published_utc"] <= MAX_AGE)
    if frame.get("status") == "structure_unavailable":
        return _row(symbol, "error", "分钟结构核对未通过", clock=close)
    deep_time = ((payload or {}).get("live_bsp_panel") or {}).get("as_of_time") or ""
    full_fresh = bool(payload and 0 <= now - full_mtime <= MAX_AGE)
    full_not_future = bool(payload and deep_time and deep_time <= close and 0 < full_mtime <= now)
    if full_fresh and close and deep_time:
        lag = (datetime.fromisoformat(close) - datetime.fromisoformat(deep_time)).total_seconds()
        full_fresh = 0 <= lag <= 120
    item = frame.get("item") if frame.get("current") else None
    if item and (deep_time <= item["observed_at"] or deep_time > close):
        if (item.get("stage") not in ("formal", "warning") or item.get("side") not in ("buy", "sell")
                or not math.isfinite(item["price"]) or item["price"] <= 0
                or not item["endpoint_time"] <= item["observed_at"] <= close):
            return _row(symbol, "error", "转折时间或价格不完整", clock=close)
        if full_fresh and deep_time == item["observed_at"] and any(
            m.get("bsp_code") == item["code"] and m.get("side") == item["side"]
            and m.get("fractal_confirmation_time") == item["observed_at"]
            and abs(float(m["event_price"]) - item["price"]) <= 1e-8
            for m in payload.get("markers", [])
        ):
            # Keep the original pivot after the matching full calculation arrives.
            source = "both"
        else:
            source = "minute"
        row = _row(symbol, item["stage"], clock=close, source=source, panel=item.get("panel"),
                   code=item["code"], side=item["side"], point_time=item["endpoint_time"],
                   point_price=item["price"], signal_time=item["observed_at"], limit=item.get("limit"))
        return _stale_row(row, close) if stale else row
    if frame.get("withdrawn_at", "") > deep_time:
        return _row(symbol, "invalid", "原转折已失效", clock=close, source="minute")
    if full_fresh or full_not_future:
        row = _committed_row(symbol, payload, frame)
        if row["stage"] in {"invalid", "error"}:
            return row
        if stale:
            return _stale_row(row, close)
        if not full_fresh and row.get("stage") in {"formal", "warning"}:
            return _stale_row(row, close, reason="分钟行情已更新，完整结构待复核")
        if full_fresh:
            return row
    if stale:
        return _stale_row(_row(symbol, "stale", clock=close), close)
    return _row(symbol, "pending", "分钟行情已更新，等待完整结构", clock=close, source="minute")


def _freshness(frame, payload, full_mtime, now):
    market = bool(frame.get("as_of") and 0 < frame.get("published_utc", 0) <= now
                  and now - frame["published_utc"] <= MAX_AGE)
    deep_time = ((payload or {}).get("live_bsp_panel") or {}).get("as_of_time") or ""
    structure = bool(market and payload and payload.get("status") == "ok"
                     and 0 < full_mtime <= now and now - full_mtime <= MAX_AGE and deep_time)
    if structure and frame.get("as_of"):
        try:
            lag = (
                datetime.fromisoformat(frame["as_of"]) - datetime.fromisoformat(deep_time)
            ).total_seconds()
        except (TypeError, ValueError):
            structure = False
        else:
            structure = 0 <= lag <= 120
    return market, structure


def _bound_pivot(live, receipt, payload):
    """event_time is the time the fractal became known, not its middle bar."""
    proof = _load(receipt)
    binding = next((f for f in proof.get("required_files", []) if f.get("scope") == "state"
                    and f.get("name") == live.name), None)
    if not binding or binding.get("generation") != payload["source_generation_revision"]:
        return None
    raw = live.read_bytes()
    if "sha256:" + hashlib.sha256(raw).hexdigest() != binding.get("sha256"):
        return None
    snap = json.loads(raw)
    marker = payload["markers"][0]
    steps = snap.get("dimension_3_interval_nesting", {}).get("steps", [])
    if (snap.get("symbol") != payload["symbol"] or snap.get("as_of_time") != marker["signal_time"]
            or len(steps) != 5):
        return None
    ev = steps[-1]["evidence"]
    pivot = ev.get("endpoint_contract") or {}
    if (ev.get("endpoint_matched") and pivot.get("valid") and pivot.get("time")
            and pivot["time"] <= marker["fractal_confirmation_time"]
            and abs(pivot["price"] - marker["event_price"]) <= 1e-8):
        return pivot
    return None


class BspDashboard:
    def __init__(self, symbols, state_root, output_root, mt5_dir, session, revision,
                 *, feed_root=None):
        self.symbols = tuple(symbols)
        self.state_root, self.output_root = Path(state_root), Path(output_root)
        self.target = Path(mt5_dir) / FILENAME
        self.session, self.revision = session, revision
        self.feed_root = Path(feed_root) if feed_root is not None else None
        self.cache = {}
        self.last_write, self.last_digest = 0, ""
        self.last_error = ""

    def _read(self, symbol):
        state_file = _state_path(self.state_root, symbol)
        stub = build_symbol_level_stub(symbol, "1M")
        display = self.output_root / stub / f"{stub}_fractal_bsp.json"
        receipt = display.with_name(f"{stub}_L0_to_L4_publication_receipt.json")
        terminal = self.target.parent / display.name
        generation = terminal.with_name(f"{stub}_generation.json")
        live = display.with_name(f"{stub}_live_bsp.json")
        key = (_stamp(state_file), _stamp(display), _stamp(receipt), _stamp(terminal), _stamp(generation), _stamp(live))
        old, frame, payload = self.cache.get(symbol, ((None, None, None), {}, None))
        if key[0] != old[0]:
            state = _load(state_file)
            matched = (state.get("schema") == STATE_SCHEMA and state.get("symbol") == symbol
                       and state.get("session_id") == self.session and state.get("rules_revision") == self.revision)
            frame = (state.get("chart") or {}) if matched else {}
        if key[1:] != old[1:]:
            payload, reason = _validate_committed_display(
                result={"symbol": symbol, "base_level": "1M"}, display_path=display, receipt_path=receipt)
            if payload:
                gen = _load(generation)
                if (gen.get("schema_version") != "sidepath_mt5_generation_v1"
                        or gen.get("symbol") != symbol or gen.get("base_level") != "1M"
                        or gen.get("revision") != payload.get("source_generation_revision")
                        or _load(terminal) != payload or _stamp(generation) != key[4]):
                    reason = "terminal_generation_mismatch"
                elif payload.get("markers"):
                    payload = dict(payload, pivot=_bound_pivot(live, receipt, payload))
            if reason and key[1][0] and key[2][0]:
                payload = {"status": "unavailable", "source_generation_revision": ""}
        self.cache[symbol] = (key, frame, payload)
        return frame, payload, key[1][0] / 1e9

    def _link(self, now):
        if self.feed_root is None:
            return {"status": "connected", "heartbeat": int(now), "reason": "legacy_no_feed_root"}
        try:
            from .link_health import read_link_status
            return read_link_status(
                self.feed_root / "_connection.status",
                session_id=self.session,
                now=now,
            )
        except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
            return {"status": "unavailable", "heartbeat": 0, "reason": "connection_status_unreadable"}

    def refresh(self, *, failed=(), online=True, now=None):
        now = time.time() if now is None else now
        link = self._link(now) if online else {
            "status": "stopped", "heartbeat": int(now), "reason": "monitor_stopped",
        }
        connection_status = str(link.get("status") or "unavailable")
        connected = bool(online and connection_status == "connected")
        rows = []
        market_fresh_count = 0
        structure_fresh_count = 0
        for symbol in self.symbols:
            try:
                if not online:
                    row = _row(symbol, "monitor_stopped", "分钟监控尚未启动")
                elif symbol in failed:
                    row = _row(symbol, "error", "分钟计算出错，等待重试")
                else:
                    frame, payload, full_mtime = self._read(symbol)
                    market_fresh, structure_fresh = _freshness(
                        frame, payload, full_mtime, now,
                    )
                    row = select_row(symbol, frame, payload, full_mtime, now)
                    if not connected:
                        row = _connection_row(symbol, row, frame, connection_status)
                    elif row["stage"] != "error":
                        market_fresh_count += int(market_fresh)
                        structure_fresh_count += int(structure_fresh)
                json.dumps(row, allow_nan=False)
            except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
                row = _row(symbol, "error", "读取或核对数据失败")
            rows.append(row)
        rows.sort(key=lambda r: _PRIORITY.get(r["stage"], 9))
        health = {
            "monitor_alive": bool(online),
            "connection_status": connection_status,
            "connection_reason": _text(link.get("reason")),
            "market_fresh_count": market_fresh_count,
            "structure_fresh_count": structure_fresh_count,
        }
        digest = hashlib.sha256(json.dumps([health, rows], sort_keys=True, allow_nan=False).encode()).hexdigest()
        if digest == self.last_digest and now - self.last_write < 5:
            return
        try:
            _atomic_json(self.target, dict(
                # Legacy dashboards only understand online. Keep them
                # fail-closed when the monitor has no fresh symbol at all.
                schema=SCHEMA, online=bool(connected and market_fresh_count),
                monitor_alive=bool(online),
                heartbeat=int(now), digest=digest,
                connection_status=connection_status,
                connection_heartbeat=int(link.get("heartbeat") or 0),
                connection_reason=health["connection_reason"],
                market_fresh_count=market_fresh_count,
                structure_fresh_count=structure_fresh_count,
                base_level="1M", execution_allowed=False, rows=rows, count=len(rows),
            ))
        except OSError as exc:
            # A chart holding the file open must never block alert delivery.
            if self.last_error != str(exc):
                self.last_error = str(exc)
                try:
                    _atomic_json(self.state_root / "failures" / "dashboard.json",
                                 {"error": self.last_error, "recorded_utc": int(now)})
                except OSError:
                    pass
            return
        self.last_write, self.last_digest, self.last_error = now, digest, ""
