from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
from ashare_monitor import monitor
import ashare_monitor


DAY = "2026-12-21"
BUNDLE = "a" * 64
RUN_ID = DAY + "-" + "b" * 32
IDENTITY = {
    "identity_verified": True,
    "alive": True,
    "pid": 1234,
    "process_start_marker": "134400000000000000",
}


def _write(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _run(tmp_path: Path, mode: str, status: str):
    root = tmp_path / "repo"
    run = root / "var/output/a_share_current_l0" / mode / DAY
    request = {
        "trade_date": DAY,
        "purpose": mode,
        "run_id": RUN_ID,
        "bundle_id": BUNDLE,
        "stock_revision": "revision",
        "bundle_root": str(root / "var/a_share/runtime/current_l0_bundles" / BUNDLE / "repo"),
        "manifest_path": str(root / "var/a_share/runtime/current_l0_bundles" / BUNDLE / "manifest.json"),
    }
    raw = json.dumps(request).encode()
    run.mkdir(parents=True)
    (run / "request.json").write_bytes(raw)
    _write(run / "creation.json", {
        "run_id": RUN_ID, "identity": IDENTITY,
        "request_sha256": hashlib.sha256(raw).hexdigest(),
    })
    receipt = {
        "run_id": RUN_ID, "trade_date": DAY, "bundle_id": BUNDLE,
        "worker": IDENTITY, "status": status, "stock_revision": "revision",
    }
    _write(run / "run_receipt.json", receipt)
    return root, run, receipt


@pytest.fixture(autouse=True)
def local_only(monkeypatch):
    monkeypatch.setenv("CHAN_A_SHARE_MONITOR_TIMEOUT_SECONDS", "5")
    monkeypatch.setattr(ashare_monitor, "_verify_bundle", lambda root, request: {
        "bundle_id": BUNDLE, "bundle_root": request["bundle_root"],
    })
    monkeypatch.setattr(ashare_monitor, "_process_state", lambda identity: "alive")


def test_intraday_accepts_only_bound_running_task(tmp_path):
    root, _, _ = _run(tmp_path, "intraday", "RUNNING")
    assert monitor(root, "intraday", DAY)["status"] == "RUNNING"
    assert monitor(root, "intraday", DAY)["ok"] is True


def test_daily_success_runs_read_only_frozen_verifier(tmp_path, monkeypatch):
    root, run, receipt = _run(tmp_path, "daily", "SUCCEEDED")
    receipt.update(
        success_count=5020, failure_count=13, buy_count=7,
        delivery={"body_status": "SENT", "chart_status": "ALREADY_SENT"},
        verification={"status": "VERIFIED"},
    )
    _write(run / "run_receipt.json", receipt)
    calls = []
    monkeypatch.setattr(
        ashare_monitor, "_verify_daily",
        lambda frozen, run_dir: calls.append((frozen, run_dir)) or {"status": "VERIFIED"},
    )
    result = monitor(root, "daily", DAY)
    assert result == {
        "ok": True, "status": "SUCCEEDED", "body_status": "SENT",
        "chart_status": "ALREADY_SENT", "success_count": 5020,
        "failure_count": 13, "buy_count": 7, "report": str(run),
    }
    assert calls and calls[0][1] == run


def test_delivery_uncertain_never_verifies_or_retries(tmp_path, monkeypatch):
    root, run, receipt = _run(tmp_path, "daily", "DELIVERY_UNCERTAIN")
    receipt.update(stage="delivery", delivery={
        "body_status": "UNCERTAIN", "chart_status": "NOT_SENT",
    })
    _write(run / "run_receipt.json", receipt)
    monkeypatch.setattr(
        ashare_monitor, "_verify_daily",
        lambda *_: pytest.fail("failure path must not verify or retry"),
    )
    result = monitor(root, "daily", DAY)
    assert result["status"] == "DELIVERY_UNCERTAIN"
    assert result["body_status"] == "UNCERTAIN"
    assert result["chart_status"] == "NOT_SENT"


def test_tampered_request_is_rejected(tmp_path):
    root, run, _ = _run(tmp_path, "intraday", "RUNNING")
    request = json.loads((run / "request.json").read_text())
    request["purpose"] = "daily"
    _write(run / "request.json", request)
    assert monitor(root, "intraday", DAY)["status"] == "INVALID_EVIDENCE"


def test_unknown_process_is_fail_closed(tmp_path, monkeypatch):
    root, _, _ = _run(tmp_path, "intraday", "RUNNING")
    monkeypatch.setattr(ashare_monitor, "_process_state", lambda identity: "unknown")
    assert monitor(root, "intraday", DAY)["status"] == "PROCESS_IDENTITY_UNKNOWN"


def test_bundle_path_outside_root_is_rejected(tmp_path, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setenv("CHAN_A_SHARE_MONITOR_TIMEOUT_SECONDS", "5")
    monkeypatch.setattr(ashare_monitor, "_process_state", lambda identity: "alive")
    root, run, _ = _run(tmp_path, "intraday", "RUNNING")
    request = json.loads((run / "request.json").read_text())
    request["bundle_root"] = str(tmp_path / "other")
    raw = json.dumps(request).encode()
    (run / "request.json").write_bytes(raw)
    creation = json.loads((run / "creation.json").read_text())
    creation["request_sha256"] = hashlib.sha256(raw).hexdigest()
    _write(run / "creation.json", creation)
    assert monitor(root, "intraday", DAY)["status"] == "INVALID_EVIDENCE"
