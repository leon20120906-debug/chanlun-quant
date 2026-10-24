from __future__ import annotations

import json
from pathlib import Path

from chan_recursive_engine.pipeline.same_level_delivery import build_authoritative_l0_to_l4_outcome
from chan_recursive_engine.pipeline.official_same_level_delivery import prepare_official_same_level_bundle
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import validate_l0_to_l4_sidepath_bundle


def test_confirmed_shape_with_unconfirmed_physical_tail_keeps_one_pending_suffix():
    fixture = Path(__file__).parent / "fixtures" / "v30_xau_confirmed_shape_unconfirmed_tail.json"
    rows = json.loads(fixture.read_text(encoding="utf-8"))["segments"]
    outcome = build_authoritative_l0_to_l4_outcome(rows, symbol="XAU_REAL_TAIL", force_full=True)
    units = outcome["report"]["levels"][0]["payload"]["final_units"]
    assert [(unit["start_seg_idx"], unit["end_seg_idx"], unit["unit_type"]) for unit in units] == [
        (1, 5, "walk"), (6, 12, "boundary_pending"),
    ]
    pending = units[-1]
    assert pending["forming_kind"] == "raw_pending"
    assert pending["is_sure"] is False
    assert pending["full_source_range_retained"] is True
    bundle = prepare_official_same_level_bundle(outcome["bundle"])
    assert validate_l0_to_l4_sidepath_bundle(bundle)["passed"] is True
    assert all(row.get("is_sure") is not False for row in bundle["levels"]["L1"]["segments"])
    assert not any(11 in row["source_root_l0_segment_indices"] or 12 in row["source_root_l0_segment_indices"]
                   for row in bundle["levels"]["L1"]["segments"])


def test_unconfirmed_reverse_source_cannot_complete_the_prefix():
    fixture = Path(__file__).parent / "fixtures" / "v30_xau_confirmed_shape_unconfirmed_tail.json"
    rows = json.loads(fixture.read_text(encoding="utf-8"))["segments"]
    for row in rows[5:]:
        row["is_sure"] = False
    outcome = build_authoritative_l0_to_l4_outcome(rows, symbol="XAU_UNCONFIRMED_REVERSE", force_full=True)
    units = outcome["report"]["levels"][0]["payload"]["final_units"]
    assert not any(unit["unit_type"] == "walk" for unit in units)
    assert [(unit["start_seg_idx"], unit["end_seg_idx"]) for unit in units] == [(1, 12)]
    bundle = prepare_official_same_level_bundle(outcome["bundle"])
    assert bundle["levels"]["L1"]["segments"] == []
    assert validate_l0_to_l4_sidepath_bundle(bundle)["passed"] is True
