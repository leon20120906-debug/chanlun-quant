from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence


@dataclass
class LayerArtifacts:
    """Normalized analysis layers shared by MT5 and stock consumers."""

    l0: list[dict[str, Any]] = field(default_factory=list)
    l1: list[dict[str, Any]] = field(default_factory=list)
    l2: list[dict[str, Any]] = field(default_factory=list)

    def as_mapping(self) -> dict[str, list[dict[str, Any]]]:
        return {
            "L0": [dict(item) for item in self.l0],
            "L1": [dict(item) for item in self.l1],
            "L2": [dict(item) for item in self.l2],
        }


@dataclass
class SignalArtifacts:
    """Signal payloads generated from a common analysis result."""

    bsp_flow: dict[str, Any] = field(default_factory=dict)
    ea_signal: dict[str, Any] = field(default_factory=dict)
    stock_signals: dict[str, Any] = field(default_factory=dict)


@dataclass
class AnalysisResult:
    """Compatibility wrapper around the existing L0 -> L1/L2 pipeline output."""

    symbol: str
    base_level: str
    klines: list[dict[str, Any]]
    layers: LayerArtifacts
    pipeline_payload: dict[str, Any] = field(default_factory=dict)
    provenance: dict[str, Any] = field(default_factory=dict)
    centers: dict[str, Any] = field(default_factory=dict)
    signals: SignalArtifacts = field(default_factory=SignalArtifacts)
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def layer_mapping(self) -> dict[str, list[dict[str, Any]]]:
        return self.layers.as_mapping()

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "base_level": self.base_level,
            "kline_count": len(self.klines),
            "layers": self.layers.as_mapping(),
            "provenance": dict(self.provenance),
            "centers": dict(self.centers),
            "signals": {
                "bsp_flow": dict(self.signals.bsp_flow),
                "ea_signal": dict(self.signals.ea_signal),
                "stock_signals": dict(self.signals.stock_signals),
            },
            "diagnostics": dict(self.diagnostics),
        }


def normalize_layers(raw: Mapping[str, Sequence[Mapping[str, Any]]]) -> LayerArtifacts:
    return LayerArtifacts(
        l0=[dict(item) for item in raw.get("L0", [])],
        l1=[dict(item) for item in raw.get("L1", [])],
        l2=[dict(item) for item in raw.get("L2", [])],
    )
