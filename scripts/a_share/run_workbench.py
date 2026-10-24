"""Stock 5-minute official workbench: snapshot, closed-bar watch and offline replay."""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths

add_project_paths()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="股票5分钟K线 → 当前正式走势 → 买卖点；仅本地分析")
    parser.add_argument("--config", type=Path, default=ROOT / "config/a_share_workbench.json")
    parser.add_argument("--symbols", help="逗号分隔股票代码；默认使用配置中的自选池")
    parser.add_argument("--universe", type=Path, help="明确指定要扫描的股票池CSV")
    parser.add_argument("--limit", type=int, help="限制股票池规模")
    parser.add_argument("--no-refresh", action="store_true", help="严格离线，只读本地缓存")
    parser.add_argument("--as-of", help="历史截止时间，如2026-08-10 15:00:00；只用于快照/回放")
    parser.add_argument("--watch", action="store_true", help="持续观察新闭合5分钟K线")
    parser.add_argument("--interval", type=float, help="轮询秒数，默认配置值")
    parser.add_argument("--cycles", type=int, default=0, help="watch轮数；0为持续，Ctrl+C停止")
    parser.add_argument("--replay-bars", type=int, default=0, help="用最近N根闭合5分钟K线逐根离线回放")
    args = parser.parse_args(argv)
    if args.symbols and args.universe:
        parser.error("--symbols 和 --universe 只能选择一个")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit 必须大于0")
    if args.cycles < 0 or args.replay_bars < 0 or (args.interval is not None and args.interval < 1):
        parser.error("轮数/回放根数不能为负，轮询间隔至少1秒")
    if args.watch and (args.as_of or args.replay_bars or args.no_refresh):
        parser.error("--watch 只用于当前数据；历史缓存请使用 --replay-bars 或 --as-of")

    from a_share_scanner.workbench import load_workbench_config, run_workbench_scan
    from chan_recursive_engine.a_share.universe import load_universe_csv

    config = load_workbench_config(args.config)
    if args.symbols:
        symbols = [part.strip() for part in args.symbols.split(",") if part.strip()]
    elif args.universe:
        symbols = [stock.symbol for stock in load_universe_csv(args.universe)]
    else:
        symbols = list(config.get("watchlist") or [])
    if args.limit:
        symbols = symbols[:args.limit]
    if not symbols:
        parser.error("股票列表为空；指定 --symbols 或在配置中填写 watchlist")

    if args.replay_bars:
        # The online adapter owns the replay clock and separate state namespace.
        from a_share_scanner.workbench_replay import replay_workbench
        result = replay_workbench(symbols, config, bars=args.replay_bars, as_of=args.as_of)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0 if result.get("failure_count", 0) == 0 else 1

    interval = float(args.interval or config.get("interval_seconds", 30))
    cycle = 0
    try:
        while True:
            started = time.monotonic()
            result = run_workbench_scan(
                symbols, config, refresh=False if args.no_refresh else None,
                mode="live" if args.watch else "snapshot", as_of=args.as_of,
            )
            print(json.dumps({
                "time": datetime.now().isoformat(timespec="seconds"),
                "rule_version": result.get("rule_version"),
                "stock_count": result.get("stock_count"),
                "success_count": result.get("success_count"),
                "failure_count": result.get("failure_count"),
                "results": result.get("results"),
                "report": str(Path(config["output_root"]) / "latest_scan.json"),
            }, ensure_ascii=False, default=str), flush=True)
            cycle += 1
            if not args.watch or (args.cycles and cycle >= args.cycles):
                return 0 if result.get("failure_count", 0) == 0 else 1
            # No overlapping rounds: slow rounds finish before another begins.
            time.sleep(max(1.0, interval - (time.monotonic() - started)))
    except KeyboardInterrupt:
        print("已停止股票观察；已保存结果保留。")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
