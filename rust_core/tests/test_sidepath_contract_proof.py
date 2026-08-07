from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from mt5_sync_support import higher_level


def _bundle() -> dict:
    return {
        "manifest": {"input_revision": "sha256:input", "revision": "sha256:manifest"},
        "mt5_generation": {"revision": "sha256:generation"},
        "levels": {"L0": {"revision": "sha256:l0"}},
        "centers_by_level": {"L0": [{"center_id": "c0"}]},
        "mt5_segments_by_level": {"L0": {"revision": "sha256:mt5-l0"}},
        "mt5_centers_by_level": {"L0": {"revision": "sha256:mt5-c0"}},
    }


def test_contract_proof_reuses_validation_and_preserves_event_output(monkeypatch) -> None:
    bundle = _bundle()
    validation = {
        "schema_version": "same_level_sidepath_contract_validation_v1",
        "passed": True,
        "bundle_revision": "sha256:bundle",
        "errors": [],
        "warnings": [],
    }
    calls = {"validation": 0}

    def fake_validate(payload):
        calls["validation"] += 1
        return dict(validation)

    def fake_events(**kwargs):
        return {
            "schema_version": "chan_bsp_events_v1",
            "status": "ok",
            "events": [],
            "triggered_events": [],
            "input_validation": dict(kwargs["contract_validation"]),
        }

    monkeypatch.setattr(higher_level, "validate_l0_to_l4_sidepath_bundle", fake_validate)
    import chan_bsp.bundle as bsp_bundle

    monkeypatch.setattr(bsp_bundle, "build_official_bsp_event_bundle", fake_events)
    plain = higher_level.build_sidepath_signal_payloads(
        bundle,
        symbol="XAUUSD",
        base_level="1M",
        klines=[],
    )
    assert calls["validation"] == 1

    proof = higher_level.ValidatedSidepathContractProof.from_validation(
        bundle,
        validation,
    )
    calls["validation"] = 0
    proved = higher_level.build_sidepath_signal_payloads(
        bundle,
        symbol="XAUUSD",
        base_level="1M",
        klines=[],
        _contract_proof=proof,
    )
    assert calls["validation"] == 0
    assert proved == plain


def test_contract_proof_revalidates_then_rejects_mutation(monkeypatch) -> None:
    bundle = _bundle()
    validation = {
        "passed": True,
        "bundle_revision": "sha256:bundle",
        "errors": [],
        "warnings": [],
    }
    proof = higher_level.ValidatedSidepathContractProof.from_validation(
        bundle,
        validation,
    )
    calls = {"validation": 0}

    def fake_validate(payload):
        calls["validation"] += 1
        return dict(validation)

    monkeypatch.setattr(higher_level, "validate_l0_to_l4_sidepath_bundle", fake_validate)
    bundle["manifest"]["quality_gate"] = {"sidepath_core_stable": False}
    result = higher_level.build_sidepath_signal_payloads(
        bundle,
        symbol="XAUUSD",
        base_level="1M",
        klines=[],
        _contract_proof=proof,
    )
    assert calls["validation"] == 1
    assert result["bsp_events"]["status"] == "unavailable"
    assert "invalidated" in result["signal_failures"]["bsp_events"]
