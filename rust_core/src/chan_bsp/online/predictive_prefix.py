"""Index the actual MACD rows of a frozen, growing closed-bar replay."""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from chan_recursive_engine.signals.indicators.macd import parse_time_key


class PredictiveMacdPrefix:
    """One instance per immutable replay input. Only observed bars are indexed."""

    area_unit = "sum_abs_directional_histogram_per_closed_bar"

    def __init__(self):
        self.rows = []
        self.periods = None
        self.revision = ""
        self._positions = {}
        self._positive = [0.0]
        self._negative = [0.0]

    def bind(self, capture: Mapping[str, Any], closed_rows: Sequence[Mapping[str, Any]],
             source_revision: str) -> None:
        indicators = capture.get("rows")
        periods = capture.get("periods")
        if not indicators or not closed_rows or len(indicators) != len(closed_rows):
            raise ValueError("nested_macd_closed_prefix_unavailable")
        if not source_revision or not periods or (self.periods is not None and self.periods != periods):
            raise ValueError("nested_macd_parameters_changed")
        start = len(self.rows)
        if start and (len(indicators) != start + 1 or self.rows[-1] != indicators[start - 1]):
            raise ValueError("nested_macd_prefix_revised")
        for index in range(start, len(indicators)):
            item, source = indicators[index], closed_rows[index]
            if item["time"] != source["time"] or item["close"] != source["close"]:
                raise ValueError("nested_macd_ohlc_binding_mismatch")
            if item["time_key"] in self._positions or not math.isfinite(item["macd"]):
                raise ValueError("nested_macd_invalid_bar")
            self._positions[item["time_key"]] = index
            self._positive.append(self._positive[-1] + max(item["macd"], 0.0))
            self._negative.append(self._negative[-1] + max(-item["macd"], 0.0))
        self.rows = indicators
        self.periods = periods
        self.revision = source_revision

    def position(self, stamp):
        key = parse_time_key(stamp)
        if key not in self._positions:
            raise ValueError("macd_endpoint_outside_observed_prefix")
        return self._positions[key]

    def directional_area(self, start_exclusive, end_inclusive, direction: str) -> float:
        left, right = self.position(start_exclusive), self.position(end_inclusive)
        if right <= left or direction not in ("up", "down"):
            raise ValueError("invalid_directional_macd_interval")
        totals = self._positive if direction == "up" else self._negative
        return totals[right + 1] - totals[left + 1]
