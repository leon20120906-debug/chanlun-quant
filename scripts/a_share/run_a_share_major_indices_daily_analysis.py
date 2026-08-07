from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""CLI for the Ver7 A-share eight-major-index 1M structure daily report."""


import argparse
import json
import sys
from pathlib import Path

SCRIPTS_ROOT = Path(__file__).resolve().parent
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from _paths import RUST_CORE_ROOT, add_project_paths  # noqa: E402

add_project_paths()

from a_share_scanner.major_indices import (  # noqa: E402
    load_major_indices_config,
    run_major_indices_daily_locked,
)


DEFAULT_CONFIG = RUST_CORE_ROOT / "config" / "a_share_major_indices_daily.json"


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="run-a-share-major-indices-daily-analysis",
        description="A股8个主要指数1分钟官方结构日报；不发送Telegram。",
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--trade-date", default=None, help="交易日；省略时解析最近已闭合 OPEN 日")
    parser.add_argument("--no-refresh", action="store_true", help="只读指数缓存，不访问网络")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        config = load_major_indices_config(args.config)
        manifest = run_major_indices_daily_locked(
            config=config,
            trade_date=args.trade_date,
            no_refresh=bool(args.no_refresh),
        )
        print(json.dumps(manifest, ensure_ascii=False, indent=2, default=str))
        return 0 if manifest.get("status") in {"SUCCEEDED", "SKIPPED"} else 1
    except Exception as exc:
        failure = {"schema_version": "a_share_major_indices_daily_cli_failure_v1", "ok": False, "status": "FAILED_PREFLIGHT", "reason": str(exc)}
        print(json.dumps(failure, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
