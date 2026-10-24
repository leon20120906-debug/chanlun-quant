from __future__ import annotations

from datetime import datetime
from operator import itemgetter
from typing import Any, Iterable, Mapping

from .chan_core.Common.CEnum import DATA_FIELD, KL_TYPE
from .chan_core.Common.CTime import CTime
from .chan_core.KLine.KLine_Unit import CKLine_Unit
from .io.models import KlineRecord
from .levels import BASE_LEVEL_MAP


def parse_base_level(base_level: str) -> tuple[str, KL_TYPE]:
    text = str(base_level or "").strip().upper()
    if text not in BASE_LEVEL_MAP:
        raise ValueError(f"unsupported base level: {base_level}")
    return text, BASE_LEVEL_MAP[text]


def parse_record_time(inp: str) -> CTime:
    text = str(inp or "").strip().replace(".0", "")
    if (
        len(text) >= 19
        and text[4] == "-"
        and text[7] == "-"
        and text[10] == " "
        and text[13] == ":"
        and text[16] == ":"
    ):
        return CTime(
            int(text[:4]),
            int(text[5:7]),
            int(text[8:10]),
            int(text[11:13]),
            int(text[14:16]),
            int(text[17:19]),
        )
    if len(text) >= 16 and text[4] == "-" and text[7] == "-" and text[10] == " " and text[13] == ":":
        return CTime(
            int(text[:4]),
            int(text[5:7]),
            int(text[8:10]),
            int(text[11:13]),
            int(text[14:16]),
        )
    text = text.replace("-", "").replace(":", "").replace(" ", "")
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) >= 14:
        year, month, day = int(digits[:4]), int(digits[4:6]), int(digits[6:8])
        hour, minute, second = int(digits[8:10]), int(digits[10:12]), int(digits[12:14])
        return CTime(year, month, day, hour, minute, second)
    if len(digits) >= 12:
        year, month, day = int(digits[:4]), int(digits[4:6]), int(digits[6:8])
        hour, minute = int(digits[8:10]), int(digits[10:12])
        return CTime(year, month, day, hour, minute)
    if len(digits) >= 8:
        year, month, day = int(digits[:4]), int(digits[4:6]), int(digits[6:8])
        return CTime(year, month, day, 0, 0)
    raise ValueError(f"unable to parse time: {inp}")


def parse_sortable_datetime(inp: str) -> datetime:
    text = str(inp or "").strip().replace(".0", "")
    digits = "".join(ch for ch in text if ch.isdigit())
    for length, fmt in ((14, "%Y%m%d%H%M%S"), (12, "%Y%m%d%H%M"), (8, "%Y%m%d")):
        if len(digits) >= length:
            return datetime.strptime(digits[:length], fmt)
    raise ValueError(f"unable to parse datetime: {inp}")


def sortable_time_key(inp: str) -> int:
    text = str(inp or "").strip().replace(".0", "")
    if len(text) >= 19 and text[4] == "-" and text[7] == "-" and text[10] == " ":
        return int(text[:4] + text[5:7] + text[8:10] + text[11:13] + text[14:16] + text[17:19])
    if len(text) >= 16 and text[4] == "-" and text[7] == "-" and text[10] == " ":
        return int(text[:4] + text[5:7] + text[8:10] + text[11:13] + text[14:16]) * 100
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) >= 14:
        return int(digits[:14])
    if len(digits) >= 12:
        return int(digits[:12]) * 100
    if len(digits) >= 8:
        return int(digits[:8]) * 1_000_000
    raise ValueError(f"unable to parse datetime: {inp}")


def normalize_time_text(time_obj: CTime) -> str:
    return time_obj.to_str().replace("/", "-")


def klines_to_klu(klines: Iterable[KlineRecord | Mapping[str, Any]]) -> list[CKLine_Unit]:
    normalized_with_keys: list[tuple[int, KlineRecord]] = []
    ordered = True
    last_key: int | None = None
    for row in klines:
        normalized = row if isinstance(row, KlineRecord) else KlineRecord.from_mapping(row)
        sort_key = sortable_time_key(normalized.time)
        if last_key is not None and sort_key < last_key:
            ordered = False
        last_key = sort_key
        normalized_with_keys.append((sort_key, normalized))
    if not ordered:
        normalized_with_keys.sort(key=itemgetter(0))

    items: list[CKLine_Unit] = []
    for _, row in normalized_with_keys:
        item = CKLine_Unit(
            {
                DATA_FIELD.FIELD_TIME: parse_record_time(row.time),
                DATA_FIELD.FIELD_OPEN: float(row.open),
                DATA_FIELD.FIELD_HIGH: float(row.high),
                DATA_FIELD.FIELD_LOW: float(row.low),
                DATA_FIELD.FIELD_CLOSE: float(row.close),
                DATA_FIELD.FIELD_VOLUME: float(row.volume),
            }
        )
        items.append(item)
    return items
