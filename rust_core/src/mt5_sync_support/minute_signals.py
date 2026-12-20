"""Local M1 alerts, independent of full-history publication and trading."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from chan_bsp.live_generator.common import RULES_REVISION, parse_dt, segment_high, segment_low
from chan_bsp.live_generator.expectations import _same_price
from chan_recursive_engine.production_api import build_official_sidepath_snapshot
from .closed_bars import kline_close_time, parse_kline_open_time
from .live_bsp_publication import _closed_interval, _prices, build_live_publication, live_signal_revision
from .runtime import run_rust_l0


def _fresh_endpoints(native, segments, close):
    """Only the endpoint or its first counterturn can own this close's fractal."""
    for fx in reversed(native.get("fractals") or ()):
        known = parse_dt(fx.get("formed_at_time"))
        if not known or known > close or fx.get("confirmed") is not True:
            continue
        if known < close - timedelta(minutes=1):
            break
        mid = fx.get("middle") or {}
        start, end = parse_dt(mid.get("time_begin")), parse_dt(mid.get("time_end"))
        if not start or not end or not start <= end <= known:
            continue
        low = fx.get("type") == "bottom"
        for i in range(max(2, len(segments)-2), len(segments)):
            leg = segments[i]
            stamp = parse_dt(leg.get("t2"))
            if not (stamp and start <= stamp <= end
                    and _same_price(leg.get("p2"), mid.get("low" if low else "high"))):
                continue
            # All six ladders need two comparable legs and a terminal
            # directional extreme. An unfinished intermediate child or an
            # earlier break inside that minimum span makes this impossible.
            if not all(r.get("is_sure") is True for r in segments[i-2:i]):
                continue
            span = segments[i-2:]
            extreme = min(map(segment_low, span)) if low else max(map(segment_high, span))
            if _same_price(extreme, leg["p2"]):
                yield (known, "buy" if low else "sell", leg["p2"])


def evaluate_minute(*, symbol: str, rows: list[dict], prior: dict, output_root: Path,
                    work_dir: Path, rust_bin: Path) -> dict:
    """Consume one proven close. Never write the deep cursor, display, or trading lanes."""
    if not rows or not symbol or not _prices(rows[-1]):
        raise ValueError("minute_market_input_missing")
    last = rows[-1]
    close = kline_close_time(last, base_level="1M")
    revision = live_signal_revision()
    if prior.get("signal_revision") != revision or prior.get("symbol") != symbol:
        prior = {}
    interval = _closed_interval(prior, rows, "1M")
    if interval == "same_bar":
        return {"status": "unchanged", "state": prior, "alerts": []}
    if interval in ("gap", "revised"):
        prior = {}
    state = dict(prior, signal_revision=revision, symbol=symbol, base_level="1M",
                 last_bar_open=last["time"], last_bar_prices=_prices(last))
    live = dict(state.get("opportunities") or {})
    withdrawn = []
    for key, item in list(live.items()):
        buy = item["side"] == "buy"
        price = float(last["low" if buy else "high"])
        limit = item["limit"]
        if (price < item["price"] if buy else price > item["price"]) or (
                limit is not None and (price <= limit if buy else price >= limit)):
            withdrawn.append(item["identity"])
            del live[key]
    state["opportunities"] = live
    state["withdrawn"] = withdrawn

    def done(status, alerts=()):
        return {"status": status, "state": state, "alerts": list(alerts)}

    # Retain the left boundary while a first is live. Sliding the 12k-bar
    # window by one candle must not renumber its original member evidence.
    head_now = rows[0]
    if state.get("first_anchors") and state.get("head"):
        head = state["head"]
        # Once original price evidence is out of the feed, don't prolong a
        # first indefinitely by appending every new quote to an old snapshot.
        if all(str(v.get("proof_start") or "") < head_now["time"] for v in state["first_anchors"].values()):
            state.pop("prefix", None)
            state.pop("first_anchors", None)
            state.pop("second_class_tracking", None)
        else:
            prefix = [r for r in [*state.get("prefix", ()), head] if r["time"] < head_now["time"]]
            state["prefix"] = prefix
            rows = prefix + rows
    state["head"] = head_now
    work_dir.mkdir(parents=True, exist_ok=True)
    data = run_rust_l0(rows, work_dir / "current.csv", str(rust_bin), "1M", 60)
    native = data.get("terminal_source") or {}
    if (data.get("bar_count") != len(rows) or parse_dt(native.get("as_of_close_time")) != close
            or parse_dt(native.get("as_of_bar_time")) != parse_kline_open_time(last["time"])):
        raise ValueError("minute_closed_prefix_mismatch")
    state["native_ready"] = True
    if not prior:
        return done("initial_or_gap")
    segments = data.get("segments") or []
    recent = list(_fresh_endpoints(native, segments, close))
    if not recent:
        return done("no_new_endpoint")
    if all(str(known) == state.get("last_noted_fractal") for known, _, _ in recent):
        return done("already_observed")
    from chan_recursive_engine.pipeline.r4f import R4FBlocked
    try:
        bundle = build_official_sidepath_snapshot(segments, symbol=symbol, base_level="1M")
    except R4FBlocked as exc:
        # A blocked close has no new signal. Do not retry that same prefix forever.
        # Source, audit and budget failures must still reach the monitor.
        state["last_structure_block"] = {"time": last["time"], "reason": str(exc)}
        return done("structure_blocked")
    state.pop("last_structure_block", None)
    manifest = bundle.get("manifest") or {}
    if manifest.get("status") != "ok" or not (manifest.get("quality_gate") or {}).get("sidepath_production_ready"):
        return done("structure_unavailable")
    context = prior if state.get("first_anchors") else dict(prior, first_anchors={}, second_class_tracking={})
    result = build_live_publication(
        bundle=bundle, klines=rows, native=native, prior=context, symbol=symbol, base_level="1M",
        closed_prefix_proven=True, allow_alerts=True,
    )
    if result["continuity"]["observation_status"] != "ok":
        raise ValueError(result["continuity"]["observation_reason"])
    snapshot = result["snapshot"]
    primary = snapshot["dimension_2_bsp_expectation"]["primary"]
    code = primary["bsp_type"]
    steps = snapshot["dimension_3_interval_nesting"]["steps"]
    ev = steps[-1]["evidence"]
    fx = ev.get("matched_fractal") or {}
    pivot = ev.get("endpoint_contract") or {}
    formed = parse_dt(fx.get("formed_at_time"))
    current = any(known == formed and side == primary.get("side") and _same_price(price, fx.get("price"))
                  for known, side, price in recent)
    if not current:
        # An unrelated fresh fractal cannot re-arm an old first.
        valid = result["state"].get("first_anchors") or {}
        state["first_anchors"] = {k: v for k, v in state.get("first_anchors", {}).items()
                                  if valid.get(k) == v}
        if not state["first_anchors"]:
            state.pop("prefix", None)
            state.pop("second_class_tracking", None)
        return done("not_current_endpoint")
    state.update(result["state"])
    if not state.get("first_anchors"):
        state.pop("prefix", None)
    if (code not in {"1B","2B","3B","1S","2S","3S","2B+3B","2S+3S"}
            or not pivot.get("valid") or steps[-1]["status"] != "PASS"
            or not steps[2]["evidence"].get("divergence_confirmed")
            or (primary["stage"] != "TRIGGERED" and not primary["anchor_evidence"].get("current_return"))):
        return done("structure_wait")
    price, stamp = pivot["price"], pivot["time"]
    # Use the same validated L1 marker as the chart. A lower-level observation
    # alone never becomes a formal alert, even with a confirmed fractal.
    formal = primary["stage"] == "TRIGGERED"
    if formal:
        markers = result["display"]["markers"]
        if (formed != close or len(markers) != 1
                or not ev.get("endpoint_matched")
                or primary.get("formal_trend_bsp") is not True
                or primary["anchor_evidence"].get("current_return")
                or primary["anchor_evidence"].get("smaller_turn")):
            return done("not_current_formal")
        marker = markers[0]
        if (marker.get("alert_eligible") is not True or marker.get("formal_bsp") is not True
                or marker.get("state") != "TRIGGERED" or marker.get("bsp_code") != code
                or marker.get("side") != primary["side"]
                or parse_dt(marker.get("fractal_confirmation_time")) != close
                or parse_dt(marker.get("signal_time")) != close
                or not _same_price(marker["event_price"], price)):
            return done("not_current_formal")
        price = marker["event_price"]
    elif primary["stage"] != "DIVERGENCE_WARNING":
        return done("structure_wait")
    state["last_noted_fractal"] = str(formed)
    start = steps[2]["evidence"].get("target_start") or stamp
    previous = live.get(code[:2]) or {}
    stage = "formal" if formal else "warning"
    identity = (previous["identity"] if previous.get("start") == start and previous.get("stage") == stage
                else f"{symbol}|{code[:2]}|{start}|{stamp}|{price}|{stage}")
    state["opportunities"][code[:2]] = dict(
        side=primary["side"], price=price, endpoint_time=stamp, identity=identity, start=start, stage=stage,
        limit=primary.get("invalidation_price"), observed_at=str(close), code=code,
        panel=result["display"].get("live_bsp_panel") or {},
    )
    if formal:
        turn = "底分型" if primary["side"] == "buy" else "顶分型"
        message = (f"{symbol} {code} 正式出现，{close:%H:%M} {turn}确认，转折价 {price}，"
                   f"收盘价 {last['close']}。分钟判定，全历史另行复核。")
    else:
        label = "小转大观察" if primary["anchor_evidence"].get("smaller_turn") else "当下候选"
        message = f"{symbol} {code} {label}，端点 {price}，{close:%H:%M} 收盘提示，可撤销。"
    opportunity = dict(code=code, side=primary["side"], stage=stage,
                       price=price, time=str(close), identity=identity,
                       endpoint_time=stamp, fractal_time=str(formed),
                       message=message)
    return done("current_opportunity", [opportunity])


evaluate_minute.RULES_REVISION = RULES_REVISION + "/" + live_signal_revision() + "/on-fractal-close-v1"
