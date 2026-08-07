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

    assert "沪深A股正式规则买卖点扫描 2026-06-04" in message
    assert "浦发银行" in message
    assert "analysis_lane=historical_morphology" in message
    assert "first_observed_trade_date=2026-05-20" in message
    assert "historical_claim_revision=claim-r1" in message
    assert "平安银行" in message
    assert "[historical_confirmed_buy | historical confirmed buy]: 1" in message
    assert "[current_watch_sell | current watch sell]: 1" in message
    assert "不含北交所" in message
    assert "历史二买/二卖按形态确认" in message
    assert "当下二买/二卖仍须实时一类锚点和区间套确认" in message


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
