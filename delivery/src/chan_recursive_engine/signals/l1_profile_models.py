from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .l1_centers import L1Center


@dataclass
class L1PathProfile:
    parent_l2_segment_idx: int | None
    parent_l2_name: str
    l2_dir: str
    l1_path_dir: str
    l1_current_dir: str
    center_count: int
    center_mode: str
    current_phase: str
    macro_phase: str
    expected_side: str
    expected_bsp_type: str
    status: str
    watch_l1_segment_idx: int | None
    child_l1_segment_count: int
    centers: list[L1Center] = field(default_factory=list)
    reason: str = ""
    latest_l1_price: float = 0.0
    reference_center_idx: int | None = None
    center_edge_position: str = ""
    l1_macd_status: str = ""
    l1_macd_evidence: dict[str, Any] = field(default_factory=dict)
    expected_setups: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "parent_l2_segment_idx": self.parent_l2_segment_idx,
            "parent_l2_name": str(self.parent_l2_name),
            "l2_dir": str(self.l2_dir),
            "l1_path_dir": str(self.l1_path_dir),
            "l1_current_dir": str(self.l1_current_dir),
            "center_count": int(self.center_count),
            "center_mode": str(self.center_mode),
            "current_phase": str(self.current_phase),
            "macro_phase": str(self.macro_phase),
            "expected_side": str(self.expected_side),
            "expected_bsp_type": str(self.expected_bsp_type),
            "status": str(self.status),
            "child_l1_segment_count": int(self.child_l1_segment_count),
            "centers": [item.to_dict() for item in self.centers],
            "reason": str(self.reason),
            "latest_l1_price": round(float(self.latest_l1_price), 8),
            "center_edge_position": str(self.center_edge_position),
            "l1_macd_status": str(self.l1_macd_status),
            "l1_macd_evidence": dict(self.l1_macd_evidence),
            "expected_setups": [dict(item) for item in self.expected_setups],
        }
        if self.reference_center_idx is not None:
            payload["reference_center_idx"] = int(self.reference_center_idx)
        if self.watch_l1_segment_idx is not None:
            payload["watch_l1_segment_idx"] = int(self.watch_l1_segment_idx)
        return payload

@dataclass
class L1BSPScanStep:
    step_idx: int
    upto_segment_idx: int
    upto_segment_name: str
    profile: L1PathProfile

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_idx": int(self.step_idx),
            "upto_segment_idx": int(self.upto_segment_idx),
            "upto_segment_name": str(self.upto_segment_name),
            "profile": self.profile.to_dict(),
        }

@dataclass
class L1BSPEvent:
    event_idx: int
    parent_l2_segment_idx: int | None
    parent_l2_name: str
    l2_dir: str
    side: str
    bsp_type: str
    phase: str
    segment_idx: int
    segment_name: str
    endpoint: str
    event_time: str
    event_price: float
    reference_center_idx: int | None = None
    center_core_low: float | None = None
    center_core_high: float | None = None
    center_edge_position: str = ""
    divergence_evidence: dict[str, Any] = field(default_factory=dict)
    structure_evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "event_idx": int(self.event_idx),
            "parent_l2_segment_idx": self.parent_l2_segment_idx,
            "parent_l2_name": str(self.parent_l2_name),
            "l2_dir": str(self.l2_dir),
            "side": str(self.side),
            "bsp_type": str(self.bsp_type),
            "phase": str(self.phase),
            "segment_idx": int(self.segment_idx),
            "segment_name": str(self.segment_name),
            "endpoint": str(self.endpoint),
            "event_time": str(self.event_time),
            "event_price": round(float(self.event_price), 8),
            "center_edge_position": str(self.center_edge_position),
        }
        if self.reference_center_idx is not None:
            payload["reference_center_idx"] = int(self.reference_center_idx)
        if self.center_core_low is not None and self.center_core_high is not None:
            payload["reference_center_core_range"] = {
                "zd": round(float(self.center_core_low), 8),
                "zg": round(float(self.center_core_high), 8),
            }
        if self.divergence_evidence:
            payload["divergence_evidence"] = dict(self.divergence_evidence)
        if self.structure_evidence:
            payload["structure_evidence"] = dict(self.structure_evidence)
        return payload

@dataclass
class L1BSPHistory:
    parent_l2_segment_idx: int | None
    parent_l2_name: str
    l2_dir: str
    child_l1_segment_count: int
    steps: list[L1BSPScanStep] = field(default_factory=list)
    events: list[L1BSPEvent] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "parent_l2_segment_idx": self.parent_l2_segment_idx,
            "parent_l2_name": str(self.parent_l2_name),
            "l2_dir": str(self.l2_dir),
            "child_l1_segment_count": int(self.child_l1_segment_count),
            "step_count": int(len(self.steps)),
            "event_count": int(len(self.events)),
            "steps": [item.to_dict() for item in self.steps],
            "events": [item.to_dict() for item in self.events],
        }
