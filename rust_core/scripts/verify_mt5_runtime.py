"""Fail-closed preflight for the current-production-rule 18-symbol MT5 launcher."""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
DELIVERY_SRC = (REPO_ROOT / "delivery" / "src").resolve()
SRC = (ROOT / "src").resolve()

# Production delivery must win even when callers supplied another PYTHONPATH.
for candidate in (SRC, DELIVERY_SRC):
    text = str(candidate)
    while text in sys.path:
        sys.path.remove(text)
    sys.path.insert(0, text)

from chan_recursive_engine.pipeline import l0_whole_priority as rule_module  # noqa: E402
from chan_recursive_engine.pipeline import same_level_delivery as delivery_module  # noqa: E402
from chan_recursive_engine.production_api import expected_mt5_output_files  # noqa: E402
from mt5_sync_engine import resolve_mt5_files_dir  # noqa: E402


EXPECTED_RULE_VERSION = "ver9_legal_whole_priority_v51_cold_recursive_legal_refinement"

EXPECTED_SYMBOLS = (
    "EURUSD", "NZDUSD", "USDJPY", "XAGUSD", "XAUUSD", "澳大利亞指数",
    "标准普尔500指数", "德国40指数", "恒生指数", "恒生科技指数", "日本225指数",
    "美国原油 - 现货.", "美铜", "纳斯达克100", "天然气 - 现货.",
    "中国A50指数 Micro", "比特币", "以太坊",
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
        config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        config = {}
        errors.append(f"config unreadable: {type(exc).__name__}: {exc}")
    errors.extend(validate_config(config))

    rule_file = Path(rule_module.__file__ or "").resolve()
    delivery_file = Path(delivery_module.__file__ or "").resolve()
    if not _is_under(rule_file, DELIVERY_SRC):
        errors.append(f"rule module is not production delivery/src: {rule_file}")
    if not _is_under(delivery_file, DELIVERY_SRC):
        errors.append(f"delivery module is not production delivery/src: {delivery_file}")

    rule_version = str(getattr(rule_module, "RULE_VERSION", "") or "")
    revision = str(delivery_module.sidepath_algorithm_revision() or "")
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

    result = {
        "schema_version": "current_rule_mt5_runtime_preflight_v1",
        "passed": not errors,
        "errors": errors,
        "config": str(config_path.resolve()),
        "symbol_count": len(config.get("symbols") or []),
        "rule_version": rule_version,
        "algorithm_revision": revision,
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
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
