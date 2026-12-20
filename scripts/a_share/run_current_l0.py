"""Run one local scan, or launch the scheduled confirmed-buy report."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for source in (ROOT / "delivery/src", ROOT / "rust_core/src"):
    if str(source) not in sys.path:
        sys.path.insert(0, str(source))

from a_share_scanner.current_scan import run_current_scan  # noqa: E402


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="A股 5分钟当下 L0 买卖点扫描")
    parser.add_argument("--daily", action="store_true", help="交易日收盘任务，刷新全池并向既有 Telegram 发送买点正文和图册")
    parser.add_argument("--intraday", action="store_true", help="维护一类点并跟踪首次回试，二卖限已核验可卖持仓，收盘停止，不发送消息")
    parser.add_argument("--symbols", nargs="+", help="股票代码，不提供本参数时扫描沪深股票池")
    parser.add_argument("--positions", type=Path, help="真实持仓账本 JSON，未提供时只查买点")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--offline", action="store_true", help="只读本地缓存，禁止行情联网")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.daily or args.intraday:
        if (args.daily and args.intraday) or args.symbols or args.offline or args.positions or args.output_dir:
            parser.error("--daily 和 --intraday 分别独立运行，不与手动参数混用")
        sys.path.insert(0, str(ROOT / "scripts"))
        from a_share.current_daily import launch
        return launch(ROOT, intraday=True) if args.intraday else launch(ROOT)
    output = args.output_dir or ROOT / "var/output/a_share_current_l0"
    if not args.offline:
        sys.path.insert(0, str(ROOT / "scripts"))
        from a_share.current_diagnostics import prepare_diagnostics
        prepare_diagnostics(ROOT / "var/a_share", manual=True)
    payload = run_current_scan(
        repo_root=ROOT,
        output_dir=output,
        symbols=args.symbols or (),
        offline=args.offline,
        positions_path=args.positions,
    )
    print(json.dumps({
        "output": str(output.resolve()),
        "watch": str(output.resolve() / "watch.html"),
        "symbols": payload["symbol_count"],
        "close": payload["expected_bar_time"],
        "earlier_bars": payload["earlier_bar_count"],
        "recommendations": len(payload["recommendations"]),
        "failures": payload["failure_count"],
        "position_warning": payload.get("position_warning"),
    }, ensure_ascii=False))
    return 0 if payload["success_count"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
