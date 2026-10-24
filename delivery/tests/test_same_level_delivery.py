from __future__ import annotations

import json
from pathlib import Path

import chan_recursive_engine.pipeline.same_level_delivery as same_level_delivery_module
from chan_recursive_engine.pipeline.same_level_delivery import (
    build_l0_to_l4_delivery,
    sidepath_algorithm_revision,
    write_l0_to_l4_delivery,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_four_center_dedup_containment_midpoint_trends_500.json"


def test_sidepath_algorithm_revision_tracks_formal_confirmation_source(monkeypatch) -> None:
    """A controlled formal-confirmation source change invalidates the revision."""
    baseline = sidepath_algorithm_revision()
    original_read_bytes = Path.read_bytes
    formal_path = (
        Path(same_level_delivery_module.__file__).resolve().parent
        / "formal_walk_confirmation.py"
    )

    def read_bytes_with_formal_change(path: Path) -> bytes:
        content = original_read_bytes(path)
        if path.resolve() == formal_path:
            return content + b"\n# controlled hash-input mutation\n"
        return content

    monkeypatch.setattr(Path, "read_bytes", read_bytes_with_formal_change)
    changed = sidepath_algorithm_revision()

    assert changed != baseline


def test_sidepath_delivery_contract_is_complete_versioned_and_atomic(tmp_path: Path) -> None:
    segments = json.loads(SOURCE.read_text(encoding="utf-8"))["segments"]
    bundle = build_l0_to_l4_delivery(segments, symbol="XAUUSD", base_level="1M")

    assert bundle["schema_version"] == "same_level_l0_to_l4_sidepath_bundle_v1"
    assert bundle["manifest"]["algorithm_revision"].startswith("sha256:")
    assert set(bundle["levels"]) == {"L0", "L1", "L2", "L3", "L4"}
    # Explicitly unconfirmed terminal atoms remain in the diagnostic watch
    # lane, never as formal recursive/publication input.
    assert [bundle["levels"][level]["segment_count"] for level in ("L0", "L1", "L2", "L3", "L4")] == [500, 97, 16, 0, 0]
    assert [len(bundle["watch_segments_by_level"].get(level, [])) for level in ("L0", "L1", "L2", "L3", "L4")] == [500, 98, 17, 1, 0]
    assert all(value["revision"].startswith("sha256:") for value in bundle["levels"].values())
    assert all(float(row["timings_ms"]["total"]) >= 0 for row in bundle["manifest"]["level_runs"])
    assert any(row["source_is_ggdd_single_segment_turn"] for row in bundle["provenance"] if row["level"] == "L1")

    paths = write_l0_to_l4_delivery(bundle, output_dir=tmp_path, stub="XAUUSD_1M")
    assert {"L0", "L1", "L2", "L3", "L4", "manifest", "provenance", "anomalies", "full"}.issubset(paths)
    assert all(f"L{level}_centers" in paths for level in range(5))
    assert all(f"L{level}_mt5" in paths and f"L{level}_centers_mt5" in paths for level in range(5))
    assert "mt5_display" in paths
    assert all(Path(path).is_file() for path in paths.values())
    assert not list(tmp_path.glob("*.tmp"))
    manifest = json.loads(Path(paths["manifest"]).read_text(encoding="utf-8"))
    assert manifest["status"] in {"ok", "degraded"}
    assert manifest["quality_gate"]["structural_validation_passed"] is True
    assert manifest["quality_gate"]["business_baseline"] == "sidepath_accepted_rules"
    assert isinstance(manifest["quality_gate"]["sidepath_production_ready"], bool)
    assert manifest["quality_gate"]["main_flow_result_comparison_used_as_gate"] is False
    assert manifest["supported_levels"] == ["L0", "L1", "L2", "L3", "L4"]
    l1_mt5 = json.loads(Path(paths["L1_mt5"]).read_text(encoding="utf-8"))
    assert all(row.get("is_sure") is not False for row in l1_mt5["segments"])
    assert set(l1_mt5["segments"][0]) == {"name", "t1", "p1", "t2", "p2", "color", "is_sure"}
    combined_mt5 = json.loads(Path(paths["mt5_display"]).read_text(encoding="utf-8"))
    assert combined_mt5["schema_version"] == "mt5_sidepath_display_v1"
    assert combined_mt5["limits"]["L0"] == 500
