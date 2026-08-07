from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _bundle(*, with_center: bool) -> dict:
    payload = {
        "segments": [
            {"idx": 1},
            {"idx": 2},
            {"idx": 3},
        ],
        "centers": [],
        "movements": [],
    }
    if with_center:
        payload["centers"] = [
            {
                "center_id": 7,
                "movement_id": 4,
                "core_segment_indices": [1, 2, 3],
                "zd": 100.0,
                "zg": 101.0,
            }
        ]
        payload["movements"] = [
            {
                "movement_id": 4,
                "center_ids": [7],
                "is_closed": False,
                "walk_type": "range",
            }
        ]
    return {
        "analysis_report": {
            "levels": [
                {
                    "level": "L0",
                    "payload": payload,
                }
            ]
        }
    }


def test_single_l0_segment_stays_in_prewatch() -> None:
    from chan_bsp.online.tail_projection import (
        evaluate_tail_l0_movement_watch_eligibility,
    )

    result = evaluate_tail_l0_movement_watch_eligibility(
        bundle=_bundle(with_center=False),
        tail={"source_level_local_indices": [1]},
    )

    assert result["status"] == "PREWATCH"
    assert result["reason"] == "official_l0_movement_not_formed"
    assert result["tail_l0_segment_count"] == 1


def test_official_l0_center_opens_watch_stage() -> None:
    from chan_bsp.online.tail_projection import (
        evaluate_tail_l0_movement_watch_eligibility,
    )

    result = evaluate_tail_l0_movement_watch_eligibility(
        bundle=_bundle(with_center=True),
        tail={"source_level_local_indices": [1, 2, 3]},
    )

    assert result["status"] == "READY"
    assert result["basis"] == "official_l0_movement_center_inside_tail"
    assert result["official_l0_center_count_inside_tail"] == 1
    assert result["movements"][0]["movement_id"] == 4
