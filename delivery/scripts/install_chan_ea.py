from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DELIVERY_ROOT = ROOT / "delivery"
MQL_DIR = DELIVERY_ROOT / "mql"
SRC = DELIVERY_ROOT / "src"
RUST_SRC = ROOT / "rust_core" / "src"
for _source in (SRC, RUST_SRC):
    if str(_source) not in sys.path:
        sys.path.insert(0, str(_source))

from mt5_sync_support.io import resolve_mt5_files_dir  # noqa:E402


def _load_config(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"config must be a JSON object: {path}")
    return payload


def detect_experts_dir(mt5_files_dir: Path, *, subdir: str = "Chan") -> Path:
    terminal_root = mt5_files_dir.parents[1]
    experts_root = terminal_root / "MQL5" / "Experts"
    text = str(subdir or "").strip()
    return experts_root / text if text else experts_root


def resolve_configured_mt5_files_dir(config_path: Path, override: str = "") -> Path:
    if str(override or "").strip():
        return resolve_mt5_files_dir(override)
    config = _load_config(config_path)
    return resolve_mt5_files_dir(config.get("mt5_files_dir"))


def find_metaeditor(explicit_path: str = "") -> Path | None:
    if str(explicit_path or "").strip():
        path = Path(explicit_path)
        return path if path.exists() else None
    candidates = [
        Path(r"C:\Program Files\MT5 by FOREX.com Global CN\MetaEditor64.exe"),
        Path(r"C:\Program Files\MetaTrader 5\MetaEditor64.exe"),
        Path(r"C:\Program Files (x86)\MetaTrader 5\MetaEditor64.exe"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def install_ea(*, mt5_files_dir: Path, experts_subdir: str, copy_compiled: bool = True) -> dict[str, Path | None]:
    target_dir = detect_experts_dir(mt5_files_dir, subdir=experts_subdir)
    target_dir.mkdir(parents=True, exist_ok=True)
    source_mq5 = MQL_DIR / "ChanAutoTraderEA.mq5"
    source_ex5 = MQL_DIR / "ChanAutoTraderEA.ex5"
    target_mq5 = target_dir / source_mq5.name
    target_ex5 = target_dir / source_ex5.name
    backup_mq5 = _backup_existing(target_mq5)
    backup_ex5 = _backup_existing(target_ex5) if copy_compiled else None
    shutil.copy2(source_mq5, target_mq5)
    copied_ex5: Path | None = None
    if copy_compiled and source_ex5.exists():
        shutil.copy2(source_ex5, target_ex5)
        copied_ex5 = target_ex5
    return {"target_dir": target_dir, "mq5": target_mq5, "ex5": copied_ex5, "backup_mq5": backup_mq5, "backup_ex5": backup_ex5}


def _backup_existing(path: Path) -> Path | None:
    if not path.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = ROOT / "artifacts" / "ea_install_backups" / stamp
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / path.name
    shutil.copy2(path, backup_path)
    return backup_path


def compile_with_metaeditor(*, metaeditor: Path, mq5_path: Path, log_path: Path) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(metaeditor),
        f"/compile:{mq5_path}",
        f"/log:{log_path}",
    ]
    completed = subprocess.run(cmd, cwd=str(mq5_path.parent), check=False)
    if log_path.exists():
        log_text = log_path.read_text(encoding="utf-16", errors="ignore")
        if "Result: 0 errors" in log_text:
            return 0
    return int(completed.returncode)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install ChanAutoTraderEA into the configured MT5 Experts directory.")
    parser.add_argument(
        "--config",
        type=Path,
        default=ROOT / "rust_core" / "config" / "mt5_sync.local.json",
    )
    parser.add_argument("--mt5-files-dir", type=str, default="", help="override config mt5_files_dir")
    parser.add_argument("--experts-subdir", type=str, default="Chan")
    parser.add_argument("--no-copy-ex5", action="store_true")
    parser.add_argument("--compile", action="store_true", help="compile the installed mq5 with MetaEditor64.exe")
    parser.add_argument("--metaeditor", type=str, default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    mt5_files_dir = resolve_configured_mt5_files_dir(args.config, args.mt5_files_dir)
    target_dir = detect_experts_dir(mt5_files_dir, subdir=args.experts_subdir)
    target_mq5 = target_dir / "ChanAutoTraderEA.mq5"
    target_ex5 = target_dir / "ChanAutoTraderEA.ex5"

    print(f"mt5_files_dir={mt5_files_dir}")
    print(f"experts_dir={target_dir}")
    print(f"target_mq5={target_mq5}")
    print(f"target_ex5={target_ex5}")

    if args.dry_run:
        print("installed=False")
        return 0

    result = install_ea(
        mt5_files_dir=mt5_files_dir,
        experts_subdir=args.experts_subdir,
        copy_compiled=not args.no_copy_ex5,
    )
    print(f"installed_mq5={result['mq5']}")
    print(f"installed_ex5={result['ex5'] or ''}")
    print(f"backup_mq5={result['backup_mq5'] or ''}")
    print(f"backup_ex5={result['backup_ex5'] or ''}")

    if args.compile:
        metaeditor = find_metaeditor(args.metaeditor)
        if metaeditor is None:
            raise SystemExit("MetaEditor64.exe not found; pass --metaeditor or omit --compile")
        log_path = ROOT / "artifacts" / "ea_compile" / "install_chan_ea.log"
        rc = compile_with_metaeditor(metaeditor=metaeditor, mq5_path=Path(str(result["mq5"])), log_path=log_path)
        print(f"compile_rc={rc}")
        print(f"compile_log={log_path}")
        if rc != 0:
            return rc
    print("installed=True")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
