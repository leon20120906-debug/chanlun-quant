"""One solver result must supply publication and its diagnostic views."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import json
from pathlib import Path

import pytest

from chan_recursive_engine.pipeline import same_level_recursive as recursive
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


def test_one_solve_per_level_with_unconfirmed_edges_and_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.delenv("CHAN_INCREMENTAL_SCOPE", raising=False)
    fixture = Path(__file__).parent / "fixtures" / "same_level_l1_minor_endpoint_regression.json"
    rows = json.loads(fixture.read_text(encoding="utf8"))["segments"][:200]
    for index in (0, 1, -2, -1):
        rows[index]["is_sure"] = False
    calls = []
    classify = recursive._classify_recursive_level

    def observed(current, **kwargs):
        calls.append(kwargs["level_name"])
        return classify(current, **kwargs)

    monkeypatch.setattr(recursive, "_classify_recursive_level", observed)
    bundle = build_l0_to_l4_delivery(rows, symbol="SINGLE_CHAIN")
    assert calls and all(value == 1 for value in Counter(calls).values()), calls
    assert calls == [f"L{i}" for i in range(len(calls))]
    assert bundle["manifest"]["analysis_chain"] == "single_authoritative_chain_v1"
    result = validate_l0_to_l4_sidepath_bundle(bundle)
    assert result["passed"], result["errors"]
    assert len(bundle["levels"]["L0"]["segments"]) == len(rows) - 4
    assert len(bundle["watch_segments_by_level"]["L0"]) == len(rows)
    for level, payload in bundle["levels"].items():
        assert all(row.get("is_sure") is not False for row in payload["segments"])
        assert not any(row.get("display_only") for row in payload["segments"])
    before_calls = list(calls)
    write_l0_to_l4_delivery(bundle, output_dir=tmp_path, stub="SINGLE_CHAIN")
    restored = _load_current_sidepath_bundle(output_dir=tmp_path, stub="SINGLE_CHAIN")
    assert calls == before_calls
    result = validate_l0_to_l4_sidepath_bundle(restored)
    assert result["passed"], result["errors"]
    assert restored["mt5_segments_by_level"] == bundle["mt5_segments_by_level"]

    # Rehashing an independently altered view must not turn it into authority.
    damaged = deepcopy(bundle)
    context = damaged["manifest"]["coordinate_context"]
    unit = next(unit for unit in context["formal"]["levels"]["L0"]["final_units"]
                if unit["unit_type"] == "walk")
    unit["final_unit_id"] += 10000
    context["revision"] = _revision({k: v for k, v in context.items() if k != "revision"})
    manifest = damaged["manifest"]
    manifest["revision"] = _manifest_revision({k: v for k, v in manifest.items() if k != "revision"})
    rejected = validate_l0_to_l4_sidepath_bundle(damaged)
    assert not rejected["passed"]
    assert any("single" in error.lower() or "authoritative" in error.lower()
               for error in rejected["errors"]), rejected["errors"]


def test_old_dual_state_cannot_resume_as_a_single_chain(monkeypatch):
    from chan_recursive_engine.pipeline.frozen_pending_incremental import classify_frozen_pending_only

    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    with pytest.raises(RuntimeError, match="single_chain|rebaseline"):
        classify_frozen_pending_only(
            [], previous_state={"schema_version": "same_level_sidepath_state_v4",
                                "formal_state": {}},
            symbol="SINGLE_CHAIN", base_level="1M", algorithm_revision="old",
            common_window_start=None,
        )


def test_explicit_ver8_state_preserves_its_actual_recursive_input(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver8")
    monkeypatch.delenv("CHAN_INCREMENTAL_SCOPE", raising=False)
    fixture = Path(__file__).parent / "fixtures" / "same_level_l1_minor_endpoint_regression.json"
    rows = json.loads(fixture.read_text(encoding="utf8"))["segments"][:200]
    result = recursive.classify_same_level_authoritative(rows, force_full=True)
    state = result["next_state"]
    restored = recursive._report_from_state(state)
    restored_levels = {entry["level"]: entry for entry in restored["levels"]}
    for entry in result["report"]["levels"]:
        saved = state["levels"][entry["level"]]
        assert len(saved["segments"]) == entry["input_segment_count"]
        assert restored_levels[entry["level"]]["output_segment_count"] == entry["output_segment_count"]
