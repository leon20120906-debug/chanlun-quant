from __future__ import annotations

import json
import hashlib
import sys
import urllib.error
import pytest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from a_share import run_daily_once as daily  # noqa: E402
from a_share import run_daily_recommendation as child  # noqa: E402
from a_share_scanner.telegram_delivery import telegram_html_to_plaintext  # noqa: E402
from a_share_scanner import report as daily_report  # noqa: E402


def test_partial_daily_config_counts_and_report_remain_explicit(tmp_path: Path) -> None:
    config = json.loads((ROOT / "rust_core/config/a_share_daily_scanner.json").read_text(encoding="utf-8"))
    config["publication_policy"] = "successful_stocks"
    config.pop("min_success_ratio", None)
    path = tmp_path / "scanner.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    assert daily.validate_daily_config(path)["publication_policy"] == "successful_stocks"
    rows = [
        {"symbol": "sh.600000", "ok": True},
        {"symbol": "sz.000001", "name": "失败股", "ok": False, "reason": "structure_blocked"},
    ]
    summary = {"stock_count": 2, "success_count": 1, "failure_count": 1, "success_ratio": 0.5,
               "coverage_gate": {"publication_policy": "successful_stocks"}}
    daily._validate_publication_counts(summary, rows, ["sh.600000", "sz.000001"])
    with pytest.raises(RuntimeError, match="exactly once"):
        daily._validate_publication_counts(summary, [rows[0], rows[0]], ["sh.600000", "sz.000001"])
    with pytest.raises(RuntimeError, match="counts"):
        daily._validate_publication_counts(dict(summary, success_count=2), rows, ["sh.600000", "sz.000001"])
    message = daily.build_six_class_message(trade_date="2026-11-03", predictions=[], formal_signals=[], summary=summary)
    assert "部分分析结果" in message and "成功 1｜失败 1" in message
    assert "失败股票不进入信号清单" in message
    output = daily_report._build_html(trade_date="2026-11-03", scan={**summary, "results": rows}, candidates=[])
    assert "部分分析结果" in output and "structure_blocked" in output and "scan_failures.csv" in output


def test_partial_child_failure_preserves_reason_with_null_thresholds(tmp_path: Path) -> None:
    scan = {
        "stock_count": 2, "success_count": 0, "failure_count": 2, "success_ratio": 0.0,
        "failure_class_counts": {"deterministic": 2, "transient": 0, "unknown": 0},
        "coverage_gate": {"passed": False, "reason": "no_successful_stocks", "publication_policy": "successful_stocks",
                          "failure_ratio_gate_applied": False, "exact_once_results_passed": True,
                          "min_success_ratio": None, "max_deterministic_failure_ratio": None, "max_transient_failure_ratio": None,
                          "deterministic_failure_ratio": 1.0, "transient_failure_ratio": 0.0},
    }
    context = child._coverage_gate_failure_context(scan, trade_date="2026-11-03", run_id="partial-test",
                                                 run_revision_evidence={"run_revision_id": "revision"})
    assert context is not None
    path = tmp_path / "latest_error.json"
    path.write_text(json.dumps({"trade_date": "2026-11-03", "run_id": "partial-test", **context}), encoding="utf-8")
    restored = daily._read_child_coverage_failure(path, trade_date="2026-11-03", run_id="partial-test", run_revision_id="revision")
    assert restored is not None
    assert restored["coverage_gate"]["reason"] == "no_successful_stocks"
    assert "未启用成功率或失败比例门" in "\n".join(daily._coverage_failure_message_lines(restored))


def test_message_keeps_predictions_and_formal_signals_separate(monkeypatch) -> None:
    from a_share_scanner import buy_notification_policy
    monkeypatch.setattr(buy_notification_policy, "near_confirmation_buy_verified", lambda _event: True)
    message = daily.build_six_class_message(
        trade_date="2026-11-03",
        predictions=[
            {"bsp_code": "2B", "side": "buy", "symbol": "sz.000001", "event_time": "14:30", "event_price": 10, "invalidation": {"price": 9}},
            {"bsp_code": "2S", "side": "sell", "symbol": "sh.600000", "event_time": "14:35", "event_price": 8, "invalidation": {"price": 9}},
        ],
        formal_signals=[
            {"bsp_code": "1B", "side": "buy", "symbol": "sz.000002", "event_time": "14:40", "event_price": 12, "invalidation": {"price": 11}},
        ],
        summary={"success_count": 100, "failure_count": 0, "success_ratio": 1.0},
    )

    assert "[2B] 临近确认 1｜正式 0" in message
    assert "[2S]" not in message and "sh.600000" not in message
    assert "[1B] 临近确认 0｜正式 1" in message
    assert all(f"[{code}]" in message for code in daily.BUY_NOTIFICATION_CODES)

    semantic_a = daily._notification_semantic_digest(
        trade_date="2026-11-03",
        run_revision_id="revision",
        message_sha256="message",
        predictions=[{"symbol": "b", "bsp_code": "2B", "event_id": "p2"}, {"symbol": "a", "bsp_code": "1B", "event_id": "p1"}],
        formal_signals=[{"symbol": "c", "bsp_code": "3S", "event_id": "f1", "event_revision": "r1"}],
    )
    semantic_b = daily._notification_semantic_digest(
        trade_date="2026-11-03",
        run_revision_id="revision",
        message_sha256="message",
        predictions=[{"symbol": "a", "bsp_code": "1B", "event_id": "p1"}, {"symbol": "b", "bsp_code": "2B", "event_id": "p2"}],
        formal_signals=[{"symbol": "c", "bsp_code": "3S", "event_id": "f1", "event_revision": "r1"}],
    )
    assert semantic_a == semantic_b


def test_message_defaults_to_all_rows_with_targets_and_separate_lanes(monkeypatch) -> None:
    from a_share_scanner import buy_notification_policy
    monkeypatch.setattr(buy_notification_policy, "near_confirmation_buy_verified", lambda _event: True)
    def event(index: int) -> dict:
        return {"bsp_code": "1B", "symbol": f"sz.{index:06d}", "side": "buy",
                "structural_target": {"reference_price": 10, "target_price": 12,
                                      "target_space_pct": 20,
                                      "selected_evidence": {"kind": "final_center_level", "field": "DD"}}}

    predictions = [event(index) for index in range(1, 26)]
    formal = [event(999)]
    kwargs = dict(trade_date="2026-11-03", predictions=predictions,
                  formal_signals=formal, summary={})
    message = daily.build_six_class_message(**kwargs)
    assert daily._parser().parse_args([]).max_items_per_class == 0
    assert all(item["symbol"] in message for item in [*predictions, *formal])
    assert "[1B] 临近确认 25｜正式 1" in message
    assert "目标 12｜上行空间 20.00%｜末中枢DD" in message
    assert message.index("sz.000025") < message.index("正式确认：") < message.index("sz.000999")
    limited = daily.build_six_class_message(**kwargs, max_items_per_class=20)
    assert "sz.000020" in limited and "sz.000021" not in limited


def test_buy_only_notification_filters_both_lanes_and_ignores_sell_changes(monkeypatch) -> None:
    from a_share_scanner import buy_notification_policy
    monkeypatch.setattr(buy_notification_policy, "near_confirmation_buy_verified", lambda _event: True)
    def event(code: str, lane: str) -> dict:
        return {"bsp_code": code, "side": "buy" if code.endswith("B") else "sell",
                "symbol": f"{lane}-{code}", "event_id": f"{lane}-{code}", "event_revision": "v1",
                "structural_target": {"reference_price": 10, "target_price": 12,
                    "target_space_pct": 20, "selected_evidence": {"kind": "final_center_level", "field": "DD"}}}

    predictions = [event(code, "prediction") for code in daily.BSP_CODES]
    formal = [event(code, "formal") for code in daily.BSP_CODES]
    def render_and_digest(predicted, confirmed):
        buys = daily._buy_notification_items(predicted)
        formal_buys = daily._buy_notification_items(confirmed)
        message = daily.build_six_class_message(trade_date="2026-11-03",
            predictions=predicted, formal_signals=confirmed, summary={})
        identity = daily._notification_semantic_digest(trade_date="2026-11-03",run_revision_id="revision",
            message_sha256=hashlib.sha256(message.encode()).hexdigest(),predictions=buys,formal_signals=formal_buys)
        return message, identity
    message, identity = render_and_digest(predictions,formal)
    assert "沪深A股买点" in message and "卖点" not in message and "下行空间" not in message
    for code in daily.BUY_NOTIFICATION_CODES:
        assert f"[{code}] 临近确认 1｜正式 1" in message
        assert f"prediction-{code}" in message and f"formal-{code}" in message
    assert all(f"[{code}]" not in message for code in ("1S","2S","3S"))
    assert message.count("目标 12｜上行空间 20.00%") == 6
    sell_changed = [dict(item,event_revision="sell-changed") if item["side"]=="sell" else item for item in predictions]
    assert render_and_digest(sell_changed,formal) == (message,identity)
    buy_changed = [dict(item,event_revision="buy-changed") if item["bsp_code"]=="1B" else item for item in predictions]
    assert render_and_digest(buy_changed,formal)[1] != identity
    zero = daily.build_six_class_message(trade_date="2026-11-03",
        predictions=[item for item in predictions if item["side"]=="sell"],formal_signals=[],summary={})
    assert all(f"[{code}] 临近确认 0｜正式 0" in zero for code in daily.BUY_NOTIFICATION_CODES)


def test_child_coverage_failure_reports_deterministic_ratio_without_replacing_success(
    tmp_path: Path, monkeypatch
) -> None:
    config = tmp_path / "scanner.json"
    config.write_text("{}", encoding="utf-8")
    universe = tmp_path / "universe.csv"
    universe.write_text("symbol,name\nsz.000001,平安银行\n", encoding="utf-8")
    cache = tmp_path / "cache"
    cache.mkdir()
    calendar = tmp_path / "calendar.json"
    calendar.write_text("{}", encoding="utf-8")
    telegram = tmp_path / "telegram.json"
    telegram.write_text("{}", encoding="utf-8")
    state_root = tmp_path / "state"
    pointer = state_root / "daily_once" / "latest_success.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_text('{"status":"SUCCEEDED","run_id":"old"}', encoding="utf-8")
    old_pointer = pointer.read_bytes()

    args = daily._parser().parse_args(
        [
            "--trade-date",
            "2026-11-03",
            "--config",
            str(config),
            "--calendar",
            str(calendar),
            "--universe-csv",
            str(universe),
            "--cache-root",
            str(cache),
            "--output-root",
            str(tmp_path / "reports"),
            "--state-root",
            str(state_root),
            "--runtime-root",
            str(tmp_path / "runtime"),
            "--telegram-config",
            str(telegram),
            "--no-refresh",
        ]
    )

    class OpenCalendar:
        def __init__(self, _path):
            pass

        def status(self, _date):
            return "OPEN"

    revision = {
        "rule_version": "ver9_test",
        "run_revision_id": "sha256:test",
        "config": {"path": str(config)},
    }
    monkeypatch.setattr(daily, "TradingCalendar", OpenCalendar)
    monkeypatch.setattr(daily, "now_shanghai", lambda: datetime(2026, 11, 3, 16, 0, tzinfo=ZoneInfo("Asia/Shanghai")))
    monkeypatch.setattr(
        daily,
        "validate_daily_config",
        lambda _path: {"session_close_min_time": "15:00:00"},
    )
    monkeypatch.setattr(daily, "capture_run_revision", lambda **_kwargs: revision)
    monkeypatch.setattr(daily, "load_universe_csv", lambda _path: [object()])
    monkeypatch.setattr(
        daily,
        "_telegram_preflight",
        lambda _path: {"bot_token": "test", "chat_id": "test"},
    )
    monkeypatch.setattr(
        daily,
        "_telegram_network_preflight",
        lambda *_args, **_kwargs: {
            "status": "READY",
            "attempts": 1,
            "timeout_seconds": 10,
        },
    )
    scan_result = {
        "stock_count": 5029,
        "success_count": 4834,
        "failure_count": 195,
        "success_ratio": 0.961225,
        "retry_exhausted_count": 2,
        "failure_class_counts": {
            "ok": 4834,
            "deterministic": 193,
            "transient": 2,
            "unknown": 0,
        },
        "coverage_gate": {
            "passed": False,
            "reason": "deterministic_failures",
            "classification": "deterministic_failures",
            "min_success_ratio": 0.95,
            "actual_stock_count": 5029,
            "unique_stock_count": 5029,
            "expected_count_passed": True,
            "strict_production_gate": True,
            "deterministic_failure_ratio": 0.038377,
            "max_deterministic_failure_ratio": 0.03,
            "transient_failure_ratio": 0.000398,
            "max_transient_failure_ratio": 0.02,
            "deterministic_failure_count": 193,
            "transient_failure_count": 2,
            "unknown_failure_count": 0,
            "retry_exhausted_count": 2,
        },
        "run_revision": revision,
        "results": [{"large": "must_not_leak"}],
        "candidates": [{"large": "must_not_leak"}],
    }
    child_errors: list[dict] = []

    assert scan_result["success_ratio"] >= scan_result["coverage_gate"]["min_success_ratio"]
    assert (
        scan_result["coverage_gate"]["deterministic_failure_ratio"]
        > scan_result["coverage_gate"]["max_deterministic_failure_ratio"]
    )

    def fail_child(command, **kwargs):
        log_dir = Path(command[command.index("--log-dir") + 1])
        log_dir.mkdir(parents=True, exist_ok=True)
        run_id = str(kwargs["env"]["A_SHARE_SUPERVISOR_RUN_ID"])
        context = child._coverage_gate_failure_context(
            scan_result,
            trade_date="2026-11-03",
            run_id=run_id,
            run_revision_evidence=revision,
        )
        assert context is not None
        payload = {
            "ok": False,
            "run_id": run_id,
            "trade_date": "2026-11-03",
            "reason": child._coverage_gate_runtime_reason(
                context, diagnostics=log_dir / "blocked_scan_diagnostics.json"
            ),
            **context,
        }
        child_errors.append(payload)
        (log_dir / "latest_error.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        return 17, False

    messages: list[str] = []

    def deliver(**kwargs):
        messages.append(str(kwargs["message"]))
        return {"status": "SENT", "receipt_keys": ["failure-key"]}

    monkeypatch.setattr(daily, "run_process_with_timeout", fail_child)
    monkeypatch.setattr(daily, "_deliver_message", deliver)

    assert daily.run_once(args) == 1
    assert pointer.read_bytes() == old_pointer
    last_run = json.loads((state_root / "daily_once" / "last_run.json").read_text(encoding="utf-8"))
    assert last_run["status"] == "FAILED"
    assert last_run["reason"] == "coverage_gate"
    assert last_run["failure_stage"] == "coverage_gate"
    assert last_run["child_exit_code"] == 17
    assert last_run["counts"] == {
        "success_count": 4834,
        "failure_count": 195,
        "deterministic_failure_count": 193,
        "transient_failure_count": 2,
        "unknown_failure_count": 0,
        "retry_exhausted_count": 2,
    }
    assert last_run["coverage_gate"]["reason"] == "deterministic_failures"
    assert last_run["coverage_gate"]["deterministic_failure_ratio"] == 0.038377
    assert last_run["coverage_gate"]["max_deterministic_failure_ratio"] == 0.03
    assert child_errors and "results" not in child_errors[0] and "candidates" not in child_errors[0]
    assert "reason=deterministic_failures" in child_errors[0]["reason"]
    assert "deterministic_failure_ratio=0.038377" in child_errors[0]["reason"]
    assert "max_deterministic_failure_ratio=0.03" in child_errors[0]["reason"]
    assert len(messages) == 1
    assert "沪深A股每日扫描失败" in messages[0]
    assert "失败阶段：coverage_gate" in messages[0]
    assert "成功 4834｜失败 195｜总数 5029" in messages[0]
    assert "成功率：96.1225%｜最低 95.0000%" in messages[0]
    assert "确定性失败：193｜比例 3.8377%｜上限 3.0000%" in messages[0]
    assert "暂态失败：2｜比例 0.0398%｜上限 2.0000%｜重试耗尽 2" in messages[0]
    assert "未知失败：0" in messages[0]

    untrusted = tmp_path / "untrusted-child-error.json"
    untrusted.write_text("[]", encoding="utf-8")
    assert daily._read_child_coverage_failure(
        untrusted,
        trade_date="2026-11-03",
        run_id="wrong-run",
        run_revision_id="sha256:test",
    ) is None


def test_same_signed_delivery_is_not_sent_twice(tmp_path: Path, monkeypatch) -> None:
    calls: list[str] = []

    class Client:
        def __init__(self, *, bot_token, chat_id):
            self.chat_id = chat_id

        def send_message(self, text: str):
            calls.append(text)
            return {
                "ok": True,
                "result": {
                    "message_id": 7,
                    "chat": {"id": self.chat_id},
                    "text": telegram_html_to_plaintext(text),
                },
            }

    monkeypatch.setattr(daily, "load_telegram_config", lambda _path: {"bot_token": "test-token", "chat_id": "test-chat"})
    monkeypatch.setattr(daily, "TelegramClient", Client)
    kwargs = {
        "trade_date": "2026-11-03",
        "message": "<b>daily</b>",
        "report_sha256": "report-sha",
        "reports_digest": "reports-digest",
        "telegram_config": tmp_path / "telegram.json",
        "state_root": tmp_path / "state",
    }

    first = daily._deliver_message(run_id="r1", **kwargs)
    second = daily._deliver_message(run_id="r2", verify_network=True, **kwargs)

    assert first["status"] == "SENT"
    assert second["status"] == "SENT"
    assert len(calls) == 1

    report = tmp_path / "report.json"
    report.write_text("{}", encoding="utf-8")
    pointer = tmp_path / "latest_success.json"
    pointer.write_text(
        json.dumps(
            {
                "status": "SUCCEEDED",
                "trade_date": "2026-11-03",
                "run_id": "r2",
                "run_revision_id": "revision",
                "runner_sha256": daily.sha256_file(Path(daily.__file__)),
                "reports": {"report": {"path": str(report), "sha256": daily.sha256_file(report)}},
                "message": {"sha256": "report-sha"},
                "notification_semantic_digest": "reports-digest",
                "delivery": second,
            }
        ),
        encoding="utf-8",
    )
    assert daily._already_sent(
        pointer=pointer,
        trade_date="2026-11-03",
        revision={"run_revision_id": "revision"},
        telegram_config=tmp_path / "telegram.json",
    ) is not None
    monkeypatch.setattr(daily, "load_telegram_config", lambda _path: {"bot_token": "test-token", "chat_id": "other-chat"})
    assert daily._already_sent(
        pointer=pointer,
        trade_date="2026-11-03",
        revision={"run_revision_id": "revision"},
        telegram_config=tmp_path / "telegram.json",
    ) is None


def test_uncertain_delivery_returns_nonzero_terminal_code(tmp_path: Path, monkeypatch) -> None:
    class Client:
        def __init__(self, **_kwargs):
            pass

        def send_message(self, _text: str):
            raise RuntimeError("ambiguous network outcome")

    monkeypatch.setattr(daily, "load_telegram_config", lambda _path: {"bot_token": "test-token", "chat_id": "test-chat"})
    monkeypatch.setattr(daily, "TelegramClient", Client)
    result = daily._deliver_message(
        trade_date="2026-11-03",
        run_id="r1",
        message="daily",
        report_sha256="report-sha",
        reports_digest="reports-digest",
        telegram_config=tmp_path / "telegram.json",
        state_root=tmp_path / "state",
    )

    status, exit_code = daily._delivery_terminal(result["status"])
    assert result["status"] == "UNCERTAIN"
    assert result["failure_stage"] == "telegram_send_request"
    assert result["error_context"]["stage"] == "send_request"
    assert result["error_context"]["exception_type"] == "RuntimeError"
    assert status == "DELIVERY_UNCERTAIN"
    assert exit_code != 0


def test_telegram_network_preflight_retries_transport_then_sends_once(
    tmp_path: Path,
    monkeypatch,
) -> None:
    probes = 0
    sends = 0

    class Client:
        def __init__(self, *, bot_token, chat_id, timeout=30):
            self.chat_id = chat_id

        def _request_json(self, method, data):
            nonlocal probes
            assert method == "getMe" and data == {}
            probes += 1
            if probes < 3:
                raise RuntimeError("must-not-persist") from urllib.error.URLError(
                    TimeoutError(10060, "secret-timeout")
                )
            return {"ok": True, "result": {"id": 1}}

        def send_message(self, text):
            nonlocal sends
            sends += 1
            return {
                "ok": True,
                "result": {
                    "message_id": 1,
                    "chat": {"id": self.chat_id},
                    "text": telegram_html_to_plaintext(text),
                },
            }

    monkeypatch.setattr(
        daily,
        "load_telegram_config",
        lambda _path: {"bot_token": "test-token", "chat_id": "test-chat"},
    )
    monkeypatch.setattr(daily, "TelegramClient", Client)
    monkeypatch.setattr(daily, "sleep", lambda _seconds: None)

    result = daily._deliver_message(
        trade_date="2026-11-04",
        run_id="transport-recovers",
        message="daily",
        report_sha256="report",
        reports_digest="digest",
        telegram_config=tmp_path / "telegram.json",
        state_root=tmp_path / "state",
        verify_network=True,
    )

    assert result["status"] == "SENT"
    assert probes == 3
    assert sends == 1


def test_telegram_network_preflight_three_failures_create_no_send_or_state(
    tmp_path: Path,
    monkeypatch,
) -> None:
    probes = 0
    sends = 0

    class Client:
        def __init__(self, **_kwargs):
            pass

        def _request_json(self, _method, _data):
            nonlocal probes
            probes += 1
            raise RuntimeError("must-not-persist") from urllib.error.URLError(
                FileNotFoundError(2, "secret-path", "C:/secret/proxy.sock")
            )

        def send_message(self, _text):
            nonlocal sends
            sends += 1
            pytest.fail("sendMessage must not run after failed getMe")

    monkeypatch.setattr(
        daily,
        "load_telegram_config",
        lambda _path: {"bot_token": "test-token", "chat_id": "test-chat"},
    )
    monkeypatch.setattr(daily, "TelegramClient", Client)
    monkeypatch.setattr(daily, "sleep", lambda _seconds: None)
    state_root = tmp_path / "state"

    result = daily._deliver_message(
        trade_date="2026-11-04",
        run_id="transport-fails",
        message="daily",
        report_sha256="report",
        reports_digest="digest",
        telegram_config=tmp_path / "telegram.json",
        state_root=state_root,
        verify_network=True,
    )

    assert result["status"] == "NOT_SENT"
    assert result["failure_stage"] == "telegram_preflight"
    assert result["error_context"]["attempts"] == 3
    assert result["error_context"]["url_error_reason_errno"] == 2
    assert probes == 3 and sends == 0
    assert not (state_root / "telegram_delivery.json").exists()
    assert daily._delivery_terminal("NOT_SENT") == ("FAILED", 1)
    persisted = json.dumps(result, ensure_ascii=False)
    assert "secret-path" not in persisted and "proxy.sock" not in persisted


def test_telegram_network_preflight_http_401_is_not_retried(
    tmp_path: Path,
    monkeypatch,
) -> None:
    probes = 0

    class Client:
        def __init__(self, **_kwargs):
            pass

        def _request_json(self, _method, _data):
            nonlocal probes
            probes += 1
            cause = urllib.error.HTTPError(
                "https://api.telegram.org/botsecret/sendMessage",
                401,
                "secret-response",
                None,
                None,
            )
            raise RuntimeError("secret-wrapper") from cause

        def send_message(self, _text):
            pytest.fail("sendMessage must not run after HTTP 401")

    monkeypatch.setattr(
        daily,
        "load_telegram_config",
        lambda _path: {"bot_token": "test-token", "chat_id": "test-chat"},
    )
    monkeypatch.setattr(daily, "TelegramClient", Client)
    monkeypatch.setattr(daily, "sleep", lambda _seconds: None)

    result = daily._deliver_message(
        trade_date="2026-11-04",
        run_id="http-401",
        message="daily",
        report_sha256="report",
        reports_digest="digest",
        telegram_config=tmp_path / "telegram.json",
        state_root=tmp_path / "state",
        verify_network=True,
    )

    assert result["status"] == "NOT_SENT"
    assert result["error_context"]["attempts"] == 1
    assert result["error_context"]["http_status"] == 401
    assert probes == 1
    assert "secret" not in json.dumps(result, ensure_ascii=False)
    assert not (tmp_path / "state" / "telegram_delivery.json").exists()


def test_telegram_network_preflight_entry_failure_rejects_child(
    tmp_path: Path,
    monkeypatch,
) -> None:
    config = tmp_path / "scanner.json"
    config.write_text("{}", encoding="utf-8")
    calendar = tmp_path / "calendar.json"
    calendar.write_text("{}", encoding="utf-8")
    telegram = tmp_path / "telegram.json"
    telegram.write_text("{}", encoding="utf-8")
    universe = tmp_path / "universe.csv"
    universe.write_text("symbol,name\nsh.600000,A\n", encoding="utf-8")
    cache = tmp_path / "cache"
    cache.mkdir()
    args = daily._parser().parse_args(
        [
            "--trade-date", "2026-11-04",
            "--config", str(config),
            "--calendar", str(calendar),
            "--universe-csv", str(universe),
            "--cache-root", str(cache),
            "--output-root", str(tmp_path / "reports"),
            "--state-root", str(tmp_path / "state"),
            "--runtime-root", str(tmp_path / "runtime"),
            "--telegram-config", str(telegram),
            "--no-refresh",
        ]
    )

    class OpenCalendar:
        def __init__(self, _path):
            pass

        def status(self, _date):
            return "OPEN"

    context = {
        "schema_version": "telegram_network_preflight_error_v1",
        "stage": "getMe",
        "attempts": 3,
        "exception_type": "RuntimeError",
        "cause_type": "URLError",
    }
    monkeypatch.setattr(
        daily,
        "now_shanghai",
        lambda: datetime(2026, 11, 4, 16, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )
    monkeypatch.setattr(daily, "TradingCalendar", OpenCalendar)
    monkeypatch.setattr(
        daily,
        "validate_daily_config",
        lambda _path: {"session_close_min_time": "15:00:00"},
    )
    monkeypatch.setattr(
        daily,
        "capture_run_revision",
        lambda **_kwargs: {
            "rule_version": "ver9_test",
            "run_revision_id": "sha256:test",
        },
    )
    monkeypatch.setattr(
        daily,
        "_telegram_preflight",
        lambda _path: {"bot_token": "test-token", "chat_id": "test-chat"},
    )
    monkeypatch.setattr(
        daily,
        "_telegram_network_preflight",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            daily.TelegramNetworkPreflightError(context)
        ),
    )
    monkeypatch.setattr(
        daily,
        "run_process_with_timeout",
        lambda *_args, **_kwargs: pytest.fail("child must not start"),
    )

    assert daily.run_once(args) == 1
    receipt = json.loads(
        (tmp_path / "state" / "daily_once" / "last_run.json").read_text(
            encoding="utf-8"
        )
    )
    assert receipt["status"] == "FAILED"
    assert receipt["failure_stage"] == "telegram_preflight"
    assert receipt["alert_ready"] is False
    assert receipt["delivery"]["status"] == "NOT_SENT"
    assert receipt["error_context"] == context


def test_future_date_is_not_ready_and_persists_receipt(tmp_path: Path, monkeypatch) -> None:
    args = daily._parser().parse_args(
        [
            "--trade-date", "2026-11-04",
            "--state-root", str(tmp_path / "state"),
            "--runtime-root", str(tmp_path / "runtime"),
            "--no-send",
        ]
    )
    monkeypatch.setattr(
        daily,
        "now_shanghai",
        lambda: datetime(2026, 11, 3, 16, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )

    assert daily.run_once(args) == 3
    receipt = json.loads((tmp_path / "state" / "daily_once" / "last_run.json").read_text(encoding="utf-8"))
    assert receipt["status"] == "NOT_READY"
    assert receipt["reason"] == "future_trade_date"

    preflight = daily._parser().parse_args(
        ["--preflight", "--state-root", str(tmp_path / "preflight-state")]
    )
    monkeypatch.setattr(
        daily,
        "_deliver_message",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("preflight must not send")),
    )
    preflight_receipt = tmp_path / "preflight-run.json"
    preflight_last = tmp_path / "preflight-last.json"
    assert daily._finish_failure(
        args=preflight,
        base_receipt={"run_id": "preflight", "trade_date": "2026-11-03"},
        run_receipt=preflight_receipt,
        last_run=preflight_last,
        reason="invalid_config",
        alert_ready=True,
    ) == 1
    persisted = json.loads(preflight_receipt.read_text(encoding="utf-8"))
    assert persisted["delivery"] == {"status": "NOT_SENT", "reason": "preflight_never_sends"}


def test_staged_end_state_is_immutable_and_carries_previous_symbols(tmp_path: Path) -> None:
    previous = tmp_path / "previous"
    previous.mkdir()
    (previous / "sh_600001.json").write_text('{"old":true}', encoding="utf-8")
    report = tmp_path / "report"
    report.mkdir()
    proposal = {
        "schema_version": daily.L0_END_STATE_SCHEMA,
        "symbol": "sh.600000",
        "replay": False,
    }
    (report / "scan_results.json").write_text(
        json.dumps([{"ok": True, "symbol": "sh.600000", "l0_end_state_proposal": proposal}]),
        encoding="utf-8",
    )

    staged = daily._stage_end_states(report_dir=report, previous_dir=previous)

    assert set(staged["files"]) == {"sh_600000.json", "sh_600001.json"}
    assert json.loads((Path(staged["path"]) / "sh_600000.json").read_text(encoding="utf-8")) == proposal
