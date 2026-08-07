from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .models import KlineRecord


SUPPORTED_SUFFIXES = {".csv", ".json"}


def load_klines(path: str | Path) -> list[KlineRecord]:
    file_path = Path(path)
    suffix = file_path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ValueError(f"unsupported input format: {suffix}")
    if suffix == ".csv":
        return _load_csv(file_path)
    return _load_json(file_path)


def _load_csv(path: Path) -> list[KlineRecord]:
    records: list[KlineRecord] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            normalized = dict(row)
            normalized.setdefault("symbol", row.get("code") or row.get("symbol") or "")
            records.append(KlineRecord.from_mapping(normalized))
    return records


def _load_json(path: Path) -> list[KlineRecord]:
    with path.open("r", encoding="utf-8") as handle:
        payload: Any = json.load(handle)
    if isinstance(payload, dict):
        if isinstance(payload.get("klines"), list):
            payload = payload["klines"]
        elif isinstance(payload.get("data"), list):
            payload = payload["data"]
        else:
            raise ValueError("json input must contain a list or a 'klines'/'data' list")
    if not isinstance(payload, list):
        raise ValueError("json input must be a list")
    return [KlineRecord.from_mapping(item) for item in payload]
