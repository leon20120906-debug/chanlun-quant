"""Shared V65 fixed-core pair membership geometry.

The fixed ZD/ZG interval never moves.  Besides the historical case where
both rows of a pair touch that interval, ver9/legacy-compatible callers may
admit one failed breakout pair: the main-direction row remains inside the
member envelope frozen before the pair and the immediately following,
confirmed opposite row returns to the original core.
"""
from __future__ import annotations

from typing import Any, Mapping


NORMAL_CORE_PAIR = "both_rows_touch_fixed_core"
FAILED_BREAKOUT_RETURN_PAIR = "failed_breakout_returns_to_fixed_core"
_EXPLICIT_FIELDS_KEY = "_v60_observation_explicit_source_fields"
_MISSING_FIELDS_KEY = "_v65_failed_breakout_missing_source_fields"
_BRIDGE_SOURCE_FIELDS = frozenset(
    {"idx", "p1", "p2", "low", "high", "t1", "t2", "direction", "is_sure"}
)


def row_low(row: Mapping[str, Any]) -> float:
    v = row.get("low")
    if v is not None:
        return float(v)
    return min(float(row["p1"]), float(row["p2"]))


def row_high(row: Mapping[str, Any]) -> float:
    v = row.get("high")
    if v is not None:
        return float(v)
    return max(float(row["p1"]), float(row["p2"]))


def row_direction(row: Mapping[str, Any]) -> str:
    value = row.get("direction") or row.get("dir")
    if isinstance(value, str):
        low_v = value.lower()
        if low_v in ("up", "down"):
            return low_v
    return "up" if float(row["p2"]) > float(row["p1"]) else "down"


def overlaps(row: Mapping[str, Any], lower: float, upper: float) -> bool:
    return row_low(row) <= float(upper) and row_high(row) >= float(lower)


def bridge_source_fields_were_explicit(row: Mapping[str, Any]) -> bool:
    if row.get(_MISSING_FIELDS_KEY):
        return False
    declared = row.get(_EXPLICIT_FIELDS_KEY)
    fields = set(str(value) for value in declared) if declared is not None else set(row)
    if "dir" in fields and str(row.get("dir") or "").lower() in {"up", "down"}:
        fields.add("direction")
    return _BRIDGE_SOURCE_FIELDS.issubset(fields)


def fixed_core_pair_envelope(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
    *,
    zd: float,
    zg: float,
    member_dd: float,
    member_gg: float,
    walk_direction: str,
    allow_failed_breakout_return: bool,
) -> tuple[float, float] | None:
    """Return the admitted pair's DD/GG, or ``None`` if it is rejected.

    This is the allocation-light projection of :func:`fixed_core_pair_facts`
    for candidate search.  The full evidence builder below remains unchanged
    for auditors and exported certificates.  A normal pair keeps its original
    geometry-only admission; only the failed-breakout branch requires explicit
    confirmed source fields.  All comparisons use the frozen pre-pair envelope.
    """
    fixed_zd, fixed_zg = float(zd), float(zg)
    frozen_dd, frozen_gg = float(member_dd), float(member_gg)
    ll, lh = row_low(left), row_high(left)
    rl, rh = row_low(right), row_high(right)
    if not ((ll <= fixed_zg and lh >= fixed_zd)
            and (rl <= fixed_zg and rh >= fixed_zd)):
        if not allow_failed_breakout_return:
            return None
        direction = str(walk_direction).lower()
        opposite = "down" if direction == "up" else "up" if direction == "down" else ""
        outside_core = (
            ll > fixed_zg
            if direction == "up"
            else lh < fixed_zd
            if direction == "down"
            else False
        )
        if not (
            opposite
            and outside_core
            and (ll <= frozen_gg and lh >= frozen_dd)
            and (rl <= fixed_zg and rh >= fixed_zd)
            and left.get("is_sure") is True
            and right.get("is_sure") is True
            and row_direction(left) == direction
            and row_direction(right) == opposite
            and bridge_source_fields_were_explicit(left)
            and bridge_source_fields_were_explicit(right)
        ):
            return None
    return min(frozen_dd, ll, rl), max(frozen_gg, lh, rh)


def fixed_core_pair_facts(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
    *,
    zd: float,
    zg: float,
    member_dd: float,
    member_gg: float,
    walk_direction: str,
    allow_failed_breakout_return: bool,
) -> dict[str, Any]:
    """Classify one consecutive pair against a frozen pre-pair envelope.

    Normal fixed-core membership is deliberately unchanged.  The V65 branch
    is narrower: both source rows are explicitly confirmed, directions are
    the walk direction followed by its opposite, the first row is wholly
    beyond the core in the walk direction while still touching the prior
    member DD/GG, and the second row touches the original fixed core.  The
    returned post-pair envelope is evidence only; it is never used to decide
    whether the same pair qualified.
    """
    fixed_zd, fixed_zg = float(zd), float(zg)
    frozen_dd, frozen_gg = float(member_dd), float(member_gg)
    ll, lh = row_low(left), row_high(left)
    rl, rh = row_low(right), row_high(right)
    normal = (ll <= fixed_zg and lh >= fixed_zd) and (
        rl <= fixed_zg and rh >= fixed_zd
    )
    kind: str | None = NORMAL_CORE_PAIR if normal else None
    failed_breakout = False
    if not normal and allow_failed_breakout_return:
        direction = str(walk_direction).lower()
        opposite = "down" if direction == "up" else "up" if direction == "down" else ""
        outside_core = (
            ll > fixed_zg
            if direction == "up"
            else lh < fixed_zd
            if direction == "down"
            else False
        )
        failed_breakout = bool(
            opposite
            and outside_core
            and (ll <= frozen_gg and lh >= frozen_dd)
            and (rl <= fixed_zg and rh >= fixed_zd)
            and left.get("is_sure") is True
            and right.get("is_sure") is True
            and row_direction(left) == direction
            and row_direction(right) == opposite
            and bridge_source_fields_were_explicit(left)
            and bridge_source_fields_were_explicit(right)
        )
        if failed_breakout:
            kind = FAILED_BREAKOUT_RETURN_PAIR

    accepted = kind is not None
    return {
        "accepted": accepted,
        "pair_kind": kind,
        "zd": fixed_zd,
        "zg": fixed_zg,
        "pre_pair_member_dd": frozen_dd,
        "pre_pair_member_gg": frozen_gg,
        "post_pair_member_dd": (
            min(frozen_dd, ll, rl) if accepted else frozen_dd
        ),
        "post_pair_member_gg": (
            max(frozen_gg, lh, rh) if accepted else frozen_gg
        ),
        "failed_breakout_return": failed_breakout,
        "source_atoms_explicitly_confirmed": bool(
            left.get("is_sure") is True and right.get("is_sure") is True
        ),
    }
