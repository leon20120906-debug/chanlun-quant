"""Causal MACD area-estimate warnings inside one active terminal L0 segment.

This module implements the practical estimate described in lesson 24:
once the current directional histogram has rolled over, twice the area already
visible in the active C leg is used as an estimate of its eventual area.

The result is deliberately advisory.  It never confirms a formal BSP, never
enters the formal online state machine, and never seeds the first-class ledger.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping, Sequence

from ..events import source_fingerprint
from .identity import stable_hypothesis_id


MACD_EARLY_WARNING_RULES_REVISION = "chan-macd-area-times-two-early-warning-v1"
MACD_PREWATCH_WARNING_RULES_REVISION = (
    "chan-macd-area-times-two-prewatch-warning-v1"
)
MACD_AREA_ESTIMATE_MULTIPLIER = 2.0
MACD_WARNING_BSP_CONTRACT: dict[str, tuple[str, str]] = {
    "1B": ("first", "buy"),
    "1S": ("first", "sell"),
    "2B": ("second", "buy"),
    "2S": ("second", "sell"),
    "3B": ("third", "buy"),
    "3S": ("third", "sell"),
}
_FLOAT_REL_TOLERANCE = 1e-9
_FLOAT_ABS_TOLERANCE = 1e-10


def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _digest(prefix: str, value: Mapping[str, Any]) -> str:
    digest = hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()
    return f"{prefix}_{digest[:32]}"


def macd_early_warning_revision(observation: Mapping[str, Any]) -> str:
    payload = {
        key: value
        for key, value in dict(observation).items()
        if key not in {"prediction_revision", "generated_at"}
    }
    return "sha256:" + hashlib.sha256(
        _canonical(payload).encode("utf-8")
    ).hexdigest()


def _idx(row: Mapping[str, Any]) -> int:
    try:
        return int(row.get("idx"))
    except (TypeError, ValueError):
        return -1


def _roots(row: Mapping[str, Any]) -> list[int]:
    try:
        return [
            int(value)
            for value in (row.get("source_root_l0_segment_indices") or [])
        ]
    except (TypeError, ValueError):
        return []


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or row.get("dir") or "").strip().lower()
    return value if value in {"up", "down"} else ""


def _confirmed(row: Mapping[str, Any]) -> bool:
    return bool(
        row.get("is_sure") is True
        and str(row.get("unit_type") or "").strip().lower()
        != "boundary_pending"
    )


def _low(row: Mapping[str, Any]) -> float:
    values = [float(row.get("p1") or 0.0), float(row.get("p2") or 0.0)]
    if row.get("low") is not None:
        values.append(float(row["low"]))
    return min(values)


def _high(row: Mapping[str, Any]) -> float:
    values = [float(row.get("p1") or 0.0), float(row.get("p2") or 0.0)]
    if row.get("high") is not None:
        values.append(float(row["high"]))
    return max(values)


def _parse_time(value: Any) -> Any:
    from chan_recursive_engine.signals.indicators.macd import parse_time_key

    return parse_time_key(value)


def _metric_matches(metric: Mapping[str, Any], leg: Mapping[str, Any]) -> bool:
    try:
        return bool(
            str(metric.get("macd_revision") or "")
            and int(metric.get("segment_idx")) == _idx(leg)
            and [
                int(root)
                for root in (
                    metric.get("source_root_l0_segment_indices") or []
                )
            ]
            == _roots(leg)
            and str(metric.get("segment_t1") or "") == str(leg.get("t1") or "")
            and str(metric.get("segment_t2") or "") == str(leg.get("t2") or "")
        )
    except (TypeError, ValueError):
        return False


def _normalized_metrics(
    metrics: Mapping[int, Mapping[str, Any]],
) -> dict[int, Mapping[str, Any]]:
    result: dict[int, Mapping[str, Any]] = {}
    for key, value in metrics.items():
        try:
            result[int(key)] = value
        except (TypeError, ValueError):
            continue
    return result


def _pending(reason: str, **evidence: Any) -> dict[str, Any]:
    return {
        "schema_version": "chan_bsp_macd_area_estimate_evidence_v1",
        "status": "PENDING",
        "reason": str(reason),
        "formula": (
            "2 * current_directional_area < reference_directional_area"
        ),
        "area_multiplier": MACD_AREA_ESTIMATE_MULTIPLIER,
        "formal_bsp": False,
        "revocable": True,
        **evidence,
    }


def _blocked(reason: str, **evidence: Any) -> dict[str, Any]:
    return {
        **_pending(reason, **evidence),
        "status": "BLOCKED",
    }


def estimate_tail_l0_macd_early_warning(
    *,
    tail: Mapping[str, Any],
    l0_rows: Sequence[Mapping[str, Any]],
    l0_macd_metrics_by_idx: Mapping[int, Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
    side: str,
    as_of_root_l0_idx: int,
) -> dict[str, Any]:
    """Estimate divergence before the terminal L0 segment is confirmed.

    Hard gates:

    * confirmed A and B plus an active current-prefix C in ``d,-d,d`` order;
    * C extends A's price extreme;
    * all MACD evidence is bound to the same current-prefix revision;
    * the current directional histogram peak is below A's peak and has rolled
      over before the latest closed bar;
    * ``2 * area(C_so_far) < area(A)`` (strict; equality fails).
    """

    normalized_side = str(side).strip().lower()
    if normalized_side not in {"buy", "sell"}:
        return _blocked("unsupported_side")
    expected = "down" if normalized_side == "buy" else "up"
    tail_roots = [
        int(root) for root in (tail.get("root_l0_segment_indices") or [])
    ]
    tail_root_set = set(tail_roots)
    atoms = [
        dict(row)
        for row in sorted(
            l0_rows,
            key=lambda item: min(_roots(item), default=10**18),
        )
        if _roots(row) and set(_roots(row)).issubset(tail_root_set)
    ]
    flattened = [root for row in atoms for root in _roots(row)]
    if (
        not tail_roots
        or flattened != tail_roots
        or max(tail_roots) > int(as_of_root_l0_idx)
    ):
        return _blocked("tail_l0_provenance_incomplete")
    if len(atoms) < 3:
        return _pending(
            "fewer_than_two_comparable_l0_legs",
            direction=expected,
            is_current_snapshot_tail=(
                max(tail_roots) == int(as_of_root_l0_idx)
            ),
        )

    previous, middle, terminal = atoms[-3], atoms[-2], atoms[-1]
    expected_middle = "up" if expected == "down" else "down"
    terminal_is_active_current = bool(
        terminal.get("is_sure") is False
        and _roots(terminal)
        and max(_roots(terminal)) == int(as_of_root_l0_idx)
        and max(tail_roots) == int(as_of_root_l0_idx)
    )
    structural = {
        "direction": expected,
        "previous_leg_segment_idx": _idx(previous),
        "middle_leg_segment_idx": _idx(middle),
        "terminal_leg_segment_idx": _idx(terminal),
        "previous_leg_root_l0_indices": _roots(previous),
        "terminal_leg_root_l0_indices": _roots(terminal),
        "terminal_leg_state": (
            "ACTIVE_CURRENT_PREFIX"
            if terminal_is_active_current
            else "NOT_ACTIVE_CURRENT_PREFIX"
        ),
        "is_current_snapshot_tail": (
            max(tail_roots) == int(as_of_root_l0_idx)
        ),
    }
    if (
        not _confirmed(previous)
        or not _confirmed(middle)
        or not terminal_is_active_current
        or _direction(previous) != expected
        or _direction(middle) != expected_middle
        or _direction(terminal) != expected
    ):
        return _pending(
            "terminal_l0_direction_or_confirmation_mismatch",
            **structural,
        )

    price_extreme_extended = (
        _low(terminal) < _low(previous)
        if normalized_side == "buy"
        else _high(terminal) > _high(previous)
    )
    structural["price_extreme_extended"] = price_extreme_extended
    if not price_extreme_extended:
        return _pending("l0_price_extreme_not_extended", **structural)

    metrics = _normalized_metrics(l0_macd_metrics_by_idx)
    previous_metric = metrics.get(_idx(previous), {})
    current_metric = metrics.get(_idx(terminal), {})
    if not (
        _metric_matches(previous_metric, previous)
        and _metric_matches(current_metric, terminal)
        and str(previous_metric.get("macd_revision") or "")
        == str(current_metric.get("macd_revision") or "")
    ):
        return _blocked("l0_macd_metric_binding_failed", **structural)

    area_key = "negative_area" if expected == "down" else "positive_area"
    peak_key = (
        "macd_negative_peak_abs"
        if expected == "down"
        else "macd_positive_peak"
    )
    dif_key = "dif_low" if expected == "down" else "dif_high"
    dea_key = "dea_low" if expected == "down" else "dea_high"
    required = {area_key, peak_key, dif_key, dea_key, "bar_count"}
    if not required.issubset(previous_metric) or not required.issubset(
        current_metric
    ):
        return _blocked("l0_macd_metric_fields_missing", **structural)
    try:
        reference_area = float(previous_metric[area_key])
        current_area = float(current_metric[area_key])
        reference_peak = float(previous_metric[peak_key])
        current_peak = float(current_metric[peak_key])
        previous_dif = float(previous_metric[dif_key])
        current_dif = float(current_metric[dif_key])
        previous_dea = float(previous_metric[dea_key])
        current_dea = float(current_metric[dea_key])
    except (TypeError, ValueError):
        return _blocked("l0_macd_metric_value_invalid", **structural)
    numeric = (
        reference_area,
        current_area,
        reference_peak,
        current_peak,
        previous_dif,
        current_dif,
        previous_dea,
        current_dea,
    )
    if any(not math.isfinite(value) for value in numeric):
        return _blocked("l0_macd_metric_value_invalid", **structural)
    if (
        reference_area <= 0.0
        or current_area <= 0.0
        or reference_peak <= 0.0
        or current_peak <= 0.0
    ):
        return _pending("directional_macd_evidence_not_positive", **structural)

    parsed_rows: list[tuple[Any, dict[str, Any]]] = []
    for raw in macd_rows:
        row = dict(raw)
        parsed = _parse_time(row.get("time_key") or row.get("time"))
        if parsed is None:
            return _blocked("macd_row_timestamp_invalid", **structural)
        try:
            histogram = float(row.get("macd"))
        except (TypeError, ValueError):
            return _blocked("macd_histogram_value_invalid", **structural)
        if not math.isfinite(histogram):
            return _blocked("macd_histogram_value_invalid", **structural)
        parsed_rows.append((parsed, row))
    if not parsed_rows:
        return _blocked("macd_rows_unavailable", **structural)
    if any(
        left[0] >= right[0] for left, right in zip(parsed_rows, parsed_rows[1:])
    ):
        return _blocked("macd_rows_not_strictly_increasing", **structural)

    previous_start = _parse_time(previous.get("t1"))
    previous_end = _parse_time(previous.get("t2"))
    terminal_start = _parse_time(terminal.get("t1"))
    terminal_end = _parse_time(terminal.get("t2"))
    if previous_start is None or previous_end is None:
        return _blocked("reference_segment_timestamp_invalid", **structural)
    if terminal_start is None or terminal_end is None:
        return _blocked("terminal_segment_timestamp_invalid", **structural)
    latest_time, latest_row = parsed_rows[-1]
    if latest_time != terminal_end:
        return _pending(
            "terminal_segment_not_at_current_macd_cutoff",
            **structural,
            terminal_segment_end=str(terminal.get("t2") or ""),
            latest_histogram_time=str(
                latest_row.get("time") or latest_row.get("time_key") or ""
            ),
        )
    segment_rows = [
        (parsed, row)
        for parsed, row in parsed_rows
        if terminal_start < parsed <= terminal_end
    ]
    if not segment_rows:
        return _blocked("active_terminal_segment_has_no_macd_rows", **structural)
    reference_rows = [
        (parsed, row)
        for parsed, row in parsed_rows
        if previous_start < parsed <= previous_end
    ]
    if not reference_rows:
        return _blocked("reference_segment_has_no_macd_rows", **structural)

    reference_directional_values = [
        max(-float(row.get("macd") or 0.0), 0.0)
        if expected == "down"
        else max(float(row.get("macd") or 0.0), 0.0)
        for _, row in reference_rows
    ]
    directional_values = [
        max(-float(row.get("macd") or 0.0), 0.0)
        if expected == "down"
        else max(float(row.get("macd") or 0.0), 0.0)
        for _, row in segment_rows
    ]
    raw_reference_area = sum(reference_directional_values)
    raw_reference_peak = max(reference_directional_values, default=0.0)
    try:
        reference_bar_count = int(previous_metric.get("bar_count"))
        current_bar_count = int(current_metric.get("bar_count"))
    except (TypeError, ValueError):
        return _blocked("l0_macd_metric_bar_count_invalid", **structural)
    if not (
        math.isclose(
            raw_reference_area,
            reference_area,
            rel_tol=_FLOAT_REL_TOLERANCE,
            abs_tol=_FLOAT_ABS_TOLERANCE,
        )
        and math.isclose(
            raw_reference_peak,
            reference_peak,
            rel_tol=_FLOAT_REL_TOLERANCE,
            abs_tol=_FLOAT_ABS_TOLERANCE,
        )
        and reference_bar_count == len(reference_rows)
    ):
        return _blocked(
            "reference_segment_macd_aggregate_mismatch",
            **structural,
            reference_metric_area=round(reference_area, 12),
            raw_reference_area=round(raw_reference_area, 12),
            reference_metric_peak=round(reference_peak, 12),
            raw_reference_peak=round(raw_reference_peak, 12),
            reference_metric_bar_count=reference_bar_count,
            raw_reference_bar_count=len(reference_rows),
        )
    raw_area = sum(directional_values)
    raw_peak = max(directional_values, default=0.0)
    if not (
        math.isclose(
            raw_area,
            current_area,
            rel_tol=_FLOAT_REL_TOLERANCE,
            abs_tol=_FLOAT_ABS_TOLERANCE,
        )
        and math.isclose(
            raw_peak,
            current_peak,
            rel_tol=_FLOAT_REL_TOLERANCE,
            abs_tol=_FLOAT_ABS_TOLERANCE,
        )
    ):
        return _blocked(
            "current_segment_macd_aggregate_mismatch",
            **structural,
            current_metric_area=round(current_area, 12),
            raw_current_area=round(raw_area, 12),
            current_metric_peak=round(current_peak, 12),
            raw_current_peak=round(raw_peak, 12),
            current_metric_bar_count=current_bar_count,
            raw_current_bar_count=len(segment_rows),
        )
    if current_bar_count != len(segment_rows):
        return _blocked(
            "current_segment_macd_bar_count_mismatch",
            **structural,
            current_metric_bar_count=current_bar_count,
            raw_current_bar_count=len(segment_rows),
        )

    directional_bar_count = sum(1 for value in directional_values if value > 0)
    if directional_bar_count < 2:
        return _pending(
            "fewer_than_two_directional_histogram_bars",
            **structural,
            directional_histogram_bar_count=directional_bar_count,
        )
    peak_indices = [
        index
        for index, value in enumerate(directional_values)
        if math.isclose(
            value,
            current_peak,
            rel_tol=_FLOAT_REL_TOLERANCE,
            abs_tol=_FLOAT_ABS_TOLERANCE,
        )
    ]
    last_peak_index = max(peak_indices)
    latest_directional_value = directional_values[-1]
    histogram_peak_rolled_over = bool(
        last_peak_index < len(directional_values) - 1
        and latest_directional_value
        < current_peak - _FLOAT_ABS_TOLERANCE
    )
    peak_time_row = segment_rows[last_peak_index][1]
    estimated_total_area = MACD_AREA_ESTIMATE_MULTIPLIER * current_area
    estimated_area_ratio = estimated_total_area / reference_area
    current_peak_smaller = current_peak < reference_peak
    dif_divergence = (
        current_dif > previous_dif
        if expected == "down"
        else current_dif < previous_dif
    )
    dea_divergence = (
        current_dea > previous_dea
        if expected == "down"
        else current_dea < previous_dea
    )
    evidence = {
        **structural,
        "reference_directional_area": round(reference_area, 12),
        "current_directional_area": round(current_area, 12),
        "estimated_total_directional_area": round(estimated_total_area, 12),
        "estimated_area_ratio": round(estimated_area_ratio, 12),
        "remaining_half_area_budget": round(
            reference_area / MACD_AREA_ESTIMATE_MULTIPLIER - current_area,
            12,
        ),
        "reference_directional_peak": round(reference_peak, 12),
        "current_directional_peak": round(current_peak, 12),
        "latest_directional_histogram_abs": round(
            latest_directional_value,
            12,
        ),
        "directional_histogram_bar_count": directional_bar_count,
        "histogram_peak_rolled_over": histogram_peak_rolled_over,
        "current_peak_smaller_than_reference": current_peak_smaller,
        "current_histogram_peak_time": str(
            peak_time_row.get("time") or peak_time_row.get("time_key") or ""
        ),
        "latest_histogram_time": str(
            latest_row.get("time") or latest_row.get("time_key") or ""
        ),
        "dif_divergence_quality": dif_divergence,
        "dea_divergence_quality": dea_divergence,
        "macd_revision": str(current_metric.get("macd_revision") or ""),
        "macd_parameter_contract": {
            "fast": 24,
            "slow": 52,
            "signal": 18,
            "source": "current_pipeline_default",
        },
    }
    if not estimated_total_area < reference_area:
        return _pending(
            "estimated_area_not_strictly_smaller",
            **evidence,
        )
    if not histogram_peak_rolled_over:
        return _pending(
            "current_histogram_peak_has_not_rolled_over",
            **evidence,
        )
    if not current_peak_smaller:
        return _pending(
            "current_histogram_peak_not_smaller_than_reference",
            **evidence,
        )
    return {
        **_pending("", **evidence),
        "status": "READY",
        "reason": "area_times_two_smaller_and_histogram_peak_rolled_over",
        "evidence_complete_at_root_l0_idx": max(_roots(terminal)),
        "structure_terminal_time": str(terminal.get("t2") or ""),
    }


def _build_macd_warning_observations(
    *,
    setups: Sequence[Mapping[str, Any]],
    l0_rows: Sequence[Mapping[str, Any]],
    l0_macd_metrics_by_idx: Mapping[int, Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
    as_of_root_l0_idx: int,
    snapshot_revision: str,
    warning_lane: str,
    diagnostic_rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build one isolated warning lane using the shared causal estimator."""

    normalized_lane = str(warning_lane).strip().lower()
    if normalized_lane not in {"watch", "prewatch"}:
        raise ValueError(f"unsupported MACD warning lane: {warning_lane}")
    is_prewatch = normalized_lane == "prewatch"
    lane_rules_revision = (
        MACD_PREWATCH_WARNING_RULES_REVISION
        if is_prewatch
        else MACD_EARLY_WARNING_RULES_REVISION
    )
    l0_by_idx = {_idx(row): dict(row) for row in l0_rows}
    observations: list[dict[str, Any]] = []
    for raw_event in setups:
        event = dict(raw_event)
        bsp_code = str(event.get("bsp_code") or "")
        bsp_family = str(event.get("bsp_family") or "")
        side = str(event.get("side") or "").strip().lower()
        expected_family, expected_side = MACD_WARNING_BSP_CONTRACT.get(
            bsp_code,
            ("", ""),
        )
        if (
            not expected_family
            or bsp_family != expected_family
            or side != expected_side
        ):
            if diagnostic_rows is not None:
                diagnostic_rows.append(
                    {
                        "source_event_id": str(event.get("event_id") or ""),
                        "bsp_family": bsp_family,
                        "bsp_code": bsp_code,
                        "side": side,
                        "status": "BLOCKED",
                        "reason": "warning_hypothesis_contract_mismatch",
                        "expected_bsp_family": expected_family,
                        "expected_side": expected_side,
                    }
                )
            continue
        tail = dict(event.get("prospective_tail") or {})
        if not tail:
            continue
        evidence = estimate_tail_l0_macd_early_warning(
            tail=tail,
            l0_rows=l0_rows,
            l0_macd_metrics_by_idx=l0_macd_metrics_by_idx,
            macd_rows=macd_rows,
            side=str(event.get("side") or ""),
            as_of_root_l0_idx=as_of_root_l0_idx,
        )
        if diagnostic_rows is not None:
            diagnostic_rows.append(
                {
                    "source_event_id": str(event.get("event_id") or ""),
                    "bsp_code": str(event.get("bsp_code") or ""),
                    "side": str(event.get("side") or ""),
                    "status": str(evidence.get("status") or ""),
                    "reason": str(evidence.get("reason") or ""),
                    "estimated_area_ratio": evidence.get(
                        "estimated_area_ratio"
                    ),
                    "histogram_peak_rolled_over": evidence.get(
                        "histogram_peak_rolled_over"
                    ),
                    "current_peak_smaller_than_reference": evidence.get(
                        "current_peak_smaller_than_reference"
                    ),
                }
            )
        if str(evidence.get("status") or "") != "READY":
            continue
        previous = l0_by_idx.get(
            int(evidence.get("previous_leg_segment_idx") or -1),
            {},
        )
        terminal = l0_by_idx.get(
            int(evidence.get("terminal_leg_segment_idx") or -1),
            {},
        )
        if not previous or not terminal:
            continue
        hypothesis_id = stable_hypothesis_id(
            event,
            rules_revision=str(
                dict(event.get("revisions") or {}).get("bsp_rules_revision")
                or ""
            ),
        )
        identity = {
            "source_hypothesis_id": hypothesis_id,
            "previous_leg_source_fingerprint": source_fingerprint([previous]),
            "terminal_leg_start": {
                "root_l0_idx": min(_roots(terminal)),
                "t1": str(terminal.get("t1") or ""),
                "p1": format(float(terminal.get("p1") or 0.0), ".12g"),
                "direction": _direction(terminal),
            },
            "rules_revision": lane_rules_revision,
        }
        if is_prewatch:
            identity["warning_lane"] = "macd_prewatch"
        prediction_id = _digest(
            "macdprepred" if is_prewatch else "macdpred",
            identity,
        )
        observation = {
            "schema_version": "chan_bsp_macd_early_warning_v1",
            "prediction_id": prediction_id,
            "prediction_revision": "",
            "source_hypothesis_id": hypothesis_id,
            "source_event_id": str(event.get("event_id") or ""),
            "source_event_revision": str(event.get("event_revision") or ""),
            "symbol": str(event.get("symbol") or "").strip().upper(),
            "base_level": str(event.get("base_level") or "").strip().upper(),
            "target_level": "L1",
            "locator_level": "L0",
            "bsp_family": str(event.get("bsp_family") or ""),
            "bsp_code": bsp_code,
            "display_code": f"{bsp_code}?" if bsp_code else "?",
            "side": str(event.get("side") or "").strip().lower(),
            "status": "READY",
            "warning_type": "macd_area_estimate",
            "formal_bsp": False,
            "is_prospective": True,
            "research_layer": "macd_area_estimate",
            "can_enter_formal_state_machine": False,
            "can_seed_realtime_first_class_anchor_ledger": False,
            "revocable": True,
            "structure_time": str(
                event.get("structure_time") or terminal.get("t1") or ""
            ),
            "event_time": str(terminal.get("t2") or event.get("event_time") or ""),
            "event_price": terminal.get("p2"),
            "marker_root_l0_idx": max(_roots(terminal)),
            "terminal_leg": {
                "segment_idx": _idx(terminal),
                "t1": str(terminal.get("t1") or ""),
                "t2": str(terminal.get("t2") or ""),
                "p1": terminal.get("p1"),
                "p2": terminal.get("p2"),
                "root_l0_segment_indices": _roots(terminal),
            },
            "evidence": evidence,
            "actionability": {
                "status": "LOCAL_AUDIT_EARLY_WARNING",
                "reason": (
                    "realtime_macd_area_estimate_before_formal_l0_confirmation"
                ),
            },
            "execution_authorization": {
                "status": "BLOCKED",
                "ea_export_allowed": False,
                "reason": "revocable_macd_early_warning",
            },
            "trigger": {
                "status": "BLOCKED",
                "reason": "early_warning_is_not_formal_bsp",
            },
            "delivery": {
                "status": "BLOCKED",
                "reason": "early_warning_local_audit_only",
            },
            "semantic_mapping": {
                "status": "engineering_only",
                "claims_original_text_equivalence": False,
                "evidence_scope": (
                    "official_l1_hypothesis_plus_active_l0_macd_prefix"
                ),
            },
            "as_of": {
                "root_l0_idx": int(as_of_root_l0_idx),
                "snapshot_revision": str(snapshot_revision),
                "verified": True,
            },
            "revisions": {
                "macd_early_warning_rules_revision": (
                    MACD_EARLY_WARNING_RULES_REVISION
                ),
                "snapshot_revision": str(snapshot_revision),
                "macd_revision": str(evidence.get("macd_revision") or ""),
            },
        }
        if is_prewatch:
            observation.update(
                {
                    "schema_version": (
                        "chan_bsp_macd_prewatch_warning_v1"
                    ),
                    "display_code": (
                        f"{bsp_code}~" if bsp_code else "~"
                    ),
                    "warning_type": "macd_area_estimate_prewatch",
                    "warning_stage": "PREWATCH",
                    "warning_lane": "macd_prewatch",
                    "research_layer": "macd_area_estimate_prewatch",
                    "watch_stage_eligibility": dict(
                        event.get("watch_stage_eligibility") or {}
                    ),
                    "actionability": {
                        "status": "LOCAL_AUDIT_PREWATCH_WARNING",
                        "reason": (
                            "macd_estimate_ready_before_official_l0_movement"
                        ),
                    },
                    "execution_authorization": {
                        "status": "BLOCKED",
                        "ea_export_allowed": False,
                        "reason": "revocable_macd_prewatch_warning",
                    },
                    "trigger": {
                        "status": "BLOCKED",
                        "reason": "prewatch_warning_is_not_formal_bsp",
                    },
                    "delivery": {
                        "status": "BLOCKED",
                        "reason": "prewatch_warning_local_audit_only",
                    },
                    "semantic_mapping": {
                        "status": "engineering_only",
                        "claims_original_text_equivalence": False,
                        "evidence_scope": (
                            "prewatch_l1_hypothesis_plus_active_l0_macd_prefix"
                        ),
                    },
                    "revisions": {
                        "macd_prewatch_warning_rules_revision": (
                            MACD_PREWATCH_WARNING_RULES_REVISION
                        ),
                        "snapshot_revision": str(snapshot_revision),
                        "macd_revision": str(
                            evidence.get("macd_revision") or ""
                        ),
                    },
                }
            )
        observation["prediction_revision"] = macd_early_warning_revision(
            observation
        )
        observations.append(observation)
    return observations


def build_macd_early_warning_observations(
    *,
    prospective_tail_setups: Sequence[Mapping[str, Any]],
    l0_rows: Sequence[Mapping[str, Any]],
    l0_macd_metrics_by_idx: Mapping[int, Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
    as_of_root_l0_idx: int,
    snapshot_revision: str,
    diagnostic_rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build WATCH-qualified MACD warnings without relaxing structure gates."""

    return _build_macd_warning_observations(
        setups=prospective_tail_setups,
        l0_rows=l0_rows,
        l0_macd_metrics_by_idx=l0_macd_metrics_by_idx,
        macd_rows=macd_rows,
        as_of_root_l0_idx=as_of_root_l0_idx,
        snapshot_revision=snapshot_revision,
        warning_lane="watch",
        diagnostic_rows=diagnostic_rows,
    )


def build_macd_prewatch_warning_observations(
    *,
    prewatch_tail_setups: Sequence[Mapping[str, Any]],
    l0_rows: Sequence[Mapping[str, Any]],
    l0_macd_metrics_by_idx: Mapping[int, Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
    as_of_root_l0_idx: int,
    snapshot_revision: str,
    diagnostic_rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build the weaker, local-only warning lane before public WATCH.

    PREWATCH is not an alternative path into the formal BSP state machine.  It
    is accepted only when the sole missing WATCH fact is formation of the
    official L0 movement.  The MACD estimator and all of its causal hard gates
    remain identical to the WATCH warning lane.
    """

    eligible: list[dict[str, Any]] = []
    for raw_event in prewatch_tail_setups:
        event = dict(raw_event)
        eligibility = dict(event.get("watch_stage_eligibility") or {})
        if not (
            str(event.get("analysis_state") or event.get("state") or "")
            == "PREWATCH"
            and str(eligibility.get("status") or "") == "PREWATCH"
            and str(eligibility.get("reason") or "")
            == "official_l0_movement_not_formed"
        ):
            if diagnostic_rows is not None:
                diagnostic_rows.append(
                    {
                        "source_event_id": str(event.get("event_id") or ""),
                        "bsp_code": str(event.get("bsp_code") or ""),
                        "side": str(event.get("side") or ""),
                        "status": "BLOCKED",
                        "reason": "prewatch_eligibility_contract_mismatch",
                        "watch_stage_eligibility": eligibility,
                    }
                )
            continue
        eligible.append(event)

    return _build_macd_warning_observations(
        setups=eligible,
        l0_rows=l0_rows,
        l0_macd_metrics_by_idx=l0_macd_metrics_by_idx,
        macd_rows=macd_rows,
        as_of_root_l0_idx=as_of_root_l0_idx,
        snapshot_revision=snapshot_revision,
        warning_lane="prewatch",
        diagnostic_rows=diagnostic_rows,
    )


__all__ = [
    "MACD_AREA_ESTIMATE_MULTIPLIER",
    "MACD_EARLY_WARNING_RULES_REVISION",
    "MACD_PREWATCH_WARNING_RULES_REVISION",
    "MACD_WARNING_BSP_CONTRACT",
    "build_macd_early_warning_observations",
    "build_macd_prewatch_warning_observations",
    "estimate_tail_l0_macd_early_warning",
    "macd_early_warning_revision",
]
