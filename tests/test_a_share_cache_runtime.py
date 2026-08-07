from __future__ import annotations

import sys
import json
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths
add_project_paths()

from chan_recursive_engine.a_share.kline_cache import (  # noqa: E402
    KlineValidationError,
    validate_kline_rows,
    write_cached_klines,
    load_or_fetch_symbol_klines,
)


def _row(time: str = "2026-07-31 15:00:00") -> dict[str, object]:
    return {"time": time, "open": 10, "high": 10.2, "low": 9.9, "close": 10.1, "volume": 1}


def test_kline_validation_rejects_bad_session_and_ohlc(tmp_path: Path) -> None:
    assert validate_kline_rows([_row()])[0]["time"] == "2026-07-31 15:00:00"
    with pytest.raises(KlineValidationError):
        validate_kline_rows([_row("2026-07-31 12:00:00")])
    bad = _row(); bad["high"] = 9
    with pytest.raises(KlineValidationError):
        write_cached_klines(tmp_path, "sh.600000", [bad])
    tiny_volume = _row()
    tiny_volume["volume"] = 1e-13
    with pytest.raises(KlineValidationError, match="sub-1e-12"):
        validate_kline_rows([tiny_volume])


def test_cache_write_is_readable_after_atomic_replace(tmp_path: Path) -> None:
    path = write_cached_klines(tmp_path, "sh.600000", [_row()])
    assert path.is_file()
    assert not list(path.parent.glob("*.tmp"))


def _write_raw_cache(cache_root: Path, rows: list[dict[str, object]]) -> Path:
    path = cache_root / "5M" / "sh_600000.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "symbol": "sh.600000",
                "base_level": "5M",
                "bar_time_semantics": "end",
                "market": "cn_sh_sz",
                "rows": rows,
            }
        ),
        encoding="utf-8",
    )
    return path


def test_refresh_invalid_cache_fetches_full_range_without_merging(tmp_path: Path) -> None:
    invalid = {**_row("2026-07-30 15:00:00"), "volume": 1e-13}
    path = _write_raw_cache(tmp_path, [invalid])
    before = path.read_bytes()
    captured: dict[str, datetime] = {}

    def fetcher(**kwargs):
        captured["start"] = kwargs["start_dt"]
        captured["end"] = kwargs["end_dt_exclusive"]
        return [_row("2026-07-30 15:00:00"), _row("2026-07-31 15:00:00")]

    rows = load_or_fetch_symbol_klines(
        symbol="sh.600000",
        cache_root=tmp_path,
        base_level="5M",
        start_dt=datetime(2026, 7, 1),
        end_dt_exclusive=datetime(2026, 8, 1),
        refresh=True,
        fetcher=fetcher,
        min_rows_for_cache=1,
    )
    assert captured == {
        "start": datetime(2026, 7, 1),
        "end": datetime(2026, 8, 1),
    }
    assert len(rows) == 2
    assert path.read_bytes() != before
    assert all(row["volume"] != 1e-13 for row in rows)


def test_refresh_invalid_cache_failure_preserves_original_and_offline_does_not_fetch(tmp_path: Path) -> None:
    invalid = {**_row("2026-07-30 15:00:00"), "volume": 1e-13}
    path = _write_raw_cache(tmp_path, [invalid])
    before = path.read_bytes()
    calls = 0

    def fetcher(**kwargs):
        nonlocal calls
        calls += 1
        raise RuntimeError("tdx transport unavailable")

    with pytest.raises(RuntimeError, match="tdx transport unavailable"):
        load_or_fetch_symbol_klines(
            symbol="sh.600000",
            cache_root=tmp_path,
            base_level="5M",
            start_dt=datetime(2026, 7, 1),
            end_dt_exclusive=datetime(2026, 8, 1),
            refresh=True,
            fetcher=fetcher,
        )
    assert path.read_bytes() == before

    with pytest.raises(KlineValidationError):
        load_or_fetch_symbol_klines(
            symbol="sh.600000",
            cache_root=tmp_path,
            base_level="5M",
            start_dt=datetime(2026, 7, 1),
            end_dt_exclusive=datetime(2026, 8, 1),
            refresh=False,
            fetcher=lambda **kwargs: (_ for _ in ()).throw(AssertionError("offline fetch")),
        )
    assert calls == 1


def test_refresh_invalid_cache_insufficient_fetch_preserves_original(tmp_path: Path) -> None:
    invalid = {**_row("2026-07-30 15:00:00"), "volume": 1e-13}
    path = _write_raw_cache(tmp_path, [invalid])
    before = path.read_bytes()

    with pytest.raises(RuntimeError, match="insufficient_kline_rows_for_cache_repair"):
        load_or_fetch_symbol_klines(
            symbol="sh.600000",
            cache_root=tmp_path,
            base_level="5M",
            start_dt=datetime(2026, 7, 1),
            end_dt_exclusive=datetime(2026, 8, 1),
            refresh=True,
            fetcher=lambda **kwargs: [_row("2026-07-30 15:00:00")],
            min_rows_for_cache=2,
        )
    assert path.read_bytes() == before
