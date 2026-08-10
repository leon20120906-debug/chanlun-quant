from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def test_output_profiles_are_single_source_of_truth() -> None:
    from chan_recursive_engine.production_api import expected_mt5_output_files

    sidepath = expected_mt5_output_files("sidepath", stub="X")
    assert len(sidepath) == 12
    assert sidepath[:4] == ("X_L0.json", "X_L0_centers.json", "X_L1.json", "X_L1_centers.json")
    assert sidepath[-2:] == ("X_mt5_display.json", "X_generation.json")
    assert len(expected_mt5_output_files("legacy", stub="X")) == 5
    assert len(expected_mt5_output_files("shadow", stub="X")) == 5


def test_public_facade_keeps_legacy_level_api_and_exposes_l4() -> None:
    from chan_recursive_engine import build_official_l0_to_l4_from_segments
    from chan_recursive_engine.api import compute_final_level_from_klines

    # The legacy function remains explicitly L1/L2; the new authoritative
    # entry is separately named and can be imported without pipeline knowledge.
    assert callable(compute_final_level_from_klines)
    assert callable(build_official_l0_to_l4_from_segments)


def test_validated_contract_proof_detects_nested_publication_mutations() -> None:
    from chan_recursive_engine.pipeline.same_level_delivery import build_l0_to_l4_delivery
    from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (
        ValidatedSidepathContractProof,
        validate_l0_to_l4_sidepath_bundle,
    )

    source = Path(__file__).resolve().parents[2] / "artifacts" / "l0_trend_visualization" / "l0_four_center_dedup_containment_midpoint_trends_500.json"
    segments = json.loads(source.read_text(encoding="utf-8"))["segments"][:40]
    for mutate in (
        lambda bundle: bundle["levels"]["L0"]["segments"][0].update({"p1": 999.0}),
        lambda bundle: bundle["mt5_segments_by_level"]["L0"]["segments"][0].update({"p1": 999.0}),
        lambda bundle: bundle["mt5_combined_display"]["segments"]["L0"][0].update({"p1": 999.0}),
        lambda bundle: bundle["provenance"].append({"mutation": True}),
        lambda bundle: bundle["anomalies"].append({"mutation": True}),
        lambda bundle: bundle["watch_segments_by_level"]["L1"][0].update({"p1": 999.0}),
        lambda bundle: bundle["analysis_report"]["levels"][0]["payload"].update({"mutation": True}),
    ):
        bundle = build_l0_to_l4_delivery(segments, symbol="XAUUSD", base_level="1M")
        validation = validate_l0_to_l4_sidepath_bundle(bundle)
        assert validation["passed"] is True, validation["errors"]
        proof = ValidatedSidepathContractProof.from_validation(bundle, validation)
        assert proof.matches(bundle)
        mutate(bundle)
        assert proof.matches(bundle) is False
