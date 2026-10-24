from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from _paths import add_project_paths  # noqa: E402

add_project_paths()

from a_share_scanner.run_revision import (  # noqa: E402
    EXPECTED_RULE_VERSION,
    RunRevisionMismatch,
    capture_run_revision,
    load_run_revision_evidence,
    validate_current_run_revision,
    validate_scan_result_revisions,
    validate_worker_analysis_revision,
    worker_revision_expectation,
)


def test_v40_run_revision_rejects_worker_and_config_drift(monkeypatch, tmp_path):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")
    config = tmp_path / "daily.json"
    config.write_text('{"base_level":"5M"}', encoding="utf-8")

    evidence = capture_run_revision(config_path=config)
    assert evidence["rule_version"] == EXPECTED_RULE_VERSION
    expectation = worker_revision_expectation(evidence)
    analysis = {
        "l0_signal_bundle": {
            "algorithm_revision": evidence["algorithm_revision"],
            "signal_revision": evidence["l0_signal_revision"],
        }
    }
    assert validate_worker_analysis_revision(
        analysis, expectation, symbol="sh.600000"
    )["run_revision_id"] == evidence["run_revision_id"]
    worker_revision = validate_worker_analysis_revision(
        analysis, expectation, symbol="sh.600000"
    )

    scan = {
        "results": [
            {
                "symbol": "sh.600000",
                "ok": True,
                "worker_revision": worker_revision,
                "l0_signal_bundle": dict(analysis["l0_signal_bundle"]),
            }
        ]
    }
    assert validate_scan_result_revisions(scan, evidence)["passed"] is True

    scan["results"][0]["l0_signal_bundle"]["algorithm_revision"] = "sha256:stale"
    with pytest.raises(RunRevisionMismatch, match="worker revision mismatch"):
        validate_scan_result_revisions(scan, evidence)

    swallowed = {
        "results": [
            {
                "symbol": "sh.600001",
                "ok": False,
                "failure_code": "run_revision_mismatch",
                "reason": "worker revision mismatch: fixture",
            },
            {
                "symbol": "sh.600000",
                "ok": True,
                "worker_revision": worker_revision,
                "l0_signal_bundle": dict(analysis["l0_signal_bundle"]),
            },
        ]
    }
    with pytest.raises(RunRevisionMismatch, match="returned as a failed stock"):
        validate_scan_result_revisions(swallowed, evidence)

    evidence_path = tmp_path / "run_revision.json"
    evidence_path.write_text(
        json.dumps(evidence, ensure_ascii=False), encoding="utf-8"
    )
    assert load_run_revision_evidence(evidence_path)["run_revision_id"] == evidence[
        "run_revision_id"
    ]
    config.write_text('{"base_level":"1M"}', encoding="utf-8")
    with pytest.raises(RunRevisionMismatch, match="changed during scan"):
        validate_current_run_revision(evidence, config_path=config)
