from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Normalize Dukascopy m1 CSV into Version 5/Rust input CSV")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    with args.input.open("r", encoding="utf-8", newline="") as src, args.output.open(
        "w", encoding="utf-8", newline=""
    ) as dst:
        reader = csv.DictReader(src)
        writer = csv.writer(dst)
        writer.writerow(["time", "open", "high", "low", "close", "idx"])
        for idx, row in enumerate(reader):
            ts = int(row["timestamp"]) / 1000
            dt = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            writer.writerow([dt, row["open"], row["high"], row["low"], row["close"], idx])


if __name__ == "__main__":
    main()
