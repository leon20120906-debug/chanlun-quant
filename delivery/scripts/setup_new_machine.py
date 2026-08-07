from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MQL_DIR = ROOT / "mql"
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from chan_recursive_engine.cli.mt5_periodic_sync import resolve_mt5_files_dir  # noqa:E402


def _parse_symbols(values: list[str] | None) -> list[str] | None:
    if not values:
        return None
    resolved: list[str] = []
    for value in values:
        for part in str(value).split(","):
            text = str(part).strip()
            if text:
                resolved.append(text)
    return resolved or None


def _load_defaults(config_path: Path) -> dict:
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"config must be object: {config_path}")
    return payload


def _detect_indicator_dir(files_dir: Path, *, subdir: str) -> Path:
    terminal_root = files_dir.parents[1]
    indicator_root = terminal_root / "MQL5" / "Indicators"
    if str(subdir).strip():
        return indicator_root / str(subdir).strip()
    return indicator_root


def _copy_indicator(indicator_dir: Path) -> list[Path]:
    indicator_dir.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    for name in (
        "ChanMt5Common.mqh",
        "DrawChanSegments.mq5",
        "DrawChanSegments.ex5",
        "DrawChanCenters.mq5",
        "DrawChanCenters.ex5",
        "DrawChanSignals.mq5",
        "DrawChanSignals.ex5",
        "DrawChanLinesv1.mq5",
        "DrawChanLinesv1.ex5",
    ):
        src = MQL_DIR / name
        if not src.exists():
            continue
        dst = indicator_dir / name
        shutil.copyfile(src, dst)
        copied.append(dst)
    return copied


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prepare chan.py_ver4 for a new Windows/MT5 machine.")
    parser.add_argument("--config", type=Path, default=ROOT / "config" / "mt5_sync.defaults.json")
    parser.add_argument("--local-config", type=Path, default=ROOT / "config" / "mt5_sync.local.json")
    parser.add_argument("--mt5-files-dir", type=str, default="")
    parser.add_argument("--symbols", nargs="*")
    parser.add_argument("--install-indicator", action="store_true")
    parser.add_argument("--indicator-subdir", type=str, default="Free Indicators")
    args = parser.parse_args(argv)

    defaults = _load_defaults(args.config)
    mt5_files_dir = resolve_mt5_files_dir(args.mt5_files_dir or defaults.get("mt5_files_dir"))
    local_payload = dict(defaults)
    local_payload["mt5_files_dir"] = str(mt5_files_dir)
    symbols = _parse_symbols(args.symbols)
    if symbols:
        local_payload["symbols"] = symbols

    args.local_config.parent.mkdir(parents=True, exist_ok=True)
    args.local_config.write_text(json.dumps(local_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    copied: list[Path] = []
    indicator_dir = None
    if args.install_indicator:
        indicator_dir = _detect_indicator_dir(mt5_files_dir, subdir=args.indicator_subdir)
        copied = _copy_indicator(indicator_dir)

    (ROOT / "artifacts").mkdir(parents=True, exist_ok=True)

    print("setup_new_machine 完成")
    print(f"project_root={ROOT}")
    print(f"local_config={args.local_config}")
    print(f"mt5_files_dir={mt5_files_dir}")
    if indicator_dir is not None:
        print(f"indicator_dir={indicator_dir}")
        print(f"copied_indicator_count={len(copied)}")
    print("next_cmd_once=scripts\\run_mt5_sync_once.cmd --symbols XAUUSD")
    print("next_cmd_daemon=scripts\\run_mt5_sync_half_hourly.cmd")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
