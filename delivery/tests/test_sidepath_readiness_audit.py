from __future__ import annotations

import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from audit_l0_to_l4_sidepath_readiness import build_readiness_audit  # noqa: E402


def test_readiness_audit_distinguishes_core_ready_from_actual_mt5_attachment() -> None:
    all_inputs = {
        "input_count": 18,
        "all_passed": True,
        "results": [{"contract_validation": {"passed": True}} for _ in range(18)],
    }
    batch = {
        "job_count": 6,
        "error_count": 0,
        "skipped_count": 0,
        "health": {"status": "healthy", "expected_mt5_files_per_job": 12},
    }
    runtime = {
        "status": "ready_not_attached",
        "error_count": 0,
        "symbols": [{"generation_revision": "sha256:ok"}],
    }
    report = build_readiness_audit(
        all_inputs=all_inputs,
        batch=batch,
        runtime=runtime,
        compile_passed=True,
    )
    assert report["core_ready"] is True
    assert report["mt5_active"] is False
    assert report["status"] == "ready_not_attached"

    broken = build_readiness_audit(
        all_inputs=all_inputs,
        batch={**batch, "skipped_count": 1},
        runtime=runtime,
        compile_passed=True,
    )
    assert broken["status"] == "degraded"
    assert "production_batch_no_skips" in broken["failed_checks"]
