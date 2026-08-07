from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import chan_recursive_engine.pipeline.same_level_sidepath_job as job_module
from chan_recursive_engine.pipeline.same_level_sidepath_job import run_l0_to_l4_sidepath_job


REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_four_center_dedup_containment_midpoint_trends_500.json"


def _rows(count: int) -> list[dict]:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return [dict(row) for row in payload["segments"][:count]]


def test_authoritative_job_publishes_incremental_without_rewriting_full_audit(tmp_path: Path) -> None:
    first = run_l0_to_l4_sidepath_job(
        _rows(40), symbol="XAUUSD", base_level="5M", stub="X", output_dir=tmp_path, authoritative=True
    )
    assert first["update_mode"] == "full_recompute"
    full_path = tmp_path / "X_L0_to_L4_sidepath_full.json"
    full_revision = hashlib.sha256(full_path.read_bytes()).hexdigest()

    second = run_l0_to_l4_sidepath_job(
        _rows(42), symbol="XAUUSD", base_level="5M", stub="X", output_dir=tmp_path, authoritative=True
    )
    assert second["update_mode"] == "incremental"
    assert second["requires_full_audit"] is False
    assert hashlib.sha256(full_path.read_bytes()).hexdigest() == full_revision
    manifest = json.loads((tmp_path / "X_L0_to_L4_sidepath_manifest.json").read_text(encoding="utf-8"))
    assert manifest["baseline_not_current"] is True


def test_authoritative_job_commits_state_only_after_mt5_publication(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run_l0_to_l4_sidepath_job(
        _rows(40), symbol="XAUUSD", base_level="5M", stub="X", output_dir=tmp_path, authoritative=True
    )
    state_path = tmp_path / "X_L0_to_L4_sidepath_state.json"
    before = state_path.read_bytes()
    monkeypatch.setattr(
        job_module,
        "_publish_mt5_files",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("publish failed")),
    )

    with pytest.raises(RuntimeError, match="publish failed"):
        run_l0_to_l4_sidepath_job(
            _rows(42), symbol="XAUUSD", base_level="5M", stub="X", output_dir=tmp_path, authoritative=True
        )
    assert state_path.read_bytes() == before
