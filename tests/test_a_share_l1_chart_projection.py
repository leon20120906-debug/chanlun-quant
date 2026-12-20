from a_share import run_daily_once as daily
from a_share_scanner import buy_chart_report


def test_l1_notification_and_chart_keep_the_same_level_and_source():
    message = daily.build_six_class_message(
        trade_date="2026-11-19", predictions=[], formal_signals=[],
        summary={"recommendation_level": "L1"},
    )
    assert "5M / L1" in message
    assert "5M / L0" not in message
    event = {
        "symbol": "sh.600000", "side": "buy", "bsp_code": "3B",
        "target_level": "L1", "event_id": "bound-l1",
        "event_time": "2026-11-19 14:55:00", "event_price": 10,
        "confirmation_time": "2026-11-19 14:55:00",
        "fractal_confirmation_time": "2026-11-19 15:00:00",
        "critical_leg": {"native_segment_idx": 9},
        "structural_target": {
            "schema_version": "a_share_l1_structural_target_v1",
            "reference_price": 10, "target_price": 12, "target_space_pct": 20,
            "basis": "三买：L1已确认离开段前高复测参考",
        },
    }
    assert event["structural_target"]["basis"] in daily._event_line(1, event)
    first = {**event, "bsp_code": "1B", "structural_target": {
        **event["structural_target"],
        "selected_evidence": {"kind": "final_center_level", "field": "DD"},
    }}
    assert "L1末中枢DD" in daily._event_line(1, first)
    scan = {
        "recommendation_level": "L1", "formal_signals": [event],
        "results": [{"symbol": event["symbol"], "ok": True, "chart_snapshot": {
            "recommendation_level": "L1", "l1_segments": [{"idx": 1}],
            "l1_centers": [{"zd": 10, "zg": 11}],
        }}],
    }
    payload = buy_chart_report._report_payload(scan, "2026-11-19")
    assert payload["recommendation_level"] == "L1"
    stock = payload["symbols"][0]
    assert stock["events"][0]["target_level"] == "L1"
    assert stock["events"][0]["native_segment_idx"] == 9
    assert stock["events"][0]["confirmation_time"] == "2026-11-19 15:00:00"
    assert stock["chart"]["l1_segments"] == [{"idx": 1}]
    page = buy_chart_report.render_buy_chart_report(trade_date="2026-11-19", scan=scan)
    assert 'id="showL1"' in page
    assert "l1_segments" in page and "l1_centers" in page
