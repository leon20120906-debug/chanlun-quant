"""Strict causal L0 positioning evidence inside one active L1 tail.

The result is deliberately only locator evidence.  Callers decide whether the
surrounding L1 structure is a formal BSP or a revocable engineering setup.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from ..macd import strict_segment_macd_divergence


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


def _confirmed_l0(row: Mapping[str, Any]) -> bool:
    return bool(
        row.get("is_sure") is True
        and str(row.get("unit_type") or "").strip().lower()
        != "boundary_pending"
    )


def _leg_extreme(row: Mapping[str, Any], *, high: bool) -> float | None:
    bound = "high" if high else "low"
    try:
        values = [float(row["p1"]), float(row["p2"])]
        if bound in row:
            values.append(float(row[bound]))
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if any(not math.isfinite(value) for value in values):
        return None
    return max(values) if high else min(values)


def _metric_matches(metric: Mapping[str, Any], leg: Mapping[str, Any]) -> bool:
    try:
        return bool(
            isinstance(metric, Mapping)
            and str(metric.get("macd_revision") or "")
            and int(metric.get("segment_idx")) == _idx(leg)
            and [
                int(root)
                for root in (
                    metric.get("source_root_l0_segment_indices") or []
                )
            ]
            == _roots(leg)
            and leg.get("t1")
            and str(metric.get("segment_t1") or "") == str(leg["t1"])
            and leg.get("t2")
            and str(metric.get("segment_t2") or "") == str(leg["t2"])
        )
    except (TypeError, ValueError):
        return False


def strict_tail_l0_divergence_evidence(
    *,
    tail: Mapping[str, Any],
    l0_rows: Sequence[Mapping[str, Any]],
    l0_macd_metrics_by_idx: Mapping[int, Mapping[str, Any]],
    side: str,
    as_of_root_l0_idx: int,
    completed_return: bool = False,
) -> dict[str, Any]:
    """Locate a down-up-down/up-down-up strict divergence inside one L1 leg.

    An active terminal L0 leg is evidence only for a prospective observation
    at the current cutoff. A completed return requires a confirmed terminal
    leg and may be historical within the closed prefix.
    """
    tail_roots = [
        int(root) for root in (tail.get("root_l0_segment_indices") or [])
    ]
    tail_root_set = set(tail_roots)
    atoms = [
        dict(row)
        for row in sorted(
            l0_rows, key=lambda item: min(_roots(item), default=10**18)
        )
        if _roots(row) and set(_roots(row)).issubset(tail_root_set)
    ]
    flattened = [root for row in atoms for root in _roots(row)]
    if (
        not tail_roots
        or flattened != tail_roots
        or max(tail_roots) > int(as_of_root_l0_idx)
    ):
        return {
            "status": "BLOCKED",
            "reason": "tail_l0_provenance_incomplete",
        }
    expected = "down" if side == "buy" else "up"
    is_current_tail = max(tail_roots) == int(as_of_root_l0_idx)
    if len(atoms) < 3:
        return {
            "status": "PENDING",
            "reason": "fewer_than_two_comparable_l0_legs",
            "is_current_snapshot_tail": is_current_tail,
        }
    previous, middle, terminal = atoms[-3], atoms[-2], atoms[-1]
    terminal_is_current_active = bool(
        not completed_return and terminal.get("is_sure") is False and is_current_tail
    )
    if (
        not _confirmed_l0(previous)
        or not _confirmed_l0(middle)
        or not (_confirmed_l0(terminal) or terminal_is_current_active)
        or _direction(previous) != expected
        or _direction(middle) != ("up" if expected == "down" else "down")
        or _direction(terminal) != expected
    ):
        return {
            "status": "PENDING",
            "reason": "terminal_l0_direction_or_confirmation_mismatch",
            "terminal_leg_state": (
                "ACTIVE_CURRENT_PREFIX"
                if terminal_is_current_active
                else "NOT_CURRENT_OR_UNCONFIRMED"
            ),
            "is_current_snapshot_tail": is_current_tail,
        }

    previous_idx, terminal_idx = _idx(previous), _idx(terminal)
    previous_metric = (
        l0_macd_metrics_by_idx.get(previous_idx)
        or l0_macd_metrics_by_idx.get(str(previous_idx), {})
    )
    terminal_metric = (
        l0_macd_metrics_by_idx.get(terminal_idx)
        or l0_macd_metrics_by_idx.get(str(terminal_idx), {})
    )
    metrics_bound = bool(
        _metric_matches(previous_metric, previous)
        and _metric_matches(terminal_metric, terminal)
        and str(previous_metric.get("macd_revision") or "")
        == str(terminal_metric.get("macd_revision") or "")
    )
    divergence = (
        strict_segment_macd_divergence(
            previous_metric, terminal_metric, direction=expected
        )
        if metrics_bound
        else {"available": False, "strict_macd_divergence": False}
    )
    previous_extreme = _leg_extreme(previous, high=side == "sell")
    terminal_extreme = _leg_extreme(terminal, high=side == "sell")
    price_extreme_extended = bool(
        previous_extreme is not None and terminal_extreme is not None
        and (terminal_extreme < previous_extreme if side == "buy" else terminal_extreme > previous_extreme)
    )
    if (
        not divergence.get("strict_macd_divergence")
        or not price_extreme_extended
        or (not completed_return and not is_current_tail)
    ):
        return {
            "status": "PENDING",
            "reason": (
                "strict_l0_divergence_missing"
                if not divergence.get("strict_macd_divergence")
                else "l0_price_extreme_not_extended"
                if not price_extreme_extended
                else "l0_evidence_not_at_current_tail"
            ),
            "previous_leg_segment_idx": _idx(previous),
            "terminal_leg_segment_idx": _idx(terminal),
            "price_extreme_extended": price_extreme_extended,
            "divergence": divergence,
            "is_current_snapshot_tail": is_current_tail,
        }
    return {
        "status": "CONFIRMED",
        "confirmation_scope": (
            "completed_return_internal_l0_divergence"
            if completed_return else "prospective_return_tail_internal_l0_divergence"
        ),
        "previous_leg_segment_idx": _idx(previous),
        "terminal_leg_segment_idx": _idx(terminal),
        "previous_leg_root_l0_indices": _roots(previous),
        "terminal_leg_root_l0_indices": _roots(terminal),
        "price_extreme_extended": True,
        "divergence": divergence,
        "macd_revision": str(terminal_metric.get("macd_revision") or ""),
        "terminal_leg_state": (
            "ACTIVE_CURRENT_PREFIX"
            if terminal_is_current_active
            else "CONFIRMED"
        ),
        "revocable": terminal_is_current_active,
        "structure_terminal_time": str(terminal.get("t2") or ""),
        "evidence_complete_at_root_l0_idx": max(_roots(terminal)),
        "is_current_snapshot_tail": is_current_tail,
    }


__all__ = ["strict_tail_l0_divergence_evidence"]
