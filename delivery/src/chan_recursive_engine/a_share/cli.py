from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .batch_runner import run_daily_scan
from .dry_run import run_dry_run
from .report import write_daily_reports
from .universe import dump_universe_csv, fetch_sh_sz_universe, load_universe_csv


PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "a_share_daily_recommendation.json"


def load_config(path: str | Path) -> dict[str, Any]:
    file_path = Path(path)
    if not file_path.exists():
        return {}
    return dict(json.loads(file_path.read_text(encoding="utf-8")))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="a-share-daily-recommendation")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--universe-csv", type=Path, default=None)
    parser.add_argument("--symbols", nargs="*", default=None)
    parser.add_argument("--end-date", default="")
    parser.add_argument("--max-workers", type=int, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--cache-root", type=Path, default=None)
    parser.add_argument("--top-n", type=int, default=None)
    parser.add_argument("--watch-n", type=int, default=None)
    parser.add_argument("--no-refresh", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--save-universe-csv", type=Path, default=None)
    parser.add_argument("--executor", choices=["thread", "process"], default=None)
    return parser


def _apply_overrides(config: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    merged = dict(config)
    if args.end_date:
        merged["end_date"] = str(args.end_date)
    if args.max_workers is not None:
        merged["max_workers"] = int(args.max_workers)
    if args.output_dir is not None:
        merged["output_dir"] = str(args.output_dir)
    if args.cache_root is not None:
        merged["cache_root"] = str(args.cache_root)
    if args.top_n is not None:
        merged["top_n"] = int(args.top_n)
    if args.watch_n is not None:
        merged["watch_n"] = int(args.watch_n)
    if args.no_refresh:
        merged["refresh"] = False
    if args.executor is not None:
        merged["executor"] = str(args.executor)
    return merged


def _load_stocks(args: argparse.Namespace):
    if args.symbols:
        from .models import StockMeta
        from .universe import normalize_universe

        rows = normalize_universe([StockMeta(symbol=item) for item in args.symbols])
    elif args.universe_csv is not None:
        rows = load_universe_csv(args.universe_csv)
    else:
        rows = fetch_sh_sz_universe(day=str(args.end_date or ""))
    offset = max(0, int(args.offset or 0))
    limit = args.limit
    sliced = rows[offset:] if offset else rows
    if limit is not None:
        sliced = sliced[: max(0, int(limit))]
    if args.save_universe_csv is not None:
        dump_universe_csv(rows, args.save_universe_csv)
    return sliced


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    config = _apply_overrides(load_config(args.config), args)
    output_dir = str(config.get("output_dir") or PROJECT_ROOT / "output" / "a_share_daily")
    trade_date = str(config.get("end_date") or datetime.now().strftime("%Y-%m-%d"))
    if args.dry_run:
        result = run_dry_run(output_dir=output_dir, trade_date=trade_date, config=config)
        print(
            json.dumps(
                {
                    "summary": {
                        "mode": result["mode"],
                        "trade_date": result["trade_date"],
                        "candidate_count": result["candidate_count"],
                        "result_count": result["result_count"],
                    },
                    "files": result["files"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    stocks = _load_stocks(args)
    result = run_daily_scan(stocks=stocks, config=config)
    paths = write_daily_reports(
        candidates=list(result["candidates"]),
        results=list(result["results"]),
        output_dir=output_dir,
        trade_date=trade_date,
        meta={
            "config_path": str(args.config),
            "stock_count": int(result["stock_count"]),
            "success_count": int(result["success_count"]),
            "failure_count": int(result["failure_count"]),
        },
    )
    print(json.dumps({"summary": {k: v for k, v in result.items() if k not in {"candidates", "results"}}, "files": paths}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
