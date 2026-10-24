from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parents[1]
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
from _paths import REPO_ROOT, add_project_paths  # noqa: E402

add_project_paths()

from a_share_scanner.prediction_evaluation import (  # noqa: E402
    EvaluationConfig,
    evaluate_prediction_steps,
    read_transcript,
    write_evaluation,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="离线评估末端L0内部预判；只写隔离结果，不发送、不改生产指针")
    parser.add_argument("--transcript", type=Path, required=True)
    parser.add_argument("--cache-root", type=Path, default=REPO_ROOT / "var/a_share/cache")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--commission-bps-each-side", type=float, default=3.0)
    parser.add_argument("--min-commission", type=float, default=5.0)
    parser.add_argument("--position-cash", type=float, default=10_000.0)
    parser.add_argument("--slippage-bps-each-side", type=float, default=5.0)
    parser.add_argument("--stamp-tax-sell-bps", type=float, default=5.0)
    parser.add_argument("--transfer-bps-each-side", type=float, default=0.1)
    parser.add_argument("--reward-r-multiple", type=float, default=2.0)
    parser.add_argument("--max-holding-trade-days", type=int, default=5)
    parser.add_argument("--min-completed-independent-episodes", type=int, default=30)
    args = parser.parse_args(argv)
    try:
        config = EvaluationConfig(
            commission_bps_each_side=args.commission_bps_each_side,
            min_commission=args.min_commission,
            position_cash=args.position_cash,
            slippage_bps_each_side=args.slippage_bps_each_side,
            stamp_tax_sell_bps=args.stamp_tax_sell_bps,
            transfer_bps_each_side=args.transfer_bps_each_side,
            reward_r_multiple=args.reward_r_multiple,
            max_holding_trade_days=args.max_holding_trade_days,
            min_completed_independent_episodes=args.min_completed_independent_episodes,
        )
        payload = evaluate_prediction_steps(
            read_transcript(args.transcript), cache_root=args.cache_root, config=config)
        output = write_evaluation(args.output, payload)
        print(json.dumps({
            "status": "SUCCEEDED", "output": str(output.resolve()),
            "no_send": True, "production_state_written": False,
            "independent_episode_count": payload["independent_episode_count"],
            "success_rate_status": payload["success_rate"]["status"],
            "payoff_ratio_status": payload["payoff_ratio"]["status"],
        }, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({"status": "FAILED", "no_send": True,
                          "reason": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
