from __future__ import annotations

from typing import Any, Iterable, Mapping

from .io.models import KlineRecord, LevelResult
from .levels import compute_level0_from_klines as _compute_level0
from .front_half import compute_level0_from_front_half_snapshot as _compute_level0_from_front_half_snapshot


def compute_level0_from_klines(
    symbol: str,
    base_level: str,
    klines: Iterable[KlineRecord | Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
    *,
    use_rust: bool = True,
) -> LevelResult:
    return _compute_level0(
        symbol=symbol, base_level=base_level, klines=klines, config=config, use_rust=use_rust
    )


def compute_level0_from_front_half_snapshot(
    symbol: str,
    base_level: str,
    klines: Iterable[KlineRecord | Mapping[str, Any]],
    snapshot: Mapping[str, Any],
    config: Mapping[str, Any] | None = None,
) -> LevelResult:
    return _compute_level0_from_front_half_snapshot(
        symbol=symbol,
        base_level=base_level,
        klines=klines,
        snapshot=snapshot,
        config=config,
    )


def build_level0_segments_payload(level0: LevelResult) -> dict[str, Any]:
    data = level0.data.to_dict()
    return {
        "kind": "level0_segments",
        "level_id": level0.level_id,
        "depth": int(level0.depth),
        "source_level_id": level0.source_level_id,
        "stats": dict(level0.stats),
        **data,
    }


def build_level0_segments_payload_from_klines(
    symbol: str,
    base_level: str,
    klines: Iterable[KlineRecord | Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    level0 = compute_level0_from_klines(symbol=symbol, base_level=base_level, klines=klines, config=config)
    return build_level0_segments_payload(level0)


def build_official_l0_to_l4_from_segments(
    segments: Iterable[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "1M",
    previous_state: Mapping[str, Any] | None = None,
    force_full: bool = False,
) -> dict[str, Any]:
    """Stable authoritative L0-to-L4 entry for production callers."""

    from .production_api import build_authoritative_sidepath_outcome

    return build_authoritative_sidepath_outcome(
        list(segments),
        symbol=symbol,
        base_level=base_level,
        previous_state=previous_state,
        force_full=force_full,
    )
