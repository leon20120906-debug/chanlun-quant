from __future__ import annotations

from chan_recursive_engine.pipeline.same_level_delivery import (
    _mt5_center_payload,
    _revision,
)
from chan_recursive_engine.production_api import _validate_sidepath_center_payload


def _segment(idx: int, month: int) -> dict:
    return {
        "idx": idx,
        "t1": f"2026-{month:02d}-{idx:02d} 00:00:00",
        "t2": f"2026-{month:02d}-{idx:02d} 00:01:00",
    }


def _center(start: int, end: int, *, lane: str, members: list[int]) -> dict:
    return {
        "center_id": 10 + start,
        "start_seg_idx": start,
        "end_seg_idx": end,
        "segment_indices": members,
        "segment_count": len(members),
        "zd": 1.1,
        "zg": 1.2,
        "dd": 1.0,
        "gg": 1.3,
        "is_sure": False,
        "watch_only": True,
        "watch_reason": "forming_parent",
        "coordinate_lane": lane,
        "is_live_tail": True,
    }


def test_mt5_center_payload_exports_real_watch_centers_with_lane_times() -> None:
    formal_segments = [_segment(idx, 1) for idx in range(1, 6)]
    watch_segments = [_segment(idx, 2) for idx in range(1, 6)]
    official = {
        **_center(1, 3, lane="formal", members=[1, 2, 3]),
        "is_sure": True,
        "watch_only": False,
    }
    watch_center = _center(1, 3, lane="watch", members=[1, 2, 3])
    downgraded_formal_center = _center(2, 4, lane="formal", members=[2, 3, 4])
    boundary_probe = _center(4, 5, lane="watch", members=[4, 5])

    payload = _mt5_center_payload(
        [official],
        preview_centers=[watch_center, downgraded_formal_center, boundary_probe],
        level="L1",
        symbol="EURUSD",
        base_level="1M",
        level_segments=formal_segments,
        watch_level_segments=watch_segments,
        generated_at="2026-02-05 00:01:00",
    )

    assert payload["center_count"] == 1
    assert payload["preview_center_count"] == 2
    assert [row["name"] for row in payload["preview_centers"]] == ["L1PC_1", "L1PC_2"]
    assert payload["preview_centers"][0]["start_time"] == "2026.02.01 00:00:00"
    assert payload["preview_centers"][0]["end_time"] == "2026.02.03 00:01:00"
    assert payload["preview_centers"][1]["start_time"] == "2026.01.02 00:00:00"
    assert payload["preview_centers"][1]["end_time"] == "2026.01.04 00:01:00"
    assert all(
        row["watch_only"] is True and row["is_sure"] is False
        for row in payload["preview_centers"]
    )
    assert payload["revision"] == _revision(
        {
            "centers": payload["centers"],
            "preview_centers": payload["preview_centers"],
        }
    )
    errors: list[str] = []
    _validate_sidepath_center_payload(payload, "L1", "centers.json", errors)
    assert errors == []

    invalid = {**payload, "preview_center_count": 1}
    errors = []
    _validate_sidepath_center_payload(invalid, "L1", "centers.json", errors)
    assert "centers.json: preview_center_count != len(preview_centers)" in errors

    legacy = {key: value for key, value in payload.items() if not key.startswith("preview_")}
    errors = []
    _validate_sidepath_center_payload(legacy, "L1", "centers.json", errors)
    assert errors == []
