from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path

import pytest

from chan_recursive_engine import production_api as api
from chan_recursive_engine.pipeline import (
    l0_whole_priority,
    same_level_recursive,
    staged_dependencies,
)
from chan_recursive_engine.pipeline.pending_segment_preview import mt5_segment_display_revision_core


def test_mt5_l2_scope_on_the_authoritative_publication_path(tmp_path, monkeypatch):
    for key, value in {
        "CHAN_L0_RULESET": "ver9",
        "CHAN_L0_ENDPOINT_POLICY": "legacy_compatible",
        "CHAN_INCREMENTAL_SCOPE": "pending_only",
        "CHAN_PENDING_WINDOW_L2_COUNT": "2",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("CHAN_EXPECTED_ALGORITHM_REVISION", raising=False)
    environment = dict(os.environ)
    from mt5_sync_support import higher_level

    assert dict(os.environ) == environment
    scoped_revision = api.mt5_sidepath_algorithm_revision()
    assert scoped_revision != api.sidepath_algorithm_revision()

    saved = json.loads(
        (Path(__file__).parent / "fixtures" / "ver9_xauusd_l0.json").read_text(encoding="utf-8")
    )
    rows = [dict(row, idx=index) for index, row in enumerate(saved["segments"][1:1002], 1)]
    initial = rows[:-1]
    stub = "XAUUSD_KL_TYPE_K_1M"
    local, chart = tmp_path / "local", tmp_path / "chart"

    def run(source, **options):
        return higher_level.run_sidepath_high_level(
            source, symbol="XAUUSD", base_level="1M", mode="sidepath", stub=stub,
            symbol_dir=local, mt5_dir=chart, **options,
        )

    def read(root, suffix):
        return json.loads((root / f"{stub}_{suffix}.json").read_text(encoding="utf-8"))

    # Seed the historical five-slot checkpoint through the real old-depth
    # calculation and publisher, not by editing a stored state or receipt.
    with monkeypatch.context() as legacy:
        legacy.setattr(higher_level, "MT5_L2_OUTPUT_SCOPE", None)
        legacy.setattr(higher_level, "mt5_sidepath_algorithm_revision", api.sidepath_algorithm_revision)
        assert run(initial, force_full=True)["status"] == "published"
    old = api.load_current_sidepath_bundle(local / "sidepath_audit", stub)
    assert api.validate_l0_to_l4_sidepath_bundle(old)["passed"]
    assert old["analysis_report"]["requested_max_level"] == 4
    assert [entry["level"] for entry in old["analysis_report"]["levels"]] == ["L0", "L1", "L2", "L3"]
    old_line = read(chart, "L3")
    assert old_line["segments"] or old_line["preview_segments"]
    assert read(chart, "L0_centers")["centers"]
    old_generation = read(chart, "generation")
    assert read(local, "L0_to_L4_publication_receipt")["includes_full"]

    monkeypatch.setenv("CHAN_EXPECTED_ALGORITHM_REVISION", scoped_revision)
    calls = []
    original_classify = l0_whole_priority.classify_l0_whole_priority
    original_prepare = staged_dependencies.StagedDependencies._prepare
    original_project = same_level_recursive._project_confirmed_walks_to_next_level_with_snapshot

    def classify(*args, base_level, **kwargs):
        assert base_level in {"L0", "L1", "L2"}
        calls.append(base_level)
        return original_classify(*args, base_level=base_level, **kwargs)

    def prepare(self, source, level, question):
        assert level in {"L0", "L1", "L2"}
        return original_prepare(self, source, level, question)

    def project(*, input_level, output_level, **kwargs):
        assert output_level != "L4"
        return original_project(input_level=input_level, output_level=output_level, **kwargs)

    monkeypatch.setattr(l0_whole_priority, "classify_l0_whole_priority", classify)
    monkeypatch.setattr(staged_dependencies.StagedDependencies, "_prepare", prepare)
    monkeypatch.setattr(same_level_recursive, "_project_confirmed_walks_to_next_level_with_snapshot", project)

    result = run(initial, force_full=True)
    assert result["status"] == "published"
    assert result["counts"]["L3"] == result["counts"]["L4"] == 0
    scoped = api.load_current_sidepath_bundle(local / "sidepath_audit", stub)
    validation = api.validate_l0_to_l4_sidepath_bundle(scoped)
    assert validation["passed"], validation["errors"]
    manifest = scoped["manifest"]
    assert manifest["baseline_initialization"] == "rule_change_full_history_rebaseline"
    assert manifest["algorithm_revision"] == scoped_revision
    assert manifest["output_scope"] == scoped["analysis_report"]["output_scope"] == api.MT5_L2_OUTPUT_SCOPE
    assert [entry["level"] for entry in scoped["analysis_report"]["levels"]] == ["L0", "L1", "L2"]
    assert set(calls) == {"L0", "L1", "L2"}
    assert set(manifest["diagnostics"]["tail_scope_binding"]["level_status"]) == set(calls)
    assert result["incremental_diagnostics"]["rule_change_rebaseline"] == {
        "enabled": True, "old_partition_reused": False, "all_current_source": True,
    }
    assert scoped["levels"]["L3"]["segments"]
    for lane in ("formal", "watch"):
        coordinate = manifest["coordinate_context"][lane]["levels"]
        assert coordinate["L3"]["execution_status"] == "terminal_output"
        assert coordinate["L3"]["final_units"] == []
        assert coordinate["L4"]["execution_status"] == "not_executed_no_input"
        assert coordinate["L4"]["segment_count"] == 0

    paths = api.expected_mt5_output_files(stub=stub)
    assert len(paths) == 12
    errors, check = api.validate_mt5_output_contract(chart, [stub])
    assert not errors and check["complete_count"] == 1
    generation = read(chart, "generation")
    assert generation["revision"] != old_generation["revision"]
    assert read(chart, "L3")["revision"] != old_line["revision"]
    display = read(chart, "mt5_display")
    for level in ("L0", "L1", "L2", "L3", "L4"):
        line = read(chart, level)
        boxes = read(chart, f"{level}_centers")
        assert generation["segment_level_revisions"][level] == line["revision"]
        assert generation["center_level_revisions"][level] == boxes["revision"]
        if level in {"L3", "L4"}:
            assert line["segments"] == line["preview_segments"] == []
            assert display["segments"][level] == display["preview_segments"][level] == []
        if level not in {"L1", "L2"}:
            assert boxes["centers"] == boxes["preview_centers"] == []
            assert all(display[field][level] == [] for field in ("centers", "preview_centers", "watch_centers"))
        else:
            assert boxes["centers"] == scoped["mt5_centers_by_level"][level]["centers"]
            assert boxes["preview_centers"] == scoped["mt5_centers_by_level"][level]["preview_centers"]
    assert read(chart, "L2_centers")["centers"]

    # A freshly rehashed forbidden line must fail visibility, not just hashing.
    tampered = deepcopy(scoped)
    forbidden = tampered["mt5_segments_by_level"]["L3"]
    forbidden["segments"] = [tampered["mt5_segments_by_level"]["L2"]["segments"][0]]
    forbidden["segment_count"] = 1
    forbidden["revision"] = api.canonical_revision(mt5_segment_display_revision_core(forbidden))
    assert "L3 MT5: row count disagrees with formal segments" in api.validate_l0_to_l4_sidepath_bundle(tampered)["errors"]

    calls.clear()
    appended = [*initial, dict(rows[-1], is_sure=False)]
    updated = run(appended)
    assert updated["status"] == "published"
    assert updated["update_mode"] == "pending_only"
    assert "L0" in calls
    state = read(local, "L0_to_L4_sidepath_state")
    assert state["output_scope"] == api.MT5_L2_OUTPUT_SCOPE
    assert tuple(sorted(state["levels"])) == ("L0", "L1", "L2")
    calls.clear()
    stable = run(appended)
    assert stable["status"] in {"cache_hit", "published"}
    assert not calls
