"""Focused local watcher tests; only the expensive structure adapters are mocked."""

from contextlib import ExitStack
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import run_nested_live as cli


@pytest.fixture
def file_shadow_cli(monkeypatch, tmp_path):
    from audit import replay_bsp_online_prefixes as rust_prefixes
    from chan_bsp.online import predictive_observation_view as visible
    from chan_recursive_engine.signals import nested_bsp
    import nested_file_shadow_watch as watch
    import nested_predictive_replay as predictive

    source = tmp_path / "input.json"
    output = tmp_path / "shadow"
    runner = tmp_path / "test-runner"
    runner.write_bytes(b"mock runner identity")
    base = datetime(2026, 1, 1, 9)
    rows = [
        {"time": (base + timedelta(minutes=i)).isoformat(sep=" "),
         "open": 11, "high": 12, "low": 10, "close": 11, "volume": i + 1}
        for i in range(120)
    ]
    calls = []

    def fake_prefixes(*, rows, warmup_count, replay_bars, **_):
        calls.append((warmup_count, replay_bars, list(rows)))
        assert len(rows) == warmup_count + replay_bars
        for n in range(warmup_count, len(rows) + 1):
            bar = rows[n - 1]
            cutoff = cli.kline_close_time(bar, base_level="1M").isoformat(sep=" ")
            yield {"prefix_bar_count": n, "closed_bar_time": cutoff, "l0_revision": "test-l0",
                   "segments": [], "terminal_source": {
                       "schema_version": 1, "as_of_bar_time": bar["time"], "as_of_close_time": cutoff,
                   }}

    def analyze(bundle, *, klines, observed_at, market_time, current_price,
                source_revision, mode, terminal_source, **_):
        assert terminal_source["as_of_bar_time"] == klines[-1]["time"]
        assert terminal_source["as_of_close_time"] == market_time
        nested_bsp._macd_capture.get().update(
            periods=(24, 52, 18), rows=nested_bsp.compute_macd_rows(klines),
        )
        return {"symbol": bundle["symbol"], "observed_at": observed_at, "market_time": market_time,
                "current_price": current_price, "source_revision": source_revision,
                "mode": mode, "quality_blocked": False, "hypotheses": []}

    def build_view(*, closed_klines, market_cutoff, closed_bar_seq, source_revision, **_):
        latest = closed_klines[-1]
        return {
            "as_of_close_time": market_cutoff, "source_revision": source_revision,
            "observations": [], "third_observations": [{
                "opportunity_id": "third-file-test", "bsp_code": "3S", "side": "sell",
                "source_revision": source_revision, "closed_bar_seq": closed_bar_seq,
                "closed_bar_close_time": market_cutoff, "closed_bar_open_time": latest["time"],
                "period_seconds": 60, "close": latest["close"], "histogram": 112 - len(closed_klines),
                "current_extreme_time": latest["time"], "current_extreme_price": 12.0,
                "structure_ok": True, "price_position_ok": True, "fractal_valid": False, "fractal": {},
                "identity": {"return_origin": [closed_klines[0]["time"], 9.0]},
            }],
        }

    monkeypatch.setattr(watch, "iter_l0_prefix_journal", fake_prefixes)
    monkeypatch.setattr(rust_prefixes, "iter_l0_prefix_journal", fake_prefixes)
    monkeypatch.setattr(watch, "sidepath_algorithm_revision", lambda: "test-rules")
    monkeypatch.setattr(cli, "sidepath_algorithm_revision", lambda: "test-rules")
    monkeypatch.setattr(cli, "build_bundle", lambda segments, symbol: ({"symbol": symbol}, {"passed": True}))
    monkeypatch.setattr(cli, "analyze_nested_live", analyze)
    monkeypatch.setattr(predictive, "build_predictive_window_evidence", lambda **_: {"observations": []})
    monkeypatch.setattr(visible, "build_observation_view", build_view)

    def run(*, path=source, out=output, mode=("--watch", "--cycles", "1")):
        monkeypatch.setattr(sys, "argv", [
            "run_nested_live", "--klines", str(path), "--output", str(out), "--rust-bin", str(runner),
            "--warmup-bars", "100", "--predictive-visible-shadow", "--predictive-window", "shadow", *mode,
        ])
        cli.main()

    def write(value):
        source.write_text(json.dumps(value), encoding="utf-8")

    return run, write, rows, output, calls


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_file_shadow_watch_waits_then_keeps_one_fixed_prefix(file_shadow_cli, monkeypatch, tmp_path, capsys):
    import nested_file_shadow_watch as watch

    run, write, rows, output, calls = file_shadow_cli
    rows[103].pop("volume")
    proof_only = [*rows[:104], {"time": rows[104]["time"]}]
    updated_proof = [*rows[:104], {**rows[104], "volume": 999}]
    batch = [*updated_proof, *rows[105:107]]
    gapped = [*batch, rows[111]]
    polls = iter([proof_only, updated_proof, batch, gapped, [*gapped, rows[112]]])
    write(rows[:100])
    monkeypatch.setattr(watch.time, "sleep", lambda _: write(next(polls)))
    run(mode=("--watch", "--cycles", "6"))

    assert [(n, replay) for n, replay, _ in calls] == [(100, 0), (101, 1), (103, 0), (104, 0)]
    assert all(source[0]["time"] == rows[4]["time"] for _, _, source in calls)
    assert len(calls[0][2]) == 100 and calls[0][2][-1]["time"] == rows[103]["time"]
    assert calls[0][2][-1]["volume"] == 0.0
    assert calls[1][2][100]["volume"] == 999
    frames = [_read_json(path) for path in sorted((output / "predictive_window" / "frames").glob("*.json"))]
    assert [f["bar_open_time"] for f in frames] == [rows[i]["time"] for i in [103, 104, 105, 106, 111]]
    assert [f["file_shadow"]["receipt_kind"] for f in frames] == [
        "initial_warmup", "batch_backfill", "batch_backfill", "single_append_observed", "single_append_observed",
    ]
    assert frames[3]["market_cutoff"] == rows[107]["time"]
    assert frames[3]["file_shadow"]["proof_bar_open_time"] == rows[111]["time"]
    assert all(f["execution_allowed"] is False for f in frames)
    progress = output / watch.PROGRESS_NAME
    committed = progress.read_bytes()
    notice, = (output / "predictive_visible_shadow" / "events").glob("*.json")
    event_id = _read_json(notice)["event"]["event_id"]
    notice.unlink()
    capsys.readouterr()
    source = tmp_path / "input.json"
    source.write_text('{"rows":[', encoding="utf-8")
    reasons = ["input_json_not_ready", "input_file_missing"]
    with monkeypatch.context() as patch, ExitStack() as locks:
        def replace_source():
            write([*gapped, {**rows[112], "volume": "not closed"}])
            if sys.platform == "win32":
                import _winapi
                handle = _winapi.CreateFile(
                    str(source), _winapi.GENERIC_READ, 0, _winapi.NULL, _winapi.OPEN_EXISTING, 0, _winapi.NULL,
                )
                locks.callback(_winapi.CloseHandle, handle)
                reasons.append("input_file_sharing_conflict")

        next_poll = iter((source.unlink, replace_source, locks.close))

        def poll_source(_):
            assert progress.read_bytes() == committed and not notice.exists()
            next(next_poll)()

        patch.setattr(watch.time, "sleep", poll_source)
        run()
    log = capsys.readouterr()
    waiting = [json.loads(line) for line in log.out.splitlines()]
    assert [(info["status"], info["reason"]) for info in waiting] == [("waiting", reason) for reason in reasons]
    restored = _read_json(notice)
    assert restored["local_delivery"]["local_message_id"] == event_id
    assert restored["local_delivery"]["historical_delivery_claimed"] is False
    assert "批量补算" in restored["local_delivery"]["message"]
    assert restored["local_delivery"]["recovered"] is True
    assert restored["local_delivery"]["read_at_utc"] == frames[1]["file_shadow"]["read_at_utc"]
    assert restored["local_delivery"]["message"] in log.err
    notice_mtime = notice.stat().st_mtime_ns
    run()
    assert capsys.readouterr().err == ""
    assert notice.stat().st_mtime_ns == notice_mtime
    assert progress.read_bytes() == committed and len(calls) == 4

    other = tmp_path / "other.json"
    other.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="binding_mismatch"):
        run(path=other)
    nonempty = tmp_path / "not-a-watch"
    nonempty.mkdir()
    (nonempty / "unrelated.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(SystemExit):
        run(out=nonempty)
    assert sorted(p.name for p in nonempty.iterdir()) == ["unrelated.txt"]
    write(gapped)  # the final committed bar now lacks its later-row proof
    with pytest.raises(ValueError, match="rolled_back"):
        run()
    write([*gapped[:4], {**gapped[4], "volume": 888}, *gapped[5:], rows[112]])
    with pytest.raises(ValueError, match="ohlcv_changed"):
        run()
    for former_proof, reason in [
        ({"time": rows[112]["time"]}, "numeric open"),
        ({**rows[112], "volume": "NaN"}, "must be finite"),
    ]:
        write([*gapped, former_proof, rows[113]])
        with pytest.raises(ValueError, match=reason):
            run()
    assert progress.read_bytes() == committed and len(calls) == 4


def test_file_shadow_retries_one_intent_after_ledger_commit(file_shadow_cli, monkeypatch, tmp_path, capsys):
    import nested_file_shadow_watch as watch
    import nested_predictive_replay as predictive

    run, write, rows, output, calls = file_shadow_cli
    write(rows[:101])
    run()
    write(rows[:104])
    original = predictive._materialize_visible_notices

    def fail_notice(directory, events, **kwargs):
        if any(event["event_type"] == "FORECAST_SHADOW_NOTICE" for event in events):
            raise OSError("test notice writer failed")
        return original(directory, events, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(predictive, "_materialize_visible_notices", fail_notice)
        with pytest.raises(OSError, match="notice writer failed"):
            run()

    progress_path = output / watch.PROGRESS_NAME
    before = _read_json(progress_path)
    assert before["committed"]["prefix"]["bar_count"] == 100
    assert before["intent"]["prefix"]["bar_count"] == 101
    visible = output / "predictive_visible_shadow"
    ledger = _read_json(visible / "ledger.json")
    event, = [e for e in ledger["events"] if e["event_type"] == "FORECAST_SHADOW_NOTICE"]
    notice = visible / "events" / (event["event_id"] + ".json")
    assert not notice.exists()
    (tmp_path / "input.json").write_text("[", encoding="utf-8")
    with monkeypatch.context() as patch:
        changed = [*rows[:100], {**rows[100], "close": 11.25}, *rows[101:104]]
        patch.setattr(watch.time, "sleep", lambda _: write(changed))
        with pytest.raises(ValueError, match="ohlcv_changed"):
            run()
    assert _read_json(progress_path) == before and not notice.exists()
    write(rows[:104])
    capsys.readouterr()
    run()
    after = _read_json(progress_path)
    assert after["intent"] is None and after["committed"]["prefix"]["bar_count"] == 103
    assert [(n, replay) for n, replay, _ in calls] == [(100, 0), (101, 2), (101, 2)]
    receipt = _read_json(notice)["local_delivery"]
    assert receipt["recovered"] and receipt["receipt_kind"] == "restart_backfill"
    assert receipt["local_message_id"] == event["event_id"]
    assert capsys.readouterr().err.count("补齐先前已记录的影子通知") == 1
    assert [e for e in _read_json(visible / "ledger.json")["events"]
            if e["event_type"] == event["event_type"]] == [event]


def test_fixed_shadow_replay_still_uses_new_output(file_shadow_cli, tmp_path):
    run, write, rows, output, calls = file_shadow_cli
    write(rows[:105])
    run(mode=("--replay-bars", "1"))
    assert [(n, replay, len(visible)) for n, replay, visible in calls] == [(100, 1, 101)]
    assert _read_json(output / "verification.json")["mode"] == "raw_bar_prefix_replay"
    assert (output / "report.html").is_file()
    notice, = (output / "predictive_visible_shadow" / "events").glob("*.json")
    assert "local_delivery" not in _read_json(notice)
    with pytest.raises(SystemExit):
        run(mode=("--replay-bars", "1"))

    csv_path = tmp_path / "proof.csv"
    prefix = f"time,open,high,low,close\n{rows[0]['time']},11,12,10,11\n"
    csv_path.write_text(prefix + f"{rows[1]['time']},,,,\n", encoding="utf-8")
    assert cli.read_klines(csv_path, growing=True) == [
        {**rows[0], "volume": 0.0}, {"time": rows[1]["time"]},
    ]
    with pytest.raises(ValueError):
        cli.read_klines(csv_path)
    for stamp, reason in [
        ("invalid", "invalid kline time"),
        (rows[0]["time"], "strictly increasing"),
        ("2026-01-01 09:00:30", "overlapping 1M"),
    ]:
        csv_path.write_text(prefix + f"{stamp},,,,\n", encoding="utf-8")
        with pytest.raises(ValueError, match=reason):
            cli.read_klines(csv_path, growing=True)
