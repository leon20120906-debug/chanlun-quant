"""Read-only comparison between side-path L0→L4 and current main outputs."""

from __future__ import annotations

from typing import Any, Mapping, Sequence


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or row.get("dir") or "").lower()
    if value in {"up", "down"}:
        return value
    return "up" if float(row.get("p2", 0.0)) >= float(row.get("p1", 0.0)) else "down"


def _endpoint_key(row: Mapping[str, Any]) -> tuple[str, str, int, int]:
    return (
        str(row.get("t1") or ""),
        str(row.get("t2") or ""),
        int(round(float(row.get("p1", 0.0)) * 1_000_000_000)),
        int(round(float(row.get("p2", 0.0)) * 1_000_000_000)),
    )


def compare_level_segments(
    side_segments: Sequence[Mapping[str, Any]],
    main_segments: Sequence[Mapping[str, Any]],
    *,
    level: str,
) -> dict[str, Any]:
    side = [dict(row) for row in side_segments]
    main = [dict(row) for row in main_segments]
    side_keys = {_endpoint_key(row) for row in side}
    main_keys = {_endpoint_key(row) for row in main}
    exact = side_keys & main_keys
    side_turns = {(str(row.get("t2") or ""), int(round(float(row.get("p2", 0.0)) * 1_000_000_000))) for row in side}
    main_turns = {(str(row.get("t2") or ""), int(round(float(row.get("p2", 0.0)) * 1_000_000_000))) for row in main}
    matched_turns = side_turns & main_turns
    side_same_direction = sum(_direction(a) == _direction(b) for a, b in zip(side, side[1:]))
    main_same_direction = sum(_direction(a) == _direction(b) for a, b in zip(main, main[1:]))
    return {
        "level": str(level),
        "sidepath_count": len(side),
        "main_count": len(main),
        "count_delta": len(side) - len(main),
        "exact_segment_match_count": len(exact),
        "sidepath_exact_match_ratio": round(len(exact) / len(side), 6) if side else 1.0,
        "main_exact_match_ratio": round(len(exact) / len(main), 6) if main else 1.0,
        "matched_turning_endpoint_count": len(matched_turns),
        "sidepath_turning_endpoint_match_ratio": round(len(matched_turns) / len(side_turns), 6) if side_turns else 1.0,
        "main_turning_endpoint_match_ratio": round(len(matched_turns) / len(main_turns), 6) if main_turns else 1.0,
        "sidepath_same_direction_adjacent_count": int(side_same_direction),
        "main_same_direction_adjacent_count": int(main_same_direction),
        "sidepath_only_examples": [list(value) for value in sorted(side_keys - main_keys)[:20]],
        "main_only_examples": [list(value) for value in sorted(main_keys - side_keys)[:20]],
    }


def compare_sidepath_to_main(
    sidepath_bundle: Mapping[str, Any],
    *,
    main_levels: Mapping[str, Sequence[Mapping[str, Any]]],
) -> dict[str, Any]:
    comparisons = []
    for level in sorted(main_levels):
        side_level = (sidepath_bundle.get("levels") or {}).get(level) or {}
        comparisons.append(
            compare_level_segments(
                side_level.get("segments") or [],
                main_levels[level],
                level=level,
            )
        )
    quality_gate = dict((sidepath_bundle.get("manifest") or {}).get("quality_gate") or {})
    return {
        "schema_version": "same_level_sidepath_shadow_compare_v1",
        "symbol": str(sidepath_bundle.get("symbol") or ""),
        "base_level": str(sidepath_bundle.get("base_level") or ""),
        "sidepath_status": str(sidepath_bundle.get("status") or ""),
        "sidepath_quality_gate": quality_gate,
        "comparison_is_diagnostic_not_equivalence_gate": True,
        "comparisons": comparisons,
    }


__all__ = ["compare_level_segments", "compare_sidepath_to_main"]
