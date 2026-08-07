from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping


def _round_float(value: float | int | None, digits: int = 8) -> float:
    if value is None:
        return 0.0
    return round(float(value), digits)


@dataclass
class KlineRecord:
    time: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    symbol: str = ""

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "KlineRecord":
        time_value = str(
            raw.get("time")
            or raw.get("datetime")
            or raw.get("timestamp")
            or raw.get("date")
            or ""
        ).strip()
        return cls(
            time=time_value,
            open=float(raw.get("open", 0.0) or 0.0),
            high=float(raw.get("high", 0.0) or 0.0),
            low=float(raw.get("low", 0.0) or 0.0),
            close=float(raw.get("close", 0.0) or 0.0),
            volume=float(raw.get("volume", 0.0) or 0.0),
            symbol=str(raw.get("symbol") or raw.get("code") or "").strip(),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "time": self.time,
            "open": _round_float(self.open),
            "high": _round_float(self.high),
            "low": _round_float(self.low),
            "close": _round_float(self.close),
            "volume": _round_float(self.volume),
            "symbol": self.symbol,
        }


@dataclass
class SegmentRecord:
    idx: int
    begin_idx: int
    end_idx: int
    t1: str
    t2: str
    p1: float
    p2: float
    high: float
    low: float
    dir: str
    is_sure: bool
    source_begin_idx: int | None = None
    source_end_idx: int | None = None
    anchor_zs_idx: int | None = None
    movement_type: str | None = None
    movement_direction: str | None = None
    movement_zs_count: int | None = None
    end_reason: str | None = None
    end_bsp_type: str | None = None
    structure_type: str | None = None
    structure_owner_zs_idx: int | None = None
    strict_structure_type: str | None = None
    strict_structure_owner_zs_idx: int | None = None
    display_end_idx: int | None = None
    display_t2: str | None = None
    display_p2: float | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "idx": int(self.idx),
            "begin_idx": int(self.begin_idx),
            "end_idx": int(self.end_idx),
            "t1": self.t1,
            "t2": self.t2,
            "p1": _round_float(self.p1),
            "p2": _round_float(self.p2),
            "high": _round_float(self.high),
            "low": _round_float(self.low),
            "dir": self.dir,
            "is_sure": bool(self.is_sure),
        }
        if self.source_begin_idx is not None:
            payload["source_begin_idx"] = int(self.source_begin_idx)
        if self.source_end_idx is not None:
            payload["source_end_idx"] = int(self.source_end_idx)
        if self.anchor_zs_idx is not None:
            payload["anchor_zs_idx"] = int(self.anchor_zs_idx)
        if self.movement_type is not None:
            payload["movement_type"] = self.movement_type
        if self.movement_direction is not None:
            payload["movement_direction"] = self.movement_direction
        if self.movement_zs_count is not None:
            payload["movement_zs_count"] = int(self.movement_zs_count)
        if self.end_reason is not None:
            payload["end_reason"] = self.end_reason
        if self.end_bsp_type is not None:
            payload["end_bsp_type"] = self.end_bsp_type
        if self.structure_type is not None:
            payload["structure_type"] = self.structure_type
        if self.structure_owner_zs_idx is not None:
            payload["structure_owner_zs_idx"] = int(self.structure_owner_zs_idx)
        if self.strict_structure_type is not None:
            payload["strict_structure_type"] = self.strict_structure_type
        if self.strict_structure_owner_zs_idx is not None:
            payload["strict_structure_owner_zs_idx"] = int(self.strict_structure_owner_zs_idx)
        if self.display_end_idx is not None:
            payload["display_end_idx"] = int(self.display_end_idx)
        if self.display_t2 is not None:
            payload["display_t2"] = self.display_t2
        if self.display_p2 is not None:
            payload["display_p2"] = _round_float(self.display_p2)
        return payload


@dataclass
class ZSRecord:
    idx: int
    begin_idx: int
    end_idx: int
    t1: str
    t2: str
    zg: float
    zd: float
    gg: float
    dd: float
    is_sure: bool
    start_segment_idx: int
    end_segment_idx: int
    segment_count: int
    bi_in_idx: int | None = None
    bi_out_idx: int | None = None
    is_one_bi_zs: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "idx": int(self.idx),
            "begin_idx": int(self.begin_idx),
            "end_idx": int(self.end_idx),
            "t1": self.t1,
            "t2": self.t2,
            "zg": _round_float(self.zg),
            "zd": _round_float(self.zd),
            "gg": _round_float(self.gg),
            "dd": _round_float(self.dd),
            "is_sure": bool(self.is_sure),
            "start_segment_idx": int(self.start_segment_idx),
            "end_segment_idx": int(self.end_segment_idx),
            "segment_count": int(self.segment_count),
            "is_one_bi_zs": bool(self.is_one_bi_zs),
        }
        if self.bi_in_idx is not None:
            payload["bi_in_idx"] = int(self.bi_in_idx)
        if self.bi_out_idx is not None:
            payload["bi_out_idx"] = int(self.bi_out_idx)
        return payload


@dataclass
class BSPRecord:
    idx: int
    segment_idx: int
    bar_idx: int
    t: str
    p: float
    type: str
    is_buy: bool
    is_seg: bool
    is_sure: bool
    relate_bsp1_segment_idx: int | None = None
    relate_bsp1_bar_idx: int | None = None
    relate_bsp1_time: str = ""
    relate_bsp1_type: str = ""
    features: dict[str, Any] = field(default_factory=dict)

    def type_values(self) -> list[str]:
        values: list[str] = []
        for raw_item in str(self.type or "").strip().lower().split(","):
            item = raw_item.strip()
            if not item:
                continue
            if item[0] in {"b", "s"} and len(item) > 1:
                item = item[1:]
            values.append(item)
        return values

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "idx": int(self.idx),
            "segment_idx": int(self.segment_idx),
            "bar_idx": int(self.bar_idx),
            "t": self.t,
            "p": _round_float(self.p),
            "type": self.type,
            "is_buy": bool(self.is_buy),
            "is_seg": bool(self.is_seg),
            "is_sure": bool(self.is_sure),
            "features": dict(self.features),
        }
        if self.relate_bsp1_segment_idx is not None:
            payload["relate_bsp1_segment_idx"] = int(self.relate_bsp1_segment_idx)
        if self.relate_bsp1_bar_idx is not None:
            payload["relate_bsp1_bar_idx"] = int(self.relate_bsp1_bar_idx)
        if self.relate_bsp1_time:
            payload["relate_bsp1_time"] = self.relate_bsp1_time
        if self.relate_bsp1_type:
            payload["relate_bsp1_type"] = self.relate_bsp1_type
        return payload


@dataclass
class LevelData:
    confirmed_segments: list[SegmentRecord] = field(default_factory=list)
    preview_segments: list[SegmentRecord] = field(default_factory=list)
    confirmed_zs: list[ZSRecord] = field(default_factory=list)
    preview_zs: list[ZSRecord] = field(default_factory=list)
    confirmed_bsps: list[BSPRecord] = field(default_factory=list)
    preview_bsps: list[BSPRecord] = field(default_factory=list)
    active_segment: SegmentRecord | None = None
    active_zs: ZSRecord | None = None
    active_bsp: BSPRecord | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    def all_segments(self) -> list[SegmentRecord]:
        return sorted([*self.confirmed_segments, *self.preview_segments], key=lambda item: item.idx)

    def all_zs(self) -> list[ZSRecord]:
        return sorted([*self.confirmed_zs, *self.preview_zs], key=lambda item: item.idx)

    def all_bsps(self) -> list[BSPRecord]:
        return sorted([*self.confirmed_bsps, *self.preview_bsps], key=lambda item: (item.segment_idx, item.idx))

    def to_dict(self) -> dict[str, Any]:
        return {
            "segments": [item.to_dict() for item in self.all_segments()],
            "zs": [item.to_dict() for item in self.all_zs()],
            "bsps": [item.to_dict() for item in self.all_bsps()],
            "active_segment": self.active_segment.to_dict() if self.active_segment else None,
            "active_zs": self.active_zs.to_dict() if self.active_zs else None,
            "active_bsp": self.active_bsp.to_dict() if self.active_bsp else None,
            "confirmed_segments": [item.to_dict() for item in self.confirmed_segments],
            "preview_segments": [item.to_dict() for item in self.preview_segments],
            "confirmed_zs": [item.to_dict() for item in self.confirmed_zs],
            "preview_zs": [item.to_dict() for item in self.preview_zs],
            "confirmed_bsps": [item.to_dict() for item in self.confirmed_bsps],
            "preview_bsps": [item.to_dict() for item in self.preview_bsps],
            "meta": dict(self.meta),
        }


@dataclass
class LevelResult:
    level_id: str
    depth: int
    source_level_id: str | None
    data: LevelData
    stop_reason: str | None = None

    @property
    def stats(self) -> dict[str, Any]:
        return {
            "confirmed_segment_count": len(self.data.confirmed_segments),
            "preview_segment_count": len(self.data.preview_segments),
            "confirmed_zs_count": len(self.data.confirmed_zs),
            "preview_zs_count": len(self.data.preview_zs),
            "confirmed_bsp_count": len(self.data.confirmed_bsps),
            "preview_bsp_count": len(self.data.preview_bsps),
            "all_segment_count": len(self.data.all_segments()),
            "all_zs_count": len(self.data.all_zs()),
            "all_bsp_count": len(self.data.all_bsps()),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "level_id": self.level_id,
            "depth": int(self.depth),
            "source_level_id": self.source_level_id,
            "stats": self.stats,
            "data": self.data.to_dict(),
            "stop_reason": self.stop_reason,
        }


@dataclass
class RecursiveResult:
    info: dict[str, Any]
    layers: list[LevelResult]

    def to_dict(self) -> dict[str, Any]:
        return {
            "info": dict(self.info),
            "layers": [item.to_dict() for item in self.layers],
        }


def level_id_for(base_level: str, depth: int) -> str:
    return f"{base_level}:L{depth}"


def make_level_result(
    *,
    base_level: str,
    depth: int,
    source_level_id: str | None,
    confirmed_segments: list[SegmentRecord],
    preview_segments: list[SegmentRecord],
    confirmed_zs: list[ZSRecord],
    preview_zs: list[ZSRecord],
    confirmed_bsps: list[BSPRecord] | None = None,
    preview_bsps: list[BSPRecord] | None = None,
    meta: Mapping[str, Any] | None = None,
    stop_reason: str | None = None,
) -> LevelResult:
    confirmed_bsps = list(confirmed_bsps or [])
    preview_bsps = list(preview_bsps or [])
    active_segment = preview_segments[-1] if preview_segments else None
    active_zs = preview_zs[-1] if preview_zs else None
    active_bsp = preview_bsps[-1] if preview_bsps else None
    return LevelResult(
        level_id=level_id_for(base_level, depth),
        depth=depth,
        source_level_id=source_level_id,
        data=LevelData(
            confirmed_segments=list(confirmed_segments),
            preview_segments=list(preview_segments),
            confirmed_zs=list(confirmed_zs),
            preview_zs=list(preview_zs),
            confirmed_bsps=confirmed_bsps,
            preview_bsps=preview_bsps,
            active_segment=active_segment,
            active_zs=active_zs,
            active_bsp=active_bsp,
            meta=dict(meta or {}),
        ),
        stop_reason=stop_reason,
    )


def build_recursive_info(symbol: str, base_level: str, max_depth: int, *, mode: str = "full_recompute") -> dict[str, Any]:
    return {
        "symbol": symbol,
        "base_level": base_level,
        "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "max_depth": int(max_depth),
        "mode": mode,
    }
