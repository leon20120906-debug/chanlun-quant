from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from chan_recursive_engine.pipeline.same_level_delivery import (
    _manifest_revision,
    _revision,
    build_l0_to_l4_delivery,
    write_l0_to_l4_delivery,
)
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (
    validate_l0_to_l4_sidepath_bundle,
)
from chan_recursive_engine.pipeline.same_level_sidepath_job import (
    _load_current_sidepath_bundle,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE = (
    REPO_ROOT
    / "delivery"
    / "tests"
    / "fixtures"
    / "same_level_l1_minor_endpoint_regression.json"
)


@pytest.fixture(scope="module")
def coordinate_bundle() -> dict:
    rows = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:500]
    rows = [dict(row) for row in rows]
    for row in rows[-40:]:
        row["is_sure"] = False
    bundle = build_l0_to_l4_delivery(rows, symbol="XAUUSD", base_level="1M")
    assert validate_l0_to_l4_sidepath_bundle(bundle)["passed"] is True
    return bundle


def test_coordinate_context_is_lane_bound_and_independent_of_analysis_report(
    coordinate_bundle: dict,
) -> None:
    bundle = copy.deepcopy(coordinate_bundle)
    bundle["analysis_report"] = {"levels": []}
    context = bundle["manifest"]["coordinate_context"]
    assert context["schema_version"] == "same_level_coordinate_context_v1"
    assert context["formal"]["levels"]["L0"]["segment_count"] == len(
        bundle["levels"]["L0"]["segments"]
    )
    assert context["watch"]["levels"]["L0"]["segment_count"] == len(
        bundle["watch_segments_by_level"]["L0"]
    )
    assert validate_l0_to_l4_sidepath_bundle(bundle)["passed"] is True

    missing = copy.deepcopy(bundle)
    missing["manifest"].pop("coordinate_context")
    validation = validate_l0_to_l4_sidepath_bundle(missing)
    assert validation["passed"] is False
    assert any("coordinate_context" in error for error in validation["errors"])

    empty_evidence = copy.deepcopy(bundle)
    manifest = empty_evidence["manifest"]
    context = manifest["coordinate_context"]
    formal_l0 = context["formal"]["levels"]["L0"]
    formal_rows = empty_evidence["levels"]["L0"]["segments"]
    formal_l0["final_units"] = []
    formal_l0["classified_segment_indices"] = []
    formal_l0["classified_segment_revision"] = _revision([])
    formal_l0["classified_source_identity_revision"] = _revision([])
    formal_l0["unclassified_segment_indices"] = [row["idx"] for row in formal_rows]
    formal_l0["unclassified_segment_revision"] = formal_l0["segment_revision"]
    formal_l0["unclassified_source_identity_revision"] = formal_l0[
        "source_identity_revision"
    ]
    context["revision"] = _revision(
        {key: value for key, value in context.items() if key != "revision"}
    )
    manifest["revision"] = _manifest_revision(
        {key: value for key, value in manifest.items() if key != "revision"}
    )
    validation = validate_l0_to_l4_sidepath_bundle(empty_evidence)
    assert validation["passed"] is False
    assert any(
        "nonempty executed scope lacks final_units" in error
        for error in validation["errors"]
    )

    wrong_pending = copy.deepcopy(bundle)
    pending_centers = [
        center
        for centers in wrong_pending["watch_centers_by_level"].values()
        for center in centers
        if center.get("scope_rule")
        == "rescan_from_scratch_inside_one_official_boundary_pending_parent"
    ]
    assert pending_centers
    pending_centers[0]["parent_pending_side"] = "prefix"
    validation = validate_l0_to_l4_sidepath_bundle(wrong_pending)
    assert validation["passed"] is False
    assert any(
        "parent_pending_side disagrees with actual parent scope" in error
        for error in validation["errors"]
    )


def test_mt5_segment_cannot_self_rehash_wrong_formal_geometry(
    coordinate_bundle: dict,
) -> None:
    bundle = copy.deepcopy(coordinate_bundle)
    mt5_l0 = bundle["mt5_segments_by_level"]["L0"]
    mt5_l0["segments"][0]["p1"] += 1.0
    mt5_l0["revision"] = _revision(mt5_l0["segments"])
    generation = bundle["mt5_generation"]
    generation["segment_level_revisions"]["L0"] = mt5_l0["revision"]
    generation["revision"] = _revision(
        {key: value for key, value in generation.items() if key != "revision"}
    )
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    assert validation["passed"] is False
    assert any(
        "L0 MT5 segment 0: p1 disagrees with formal segment source" in error
        for error in validation["errors"]
    )


def test_current_cache_round_trip_restores_exact_watch_lanes(
    coordinate_bundle: dict, tmp_path: Path
) -> None:
    write_l0_to_l4_delivery(
        coordinate_bundle,
        output_dir=tmp_path,
        stub="XAUUSD_1M",
        write_full=False,
    )
    loaded = _load_current_sidepath_bundle(tmp_path, "XAUUSD_1M")
    assert loaded["watch_segments_by_level"] == coordinate_bundle["watch_segments_by_level"]
    assert loaded["watch_centers_by_level"] == coordinate_bundle["watch_centers_by_level"]
    assert validate_l0_to_l4_sidepath_bundle(loaded)["passed"] is True


def test_stopped_diagnostic_recursion_does_not_borrow_formal_coordinates(monkeypatch) -> None:
    from chan_recursive_engine.pipeline import same_level_delivery as delivery

    rows = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:200]
    rows = [dict(row) for row in rows]
    rows[-1]["is_sure"] = False
    formal_report = delivery.classify_l0_to_l4(rows[:-1], symbol="STOPPED_WATCH")
    diagnostic_report = copy.deepcopy(formal_report)
    diagnostic_report["levels"] = diagnostic_report["levels"][:1]
    first = diagnostic_report["levels"][0]
    first["next_segments"] = []
    blocked = next(unit for unit in first["payload"]["final_units"] if unit["unit_type"] == "walk")
    blocked.update(is_sure=False, recursive_projection_blocked=True)
    monkeypatch.setattr(delivery, "classify_l0_to_l4", lambda *args, **kwargs: formal_report)
    bundle = build_l0_to_l4_delivery(rows, symbol="STOPPED_WATCH", report=diagnostic_report)
    assert bundle["levels"]["L2"]["segments"]
    for level in ("L1", "L2", "L3", "L4"):
        context = bundle["manifest"]["coordinate_context"]["watch"]["levels"][level]
        assert bundle["watch_segments_by_level"][level] == []
        assert context["final_units"] == []
        assert context["classified_segment_indices"] == []
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    assert validation["passed"] is False
    assert any("watch L0" in error and "walk cannot be explicitly unconfirmed" in error for error in validation["errors"])
