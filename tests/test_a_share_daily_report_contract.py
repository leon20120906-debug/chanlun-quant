from __future__ import annotations

import csv
import json
import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from _paths import add_project_paths  # noqa: E402

add_project_paths()

from chan_recursive_engine.a_share.models import BUY_TYPE_FIRST_BUY, BuyPointCandidate  # noqa: E402
from chan_recursive_engine.a_share.report import write_daily_reports  # noqa: E402


def _candidate() -> BuyPointCandidate:
    return BuyPointCandidate(
        symbol="sh.600000",
        name="浦发银行",
        buy_type=BUY_TYPE_FIRST_BUY,
        priority=1,
        status="triggered",
        anchor_time="2026-06-04 14:55:00",
        anchor_price=10.0,
        latest_price=10.2,
        entry_zone_low=10.1,
        entry_zone_high=10.3,
        invalid_price=9.8,
        target_reference=10.8,
        l2_direction="up",
        l1_structure="test",
        l0_confirmation="l0_macd_confirmed",
        reason="fixture",
        score=88.0,
        entry_action="enter",
        entry_label="进",
        signal_bucket="enter",
    )


def test_daily_reports_include_generated_at_and_keep_chinese(tmp_path):
    files = write_daily_reports(
        candidates=[_candidate()],
        results=[],
        output_dir=tmp_path,
        trade_date="2026-06-04",
        meta={"base_level": "5M"},
    )

    payload = json.loads(Path(files["json"]).read_text(encoding="utf-8"))
    assert payload["candidates"][0]["name"] == "浦发银行"
    assert payload["candidates"][0]["buy_label"] == "一买"
    assert payload["candidates"][0]["generated_at"] == payload["generated_at"]

    with Path(files["csv"]).open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["name"] == "浦发银行"
    assert rows[0]["buy_label"] == "一买"
    assert rows[0]["generated_at"] == payload["generated_at"]

    html = Path(files["html"]).read_text(encoding="utf-8")
    assert "沪深每日买点候选 2026-06-04" in html
    assert "候选+风控，不是确定性预测" in html
