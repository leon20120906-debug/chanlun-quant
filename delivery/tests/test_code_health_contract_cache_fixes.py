from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from chan_recursive_engine.pipeline.same_level_delivery import (
    _revision,
    build_l0_to_l4_delivery,
    write_l0_to_l4_delivery,
)
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (
    validate_l0_to_l4_sidepath_bundle,
)
from chan_recursive_engine.pipeline.same_level_sidepath_job import (
    _cached_incremental_outputs_are_valid,
    _load_current_sidepath_bundle,
)
from chan_recursive_engine.production_api import (
    expected_mt5_output_files,
    validate_mt5_output_contract,
)
from chan_recursive_engine.signals.nested_live import _pending_observation


REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE = (
    REPO_ROOT
    / "delivery"
    / "tests"
    / "fixtures"
    / "same_level_l1_minor_endpoint_regression.json"
)


@pytest.fixture(scope="module")
def pending_bundle() -> dict:
    rows = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:500]
    rows = [dict(row) for row in rows]
    for row in rows[-40:]:
        row["is_sure"] = False
    bundle = build_l0_to_l4_delivery(rows, symbol="XAUUSD", base_level="1M")
    assert validate_l0_to_l4_sidepath_bundle(bundle)["passed"] is True
    return bundle


@pytest.mark.parametrize(
    "bundle, expected_error",
    [
        ({"levels": [1]}, "levels must be an object"),
        (
            {"manifest": {"coordinate_context": [1]}},
            "manifest.coordinate_context must be an object",
        ),
        (
            {"watch_segments_by_level": {"L0": [1]}},
            "watch_segments_by_level.L0 entries must be objects",
        ),
    ],
)
def test_malformed_contract_containers_return_structured_rejection(
    bundle: dict, expected_error: str
) -> None:
    result = validate_l0_to_l4_sidepath_bundle(bundle)
    assert result["passed"] is False
    assert result["error_count"] >= 1
    assert expected_error in result["errors"]


def test_mt5_statuses_identify_missing_and_invalid_files(
    pending_bundle: dict, tmp_path: Path
) -> None:
    stub = "XAUUSD_1M"
    missing_errors, missing_summary = validate_mt5_output_contract(
        tmp_path, [stub], profile="sidepath"
    )
    assert missing_errors
    missing_statuses = missing_summary["stubs"][stub]["statuses"]
    for template in expected_mt5_output_files("sidepath", stub="{stub}"):
        assert missing_statuses[template.format(stub=stub)] == "missing"
    assert missing_statuses["contract"] == "invalid"

    write_l0_to_l4_delivery(
        pending_bundle, output_dir=tmp_path, stub=stub, write_full=False
    )
    bad_name = f"{stub}_L0.json"
    (tmp_path / bad_name).write_text("{}", encoding="utf-8")
    errors, summary = validate_mt5_output_contract(
        tmp_path, [stub], profile="sidepath"
    )
    assert errors
    statuses = summary["stubs"][stub]["statuses"]
    assert statuses[bad_name] == "invalid"
    assert statuses[f"{stub}_L1.json"] == "ok"
    assert statuses[f"{stub}_generation.json"] == "invalid"
    assert statuses["contract"] == "invalid"


def test_current_cache_restores_pending_evidence_and_rejects_mixed_numbering(
    pending_bundle: dict, tmp_path: Path
) -> None:
    stub = "XAUUSD_1M"
    write_l0_to_l4_delivery(
        pending_bundle, output_dir=tmp_path, stub=stub, write_full=False
    )
    loaded = _load_current_sidepath_bundle(tmp_path, stub)
    assert loaded["analysis_report"]["schema_version"] == (
        "same_level_current_pending_analysis_v1"
    )
    for level in ("L0", "L1", "L2", "L3"):
        assert _pending_observation(loaded, level) == _pending_observation(
            pending_bundle, level
        )
    assert validate_l0_to_l4_sidepath_bundle(loaded)["passed"] is True
    assert _cached_incremental_outputs_are_valid(tmp_path, stub) is True

    level_path = tmp_path / f"{stub}_L0_sidepath.json"
    level_payload = json.loads(level_path.read_text(encoding="utf-8"))
    evidence = level_payload["pending_analysis_evidence"]
    assert evidence["final_boundary_pending_units"]
    evidence["final_boundary_pending_units"][-1]["segment_indices"] = [1]
    evidence["revision"] = _revision(
        {key: value for key, value in evidence.items() if key != "revision"}
    )
    level_path.write_text(json.dumps(level_payload), encoding="utf-8")
    assert _cached_incremental_outputs_are_valid(tmp_path, stub) is False
    with pytest.raises(ValueError, match="current source boundary"):
        _load_current_sidepath_bundle(tmp_path, stub)
