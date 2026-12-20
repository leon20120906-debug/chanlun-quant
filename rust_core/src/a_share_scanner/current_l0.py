"""Single-level current A-share analysis. No history reconstruction or notification."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Mapping

from chan_bsp.live_generator.common import (
    STOCK_RULES_REVISION, normalize_center, normalize_segment, parse_dt, segment_direction,
)
from chan_bsp.live_generator.l0 import _diagnostic, evaluate_l0_setup
from chan_bsp.live_generator.structure_analyzer import analyze_sublevel_structure
from chan_bsp.live_generator.expectations import _confirmed_members_match, _same_price
from chan_recursive_engine.pipeline.l0_whole_priority import (
    RULE_VERSION, classify_l0_whole_priority, rule_configuration,
)
from chan_recursive_engine.pipeline.same_level_delivery import _pending_centers_from_selected_roles
from chan_recursive_engine.pipeline.same_level_recursive import canonicalize_root_l0_segments
from mt5_sync_support.runtime import run_rust_l0

from .position_ledger import attach_holding_evidence, held_sell_candidate_verified
from .current_priority import first_buy_watch
from .current_second import detect_current_sublevel_point, follow_second

ROOT = Path(__file__).resolve().parents[3]
REVISION = f"stock_5m_l0_v2/{RULE_VERSION}/{STOCK_RULES_REVISION}"


def can_scan_sell(*, symbol: str, ledger: Mapping[str, Any], bar_time: str, now: datetime) -> bool:
    """Check the holding before any sell setup, including its validity at decision time."""
    return bool(holding_key(symbol=symbol, ledger=ledger, bar_time=bar_time, now=now))


def holding_key(*, symbol, ledger, bar_time, now):
    """Keep the same open lots across ledger refreshes without storing their identifiers."""
    if not ledger.get("positions"):
        return None
    as_of, close = parse_dt(ledger.get("as_of")), parse_dt(bar_time)
    if not as_of or not close or not as_of <= close <= now:
        return None
    probe = {"side": "sell", "symbol": symbol, "confirmation_time": bar_time,
             "snapshot_evaluated_at": now.isoformat(sep=" ", timespec="seconds")}
    match = attach_holding_evidence(probe, ledger)
    if not match:
        return None
    lots = [(p["position_id"], p["opened_at"]) for p in match["holding_evidence"]["matched_positions"]]
    return hashlib.sha256(json.dumps([symbol, lots]).encode()).hexdigest()


def _anchor_digest(anchor, rows):
    start, end = anchor.get("proof_start"), anchor.get("observed_at")
    if not isinstance(start, str) or not isinstance(end, str):
        return None
    clocks = (start, anchor.get("leg_start"), anchor.get("leg_end"), anchor.get("fractal_time"), end)
    if not all(isinstance(stamp, str) for stamp in clocks) or not (
        start <= clocks[1] < clocks[2] < clocks[3] <= end
    ):
        return None
    window = [(b["time"], b["open"], b["high"], b["low"], b["close"])
              for b in rows if start <= b["time"] <= end]
    if len(window) < 2 or window[0][0] != start or window[-1][0] != end:
        return None
    proof = {key: value for key, value in anchor.items() if key != "bars_sha256"}
    return hashlib.sha256(json.dumps([proof, window], sort_keys=True, allow_nan=False).encode()).hexdigest()


def _prior_anchors(previous, symbol, rows, sell_enabled):
    """Only the last actually observed first trigger per side may authorize a second."""
    if not previous or previous.get("symbol") != symbol or previous.get("revision") != REVISION:
        return {}
    anchors = previous.get("anchors")
    if not isinstance(anchors, Mapping):
        return {}
    valid = {}
    for code in (("1B", "1S") if sell_enabled else ("1B",)):
        anchor = anchors.get(code)
        if not isinstance(anchor, Mapping) or anchor.get("source") != "live_l0_first_trigger":
            continue
        digest = _anchor_digest(anchor, rows)
        if digest and digest == anchor.get("bars_sha256"):
            valid[code] = dict(anchor)
    return valid


def _current_centers(unit, members, by_idx):
    """Separate open observations from fixed cores with a proven L0 departure."""
    if not members:
        return [], None
    selected = _pending_centers_from_selected_roles(
        unit=unit, child_indices=members, source_by_idx=by_idx,
        parent_idx=unit["final_unit_id"], direction=unit["direction"], observe_open_l2=True)
    formed = unit.get("formed_live_structure_evidence") or {}
    # A complete L0 departure does not complete or promote its containing walk.
    complete_leave = (
        unit.get("forming_kind") == "formed_live"
        and formed.get("hard_structure_gate") == "pass"
        and formed.get("terminal_endpoint_qualified") is True
        and list(formed.get("range") or ()) == [members[0], members[-1]]
    )
    centers = []
    third = None
    for center in selected:
        start, end = center["start_seg_idx"], center["end_seg_idx"]
        eligible = (
            complete_leave and not center.get("watch_only")
            and center.get("center_fact_source") == "complete_walk_role_parser_v2"
            and center.get("leave_global_indices") == [members[-1]]
            and end + 1 == members[-1] and center is selected[-1]
        )
        fact = normalize_center(dict(
            center, is_sure=eligible, watch_only=not eligible, parent_source_level_local_indices=members,
            start_time=by_idx[start]["t1"], end_time=by_idx[end]["t2"],
        ), len(centers))
        # Exact contact can be a valid structural observation. It supplies no
        # tradable range, and must not expose a preceding center as current.
        if fact["zd"] == fact["zg"]:
            return None, None
        if not _confirmed_members_match(fact, [by_idx[i] for i in members]):
            raise ValueError("L0_selected_center_members_mismatch")
        centers.append(fact)
        if eligible:
            third = fact
    return centers, third


def _closed_fractals(native, rows, tail):
    """Rust adds the period to an opening stamp. TDX already stamps each bar at close."""
    if native.get("as_of_bar_time") != rows[-1]["time"]:
        raise ValueError("terminal_source_clock_mismatch")
    out = []
    for raw in reversed(native.get("fractals") or []):
        idx = raw.get("formed_at_bar_idx")
        if type(idx) is not int or not 0 <= idx < len(rows):
            continue
        actual = rows[idx]["time"]
        if actual < tail["t2"]:
            break
        closed = parse_dt(actual)
        if parse_dt(raw.get("formed_at_time")) not in (closed, closed + timedelta(minutes=5)):
            continue
        if (raw.get("right") or {}).get("raw_end_bar_idx") != idx:
            continue
        out.append(dict(raw, formed_at_time=actual))
    return out[::-1]


def _closed_fractals_since(native, rows, start):
    """All causally closed K fractals inside one native pending span."""
    if native.get("as_of_bar_time") != rows[-1]["time"]:
        raise ValueError("terminal_source_clock_mismatch")
    left = parse_dt(start)
    cutoff = parse_dt(rows[-1]["time"])
    if left is None or cutoff is None:
        return []
    out = []
    for raw in native.get("fractals") or []:
        idx = raw.get("formed_at_bar_idx")
        middle = raw.get("middle") or {}
        middle_time = parse_dt(middle.get("time_begin"))
        if type(idx) is not int or not 0 <= idx < len(rows) or middle_time is None:
            continue
        actual = rows[idx]["time"]
        closed = parse_dt(actual)
        if not left <= middle_time <= cutoff:
            continue
        if parse_dt(raw.get("formed_at_time")) not in (closed, closed + timedelta(minutes=5)):
            continue
        if (raw.get("right") or {}).get("raw_end_bar_idx") != idx:
            continue
        out.append(dict(raw, formed_at_time=actual))
    return out


def _evaluate_native(*, symbol, rows, native_payload, anchors, allow_sell=True):
    no_signal = dict(
        status="NO_CURRENT_SIGNAL", recommendation=None, anchors=anchors,
        diagnostic=_diagnostic(
            "L0_TAIL_NOT_READY", "当前 L0 右端还没有形成一段已确认走势加一段生成走势。",
            "等待前一段确认、当前反向段继续生成。",
            checks=[{
                "code": "l0_tail", "label_cn": "当前 L0 右端",
                "state": "WAIT", "detail_cn": "需要已确认前段与未确认当前段相邻。",
            }],
        ),
    )
    raw = native_payload["segments"]
    single_pending = bool(
        len(raw) >= 2 and raw[-2].get("is_sure") is True and raw[-1].get("is_sure") is False)
    double_pending = bool(
        len(raw) >= 3 and raw[-3].get("is_sure") is True
        and raw[-2].get("is_sure") is False and raw[-1].get("is_sure") is False
        and segment_direction(raw[-2]) != segment_direction(raw[-1]))
    counterturn_pending = bool(
        len(raw) >= 4 and raw[-3].get("is_sure") in (True, False)
        and raw[-2].get("is_sure") is False and raw[-1].get("is_sure") is False
        and segment_direction(raw[-3]) != segment_direction(raw[-2])
        and segment_direction(raw[-2]) != segment_direction(raw[-1]))
    if not single_pending and not double_pending and not counterturn_pending:
        return no_signal
    config = rule_configuration()
    if config.get("ruleset") != "ver9" or config.get("endpoint_policy") != "legacy_compatible":
        raise ValueError("current_L0_requires_ver9_legacy_compatible")
    source = canonicalize_root_l0_segments(raw)
    def anchor_matches(departure_row, return_row):
        first_code = "1B" if segment_direction(return_row) == "down" else "1S"
        first = anchors.get(first_code) or {}
        return bool(
            first.get("source") == "live_l0_first_trigger"
            and parse_dt(first.get("leg_end")) == parse_dt(departure_row.get("t1"))
            and _same_price(first.get("price"), departure_row.get("p1"))
        )

    prefer_counterturn = bool(
        counterturn_pending
        and anchor_matches(raw[-3], raw[-2])
        and not anchor_matches(raw[-2], raw[-1])
    )
    observation = double_pending or counterturn_pending
    if double_pending and not prefer_counterturn:
        departure = normalize_segment(source[-2], len(source)-1)
        tail = normalize_segment(source[-1], len(source))
        counterturn = None
        departure_in_confirmed = False
        confirmed = source[:-2]
        expected_suffix = raw[-2:]
    elif counterturn_pending:
        departure = normalize_segment(source[-3], len(source)-2)
        tail = normalize_segment(source[-2], len(source)-1)
        counterturn = normalize_segment(source[-1], len(source))
        departure_in_confirmed = True
        confirmed = source[:-2]
        expected_suffix = raw[-3:]
    else:
        departure = None
        tail = normalize_segment(source[-1], len(source))
        counterturn = None
        departure_in_confirmed = False
        confirmed = source[:-1]
        expected_suffix = raw[-1:]
    # One classification of the confirmed L0 domain. The current virtual leg is
    # used only to test the current setup and cannot confirm its own departure.
    partition = classify_l0_whole_priority(confirmed, symbol=symbol, base_level="L0")
    validation = partition["validation"]
    if partition.get("rule_version") != RULE_VERSION or not all(validation.get(k) is True for k in (
        "is_valid_full_cover", "all_selected_walks_hard_clean", "no_duplicate_segment_coverage",
        "all_known_segments_covered", "pending_only_at_physical_right",
    )):
        raise ValueError("invalid_current_L0_partition")
    units = partition["final_units"]
    current = units[-1]
    pending_start = tail if departure_in_confirmed else departure if departure is not None else tail
    current_kind = current.get("unit_type")
    scoped = (
        current.get("end_seg_idx") == pending_start["idx"] - 1
        and (
            current_kind in ("walk", "residual", "boundary_pending")
            if observation else (
                current_kind == "boundary_pending"
                and current.get("boundary_pending_side") in ("suffix", "both")
            )
        )
    )
    if not scoped:
        return dict(no_signal, diagnostic=_diagnostic(
            "CURRENT_WALK_SCOPE_WAIT", "当前 L0 生成段尚未落在正式走势右边界。",
            "等待正式走势划分把当前生成段纳入最右端观察范围。",
            checks=[{
                "code": "current_walk_scope", "label_cn": "当前走势范围",
                "state": "WAIT", "detail_cn": "当前生成段还不能和正式右端逐段对应。",
            }],
        ))
    by_idx = {s["idx"]: s for s in source}
    members = current["segment_indices"]
    if any(by_idx[i].get("is_sure") is not True for i in members):
        return dict(no_signal, diagnostic=_diagnostic(
            "CURRENT_WALK_MEMBERS_WAIT", "当前走势包含尚未确认的历史成员。",
            "等待走势成员逐段确认后再判定买卖点。",
            checks=[{
                "code": "confirmed_members", "label_cn": "走势成员确认",
                "state": "WAIT", "detail_cn": "当前走势成员尚未全部确认。",
            }],
        ))
    centers, third = _current_centers(current, members, by_idx)
    if centers is None:
        return dict(
            no_signal, status="WAIT_CENTER_RANGE",
            diagnostic=_diagnostic(
                "CENTER_RANGE_TOUCH", "当前中枢上下沿重合，暂时没有可交易区间。",
                "等待后续 L0 段把中枢区间拉开后再分析。",
                checks=[{
                    "code": "center_range", "label_cn": "中枢区间",
                    "state": "WAIT", "detail_cn": "中枢上沿与下沿相同。",
                }],
            ),
        )
    # A second may refer to the just-completed first. Its centers never enter the current walk.
    first_idx = min(members[0] if members else tail["idx"], max(1, tail["idx"] - 4))
    first = anchors.get("1B" if tail["direction"] == "down" else "1S") or {}
    origin = first.get("origin_center") or {}
    start = origin.get("start_seg_idx")
    if type(start) is int and start > 0 and origin.get("end_seg_idx") == tail["idx"] - 3:
        first_idx = min(first_idx, start)
    pending_offset = -1 if departure_in_confirmed else -2 if observation else -1
    recent = [
        normalize_segment(s, s["idx"])
        for s in source[first_idx-1:pending_offset] if s["is_sure"] is True
    ]
    native = native_payload["terminal_source"]
    terminals = native["segments"][-len(expected_suffix):]
    expected = expected_suffix
    if len(terminals) != len(expected) or any(
        any(actual.get(k) != source_row.get(k) for k in ("idx", "p1", "p2", "t1", "t2", "is_sure"))
        for actual, source_row in zip(terminals, expected)
    ):
        raise ValueError("L0_terminal_segment_mismatch")
    observed_terminals = terminals[:2] if counterturn_pending else terminals
    observed_departure = (
        normalize_segment(dict(observed_terminals[0], idx=departure["idx"]), departure["idx"])
        if observation else None
    )
    observed_return = (
        normalize_segment(dict(observed_terminals[1], idx=tail["idx"]), tail["idx"])
        if observation else tail
    )
    ranges = [row.get("constituent_stroke_indices") or [] for row in observed_terminals]
    if any(not ids or ids != list(range(ids[0], ids[-1]+1)) for ids in ranges):
        return dict(no_signal, diagnostic=_diagnostic(
            "INTERNAL_STROKES_UNAVAILABLE", "当前 L0 末段没有完整、连续的内部笔来源。",
            "等待末段内部笔来源连续后再核对内部背驰。",
            checks=[{
                "code": "stroke_membership", "label_cn": "内部笔来源",
                "state": "WAIT", "detail_cn": "内部笔编号缺失或不连续。",
            }],
        ))
    ids = [idx for group in ranges for idx in group]
    if len(ids) != len(set(ids)) or any(a+1 != b for a,b in zip(ids,ids[1:])):
        raise ValueError("L0_pending_stroke_ranges_not_contiguous")
    by_stroke = {row["idx"]: row for row in native["strokes"]}
    strokes = [by_stroke.get(idx) for idx in ids]
    if any(row is None for row in strokes):
        raise ValueError("L0_stroke_membership_mismatch")
    fractals = (
        _closed_fractals_since(native, rows, tail["t1"])
        if observation else _closed_fractals(native, rows, tail)
    )
    sublevel = (
        detect_current_sublevel_point(
            anchors=anchors, center=centers[-1] if centers else None,
            departure=observed_departure, returned=observed_return, strokes=strokes,
            fractals=fractals, rows=rows,
        )
        if observation else
        {"recommendation": None, "candidate": None, "second_status": None}
    )
    if (not observation and single_pending and anchor_matches(raw[-2], raw[-1])
            and len(native["segments"]) >= 2):
        actual_pair = native["segments"][-2:]
        expected_pair = raw[-2:]
        if len(actual_pair) != len(expected_pair) or any(
            any(actual.get(k) != expected_row.get(k)
                for k in ("idx", "p1", "p2", "t1", "t2", "is_sure"))
            for actual, expected_row in zip(actual_pair, expected_pair)
        ):
            raise ValueError("L0_single_pending_pair_mismatch")
        pair_ranges = [row.get("constituent_stroke_indices") or [] for row in actual_pair]
        pair_ids = [idx for group in pair_ranges for idx in group]
        if (
            all(ids and ids == list(range(ids[0],ids[-1]+1)) for ids in pair_ranges)
            and len(pair_ids) == len(set(pair_ids))
            and all(a+1 == b for a,b in zip(pair_ids,pair_ids[1:]))
        ):
            pair_strokes = [by_stroke.get(idx) for idx in pair_ids]
            if not any(row is None for row in pair_strokes):
                pair_fractals = _closed_fractals_since(native, rows, tail["t1"])
                sublevel = detect_current_sublevel_point(
                    anchors=anchors, center=centers[-1] if centers else None,
                    departure=normalize_segment(
                        dict(actual_pair[0], idx=source[-2]["idx"]), source[-2]["idx"]),
                    returned=normalize_segment(
                        dict(actual_pair[1], idx=source[-1]["idx"]), source[-1]["idx"]),
                    strokes=pair_strokes, fractals=pair_fractals, rows=rows,
                )
    if observation:
        result = dict(no_signal, diagnostic=_diagnostic(
            "DOUBLE_PENDING_CURRENT_RETURN",
            "首段与第一次回试均在生成，正在核对各自真实笔来源。",
            "每根闭合 5 分钟 K 线检查回试力度、分型和失效边界。",
        ))
    elif not allow_sell and tail["direction"] == "up":
        result = dict(no_signal, diagnostic=_diagnostic(
            "SELL_SCAN_SKIPPED_UNHELD", "当前 L0 向上，未持仓股票不确认卖点。",
            "仍检查当前末段内部是否出现可撤销的买点候选。",
            evidence={"terminal_direction": "up"},
        ))
    else:
        result = evaluate_l0_setup(
            recent=recent, tail=tail, centers=centers, third_center=third, rows=rows,
            strokes=strokes, fractals=fractals, first_anchors=anchors)
    candidate = sublevel.get("candidate")
    if (isinstance(candidate, Mapping) and (candidate["side"] == "buy" or allow_sell)
            and not result.get("recommendation")):
        result["current_sublevel_candidate"] = candidate
        result["_sublevel_second_status"] = sublevel.get("second_status")
        result.update(
            status="CURRENT_SUBLEVEL_CANDIDATE",
            diagnostic=_diagnostic(
                "CURRENT_SUBLEVEL_CANDIDATE",
                f"{candidate['bsp_code']} 下级转折候选已经出现，父级 L0 尚未落段。",
                "每根闭合 5 分钟 K 线复核。触及失效价或结构改写立即撤下。",
                candidate_code=candidate["bsp_code"],
                checks=[{
                    "code": "sublevel_first_point", "label_cn": "下级转折",
                    "state": "PASS", "detail_cn": "笔级离开和首次回试结构、力度及端点分型已经确认。",
                }],
                evidence={
                    "endpoint": candidate["price"],
                    "invalidation_price": candidate["invalidation_price"],
                    "revocable": True,
                    "a_share_pen_approximation": True,
                    "divergence_confirmed": candidate["sublevel_return"]["divergence_confirmed"],
                    "reference_area": candidate["sublevel_return"]["reference_area"],
                    "current_area": candidate["sublevel_return"]["current_area"],
                },
            ),
        )
    if not observation and centers and len(recent) >= 2:
        center = centers[-1]
        if center["start_seg_idx"] <= recent[-2]["idx"] < recent[-1]["idx"] <= center["end_seg_idx"]:
            result["_second_inside_center"] = ("1B" if tail["direction"] == "down" else "1S",)
    watch = None if observation else first_buy_watch(
        result=result, direction=current["direction"], recent=recent,
        tail=tail, centers=centers, strokes=strokes, rows=rows)
    if watch is not None:
        result["first_buy_watch"] = watch
    signal = result.get("recommendation")
    if signal and signal["side"] == "buy":
        # Keep chart evidence from this exact decision. Rendering never reloads
        # prices, scans earlier signals or infers a different set of strokes.
        leg_fields = ("idx", "t1", "t2", "p1", "p2", "low", "high", "is_sure")
        pen_boxes = analyze_sublevel_structure(strokes, target_direction="down", unit_label="笔")["centers"]
        signal["chart"] = {
            "legs": [{k: r[k] for k in leg_fields} for r in source],
            "centers": [{k: c[k] for k in ("start_seg_idx", "end_seg_idx", "zd", "zg")} for c in centers],
            "strokes": [{k: r[k] for k in ("idx", "t1", "t2", "p1", "p2")} for r in strokes],
            "pen_centers": [dict(t1=strokes[c["start_pos"]]["t1"], t2=strokes[c["end_pos"]]["t2"],
                                 zd=c["zd"], zg=c["zg"]) for c in pen_boxes],
            "bars": [{k: b[k] for k in ("time", "open", "high", "low", "close")}
                     for b in rows if b["time"] >= tail["t1"]],
        }
    result["current_walk"] = {
        "direction": current["direction"], "center_count": len(centers),
        "terminal_direction": tail["direction"], "stroke_count": len(strokes),
        "pending_segment_count": 3 if counterturn is not None else 2 if observation else 1,
        "counterturn_direction": counterturn["direction"] if counterturn is not None else None,
    }
    return result


def analyze_current_l0(*, symbol: str, rows: list[dict], ledger: dict, now: datetime,
                       previous: dict | None, work_dir: Path) -> dict:
    """One closed 5M snapshot. An unheld upward leg never enters a sell detector."""
    if len(rows) < 800 or parse_dt(rows[-1]["time"]) > now:
        raise ValueError("requires_800_closed_5M_bars")
    stamp = rows[-1]["time"]
    lots = holding_key(symbol=symbol, ledger=ledger, bar_time=stamp, now=now)
    sell_enabled = bool(lots)
    anchors = _prior_anchors(previous, symbol, rows, sell_enabled)
    if not lots or anchors.get("1S", {}).get("holding_key") != lots:
        anchors.pop("1S", None)
    work_dir.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=work_dir.name + "_", dir=work_dir.parent) as scratch:
        native = run_rust_l0(
            rows, Path(scratch) / "stock_5M.csv", str(ROOT / "rust_core/target/release/seg_runner.exe"),
            "5M", 300, reconcile_stale_segments=True)
    if native.get("bar_count") != len(rows) or not native.get("segments"):
        raise ValueError("incomplete_native_L0_source")
    direction = segment_direction(native["segments"][-1])
    if direction not in ("up", "down"):
        raise ValueError("invalid_L0_direction")
    if direction == "up" and not sell_enabled and len(native["segments"]) < 2:
        result = dict(
            status="NO_CURRENT_SIGNAL", recommendation=None, anchors=anchors,
            diagnostic=_diagnostic(
                "SELL_SCAN_SKIPPED_UNHELD", "当前 L0 向上，未持仓股票不确认卖点。",
                "当前来源也不足以检查末段内部的买点候选。",
                evidence={"terminal_direction": "up"},
            ),
        )
        return dict(result, symbol=symbol, as_of_time=stamp, sell_enabled=False,
                    state={"symbol": symbol, "revision": REVISION, "as_of_time": stamp, "anchors": {}})
    result = _evaluate_native(
        symbol=symbol, rows=rows, native_payload=native, anchors=anchors,
        allow_sell=sell_enabled,
    )
    signal = result["recommendation"]
    if signal and signal["side"] == "sell":
        candidate = dict(signal, symbol=symbol, event_id=f"{symbol}|{stamp}|{signal['bsp_code']}",
                         event_revision=REVISION, snapshot_evaluated_at=now.isoformat(sep=" ", timespec="seconds"))
        proof = attach_holding_evidence(candidate, ledger)
        if not sell_enabled or not proof or not held_sell_candidate_verified(proof):
            result.update(
                status="NO_CURRENT_SIGNAL", recommendation=None, anchors=anchors,
                diagnostic=_diagnostic(
                    "SELL_HOLDING_RECHECK_FAILED", "卖点已出现，但最终持仓复核未通过，信号已撤下。",
                    "核对持仓账本有效期、可卖数量和当前持仓状态。",
                ),
            )
        else:
            signal["holding_exit_only"] = True
    candidate = result.get("current_sublevel_candidate")
    if isinstance(candidate, Mapping) and candidate.get("side") == "sell" and not sell_enabled:
        result.pop("current_sublevel_candidate", None)
        result.pop("_sublevel_second_status", None)
    kept, tracks = {}, []
    for code, anchor in result.pop("anchors").items():
        if code == "1S":
            if not sell_enabled:
                continue
            anchor = dict(anchor, holding_key=lots)
        old = anchors.get(code)
        if old and all(old.get(k) == anchor.get(k) for k in ("leg_start", "leg_end", "price", "start_price")):
            anchor = old  # Preserve the first actual observation, even on repeated confirmation.
        digest = _anchor_digest(anchor, rows)
        if not digest:
            continue
        track = follow_second(code, anchor, native["segments"], rows, result)
        tracks.append(track)
        if track["active"]:
            kept[code] = dict(anchor, bars_sha256=digest)
    result.pop("_second_inside_center", None)
    result.pop("_sublevel_second_status", None)
    if tracks:
        result["second_tracks"] = tracks
    if signal and signal.get("bsp_code", "").startswith("2") and not any(
            t["stage"] == "CONFIRMED" and t["code"] == signal["bsp_code"][:2] for t in tracks):
        result.update(status="NO_CURRENT_SIGNAL", recommendation=None, diagnostic=_diagnostic(
            "SECOND_NOT_VERIFIED", "首次回试与原一类点未能完整对应。", "等待新的有效结构。"))
    return dict(result, symbol=symbol, as_of_time=stamp, sell_enabled=sell_enabled,
                state={"symbol": symbol, "revision": REVISION, "as_of_time": stamp, "anchors": kept})
