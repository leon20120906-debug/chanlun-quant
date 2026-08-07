from __future__ import annotations

import json
from datetime import datetime
from functools import lru_cache
from typing import Any


@lru_cache(maxsize=1_000_000)
def parse_segment_time_text_cached(text: str) -> datetime:
    normalized = text.strip().replace("T", " ").replace("Z", "")
    if not normalized:
        raise ValueError("empty segment time")
    try:
        if len(normalized) >= 10 and normalized[4] in {"-", "."} and normalized[7] in {"-", "."}:
            year = int(normalized[0:4]); month = int(normalized[5:7]); day = int(normalized[8:10])
            if len(normalized) >= 16 and normalized[10] == " ":
                hour = int(normalized[11:13]); minute = int(normalized[14:16]); second = int(normalized[17:19]) if len(normalized) >= 19 else 0
                return datetime(year, month, day, hour, minute, second)
            return datetime(year, month, day)
    except (TypeError, ValueError):
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M", "%Y-%m-%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(normalized, fmt)
        except ValueError:
            continue
    raise ValueError(f"invalid segment time: {text}")


def parse_segment_time_text(value: Any) -> datetime:
    return parse_segment_time_text_cached(str(value or ""))


def format_mt5_display_time(value: Any) -> str:
    return parse_segment_time_text(value).strftime("%Y.%m.%d %H:%M:%S")


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
