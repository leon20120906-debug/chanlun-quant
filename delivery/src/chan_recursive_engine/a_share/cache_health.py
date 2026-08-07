"""Single-read cache health inspection for the production A-share boundary.

The supervisor uses this module before it starts the scanner child.  The
inspector reads each expected cache file once, computes its digest from the
same bytes, and validates the decoded OHLCV rows without mutating anything.
The resulting JSON-safe report can be persisted as ``cache_preflight.json``
and reused by callers that need an inventory or a failure explanation.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .kline_cache import (
    KlineValidationError,
    cache_path_for_symbol,
    decode_cache_payload_bytes,
    validate_kline_rows,
)
from .universe import normalize_cn_symbol


CACHE_HEALTH_SCHEMA_VERSION = "a_share_cache_health_v1"


def _symbols(values: Iterable[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        value = raw.get("symbol") if isinstance(raw, Mapping) else raw
        symbol = normalize_cn_symbol(str(value or "").strip().lower())
        if symbol and symbol not in seen:
            seen.add(symbol)
            result.append(symbol)
    return sorted(result)


def _file_digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _read_and_validate(
    path: Path,
    *,
    expected_symbol: str,
    base_level: str,
    bar_time_semantics: str,
    market: str,
    min_rows: int,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "path": str(path),
        "file": path.name,
        "symbol": expected_symbol,
        "ok": False,
    }
    try:
        raw_bytes = path.read_bytes()
        result["size"] = len(raw_bytes)
        result["sha256"] = _file_digest(raw_bytes)
        payload = decode_cache_payload_bytes(raw_bytes)
        if not isinstance(payload, Mapping):
            raise KlineValidationError("cache payload must be an object")
        rows = payload.get("rows")
        if not isinstance(rows, list):
            raise KlineValidationError("cache rows must be a list")
        for index, row in enumerate(rows):
            if not isinstance(row, Mapping):
                raise KlineValidationError(f"cache row {index} must be an object")
            row_symbol = row.get("symbol")
            if row_symbol not in (None, "") and normalize_cn_symbol(str(row_symbol)) != expected_symbol:
                raise KlineValidationError(
                    f"cache row symbol mismatch at row {index}: {row_symbol} != {expected_symbol}"
                )
        metadata_symbol = payload.get("symbol")
        if metadata_symbol not in (None, ""):
            normalized_metadata = normalize_cn_symbol(str(metadata_symbol))
            if normalized_metadata != expected_symbol:
                raise KlineValidationError(
                    f"cache symbol metadata mismatch: {normalized_metadata} != {expected_symbol}"
                )
        metadata_level = payload.get("base_level")
        if metadata_level not in (None, "") and str(metadata_level).upper() != str(base_level).upper():
            raise KlineValidationError("cache base_level metadata mismatch")
        metadata_semantics = payload.get("bar_time_semantics")
        if (
            metadata_semantics not in (None, "")
            and str(metadata_semantics).strip().lower()
            != str(bar_time_semantics or "end").strip().lower()
        ):
            raise KlineValidationError("cache bar_time_semantics metadata mismatch")
        metadata_market = payload.get("market")
        if (
            metadata_market not in (None, "")
            and str(metadata_market).strip().lower()
            != str(market or "cn_sh_sz").strip().lower()
        ):
            raise KlineValidationError("cache market metadata mismatch")
        if payload.get("row_count") not in (None, ""):
            try:
                if int(payload["row_count"]) != len(rows):
                    raise KlineValidationError("cache row_count metadata mismatch")
            except (TypeError, ValueError) as exc:
                raise KlineValidationError("cache row_count metadata is invalid") from exc
        validated = validate_kline_rows(
            rows,
            base_level=base_level,
            bar_time_semantics=str(bar_time_semantics or "end"),
            market=str(market or "cn_sh_sz"),
        )
        if len(validated) < max(0, int(min_rows)):
            raise KlineValidationError(
                f"cache has {len(validated)} rows; minimum is {int(min_rows)}"
            )
        result.update(
            {
                "ok": True,
                "row_count": len(validated),
                "actual_range": {
                    "start": str(validated[0].get("time") if validated else ""),
                    "end": str(validated[-1].get("time") if validated else ""),
                },
                "bar_time_semantics": str(
                    payload.get("bar_time_semantics") or bar_time_semantics
                ),
                "market": str(payload.get("market") or market),
            }
        )
    except (OSError, UnicodeError, TypeError, ValueError, json.JSONDecodeError) as exc:
        result["reason"] = f"{type(exc).__name__}: {exc}"
    return result


def inspect_cache_health(
    *,
    cache_root: str | Path,
    symbols: Sequence[Any] | Iterable[Any],
    base_level: str = "5M",
    bar_time_semantics: str = "end",
    market: str = "cn_sh_sz",
    min_rows: int = 0,
    require_exact_set: bool = True,
) -> dict[str, Any]:
    """Read and validate all expected cache files exactly once.

    The function is intentionally read-only.  ``files`` contains a digest and
    the validation result for every expected file, including missing files;
    no caller needs to open the cache again to build an inventory or explain a
    failed preflight.
    """

    root = Path(cache_root)
    level = str(base_level or "5M").upper()
    expected = _symbols(symbols)
    level_dir = root / level
    files: list[dict[str, Any]] = []
    for symbol in expected:
        path = cache_path_for_symbol(root, symbol, level)
        if not path.is_file():
            files.append(
                {
                    "path": str(path),
                    "file": path.name,
                    "symbol": symbol,
                    "ok": False,
                    "reason": "missing_cache_file",
                }
            )
            continue
        files.append(
            _read_and_validate(
                path,
                expected_symbol=symbol,
                base_level=level,
                bar_time_semantics=bar_time_semantics,
                market=market,
                min_rows=min_rows,
            )
        )

    expected_names = {cache_path_for_symbol(root, symbol, level).name for symbol in expected}
    actual_json = sorted(level_dir.glob("*.json")) if level_dir.is_dir() else []
    unexpected = [path for path in actual_json if path.name not in expected_names]
    for path in unexpected:
        files.append(
            {
                "path": str(path),
                "file": path.name,
                "ok": False,
                "reason": "unexpected_cache_file",
            }
        )

    invalid = [item for item in files if item.get("ok") is not True]
    exact_set_passed = not unexpected if require_exact_set else True
    payload: dict[str, Any] = {
        "schema_version": CACHE_HEALTH_SCHEMA_VERSION,
        "cache_root": str(root.resolve()),
        "base_level": level,
        "bar_time_semantics": str(bar_time_semantics or "end").lower(),
        "market": str(market or "cn_sh_sz"),
        "expected_symbols": expected,
        "expected_count": len(expected),
        "actual_file_count": len(actual_json),
        "unexpected_file_count": len(unexpected),
        "files": files,
        "invalid_count": len(invalid),
        "passed": not invalid and exact_set_passed and len(actual_json) == len(expected),
        "read_count": sum(1 for item in files if item.get("sha256")),
    }
    if invalid:
        payload["failure_symbols"] = sorted(
            {
                str(item.get("symbol") or item.get("file") or "")
                for item in invalid
            }
        )
    else:
        payload["failure_symbols"] = []
    return payload


def check_cache_health(**kwargs: Any) -> dict[str, Any]:
    """Compatibility alias for callers that prefer a check-style name."""

    return inspect_cache_health(**kwargs)


__all__ = [
    "CACHE_HEALTH_SCHEMA_VERSION",
    "check_cache_health",
    "inspect_cache_health",
]
