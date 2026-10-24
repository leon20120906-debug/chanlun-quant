from __future__ import annotations

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT.parents[1] / "scripts" / "replay_bsp_online_prefixes.py"


def _module():
    spec = importlib.util.spec_from_file_location("replay_bsp_online_prefixes", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_review_snapshot_marks_final_events_by_their_actual_online_disposition() -> None:
    replay = _module()
    base_event = {
        "event_id": "formal-backfill",
        "bsp_code": "1B",
        "analysis_state": "NESTING_CONFIRMED",
        "side": "buy",
        "event_price": 100.0,
        "critical_leg": {"root_l0_segment_indices": [1]},
    }
    current_event = {
        **base_event,
        "event_id": "formal-current-only",
        "bsp_code": "3B",
    }
    prospective_formal = {
        **base_event,
        "event_id": "formal-watch",
        "analysis_state": "STRUCTURAL_CANDIDATE",
        "is_prospective": True,
    }
    official = {
        "levels": {
            "L0": {
                "segments": [
                    {
                        "idx": 1,
                        "direction": "up",
                        "p1": 99.0,
                        "p2": 101.0,
                        "source_root_l0_segment_indices": [1],
                    }
                ]
            },
            "L1": {"segments": []},
        },
        "centers_by_level": {"L1": []},
    }
    snapshot = replay.build_review_snapshot(
        clock={"as_of_bar_close_time": "2026-01-01 10:00:00", "generation_seq": 7},
        official=official,
        bsp={
            "events": [base_event, current_event],
            "prospective_tail_setups": [prospective_formal],
        },
        state={
            "historical_annotations": [
                {
                    "event_id": "formal-backfill",
                    "state": "BACKFILLED_HISTORICAL_ANCHOR",
                    "first_seen_time": "2026-01-01 09:10:00",
                    "is_backfilled": True,
                }
            ],
            "outbox": [],
            "open_setups": [],
            "current_decision": {},
        },
    )

    formal_by_id = {row["event_id"]: row for row in snapshot["events"]}
    assert formal_by_id["formal-backfill"]["online_disposition"] == "BACKFILLED_HISTORICAL_ANCHOR"
    assert formal_by_id["formal-backfill"]["online_is_actionable"] is False
    assert formal_by_id["formal-backfill"]["online_first_seen_time"] == "2026-01-01 09:10:00"
    assert formal_by_id["formal-current-only"]["online_disposition"] == "FINAL_SNAPSHOT_ONLY"
    assert formal_by_id["formal-current-only"]["online_is_actionable"] is False
    assert [row["event_id"] for row in snapshot["formal_candidate_events"]] == [
        "formal-watch"
    ]
    assert all(row.get("is_prospective") is not True for row in snapshot["events"])
    assert "历史回填" in replay._review_event_label(formal_by_id["formal-backfill"])
    assert "最终快照" in replay._review_event_label(formal_by_id["formal-current-only"])


def test_review_html_contains_actual_prefix_l0_l1_center_and_bsp_chart() -> None:
    replay = _module()
    snapshot = {
        "clock": {"as_of_bar_close_time": "2026-01-01 09:06:00"},
        "l0_segments": [
            {
                "idx": idx,
                "direction": "up" if idx % 2 else "down",
                "p1": 100 + idx,
                "p2": 101 + idx,
                "source_root_l0_segment_indices": [idx],
            }
            for idx in range(1, 7)
        ],
        "l1_segments": [
            {
                "idx": 10,
                "direction": "up",
                "p1": 101,
                "p2": 106,
                "source_root_l0_segment_indices": [1, 2, 3],
            },
            {
                "idx": 11,
                "direction": "down",
                "p1": 106,
                "p2": 103,
                "source_root_l0_segment_indices": [4, 5, 6],
            },
        ],
        "l1_centers": [
            {
                "start_seg_idx": 10,
                "end_seg_idx": 11,
                "zd": 103,
                "zg": 105,
                "lifecycle_state": "LIVE_TAIL_OPEN",
            }
        ],
        "events": [
            {
                "event_id": "formal-final",
                "bsp_code": "3B",
                "side": "buy",
                "event_time": "2026-01-01 09:05:00",
                "event_price": 103,
                "analysis_state": "NESTING_CONFIRMED",
                "online_disposition": "FINAL_SNAPSHOT_ONLY",
                "online_first_seen_time": "2026-01-01 09:06:00",
                "online_evidence_complete_time": "",
                "online_signal_time": "",
                "online_decision_cutoff_time": "2026-01-01 09:06:00",
                "critical_leg": {"root_l0_segment_indices": [4, 5, 6]},
            },
            {
                "bsp_code": "3B",
                "side": "buy",
                "event_price": 103,
                "is_prospective": True,
                "analysis_state": "STRUCTURAL_CANDIDATE",
                "critical_leg": {"root_l0_segment_indices": [4, 5, 6]},
            }
        ],
    }
    rendered = replay.render_online_review_html(
        {"outbox": [], "historical_annotations": []},
        {
            "observation_count": 1,
            "outbox_count": 0,
            "historical_annotation_count": 0,
            "future_function_violations": 0,
            "counts": {},
        },
        title="prefix review",
        review_snapshots=[snapshot],
    )

    assert "<svg" in rendered
    assert "细线=L0，粗青/橙线=L1" in rendered
    assert "正式历史回填=空心圆" in rendered
    assert "最终快照正式点=空心方块" in rendered
    assert "中枢 LIVE_TAIL_OPEN" in rendered
    assert "3B(WATCH)" not in rendered
    assert "3B(最终快照)" in rendered
    assert "formal-marker final-snapshot-marker" in rendered
    assert "确认依据" in rendered
    assert "后续结构状态" in rendered
    assert '"event_id": "formal-final"' in rendered
    assert "2026-01-01 09:05:00" in rendered
    assert "2026-01-01 09:06:00" in rendered


def test_causal_audit_checks_nested_center_and_confirmation_roots() -> None:
    replay = _module()
    checks, violations = replay.audit_causal_snapshot(
        {
            "as_of_root_l0_idx": 3,
            "events": [
                {
                    "event_id": "future-center",
                    "event_time": "2026-01-01 09:03:00",
                    "center": {"core_root_l0_segment_indices": [1, 4]},
                    "confirmation_path": [
                        {"root_l0_segment_indices": [2, 3]},
                    ],
                    "as_of": {"root_l0_idx": 3, "verified": True},
                }
            ],
        },
        as_of_bar_close_time="2026-01-01 09:04:00",
    )

    assert checks >= 3
    assert any(row["kind"] == "root_provenance_after_cutoff" for row in violations)


