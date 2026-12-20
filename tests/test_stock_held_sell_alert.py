from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths  # noqa: E402

add_project_paths()

from a_share import run_daily_supervised as supervisor  # noqa: E402
from a_share_scanner import l1_daily_signals  # noqa: E402
from a_share_scanner.l1_daily_signals import (  # noqa: E402
    build_l1_daily_signal_bundle,
    l1_formal_candidate_verified,
)
from a_share_scanner.position_ledger import (  # noqa: E402
    attach_holding_evidence,
    filter_publishable_candidates,
    held_sell_candidate_verified,
    load_position_ledger,
)
from a_share_scanner.report import write_daily_reports  # noqa: E402
from a_share_scanner import scanner, workbench  # noqa: E402
from a_share_scanner.workbench_notifications import (  # noqa: E402
    dispatch_live_notifications,
    windows_toast_notifier,
)
from a_share_scanner.workbench_endpoint_warning import (  # noqa: E402
    detect_workbench_endpoint_warning,
)
from a_share_scanner.workbench_report import display_events  # noqa: E402
from chan_bsp.events import bsp_event_revision  # noqa: E402
from test_shared_l1_confirmation import _case  # noqa: E402


def _recommendation_module():
    path = ROOT / "scripts/a_share/run_daily_recommendation.py"
    spec = importlib.util.spec_from_file_location("held_sell_recommendation", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _daily_once_module():
    path = ROOT / "scripts/a_share/run_daily_once.py"
    spec = importlib.util.spec_from_file_location("held_sell_daily_once", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sell_candidate(monkeypatch: pytest.MonkeyPatch) -> dict:
    event, bundle, rust_payload, rows = _case(monkeypatch, side="sell")
    event["symbol"] = "sh.600566"
    event["analysis_lane"] = "current_growth"
    event["event_revision"] = bsp_event_revision(event)
    projected = build_l1_daily_signal_bundle(
        event_bundle={"events": [event]},
        bundle=bundle,
        rust_payload=rust_payload,
        klines=rows,
        reference_price=rows[-1]["close"],
        reference_time=rows[-1]["time"],
    )
    assert projected["diagnostics"]["original_buy_event_count"] == 0
    assert projected["diagnostics"]["original_sell_event_count"] == 1
    assert projected["prediction_signals"] == []
    assert len(projected["formal_signals"]) == 1
    candidate = projected["formal_signals"][0]
    assert candidate["side"] == "sell"
    assert candidate["bsp_code"] == "1S"
    assert candidate["target_status"] == "UNAVAILABLE"
    assert candidate["target_unavailable_reason"] == "HOLDING_EXIT_SIGNAL_NO_FORWARD_TARGET"
    assert l1_formal_candidate_verified(candidate, bundle=bundle)
    return candidate


def _ledger(path: Path, candidate: dict, *, sellable: float, opened_at: str) -> Path:
    payload = {
        "schema_version": "a_share_position_ledger_v1",
        "as_of": candidate["confirmation_time"],
        "positions": [
            {
                "position_id": "broker-position-1",
                "symbol": "600566.SH",
                "opened_at": opened_at,
                "quantity": 100,
                "sold_quantity": 0,
                "sellable_quantity": sellable,
            }
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def held_exit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[dict, Path]:
    sell = _sell_candidate(monkeypatch)
    confirmation = datetime.fromisoformat(sell["confirmation_time"])
    sell.update(
        signal_id="sell-fixture",
        signal_time=(confirmation + timedelta(minutes=1)).isoformat(sep=" "),
    )
    path = _ledger(
        tmp_path / "held.json", sell, sellable=100, opened_at="2026-11-16 14:55:00",
    )
    proof_ledger = json.loads(path.read_text(encoding="utf-8"))
    proof_ledger["valid_until"] = sell["signal_time"]
    path.write_text(json.dumps(proof_ledger), encoding="utf-8")
    held = attach_holding_evidence(sell, load_position_ledger(path))
    assert held is not None and held_sell_candidate_verified(held)
    return held, path


def _buy_notice(clock: str) -> dict:
    return {
        "symbol": "sh.600000", "name": "买点样本",
        "side": "buy", "bsp_code": "1B", "candidate_bucket": "confirmed",
        "target_level": "L1", "analysis_lane": "current_growth",
        "signal_id": "buy-fixture", "event_id": "buy-event", "event_revision": "buy-revision",
        "signal_time": clock,
    }


def _refresh_holding(path: Path, as_of: datetime, *, empty: bool = False, **changes) -> None:
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload.pop("valid_until", None)
    payload["as_of"] = as_of.isoformat(sep=" ")
    payload["positions"] = [] if empty else [{**payload["positions"][0], **changes}]
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_l1_sell_is_analyzed_but_only_preexisting_sellable_holding_is_publishable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    candidate = _sell_candidate(monkeypatch)

    empty = load_position_ledger(None)
    published, audit = filter_publishable_candidates([candidate], empty)
    assert published == []
    assert audit["analyzed_sell_count"] == 1
    assert audit["held_sell_count"] == 0

    same_time = _ledger(
        tmp_path / "same-time.json",
        candidate,
        sellable=100,
        opened_at=candidate["confirmation_time"],
    )
    published, _ = filter_publishable_candidates(
        [candidate], load_position_ledger(same_time)
    )
    assert published == []

    t_plus_one_blocked = _ledger(
        tmp_path / "not-sellable.json",
        candidate,
        sellable=0,
        opened_at="2026-11-17 09:00:00",
    )
    published, _ = filter_publishable_candidates(
        [candidate], load_position_ledger(t_plus_one_blocked)
    )
    assert published == []

    held_path = _ledger(
        tmp_path / "held.json",
        candidate,
        sellable=100,
        opened_at="2026-11-16 14:55:00",
    )
    published, audit = filter_publishable_candidates(
        [candidate], load_position_ledger(held_path)
    )
    assert len(published) == 1
    held = published[0]
    assert held_sell_candidate_verified(held)
    assert held["holding_evidence"]["sellable_quantity"] == 100
    assert audit["held_sell_count"] == 1

    tampered = dict(held)
    tampered["holding_evidence"] = dict(held["holding_evidence"])
    tampered["holding_evidence"]["sellable_quantity"] = 1000
    assert not held_sell_candidate_verified(tampered)


def test_holding_snapshot_cannot_backfill_future_sellability_and_can_cover_intraday(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    candidate = _sell_candidate(monkeypatch)
    confirmed = datetime.fromisoformat(candidate["confirmation_time"])
    opened = confirmed - timedelta(days=1)

    future_path = tmp_path / "future-snapshot.json"
    future_path.write_text(json.dumps({
        "schema_version": "a_share_position_ledger_v1",
        "as_of": (confirmed + timedelta(days=2)).isoformat(sep=" "),
        "positions": [{
            "position_id": "future-snapshot",
            "symbol": candidate["symbol"],
            "opened_at": opened.isoformat(sep=" "),
            "quantity": 100,
            "sold_quantity": 0,
            "sellable_quantity": 100,
        }],
    }, ensure_ascii=False), encoding="utf-8")
    published, _ = filter_publishable_candidates(
        [candidate], load_position_ledger(future_path)
    )
    assert published == []

    valid_from = confirmed - timedelta(minutes=30)
    valid_until = confirmed + timedelta(hours=5)
    intraday_path = tmp_path / "intraday-snapshot.json"
    intraday_path.write_text(json.dumps({
        "schema_version": "a_share_position_ledger_v1",
        "as_of": valid_from.isoformat(sep=" "),
        "valid_from": valid_from.isoformat(sep=" "),
        "valid_until": valid_until.isoformat(sep=" "),
        "positions": [{
            "position_id": "morning-confirmed-holding",
            "symbol": candidate["symbol"],
            "opened_at": opened.isoformat(sep=" "),
            "quantity": 100,
            "sold_quantity": 0,
            "sellable_quantity": 100,
        }],
    }, ensure_ascii=False), encoding="utf-8")
    current = {
        **candidate,
        "snapshot_evaluated_at": (confirmed + timedelta(minutes=5)).isoformat(sep=" "),
    }
    published, _ = filter_publishable_candidates(
        [current], load_position_ledger(intraday_path)
    )
    assert len(published) == 1
    assert held_sell_candidate_verified(published[0])
    assert published[0]["holding_evidence"]["ledger_valid_from"] == valid_from.isoformat(sep=" ")
    assert published[0]["holding_evidence"]["ledger_valid_until"] == valid_until.isoformat(sep=" ")

    after_expiry = {
        **candidate,
        "snapshot_evaluated_at": (valid_until + timedelta(seconds=1)).isoformat(sep=" "),
    }
    published, _ = filter_publishable_candidates(
        [after_expiry], load_position_ledger(intraday_path)
    )
    assert published == []


def test_report_and_generic_message_cannot_publish_unheld_sell(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    candidate = _sell_candidate(monkeypatch)
    held_path = _ledger(
        tmp_path / "held.json",
        candidate,
        sellable=100,
        opened_at="2026-11-16 14:55:00",
    )
    held = attach_holding_evidence(candidate, load_position_ledger(held_path))
    assert held is not None and held_sell_candidate_verified(held)

    common = {
        "official_engine": "sidepath_same_level",
        "bsp_rules_revision": "fixture",
        "recommendation_level": "L1",
        "include_bsp_codes": ["1S"],
        "results": [],
        "prediction_signals": [],
    }
    naked_paths = write_daily_reports(
        scan={
            **common,
            "candidates": [candidate],
            "formal_signals": [candidate],
            "sell_signals": [candidate],
        },
        output_dir=tmp_path / "naked-report",
        trade_date="2026-11-17",
    )
    naked = json.loads(Path(naked_paths["sell_json"]).read_text(encoding="utf-8"))
    assert naked["signals"] == []

    held_paths = write_daily_reports(
        scan={
            **common,
            "candidates": [held],
            "formal_signals": [held],
            "sell_signals": [held],
        },
        output_dir=tmp_path / "held-report",
        trade_date="2026-11-17",
    )
    held_report = json.loads(Path(held_paths["sell_json"]).read_text(encoding="utf-8"))
    assert [item["event_id"] for item in held_report["signals"]] == [held["event_id"]]

    recommendation = _recommendation_module()
    naked_message = recommendation.build_telegram_message(
        trade_date="2026-11-17",
        summary={"success_count": 1, "failure_count": 0},
        candidates=[candidate],
    )
    held_message = recommendation.build_telegram_message(
        trade_date="2026-11-17",
        summary={"success_count": 1, "failure_count": 0},
        candidates=[held],
    )
    assert "买点扫描" in naked_message and "候选：0" in naked_message
    assert "600566" not in naked_message and "卖" not in naked_message and "sell" not in naked_message
    assert "[current_confirmed_sell | current confirmed sell]: 1" in held_message
    assert "600566" in held_message and "候选：1" in held_message
    assert "historical_confirmed_sell" not in held_message and "current_watch_sell" not in held_message

    daily_once = _daily_once_module()
    daily_message = daily_once.build_six_class_message(
        trade_date="2026-11-17",
        predictions=[],
        formal_signals=[held],
        summary={"recommendation_level": "L1"},
    )
    assert "沪深A股买点" in daily_message and "卖" not in daily_message
    assert "600566" not in daily_message
    assert all(f"[{code}] 临近确认 0｜正式 0" in daily_message for code in ("1B", "2B", "3B"))
    empty_daily = daily_once.build_six_class_message(
        trade_date="2026-11-17", predictions=[], formal_signals=[candidate], summary={},
    )
    assert "沪深A股买点" in empty_daily and "卖" not in empty_daily
    assert "成功 0｜失败 0" in empty_daily
    assert all(f"[{code}] 临近确认 0｜正式 0" in empty_daily for code in ("1B", "2B", "3B"))


def test_generic_telegram_drops_disguised_sells_before_counts_and_semantics(
    held_exit: tuple[dict, Path],
) -> None:
    held, _path = held_exit
    buy = _buy_notice(held["signal_time"])
    legacy_buy = {
        "symbol": "sz.000001", "buy_label": "一买", "signal_bucket": "enter",
        "analysis_lane": "historical_morphology",
    }
    variants = [
        {"side": "  SELL  ", "bsp_code": "1B"},
        {"bsp_code": " 1s "},
        {"bsp_type": "3S"},
        {"side": "buy", "bsp_code": "2S"},
        {"side": " ", "bsp_label": " 三卖 "},
        {"side": "unknown", "bsp_label": "一买", "buy_label": "一卖"},
        {"side": "buy", "bsp_code": "1B", "buy_type": " 3S "},
    ]
    suppressed = [
        {"symbol": f"blocked-{idx}", "analysis_lane": "current_growth", **row}
        for idx, row in enumerate(variants)
    ]
    selected = [buy, legacy_buy, {**held, "side": " SELL "}]
    candidates = [*suppressed, *selected]
    summary = {"success_count": 2, "failure_count": 0}
    message = _recommendation_module().build_telegram_message(
        trade_date="2026-11-17", summary=summary, candidates=candidates,
        max_items_per_bucket=1,
    )
    assert "成功：2｜失败：0｜候选：3" in message
    assert all(row["symbol"] in message for row in selected)
    assert "blocked-" not in message
    projection = supervisor._message_semantic_projection(
        {"candidates": candidates}, summary, max_items_per_bucket=1,
    )
    assert projection == supervisor._message_semantic_projection(
        {"candidates": selected}, summary, max_items_per_bucket=1,
    )
    assert projection["counts"] == {
        **summary, "candidate_count": 3,
        "buy_confirmed": 2, "buy_watch": 0, "sell_confirmed": 1, "sell_watch": 0,
    }
    assert [
        row["symbol"] for row in projection["displayed_candidates"]["buy:confirmed"]
    ] == [legacy_buy["symbol"], buy["symbol"]]
    assert [
        row["symbol"] for row in projection["displayed_candidates"]["sell:confirmed"]
    ] == [held["symbol"]]


@pytest.mark.parametrize("current", ["empty", "unconfigured", "still-held"])
def test_direct_and_supervised_telegram_recheck_cached_sales(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, held_exit: tuple[dict, Path], current: str,
) -> None:
    held, holdings_path = held_exit
    buy = _buy_notice(held["signal_time"])
    trade_date = held["confirmation_time"][:10]
    close = datetime.fromisoformat(f"{trade_date} 15:00:00")
    still_held = current == "still-held"
    config_path = tmp_path / "scanner.json"
    config_path.write_text(json.dumps(
        {"position_ledger_path": str(holdings_path)} if current != "unconfigured" else {}
    ), encoding="utf-8")
    universe = tmp_path / "universe.csv"
    universe.write_text("symbol,name\nsh.600000,buy\nsh.600566,sell\n", encoding="utf-8")
    rust_bin = tmp_path / "seg_runner.exe"
    rust_bin.write_bytes(b"test")
    logs = tmp_path / "logs"
    sent = []

    def scan(**_kwargs):
        _refresh_holding(holdings_path, close, empty=current == "empty")
        return {
            "publishable": True, "success_count": 2, "failure_count": 0,
            "status": "ok", "results": [],
            "candidates": [buy, held], "formal_signals": [buy, held], "sell_signals": [held],
        }

    recommendation = _recommendation_module()
    monkeypatch.setattr(recommendation, "run_daily_scan", scan)
    monkeypatch.setattr(
        recommendation, "_send_telegram",
        lambda _config, *, telegram_config, message: sent.append(message),
    )
    assert recommendation.main([
        "--config", str(config_path), "--universe-csv", str(universe),
        "--rust-bin", str(rust_bin), "--output-dir", str(tmp_path / "reports"),
        "--trade-date", trade_date, "--log-dir", str(logs), "--no-refresh",
    ]) == 0
    assert len(sent) == 1
    assert buy["symbol"] in sent[0] and (held["symbol"] in sent[0]) == still_held
    assert f"候选：{2 if still_held else 1}" in sent[0]
    assert ("卖" in sent[0]) == still_held
    assert (logs / "latest_message.html").read_text(encoding="utf-8") == sent[0]

    child = json.loads((logs / "latest_manifest.json").read_text(encoding="utf-8"))
    artifacts = {key: {"path": path} for key, path in child["files"].items()}
    stored = json.loads(Path(child["files"]["json"]).read_text(encoding="utf-8"))
    assert stored["candidates"] == [buy, held]  # still available for local analysis
    selected = supervisor._notification_candidates_for_delivery(
        stored["candidates"], config_path=config_path,
    )
    assert selected == ([buy, held] if still_held else [buy])
    message, message_sha = supervisor._message_for_delivery(
        child, run_dir=tmp_path, artifacts=artifacts, notification_candidates=selected,
    )
    assert message == sent[0]
    outcome = supervisor._deliver_telegram(
        args=SimpleNamespace(no_send=True), trade_date=trade_date, run_id="offline",
        run_dir=tmp_path, child=child, artifacts=artifacts, message=message,
        report_sha256=message_sha, notification_candidates=selected,
    )
    assert outcome["message_sha256"] == message_sha
    assert outcome["canonical_reports_digest"] == supervisor._canonical_reports_digest(
        artifacts, child=child, notification_candidates=[buy, held] if still_held else [buy],
    )
    assert (outcome["canonical_reports_digest"] == supervisor._canonical_reports_digest(
        artifacts, child=child,
    )) == still_held


@pytest.mark.parametrize("still_held", [False, True])
def test_daily_once_buy_only_body_and_receipt_ignore_holdings_after_close(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, held_exit: tuple[dict, Path], still_held: bool,
) -> None:
    held, holdings_path = held_exit
    buy = _buy_notice(held["signal_time"])
    trade_date = held["confirmation_time"][:10]
    close = datetime.fromisoformat(f"{trade_date} 15:00:00")
    evaluated_at = (close + timedelta(minutes=30)).isoformat(sep=" ")
    proof_ledger = json.loads(holdings_path.read_text(encoding="utf-8"))
    proof_ledger["valid_until"] = evaluated_at
    holdings_path.write_text(json.dumps(proof_ledger), encoding="utf-8")
    held = attach_holding_evidence(
        {**held, "snapshot_evaluated_at": evaluated_at}, load_position_ledger(holdings_path),
    )
    assert held is not None and held_sell_candidate_verified(held)
    daily = _daily_once_module()
    config_path = tmp_path / "scanner.json"
    config_path.write_text(json.dumps({
        "base_level": "5M", "recommendation_level": "L1", "include_bsp_codes": daily.BSP_CODES,
        "include_sides": ["buy", "sell"], "require_trade_date_match": True,
        "require_session_close": True, "position_ledger_path": str(holdings_path),
        "publication_policy": "successful_stocks",
    }), encoding="utf-8")
    universe = tmp_path / "universe.csv"
    universe.write_text("symbol,name\nsh.600000,buy\nsh.600566,sell\n", encoding="utf-8")
    cache = tmp_path / "cache"
    cache.mkdir()
    telegram_config = tmp_path / "telegram.json"
    telegram_config.write_text("{}", encoding="utf-8")
    args = daily._parser().parse_args([
        "--config", str(config_path), "--universe-csv", str(universe), "--cache-root", str(cache),
        "--calendar", str(tmp_path / "calendar.json"), "--telegram-config", str(telegram_config),
        "--state-root", str(tmp_path / "state"), "--output-root", str(tmp_path / "reports"),
        "--runtime-root", str(tmp_path / "runtime"), "--trade-date", trade_date, "--no-refresh",
    ])
    summary = {"recommendation_level": "L1", "success_count": 2, "success_ratio": 1.0}
    sent = []

    def scan(*_args, **_kwargs):
        _refresh_holding(holdings_path, close, empty=not still_held)
        return 0, False

    def deliver(**kwargs):
        sent.append(kwargs)
        return {"status": "SENT", "receipt_keys": ["offline"]}

    for key, value in {
        "CHAN_L0_RULESET": "ver9", "CHAN_L0_ENDPOINT_POLICY": "legacy_compatible", "CHAN_INCREMENTAL_SCOPE": "off",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(daily, "now_shanghai", lambda: close + timedelta(hours=1))
    monkeypatch.setattr(daily, "TradingCalendar", lambda _path: SimpleNamespace(status=lambda _date: "OPEN"))
    monkeypatch.setattr(daily, "_telegram_preflight", lambda _path: {})
    monkeypatch.setattr(daily, "_telegram_network_preflight", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(
        daily, "capture_run_revision",
        lambda **_kwargs: {"run_revision_id": "offline", "rule_version": "offline"},
    )
    monkeypatch.setattr(daily, "run_process_with_timeout", scan)
    monkeypatch.setattr(daily, "_validate_report_set", lambda **_kwargs: (summary, [], [buy, held], {}))
    monkeypatch.setattr(daily, "_stage_end_states", lambda **_kwargs: {})
    monkeypatch.setattr(daily, "_deliver_message", deliver)
    monkeypatch.setattr(daily, "_complete_chart_attachment", lambda *, receipt, **_kwargs: (receipt, 0))

    assert daily.run_once(args) == 0
    assert len(sent) == 1
    message = sent[0]["message"]
    assert buy["symbol"] in message and held["symbol"] not in message
    assert "卖" not in message
    assert "[1B] 临近确认 0｜正式 1" in message
    receipt_path = args.state_root / "daily_once" / "last_run.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert receipt["formal_counts"]["1S"] == 1
    scope = receipt["notification_scope"]
    assert scope["sides"] == ["buy"]
    assert scope["bsp_codes"] == ["1B", "2B", "3B"]
    assert scope["formal_counts"] == {"1B": 1, "2B": 0, "3B": 0}
    assert "sell_policy" not in scope
    assert sent[0]["reports_digest"] == receipt["notification_semantic_digest"] == daily._notification_semantic_digest(
        trade_date=trade_date, run_revision_id="offline", message_sha256=receipt["message"]["sha256"],
        predictions=[], formal_signals=[buy],
    )


def test_run_daily_scan_filters_sells_with_the_configured_ledger(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    candidate = _sell_candidate(monkeypatch)

    def scanned(**_kwargs):
        return {
            "symbol": "sh.600566",
            "ok": True,
            "candidates": [candidate],
            "prediction_signals": [],
            "l1_daily_signal_diagnostics": {
                "original_buy_event_count": 0,
                "original_sell_event_count": 1,
                "formal_count": 1,
                "near_count": 0,
                "rejected_event_count": 0,
                "rejection_reason_counts": {},
            },
        }

    monkeypatch.setattr(scanner, "_scan_one_with_retry", scanned)
    config = {
        "max_workers": 1,
        "top_n": 20,
        "watch_n": 0,
        "include_sides": ["buy", "sell"],
        "include_bsp_codes": ["1B", "2B", "3B", "1S", "2S", "3S"],
        "publication_policy": "coverage_thresholds",
        "min_success_ratio": 1.0,
    }
    empty = scanner.run_daily_scan(
        stocks=[{"symbol": "sh.600566"}], config=config
    )
    assert empty["analyzed_candidate_count"] == 1
    assert empty["candidate_count"] == 0
    assert empty["formal_signals"] == []
    assert empty["position_gate"]["blocked_sell_count"] == 1

    held_path = _ledger(
        tmp_path / "held.json",
        candidate,
        sellable=100,
        opened_at="2026-11-16 14:55:00",
    )
    held = scanner.run_daily_scan(
        stocks=[{"symbol": "sh.600566"}],
        config={**config, "position_ledger_path": str(held_path)},
    )
    assert held["candidate_count"] == 1
    assert held["position_gate"]["held_sell_count"] == 1
    assert held_sell_candidate_verified(held["formal_signals"][0])

    live_payload = {
        "status": "observing",
        "confirmed": [candidate],
        "outbox": [candidate],
        "snapshot": {
            "current_signals": [candidate],
            "current_decision": {"emitted": True, "signal": candidate},
            "outbox": [candidate],
        },
    }
    gated_empty, analyzed_count = workbench._gate_online_holding_sells(
        live_payload, load_position_ledger(None)
    )
    assert analyzed_count == 1
    assert gated_empty["confirmed"] == []
    assert gated_empty["snapshot"]["outbox"] == []
    assert gated_empty["snapshot"]["current_decision"]["emitted"] is False

    gated_held, analyzed_count = workbench._gate_online_holding_sells(
        live_payload, load_position_ledger(held_path)
    )
    assert analyzed_count == 1
    assert held_sell_candidate_verified(gated_held["confirmed"][0])
    assert held_sell_candidate_verified(gated_held["snapshot"]["outbox"][0])


def test_live_local_notification_is_current_only_deduplicated_and_retryable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    candidate = _sell_candidate(monkeypatch)
    held_path = _ledger(
        tmp_path / "held.json",
        candidate,
        sellable=100,
        opened_at="2026-11-16 14:55:00",
    )
    proof_ledger = json.loads(held_path.read_text(encoding="utf-8"))
    proof_ledger["valid_until"] = "2026-11-17 10:05:02"
    held_path.write_text(json.dumps(proof_ledger), encoding="utf-8")
    held_sell = attach_holding_evidence(
        {
            **candidate,
            "signal_id": "live-sell-1",
            "signal_time": candidate["confirmation_time"],
        },
        load_position_ledger(held_path),
    )
    assert held_sell is not None and held_sell_candidate_verified(held_sell)
    buy = {
        "signal_id": "live-buy-1",
        "event_id": "event-buy-1",
        "event_revision": "revision-buy-1",
        "symbol": "SH.600566",
        "name": "济川药业",
        "target_level": "L1",
        "bsp_code": "1B",
        "side": "buy",
        "signal_time": "2026-11-17 10:05:00",
        "event_time": "2026-11-17 10:00:00",
        "event_price": 36.8,
    }
    config = {
        "state_root": str(tmp_path / "state"),
        "position_ledger_path": str(held_path),
        "local_notifications": {
            "enabled": True,
            "channel": "windows_toast",
            "max_attempts": 3,
            "retry_window_minutes": 10,
        },
    }
    calls: list[dict] = []

    def delivered(payload):
        calls.append(dict(payload))
        return {
            "delivered": True,
            "channel": "injected_test",
            "delivered_at": "2026-11-17 10:05:01",
        }

    baseline = dispatch_live_notifications(
        signals=[buy], config=config, notifier=delivered,
        live_current_batch=False,
        now=datetime(2026, 11, 17, 10, 5),
    )
    assert baseline["new_count"] == 0 and calls == []

    first = dispatch_live_notifications(
        signals=[buy, held_sell], config=config, notifier=delivered,
        live_current_batch=True,
        now=datetime(2026, 11, 17, 10, 5, 1),
    )
    assert first["new_count"] == first["delivered_count"] == 2
    assert len(calls) == 2

    duplicate = dispatch_live_notifications(
        signals=[buy, held_sell], config=config, notifier=delivered,
        live_current_batch=True,
        now=datetime(2026, 11, 17, 10, 5, 2),
    )
    assert duplicate["duplicate_count"] == 2
    assert duplicate["delivered_count"] == 0 and len(calls) == 2

    naked_sell = {key: value for key, value in held_sell.items()
                  if key not in {"holding_evidence", "holding_exit_only"}}
    blocked = dispatch_live_notifications(
        signals=[naked_sell], config=config, notifier=delivered,
        live_current_batch=True,
        now=datetime(2026, 11, 17, 10, 5, 3),
    )
    assert blocked["blocked_count"] == 1 and len(calls) == 2

    retry_buy = {
        **buy,
        "signal_id": "live-buy-retry",
        "event_id": "event-buy-retry",
        "event_revision": "revision-buy-retry",
        "signal_time": "2026-11-17 10:10:00",
    }

    def failed(_payload):
        raise RuntimeError("injected local notification failure")

    failed_result = dispatch_live_notifications(
        signals=[retry_buy], config=config, notifier=failed,
        live_current_batch=True,
        now=datetime(2026, 11, 17, 10, 10),
    )
    assert failed_result["failed_count"] == 1
    ledger_path = Path(failed_result["ledger_path"])
    failed_ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    failed_row = next(
        row for row in failed_ledger["entries"]
        if row["signal"]["signal_id"] == "live-buy-retry"
    )
    assert failed_row["status"] == "FAILED"
    assert failed_row["delivery_receipt"] is None

    retried = dispatch_live_notifications(
        signals=[], config=config, notifier=delivered,
        live_current_batch=False,
        now=datetime(2026, 11, 17, 10, 10, 1),
    )
    assert retried["delivered_count"] == 1
    final_ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    retry_row = next(
        row for row in final_ledger["entries"]
        if row["signal"]["signal_id"] == "live-buy-retry"
    )
    assert retry_row["status"] == "DELIVERED"
    assert retry_row["attempt_count"] == 2


@pytest.mark.parametrize("current", [
    "empty", "unconfigured", "missing", "unreadable", "expired", "sold", "closed",
    "unsellable", "reopened", "different-position", "still-held",
])
def test_workbench_failed_sell_rechecks_current_holding_without_blocking_buy(
    held_exit: tuple[dict, Path], tmp_path: Path, current: str,
) -> None:
    held, path = held_exit
    saved = json.loads(path.read_text(encoding="utf-8"))
    signal_at = datetime.fromisoformat(held["signal_time"])
    retry_at = signal_at + timedelta(seconds=10)
    config = {
        "state_root": tmp_path / "state",
        "position_ledger_path": path,
        "local_notifications": {"enabled": True},
    }

    def fail(_payload):
        raise RuntimeError("test notifier failed")

    initial = dispatch_live_notifications(
        signals=[held, _buy_notice(held["signal_time"])], config=config,
        notifier=fail, live_current_batch=True, now=signal_at,
    )
    assert initial["failed_count"] == 2
    queue_path = Path(initial["ledger_path"])
    if current == "unconfigured":
        config.pop("position_ledger_path")
    elif current == "missing":
        path.unlink()
    elif current == "unreadable":
        path.write_text("not valid JSON", encoding="utf-8")
    elif current == "expired":
        expired_snapshot = {
            **saved,
            "valid_until": (retry_at - timedelta(seconds=1)).isoformat(sep=" "),
        }
        path.write_text(json.dumps(expired_snapshot), encoding="utf-8")
    else:
        # A fresh snapshot is allowed after the original proof, but neither
        # a new position ID nor an opening between confirmation and signal is.
        changes = {
            "sold": {"sold_quantity": 100, "sellable_quantity": 0},
            "closed": {"closed_at": retry_at.isoformat(sep=" ")},
            "unsellable": {"sellable_quantity": 0},
            "reopened": {"opened_at": (signal_at - timedelta(seconds=1)).isoformat(sep=" ")},
            "different-position": {"position_id": "replacement-position"},
            "still-held": {"symbol": "SH.600566", "sold_quantity": 50, "sellable_quantity": 50},
        }.get(current, {})
        _refresh_holding(path, retry_at, empty=current == "empty", **changes)

    called = []

    def deliver(payload):
        called.append(payload["signal"]["signal_id"])
        return {"delivered": True}

    def retry(now):
        return dispatch_live_notifications(
            signals=[], config=config, notifier=deliver, live_current_batch=False, now=now,
        )

    retried = retry(retry_at)
    still_held = current == "still-held"
    unavailable = current in {"missing", "unreadable", "expired"}
    assert called == (["sell-fixture", "buy-fixture"] if still_held else ["buy-fixture"])
    assert retried["delivered_count"] == (2 if still_held else 1)
    assert retried["blocked_count"] == (0 if still_held else 1)
    sell, buy = json.loads(queue_path.read_text(encoding="utf-8"))["entries"]
    binding = sell["signal"]["holding_at_signal"]
    assert binding["confirmation_time"] == held["holding_evidence"]["candidate_confirmation_time"]
    assert binding["confirmation_time"] != sell["signal"]["signal_time"]
    assert buy["status"] == "DELIVERED" and buy["attempt_count"] == 2
    if still_held:
        assert sell["status"] == "DELIVERED" and sell["attempt_count"] == 2
    else:
        assert sell["attempt_count"] == 1 and sell["delivery_receipt"] is None
        assert sell["status"] == ("FAILED" if unavailable else "SUPPRESSED")
        assert sell["last_error"] == (
            "current_holding_unavailable" if unavailable else "no_current_sellable_holding"
        )
        recovery_at = retry_at + timedelta(seconds=1)
        saved.update(as_of=retry_at.isoformat(sep=" "), valid_until=recovery_at.isoformat(sep=" "))
        path.write_text(json.dumps(saved), encoding="utf-8")
        config["position_ledger_path"] = path
        assert retry(recovery_at)["delivered_count"] == int(unavailable)
        assert called == (["buy-fixture", "sell-fixture"] if unavailable else ["buy-fixture"])


@pytest.mark.parametrize("still_held", [False, True])
def test_workbench_legacy_pending_sell_is_not_a_buy_even_with_missing_or_wrong_side(
    held_exit: tuple[dict, Path], tmp_path: Path, still_held: bool,
) -> None:
    held, path = held_exit
    signal_at = datetime.fromisoformat(held["signal_time"])
    retry_at = signal_at + timedelta(seconds=1)
    config = {
        "state_root": tmp_path / "state",
        "position_ledger_path": path,
        "local_notifications": {"enabled": True},
    }
    first = dispatch_live_notifications(
        signals=[held], config=config, notifier=lambda _row: {"delivered": False},
        live_current_batch=True, now=signal_at,
    )
    queue_path = Path(first["ledger_path"])
    queue = json.loads(queue_path.read_text(encoding="utf-8"))
    row = queue["entries"][0]
    row.update(status="PENDING", attempt_count=0, first_attempt_at=None, last_attempt_at=None)
    row["signal"].pop("holding_at_signal")
    row["signal"]["side"] = "" if still_held else "buy"
    queue_path.write_text(json.dumps(queue), encoding="utf-8")
    _refresh_holding(path, retry_at, empty=not still_held)

    called = []
    result = dispatch_live_notifications(
        signals=[], config=config, live_current_batch=False, now=retry_at,
        notifier=lambda payload: called.append(payload["signal"]["bsp_code"]) or {"delivered": True},
    )
    assert called == (["1S"] if still_held else [])
    assert result["delivered_count"] == int(still_held)
    restored = json.loads(queue_path.read_text(encoding="utf-8"))["entries"][0]
    assert restored["status"] == ("DELIVERED" if still_held else "SUPPRESSED")
    assert restored["attempt_count"] == int(still_held)


def test_a_share_notifier_uses_shared_desktop_submitter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    submitted: list[tuple[str, str]] = []
    import a_share_scanner.workbench_notifications as notifications

    monkeypatch.setattr(
        notifications,
        "submit_windows_notice",
        lambda title, body: submitted.append((title, body)) or True,
    )
    receipt = windows_toast_notifier({
        "notification": {"title": "A股 L1 可撤回预警", "body": "仅测试提交器"}
    })
    assert submitted == [("A股 L1 可撤回预警", "仅测试提交器")]
    assert receipt["delivered"] is True
    assert receipt["channel"] == "local_desktop_notice"


def test_endpoint_warning_uses_exact_stock_frontier_and_stays_revocable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bars = [{
        "time": "2026-11-27 10:05:00",
        "closed_at": "2026-11-27 10:05:00",
        "open": 10.0, "high": 10.2, "low": 9.9, "close": 10.1,
    }]
    terminal = {
        "as_of_bar_time": "2026-11-27 10:05:00",
        "as_of_close_time": "2026-11-27 10:05:00",
        "strokes": [{"idx": 1}], "fractals": [{"idx": 2}],
    }
    structure = {
        "manifest": {"coordinate_context": {
            "formal": {"levels": {"L1": {"status": "complete"}}}
        }},
        "watch_segments_by_level": {"L0": [{"idx": 7}]},
        "levels": {"L0": {"segments": []}, "L1": {"segments": []}},
    }
    analysis = {
        "structure_bundle": structure,
        "live_endpoint_evidence": {
            "status": "ready", "reason": "ready",
            "bar_time_semantics": "end",
            "as_of_bar_time": bars[-1]["time"],
            "as_of_close_time": bars[-1]["closed_at"],
            "terminal_source": terminal,
            "macd_rows": [{"time": bars[-1]["time"], "hist": -0.1}],
        },
    }
    captured: dict = {}

    def fake_detector(**kwargs):
        captured.update(kwargs)
        return ({
            "alert_token": "warning-token-1", "side": "buy",
            "bsp_code": "1B", "target_level": "L1",
            "signal_time": bars[-1]["closed_at"],
        }, "two_level_divergence_with_confirmed_endpoint")

    import a_share_scanner.workbench_endpoint_warning as endpoint_warning
    monkeypatch.setattr(endpoint_warning, "detect_endpoint_warning", fake_detector)
    warning, reason = detect_workbench_endpoint_warning(
        analysis=analysis, bars=bars, symbol="SH.600566"
    )
    assert reason == "two_level_divergence_with_confirmed_endpoint"
    assert captured["bundle"] is structure
    assert captured["terminal"] is terminal
    assert captured["bars"] is bars
    assert captured["macd"] is analysis["live_endpoint_evidence"]["macd_rows"]
    assert warning is not None
    assert warning["event_revision"] == "warning-token-1"
    assert warning["revocable"] is True
    assert warning["formal_bsp"] is False
    assert warning["signal_confirmed"] is False
    assert warning["formal_completion"] is False

    shown = display_events({"online": {"endpoint_warnings": [warning]}})
    assert shown[0]["display_bucket"] == "可撤回预警"
    assert shown[0]["formal_bsp"] is False


def test_normal_workbench_live_entry_dispatches_only_current_gated_batch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    rows = [
        {
            "time": "2026-11-27 14:55:00",
            "closed_at": "2026-11-27 14:55:00",
            "open": 36.7, "high": 36.9, "low": 36.6, "close": 36.8,
            "volume": 1000,
        }
    ]
    buy = {
        "signal_id": "normal-entry-buy-1",
        "event_id": "normal-entry-event-1",
        "event_revision": "normal-entry-revision-1",
        "symbol": "SH.600566",
        "name": "济川药业",
        "target_level": "L1",
        "bsp_code": "1B",
        "side": "buy",
        "signal_time": "2026-11-27 14:55:00",
        "event_time": "2026-11-27 14:50:00",
        "event_price": 36.8,
    }
    analysis = {
        "structure_bundle": {"levels": {}, "contract_validation": {}},
        "event_bundle": {
            "events": [], "prospective_tail_setups": [],
            "historical_morphology_events": [],
        },
        "l0_signal_bundle": {"events": []},
        "l0_watch_bundle": {"events": []},
        "l1_daily_signal_bundle": {
            "formal_signals": [buy], "prediction_signals": [],
        },
        "level_counts": {}, "contract_validation": {"passed": True},
        "coverage": {},
    }
    monkeypatch.setattr(workbench, "_load_rows", lambda **_kwargs: rows)
    analyzer_calls: list[dict] = []

    def fake_analyzer(**kwargs):
        analyzer_calls.append(dict(kwargs))
        return analysis

    monkeypatch.setattr(workbench, "analyze_official_snapshot", fake_analyzer)
    monkeypatch.setattr(workbench, "extract_daily_candidates", lambda **_kwargs: [])
    import a_share_scanner.workbench_online as workbench_online
    observer_calls: list[dict] = []

    def fake_observer(**kwargs):
        observer_calls.append(dict(kwargs))
        return {
            "status": "observing", "reason": "closed_prefix_observed",
            "confirmed": [buy], "outbox": [buy],
            "snapshot": {
                "current_decision": {"emitted": True, "signal": buy},
                "current_signals": [buy], "outbox": [buy],
            },
        }

    monkeypatch.setattr(workbench_online, "observe_live", fake_observer)
    import a_share_scanner.workbench_report as workbench_report
    monkeypatch.setattr(workbench_report, "render_stock_report", lambda _payload: "ok")
    calls = []

    def notifier(payload):
        calls.append(dict(payload))
        return {
            "delivered": True,
            "channel": "injected_test",
            "delivered_at": "2026-11-29 10:00:00",
        }

    config = {
        "rules_version": workbench.l0_whole_priority.RULE_VERSION,
        "base_level": "5M",
        "recommendation_level": "L1",
        "bar_time_semantics": "end",
        "cache_root": str(tmp_path / "cache"),
        "output_root": str(tmp_path / "output"),
        "state_root": str(tmp_path / "state"),
        "rust_bin": str(tmp_path / "seg_runner.exe"),
        "calendar_path": str(tmp_path / "calendar.json"),
        "min_kline_count": 1,
        "lookback_days": 183,
        "refresh": False,
        "local_notifications": {
            "enabled": True,
            "channel": "windows_toast",
            "max_attempts": 3,
            "retry_window_minutes": 10,
        },
    }
    result = workbench.run_workbench_scan(
        ["sh.600566"], config, mode="live", notifier=notifier
    )
    assert result["notification_new_count"] == 1
    assert result["notification_delivered_count"] == 1
    assert result["notification_failed_count"] == 0
    assert len(calls) == 1
    assert result["candidates"][0]["signal_id"] == buy["signal_id"]
    assert analyzer_calls[0]["include_l1_daily_signals"] is True
    assert analyzer_calls[0]["include_live_endpoint_evidence"] is True
    assert observer_calls[0]["formal_l1_candidates"] == [buy]
