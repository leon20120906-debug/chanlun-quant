from __future__ import annotations

from typing import Any, Sequence


def merge_kline_rows(chunks: Sequence[Sequence[dict[str, Any]]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for rows in chunks:
        for row in rows:
            key = str(row.get("time") or "").strip()
            if not key:
                continue
            merged[key] = dict(row)
    return [merged[key] for key in sorted(merged.keys())]
