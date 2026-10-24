from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest

from scripts.audit import generate_l0_center_role_residual_review_html as review
from chan_recursive_engine.pipeline import final_walk_repair
from chan_recursive_engine.pipeline import l0_movement_classifier
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.l0_movement_classifier import (
    classify_l0_same_level_walks,
    _detect_complete_walk_internal_centers_v2,
    _legal_simple_walk_candidate,
)
from chan_recursive_engine.pipeline.same_level_recursive import (
    classify_same_level_authoritative,
    project_confirmed_walks_to_next_level,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
FULL_HISTORY_COLD_OUTCOME = (
    REPO_ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "full_history_current_hash"
    / "full48_20260903_newhash"
    / "7703d91e684177e4b2f51dc3253ccf2794e39831d115c008f0ce81f5b5221bf3_audit_10984c3d5c427880"
    / "cold_full_outcome.json"
)


def test_queue_is_frozen_and_sorted_without_old_labels() -> None:
    payload = review._build_payload()

    assert [case["case_id"] for case in payload["cases"]] == list(
        review.EXPECTED_CASE_IDS
    )
    assert len(payload["cases"]) == 11
    assert payload["selection"]["basis"] == (
        "completed_conflict_review_vs_complete_walk_internal_center_disagreement"
    )
    assert payload["selection"]["selected_case_ids"] == list(
        review.EXPECTED_CASE_IDS
    )
    assert "choice" not in payload
    assert "prediction" not in payload
    assert "truth" not in payload
    for case in payload["cases"]:
        assert "original_choice" not in case
        assert "manual_centers" not in case
        assert "conflict_pairs" not in case


def test_coverage_uses_only_case_ids() -> None:
    baseline = {"cases": [{"case_id": value} for value in review.COVERAGE_CASE_IDS]}
    mutated = deepcopy(baseline)
    mutated["cases"][0]["answer"] = "changed"
    mutated["cases"][0]["segment_roles"] = {"1": "center_member"}

    assert review._coverage_case_ids(baseline) == review._coverage_case_ids(mutated)


def test_coverage_rejects_unknown_duplicate_and_hash_drift() -> None:
    baseline = {"cases": [{"case_id": value} for value in review.COVERAGE_CASE_IDS]}

    duplicate = deepcopy(baseline)
    duplicate["cases"].append({"case_id": review.COVERAGE_CASE_IDS[0]})
    with pytest.raises(ValueError, match="coverage"):
        review._validate_coverage_payload(duplicate)

    unknown = deepcopy(baseline)
    unknown["cases"][0]["case_id"] = "manual-unknown"
    with pytest.raises(ValueError, match="coverage"):
        review._validate_coverage_payload(unknown)

    drifted = deepcopy(review._build_payload())
    drifted["source"]["conflict_review_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="source|hash"):
        review._validate_payload(drifted)


def test_generic_validator_rejects_invalid_boundary_and_cross_walk_center() -> None:
    payload = review._build_payload()
    case = payload["cases"][1]
    start, end = case["main_range"]

    invalid_walk = deepcopy(case["default_annotation"])
    invalid_walk["boundary_after_segment_indices"] = [start]
    invalid_walk["walk_ranges"] = [[start, start], [start + 1, end]]
    with pytest.raises(ValueError, match="walk|center"):
        review._validate_annotation(invalid_walk, case)

    cross_walk = deepcopy(case["default_annotation"])
    cross_walk["scope"] = [start, end - 1]
    cross_walk["boundary_after_segment_indices"] = [start + 4]
    cross_walk["walk_ranges"] = [[start, start + 4], [start + 5, end - 1]]
    cross_walk["manual_centers"] = [
        {
            "center_id": 1,
            "member_global_indices": [start + 3, start + 4, start + 5],
            "extension_global_indices": [],
        }
    ]
    for row in cross_walk["segment_roles"]:
        if start + 3 <= row["global_idx"] <= start + 5:
            row["role"] = "center_member"
            row["center_id"] = 1

    with pytest.raises(ValueError, match="center"):
        review._validate_annotation(cross_walk, case)


def test_document_roundtrip_and_html_controls() -> None:
    payload = review._build_payload()
    document = review.make_role_annotation_document(payload)
    assert review.validate_role_annotation_document(document, payload)["cases"]

    html = review.render_role_annotation_html(payload)
    for marker in (
        'id="prices"',
        'id="segIds"',
        'id="structureJudgement"',
        "KaiTi",
        "楷体",
        "Times New Roman",
        "原人工边界",
        "机器边界",
        "人工修正边界",
    ):
        assert marker in html
    assert "markerTop=3,markerBottom=32" in html
    assert "kind:'original',index:mainStart,label:'原起'" in html
    assert "kind:'original',index:mainEnd+1,label:'原终'" in html
    assert "kind:'machine',index:boundary.endpoint_global_idx+1,label:'机'" in html
    assert "kind:'manual',index:cut+1,label:'修'" in html
    assert "({original:-4,machine:0,manual:4}[marker.kind]||0)" in html
    assert "color:'#fbbf24',dash:'',width:4,labelY:11" in html
    assert "stroke:marker.color,'stroke-width':marker.width" in html
    assert "dash:'4 3'" in html
    assert "dash:'7 3'" in html
    assert "labelY:31" in html
    assert "addLine(box,'人工修正边界'" in html
    main_range_declaration = "const mainStart=item.main_range[0],mainEnd=item.main_range[1];"
    assert main_range_declaration in html
    assert html.index(main_range_declaration) < html.index("const markerDefs=[")
    lowered = html.lower()
    assert "original_choice" not in lowered
    assert "prediction" not in lowered
    assert "truth" not in lowered
    assert "choice" not in lowered


def _frozen_manifest_segments_by_index(payload: dict) -> dict[int, dict]:
    """Build a local source map from an immutable review manifest."""
    segments: dict[int, dict] = {}
    for case in payload.get("case_immutable_manifest") or []:
        for raw in case.get("segments") or []:
            index = int(raw["global_idx"])
            row = {**dict(raw), "idx": index}
            row.setdefault("dir", str(row.get("direction") or "").lower())
            existing = segments.get(index)
            if existing is not None:
                assert (
                    float(existing["p1"]),
                    float(existing["p2"]),
                ) == (float(row["p1"]), float(row["p2"])), index
                continue
            segments[index] = row
    return segments


def test_v2_role_parser_matches_all_eleven_confirmed_residual_cases() -> None:
    root = Path(__file__).resolve().parents[2]
    manual_path = root / "rengong" / "xauusd_l0_center_role_residual_annotations_v1.json"
    manual = json.loads(manual_path.read_text(encoding="utf-8-sig"))
    source = _frozen_manifest_segments_by_index(manual)

    for case in manual["cases"]:
        start, end = (int(value) for value in case["range"])
        rows = [source[index] for index in range(start, end + 1)]
        parsed = _detect_complete_walk_internal_centers_v2(rows)
        assert parsed["valid"] is True, case["case_id"]
        expected = {
            int(row["global_idx"]): (str(row["role"]), row.get("center_id"))
            for row in case["segment_roles"]
            if start <= int(row["global_idx"]) <= end
        }
        actual = {
            start + int(row["relative_offset"]): (
                str(row["role"]),
                row.get("center_id"),
            )
            for row in parsed["segment_roles"]
        }
        assert actual == expected, case["case_id"]
        if not case["manual_centers"]:
            assert parsed["centers"] == [], case["case_id"]


def test_cold_full_repair_reproduces_all_eleven_confirmed_residual_walks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise the production classifier and repair path on the full input.

    The full-history source is a fixed audit capture because the raw
    5,727-segment source is intentionally not duplicated in the repository.
    Pinning one capture makes this regression deterministic; selecting by
    filesystem mtime or silently skipping would allow an unrelated run to
    change the input under test.
    """
    root = REPO_ROOT
    manual_path = root / "rengong" / "xauusd_l0_center_role_residual_annotations_v1.json"
    manual = json.loads(manual_path.read_text(encoding="utf-8-sig"))
    assert FULL_HISTORY_COLD_OUTCOME.is_file(), str(FULL_HISTORY_COLD_OUTCOME)
    outcome = json.loads(FULL_HISTORY_COLD_OUTCOME.read_text(encoding="utf-8-sig"))
    source = outcome["report"]["levels"][0]["payload"]["segments"]
    assert len(source) >= 5_000

    terminal_snapshots: dict[str, list[dict]] = {}
    original_terminal_rebalance = l0_movement_classifier._terminal_extreme_rebalance_final_units

    def capture_terminal_rebalance_input(
        final_units,
        *,
        segment_by_idx,
        **kwargs,
    ):
        terminal_snapshots["initial"] = deepcopy([dict(row) for row in final_units])
        repaired_units, repairs = original_terminal_rebalance(
            final_units,
            segment_by_idx=segment_by_idx,
            **kwargs,
        )
        terminal_snapshots["final"] = deepcopy([dict(row) for row in repaired_units])
        return repaired_units, repairs

    monkeypatch.setattr(
        l0_movement_classifier,
        "_terminal_extreme_rebalance_final_units",
        capture_terminal_rebalance_input,
    )

    classified = classify_l0_same_level_walks(
        source,
        symbol="XAUUSD",
        base_level="L0",
    )
    red_role_events = [
        row["role_cut_retract_event"]
        for row in classified.get("red_parent_splits") or []
        if row.get("role_cut_retract_event")
        if str(row["role_cut_retract_event"].get("repair_type") or "")
        == "red_parent_role_cut_retract"
    ]
    assert [row["event_range"] for row in red_role_events] == [
        [4803, 4813],
        [4877, 4887],
    ]
    suffix_role_events = [
        row["role_cut_retract_event"]
        for row in classified.get("red_parent_splits") or []
        if row.get("role_cut_retract_event")
        if str(row["role_cut_retract_event"].get("repair_type") or "")
        == "red_parent_suffix_role_cut_retract"
    ]
    suffix_ranges = [row["event_range"] for row in suffix_role_events]
    assert [3704, 3716] in suffix_ranges
    assert [4464, 4476] in suffix_ranges
    assert [3944, 3954] not in suffix_ranges
    assert [4965, 4975] not in suffix_ranges
    for event in suffix_role_events:
        assert event["producer_range"][0] < event["event_range"][0]
        assert event["producer_range"][1] == event["event_range"][1]
        assert event["source_range"] == event["event_range"]
        assert event["replacement_ranges"] == [event["event_range"]]
        assert event["source_ranges"][0][0] == event["event_range"][0]
        assert event["source_ranges"][-1][1] == event["event_range"][1]
        assert event["deleted_cut_indices"] == [
            range_row[1] for range_row in event["source_ranges"][:2]
        ]
        assert event["preserved_producer_ranges"]
        assert event["preserved_producer_ranges"][0][0] == event["producer_range"][0]
        assert event["preserved_producer_ranges"][-1][1] + 1 == event["event_range"][0]
        assert all(
            range_row[1] < event["event_range"][0]
            for range_row in event["preserved_producer_ranges"]
        )
        assert event["decision_asof"] == event["producer_range"][1]
        assert event["suffix_child_count"] == 3
    production_text = (
        root
        / "delivery"
        / "src"
        / "chan_recursive_engine"
        / "pipeline"
        / "l0_movement_classifier.py"
    ).read_text(encoding="utf-8")
    for literal in ("3704", "3716", "4464", "4476", "3944", "3954", "4965", "4975"):
        assert literal not in production_text
    upgrade_tail_events = [
        row
        for row in classified.get("final_assembly_repairs") or []
        if str(row.get("repair_type") or "") == "upgrade_a_tail_role_rephase"
    ]
    assert [4837, 4851] in [row["event_range"] for row in upgrade_tail_events]
    assert [
        [4837, 4845],
        [4846, 4848],
        [4849, 4851],
    ] in [row["replacement_ranges"] for row in upgrade_tail_events]
    terminal_events = [
        row
        for row in classified.get("final_assembly_repairs") or []
        if str(row.get("repair_type") or "") == "terminal_extreme_rebalance"
    ]
    assert terminal_events
    assert all(
        row.get("outside_partition_cuts_unchanged") is True
        and row.get("outside_partition_cuts_before")
        == row.get("outside_partition_cuts_after")
        for row in terminal_events
    )
    assert set(terminal_snapshots) == {"initial", "final"}

    def partition_cuts(units: list[dict]) -> set[int]:
        ordered = sorted(
            units,
            key=lambda row: (
                int(row.get("start_seg_idx", 0)),
                int(row.get("end_seg_idx", 0)),
                int(row.get("final_unit_id", 0)),
            ),
        )
        return {
            int(left["end_seg_idx"])
            for left, right in zip(ordered, ordered[1:])
            if int(right["start_seg_idx"]) == int(left["end_seg_idx"]) + 1
        }

    initial_cuts = partition_cuts(terminal_snapshots["initial"])
    final_cuts = partition_cuts(terminal_snapshots["final"])
    dependency_components: list[list[int]] = []
    for event in sorted(
        terminal_events,
        key=lambda row: (
            int(row["source_range"][0]),
            int(row["source_range"][1]),
        ),
    ):
        event_start, event_end = (int(value) for value in event["source_range"])
        if not dependency_components or event_start > dependency_components[-1][1]:
            dependency_components.append([event_start, event_end])
        else:
            dependency_components[-1][1] = max(
                dependency_components[-1][1],
                event_end,
            )

    # Multiple independent terminal events may legitimately change different
    # parts of the same final partition.  Compare once outside the union of
    # every event-owned domain; comparing once per component would wrongly
    # treat the other events' legal edits as out-of-domain mutations.
    mutable_cuts = {
        cut
        for event_start, event_end in dependency_components
        for cut in range(event_start, event_end)
    }
    assert initial_cuts - mutable_cuts == final_cuts - mutable_cuts

    repaired = final_walk_repair.repair_final_same_level_walks(classified)
    actual_ranges = {
        (
            int(unit["start_seg_idx"]),
            int(unit["end_seg_idx"]),
        )
        for unit in repaired["final_units"]
        if str(unit.get("unit_type") or "") == "walk"
    }
    assert (5004, 5010) in actual_ranges
    assert (5213, 5225) in actual_ranges
    published_repairs = [
        *(classified.get("final_assembly_repairs") or []),
        *(repaired.get("repairs") or []),
    ]
    assert not any(
        str(row.get("repair_type") or "") == "forward_endpoint_exception_recomposition"
        and int(row["source_range"][0]) <= 5010
        and int(row["source_range"][1]) >= 5004
        for row in published_repairs
    )
    expected_ranges = {
        (int(case["range"][0]), int(case["range"][1]))
        for case in manual["cases"]
    }
    assert expected_ranges <= actual_ranges
    assert len(expected_ranges) == 11


def test_upgrade_a_terminal_parent_suffix_retract_full_cold_validation() -> None:
    """The approved terminal parent suffix rule repairs only its gold cases."""
    outcome = json.loads(FULL_HISTORY_COLD_OUTCOME.read_text(encoding="utf-8-sig"))
    source = outcome["report"]["levels"][0]["payload"]["segments"]
    classified = classify_l0_same_level_walks(
        source,
        symbol="XAUUSD",
        base_level="L0",
    )

    ordered_rules = classified["final_assembly_policy"]["ordered_rules"]
    assert ordered_rules[-1] == (
        "upgrade_a_same_parent_terminal_red_suffix_retract_after_final_assembly"
    )
    assert ordered_rules.index(
        "upgrade_a_audit_tail_plus_same_parent_residual_plus_confirmed_right_guard_role_rephase"
    ) < ordered_rules.index(
        "isolate_physical_prefix_suffix_nonwalk_residual_before_generic_repair_and_reattach_by_provenance"
    )

    events = [
        row
        for row in classified.get("final_assembly_repairs") or []
        if str(row.get("repair_type") or "")
        == "upgrade_a_terminal_parent_suffix_retract"
    ]
    assert [row["event_range"] for row in events] == [
        [4000, 4016],
        [4401, 4413],
    ]
    assert not any(
        row.get("event_range") in (
            [4256, 4270],
            [4458, 4476],
            [4965, 4975],
        )
        for row in events
    )

    walk_ranges = {
        (
            int(row["start_seg_idx"]),
            int(row["end_seg_idx"]),
        )
        for row in classified.get("final_walks") or []
    }
    assert {(4000, 4016), (4401, 4413)} <= walk_ranges

    final_units = classified.get("final_units") or []
    final_cuts = {
        int(left["end_seg_idx"])
        for left, right in zip(final_units, final_units[1:])
        if int(right["start_seg_idx"]) == int(left["end_seg_idx"]) + 1
    }
    for event in events:
        assert event["source_range"] == event["event_range"]
        assert len(event["source_ranges"]) == 3
        assert event["replacement_ranges"] == [event["event_range"]]
        assert event["deleted_cut_indices"] == [
            event["source_ranges"][0][1],
            event["source_ranges"][1][1],
        ]
        assert not set(event["deleted_cut_indices"]) & final_cuts
        assert event["decision_asof_seg_idx"] == event["event_range"][1]

    production_text = (
        REPO_ROOT
        / "delivery"
        / "src"
        / "chan_recursive_engine"
        / "pipeline"
        / "l0_movement_classifier.py"
    ).read_text(encoding="utf-8")
    for literal in (
        "4000",
        "4016",
        "4401",
        "4413",
        "4256",
        "4270",
        "4458",
        "4476",
        "4965",
        "4975",
    ):
        assert literal not in production_text


def test_upgrade_a_terminal_parent_suffix_retract_is_temporally_stable() -> None:
    """A seed event remains identical across the next append and full replay."""
    outcome = json.loads(FULL_HISTORY_COLD_OUTCOME.read_text(encoding="utf-8-sig"))
    source = outcome["report"]["levels"][0]["payload"]["segments"]

    seed = classify_same_level_authoritative(
        source[:4413],
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="terminal-parent-suffix-retract-test",
        force_full=True,
    )
    seed_l0 = next(level for level in seed["report"]["levels"] if level["level"] == "L0")
    seed_events = [
        row
        for row in seed_l0["payload"].get("final_assembly_repairs") or []
        if str(row.get("repair_type") or "")
        == "upgrade_a_terminal_parent_suffix_retract"
    ]
    assert [row["event_range"] for row in seed_events] == [
        [4000, 4016],
        [4401, 4413],
    ]

    appended = classify_same_level_authoritative(
        source[:4420],
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="terminal-parent-suffix-retract-test",
        previous_state=seed["next_state"],
    )
    force_full = classify_same_level_authoritative(
        source[:4420],
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="terminal-parent-suffix-retract-test",
        force_full=True,
    )

    def l0_range_signature(result: dict) -> list[tuple]:
        l0 = next(level for level in result["report"]["levels"] if level["level"] == "L0")
        return [
            (
                int(row["start_seg_idx"]),
                int(row["end_seg_idx"]),
                str(row.get("unit_type") or ""),
                str(row.get("direction") or ""),
                str(row.get("label") or ""),
                str(row.get("source_layer") or ""),
                int(row.get("segment_count") or 0),
            )
            for row in l0["payload"].get("final_units") or []
        ]

    assert appended["update_mode"] == "incremental"
    assert l0_range_signature(appended) == l0_range_signature(force_full)
    appended_l0 = next(level for level in appended["report"]["levels"] if level["level"] == "L0")
    assert any(
        row.get("event_range") == [4401, 4413]
        and str(row.get("repair_type") or "")
        == "upgrade_a_terminal_parent_suffix_retract"
        for row in appended_l0["payload"].get("final_assembly_repairs") or []
    )


def test_completed_center_tail_pair_boundary_rephase_full_cold_validation() -> None:
    """The completed-center tail rule repairs only the two approved windows."""
    outcome = json.loads(FULL_HISTORY_COLD_OUTCOME.read_text(encoding="utf-8-sig"))
    source = outcome["report"]["levels"][0]["payload"]["segments"]
    classified = classify_l0_same_level_walks(
        source[:5020],
        symbol="XAUUSD",
        base_level="L0",
    )

    events = [
        row
        for row in classified.get("final_assembly_repairs") or []
        if str(row.get("repair_type") or "")
        == "completed_center_tail_pair_boundary_rephase"
    ]
    assert len(events) == 2
    assert [
        (
            row["source_ranges"],
            row["replacement_ranges"],
            row["deleted_cut_indices"],
            row["added_cut_indices"],
        )
        for row in events
    ] == [
        (
            [[3490, 3496], [3497, 3501]],
            [[3490, 3498], [3499, 3501]],
            [3496],
            [3498],
        ),
        (
            [[3730, 3736], [3737, 3743]],
            [[3730, 3738], [3739, 3743]],
            [3736],
            [3738],
        ),
    ]
    assert [row["event_range"] for row in events] == [
        [3490, 3501],
        [3730, 3743],
    ]
    assert all(row["boundary_shift"] == 2 for row in events)
    assert [
        (row["guard_start_seg_idx"], row["guard_direction"])
        for row in events
    ] == [(3502, "up"), (3744, "up")]
    assert all(
        len(row["source_ranges"]) == len(row["replacement_ranges"]) == 2
        for row in events
    )
    for row in events:
        quality = row["quality_facts"]
        assert quality["old_strict_endpoint_extreme_scores"] == [2, 1]
        assert quality["new_strict_endpoint_extreme_scores"] == [2, 2]
        assert quality["new_favorable_move_total"] > quality["old_favorable_move_total"]
        assert quality["old_walk_count"] == quality["new_walk_count"] == 2
        v2 = row["v2_structure_facts"]
        assert v2["old_left"]["valid"] is True
        assert v2["old_left"]["center_count"] == 1
        assert v2["old_left"]["core_length"] == 3
        assert v2["old_left"]["extension_length"] == 2
        assert v2["old_left"]["member_count"] == 5
        assert v2["old_left"]["connector_relative_offsets"] == [0]
        assert v2["old_left"]["terminal_leave_relative_offsets"] == [6]
        assert v2["old_left"]["protected_structure_violations"] == []
        assert v2["old_donor"]["valid"] is True
        assert v2["old_donor"]["center_count"] == 1
        assert v2["old_donor"]["member_count"] == 3
        assert v2["old_donor"]["extension_length"] == 0
        assert len(v2["old_donor"]["terminal_leave_relative_offsets"]) == 1
        assert v2["old_donor"]["donated_remainder_count"] >= 3
        for name in ("new_left", "new_donor"):
            assert v2[name]["valid"] is True
            assert v2[name]["hard_structure_violations"] == []
            assert v2[name]["segment_count"] >= 3
            assert v2[name]["segment_count"] % 2 == 1
        assert v2["new_left"]["role_names"] == [
            "connector",
            "center_member",
            "center_member",
            "center_member",
            "center_extension",
            "center_extension",
            "leave",
            "leave",
            "leave",
        ]
    assert all(row["observation_horizon"] == 5020 for row in events)
    assert all(row["outside_event_cuts_unchanged"] is True for row in events)

    event_ranges = [row["event_range"] for row in events]
    for candidate in (1947, 2102, 2936, 3244, 3862):
        assert not any(start <= candidate <= end for start, end in event_ranges)

    production_text = (
        REPO_ROOT
        / "delivery"
        / "src"
        / "chan_recursive_engine"
        / "pipeline"
        / "l0_movement_classifier.py"
    ).read_text(encoding="utf-8")
    for literal in ("3490", "3501", "3730", "3743", "1947", "2102", "2936", "3244", "3862"):
        assert literal not in production_text


def test_completed_center_tail_pair_boundary_rephase_is_causal_and_incrementally_stable() -> None:
    """The rule appears only after its post-guard and remains stable on append."""
    outcome = json.loads(FULL_HISTORY_COLD_OUTCOME.read_text(encoding="utf-8-sig"))
    source = outcome["report"]["levels"][0]["payload"]["segments"]

    def l0_payload(result: dict) -> dict:
        return next(level for level in result["report"]["levels"] if level["level"] == "L0")["payload"]

    def rephase_events(result: dict) -> list[dict]:
        return [
            row
            for row in l0_payload(result).get("final_assembly_repairs") or []
            if str(row.get("repair_type") or "")
            == "completed_center_tail_pair_boundary_rephase"
        ]

    def event_signature(result: dict) -> list[tuple]:
        return [
            (
                row["repair_event_id"],
                tuple(tuple(value) for value in row["source_ranges"]),
                tuple(tuple(value) for value in row["replacement_ranges"]),
            )
            for row in rephase_events(result)
        ]

    def l0_range_signature(result: dict) -> list[tuple]:
        return [
            (
                int(row["start_seg_idx"]),
                int(row["end_seg_idx"]),
                str(row.get("unit_type") or ""),
                str(row.get("direction") or ""),
                str(row.get("source_layer") or ""),
                int(row.get("segment_count") or 0),
            )
            for row in l0_payload(result).get("final_units") or []
        ]

    seed_3501 = classify_same_level_authoritative(
        source[:3501],
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="completed-center-tail-pair-rephase-test",
        force_full=True,
    )
    assert rephase_events(seed_3501) == []

    appended_3510 = classify_same_level_authoritative(
        source[:3510],
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="completed-center-tail-pair-rephase-test",
        previous_state=seed_3501["next_state"],
    )
    full_3510 = classify_same_level_authoritative(
        source[:3510],
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="completed-center-tail-pair-rephase-test",
        force_full=True,
    )
    assert appended_3510["update_mode"] == "incremental"
    assert l0_range_signature(appended_3510) == l0_range_signature(full_3510)
    assert event_signature(appended_3510) == event_signature(full_3510)
    assert rephase_events(appended_3510) == []
    appended_3519 = classify_same_level_authoritative(
        source[:3519],
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="completed-center-tail-pair-rephase-test",
        previous_state=appended_3510["next_state"],
    )
    full_3519 = classify_same_level_authoritative(
        source[:3519],
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="completed-center-tail-pair-rephase-test",
        force_full=True,
    )
    assert rephase_events(appended_3519)[0]["source_ranges"] == [
        [3490, 3496],
        [3497, 3501],
    ]
    assert l0_range_signature(appended_3519) == l0_range_signature(full_3519)
    assert event_signature(appended_3519) == event_signature(full_3519)

    seed_3746 = classify_same_level_authoritative(
        source[:3746],
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="completed-center-tail-pair-rephase-test",
        force_full=True,
    )
    assert len(rephase_events(seed_3746)) == 1
    assert all(
        row["source_ranges"] != [[3730, 3736], [3737, 3743]]
        for row in rephase_events(seed_3746)
    )

    appended_3751 = classify_same_level_authoritative(
        source[:3751],
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="completed-center-tail-pair-rephase-test",
        previous_state=seed_3746["next_state"],
    )
    full_3751 = classify_same_level_authoritative(
        source[:3751],
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="completed-center-tail-pair-rephase-test",
        force_full=True,
    )
    assert appended_3751["update_mode"] == "incremental"
    assert rephase_events(appended_3751)[-1]["source_ranges"] == [
        [3730, 3736],
        [3737, 3743],
    ]
    assert l0_range_signature(appended_3751) == l0_range_signature(full_3751)
    assert event_signature(appended_3751) == event_signature(full_3751)

    appended_3904 = classify_same_level_authoritative(
        source[:3904],
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="completed-center-tail-pair-rephase-test",
        previous_state=appended_3751["next_state"],
    )
    full_3904 = classify_same_level_authoritative(
        source[:3904],
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="completed-center-tail-pair-rephase-test",
        force_full=True,
    )
    full_5020 = classify_same_level_authoritative(
        source[:5020],
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="completed-center-tail-pair-rephase-test",
        force_full=True,
    )
    # This append is intentionally much larger than the compact incremental
    # window.  The safe contract is a full fallback with identical output,
    # not an unsafe tail stitch across the historical rephase.
    assert appended_3904["update_mode"] == "fallback_full"
    assert l0_range_signature(appended_3904) == l0_range_signature(full_3904)
    assert event_signature(appended_3904) == event_signature(full_3904)
    assert event_signature(full_3904) == event_signature(full_5020)
    assert event_signature(full_3904) == event_signature(appended_3751)


def test_authoritative_cold_full_l0_contains_all_eleven_confirmed_residual_walks() -> None:
    """The public cold/full entry must retain the same L0 role boundaries."""
    root = REPO_ROOT
    manual_path = root / "rengong" / "xauusd_l0_center_role_residual_annotations_v1.json"
    manual = json.loads(manual_path.read_text(encoding="utf-8-sig"))
    assert FULL_HISTORY_COLD_OUTCOME.is_file(), str(FULL_HISTORY_COLD_OUTCOME)
    artifact = json.loads(FULL_HISTORY_COLD_OUTCOME.read_text(encoding="utf-8-sig"))
    source = artifact["report"]["levels"][0]["payload"]["segments"]
    assert len(source) >= 5_000

    outcome = classify_same_level_authoritative(
        source,
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="residual-review-test",
        force_full=True,
    )
    assert outcome["update_mode"] == "forced_full_recompute"
    assert outcome["requires_full_audit"] is True
    report = outcome["report"]
    l0 = next(level for level in report["levels"] if level["level"] == "L0")
    actual_ranges = {
        (
            int(unit["start_seg_idx"]),
            int(unit["end_seg_idx"]),
        )
        for unit in l0["payload"].get("final_units") or []
        if str(unit.get("unit_type") or "") == "walk"
    }
    expected_ranges = {
        (int(case["range"][0]), int(case["range"][1]))
        for case in manual["cases"]
    }
    assert expected_ranges <= actual_ranges


def test_v2_role_parser_is_invariant_under_price_mirror_and_direction_flip() -> None:
    root = Path(__file__).resolve().parents[2]
    manual_path = root / "rengong" / "xauusd_l0_center_role_residual_annotations_v1.json"
    manual = json.loads(manual_path.read_text(encoding="utf-8-sig"))
    source = _frozen_manifest_segments_by_index(manual)
    base_rows = [source[index] for index in range(4837, 4846)]
    mirrored_rows = []
    for row in base_rows:
        p1, p2 = -float(row["p1"]), -float(row["p2"])
        mirrored_rows.append(
            {
                **row,
                "p1": p1,
                "p2": p2,
                "low": min(p1, p2),
                "high": max(p1, p2),
                "dir": "up" if p2 > p1 else "down",
                "direction": "up" if p2 > p1 else "down",
            }
        )

    base = _detect_complete_walk_internal_centers_v2(base_rows)
    mirrored = _detect_complete_walk_internal_centers_v2(mirrored_rows)
    base_roles = [
        (row["role"], row.get("center_id"))
        for row in base["segment_roles"]
    ]
    mirrored_roles = [
        (row["role"], row.get("center_id"))
        for row in mirrored["segment_roles"]
    ]
    assert base["valid"] is True
    assert mirrored["valid"] is True
    assert base_roles == mirrored_roles
    assert len(base["centers"]) == len(mirrored["centers"])
    assert base["walk_direction"] == "down"
    assert mirrored["walk_direction"] == "up"
    assert any(
        bool(
            (candidate.get("role_order_features") or {}).get(
                "anchored_extension"
            )
        )
        for candidate in base["candidate_selection"]["candidates"]
    )
    assert any(
        bool(
            (candidate.get("role_order_features") or {}).get(
                "anchored_extension"
            )
        )
        for candidate in mirrored["candidate_selection"]["candidates"]
    )


def _price_sequence_rows(values: list[float]) -> list[dict]:
    rows = []
    for index, (p1, p2) in enumerate(zip(values, values[1:]), start=1):
        rows.append(
            {
                "idx": index,
                "p1": float(p1),
                "p2": float(p2),
                "low": float(min(p1, p2)),
                "high": float(max(p1, p2)),
                "dir": "up" if p2 > p1 else "down",
                "direction": "up" if p2 > p1 else "down",
            }
        )
    return rows


def _audit_and_project_one_l0_walk(rows: list[dict]) -> tuple[dict, list[dict]]:
    indices = [int(row["idx"]) for row in rows]
    unit = {
        "final_unit_id": 0,
        "unit_type": "walk",
        "start_seg_idx": indices[0],
        "end_seg_idx": indices[-1],
        "segment_indices": indices,
        "segment_count": len(indices),
        "direction": str(rows[0]["dir"]),
        "is_sure": True,
    }
    payload = {
        "base_level": "L0",
        "segments": rows,
        "final_units": [unit],
    }
    audit = audit_final_same_level_walks(payload)
    projected = project_confirmed_walks_to_next_level(
        level_payload=payload,
        input_segments=rows,
        input_level="L0",
        output_level="L1",
    )
    return audit, projected


def test_parser_audit_projector_preserves_nine_member_hard_block() -> None:
    rows = _price_sequence_rows(
        [-20.0, 10.0, 0.0, 10.0, 0.0, 10.0, 0.0, 10.0, 0.0, 10.0, 0.0, 20.0]
    )
    audit, projected = _audit_and_project_one_l0_walk(rows)
    unit_audit = audit["unit_audits"][0]
    assert unit_audit["center_source"] == "complete_walk_role_parser_v2"
    assert "center_segment_count_gte_9" in unit_audit["structure_violations"]
    assert "unresolved_upgrade_a_center_gte_9" in unit_audit["issue_types"]
    assert projected == []


def test_parser_audit_projector_preserves_overlapping_centers_hard_block() -> None:
    rows = _price_sequence_rows(
        [90.0, 120.0, 105.0, 110.0, 100.0, 102.0, 85.0, 90.0, 80.0, 95.0]
    )
    audit, projected = _audit_and_project_one_l0_walk(rows)
    unit_audit = audit["unit_audits"][0]
    assert unit_audit["center_source"] == "complete_walk_role_parser_v2"
    assert "center_dd_gg_overlap" in unit_audit["structure_violations"]
    assert "unresolved_upgrade_b_ggdd_overlap" in unit_audit["issue_types"]
    assert projected == []


def test_role_rephase_production_path_keeps_favorable_gold_and_rejects_denied() -> None:
    root = Path(__file__).resolve().parents[2]
    report_path = (
        root
        / "output"
        / "l0_l1_review_current_rules"
        / "xauusd_l0_three_walk_rephase_asof5020_20260831.json"
    )
    report = json.loads(report_path.read_text(encoding="utf-8-sig"))
    neutral_path = root / "rengong" / "xauusd_l0_three_walk_three_seg_neutral_annotations_v1.json"
    neutral = json.loads(neutral_path.read_text(encoding="utf-8-sig"))
    source = _frozen_manifest_segments_by_index(neutral)

    def evaluate(candidate_id: str):
        candidate = next(
            row for row in report["candidates"] if row["candidate_id"] == candidate_id
        )
        current_units = []
        for unit_id, bounds in enumerate(
            [
                candidate["outer_ranges"][0],
                *candidate["current_partition"]["ranges"],
                candidate["outer_ranges"][1],
            ]
        ):
            indices = list(range(bounds[0], bounds[1] + 1))
            unit = _legal_simple_walk_candidate(
                {"center_id": -1, "parent_trend_id": -1},
                indices,
                source,
                0,
                len(indices),
            )
            assert unit is not None, (candidate_id, bounds)
            unit.update(
                {
                    "final_unit_id": int(unit_id),
                    "unit_type": "walk",
                    "is_sure": True,
                }
            )
            current_units.append(unit)
        context_start = int(candidate["outer_ranges"][0][0])
        context_end = int(candidate["outer_ranges"][1][1])
        context_rows = [dict(source[index]) for index in range(context_start, context_end + 1)]
        payload = {
            "base_level": "L0",
            "segments": context_rows,
            "final_units": current_units,
        }
        repaired = final_walk_repair.repair_final_same_level_walks(payload)
        expected_source_ranges = [
            [int(row["start_seg_idx"]), int(row["end_seg_idx"])]
            for row in current_units[1:4]
        ]
        events = [
            row
            for row in repaired.get("repairs") or []
            if str(row.get("repair_type") or "") == "conservative_role_rephase"
            and row.get("source_ranges") == expected_source_ranges
        ]
        return events[0] if events else None

    for candidate_id in ("w947:7-3-3", "w988:7-9-3", "w1136:5-9-3"):
        result = evaluate(candidate_id)
        assert result is not None, candidate_id
        assert float(result["favorable_move_delta"]) > 0.0, candidate_id
    # These were manually denied alternative partitions and remain absent
    # from the production candidate stream.
    for candidate_id in ("w1136:5-3-9", "w1136:5-5-7"):
        assert evaluate(candidate_id) is None, candidate_id


def test_unchanged_parent_minimal_five_child_prefix_full_cold_validation() -> None:
    """Only the two five-minimal-child producers retract their prefix cuts."""
    outcome = json.loads(FULL_HISTORY_COLD_OUTCOME.read_text(encoding="utf-8-sig"))
    source = outcome["report"]["levels"][0]["payload"]["segments"]
    classified = classify_l0_same_level_walks(
        source[:5020],
        symbol="XAUUSD",
        base_level="L0",
    )

    events = [
        row["role_cut_retract_event"]
        for row in classified.get("red_parent_splits") or []
        if row.get("role_cut_retract_event")
        if str(row["role_cut_retract_event"].get("repair_type") or "")
        == "unchanged_parent_minimal_five_child_prefix_retract"
    ]
    assert [row["event_range"] for row in events] == [
        [3966, 3974],
        [4038, 4046],
    ]
    assert [row["replacement_ranges"] for row in events] == [
        [[3966, 3974]],
        [[4038, 4046]],
    ]
    assert [row["preserved_producer_ranges"] for row in events] == [
        [[3975, 3977], [3978, 3980]],
        [[4047, 4049], [4050, 4052]],
    ]
    assert [row["deleted_cut_indices"] for row in events] == [
        [3968, 3971],
        [4040, 4043],
    ]
    assert [row["decision_asof_seg_idx"] for row in events] == [3980, 4052]
    assert all(row["outside_producer_cuts_unchanged"] is True for row in events)
    assert all(row["source_child_segment_counts"] == [3, 3, 3, 3, 3] for row in events)
    assert all(row["source_child_directions"] in (["up", "down", "up", "down", "up"], ["down", "up", "down", "up", "down"]) for row in events)

    event_ranges = [tuple(row["event_range"]) for row in events]
    for denied in (
        (3870, 3882),
        (4294, 4304),
        (4792, 4802),
        (4931, 4941),
        (4962, 4975),
    ):
        assert denied not in event_ranges

    production_text = (
        REPO_ROOT
        / "delivery"
        / "src"
        / "chan_recursive_engine"
        / "pipeline"
        / "l0_movement_classifier.py"
    ).read_text(encoding="utf-8")
    for literal in (
        "3966", "3974", "4038", "4046", "3870", "3882",
        "4294", "4304", "4792", "4802", "4931", "4941", "4962", "4975",
    ):
        assert literal not in production_text


def test_unchanged_parent_minimal_five_child_prefix_is_causal() -> None:
    """Producer completion controls publication and survives incremental replay."""
    outcome = json.loads(FULL_HISTORY_COLD_OUTCOME.read_text(encoding="utf-8-sig"))
    source = outcome["report"]["levels"][0]["payload"]["segments"]

    def run(limit: int, *, previous_state: dict | None = None, force_full: bool = False) -> dict:
        return classify_same_level_authoritative(
            source[:limit],
            symbol="XAUUSD",
            base_level="1M",
            algorithm_revision="unchanged-parent-five-child-prefix-test",
            previous_state=previous_state,
            force_full=force_full,
        )

    def l0_payload(result: dict) -> dict:
        return next(
            level for level in result["report"]["levels"] if level["level"] == "L0"
        )["payload"]

    def events(result: dict) -> list[dict]:
        return [
            row["role_cut_retract_event"]
            for row in l0_payload(result).get("red_parent_splits") or []
            if row.get("role_cut_retract_event")
            if str(row["role_cut_retract_event"].get("repair_type") or "")
            == "unchanged_parent_minimal_five_child_prefix_retract"
        ]

    def result_signature(result: dict) -> tuple[list[tuple], list[tuple], list[tuple]]:
        payload = l0_payload(result)
        l0_units = [
            (
                int(row["start_seg_idx"]),
                int(row["end_seg_idx"]),
                row.get("confirmation_l0_seg_idx"),
                row.get("decision_asof_seg_idx"),
                str(row.get("created_by_repair_event_id") or ""),
            )
            for row in payload.get("final_units") or []
        ]
        direct_l1 = [
            (
                int(row["begin_l0_seg_idx"]),
                int(row["end_l0_seg_idx"]),
                row.get("confirmation_l0_seg_idx"),
                row.get("decision_asof_seg_idx"),
                str(row.get("created_by_repair_event_id") or ""),
            )
            for row in payload.get("confirmed_l1_segments") or []
        ]
        repair_events = [
            (
                tuple(row["event_range"]),
                int(row["decision_asof_seg_idx"]),
                str(row["repair_event_id"]),
            )
            for row in events(result)
        ]
        return l0_units, direct_l1, repair_events

    def assert_confirmation(result: dict, start: int, end: int, asof: int) -> None:
        payload = l0_payload(result)
        unit = next(
            row
            for row in payload.get("final_units") or []
            if [int(row["start_seg_idx"]), int(row["end_seg_idx"])] == [start, end]
        )
        assert unit["confirmation_l0_seg_idx"] == asof
        assert unit["decision_asof_seg_idx"] == asof
        assert unit["created_by_repair_event_id"]
        direct = next(
            row
            for row in payload.get("confirmed_l1_segments") or []
            if [int(row["begin_l0_seg_idx"]), int(row["end_l0_seg_idx"])] == [start, end]
        )
        assert direct["confirmation_l0_seg_idx"] == asof
        assert direct["decision_asof_seg_idx"] == asof
        assert direct["created_by_repair_event_id"] == unit["created_by_repair_event_id"]
        recursive_l1 = project_confirmed_walks_to_next_level(
            level_payload={"final_units": [unit], "final_walks": [unit]},
            input_segments=source[start - 1 : end],
            input_level="L0",
            output_level="L1",
        )
        projected = next(
            row
            for row in recursive_l1
            if [int(value) for value in row.get("source_level_local_indices") or []]
            == list(range(start, end + 1))
        )
        assert projected["confirmation_l0_seg_idx"] == asof
        assert projected["decision_asof_seg_idx"] == asof
        assert projected["created_by_repair_event_id"] == unit["created_by_repair_event_id"]

    before_3980 = run(3979, force_full=True)
    assert not any(row["event_range"] == [3966, 3974] for row in events(before_3980))
    at_3980 = run(3980, previous_state=before_3980["next_state"])
    full_3980 = run(3980, force_full=True)
    assert at_3980["update_mode"] in {"incremental", "fallback_full"}
    assert result_signature(at_3980) == result_signature(full_3980)
    assert any(
        row["event_range"] == [3966, 3974]
        and row["decision_asof_seg_idx"] == 3980
        for row in events(at_3980)
    )
    assert_confirmation(at_3980, 3966, 3974, 3980)

    before_4052 = run(4051, previous_state=at_3980["next_state"])
    assert not any(row["event_range"] == [4038, 4046] for row in events(before_4052))
    at_4052 = run(4052, previous_state=before_4052["next_state"])
    full_4052 = run(4052, force_full=True)
    assert at_4052["update_mode"] in {"incremental", "fallback_full"}
    assert result_signature(at_4052) == result_signature(full_4052)
    assert any(
        row["event_range"] == [4038, 4046]
        and row["decision_asof_seg_idx"] == 4052
        for row in events(at_4052)
    )
    assert_confirmation(at_4052, 3966, 3974, 3980)
    assert_confirmation(at_4052, 4038, 4046, 4052)

