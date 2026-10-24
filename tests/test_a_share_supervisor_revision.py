from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from _paths import add_project_paths  # noqa: E402

add_project_paths()

from a_share import run_daily_supervised as supervisor  # noqa: E402
from a_share_scanner.run_revision import (  # noqa: E402
    EXPECTED_ENDPOINT_POLICY,
    EXPECTED_INCREMENTAL_SCOPE,
    EXPECTED_RULESET,
    EXPECTED_RULE_VERSION,
    load_run_revision_evidence,
)


def _args(tmp_path: Path, config: Path) -> SimpleNamespace:
    return SimpleNamespace(
        config=config,
        universe_csv=tmp_path / "universe.csv",
        rust_bin=tmp_path / "seg_runner.exe",
        child_script=ROOT / "scripts/a_share/run_daily_recommendation.py",
        output_root=tmp_path / "output",
        cache_root=tmp_path / "cache",
        cache_base_level="5M",
        expected_stock_count=1,
        scan_expected_stock_count=1,
        scoped_delivery_validation=False,
        historical_ledger_bootstrap=False,
        historical_ledger_enabled=False,
        test_mode=True,
        limit=1,
        offset=0,
        no_refresh=True,
        no_send=True,
        heartbeat_seconds=1,
        timeout_seconds=10,
    )


def _child_revision(evidence: dict[str, object]) -> dict[str, object]:
    return {
        **evidence,
        "worker_validation": {
            "schema_version": "a_share_worker_revision_validation_v1",
            "passed": True,
            "checked_successful_workers": 1,
            "mismatch_count": 0,
            "rule_version": evidence["rule_version"],
            "algorithm_revision": evidence["algorithm_revision"],
            "l0_signal_revision": evidence["l0_signal_revision"],
            "run_revision_id": evidence["run_revision_id"],
        },
    }


def test_supervisor_forces_v43_environment_and_captures_bound_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CHAN_L0_RULESET", "ver8")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "strict")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    config = tmp_path / "daily.json"
    config.write_text('{"base_level":"5M"}', encoding="utf-8")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    preflight: dict[str, object] = {}

    supervisor._lock_v43_environment()
    evidence, record = supervisor._capture_supervisor_run_revision(
        config_path=config,
        run_dir=run_dir,
        preflight=preflight,
    )

    assert os.environ["CHAN_L0_RULESET"] == EXPECTED_RULESET
    assert os.environ["CHAN_L0_ENDPOINT_POLICY"] == EXPECTED_ENDPOINT_POLICY
    assert os.environ["CHAN_INCREMENTAL_SCOPE"] == EXPECTED_INCREMENTAL_SCOPE
    assert evidence["rule_version"] == EXPECTED_RULE_VERSION
    assert record["run_revision_id"] == evidence["run_revision_id"]
    assert preflight["run_revision"] == record
    loaded = load_run_revision_evidence(record["path"])
    assert loaded["run_revision_id"] == evidence["run_revision_id"]
    assert "daily_supervised_entry" in loaded["source_files"]
    Path(record["path"]).write_text("{}", encoding="utf-8")
    with pytest.raises(Exception, match="SHA mismatch"):
        supervisor._validate_parent_run_revision(
            record,
            evidence,
            config_path=config,
        )


def test_supervisor_validates_child_revision_body_and_worker_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "daily.json"
    config.write_text('{"base_level":"5M"}', encoding="utf-8")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    monkeypatch.setenv("CHAN_L0_RULESET", "ver8")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "strict")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    supervisor._lock_v43_environment()
    expected, _record = supervisor._capture_supervisor_run_revision(
        config_path=config,
        run_dir=run_dir,
        preflight={},
    )
    validation = {
        "schema_version": "a_share_worker_revision_validation_v1",
        "passed": True,
        "checked_successful_workers": 1,
        "mismatch_count": 0,
        "rule_version": expected["rule_version"],
        "algorithm_revision": expected["algorithm_revision"],
        "l0_signal_revision": expected["l0_signal_revision"],
        "run_revision_id": expected["run_revision_id"],
    }
    child = {"run_revision": {**expected, "worker_validation": validation}}

    accepted = supervisor._validate_child_run_revision(child, expected)
    assert accepted["checked_successful_workers"] == 1

    broken = {"run_revision": {**expected, "worker_validation": {**validation, "passed": False}}}
    with pytest.raises(Exception, match="worker revision validation"):
        supervisor._validate_child_run_revision(broken, expected)
    zero_success = {
        "run_revision": {
            **expected,
            "worker_validation": {**validation, "checked_successful_workers": 0},
        }
    }
    with pytest.raises(Exception, match="worker revision validation"):
        supervisor._validate_child_run_revision(zero_success, expected)
    wrong_worker_id = {
        "run_revision": {
            **expected,
            "worker_validation": {**validation, "run_revision_id": "sha256:wrong"},
        }
    }
    with pytest.raises(Exception, match="worker revision validation"):
        supervisor._validate_child_run_revision(wrong_worker_id, expected)
    same_id_wrong_body = {
        "run_revision": {
            **expected,
            "algorithm_revision": "sha256:wrong-body",
            "worker_validation": validation,
        }
    }
    with pytest.raises(Exception, match="algorithm_revision"):
        supervisor._validate_child_run_revision(same_id_wrong_body, expected)
    with pytest.raises(Exception, match="run revision"):
        supervisor._validate_child_run_revision({}, expected)

    config.write_text('{"base_level":"1M"}', encoding="utf-8")
    with pytest.raises(Exception, match="changed during scan"):
        supervisor._validate_parent_run_revision(
            _record,
            expected,
            config_path=config,
        )


def test_open_day_forwards_revision_evidence_before_child_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "daily.json"
    config.write_text('{"base_level":"5M"}', encoding="utf-8")
    args = _args(tmp_path, config)
    date_root = tmp_path / "runtime" / "2026-07-31"
    captured: dict[str, object] = {}

    def fake_preflight(_args, *, require_telegram, cache_preflight_path):
        assert require_telegram is False
        cache_preflight_path.write_text("{}", encoding="utf-8")
        return {"checks": {}, "cache_preflight": {}}

    def fake_child(argv, **kwargs):
        evidence_path = Path(argv[argv.index("--run-revision-evidence") + 1])
        captured["argv"] = list(argv)
        captured["evidence"] = load_run_revision_evidence(evidence_path)
        kwargs["on_started"](os.getpid())
        return 7, False

    monkeypatch.setenv("CHAN_L0_RULESET", "ver8")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "strict")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    monkeypatch.setattr(supervisor, "_preflight", fake_preflight)
    monkeypatch.setattr(supervisor, "run_process_with_timeout", fake_child)

    assert supervisor._run_open_day(
        args, trade_date="2026-07-31", date_root=date_root
    ) == 1
    assert "--run-revision-evidence" in captured["argv"]
    evidence = captured["evidence"]
    assert evidence["rule_version"] == EXPECTED_RULE_VERSION
    manifest = json.loads(next(date_root.rglob("manifest.json")).read_text(encoding="utf-8"))
    assert manifest["preflight"]["run_revision"]["run_revision_id"] == evidence["run_revision_id"]


def test_open_day_rejects_config_drift_before_delivery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "daily.json"
    config.write_text('{"base_level":"5M"}', encoding="utf-8")
    args = _args(tmp_path, config)
    date_root = tmp_path / "runtime" / "2026-07-31"
    delivered: list[bool] = []

    def fake_preflight(_args, *, require_telegram, cache_preflight_path):
        cache_preflight_path.write_text("{}", encoding="utf-8")
        return {"checks": {}, "cache_preflight": {}}

    def fake_child(argv, **kwargs):
        def value(name: str) -> str:
            return str(argv[argv.index(name) + 1])

        runtime_dir = Path(value("--runtime-dir"))
        evidence = load_run_revision_evidence(value("--run-revision-evidence"))
        (runtime_dir / "child_manifest.json").write_text(
            json.dumps(
                {
                    "schema_version": "a_share_production_run_manifest_v3",
                    "run_id": value("--run-id"),
                    "trade_date": value("--trade-date"),
                    "runtime_dir": str(runtime_dir.resolve()),
                    "ok": True,
                    "coverage": {
                        "causal_observer_capability": "disabled",
                        "causal_observer_ready": False,
                        "current_second_class_publishable": False,
                        "causal_online_outbox_count": 0,
                    },
                    "run_revision": _child_revision(evidence),
                    "files": {},
                }
            ),
            encoding="utf-8",
        )
        kwargs["on_started"](os.getpid())
        return 0, False

    def drift_during_message(*_args, **_kwargs):
        config.write_text('{"base_level":"1M"}', encoding="utf-8")
        return "<b>report</b>", "r" * 64

    monkeypatch.setattr(supervisor, "_preflight", fake_preflight)
    monkeypatch.setattr(supervisor, "run_process_with_timeout", fake_child)
    monkeypatch.setattr(
        supervisor,
        "_validate_reports",
        lambda _child, **_kwargs: {
            key: {"path": str(tmp_path / f"{key}.json")}
            for key in supervisor.REQUIRED_REPORT_KEYS
        },
    )
    monkeypatch.setattr(
        supervisor,
        "_validate_disabled_causal_reports",
        lambda **_kwargs: {"json": {"candidates": []}},
    )
    monkeypatch.setattr(supervisor, "_stage_historical_ledger", lambda **_kwargs: None)
    monkeypatch.setattr(supervisor, "_message_for_delivery", drift_during_message)
    monkeypatch.setattr(
        supervisor,
        "_deliver_telegram",
        lambda **_kwargs: delivered.append(True),
    )

    assert supervisor._run_open_day(
        args, trade_date="2026-07-31", date_root=date_root
    ) == 2
    assert delivered == []
    manifest = json.loads(next(date_root.rglob("manifest.json")).read_text(encoding="utf-8"))
    assert manifest["reason"] == "run_revision_gate_failed"

