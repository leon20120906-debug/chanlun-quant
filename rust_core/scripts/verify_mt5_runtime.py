"""Fail-closed preflight for the current-production-rule 18-symbol MT5 launcher."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
SRC = (ROOT / "src").resolve()

# Production sources must win even when callers supplied another PYTHONPATH.
while str(SRC) in sys.path:
    sys.path.remove(str(SRC))
sys.path.insert(0, str(SRC))

from mt5_rule_source import activate_mt5_rule_source  # noqa: E402

DELIVERY_SRC = activate_mt5_rule_source(REPO_ROOT)

from chan_recursive_engine._release import EXPECTED_RULE_VERSION, PROJECT_VERSION  # noqa: E402
from chan_recursive_engine.pipeline import l0_whole_priority as rule_module  # noqa: E402
from chan_recursive_engine.pipeline import same_level_delivery as delivery_module  # noqa: E402
from chan_recursive_engine.production_api import (  # noqa: E402
    MT5_L2_OUTPUT_SCOPE, expected_mt5_output_files, mt5_sidepath_algorithm_revision,
)
from mt5_sync_engine import load_config, resolve_mt5_files_dir  # noqa: E402
from mt5_sync_support.io import resolve_mt5_terminal_executable  # noqa: E402




EXPECTED_SYMBOLS = (
    "比特币", "以太坊", "XAGUSD", "EURUSD", "标准普尔500指数", "USDJPY",
    "XAUUSD", "德国40指数", "纳斯达克100", "日本225指数",
    "美国原油 - 现货.", "NZDUSD", "美铜", "恒生指数",
    "中国A50指数 Micro", "天然气 - 现货.", "澳大利亞指数", "恒生科技指数",
)


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def validate_config(config: dict) -> list[str]:
    errors: list[str] = []
    if tuple(config.get("symbols") or ()) != EXPECTED_SYMBOLS:
        errors.append("config symbols must equal the fixed 18-symbol list")
    if list(config.get("base_levels") or []) != ["1M"]:
        errors.append("config base_levels must equal ['1M']")
    if str(config.get("higher_level_engine") or "").lower() != "sidepath":
        errors.append("config higher_level_engine must be sidepath")
    if config.get("mt5_broker_enabled") is not True:
        errors.append("config mt5_broker_enabled must be true")
    if config.get("validate_mt5_json_contracts") is not True:
        errors.append("config validate_mt5_json_contracts must be true")
    if config.get("minute_signals_enabled") is not True:
        errors.append("config minute_signals_enabled must be true")
    workers = config.get("minute_signal_monitor_max_workers")
    if type(workers) is not int or not 1 <= workers <= 3:
        errors.append("config minute_signal_monitor_max_workers must be between 1 and 3")
    try:
        if not 0.1 <= float(config.get("minute_signal_monitor_poll_seconds")) <= 5.0:
            raise ValueError
    except (TypeError, ValueError):
        errors.append("config minute_signal_monitor_poll_seconds must be between 0.1 and 5")
    pinned_profiles = sorted(
        str(key) for key in config if re.fullmatch(r"v\d+_profile", str(key), re.I)
    )
    if pinned_profiles:
        errors.append(
            "version-locked config profile is forbidden: " + ", ".join(pinned_profiles)
        )
    return errors


def validate_rule_identity(rule_version: str, revision: str) -> list[str]:
    errors: list[str] = []
    if rule_version != EXPECTED_RULE_VERSION:
        errors.append(
            f"production RULE_VERSION must equal {EXPECTED_RULE_VERSION}: {rule_version!r}"
        )
    if re.fullmatch(r"sha256:[0-9a-f]{64}", revision) is None:
        errors.append(f"invalid production algorithm revision: {revision!r}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument(
        "--rust-bin", type=Path,
        default=ROOT / "target" / "release" / "seg_runner.exe",
    )
    args = parser.parse_args()

    config_path = args.config if args.config.is_absolute() else ROOT / args.config
    rust_bin = args.rust_bin if args.rust_bin.is_absolute() else ROOT / args.rust_bin
    cache_filter = rust_bin.with_name("cache_filter.exe")
    errors: list[str] = []
    try:
        config = load_config(config_path)
    except Exception as exc:
        config = {}
        errors.append(f"config unreadable: {type(exc).__name__}: {exc}")
    errors.extend(validate_config(config))
    minute_files = [
        *sorted((ROOT / "src/chan_bsp/live_generator").glob("*.py")),
        ROOT / "src/chan_bsp/macd.py",
        ROOT / "src/mt5_sync_support/live_bsp_publication.py",
        ROOT / "src/mt5_sync_support/mt5_broker.py",
        ROOT / "src/mt5_sync_support/link_health.py",
        ROOT / "src/mt5_sync_support/failure_classification.py",
        ROOT / "src/mt5_sync_support/native_evidence.py",
        ROOT / "src/mt5_sync_engine.py",
        ROOT / "scripts/run_mt5_periodic_sync.py",
        ROOT / "src/mt5_sync_support/runtime.py",
        ROOT / "src/mt5_sync_support/minute_feed.py",
        ROOT / "src/mt5_sync_support/minute_monitor.py",
        ROOT / "src/mt5_sync_support/bsp_dashboard.py",
        ROOT / "src/mt5_sync_support/minute_signals.py",
        ROOT / "scripts/run_mt5_minute_monitor.py",
        ROOT / "scripts/start_mt5_runtime.ps1",
        config_path,
    ]
    minute_hash = hashlib.sha256()
    for path in minute_files:
        if not path.is_file():
            errors.append(f"missing minute runtime source: {path}")
            continue
        minute_hash.update((str(path.relative_to(REPO_ROOT)) if path.is_relative_to(REPO_ROOT)
                            else str(path)).encode("utf-8"))
        minute_hash.update(path.read_bytes())
    minute_revision = "sha256:" + minute_hash.hexdigest()
    analysis_timeouts_enabled = config.get("analysis_timeouts_enabled", True)
    if type(analysis_timeouts_enabled) is not bool:
        errors.append("analysis_timeouts_enabled must be a boolean")
        analysis_timeouts_enabled = True
    timeout_fields = {
        name: config.get(name)
        for name in (
            "rust_timeout_seconds", "job_timeout_seconds", "fetch_chunk_timeout_seconds",
            "stage_read_timeout_seconds", "final_job_wall_timeout_seconds",
            "sidepath_l0_to_l4_timeout_seconds", "rest_between_cycles_seconds",
            "sidepath_cold_full_budget_seconds", "sidepath_rebaseline_budget_seconds",
            "sidepath_incremental_budget_seconds", "sidepath_postprocess_reserve_seconds",
        )
    }
    try:
        sidepath_timeout = float(timeout_fields["sidepath_l0_to_l4_timeout_seconds"] or 0)
        job_timeout = float(timeout_fields["job_timeout_seconds"] or 0)
        if sidepath_timeout <= 0 or (job_timeout > 0 and sidepath_timeout > job_timeout):
            raise ValueError("sidepath timeout must be positive and no greater than job timeout")
        mode_budgets = [
            float(timeout_fields[name] or sidepath_timeout)
            for name in ("sidepath_cold_full_budget_seconds", "sidepath_rebaseline_budget_seconds", "sidepath_incremental_budget_seconds")
        ]
        reserve = float(timeout_fields["sidepath_postprocess_reserve_seconds"] or 0)
        if any(value <= 0 or value > sidepath_timeout for value in mode_budgets):
            raise ValueError("sidepath mode budgets must be positive and no greater than sidepath timeout")
        if reserve < 0 or reserve >= sidepath_timeout:
            raise ValueError("sidepath postprocess reserve must fit inside sidepath timeout")
    except (TypeError, ValueError) as exc:
        errors.append(f"invalid effective timeout configuration: {exc}")

    if not analysis_timeouts_enabled:
        for name in (
            "job_timeout_seconds", "final_job_wall_timeout_seconds",
            "sidepath_l0_to_l4_timeout_seconds", "sidepath_cold_full_budget_seconds",
            "sidepath_rebaseline_budget_seconds", "sidepath_incremental_budget_seconds",
            "sidepath_postprocess_reserve_seconds",
        ):
            timeout_fields[name] = 0

    rule_file = Path(rule_module.__file__ or "").resolve()
    delivery_file = Path(delivery_module.__file__ or "").resolve()
    if not _is_under(rule_file, DELIVERY_SRC):
        errors.append(f"rule module is not production delivery/src: {rule_file}")
    if not _is_under(delivery_file, DELIVERY_SRC):
        errors.append(f"delivery module is not production delivery/src: {delivery_file}")

    from chan_recursive_engine._release import R4F_ENABLED
    if R4F_ENABLED:
        from chan_recursive_engine.pipeline.r4f import production as r4f
        if not _is_under(Path(r4f.__file__).resolve(), DELIVERY_SRC) or not __debug__:
            errors.append("R4F requires the verified cycle package and Python assertions")
    rule_version = str(getattr(rule_module, "RULE_VERSION", "") or "")
    revision = mt5_sidepath_algorithm_revision()
    errors.extend(validate_rule_identity(rule_version, revision))
    if not rust_bin.is_file():
        errors.append(f"missing Rust binary: {rust_bin}")
    if not cache_filter.is_file():
        errors.append(f"missing Rust binary: {cache_filter}")
    if importlib.util.find_spec("MetaTrader5") is None:
        errors.append("Python package MetaTrader5 is unavailable")

    mt5_dir = ""
    try:
        raw = str(config.get("mt5_files_dir") or "AUTO").strip()
        resolved = resolve_mt5_files_dir(None) if raw.upper() == "AUTO" else Path(raw)
        if not resolved.is_absolute():
            resolved = ROOT / resolved
        resolved = resolved.resolve()
        mt5_dir = str(resolved)
        if not resolved.is_dir():
            errors.append(f"MT5 Files directory does not exist: {resolved}")
    except Exception as exc:
        errors.append(f"MT5 Files resolution failed: {type(exc).__name__}: {exc}")

    broker_mt5_dir = mt5_dir
    if str(config.get("mt5_broker_files_dir") or "").strip():
        broker_path = Path(str(config["mt5_broker_files_dir"]))
        if not broker_path.is_absolute():
            broker_path = ROOT / broker_path
        broker_path = broker_path.resolve()
        broker_mt5_dir = str(broker_path)
        if not broker_path.is_dir():
            errors.append(f"MT5 broker terminal Files directory does not exist: {broker_path}")

    terminal_executable = ""
    try:
        raw_terminal = str(config.get("mt5_terminal_executable") or "").strip()
        if raw_terminal and raw_terminal.upper() != "AUTO":
            terminal_path = Path(raw_terminal)
            if not terminal_path.is_absolute():
                terminal_path = ROOT / terminal_path
            resolved_terminal = resolve_mt5_terminal_executable(terminal_path)
            terminal_executable = str(resolved_terminal or "")
    except Exception as exc:
        errors.append(f"MT5 terminal executable resolution failed: {type(exc).__name__}: {exc}")

    result = {
        "schema_version": "current_rule_mt5_runtime_preflight_v1",
        "passed": not errors,
        "errors": errors,
        "config": str(config_path.resolve()),
        "symbol_count": len(config.get("symbols") or []),
        "symbols": list(config.get("symbols") or []),
        "project_version": PROJECT_VERSION,
        "rule_version": rule_version,
        "algorithm_revision": revision,
        "minute_runtime_revision": minute_revision,
        "output_scope": MT5_L2_OUTPUT_SCOPE,
        "delivery_source": str(DELIVERY_SRC),
        "rule_module": str(rule_file),
        "delivery_module": str(delivery_file),
        "higher_level_engine": config.get("higher_level_engine"),
        "official_mt5_files_per_symbol": len(expected_mt5_output_files("sidepath")),
        "output_dir": config.get("output_dir"),
        "mt5_files_dir": mt5_dir,
        "mt5_broker_files_dir": broker_mt5_dir,
        "rust_bin": str(rust_bin.resolve()),
        "cache_filter": str(cache_filter.resolve()),
        "python": sys.executable,
        "analysis_timeouts_enabled": analysis_timeouts_enabled,
        "effective_timeouts": timeout_fields,
        "mt5_terminal_executable": terminal_executable or "AUTO",
        "config_encoding": "utf-8-sig",
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
