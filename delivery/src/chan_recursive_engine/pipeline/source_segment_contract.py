"""Deterministic source-segment checks shared by formal and diagnostic paths.

This contract validates supplied rows; it does not grant completion, source
trust, qualification, freezing or projection. Callers keep those decisions.
The established observation_source_* error codes remain wire-compatible.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence


SOURCE_FIELDS = ("idx", "p1", "p2", "low", "high", "t1", "t2", "direction", "is_sure")
SOURCE_REJECTIONS = frozenset({
    "observation_source_missing_explicit_field",
    "observation_source_confirmation_not_explicit_bool",
    "observation_source_geometry_not_finite",
    "observation_source_envelope_invalid",
    "observation_source_direction_or_time_invalid",
    "observation_source_not_contiguous",
    "observation_source_endpoints_disconnected",
})
_EPSILON = 1e-10


def checked_source_rows(source: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Copy and check explicit fields, geometry, time and source continuity."""
    rows: list[dict[str, Any]] = []
    for raw in source:
        if any(key not in raw for key in SOURCE_FIELDS):
            raise ValueError("observation_source_missing_explicit_field")
        if type(raw["is_sure"]) is not bool:
            raise ValueError("observation_source_confirmation_not_explicit_bool")
        row = dict(raw)
        row["idx"] = int(raw["idx"])
        for key in ("p1", "p2", "low", "high"):
            if isinstance(raw[key], bool) or not math.isfinite(float(raw[key])):
                raise ValueError("observation_source_geometry_not_finite")
            row[key] = float(raw[key])
        if row["low"] > min(row["p1"], row["p2"]) + _EPSILON or row["high"] < max(row["p1"], row["p2"]) - _EPSILON:
            raise ValueError("observation_source_envelope_invalid")
        direction = "up" if row["p2"] > row["p1"] else "down" if row["p2"] < row["p1"] else ""
        if raw["direction"] != direction or not raw["t1"] or not raw["t2"]:
            raise ValueError("observation_source_direction_or_time_invalid")
        if rows:
            previous = rows[-1]
            if row["idx"] != previous["idx"] + 1:
                raise ValueError("observation_source_not_contiguous")
            if abs(previous["p2"] - row["p1"]) > _EPSILON or str(previous["t2"]) != str(row["t1"]):
                raise ValueError("observation_source_endpoints_disconnected")
        rows.append(row)
    return rows
