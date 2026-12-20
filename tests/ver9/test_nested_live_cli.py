from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import run_nested_live as cli


def _shared_publication(root: Path, *, legacy: bool = False) -> Path:
    from mt5_sync_support.fractal_publication import build_fractal_bsp_display

    symbol = "XAUUSD"
    stub = f"{symbol}_KL_TYPE_K_1M"
    directory = root / stub
    directory.mkdir(parents=True)
    generation = "sha256:" + "a" * 64
    (directory / f"{stub}_generation.json").write_text(json.dumps({
        "schema_version": "sidepath_mt5_generation_v1",
        "symbol": symbol,
        "base_level": "1M",
        "revision": generation,
    }), encoding="utf-8")
    formal = [] if legacy else [
        {
            "event_id": "buy", "bsp_code": "1B", "side": "buy",
            "event_time": "2026-11-28 09:00:00", "event_price": 10.0,
            "fractal_confirmation_time": "2026-11-28 09:01:00",
            "evidence_confirmation_time": "2026-11-28 09:02:00",
            "confirmation_time": "2026-11-28 09:02:00",
            "signal_time": "2026-11-28 09:03:00", "signal_price": 10.2,
            "target_level": "L1", "state": "TRIGGERED", "formal_bsp": True,
            "execution_allowed": False,
        },
        {
            "event_id": "sell", "bsp_code": "1S", "side": "sell",
            "event_time": "2026-11-28 10:00:00", "event_price": 11.0,
            "fractal_confirmation_time": "2026-11-28 10:01:00",
            "evidence_confirmation_time": "2026-11-28 10:02:00",
            "confirmation_time": "2026-11-28 10:02:00",
            "signal_time": "2026-11-28 10:03:00", "signal_price": 10.8,
            "target_level": "L1", "state": "TRIGGERED", "formal_bsp": True,
            "execution_allowed": False,
        },
    ]
    near = [] if legacy else [{
        "event_id": "near-buy", "bsp_code": "2B", "side": "buy",
        "event_time": "2026-11-28 10:04:00", "event_price": 10.5,
        "target_level": "L1", "formal_bsp": False, "state": "NEAR",
        "missing_confirmation": ["endpoint_fractal_pending"],
    }]
    if legacy:
        payload = {
            "schema_version": "chan_live_nesting_display_v1",
            "symbol": symbol, "markers": [{"bsp_code": "1B"}],
        }
    else:
        payload = build_fractal_bsp_display(
            markers=formal, near_markers=near, symbol=symbol, base_level="1M",
            source_generation_revision=generation,
        )
    (directory / f"{stub}_fractal_bsp.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )
    return directory


def test_market_adapter_rejects_unordered_nonfinite_and_invalid_ohlc():
    a = {"time": "2026-09-01 09:00:00", "open": 10, "high": 12, "low": 9, "close": 11}
    b = {**a, "time": "2026-09-01 09:01:00"}
    rows = cli.normalize_rows([a, b])
    assert len(cli.select_proven_closed_rows(rows, base_level="1M")) == 1
    for bad in ([b, a], [a, {**b, "close": float("nan")}], [a, {**b, "low": 12}]):
        with pytest.raises(ValueError):
            cli.normalize_rows(bad)


def test_quote_clock_and_symbol_must_match():
    q = {"symbol": "XAUUSD", "price": 100, "market_time": "2026-09-01 09:00:00", "observed_at": "2026-09-01T09:00:00+00:00"}
    _, fresh, age = cli.validate_quote(q, symbol="XAUUSD", observed_at="2026-09-01T09:01:00+00:00", max_age=30)
    assert fresh is False and age == 60
    with pytest.raises(ValueError, match="symbol"):
        cli.validate_quote(q, symbol="OTHER", observed_at="2026-09-01T09:00:01+00:00", max_age=30)
    with pytest.raises(ValueError, match="future"):
        cli.validate_quote(q, symbol="XAUUSD", observed_at="2026-09-01T08:59:00+00:00", max_age=30)


def test_report_embeds_data_without_html_injection(tmp_path):
    from nested_live_report import render_report
    marker = "</script><script>alert(1)</script>"
    f = {"observation": {"symbol": marker, "hypotheses": [], "chart": {}}, "state": {}, "events": []}
    (tmp_path / "frames.jsonl").write_text(json.dumps(f) + "\n", encoding="utf-8")
    report = render_report(tmp_path)
    assert marker not in report
    embedded = report.split('<script id="data" type="application/json">', 1)[1].split('</script>', 1)[0]
    assert json.loads(embedded)["frames"][0]["observation"]["symbol"] == marker


def test_new_receipt_cannot_make_old_quote_fresh_or_hide_future_source():
    observed = "2026-09-22T09:00:01+00:00"
    q = {"symbol": "XAUUSD", "price": 100, "market_time": "2020-01-01 09:00:00", "observed_at": "2026-09-22T09:00:00+00:00"}
    assert cli.validate_quote(q, symbol="XAUUSD", observed_at=observed, max_age=30)[1] is False
    assert cli.validate_quote(q, symbol="XAUUSD", observed_at=observed, max_age=30, broker_offset=0)[1] is False
    q["source_tick_epoch"] = datetime.fromisoformat(observed).timestamp() + 10800
    with pytest.raises(ValueError, match="future"):
        cli.validate_quote(q, symbol="XAUUSD", observed_at=observed, max_age=30)


def test_restart_preserves_complete_frames_and_quarantines_partial_tail(tmp_path):
    frame = json.dumps({"observation": {"symbol": "XAUUSD"}}).encode()
    path = tmp_path / "frames.jsonl"
    path.write_bytes(frame + b"\n" + b'{"observation":')
    cli.recover_frame_tail(tmp_path)
    assert path.read_bytes() == frame + b"\n"
    assert list(tmp_path.glob("frames.incomplete.*.bin"))[0].read_bytes() == b'{"observation":'
    path.write_bytes(frame)
    cli.recover_frame_tail(tmp_path)
    assert path.read_bytes() == frame + b"\n"


def test_slow_analysis_cannot_publish_expired_quote_as_fresh(monkeypatch, tmp_path):
    times = iter([0.0, 31.0])
    monkeypatch.setattr(cli.time, "perf_counter", lambda: next(times))
    monkeypatch.setattr(cli, "analyze_nested_live", lambda *a, **k: {
        "hypotheses": [{"id": "h", "operation_eligible": True}], "quality_blocked": False})
    class Journal:
        def observe(self, value):
            assert value["quality_blocked"]
            assert not value["hypotheses"][0]["operation_eligible"]
            return {"hypotheses": {}}, []
    result, _, _ = cli.observe({}, [], output=tmp_path, journal=Journal(), market_time="2026-09-22 10:00:00",
        price=100, mode="live_observation", revision="r", policy="with_trend",
        freshness={"reason": "quote_and_closed_bar_clock_check", "passed": True,
                   "quote_age_seconds": 1, "closed_bar_lag_seconds": 2, "max_quote_age_seconds": 30},
        contract={"passed": True}, source={})
    assert result["input"]["freshness"]["quote_age_at_output_seconds"] == 32
    assert not result["input"]["freshness"]["passed"]


def test_mt5_live_reader_uses_only_shared_l1_publication_and_keeps_old_journal(tmp_path):
    published = tmp_path / "published"
    output = tmp_path / "output"
    output.mkdir()
    _shared_publication(published)
    (output / "frames.jsonl").write_text("legacy-journal\n", encoding="utf-8")
    (output / "current.json").write_text(
        json.dumps({"observation": {"schema_version": "legacy_nested_live"}}),
        encoding="utf-8",
    )
    (output / "report.html").write_text("legacy report", encoding="utf-8")

    snapshot = cli.load_shared_l1_publication(published, "XAUUSD")
    observation = cli.publish_shared_l1_observation(snapshot, output)

    assert observation["analysis_path"] == "v70_right_edge_live_bsp"
    assert [row["bsp_code"] for row in observation["formal_markers"]] == ["1B", "1S"]
    assert [row["bsp_code"] for row in observation["near_markers"]] == ["2B"]
    assert observation["market_time"] == "2026-11-28 10:04:00"
    assert observation["input"]["polling_does_not_recompute_analysis"] is True
    assert (output / "frames.jsonl").read_text(encoding="utf-8") == "legacy-journal\n"
    assert (output / "frames.shared_l1.jsonl").is_file()
    canonical = json.loads((output / "current.json").read_text(encoding="utf-8"))
    assert canonical["observation"]["schema_version"] == "mt5_shared_l1_live_reader_v1"
    assert json.loads(
        (output / "current.legacy_nested_live.preserved.json").read_text(encoding="utf-8")
    )["observation"]["schema_version"] == "legacy_nested_live"
    assert (
        output / "report.legacy_nested_live.preserved.html"
    ).read_text(encoding="utf-8") == "legacy report"
    rendered = (output / "report.shared_l1.html").read_text(encoding="utf-8")
    assert "统一 L1 发布结果" in rendered
    assert (output / "report.html").read_text(encoding="utf-8") == rendered


def test_mt5_live_reader_rejects_old_parallel_payload_without_fallback(tmp_path):
    published = tmp_path / "published"
    output = tmp_path / "output"
    output.mkdir()
    _shared_publication(published, legacy=True)
    (output / "current.json").write_text(
        json.dumps({"observation": {"formal_markers": [{"event_id": "stale"}]}}),
        encoding="utf-8",
    )

    snapshot = cli.load_shared_l1_publication(published, "XAUUSD")
    cli.publish_shared_l1_observation(snapshot, output)

    assert snapshot["status"] == "unavailable"
    assert snapshot["markers"] == snapshot["near_markers"] == []
    assert snapshot["reason"].startswith("shared_l1_signal_contract_invalid")
    current = json.loads((output / "current.json").read_text(encoding="utf-8"))
    assert current["observation"]["formal_markers"] == []
    assert current["observation"]["near_markers"] == []
