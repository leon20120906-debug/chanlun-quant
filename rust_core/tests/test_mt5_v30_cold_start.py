from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mt5_sync_support import higher_level


STUB = "COLDSTART_KL_TYPE_K_1M"


@pytest.fixture(autouse=True)
def v30_policy(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")


def source_rows():
    prices = [100, 110, 104, 114, 108, 118, 112, 122, 116, 126]
    start = datetime(2026, 1, 1)
    return [
        {
            "idx": pos + 1,
            "t1": (start + timedelta(minutes=pos)).isoformat(sep=" "),
            "t2": (start + timedelta(minutes=pos + 1)).isoformat(sep=" "),
            "p1": first,
            "p2": last,
            "high": max(first, last),
            "low": min(first, last),
            "direction": "up" if last > first else "down",
            "is_sure": True,
        }
        for pos, (first, last) in enumerate(zip(prices, prices[1:]))
    ]


def run(tmp_path, **kwargs):
    return higher_level.run_sidepath_high_level(
        source_rows(),
        symbol="COLDSTART",
        base_level="1M",
        stub=STUB,
        symbol_dir=tmp_path / "symbol",
        mt5_dir=tmp_path / "mt5",
        mode="sidepath",
        **kwargs,
    )


def baseline_path(tmp_path):
    return tmp_path / "symbol" / "sidepath_audit" / f"{STUB}_L0_to_L4_sidepath_full.json"


def seed_complete_observer_state(tmp_path):
    symbol_dir = tmp_path / "symbol"
    symbol_dir.mkdir(parents=True, exist_ok=True)
    (symbol_dir / f"{STUB}_bsp_prewatch_state.json").write_text(
        json.dumps(
            {
                "schema_version": "chan_bsp_macd_prewatch_warning_state_v1",
                "scope": {"symbol": "COLDSTART", "base_level": "1M"},
                "last_clock": {},
                "predictions": {},
                "journal": [],
                "alerts": [],
                "emitted_alert_ids": [],
                "blocked_observations": [],
                "pending_blocked_gap_recovery": False,
                "current_advisory": {
                    "alerted": False,
                    "alert": None,
                    "visible_prediction_ids": [],
                },
            }
        ),
        encoding="utf-8",
    )


def test_first_full_run_commits_real_v30_baseline_then_consumes_it(tmp_path, monkeypatch):
    # A previous failed fetch may already have saved market data and progress.
    symbol_dir = tmp_path / "symbol"
    symbol_dir.mkdir()
    (symbol_dir / f"{STUB}_cache_summary.json").write_text("{}", encoding="utf-8")
    (symbol_dir / f"{STUB}_progress.json").write_text("{}", encoding="utf-8")
    seed_complete_observer_state(tmp_path)
    first = run(tmp_path, update_mode="full")
    assert first["status"] == "published"
    baseline = json.loads(baseline_path(tmp_path).read_text(encoding="utf-8"))
    assert baseline["manifest"]["baseline_initialization"] == "cold_full_current_input"
    assert higher_level.validate_l0_to_l4_sidepath_bundle(baseline)["passed"]
    assert first["requires_full_audit"] is True
    assert (symbol_dir / f"{STUB}_L0_to_L4_sidepath_state.json").exists()

    monkeypatch.setattr(
        higher_level,
        "_authoritative_same_level_outcome",
        lambda *a, **k: pytest.fail("unchanged proven input must hit before classification"),
    )
    second = run(tmp_path, update_mode="incremental")
    assert second["status"] == "cache_hit"
    assert second["incremental_diagnostics"]["reason"] == "pre_authoritative_stable_noop"
    assert (
        second["incremental_diagnostics"]["baseline_manifest_revision"]
        == baseline["manifest"]["revision"]
    )
    assert second["contract_validation_calls"] == 1
    assert second["sidepath_stage_timing"]["contract_validation"] >= 0.0

    third = run(tmp_path, update_mode="incremental")
    assert third["status"] == "cache_hit"
    assert third["incremental_diagnostics"]["reason"] == (
        "pre_authoritative_stable_noop"
    )
    assert third["contract_validation_calls"] == 1


@pytest.mark.parametrize("scope", ["default", "pending_only"])
def test_bsp_rule_upgrade_republishes_signals_and_keeps_structural_geometry(tmp_path, monkeypatch, scope):
    from chan_bsp.events import BSP_RULES_REVISION

    if scope == "pending_only":
        monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    else:
        monkeypatch.delenv("CHAN_INCREMENTAL_SCOPE", raising=False)
    seed_complete_observer_state(tmp_path)
    run(tmp_path, update_mode="full")
    run_kwargs = {}
    if scope == "pending_only":
        run_kwargs = {"kline_snapshot": SimpleNamespace(proof=SimpleNamespace(closed_merkle_revision="sha256:pending-migration-market"))}
        run(tmp_path, update_mode="incremental", **run_kwargs)
    before = higher_level._load_bundle(tmp_path / "symbol", STUB)
    algorithm_before = higher_level.sidepath_algorithm_revision()
    receipt_path = tmp_path / "symbol" / f"{STUB}_L0_to_L4_publication_receipt.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["bsp_rules_revision"] = "chan-l1-bsp-history-all-families-current-nesting-l0-movement-v10"
    receipt["self_revision"] = higher_level._receipt_self_revision(receipt)
    higher_level._atomic_write_json_file(receipt_path, receipt)
    monkeypatch.setattr(higher_level, "_authoritative_same_level_outcome", lambda *a, **k: pytest.fail("BSP upgrade must reuse verified geometry"))
    refreshed = run(tmp_path, update_mode="incremental", **run_kwargs)
    assert refreshed["status"] == "published"
    assert refreshed["update_mode"] == "structure_noop_republish"
    assert refreshed["requires_full_audit"] is False
    after = higher_level._load_bundle(tmp_path / "symbol", STUB)
    assert after["levels"] == before["levels"]
    assert after["centers_by_level"] == before["centers_by_level"]
    assert higher_level.sidepath_algorithm_revision() == algorithm_before
    assert json.loads(receipt_path.read_text(encoding="utf-8"))["bsp_rules_revision"] == BSP_RULES_REVISION
    assert run(tmp_path, update_mode="incremental", **run_kwargs)["status"] == "cache_hit"


def test_changed_algorithm_fingerprint_does_not_hit_before_authoritative(tmp_path, monkeypatch):
    seed_complete_observer_state(tmp_path)
    run(tmp_path, update_mode="full")
    loaded_revision = higher_level.sidepath_algorithm_revision()
    monkeypatch.setattr(
        higher_level,
        "sidepath_algorithm_revision",
        lambda: loaded_revision + "-changed",
    )
    monkeypatch.setattr(
        higher_level,
        "_authoritative_same_level_outcome",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("authoritative reached")),
    )
    with pytest.raises(RuntimeError, match="authoritative reached"):
        run(tmp_path, update_mode="incremental")


def test_missing_required_file_does_not_hit_before_authoritative(tmp_path, monkeypatch):
    seed_complete_observer_state(tmp_path)
    run(tmp_path, update_mode="full")
    receipt_path = (
        tmp_path
        / "symbol"
        / f"{STUB}_L0_to_L4_publication_receipt.json"
    )
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    mt5_entry = next(
        row for row in receipt["required_files"] if row.get("scope") == "mt5"
    )
    (tmp_path / "mt5" / mt5_entry["name"]).unlink()
    monkeypatch.setattr(
        higher_level,
        "_authoritative_same_level_outcome",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("authoritative reached")),
    )
    with pytest.raises(RuntimeError, match="authoritative reached"):
        run(tmp_path, update_mode="incremental")


def test_changed_market_revision_does_not_hit_before_authoritative(tmp_path, monkeypatch):
    seed_complete_observer_state(tmp_path)
    first_snapshot = SimpleNamespace(
        proof=SimpleNamespace(closed_merkle_revision="sha256:market-a")
    )
    changed_snapshot = SimpleNamespace(
        proof=SimpleNamespace(closed_merkle_revision="sha256:market-b")
    )
    run(tmp_path, update_mode="full", kline_snapshot=first_snapshot)
    monkeypatch.setattr(
        higher_level,
        "_authoritative_same_level_outcome",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("authoritative reached")),
    )
    with pytest.raises(RuntimeError, match="authoritative reached"):
        run(
            tmp_path,
            update_mode="incremental",
            kline_snapshot=changed_snapshot,
        )


@pytest.mark.parametrize("history", [
    f"{STUB}_L0_to_L4_sidepath_state.json",
    f"{STUB}_L0_to_L4_publication_receipt.json",
    f"{STUB}_L0_full.json",
    f"sidepath_audit/{STUB}_L0_sidepath.json",
])
def test_full_run_cannot_replace_missing_existing_baseline(tmp_path, monkeypatch, history):
    old = tmp_path / "symbol" / history
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(higher_level, "_authoritative_same_level_outcome", lambda *a, **k: pytest.fail("must reject before classification"))
    with pytest.raises(RuntimeError, match="requires a readable frozen formal baseline"):
        run(tmp_path, update_mode="full")
    assert not baseline_path(tmp_path).exists()


def test_corrupt_baseline_still_fails_in_full_mode(tmp_path, monkeypatch):
    baseline_path(tmp_path).parent.mkdir(parents=True)
    baseline_path(tmp_path).write_text("broken JSON", encoding="utf-8")
    monkeypatch.setattr(higher_level, "_authoritative_same_level_outcome", lambda *a, **k: pytest.fail("must reject corrupt baseline"))
    with pytest.raises(RuntimeError, match="requires a readable frozen formal baseline"):
        run(tmp_path, update_mode="full")
    assert baseline_path(tmp_path).read_text(encoding="utf-8") == "broken JSON"


def test_incremental_missing_baseline_cannot_bootstrap(tmp_path):
    with pytest.raises(RuntimeError, match="requires a readable frozen formal baseline"):
        run(tmp_path, update_mode="incremental")
    assert not baseline_path(tmp_path).exists()


def test_cold_start_contract_failure_does_not_publish_or_create_baseline(tmp_path, monkeypatch):
    def reject(bundle):
        unit = bundle["manifest"]["coordinate_context"]["formal"]["levels"]["L0"]["final_units"][0]
        unit["source_root_l0_segment_indices"] = [1, 2, 3]
        unit["recursive_projection_blocked"] = True
        unit["recursive_projection_block_reason"] = "fixture_projection_block"
        unit["recursive_projection_block_issue_types"] = ["fixture_audit_issue"]
        bundle["watch_segments_by_level"]["L0"] = []
        return {"passed": False, "errors": ["rejected cold bundle"], "warnings": []}

    monkeypatch.setattr(higher_level, "validate_l0_to_l4_sidepath_bundle", reject)
    monkeypatch.setattr(higher_level, "publish_official_same_level_bundle", lambda *a, **k: pytest.fail("invalid bundle must not publish"))
    with pytest.raises(
        higher_level.SidepathContractFailure,
        match="rejected cold bundle.*diagnostic:",
    ) as failure:
        run(tmp_path, update_mode="full")
    assert failure.value.failure_class == "deterministic_contract"
    diagnostic_path = (
        tmp_path
        / "symbol"
        / "logs"
        / f"{STUB}_sidepath_contract_failure.json"
    )
    diagnostic = json.loads(diagnostic_path.read_text(encoding="utf-8"))
    assert diagnostic["schema_version"] == "mt5_sidepath_contract_failure_diagnostic_v1"
    assert diagnostic["algorithm_fingerprint"].startswith("sha256:")
    assert set(diagnostic["rule_versions_by_level"].values()) == {
        "ver9_legal_whole_priority_v30_three_seg_strict_successor_completion"
    }
    assert diagnostic["validation"]["errors"] == ["rejected cold bundle"]
    formal_l0 = diagnostic["lanes"]["formal"]["levels"]["L0"]
    assert formal_l0["classified_segment_indices"]
    assert formal_l0["unclassified_segment_indices"] == []
    assert formal_l0["row_indices"] == list(range(1, 10))
    assert formal_l0["final_units"][0]["source_root_l0_segment_indices"] == [1, 2, 3]
    assert formal_l0["final_units"][0]["recursive_projection_block_reason"] == "fixture_projection_block"
    assert formal_l0["final_units"][0]["audit_issue_types"] == ["fixture_audit_issue"]
    assert diagnostic["lanes"]["watch"]["levels"]["L0"]["row_indices"] == []
    formal_audit = diagnostic["audit_summaries"]["formal"]["levels"]["L0"]
    report_audit = diagnostic["audit_summaries"]["diagnostic"]["levels"]["L0"]
    assert formal_audit["source"] == "bundle.manifest.level_runs[].fallback_after"
    assert formal_audit["contract_checks"]["required_schema_complete"] is True
    assert formal_audit["contract_checks"]["window_limit_is_three"] is True
    assert formal_audit["issue_counts"] == {"rightmost_walk_still_forming": 1}
    assert formal_audit["fail_count"] == 0
    assert report_audit["source"].endswith("fallback_repair.after_audit")
    assert report_audit["contract_checks"] == formal_audit["contract_checks"]
    assert report_audit["issue_counts"] == formal_audit["issue_counts"]
    assert report_audit["fail_count"] == formal_audit["fail_count"]
    assert not baseline_path(tmp_path).exists()
    assert not (tmp_path / "symbol" / f"{STUB}_L0_to_L4_sidepath_state.json").exists()
    assert not list((tmp_path / "mt5").glob("*.json"))


def test_contract_failure_diagnostic_write_error_keeps_original_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(
        higher_level,
        "validate_l0_to_l4_sidepath_bundle",
        lambda bundle: {
            "passed": False,
            "errors": ["original contract failure"],
            "warnings": [],
        },
    )
    monkeypatch.setattr(
        higher_level,
        "_atomic_write_json_file",
        lambda *a, **k: (_ for _ in ()).throw(OSError("diagnostic disk unavailable")),
    )
    with pytest.raises(
        higher_level.SidepathContractFailure,
        match="original contract failure.*diagnostic write failed.*diagnostic disk unavailable",
    ):
        run(tmp_path, update_mode="full")
    assert not baseline_path(tmp_path).exists()
    assert not list((tmp_path / "mt5").glob("*.json"))


def test_cold_start_requires_full_audit(tmp_path, monkeypatch):
    monkeypatch.setattr(higher_level, "_authoritative_same_level_outcome", lambda *a, **k: {"requires_full_audit": False})
    with pytest.raises(RuntimeError, match="requires a full audited computation"):
        run(tmp_path, update_mode="full")
    assert not baseline_path(tmp_path).exists()


def test_cold_full_initializes_current_v30_domain_without_freezing_v24_cuts(tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "v30_sp500_cold_initialization.json"
    rows = json.loads(fixture.read_text(encoding="utf-8"))["segments"]
    result = higher_level.run_sidepath_high_level(
        rows, symbol="COLD_SP500", base_level="1M", stub="COLD_SP500_1M",
        symbol_dir=tmp_path / "symbol", mt5_dir=tmp_path / "mt5", mode="sidepath",
        update_mode="full", force_full=True,
    )
    assert result["status"] == "published"
    baseline = json.loads((tmp_path / "symbol" / "sidepath_audit" / "COLD_SP500_1M_L0_to_L4_sidepath_full.json").read_text(encoding="utf-8"))
    assert higher_level.validate_l0_to_l4_sidepath_bundle(baseline)["passed"] is True
    assert baseline["manifest"]["baseline_initialization"] == "cold_full_current_input"
    assert baseline["levels"]["L1"]["segments"]
