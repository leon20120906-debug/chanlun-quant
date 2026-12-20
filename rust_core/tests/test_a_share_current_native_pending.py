"""Real Rust 5M tail: observed first, independent departure, first return."""
from datetime import datetime, timedelta
from pathlib import Path

from a_share_scanner.current_l0 import _evaluate_native
from mt5_sync_support.runtime import run_rust_l0


ROOT = Path(__file__).resolve().parents[2]


def _bars():
    knots = [
        150,130,142,125,138,115,130,110,126,100,120,105,118,95,112,102,
        115,90,108,98,110,85,105,95,108,80,100,90,102,75,98,88,104,82,
        110,92,115,96,120,100,125,105,130,108,135,112,140,115,145,118,
        150,120,148,122,146,124,144,126,142,128,140,130,136,115,122,118,
        125,119,128,
    ]
    values = []
    for left, right in zip(knots, knots[1:]):
        values.extend(left+(right-left)*step/5 for step in range(5))
    values.append(128.0)
    for target, count in ((118.5,25),(120,3),(118,8),(119,2),(117.5,4),(118.5,2)):
        start = values[-1]
        values.extend(start+(target-start)*step/count for step in range(1,count+1))
    begin = datetime(2026,1,1,9,30)
    return [
        dict(time=str(begin+timedelta(minutes=5*i)), open=value, high=value,
             low=value, close=value, volume=100)
        for i,value in enumerate(values)
    ]


def test_real_rust_pending_tail_emits_only_revocable_current_candidate(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    bars = _bars()
    native = run_rust_l0(
        bars, tmp_path/"native.csv",
        str(ROOT/"rust_core/target/release/seg_runner.exe"), "5M", 300,
        reconcile_stale_segments=True,
    )
    segments = native["terminal_source"]["segments"]
    first, departure, returned, counterturn = segments[-4:]
    assert first["is_sure"] is departure["is_sure"] is True
    assert returned["is_sure"] is counterturn["is_sure"] is False
    assert len(departure["constituent_stroke_indices"]) == 5
    assert len(returned["constituent_stroke_indices"]) == 5
    anchor = dict(
        source="live_l0_first_trigger", leg_start=first["t1"], leg_end=first["t2"],
        direction="down", start_price=first["p1"], price=first["p2"],
        observed_at=departure["t1"],
    )
    result = _evaluate_native(
        symbol="EXAMPLE", rows=bars, native_payload=native, anchors={"1B":anchor})
    assert result["recommendation"] is None
    candidate = result["current_sublevel_candidate"]
    assert candidate["bsp_code"] == "2B" and candidate["price"] == 117.5
    assert candidate["formal_bsp"] is False and candidate["revocable"] is True
    assert candidate["source_spans"]["departure_strokes"] == departure["constituent_stroke_indices"]
    assert candidate["source_spans"]["return_strokes"] == returned["constituent_stroke_indices"]
    assert candidate["sublevel_return"]["divergence_confirmed"] is True
    assert result["current_walk"]["pending_segment_count"] == 3
