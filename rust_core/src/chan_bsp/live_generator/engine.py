"""Unified entrypoint for the Ver9 Right-Edge Live BSP Generator.

Zero full-history BSP scanning, zero prefix replay. Computes:
  1. Dimension 1: Current Multi-Level Trend Type (现在的走势类型)
  2. Dimension 2: Current BSP Expectations (现在的买卖点预期)
  3. Dimension 3: Step-by-Step 5-Layer Interval Nesting (一步步区间套)
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Mapping, Sequence

from .common import (
    DEFAULT_MACD_WARMUP_BARS,
    RULES_REVISION,
    SCHEMA_VERSION,
    as_float,
    evidence_cutoff,
    extract_tail_klines_and_macd,
    parse_dt,
)
from .expectations import _has_first_anchor, build_current_bsp_expectations, remember_live_first_anchor
from .first_proof import bind_first, verified_firsts
from .current_return import current_return, observed_lower_turn
from .second_structure import projection_window
from .nesting import build_interval_nesting_ladder
from .trend_state import analyze_current_trend_state


def _earliest_needed_timestamp(
    trend_state: Mapping[str, Any],
    expectations: Mapping[str, Any],
) -> datetime | None:
    """Find the earliest timestamp needed across the bounded right-edge window."""
    candidates: list[datetime] = []
    l1 = trend_state["l1"]
    l0 = trend_state["l0"]

    for seg in l1.get("recent_confirmed_segments", [])[-4:]:
        dt = seg.get("t1_dt") or parse_dt(seg.get("t1"))
        if dt is not None:
            candidates.append(dt)
    if l1.get("active_tail") is not None:
        dt = l1["active_tail"].get("t1_dt") or parse_dt(l1["active_tail"].get("t1"))
        if dt is not None:
            candidates.append(dt)
    for c in l1.get("active_centers", []):
        dt = c.get("start_dt") or parse_dt(c.get("start_time"))
        if dt is not None:
            candidates.append(dt)
    for seg in l0.get("l0_segments_inside_current_l1", []):
        dt = seg.get("t1_dt") or parse_dt(seg.get("t1"))
        if dt is not None:
            candidates.append(dt)
    for exp in [expectations["primary"], *expectations["secondary"]]:
        for key in ("_target_leg", "_reference_leg"):
            leg = exp.get(key)
            if isinstance(leg, Mapping):
                dt = leg.get("t1_dt") or parse_dt(leg.get("t1"))
                if dt is not None:
                    candidates.append(dt)
    return min(candidates) if candidates else None


def _strip_internal_fields(obj: Any) -> Any:
    """Return a clean JSON-serializable copy without private ``_*`` or datetime keys."""
    if isinstance(obj, datetime):
        return obj.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(obj, Mapping):
        return {
            str(k): _strip_internal_fields(v)
            for k, v in obj.items()
            if not str(k).startswith("_") and not str(k).endswith("_dt")
        }
    if isinstance(obj, list):
        return [_strip_internal_fields(v) for v in obj]
    if isinstance(obj, tuple):
        return [_strip_internal_fields(v) for v in obj]
    return obj


def generate_live_bsp_snapshot(
    *,
    bundle: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]] = (),
    terminal_source: Mapping[str, Any] | None = None,
    prebuilt_macd_rows: Sequence[Mapping[str, Any]] | None = None,
    symbol: str = "",
    base_level: str = "",
    macd_warmup_bars: int = DEFAULT_MACD_WARMUP_BARS,
    first_anchors: Mapping[str, Any] | None = None,
    remember_first: bool = True,
    check_first_proof: bool = False,
    last_first_end: Mapping[str, str] | None = None,
    second_tracking: Mapping[str, Any] | None = None,
    lower_turn: Mapping[str, Any] | None = None,
    observed_endpoint: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate the complete 3-dimension right-edge live BSP snapshot.

    Parameters
    ----------
    bundle:
        Either a full V70 authoritative bundle (``levels``, ``centers_by_level``,
        ``watch_centers_by_level``, etc.) or a normalized lightweight dict built
        from exported MT5/A-share JSONs.
    klines:
        Closed K-line sequence (only the bounded right-edge tail + EMA warm-up
        slice is touched; historical bars are never iterated).
    terminal_source:
        Optional Rust native terminal source (``segments``, ``strokes``,
        ``fractals``) for Step 4 (笔) and Step 5 (K线分型) nesting.
    prebuilt_macd_rows:
        Optional pre-computed MACD rows aligned 1:1 with ``klines``.
    """
    t0 = time.perf_counter()

    latest_price = as_float(klines[-1].get("close")) if klines else None
    latest_time = str(klines[-1].get("time") or klines[-1].get("datetime") or "") if klines else ""

    # Dimension 1: Current Multi-Level Trend Type
    trend_state = analyze_current_trend_state(
        bundle,
        latest_price=latest_price,
        latest_time=latest_time,
    )

    # Dimension 2: Current BSP Expectations (bounded right-edge local lookback)
    # The exported, role-selected formal center lane excludes a connector's
    # nested overlap. Fall back only when the caller uses a compact bundle.
    formal_l1 = (bundle.get("mt5_centers_by_level") or {}).get("L1")
    approved = formal_l1.get("centers", ()) if isinstance(formal_l1, Mapping) else None
    if isinstance(formal_l1, Mapping):
        trend_state["_mt5_l1_previews"] = formal_l1.get("preview_centers") or ()
    latest = evidence_cutoff(terminal_source, parse_dt(trend_state["latest_time"]))
    level = (bundle.get("levels") or {}).get("L0") or {}
    check_first_proof = check_first_proof or bool(level.get("authoritative_chain_evidence"))
    anchors = dict(first_anchors or {})
    if check_first_proof:
        anchors = verified_firsts(anchors, trend_state, klines)
    if anchors:
        trend_state["_return_projection"] = (
            projection_window(level) if level.get("authoritative_chain_evidence")
            else bundle.get("_return_projection") if check_first_proof else None
        )
        trend_state["_second_tracking"] = second_tracking or {}
    expectations = build_current_bsp_expectations(
        trend_state, first_anchors=anchors, approved_centers=approved, closed_klines=klines,
    )
    primary_exp = expectations["primary"]
    code = primary_exp["bsp_type"]
    target = primary_exp.get("_target_leg") or {}
    already_seen = code in anchors and _has_first_anchor(anchors, target, code, latest)
    if code in ("1B", "1S") and target:
        primary_exp["anchor_evidence"].update(
            leg_start=target["t1"], leg_end=target["t2"], price=target["p2"])
    prior_end = parse_dt((last_first_end or {}).get(code))
    retired = (not already_seen and prior_end is not None and code in ("1B", "1S")
               and parse_dt(target.get("t2")) is not None and parse_dt(target["t2"]) <= prior_end)
    if retired or (already_seen and parse_dt(anchors[code]["observed_at"]) < latest):
        # The original first is evidence for the next pullback, not a new marker.
        name, action = ("一买", "反弹") if code == "1B" else ("一卖", "回落")
        primary_exp = expectations["primary"] = {
            "bsp_type": "WAIT", "stage": "WAIT_STRUCTURE", "side": "neutral",
            "formal_trend_bsp": False,
            "headline_cn": (f"原{name}依据当前不可用" if retired else
                            f"{name} {anchors[code]['price']:g} 已确认，等待首次{action}"),
            "watch_condition_cn": ("不从历史极值重新登记。" if retired else
                                  f"保留 {anchors[code]['observed_at']} 的{name}依据，等待首次{action}。"),
        }

    # Tail-only K-lines & MACD (never scan full history)
    if (already_seen or retired) and all(
        exp["stage"] != "WATCH_ZONE" for exp in [primary_exp, *expectations["secondary"]]
    ):
        tail_klines, tail_macd, tail_bar_offset = [], [], len(klines)
    else:
        earliest_dt = _earliest_needed_timestamp(trend_state, expectations)
        tail_klines, tail_macd, tail_bar_offset = extract_tail_klines_and_macd(
            klines,
            earliest_needed_dt=earliest_dt,
            warmup_bars=macd_warmup_bars,
            prebuilt_macd_rows=prebuilt_macd_rows,
        )

    # Dimension 3: Step-by-Step 5-Layer Interval Nesting on primary (and active secondary)
    primary_nesting = build_interval_nesting_ladder(
        trend_state,
        primary_exp,
        tail_klines=tail_klines,
        macd_rows=tail_macd,
        terminal_source=terminal_source,
    )
    # The L1 preview can still point at the prior high while the observed
    # children already describe a complete pullback to a new bottom (or vice versa).
    observation = current_return(trend_state, anchors, approved, klines, lower_turn)
    if observation:
        nested = build_interval_nesting_ladder(
            trend_state, observation, tail_klines=tail_klines, macd_rows=tail_macd,
            terminal_source=terminal_source,
        )
        if nested["final_stage"] == "DIVERGENCE_WARNING":
            prior_primary = primary_exp
            primary_exp = expectations["primary"] = observation
            code = observation["bsp_type"]
            primary_nesting = nested
            extras = [prior_primary, *expectations["secondary"]]
            expectations["secondary"] = [
                item for item in extras if item["bsp_type"] not in ("WAIT", code, code[:2])
                and item["side"] == observation["side"]
            ][:3]
    # Structure can stay valid for many bars. With no prior observation,
    # only a fractal at this close or the immediately preceding close can
    # start a notice. Never turn a newly loaded old endpoint into a first.
    endpoint_seen = None
    trigger = primary_nesting["steps"][-1]["evidence"]
    matched = trigger.get("matched_fractal") or {}
    endpoint = trigger.get("endpoint_contract") or {}
    formed = parse_dt(matched.get("formed_at_time"))
    opened = parse_dt(trend_state.get("latest_time"))
    if (check_first_proof and formed and opened and endpoint.get("valid")
            and primary_nesting["final_stage"] in ("DIVERGENCE_WARNING", "TRIGGERED")):
        key = dict(code=code[:2], price=endpoint["price"], time=endpoint["time"], formed=str(formed))
        if formed < opened and observed_endpoint != key:
            primary_nesting.update(final_stage="WAIT_STRUCTURE",
                                   final_stage_cn="旧分型仅作结构参考，不回填提醒",
                                   historical_endpoint_suppressed=True)
            primary_exp["headline_cn"] = "旧分型仅作结构参考，等待新的当下转折。"
        elif remember_first or observed_endpoint == key:
            endpoint_seen = key
    if remember_first and code in ("1B", "1S") and not already_seen and not retired:
        previous = anchors.get(code)
        anchors = remember_live_first_anchor(
            anchors, candidate=primary_exp, nesting=primary_nesting,
            latest=latest,
        )
        if check_first_proof and primary_nesting["final_stage"] == "TRIGGERED":
            warmup_start = tail_klines[0].get("time") or tail_klines[0].get("datetime")
            bound = (bind_first(code, anchors[code], trend_state, klines, warmup_start)
                     if anchors.get(code) is not previous else None)
            if bound:
                anchors[code] = bound
            else:
                anchors.pop(code, None)
                primary_nesting.update(final_stage="WATCH_ZONE",
                                       final_stage_cn="一类点原始证据不完整，继续观察",
                                       first_proof_missing=True)
    primary_exp["stage"] = primary_nesting["final_stage"]
    primary_exp["stage_cn"] = primary_nesting["final_stage_cn"]

    secondary_out: list[dict[str, Any]] = []
    for sec in expectations["secondary"]:
        sec_nesting = build_interval_nesting_ladder(
            trend_state,
            sec,
            tail_klines=tail_klines,
            macd_rows=tail_macd,
            terminal_source=terminal_source,
        )
        sec_clean = _strip_internal_fields(sec)
        sec_clean["stage"] = sec_nesting["final_stage"]
        sec_clean["stage_cn"] = sec_nesting["final_stage_cn"]
        sec_clean["nesting_summary"] = {
            "final_stage": sec_nesting["final_stage"],
            "final_stage_cn": sec_nesting["final_stage_cn"],
            "passed_steps": sec_nesting["passed_steps"],
            "total_steps": sec_nesting["total_steps"],
        }
        secondary_out.append(sec_clean)

    if remember_first and primary_nesting["final_stage"] != "TRIGGERED":
        lower_turn = observed_lower_turn(trend_state, primary_nesting, klines, latest) or lower_turn
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    return {
        "schema_version": SCHEMA_VERSION,
        "rules_revision": RULES_REVISION,
        "symbol": str(symbol or bundle.get("symbol") or ""),
        "base_level": str(base_level or bundle.get("base_level") or ""),
        "as_of_time": trend_state["latest_time"],
        "as_of_price": trend_state["latest_price"],
        "target_level": "L1",
        "historical_bsp_scan_skipped": True,
        "expectation_first_anchors": anchors,
        "observed_lower_turn": lower_turn,
        "observed_endpoint": endpoint_seen,
        "performance": {
            "elapsed_ms": elapsed_ms,
            "total_klines_supplied": len(klines),
            "tail_klines_evaluated": len(tail_klines),
            "tail_start_bar_offset": tail_bar_offset,
        },
        "dimension_1_trend_state": _strip_internal_fields(trend_state),
        "dimension_2_bsp_expectation": {
            "primary": _strip_internal_fields(primary_exp),
            "secondary": secondary_out,
        },
        "dimension_3_interval_nesting": _strip_internal_fields(primary_nesting),
    }
