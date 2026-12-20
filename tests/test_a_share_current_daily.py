"""Offline coverage for the scheduled entry. No broker or Telegram network calls."""
from datetime import datetime
import json
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from a_share import current_daily as daily
from a_share import run_current_l0 as entry


def test_daily_switch_has_no_manual_or_partial_mode(monkeypatch):
    calls = []
    monkeypatch.setattr(daily, "launch", lambda root: calls.append(root) or 0)
    assert entry.main(["--daily"]) == 0
    for option in (["--offline"], ["--symbols", "600000"], ["--positions", "x"], ["--output-dir", "other"]):
        with pytest.raises(SystemExit):
            entry.main(["--daily", *option])
    assert calls == [ROOT]


def test_holiday_and_duplicate_never_start_a_worker(tmp_path, monkeypatch):
    calendar = tmp_path / daily.CALENDAR
    calendar.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / daily.CALENDAR, calendar)
    starts = []
    monkeypatch.setattr(daily, "build_bundle", lambda **kw: dict(
        bundle_root=str(tmp_path), bundle_id="sample", manifest_path=str(tmp_path/"manifest.json")))
    monkeypatch.setattr(daily, "_launch_via_wmi",
        lambda args, cwd: starts.append((args,cwd)) or {"process_id": 42})
    monkeypatch.setattr(daily, "process_identity", lambda pid: {
        "identity_verified": True, "alive": True, "pid": pid, "process_start_marker": "sample"})
    monkeypatch.setattr(daily, "_clock", lambda: datetime(2026,12,13,16))
    assert daily.launch(tmp_path) == 0 and not starts
    monkeypatch.setattr(daily, "_clock", lambda: datetime(2026,12,14,15,59))
    assert daily.launch(tmp_path) != 0 and not starts
    monkeypatch.setattr(daily, "_clock", lambda: datetime(2026,12,14,16))
    assert daily.launch(tmp_path) == daily.launch(tmp_path) == 0
    assert len(starts) == 1 and "current_daily.py" in starts[0][0][-2]
    folder = starts[0][1]
    created = json.loads((folder/"creation.json").read_text(encoding="utf8"))
    assert created["request_sha256"] == daily.sha256_file(folder / "request.json")


def test_close_gate_keeps_partial_coverage_and_excludes_invalid_rows():
    at = datetime(2026,12,11,15)
    row = dict(symbol="sh.600000", name="股票甲", status="NO_CURRENT_SIGNAL",
               as_of_time=str(at), sell_enabled=False, recommendation=None)
    bad = dict(symbol="sz.000001",status="FAILED",recommendation=None)
    symbols = [row["symbol"],bad["symbol"]]
    result = daily._combine([row,bad], symbols, at)
    assert result["failure_count"] == result["success_count"] == 1
    assert not result["recommendations"]
    for rows in ([row,row], [bad], [dict(row,sell_enabled=True),bad],
                 [dict(row,as_of_time="2026-12-11 14:55:00"),bad],
                 [dict(row,status="TRIGGERED",recommendation={"side":"sell"}),bad],
                 [dict(row,status="NO_CURRENT_SIGNAL",recommendation={"side":"buy"}),bad]):
        with pytest.raises(ValueError):
            daily._combine(rows,symbols,at)
    with pytest.raises(ValueError):
        daily._combine([bad],[bad["symbol"]],at)


def test_close_uses_the_current_stock_confirmation_not_the_auxiliary_lines():
    at = datetime(2026, 12, 15, 15)
    evidence = dict(confirmed=True, price_extended=True, strict=False)
    pick = dict(side="buy", target_level="L0", confirmation_time=str(at),
                bsp_code="2B", internal_divergence=evidence, chart={"legs": [1]})
    row = dict(symbol="sh.600000", name="股票甲", status="TRIGGERED",
               as_of_time=str(at), sell_enabled=False, recommendation=pick)
    assert len(daily._combine([row], [row["symbol"]], at)["recommendations"]) == 1
    for flag in ("confirmed", "price_extended"):
        with pytest.raises(ValueError, match="unverified_current_buy"):
            bad = dict(row, recommendation=dict(pick, internal_divergence={**evidence, flag: False, "strict": True}))
            daily._combine([bad], [row["symbol"]], at)
