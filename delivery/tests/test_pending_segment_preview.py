from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from chan_recursive_engine.pipeline.pending_segment_preview import pending_segment_preview
from chan_recursive_engine.pipeline.same_level_delivery import (
    _display_revision, _revision, build_l0_to_l4_delivery, write_l0_to_l4_delivery,
)
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (
    _expected_pending_preview, validate_l0_to_l4_sidepath_bundle,
)
from chan_recursive_engine.pipeline.same_level_sidepath_job import _load_current_sidepath_bundle


@pytest.mark.parametrize("direction,prices,expected", [
    ("up", [10, 15, 12, 18, 14], 18),
    ("down", [20, 15, 18, 12, 16], 12),
])
def test_preview_uses_live_root_extreme_after_official_pending_start(direction, prices, expected):
    times = [f"2026-10-04 00:0{i}:00" for i in range(5)]
    roots = [{"idx": i + 1, "t1": times[i], "p1": prices[i],
              "t2": times[i + 1], "p2": prices[i + 1],
              "source_root_l0_segment_indices": [101 + i]} for i in range(4)]
    source = [{"idx": 7, "t1": times[0], "p1": prices[0],
               "t2": times[2], "p2": prices[2], "source_root_l0_segment_indices": [101, 102]}]
    unit = {"unit_type": "boundary_pending", "boundary_pending_side": "suffix",
            "segment_indices": [7], "direction": direction, "final_unit_id": 9}
    context = {"formal": {"levels": {"L2": {"final_units": [unit]}}}}
    preview = pending_segment_preview(
        source_level="L2", parent_level="L3", formal_rows=source, watch_rows=[],
        parent_rows=[{"p1": prices[0] + (1 if direction == "up" else -1),
                      "t2": times[0], "p2": prices[0]}], root_rows=roots,
        coordinate_context=context, color="orange",
    )
    assert len(preview) == 2
    assert preview[0]["p2"] == expected
    assert preview[0]["t2"] == times[3].replace("-", ".")
    assert preview[0]["is_sure"] is False and preview[0]["display_only"] is True
    assert preview[1]["t1"] == preview[0]["t2"]
    assert preview[1]["p1"] == expected
    assert preview[1]["p2"] == prices[-1]
    assert preview[1]["direction"] == ("down" if direction == "up" else "up")
    assert preview[1]["is_sure"] is False and preview[1]["display_only"] is True
    # Completion removes the display line instead of carrying stale pending geometry.
    unit["unit_type"] = "walk"
    assert pending_segment_preview(
        source_level="L2", parent_level="L3", formal_rows=source, watch_rows=[],
        parent_rows=[], root_rows=roots, coordinate_context=context, color="orange",
    ) == []


def test_delivery_preview_contract_cache_and_extreme_forgery(tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "same_level_l1_minor_endpoint_regression.json"
    rows = json.loads(fixture.read_text(encoding="utf-8"))["segments"][:500]
    bundle = build_l0_to_l4_delivery(rows, symbol="XAUUSD", base_level="1M")
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    assert validation["passed"], validation["errors"]
    previews = bundle["mt5_combined_display"]["preview_segments"]
    assert any(previews.values())
    assert set(previews) == {"L0", "L1", "L2", "L3", "L4"}
    for level, payload in bundle["mt5_segments_by_level"].items():
        assert payload["segment_count"] == len(bundle["levels"][level]["segments"])
        assert len(payload["preview_segments"]) <= 2
        assert all(row["is_sure"] for row in payload["segments"])
        assert not any(row.get("display_only") for row in bundle["levels"][level]["segments"])
    write_l0_to_l4_delivery(bundle, output_dir=tmp_path, stub="XAUUSD_1M")
    restored = _load_current_sidepath_bundle(output_dir=tmp_path, stub="XAUUSD_1M")
    assert restored["mt5_segments_by_level"] == bundle["mt5_segments_by_level"]
    assert validate_l0_to_l4_sidepath_bundle(restored)["passed"]
    # Hashes are recomputed: the independent source/extreme check must still reject it.
    damaged = copy.deepcopy(bundle)
    level = next(level for level, value in previews.items() if len(value) == 2)
    payload = damaged["mt5_segments_by_level"][level]
    payload["preview_segments"][1]["p2"] += 1
    payload["revision"] = _revision({"segments": payload["segments"], "preview_segments": payload["preview_segments"]})
    combined = damaged["mt5_combined_display"]
    combined["preview_segments"][level] = copy.deepcopy(payload["preview_segments"])
    combined["revision"] = _display_revision({k: v for k, v in combined.items() if k != "revision"})
    generation = damaged["mt5_generation"]
    generation["segment_level_revisions"][level] = payload["revision"]
    generation["combined_display_revision"] = combined["revision"]
    generation["revision"] = _revision({k: v for k, v in generation.items() if k != "revision"})
    rejected = validate_l0_to_l4_sidepath_bundle(damaged)
    assert not rejected["passed"]
    assert any("preview disagrees with pending source" in error for error in rejected["errors"])


def test_countermove_uses_only_points_after_current_extreme_and_resets_on_new_high():
    def preview_for(prices):
        times = [f"2026-10-04 00:{i:02d}:00" for i in range(len(prices))]
        roots = [{"idx": i + 1, "t1": times[i], "p1": prices[i],
                  "t2": times[i + 1], "p2": prices[i + 1],
                  "source_root_l0_segment_indices": [101 + i]}
                 for i in range(len(prices) - 1)]
        source = [{"idx": 7, "t1": times[0], "p1": prices[0],
                   "t2": times[1], "p2": prices[1], "source_root_l0_segment_indices": [101]}]
        context = {"formal": {"levels": {"L2": {"final_units": [{
            "unit_type": "boundary_pending", "boundary_pending_side": "suffix",
            "segment_indices": [7], "direction": "up", "final_unit_id": 9,
        }]}}}}
        return pending_segment_preview(
            source_level="L2", parent_level="L3", formal_rows=source, watch_rows=[],
            parent_rows=[{"p1": prices[0] + 1, "t2": times[0], "p2": prices[0]}], root_rows=roots,
            coordinate_context=context, color="orange",
        )

    prices = [10, 16, 3, 20, 14, 15, 14, 19]
    preview = preview_for(prices)
    assert preview[1]["p2"] == 14  # Earlier low 3 predates the primary peak.
    assert preview[1]["t2"] == "2026.10.04 00:04:00"  # First equal low is retained.
    assert len(preview_for([*prices, 24])) == 1
    shifted = preview_for([*prices, 24, 22])
    assert shifted[0]["p2"] == shifted[1]["p1"] == 24
    assert shifted[1]["p2"] == 22  # The old counter-low cannot survive a new peak.


@pytest.mark.parametrize("mirror", [1, -1])
def test_raw_pending_net_direction_cannot_reverse_its_first_leg(mirror):
    # Ethereum L3: the raw tail starts down but ends above its start.
    prices = [2545.38, 2439.55, 2615.68, 2378.67, 2805.72, 2626.36, 2746.91, 2671.14]
    prices = [mirror * price for price in prices]
    times = [f"2026-10-04 00:{i:02d}:00" for i in range(len(prices))]
    roots = [{"idx": i + 1, "t1": times[i], "p1": prices[i],
              "t2": times[i + 1], "p2": prices[i + 1],
              "source_root_l0_segment_indices": [101 + i]}
             for i in range(len(prices) - 1)]
    source = [{**roots[0], "idx": 7}]
    parent = [{"p1": prices[0] - mirror * 100, "t2": times[0], "p2": prices[0]}]
    context = {"formal": {"levels": {"L2": {"final_units": [{
        "unit_type": "boundary_pending", "boundary_pending_side": "suffix",
        "segment_indices": [7], "direction": "up" if mirror == 1 else "down",
        "final_unit_id": 19,
    }]}}}}
    args = dict(source_level="L2", parent_level="L3", formal_rows=source,
                watch_rows=[], parent_rows=parent, root_rows=roots,
                coordinate_context=context, color="orange")
    preview = pending_segment_preview(**args)
    assert len(preview) == 2
    assert preview[0]["direction"] == ("down" if mirror == 1 else "up")
    assert preview[0]["p2"] == prices[3]
    assert preview[1]["p2"] == prices[4]
    chain = [*parent, *preview]
    assert all((a["p2"] - a["p1"]) * (b["p2"] - b["p1"]) < 0
               for a, b in zip(chain, chain[1:]))
    segments = {"L2": source, "L3": parent}
    watch = {"L0": roots, "L2": []}
    assert _expected_pending_preview("L3", segments, watch, context) == preview
    # A malformed same-direction boundary cannot create a display line.
    parent[0]["p1"] = prices[0] + mirror * 100
    assert pending_segment_preview(**args) == []
    assert _expected_pending_preview("L3", segments, watch, context) == []
