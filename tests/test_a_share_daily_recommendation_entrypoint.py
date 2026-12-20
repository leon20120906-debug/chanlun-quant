from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINT = ROOT / "scripts" / "a_share" / "run_daily_recommendation.py"


def _load_entrypoint():
    spec = importlib.util.spec_from_file_location("a_share_daily_entrypoint", ENTRYPOINT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_repo_level_daily_entrypoint_exists_and_uses_workspace_paths():
    assert ENTRYPOINT.exists(), "repo-level A-share daily entrypoint is missing"
    text = ENTRYPOINT.read_text(encoding="utf-8")
    assert "from _paths import" in text
    assert "D:\\trading\\chan.py_ver6" not in text


def test_daily_config_resolves_relative_paths_to_stable_roots(tmp_path):
    module = _load_entrypoint()
    config_path = tmp_path / "daily.json"
    config_path.write_text(
        json.dumps(
            {
                "cache_root": "data/a_share/kline_cache",
                "output_dir": "output/a_share_daily",
                "telegram": {"config_path": "config/telegram.local.json"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    config = module.resolve_daily_config(config_path=config_path, output_dir=None)

    assert Path(config["cache_root"]).is_absolute()
    assert Path(config["cache_root"]).parts[-3:] == ("data", "a_share", "kline_cache")
    assert Path(config["output_dir"]).is_absolute()
    assert str(Path(config["output_dir"])).startswith(str(module.OUTPUT_ROOT))
    assert Path(config["telegram"]["config_path"]).is_absolute()


def test_production_entrypoint_rejects_non_scoped_small_pool(tmp_path):
    module = _load_entrypoint()
    exit_code = module.main(
        [
            "--trade-date", "2026-07-31",
            "--run-id", "normal-small-pool",
            "--runtime-dir", str(tmp_path / "runtime"),
            "--expected-stock-count", "100",
            "--limit", "100",
            "--no-send",
        ]
    )
    assert exit_code == 2


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("enabled", True),
        ("enabled", "false"),
        ("enabled", 1),
        ("path", "historical.sqlite"),
        ("base_generation", "generation-1"),
        ("rules_fingerprint", "sha256:rules"),
    ],
)
def test_scoped_entrypoint_rejects_historical_ledger_config(
    monkeypatch,
    tmp_path,
    field,
    value,
):
    module = _load_entrypoint()
    rust_bin = tmp_path / "seg_runner.exe"
    rust_bin.write_bytes(b"fixture")
    ledger = {
        "enabled": False,
        "path": "",
        "base_generation": "",
        "rules_fingerprint": "",
    }
    ledger[field] = value
    config = {
        "rust_bin": str(rust_bin),
        "output_dir": str(tmp_path / "reports"),
        "historical_ledger": ledger,
        "telegram": {"enabled": False},
    }
    monkeypatch.setattr(module, "resolve_daily_config", lambda **kwargs: config)
    monkeypatch.setattr(
        module,
        "run_daily_scan",
        lambda **kwargs: pytest.fail("scoped ledger config must be rejected before scan"),
    )

    exit_code = module.main(
        [
            "--trade-date", "2026-07-31",
            "--run-id", "scoped-ledger-config",
            "--runtime-dir", str(tmp_path / "runtime"),
            "--expected-stock-count", "1",
            "--production-expected-stock-count", "5018",
            "--limit", "1",
            "--scoped-delivery-validation",
            "--no-send",
        ]
    )

    assert exit_code == 1
    failure = json.loads(
        (tmp_path / "runtime" / "child_error.json").read_text(encoding="utf-8")
    )
    assert "historical_ledger" in failure["reason"]


def _scoped_test_universe(count=5018):
    symbols = [
        f"sh.{base + offset:06d}"
        for base in (600000, 601000, 603000, 605000, 688000)
        for offset in range(1000)
    ]
    symbols.extend(f"sz.{offset:06d}" for offset in range(count - len(symbols)))
    return [{"symbol": symbol, "name": f"stock-{index}"} for index, symbol in enumerate(symbols)]


def test_scoped_scope_binds_full_ordered_universe_digest():
    module = _load_entrypoint()
    rows = _scoped_test_universe()
    scope = module.bind_scoped_validation_scope(
        {
            "mode": "scoped_delivery_validation",
            "offset": 123,
            "limit": 3,
            "scan_expected_stock_count": 3,
            "production_expected_stock_count": 5018,
        },
        rows,
        production_expected_stock_count=5018,
    )

    expected_symbols = [row["symbol"] for row in rows[123:126]]
    assert scope["symbols_sha256"] == module._scoped_symbols_sha256(expected_symbols)


@pytest.mark.parametrize("mutation", ["short", "duplicate"])
def test_scoped_scope_rejects_incomplete_or_duplicate_full_universe(mutation):
    module = _load_entrypoint()
    rows = _scoped_test_universe()
    if mutation == "short":
        rows = rows[:-1]
    else:
        rows[-1] = dict(rows[0])

    with pytest.raises(RuntimeError, match="full universe count/unique mismatch"):
        module.bind_scoped_validation_scope(
            {
                "mode": "scoped_delivery_validation",
                "offset": 0,
                "limit": 1,
                "scan_expected_stock_count": 1,
                "production_expected_stock_count": 5018,
            },
            rows,
            production_expected_stock_count=5018,
        )


def test_daily_entrypoint_rejects_anchor_ledger_without_strict_flag(
    monkeypatch,
    tmp_path,
):
    module = _load_entrypoint()
    config = {
        "rust_bin": str(tmp_path / "seg_runner.exe"),
        "output_dir": str(tmp_path / "reports"),
        "first_class_anchor_ledger": [{"event_id": "injected"}],
        "telegram": {"enabled": False},
    }
    monkeypatch.setattr(module, "DEFAULT_LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(module, "resolve_daily_config", lambda **kwargs: config)

    exit_code = module.main(
        [
            "--trade-date",
            "2026-07-30",
            "--universe-csv",
            str(tmp_path / "universe.csv"),
            "--no-send",
        ]
    )

    assert exit_code == 1
    failure = json.loads(
        (tmp_path / "logs" / "2026-07-30" / "latest_error.json").read_text(
            encoding="utf-8"
        )
    )
    assert "daily entry rejects anchor ledgers" in failure["reason"]


def test_daily_entrypoint_accepts_current_second_class_only_with_verified_outbox():
    module = _load_entrypoint()
    fingerprint = "f" * 64
    provenance = {
        "schema_version": "a_share_causal_observer_v1",
        "confirmed_source": "online_outbox_only",
        "strategy_fingerprint": fingerprint,
    }
    event = {
        "event_id": "online-2b",
        "event_revision": "revision-online-2b",
        "bsp_code": "2B",
        "analysis_lane": "current_confirmed",
        "strategy_fingerprint": fingerprint,
        "online_provenance": provenance,
    }
    module._reject_unverified_current_second_class(
        {
            "causal_observer": {
                "schema_version": "a_share_causal_observer_v1",
                "capability": "enabled",
                "gate": {
                    "passed": True,
                    "publishable": True,
                    "confirmed_source": "online_outbox_only",
                },
                "outbox": [dict(event)],
            },
            "events": [event],
        }
    )


@pytest.mark.parametrize("mutation", ["flags_only", "missing_outbox", "revision", "fingerprint"])
def test_daily_entrypoint_rejects_flags_or_unbound_causal_outbox(mutation):
    module = _load_entrypoint()
    fingerprint = "f" * 64
    provenance = {
        "schema_version": "a_share_causal_observer_v1",
        "confirmed_source": "online_outbox_only",
        "strategy_fingerprint": fingerprint,
    }
    event = {
        "event_id": "online-2b",
        "event_revision": "revision-online-2b",
        "bsp_code": "2B",
        "analysis_lane": "current_confirmed",
        "strategy_fingerprint": fingerprint,
        "online_provenance": provenance,
    }
    payload = {
        "causal_observer": {
            "schema_version": "a_share_causal_observer_v1",
            "capability": "enabled",
            "gate": {
                "passed": True,
                "publishable": True,
                "confirmed_source": "online_outbox_only",
            },
            "outbox": [dict(event)],
        },
        "events": [event],
    }
    if mutation == "flags_only":
        payload = {
            "coverage": {
                "causal_observer_capability": "enabled",
                "causal_observer_ready": True,
                "current_second_class_publishable": True,
                "causal_online_outbox_count": 1,
            },
            "events": [event],
        }
    elif mutation == "missing_outbox":
        payload["causal_observer"]["outbox"] = []
    elif mutation == "revision":
        payload["causal_observer"]["outbox"][0]["event_revision"] = "wrong-revision"
    else:
        payload["causal_observer"]["outbox"][0]["strategy_fingerprint"] = "e" * 64

    with pytest.raises(RuntimeError, match="verified_online_causal_outbox"):
        module._reject_unverified_current_second_class(payload)


def test_telegram_message_keeps_chinese_and_official_buy_sell_buckets():
    module = _load_entrypoint()
    message = module.build_telegram_message(
        trade_date="2026-06-04",
        summary={"summary": {"success_count": 2, "failure_count": 1}},
        candidates=[
            {
                "symbol": "sh.600000",
                "name": "浦发银行",
                "bsp_label": "一买",
                "side": "buy",
                "candidate_bucket": "confirmed",
                "analysis_lane": "historical_morphology",
                "first_observed_trade_date": "2026-05-20",
                "historical_claim_revision": "claim-r1",
            },
                {
                    "symbol": "sz.000001",
                    "name": "平安银行",
                    "bsp_label": "二卖",
                    "side": "sell",
                    "candidate_bucket": "watch",
                    "analysis_lane": "current_growth",
                },
        ],
    )

    assert "沪深A股正式规则买点扫描 2026-06-04" in message
    assert "浦发银行" in message
    assert "analysis_lane=historical_morphology" in message
    assert "first_observed_trade_date=2026-05-20" in message
    assert "historical_claim_revision=claim-r1" in message
    assert "平安银行" not in message
    assert "成功：2｜失败：1｜候选：1" in message
    assert "[historical_confirmed_buy | historical confirmed buy]: 1" in message
    assert "sell" not in message and "卖" not in message
    assert "不含北交所" in message
    assert "历史二买按形态确认" in message
    assert "当下二买仍须实时一类锚点和区间套确认" in message


def test_blocked_scan_does_not_publish_normal_daily_reports(
    monkeypatch,
    tmp_path,
):
    module = _load_entrypoint()
    rust_bin = tmp_path / "seg_runner.exe"
    rust_bin.write_bytes(b"fixture")
    config = {
        "rust_bin": str(rust_bin),
        "output_dir": str(tmp_path / "reports"),
        "base_level": "5M",
        "max_workers": 1,
        "top_n": 20,
        "watch_n": 80,
        "refresh": False,
        "telegram": {"enabled": False},
    }
    blocked = {
        "status": "blocked",
        "publishable": False,
        "success_ratio": 0.5,
        "coverage_gate": {"passed": False, "min_success_ratio": 0.95},
        "candidates": [{"symbol": "sh.600000"}],
        "results": [
            {"symbol": "sh.600000", "ok": True},
            {"symbol": "sh.600006", "ok": False, "reason": "fixture_failure"},
        ],
    }
    published = False

    def forbidden_publish(**kwargs):
        nonlocal published
        published = True
        raise AssertionError("blocked scan must not publish normal reports")

    monkeypatch.setattr(module, "DEFAULT_LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(module, "resolve_daily_config", lambda **kwargs: config)
    monkeypatch.setattr(
        module,
        "_load_or_refresh_universe",
        lambda *args, **kwargs: [
            {"symbol": "sh.600000", "name": "甲"},
            {"symbol": "sh.600006", "name": "乙"},
        ],
    )
    monkeypatch.setattr(module, "run_daily_scan", lambda **kwargs: blocked)
    monkeypatch.setattr(module, "write_daily_reports", forbidden_publish)

    exit_code = module.main(
        [
            "--trade-date",
            "2026-07-30",
            "--universe-csv",
            str(tmp_path / "universe.csv"),
            "--no-refresh",
            "--no-send",
        ]
    )

    log_dir = tmp_path / "logs" / "2026-07-30"
    assert exit_code == 1
    assert published is False
    assert (log_dir / "blocked_scan_diagnostics.json").is_file()
    assert (log_dir / "latest_error.json").is_file()
    assert not (log_dir / "latest_manifest.json").exists()
    assert not (log_dir / "latest_message.html").exists()
    assert not (tmp_path / "reports" / "2026-07-30").exists()
