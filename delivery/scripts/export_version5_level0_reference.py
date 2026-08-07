from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from chan_recursive_engine import compute_level0_from_klines


def config_for_profile(profile: str) -> dict[str, object]:
    if profile == "default":
        return {}
    if profile == "relaxed-seg-bsp":
        return {
            "bs_type-seg": ["1", "1p", "2", "2s", "3a", "3b"],
            "bs1_peak-seg": False,
            "bsp2_follow_1-seg": False,
            "bsp3_follow_1-seg": False,
            "max_bs2_rate-seg": 0.9999,
            "min_zs_cnt-seg": 0,
        }
    raise ValueError(f"unsupported profile: {profile}")


def load_rows(path: Path, limit: int) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    return rows[:limit] if limit > 0 else rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Export Version 5 Level0 reference output")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--symbol", default="XAUUSD")
    parser.add_argument("--base-level", default="1M")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--profile", choices=["default", "relaxed-seg-bsp"], default="default")
    args = parser.parse_args()

    level0 = compute_level0_from_klines(
        symbol=args.symbol,
        base_level=args.base_level,
        klines=load_rows(args.input, args.limit),
        config=config_for_profile(args.profile),
    )
    args.output.write_text(
        json.dumps(level0.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
