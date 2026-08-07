from __future__ import annotations

import argparse
from typing import Any

from ..api import build_level0_segments_payload_from_klines
from ..io.data_sources import supported_base_levels_text, supported_data_sources_text
from ..io.source_loader import load_or_fetch_klines
from ..io.writers import dump_json_object


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="chan-recursive")
    sub = parser.add_subparsers(dest="command", required=True)

    dump_l0 = sub.add_parser("dump-l0-json", help="build L0 segments payload and write json")
    _add_kline_args(dump_l0)
    dump_l0.add_argument("--output", required=True, help="output json path")
    return parser


def _add_kline_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-source", default="file", help=f"data source: {supported_data_sources_text()}")
    parser.add_argument("--input", help="required when data-source=file; csv/json kline input")
    parser.add_argument("--symbol", default="", help="symbol for non-file sources or symbol override")
    parser.add_argument(
        "--base-level",
        required=True,
        help=f"base timeframe, supported canonical levels: {supported_base_levels_text()}",
    )
    parser.add_argument("--start-date", default="2025-01-01", help="required for non-file sources, format YYYY-MM-DD")
    parser.add_argument("--end-date", default="", help="required for non-file sources, format YYYY-MM-DD; empty means tomorrow")
    parser.add_argument("--chunk-days", type=int, default=14, help="chunk size for mt5/yfinance")
    parser.add_argument("--market", default="auto", help="market hint: auto/cn/hk/us")
    parser.add_argument("--instrument", default="stock", help="instrument hint for tdx: stock/index")
    parser.add_argument("--max-retry", type=int, default=3, help="retry count for non-file sources")
    parser.add_argument("--max-bars", type=int, default=120000, help="max bars for tdx source")
    parser.add_argument("--yfinance-auto-adjust", action="store_true", help="enable yfinance auto_adjust")


def _symbol_from_klines(klines: list[dict[str, Any]] | list[Any], override: str) -> str:
    if override:
        return override
    if klines:
        first = klines[0]
        symbol = getattr(first, "symbol", "") or (first.get("symbol") if isinstance(first, dict) else "")
        if symbol:
            return str(symbol)
    return "UNKNOWN"


def _run_build_l0(args: argparse.Namespace) -> dict[str, Any]:
    klines, source_meta = load_or_fetch_klines(
        data_source=str(args.data_source),
        input_path=args.input,
        symbol=str(args.symbol),
        base_level=str(args.base_level),
        start_date=str(args.start_date),
        end_date=str(args.end_date),
        chunk_days=int(args.chunk_days),
        market=str(args.market),
        instrument=str(args.instrument),
        max_retry=int(args.max_retry),
        max_bars=int(args.max_bars),
        yfinance_auto_adjust=bool(args.yfinance_auto_adjust),
    )
    symbol = _symbol_from_klines(klines, str(source_meta.get("symbol") or args.symbol))
    payload = build_level0_segments_payload_from_klines(
        symbol=symbol,
        base_level=str(source_meta.get("base_level") or args.base_level),
        klines=klines,
    )
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "dump-l0-json":
        payload = _run_build_l0(args)
        output_path = dump_json_object(payload, args.output)
        print(str(output_path.resolve()))
        return 0

    raise RuntimeError(f"unsupported command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
