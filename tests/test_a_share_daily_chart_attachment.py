from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from a_share import run_daily_once as daily


def test_body_sent_chart_pending_resumes_without_body_resend(tmp_path, monkeypatch):
    checkpoint = tmp_path / "original_run_receipt.json"
    pending = tmp_path / "pending_buy_chart.json"
    last_run = tmp_path / "last_run.json"
    latest_success = tmp_path / "latest_success.json"
    latest_success.write_text('{"run_id":"older-success"}', encoding="utf-8")
    old_success = latest_success.read_bytes()
    source = {
        "run_id": "body-run", "trade_date": "2026-11-11",
        "status": "SUCCEEDED", "run_revision_id": "revision",
        "delivery": {"status": "SENT", "receipt_keys": ["signed-body"]},
        "reports": {"daily_buy_charts_html": {"path": "chart.html", "sha256": "chart-sha"}},
        "notification_scope": {"bsp_codes": ["1B", "2B", "3B"]},
    }
    args = SimpleNamespace(state_root=tmp_path, telegram_config=tmp_path / "telegram.json")
    attempts = []

    def deliver(*, receipt, args):
        state = json.loads(pending.read_text(encoding="utf-8"))
        stored = json.loads(checkpoint.read_text(encoding="utf-8"))
        assert state["status"] == "ATTACHMENT_PENDING"
        assert state["source_receipt_path"] == str(checkpoint.resolve())
        assert stored["delivery"]["status"] == "SENT"
        attempts.append(receipt["run_id"])
        return {"status": "UNCERTAIN" if len(attempts) == 1 else "SENT", "message_id": 99}

    def body_send_forbidden(**kwargs):
        raise AssertionError("a chart recovery must not send the body")

    monkeypatch.setattr(daily, "_deliver_buy_chart_attachment", deliver)
    monkeypatch.setattr(daily, "_deliver_message", body_send_forbidden)
    incomplete, code = daily._complete_chart_attachment(
        args=args, receipt=source, checkpoint_path=checkpoint, pending_path=pending,
    )
    assert code == 4 and incomplete["status"] == "DELIVERY_UNCERTAIN"
    assert latest_success.read_bytes() == old_success
    code = daily._resume_chart_report(
        args=args, source=incomplete, checkpoint_path=checkpoint, pending_path=pending,
        base_receipt={"run_id": "recovery-run", "trade_date": "2026-11-11"},
        run_receipt=tmp_path / "recovery_receipt.json", last_run=last_run,
        latest_success=latest_success,
    )
    assert code == 0 and attempts == ["body-run", "body-run"]
    completed = json.loads(latest_success.read_text(encoding="utf-8"))
    assert completed["status"] == "SUCCEEDED"
    assert completed["delivery"]["status"] == "SENT"
    assert completed["buy_chart_delivery"]["status"] == "SENT"
    wrapper = json.loads(last_run.read_text(encoding="utf-8"))
    assert wrapper["status"] == "ALREADY_SENT"
    assert wrapper["prior_run_id"] == "body-run"
    assert json.loads(pending.read_text(encoding="utf-8"))["status"] == "RESOLVED"


def test_delivery_persist_error_keeps_body_and_checkpoint_without_failure_alert(tmp_path, monkeypatch):
    checkpoint = tmp_path / "delivery_checkpoint.json"
    source = {
        "run_id": "body-run", "trade_date": "2026-11-11",
        "delivery": {"status": "SENT", "receipt_keys": ["signed-body"]},
        "message": {"path": "body.html", "sha256": "body-sha"},
        "reports": {"daily_buy_charts_html": {"path": "chart.html", "sha256": "chart-sha"}},
        "buy_chart_delivery": {"status": "PENDING"},
    }
    checkpoint.write_text(json.dumps(source), encoding="utf-8")
    original = checkpoint.read_bytes()
    run_receipt = tmp_path / "run_receipt.json"

    def interrupted(args):
        args._daily_once_failure_context = {
            "base_receipt": {"run_id": "body-run", "trade_date": "2026-11-11"},
            "run_receipt": str(run_receipt), "last_run": str(tmp_path / "last_run.json"),
            "alert_ready": False, "delivery_checkpoint_path": str(checkpoint),
        }
        raise OSError("simulated pending pointer write failure")

    def failure_alert_forbidden(**kwargs):
        raise AssertionError("delivery persistence failure must not issue a scan-failed alert")

    monkeypatch.setattr(daily, "run_once", interrupted)
    monkeypatch.setattr(daily, "_finish_failure", failure_alert_forbidden)
    assert daily.main([]) == 4
    receipt = json.loads(run_receipt.read_text(encoding="utf-8"))
    assert receipt["status"] == "DELIVERY_UNCERTAIN"
    assert receipt["delivery"] == source["delivery"]
    assert receipt["message"] == source["message"]
    assert receipt["reports"] == source["reports"]
    assert receipt["buy_chart_delivery"] == source["buy_chart_delivery"]
    assert checkpoint.read_bytes() == original
