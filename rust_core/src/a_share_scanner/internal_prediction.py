"""Current-prefix pen-center MACD observations inside one native L0 parent.

This advisory model is deliberately separate from the formal L0-L4 movement
classifier. It compares same-direction moves between pen centers and the
current terminal move. Center upgrade, DD/GG and formal BSP legality are not
inputs to this model.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Mapping, Sequence

from chan_bsp.macd import completed_leg_directional_macd_area_proxy
from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION
from chan_recursive_engine.signals.macd_divergence import build_segment_macd_metrics_by_idx


MODEL = "native_parent_pen_intercenter_macd_area_v1"


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or row.get("dir") or "").strip().lower()
    return value if value in {"up", "down"} else ""


def _time(value: Any) -> datetime:
    return datetime.fromisoformat(str(value or "").strip().replace("Z", "+00:00"))


def _same_price(left: Any, right: Any) -> bool:
    try:
        a, b = float(left), float(right)
    except (TypeError, ValueError):
        return False
    return (math.isfinite(a) and math.isfinite(b)
            and math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-8))


def _confirmed(row: Mapping[str, Any]) -> bool:
    return row.get("is_sure") is True and row.get("is_virtual") is not True


def _range(row: Mapping[str, Any]) -> tuple[float, float]:
    first, second = float(row["p1"]), float(row["p2"])
    return min(first, second), max(first, second)


def _touches(row: Mapping[str, Any], *, zd: float, zg: float) -> bool:
    low, high = _range(row)
    return max(low, zd) <= min(high, zg)


def _span(pens: Sequence[Mapping[str, Any]], *, idx: int, direction: str,
          kind: str) -> dict[str, Any]:
    return {
        "idx": idx,
        "t1": pens[0]["t1"], "t2": pens[-1]["t2"],
        "p1": pens[0]["p1"], "p2": pens[-1]["p2"],
        "direction": direction,
        "native_stroke_indices": [int(p["idx"]) for p in pens],
        "pen_positions": [int(p["_position"]) for p in pens],
        "interval_kind": kind,
    }


def _validate_parent(
    strokes: Sequence[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]],
    parent: Mapping[str, Any],
) -> tuple[str, list[dict[str, Any]], str | None]:
    if not strokes or not rows:
        return "", [], "parent_or_rows_missing"
    direction = _direction(parent)
    if direction not in {"up", "down"}:
        return "", [], "parent_direction_unavailable"
    try:
        member_ids = [int(value) for value in parent.get("constituent_stroke_indices") or []]
        stroke_ids = [int(row["idx"]) for row in strokes]
    except (KeyError, TypeError, ValueError):
        return direction, [], "parent_stroke_indices_invalid"
    if (not member_ids or member_ids != stroke_ids
            or stroke_ids != list(range(stroke_ids[0], stroke_ids[-1] + 1))
            or len(stroke_ids) != len(set(stroke_ids))):
        return direction, [], "parent_stroke_members_not_exact_current_parent"

    bound: list[dict[str, Any]] = []
    try:
        for position, raw in enumerate(strokes, start=1):
            pen = dict(raw)
            begin, end = int(pen["begin_bar_idx"]), int(pen["end_bar_idx"])
            pen_direction = _direction(pen)
            if pen_direction not in {"up", "down"} or not 0 <= begin < end < len(rows):
                return direction, [], "stroke_outside_closed_prefix"
            if (_time(pen.get("t1")) != _time(rows[begin].get("time"))
                    or _time(pen.get("t2")) != _time(rows[end].get("time"))):
                return direction, [], "stroke_bar_time_mismatch"
            begin_key, end_key = (("high", "low") if pen_direction == "down"
                                  else ("low", "high"))
            if (not _same_price(pen.get("p1"), rows[begin].get(begin_key))
                    or not _same_price(pen.get("p2"), rows[end].get(end_key))):
                return direction, [], "stroke_bar_price_mismatch"
            pen["_position"] = position
            bound.append(pen)
        for left, right in zip(bound, bound[1:]):
            if (int(left["end_bar_idx"]) != int(right["begin_bar_idx"])
                    or _time(left.get("t2")) != _time(right.get("t1"))
                    or not _same_price(left.get("p2"), right.get("p1"))
                    or _direction(left) == _direction(right)):
                return direction, [], "stroke_chain_not_contiguous_alternating"
        if (_direction(bound[0]) != direction or _direction(bound[-1]) != direction
                or int(parent["begin_bar_idx"]) != int(bound[0]["begin_bar_idx"])
                or int(parent["end_bar_idx"]) != int(bound[-1]["end_bar_idx"])
                or _time(parent.get("t1")) != _time(bound[0].get("t1"))
                or _time(parent.get("t2")) != _time(bound[-1].get("t2"))
                or not _same_price(parent.get("p1"), bound[0].get("p1"))
                or not _same_price(parent.get("p2"), bound[-1].get("p2"))):
            return direction, [], "parent_stroke_geometry_mismatch"
    except (KeyError, TypeError, ValueError, IndexError):
        return direction, [], "parent_stroke_binding_invalid"
    return direction, bound, None


def _centers(pens: Sequence[Mapping[str, Any]], *, direction: str) -> list[dict[str, Any]]:
    """Find earliest non-overlapping confirmed three-pen fixed-ZD/ZG cores."""
    opposite = "up" if direction == "down" else "down"
    centers: list[dict[str, Any]] = []
    cursor = 0
    while cursor + 2 < len(pens):
        core = list(pens[cursor:cursor + 3])
        if (_direction(core[0]) != opposite or not all(_confirmed(pen) for pen in core)):
            cursor += 1
            continue
        lows, highs = zip(*(_range(pen) for pen in core))
        zd, zg = max(lows), min(highs)
        if zd > zg:
            cursor += 1
            continue
        end = cursor + 2
        probe = end + 1
        while probe + 1 < len(pens):
            pair = pens[probe:probe + 2]
            if (not all(_confirmed(pen) for pen in pair)
                    or not all(_touches(pen, zd=zd, zg=zg) for pen in pair)):
                break
            end = probe + 1
            probe += 2
        members = list(pens[cursor:end + 1])
        centers.append({
            "center_id": len(centers) + 1,
            "zd": zd, "zg": zg,
            "core_stroke_indices": [int(pen["idx"]) for pen in core],
            "member_stroke_indices": [int(pen["idx"]) for pen in members],
            "core_pen_positions": [int(pen["_position"]) for pen in core],
            "member_pen_positions": [int(pen["_position"]) for pen in members],
            "start_pen_position": cursor + 1,
            "end_pen_position": end + 1,
            "extension_pair_count": (len(members) - 3) // 2,
            "fixed_core_range": True,
        })
        cursor = end + 1
    return centers


def _closed_connector(pens: Sequence[Mapping[str, Any]], *, start: int, end: int,
                      direction: str, idx: int) -> dict[str, Any] | None:
    if start > end:
        return None
    chain = list(pens[start:end + 1])
    if (not all(_confirmed(pen) for pen in chain)
            or _direction(chain[0]) != direction or _direction(chain[-1]) != direction):
        return None
    return _span(chain, idx=idx, direction=direction, kind="closed_intercenter_connector")


def analyze_internal_prediction(*, strokes: Sequence[Mapping[str, Any]],
                                rows: Sequence[Mapping[str, Any]],
                                parent: Mapping[str, Any], symbol: str,
                                macd_rows: Sequence[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """Analyze only the pens currently owned by ``parent`` at this prefix."""
    result: dict[str, Any] = {
        "model": MODEL, "rule_version": RULE_VERSION,
        "qualified": False, "terminal_qualified": False,
        "historical_divergence": False,
        "status": "INSUFFICIENT_EVIDENCE", "reasons": [],
        "formal_bsp": False, "formal_completion": False, "execution_claimed": False,
        "strict_lower_level_trend_claimed": False,
        "strict_internal_structure_verified": False,
        "parent_native_segment_idx": parent.get("idx"),
        "source_stroke_indices": [row.get("idx") for row in strokes],
        "source_stroke_count": len(strokes),
        "coordinate_lane": "current_native_parent_child_pens_only",
        "analysis_scope": "current_prefix_parent_bound_pen_centers_and_intercenter_moves",
        "strength_policy": "same_direction_intercenter_directional_MACD_area_only",
        "center_policy": "fixed_ZD_ZG_three_confirmed_pens_no_DD_GG_or_upgrade",
        "classifier_calls": 0,
        "as_of_market_time": ((rows[-1].get("closed_at") or rows[-1].get("time")) if rows else None),
        "success_probability": {"status": "UNKNOWN", "value": None,
                                "reason": "no_representative_out_of_sample_calibration"},
    }
    direction, pens, invalid = _validate_parent(strokes, rows, parent)
    result["direction"] = direction or None
    result["source_binding"] = {
        "valid": invalid is None,
        "method": "exact_parent_members_geometry_and_current_closed_prefix",
        "reason": invalid,
    }
    result["whole_parent_exact_once"] = invalid is None
    if invalid:
        result["reasons"] = [invalid]
        return result

    centers = _centers(pens, direction=direction)
    result["centers"] = centers
    if not centers:
        result["reasons"] = ["confirmed_pen_center_missing"]
        return result

    connectors: list[dict[str, Any]] = []
    for previous, current in zip(centers, centers[1:]):
        connector = _closed_connector(
            pens,
            start=int(previous["end_pen_position"]),
            end=int(current["start_pen_position"]) - 2,
            direction=direction,
            idx=len(connectors) + 1,
        )
        if connector is not None:
            connector["from_center_id"] = previous["center_id"]
            connector["to_center_id"] = current["center_id"]
            connectors.append(connector)
    result["intercenter_connectors"] = connectors

    last_center = centers[-1]
    terminal_pens = list(pens[int(last_center["end_pen_position"]):])
    terminal: dict[str, Any] | None = None
    if (terminal_pens and _direction(terminal_pens[0]) == direction
            and _direction(terminal_pens[-1]) == direction
            and int(terminal_pens[-1]["idx"]) == int(pens[-1]["idx"])
            and _time(terminal_pens[-1].get("t2")) == _time(parent.get("t2"))
            and _same_price(terminal_pens[-1].get("p2"), parent.get("p2"))
            and all(_confirmed(pen) for pen in terminal_pens[:-1])):
        terminal = _span(
            terminal_pens, idx=len(connectors) + 1,
            direction=direction, kind="current_terminal_leave",
        )
        terminal.update({
            "after_center_id": last_center["center_id"],
            "partial": not _confirmed(terminal_pens[-1]),
            "revocable": True,
            "bound_to_current_parent_endpoint": True,
        })
    result["current_terminal_interval"] = terminal

    metric_spans = [dict(connector) for connector in connectors]
    if terminal is not None:
        metric_spans.append(dict(terminal))
    metrics = build_segment_macd_metrics_by_idx(
        segments=metric_spans, klines=rows,
        **({"macd_rows": macd_rows} if macd_rows is not None else {}),
    ) if metric_spans else {}

    historical: list[dict[str, Any]] = []
    for previous, current in zip(connectors, connectors[1:]):
        strength = completed_leg_directional_macd_area_proxy(
            metrics.get(int(previous["idx"])) or {},
            metrics.get(int(current["idx"])) or {}, direction=direction,
        )
        historical.append({
            "comparison_id": len(historical) + 1,
            "previous_interval": previous, "current_interval": current,
            "macd": strength,
            "area_shrink": strength.get("macd_area_shrink") is True,
            "historical_only": True,
            "qualifies_current_terminal": False,
        })
    result["historical_comparisons"] = historical
    result["historical_divergence"] = any(item["area_shrink"] for item in historical)

    baseline = connectors[-1] if connectors and terminal is not None else None
    terminal_strength: dict[str, Any] = {}
    if baseline is not None and terminal is not None:
        terminal_strength = completed_leg_directional_macd_area_proxy(
            metrics.get(int(baseline["idx"])) or {},
            metrics.get(int(terminal["idx"])) or {}, direction=direction,
        )
    terminal_evidence = {
        "available": bool(baseline is not None and terminal is not None
                          and terminal_strength.get("available") is True),
        "baseline_intercenter_interval": baseline,
        "current_terminal_interval": terminal,
        "macd": terminal_strength,
        "area_shrink": terminal_strength.get("macd_area_shrink") is True,
        "revocable": True,
        "requires_next_center": False,
        "historical_divergence_is_not_terminal_signal": True,
    }
    result["current_terminal_evidence"] = terminal_evidence
    result["entry_interval"] = baseline
    result["leave_interval"] = terminal
    result["macd"] = terminal_strength
    result["intervals"] = {
        "historical_intercenter": [item["pen_positions"] for item in connectors],
        "terminal_baseline": (baseline or {}).get("pen_positions"),
        "current_terminal": (terminal or {}).get("pen_positions"),
    }
    result.update(
        internal_structure_kind=("MULTI_CENTER" if len(centers) > 1 else "SINGLE_CENTER"),
        prediction_kind="CURRENT_TERMINAL_INTERCENTER_MACD_AREA_DIVERGENCE",
        structure_proof_scope="advisory_current_parent_pen_model_not_formal_L0_L4_rule",
        role_proof_status="NOT_APPLICABLE_NO_DD_GG_OR_CENTER_UPGRADE_GATE",
    )
    qualified = bool(terminal_evidence["available"] and terminal_evidence["area_shrink"])
    result["qualified"] = result["terminal_qualified"] = qualified
    if qualified:
        result.update(status="UNCONFIRMED_PREDICTION", reasons=[])
    elif terminal is None:
        result.update(status=("HISTORICAL_DIVERGENCE_ONLY" if result["historical_divergence"]
                              else "INSUFFICIENT_EVIDENCE"),
                      reasons=["current_terminal_leave_missing"])
    elif baseline is None:
        result.update(status=("HISTORICAL_DIVERGENCE_ONLY" if result["historical_divergence"]
                              else "INSUFFICIENT_EVIDENCE"),
                      reasons=["same_direction_intercenter_baseline_missing"])
    elif terminal_strength.get("available") is not True:
        result.update(status="INSUFFICIENT_EVIDENCE", reasons=["terminal_macd_area_unavailable"])
    else:
        result.update(status="NO_DIVERGENCE", reasons=["current_terminal_macd_area_not_shrinking"])
    return result
