from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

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
    for retired in ("legacy", "shadow"):
        with pytest.raises(ValueError, match="authoritative sidepath"):
            expected_mt5_output_files(retired, stub="X")


def test_public_facade_exposes_only_authoritative_high_level_api() -> None:
    from chan_recursive_engine import build_official_l0_to_l4_from_segments
    from chan_recursive_engine import api, production_api

    assert callable(build_official_l0_to_l4_from_segments)
    assert callable(api.compute_level0_from_klines)
    assert not hasattr(api, "compute_final_level_from_klines")
    assert not hasattr(production_api, "run_legacy_l1_l2_flow")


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



def _test_revision(label: str) -> str:
    return "sha256:" + hashlib.sha256(label.encode("utf-8")).hexdigest()


def _write_minimal_sidepath_mt5_files(root: Path) -> None:
    levels = ("L0", "L1", "L2", "L3", "L4")
    segment_revisions = {level: _test_revision(f"segment-{level}") for level in levels}
    center_revisions = {level: _test_revision(f"center-{level}") for level in levels}
    segment_rows = {
        level: [
            {
                "t1": "2025.01.01 00:00:00",
                "p1": 1.0,
                "t2": "2025.01.01 00:01:00",
                "p2": 1.1,
                "is_sure": True,
            }
        ]
        for level in levels
    }
    center_rows = {
        level: [
            {
                "level": level,
                "start_time": "2025.01.01 00:00:00",
                "end_time": "2025.01.01 00:01:00",
                "zd": 1.0,
                "zg": 1.1,
                "is_sure": True,
                "is_live_tail": False,
                "segment_count": 1,
            }
        ]
        for level in levels
    }
    for level in levels:
        (root / f"X_{level}.json").write_text(
            json.dumps(
                {
                    "revision": segment_revisions[level],
                    "combined_date": "2025-01-01T00:01:00",
                    "segment_count": 1,
                    "segments": segment_rows[level],
                }
            ),
            encoding="utf-8",
        )
        (root / f"X_{level}_centers.json").write_text(
            json.dumps(
                {
                    "schema_version": "mt5_centers_v1",
                    "revision": center_revisions[level],
                    "generated_at": "2025.01.01 00:01:00",
                    "symbol": "X",
                    "base_level": "1M",
                    "level": level,
                    "center_count": 1,
                    "centers": center_rows[level],
                }
            ),
            encoding="utf-8",
        )
    display = {
        "schema_version": "mt5_sidepath_display_v1",
        "generated_at": "2025.01.01 00:01:00",
        "symbol": "X",
        "base_level": "1M",
        "segments": segment_rows,
        "centers": center_rows,
        "watch_centers": {level: [] for level in levels},
    }
    display["revision"] = _test_revision("display")
    (root / "X_mt5_display.json").write_text(json.dumps(display), encoding="utf-8")
    generation = {
        "schema_version": "sidepath_mt5_generation_v1",
        "symbol": "X",
        "base_level": "1M",
        "manifest_revision": _test_revision("manifest"),
        "segment_level_revisions": segment_revisions,
        "center_level_revisions": center_revisions,
        "combined_display_revision": display["revision"],
    }
    generation["revision"] = _test_revision("generation")
    (root / "X_generation.json").write_text(json.dumps(generation), encoding="utf-8")


def test_sidepath_validator_rejects_malformed_twelve_file_payloads(tmp_path: Path) -> None:
    from chan_recursive_engine.production_api import validate_mt5_output_contract

    _write_minimal_sidepath_mt5_files(tmp_path)
    errors, _summary = validate_mt5_output_contract(tmp_path, ["X"], profile="sidepath")
    assert errors == []

    mutations = (
        lambda: (tmp_path / "X_L0.json").write_text(
            json.dumps(
                {
                    "revision": _test_revision("segment-L0"),
                    "combined_date": "2025-01-01T00:01:00",
                    "segment_count": 1,
                    "segments": [{}],
                }
            ),
            encoding="utf-8",
        ),
        lambda: (tmp_path / "X_L0_centers.json").write_text(
            json.dumps(
                {
                    "revision": _test_revision("center-L0"),
                    "level": "L0",
                    "center_count": 0,
                    "centers": [],
                }
            ),
            encoding="utf-8",
        ),
        lambda: (tmp_path / "X_generation.json").write_text("{}", encoding="utf-8"),
        lambda: (tmp_path / "X_mt5_display.json").write_text("{}", encoding="utf-8"),
    )
    for mutate in mutations:
        _write_minimal_sidepath_mt5_files(tmp_path)
        mutate()
        errors, _summary = validate_mt5_output_contract(
            tmp_path, ["X"], profile="sidepath"
        )
        assert errors, "malformed sidepath 12-file payload unexpectedly passed"


def test_authoritative_production_bridge_reuses_computed_report(monkeypatch) -> None:
    from chan_recursive_engine import production_api as api
    from datetime import datetime, timedelta
    prices = [100, 110, 104, 114, 108, 118, 111, 122, 115, 125]
    start = datetime(2026, 1, 1)
    segments = [
        dict(idx=i + 1, name=f"seg{i + 1}", direction="up" if p2 > p1 else "down",
             p1=p1, p2=p2, high=max(p1, p2), low=min(p1, p2), is_sure=True,
             t1=(start + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S"),
             t2=(start + timedelta(minutes=i+1)).strftime("%Y-%m-%d %H:%M:%S"))
        for i, (p1, p2) in enumerate(zip(prices, prices[1:]))
    ]
    expected = api.build_official_sidepath_snapshot(segments, symbol="XAUUSD")
    calls = []
    original = api.build_l0_to_l4_delivery

    def require_report(rows, **kwargs):
        assert kwargs.get("report") is not None
        calls.append(kwargs["report"])
        return original(rows, **kwargs)

    monkeypatch.setattr(api, "build_l0_to_l4_delivery", require_report)
    outcome = api.build_authoritative_sidepath_outcome(
        segments, symbol="XAUUSD", builder=api.build_official_sidepath_snapshot,
    )
    assert len(calls) == 1
    assert calls[0] is outcome["report"]
    # The authoritative wrapper adds delivery diagnostics to the manifest.
    for key in ("levels", "centers_by_level", "watch_centers_by_level", "mt5_segments_by_level", "mt5_centers_by_level", "mt5_combined_display", "provenance", "anomalies"):
        assert outcome["bundle"][key] == expected[key], key
    validation = api.validate_l0_to_l4_sidepath_bundle(outcome["bundle"])
    assert validation["passed"], validation["errors"]
