from __future__ import annotations

import json
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
for source in (REPO_ROOT / "delivery" / "src", REPO_ROOT / "rust_core" / "src"):
    while str(source) in sys.path:
        sys.path.remove(str(source))
    sys.path.insert(0, str(source))

from a_share_scanner.report import write_daily_reports
from mt5_sync_support.fractal_publication import (
    build_fractal_bsp_display,
    validate_fractal_bsp_display,
)


GENERATION = "sha256:" + "6" * 64
SIX_CODES = ("1B", "1S", "2B", "2S", "3B", "3S")


def _signal(code: str, *, rank: int) -> dict:
    side = "buy" if code.endswith("B") else "sell"
    return {
        "rank": rank,
        "event_id": f"six-{code}",
        "symbol": f"sh.60000{rank}",
        "name": f"样本{code}",
        "target_level": "L1",
        "side": side,
        "side_label": "买入" if side == "buy" else "卖出",
        "bsp_code": code,
        "bsp_label": {"1": "一", "2": "二", "3": "三"}[code[0]] + ("买" if side == "buy" else "卖"),
        "candidate_bucket": "confirmed",
        "candidate_bucket_label": "分型触发买卖点",
        "analysis_lane": "causal",
        "analysis_state": "SIGNAL_CONFIRMED",
        "signal_kind": "divergence_fractal",
        "signal_confirmed": True,
        "signal_time": "2026-10-20 10:10:00",
        "signal_price": 10.1 + rank,
        "fractal_confirmation_time": "2026-10-20 10:10:00",
        "evidence_confirmation_time": "2026-10-20 10:10:00",
        "confirmation_time": "2026-10-20 10:10:00",
        "event_time": "2026-10-20 10:05:00",
        "event_price": 10.0 + rank,
        "state": "TRIGGERED",
        "formal_bsp": True,
        "formal_completion": False,
        "execution_allowed": False,
        "invalidation": {"price": 10.0 + rank},
        "signal_evidence": {"verified": True, "evidence_revision": f"proof-{code}"},
    }


def test_mt5_contract_accepts_all_six_codes_with_fixed_sides() -> None:
    markers = [_signal(code, rank=index + 1) for index, code in enumerate(SIX_CODES)]
    payload = build_fractal_bsp_display(
        markers=markers,
        symbol="XAUUSD",
        base_level="1M",
        source_generation_revision=GENERATION,
    )
    assert validate_fractal_bsp_display(
        payload, GENERATION, expected_symbol="XAUUSD", expected_base_level="1M"
    ) == []
    assert [(row["bsp_code"], row["side"]) for row in payload["markers"]] == [
        ("1B", "buy"), ("1S", "sell"), ("2B", "buy"),
        ("2S", "sell"), ("3B", "buy"), ("3S", "sell"),
    ]


def test_stock_report_exports_all_six_without_changing_daily_buy_selection(tmp_path: Path) -> None:
    signals = [_signal(code, rank=index + 1) for index, code in enumerate(SIX_CODES)]
    daily = [row for row in signals if row["bsp_code"] in {"1B", "3B"}]
    sells = [row for row in signals if row["side"] == "sell"]
    paths = write_daily_reports(
        scan={
            "recommendation_level": "L0",
            "include_bsp_codes": ["1B", "3B"],
            "candidates": daily,
            "formal_signals": signals,
            "sell_signals": sells,
            "results": [],
        },
        output_dir=tmp_path,
        trade_date="2026-10-20",
    )
    main = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    all_six = json.loads(Path(paths["formal_signals_json"]).read_text(encoding="utf-8"))
    assert [row["bsp_code"] for row in main["candidates"]] == ["1B", "3B"]
    assert [row["bsp_code"] for row in all_six["signals"]] == list(SIX_CODES)
    assert set(paths) >= {"formal_signals_json", "formal_signals_csv", "formal_signals_html"}
    rendered = Path(paths["formal_signals_html"]).read_text(encoding="utf-8")
    assert all(label in rendered for label in ("一买", "一卖", "二买", "二卖", "三买", "三卖"))
    assert all(label in rendered for label in ("首次发出", "信号价", "分型确认"))
    assert 'font-family: "KaiTi"' in rendered
    assert 'font-family: "Times New Roman"' in rendered


def test_mql_display_contains_all_six_labels_and_side_driven_arrows() -> None:
    source = (REPO_ROOT / "delivery" / "mql" / "ChanFractalBsp.mqh").read_text(
        encoding="utf-8"
    )
    for code, label in zip(SIX_CODES, ("一买", "一卖", "二买", "二卖", "三买", "三卖")):
        assert f'code == "{code}"' in source
        assert label in source
    assert "bool isBuy" in source
    assert 'GetJsonValue(json, "analysis_path") != "v70_right_edge_live_bsp"' in source
    assert 'GetJsonValue(row, "target_level")' in source


def test_standalone_mql_binds_signal_to_generation_and_legacy_filename() -> None:
    source = (REPO_ROOT / "delivery" / "mql" / "DrawChanBspChart.mq5").read_text(
        encoding="utf-8"
    )
    assert '"sidepath_mt5_generation_v1"' in source
    assert 'StringReplace(filename, "_bsp_chart.json", "_fractal_bsp.json")' in source
    assert 'StringReplace(generationFile, "_fractal_bsp.json", "_generation.json")' in source
    assert 'source_generation_revision") != generationRevision' in source
    assert "generationBefore != generationAfterRead" in source
    assert "generationAfterDraw != generationBefore" in source
    assert 'ChanGetJsonValue(jsonAfterDraw, "revision")' in source
