from __future__ import annotations

import importlib.util
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "scripts" / "generate_l1_bsp_signal_review_html.py"
SPEC = importlib.util.spec_from_file_location("generate_l1_bsp_signal_review_html", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _segment(idx: int, root_start: int, root_end: int) -> dict:
    return {
        "idx": idx,
        "name": f"S{idx}",
        "direction": "down" if idx == 0 else "up",
        "p1": 100.0,
        "p2": 99.0 if idx == 0 else 101.0,
        "low": 98.5,
        "high": 101.5,
        "t1": "2026-01-01 00:00:00",
        "t2": "2026-01-01 00:01:00",
        "source_root_l0_segment_indices": list(range(root_start, root_end + 1)),
    }


def test_manual_review_html_is_version_bound_and_supports_false_negatives() -> None:
    levels = {
        level: {"segments": [_segment(0, 0, 0), _segment(1, 1, 1), _segment(2, 2, 2)]}
        for level in MODULE.LEVELS
    }
    bundle = {
        "schema_version": "bundle-test-v1",
        "generated_at": "2026-01-01T00:02:00Z",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "manifest": {
            "revision": "manifest-test",
            "algorithm_revision": "algorithm-test",
            "level_revisions": {level: f"{level.lower()}-test" for level in MODULE.CENTER_LEVELS},
            "center_level_revisions": {level: f"{level.lower()}-centers-test" for level in MODULE.CENTER_LEVELS},
        },
        "levels": levels,
        "centers_by_level": {
            "L0": [
                {
                    "center_id": 5, "zd": 99.1, "zg": 100.9, "dd": 98.4, "gg": 101.6,
                    "start_seg_idx": 0, "end_seg_idx": 2, "core_start_seg_idx": 0, "core_end_seg_idx": 2,
                    "leave_seg_idx": None, "segment_indices": [0, 1, 2], "core_segment_indices": [0, 1, 2],
                    "extension_segment_indices": [], "segment_count": 3, "parent_level": "L1",
                    "parent_segment_idx": 1, "parent_segment_name": "L1.0",
                    "lifecycle_state": "LIVE_TAIL_OPEN", "is_sure": False,
                }
            ],
            "L1": [
                {
                    "center_id": 7,
                    "zd": 99.2,
                    "zg": 100.8,
                    "start_seg_idx": 0,
                    "end_seg_idx": 2,
                    "core_start_seg_idx": 0,
                    "core_end_seg_idx": 2,
                    "leave_seg_idx": 3,
                    "segment_indices": [0, 1, 2],
                    "core_segment_indices": [0, 1, 2],
                    "extension_segment_indices": [],
                    "segment_count": 3,
                    "dd": 98.5,
                    "gg": 101.5,
                    "parent_level": "L2",
                    "parent_segment_idx": 1,
                    "parent_segment_name": "L2.0",
                    "lifecycle_state": "LEFT_INSIDE_PARENT",
                }
            ],
            "L2": [
                {
                    "center_id": 9,
                    "zd": 99.4,
                    "zg": 100.6,
                    "start_seg_idx": 0,
                    "end_seg_idx": 2,
                    "core_start_seg_idx": 0,
                    "core_end_seg_idx": 2,
                    "leave_seg_idx": 3,
                    "segment_indices": [0, 1, 2],
                    "core_segment_indices": [0, 1, 2],
                    "extension_segment_indices": [],
                    "segment_count": 3,
                    "dd": 98.0,
                    "gg": 102.0,
                    "parent_level": "L3",
                    "parent_segment_idx": 1,
                    "parent_segment_name": "L3.0",
                    "lifecycle_state": "LEFT_INSIDE_PARENT",
                }
            ],
            "L3": [
                {
                    "center_id": 11, "zd": 99.5, "zg": 100.5, "dd": 97.5, "gg": 102.5,
                    "start_seg_idx": 0, "end_seg_idx": 2, "core_start_seg_idx": 0, "core_end_seg_idx": 2,
                    "leave_seg_idx": None, "segment_indices": [0, 1, 2], "core_segment_indices": [0, 1, 2],
                    "extension_segment_indices": [], "segment_count": 3, "parent_level": "L4",
                    "parent_segment_idx": 1, "parent_segment_name": "L4.0",
                    "lifecycle_state": "PARENT_BOUNDARY_NO_LEAVE",
                }
            ],
        },
    }
    bsp = {
        "symbol": "XAUUSD",
        "base_level": "1M",
        "event_count": 1,
        "as_of_root_l0_idx": 2,
        "latest_market_time": "2026-01-01 00:01:00",
        "snapshot_revision": "snapshot-test",
        "manifest_revision": "manifest-test",
        "generation_revision": "generation-test",
        "events": [
            {
                "event_id": "event-test-1",
                "event_revision": "event-revision-test",
                "bsp_code": "1B",
                "bsp_type": 1,
                "bsp_family": "first_class",
                "side": "buy",
                "analysis_state": "NESTING_CONFIRMED",
                "event_time": "2026-01-01 06:00:00",
                "event_price": 99.0,
                "critical_leg": {"segment_idx": 0, "root_l0_segment_indices": [0]},
                "locator_confirmation": {
                    "status": "CONFIRMED",
                    "previous_leg_segment_idx": 0,
                    "terminal_leg_segment_idx": 1,
                    "confirmed_at": "2026-01-01 00:01:00",
                },
                "revisions": {"bsp_rules_revision": "rules-test"},
            }
        ],
    }

    output = MODULE.build_review_html(bundle, bsp)

    assert "<title>XAUUSD L0-L3严格中枢与L1 BSP人工审核</title>" in output
    assert "真实XAUUSD 1M数据" in output
    assert "机器结果与人工划分逐点对照" in output
    assert "新增人工漏报点" in output
    assert "导出审核JSON" in output and "导入审核JSON" in output
    assert "event-test-1" in output
    assert "snapshot-test" in output and "rules-test" in output
    assert '"structure_time":"2026-01-01 00:01:00"' in output
    assert '"event_time":"2026-01-01 06:00:00"' in output
    assert "`${lv}中枢#${c.center_id}" in output
    assert 'data-center-level="L0" checked' in output
    assert 'data-center-level="L1" checked' in output
    assert 'data-center-level="L2" checked' in output
    assert 'data-center-level="L3" checked' in output
    assert '"center_counts":{"L0":1,"L1":1,"L2":1,"L3":1}' in output
    assert "L0-L3 中枢明细" in output
    assert "实时尾部（可重绘）" in output
    assert "父段边界（无同父段离开）" in output
    assert "'data-center-state':c.lifecycle_state" in output
    assert '"state_counts":{"LEFT_INSIDE_PARENT":2,"PARENT_BOUNDARY_NO_LEAVE":1,"LIVE_TAIL_OPEN":1}' in output
    assert "结构候选 | ${e.structure_time}" in output
    assert "manual-structure-price" in output
    assert "manual-confirmation-time" in output
    assert "manual-confirmation-root" in output
    assert "manual-confirmation-price" in output
    assert "manifest_revision}:${data.generation_revision}" in output
    assert "审核JSON事件ID/revision集合不匹配" in output
    assert 'comparison_status:complete?\'COMPLETE\':\'INCOMPLETE\'' in output


def test_center_json_exports_l0_through_l3_with_exact_root_provenance_and_revision() -> None:
    l0_segments = [_segment(1, 1, 1), _segment(2, 2, 2), _segment(3, 3, 3)]
    l1_segments = [_segment(10, 4, 5), _segment(11, 6, 7), _segment(12, 8, 9)]
    l2_segments = [_segment(20, 4, 9), _segment(21, 10, 15), _segment(22, 16, 20)]
    l3_segments = [_segment(30, 4, 20)]
    bundle = {
        "schema_version": "bundle-test-v1",
        "generated_at": "2026-01-01T00:00:00Z",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "manifest": {
            "revision": "manifest-r1",
            "algorithm_revision": "algorithm-r1",
            "level_revisions": {level: f"level-{level.lower()}-r1" for level in MODULE.CENTER_LEVELS},
            "center_level_revisions": {level: f"centers-{level.lower()}-r1" for level in MODULE.CENTER_LEVELS},
        },
        "levels": {
            "L0": {"segments": l0_segments}, "L1": {"segments": l1_segments},
            "L2": {"segments": l2_segments}, "L3": {"segments": l3_segments},
        },
        "centers_by_level": {
            "L0": [{
                "center_id": 0, "parent_trend_id": 1, "zd": 99.1, "zg": 100.9,
                "dd": 98.4, "gg": 101.6, "start_seg_idx": 1, "end_seg_idx": 3,
                "core_start_seg_idx": 1, "core_end_seg_idx": 3,
                "core_segment_indices": [1, 2, 3], "extension_segment_indices": [],
                "segment_indices": [1, 2, 3], "segment_count": 3, "leave_seg_idx": None,
                "parent_level": "L1", "parent_segment_idx": 1, "parent_segment_name": "L1.0",
            }],
            "L1": [{
                "center_id": 1, "parent_trend_id": 2, "zd": 99.2, "zg": 100.8,
                "dd": 98.5, "gg": 101.5, "start_seg_idx": 10, "end_seg_idx": 12,
                "core_start_seg_idx": 10, "core_end_seg_idx": 12,
                "core_segment_indices": [10, 11, 12], "extension_segment_indices": [],
                "segment_indices": [10, 11, 12], "segment_count": 3, "leave_seg_idx": 13,
                "parent_level": "L2", "parent_segment_idx": 1, "parent_segment_name": "L2.0",
            }],
            "L2": [{
                "center_id": 2, "parent_trend_id": 3, "zd": 99.4, "zg": 100.6,
                "dd": 98.0, "gg": 102.0, "start_seg_idx": 20, "end_seg_idx": 22,
                "core_start_seg_idx": 20, "core_end_seg_idx": 22,
                "core_segment_indices": [20, 21, 22], "extension_segment_indices": [],
                "segment_indices": [20, 21, 22], "segment_count": 3, "leave_seg_idx": 23,
                "parent_level": "L3", "parent_segment_idx": 1, "parent_segment_name": "L3.0",
            }],
            "L3": [],
        },
    }

    payload = MODULE.build_center_layers_payload(bundle)

    assert payload["schema_version"] == "chan_l0_l3_centers_v1"
    assert payload["total_center_count"] == 3
    assert payload["source"]["manifest_revision"] == "manifest-r1"
    assert payload["source"]["level_revisions"] == {
        level: f"level-{level.lower()}-r1" for level in MODULE.CENTER_LEVELS
    }
    assert payload["source"]["center_level_revisions"] == {
        level: f"centers-{level.lower()}-r1" for level in MODULE.CENTER_LEVELS
    }
    assert payload["data_revision"].startswith("sha256:")
    l1 = payload["levels"]["L1"]["centers"][0]
    l2 = payload["levels"]["L2"]["centers"][0]
    l0 = payload["levels"]["L0"]["centers"][0]
    assert (l0["root_start"], l0["root_end"]) == (1, 3)
    assert (l1["root_start"], l1["root_end"]) == (4, 9)
    assert l1["source_root_l0_segment_indices"] == list(range(4, 10))
    assert (l2["root_start"], l2["root_end"]) == (4, 20)
    assert l2["segment_indices"] == [20, 21, 22]
    assert l1["parent_level"] == "L2" and l1["parent_segment_name"] == "L2.0"
    assert l2["parent_level"] == "L3" and l2["parent_segment_name"] == "L3.0"
    assert payload["levels"]["L3"]["center_count"] == 0
