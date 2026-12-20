"""V69 regression for one-sided endpoints inside one fixed center.

The first nine rows are NAS100 M1 segments 4831..4839, renumbered locally.
The test is self-contained so the production suite never reads an acceptance
artifact.  Local 1..7 are the user-selected down walk; local 8..9 confirm its
reverse third buy.
"""

from __future__ import annotations

import pytest

from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.l0_whole_priority import build_candidates
from chan_recursive_engine.pipeline.same_level_recursive import (
    _classify_recursive_level,
    canonicalize_root_l0_segments,
)


MIRROR_ANCHOR = 200.0

# (p1, p2, low, high, t1, t2); local index 1 is saved NAS100 segment 4831.
NAS_4831_4839 = (
    (30529.4, 30381.4, 30381.4, 30529.4, "2026-06-01 10:05:00", "2026-06-01 11:31:00"),
    (30381.4, 30441.9, 30381.4, 30441.9, "2026-06-01 11:31:00", "2026-06-01 13:50:00"),
    (30441.9, 30353.0, 30353.0, 30441.9, "2026-06-01 13:50:00", "2026-06-01 15:18:00"),
    (30353.0, 30634.5, 30353.0, 30634.5, "2026-06-01 15:18:00", "2026-06-01 20:54:00"),
    (30634.5, 30375.7, 30375.7, 30634.5, "2026-06-01 20:54:00", "2026-06-02 01:55:00"),
    (30375.7, 30423.2, 30375.7, 30423.2, "2026-06-02 01:55:00", "2026-06-02 02:39:00"),
    (30423.2, 30261.8, 30261.8, 30423.2, "2026-06-02 02:39:00", "2026-06-02 06:20:00"),
    (30261.8, 30490.8, 30261.8, 30490.8, "2026-06-02 06:20:00", "2026-06-02 10:23:00"),
    (30490.8, 30455.2, 30455.2, 30490.8, "2026-06-02 10:23:00", "2026-06-02 10:46:00"),
)

# A seven-row down walk whose origin is the only directional endpoint extreme.
# Rows 2..6 form one fixed center. The extra two rows must not complete this
# walk because the existing V43 channel still requires its terminal extreme.
START_ONLY_ENDPOINT = (
    (100.0, 80.0),
    (80.0, 90.0),
    (90.0, 70.0),
    (70.0, 95.0),
    (95.0, 72.0),
    (72.0, 85.0),
    (85.0, 75.0),
    (75.0, 105.0),
    (105.0, 96.0),
)


def _rows(
    values: tuple,
    *,
    mirror: bool = False,
    connector_wick: float | None = None,
) -> list[dict]:
    rows = []
    for idx, values_at_idx in enumerate(values, 1):
        if len(values_at_idx) == 2:
            p1, p2 = values_at_idx
            low, high = min(p1, p2), max(p1, p2)
            t1 = f"2026-01-01 00:{idx - 1:02}:00"
            t2 = f"2026-01-01 00:{idx:02}:00"
        else:
            p1, p2, low, high, t1, t2 = values_at_idx
        if connector_wick is not None and idx == 1:
            high = connector_wick
        if mirror:
            p1, p2, low, high = (
                MIRROR_ANCHOR - p1,
                MIRROR_ANCHOR - p2,
                MIRROR_ANCHOR - high,
                MIRROR_ANCHOR - low,
            )
        direction = "up" if p2 > p1 else "down"
        rows.append(
            {
                "idx": idx,
                "name": f"seg{idx}",
                "t1": t1,
                "t2": t2,
                "p1": p1,
                "p2": p2,
                "low": low,
                "high": high,
                "direction": direction,
                "dir": direction.upper(),
                "is_sure": True,
                "source_level": "L0_input",
                "source_level_local_indices": [idx],
                "source_root_l0_segment_indices": [idx],
            }
        )
    return rows


def _candidate(rows: list[dict], *, policy: str = "legacy_compatible") -> dict | None:
    graph, _ = build_candidates(rows, endpoint_policy=policy)
    return next(
        (
            candidate
            for candidate in graph.get(0, ())
            if int(candidate["end_offset"]) == 6
        ),
        None,
    )


def _classify(rows: list[dict]) -> dict:
    return _classify_recursive_level(
        rows,
        symbol="offline",
        level_name="L0",
        fixed_classification_head=True,
    )


def _unit(result: dict, start: int, end: int) -> dict:
    return next(
        unit
        for unit in result["payload"]["final_units"]
        if (unit.get("start_seg_idx"), unit.get("end_seg_idx")) == (start, end)
    )


@pytest.fixture(autouse=True)
def _rule_env(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")


def _assert_new_candidate(candidate: dict, *, start_extreme: bool, end_extreme: bool) -> None:
    assert candidate["partition_endpoint_status"] == "allowed_single_center_one_sided_directional_endpoint"
    assert candidate["endpoint_admission_channel"] == "single_center_one_sided_directional_endpoint"
    assert candidate["single_center_one_sided_directional_endpoint_used"] is True
    assert candidate["strict_start_endpoint_is_extreme"] is start_extreme
    assert candidate["strict_end_endpoint_is_extreme"] is end_extreme
    evidence = candidate["single_center_one_sided_directional_endpoint_evidence"]
    assert evidence["passed"] is True
    assert evidence["selected_center_member_count"] == 5
    assert evidence["strict_start_endpoint_is_extreme"] is start_extreme
    assert evidence["strict_end_endpoint_is_extreme"] is end_extreme


def test_saved_nas_walk_waits_for_4839_then_completes_and_audits() -> None:
    rows = _rows(NAS_4831_4839)
    candidate = _candidate(rows[:7])
    assert candidate is not None
    _assert_new_candidate(candidate, start_extreme=False, end_extreme=True)
    evidence = candidate["single_center_one_sided_directional_endpoint_evidence"]
    assert evidence["selected_center_core_indices"] == [2, 3, 4]
    assert evidence["selected_center_member_indices"] == [2, 3, 4, 5, 6]
    assert 4 in evidence["overrun_extreme_member_indices"]
    assert set(evidence["overrun_extreme_member_indices"]) <= {2, 3, 4, 5, 6}
    assert _candidate(rows[:7], policy="strict") is None

    assert not any(
        unit.get("completion_state") == "complete"
        and (unit.get("start_seg_idx"), unit.get("end_seg_idx")) == (1, 7)
        for unit in _classify(rows[:7])["payload"]["final_units"]
    )
    assert not any(
        unit.get("completion_state") == "complete"
        and (unit.get("start_seg_idx"), unit.get("end_seg_idx")) == (1, 7)
        for unit in _classify(rows[:8])["payload"]["final_units"]
    )

    result = _classify(rows)
    unit = _unit(result, 1, 7)
    assert unit["completion_state"] == "complete"
    assert unit["completion_confirming_seg_idx"] == 9
    witness = unit["completion_confirmation_witness"]
    assert witness["confirmation_channel"] == "reverse_third_bsp_completion"
    assert witness["reverse_structure_range"] == [8, 9]
    assert witness["third_bsp_event"]["cut_extreme_global_idx"] == 7
    assert witness["third_bsp_event"]["origin_prefix_reference"] is True

    report = audit_final_same_level_walks(result["payload"])
    assert report["fail_count"] == 0
    audited = next(
        row
        for row in report["unit_audits"]
        if (row["start_seg_idx"], row["end_seg_idx"]) == (1, 7)
    )
    assert audited["endpoint_audit"]["status"] == "allowed_single_center_one_sided_directional_endpoint"


@pytest.mark.parametrize("mirror", [False, True], ids=["down", "up"])
def test_start_only_directional_extreme_is_symmetric_but_does_not_complete_itself(
    mirror: bool,
) -> None:
    rows = _rows(START_ONLY_ENDPOINT, mirror=mirror)
    candidate = _candidate(rows[:7])
    assert candidate is not None
    _assert_new_candidate(candidate, start_extreme=True, end_extreme=False)
    assert _candidate(rows[:7], policy="strict") is None

    result = _classify(rows)
    assert not any(
        unit.get("completion_state") == "complete"
        and (unit.get("start_seg_idx"), unit.get("end_seg_idx")) == (1, 7)
        for unit in result["payload"]["final_units"]
    )
    assert not any(
        segment.get("source_level_local_indices") == list(range(1, 8))
        for segment in result["formal_next_segments"]
    )
    assert audit_final_same_level_walks(result["payload"])["fail_count"] == 0


def test_exception_rejects_extreme_created_outside_the_center_members() -> None:
    rows = _rows(NAS_4831_4839, connector_wick=30650.0)
    assert _candidate(rows[:7]) is None


@pytest.mark.parametrize(
    ("entry_high", "member_high"),
    [(30634.5, 30634.5), (30529.4, 30650.0)],
    ids=["later-member-reaches-same-high", "member-high-within-source"],
)
def test_fixed_center_can_own_an_extreme_in_its_source_range(entry_high, member_high):
    rows = _rows(NAS_4831_4839, connector_wick=entry_high)
    rows[3]["high"] = member_high
    candidate = _candidate(rows[:7])
    assert candidate is not None
    evidence = candidate["single_center_one_sided_directional_endpoint_evidence"]
    assert evidence["overrun_extreme_price"] == member_high
    assert 4 in evidence["overrun_extreme_member_indices"]


def test_compatibility_defaults_cannot_create_new_admission():
    rows = _rows(NAS_4831_4839)
    del rows[2]["is_sure"]
    normalized = canonicalize_root_l0_segments(rows[:7])
    normalized[2]["is_sure"] = True
    assert _candidate(normalized) is None
