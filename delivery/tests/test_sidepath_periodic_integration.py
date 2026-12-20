from __future__ import annotations

from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_periodic_sync_runs_authoritative_sidepath_inside_each_symbol_job() -> None:
    periodic = (
        REPO_ROOT
        / "rust_core"
        / "scripts"
        / "run_mt5_periodic_sync.py"
    ).read_text(encoding="utf-8-sig")
    engine = (
        REPO_ROOT
        / "rust_core"
        / "src"
        / "mt5_sync_engine.py"
    ).read_text(encoding="utf-8-sig")
    adapter = (
        REPO_ROOT
        / "rust_core"
        / "src"
        / "mt5_sync_support"
        / "higher_level.py"
    ).read_text(encoding="utf-8-sig")

    assert "higher_level_engine=higher_level_engine" in periodic
    assert '"execution": "inside_each_symbol_job"' in periodic
    assert "authoritative sidepath failed" in periodic
    assert 'if higher_level_engine == "sidepath"' in engine
    assert "run_sidepath_high_level(" in engine
    assert "publish_official_same_level_bundle(" in adapter
    assert "sidepath contract validation failed" in adapter


def test_legacy_mt5_bsp_and_ea_readers_are_hard_disconnected() -> None:
    release_root = Path(__file__).resolve().parents[1] / "mql"
    for name in (
        "DrawChanLinesv1.mq5",
        "DrawChanLinesv1_v2.mq5",
        "DrawChanLinesv1_v3.mq5",
        "DrawChanSidepathL0L4.mq5",
    ):
        source = (release_root / name).read_text(encoding="utf-8-sig")
        for retired in ("ShowBspSignals", "_bsp_flow.json", "DrawBspSignalsFromJson",
                        "DrawBspRecentCaseObjects", "BspDisplayCaseCount"):
            assert retired not in source, (name, retired)

    for name in ("DrawChanBspSignals.mq5","DrawChanSignals.mq5","DrawChanEaSignal.mq5"):
        assert not (release_root / name).exists()

    ea = (release_root / "ChanAutoTraderEA.mq5").read_text(encoding="utf-8-sig")
    assert "const bool OfficialBspMt5BridgeEnabled = false" in ea
    assert "if(!OfficialBspMt5BridgeEnabled)" in ea
    for retired in ("UseBspFlowFallback", "_bsp_flow.json", "ParseBspFlowJson", "recent_cases"):
        assert retired not in ea
