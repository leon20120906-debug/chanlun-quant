from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
for source in (ROOT, ROOT / "delivery/src", ROOT / "rust_core/src"):
    sys.path.insert(0, str(source))

from a_share_scanner.workbench_report import display_events, render_stock_report
web = __import__("importlib").import_module("delivery.web.app")


def test_project_workbench_stops_before_scanning_or_serving_saved_charts(monkeypatch):
    assert web.load_workbench_config(web.CONFIG_PATH)["analysis_enabled"] is False
    calls = []
    monkeypatch.setattr(web, "run_workbench_scan", lambda *args, **kwargs: calls.append(args))

    async def exercise():
        transport = httpx.ASGITransport(app=web.app, client=("127.0.0.1", 5000))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            assert (await client.post("/api/scan", json={})).status_code == 410
            assert (await client.get("/stock/sh.600000")).status_code == 410
    asyncio.run(exercise())
    assert not calls


def test_official_workbench_render_and_web(tmp_path, monkeypatch):
    # Reuse the real online-event fixture so geometry and confirmation semantics
    # match the existing BSP schema, instead of inventing a UI-only event format.
    spec = importlib.util.spec_from_file_location("online_fixture", ROOT / "rust_core/tests/test_bsp_online_orchestrator.py")
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    event = fixture._event(state="TRIGGERED", confirmed_at="2026-01-01 09:10:00")
    signal = {"signal_id": "signal-1", "event_id": event["event_id"], "event_revision": event["event_revision"],
              "signal_time": "2026-01-01 09:15:00", "decision_cutoff_time": "2026-01-01 09:15:00",
              "anchor_time": event["event_time"], "bsp_code": "3B", "target_level": "L1"}
    snapshot = {"symbol": "sh.600000", "name": "</script><script>alert(1)</script>", "ok": True,
                "mode": "replay", "event_bundle": {"events": [event]},
                "online": {"replay": True, "confirmed": [signal], "snapshot": {"outbox": [signal]}}}
    snapshot["event_bundle"]["historical_morphology_events"] = [event]
    assert display_events(snapshot) == []
    snapshot["mode"] = "live"
    snapshot["online"]["replay"] = False
    signal["event"] = event
    current, = display_events(snapshot)
    assert current["display_bucket"] == "当下确认"
    assert current["display_event_time"] == event["event_time"]
    assert current["display_confirm_time"] == "2026-01-01 09:15:00"
    assert current["display_price"] == 100.0
    snapshot["online"]["confirmed"] = []
    assert display_events(snapshot) == []
    rendered = render_stock_report(snapshot)
    assert "historical_morphology_events" not in rendered and "signal-1" not in rendered
    assert "</script><script>alert(1)</script>" not in rendered
    assert "\\u003c/script\\u003e" in rendered
    stock = tmp_path / "stocks/sh_600000"
    stock.mkdir(parents=True)
    (stock / "report.html").write_text(rendered, encoding="utf-8")
    (stock / "latest.json").write_text(json.dumps(snapshot), encoding="utf-8")
    monkeypatch.setattr(web, "load_workbench_config", lambda path: {"output_root": str(tmp_path), "watchlist": ["sh.600000"]})
    calls = []
    monkeypatch.setattr(web, "run_workbench_scan", lambda symbols, config, **kwargs: calls.append((symbols, kwargs)) or {"success_count": 1, "failure_count": 0})

    class ImmediateThread:
        def __init__(self, target, args, daemon):
            self.target, self.args = target, args
        def start(self):
            self.target(*self.args)
    monkeypatch.setattr(web.threading, "Thread", ImmediateThread)
    monkeypatch.setattr(web, "_scan_state", {"running": False, "complete": False, "error": ""})

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web.app, client=("127.0.0.1", 5000)), base_url="http://127.0.0.1") as client:
            assert (await client.get("/health")).json()["rule"] == web.RULE_VERSION
            assert web.RULE_VERSION in (await client.get("/")).text
            assert (await client.get("/stock/sh.600000")).status_code == 200
            assert (await client.get("/api/stock/sh.600000")).json()["symbol"] == "sh.600000"
            assert (await client.get("/api/stock/invalid")).status_code == 400
            assert (await client.post("/api/scan", json={"refresh": False})).status_code == 202
            assert (await client.get("/api/scan/status")).json()["complete"] is True
            assert calls == [(["sh.600000"], {"refresh": False, "mode": "snapshot"})]
            assert (await client.post("/api/scan", json={"symbols": ["../secret"]})).status_code == 400
            assert (await client.post("/api/scan", json={}, headers={"sec-fetch-site": "cross-site"})).status_code == 403
    asyncio.run(exercise())
