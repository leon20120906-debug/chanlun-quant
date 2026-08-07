from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from mt5_sync_support.fetch import merge_kline_rows
from mt5_sync_support.kline_cache_store import (
    append_delta,
    commit_full_baseline,
    load_generation,
    load_logical_rows,
    store_dir,
)


STUB = "XAUUSD_KL_TYPE_K_1M"


def _rows(start: int, stop: int, *, close_offset: float = 0.0) -> list[dict[str, object]]:
    return [
        {
            "time": f"2026-01-01 00:{minute:02d}:00",
            "open": float(minute),
            "close": float(minute) + close_offset,
        }
        for minute in range(start, stop)
    ]


def _baseline(tmp_path: Path) -> tuple[Path, Path, list[dict[str, object]]]:
    symbol_dir = tmp_path / "symbol"
    symbol_dir.mkdir()
    combined = symbol_dir / f"{STUB}_combined_klines.json"
    rows = _rows(0, 4)
    commit_full_baseline(
        combined_path=combined,
        symbol_dir=symbol_dir,
        stub=STUB,
        payload={"symbol": "XAUUSD", "base_level": "1M", "rows": rows},
        rows=rows,
    )
    return symbol_dir, combined, rows


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_append_delta_keeps_legacy_combined_file_unchanged_and_view_matches_full(tmp_path):
    symbol_dir, combined, base = _baseline(tmp_path)
    before_hash = _sha256(combined)
    before_mtime = combined.stat().st_mtime_ns

    delta = _rows(3, 6, close_offset=0.25)
    metadata = append_delta(
        symbol_dir=symbol_dir,
        stub=STUB,
        rows=delta,
        base_row_count=len(base),
    )

    assert metadata["generation"] == 2
    assert _sha256(combined) == before_hash
    assert combined.stat().st_mtime_ns == before_mtime
    logical = load_logical_rows(combined, symbol_dir=symbol_dir, stub=STUB)
    assert logical == merge_kline_rows([base, delta])


def test_unreferenced_delta_is_ignored(tmp_path):
    symbol_dir, combined, base = _baseline(tmp_path)
    root = store_dir(symbol_dir, STUB)
    orphan = root / f"{STUB}_delta_orphan.json"
    orphan.write_text(json.dumps({"rows": _rows(4, 5)}), encoding="utf-8")

    assert load_logical_rows(combined, symbol_dir=symbol_dir, stub=STUB) == base
    assert orphan.exists()


def test_corrupt_generation_falls_back_to_legacy_baseline(tmp_path):
    symbol_dir, combined, base = _baseline(tmp_path)
    append_delta(symbol_dir=symbol_dir, stub=STUB, rows=_rows(4, 5), base_row_count=len(base))
    generation_path = store_dir(symbol_dir, STUB) / f"{STUB}_generation.json"
    generation_path.write_text("{not-json", encoding="utf-8")

    assert load_generation(symbol_dir, STUB) is None
    assert load_logical_rows(combined, symbol_dir=symbol_dir, stub=STUB) == base


def test_full_compaction_rewrites_baseline_and_drops_deltas(tmp_path):
    symbol_dir, combined, base = _baseline(tmp_path)
    delta = _rows(4, 6)
    append_delta(symbol_dir=symbol_dir, stub=STUB, rows=delta, base_row_count=len(base))
    full_rows = merge_kline_rows([base, delta])

    metadata = commit_full_baseline(
        combined_path=combined,
        symbol_dir=symbol_dir,
        stub=STUB,
        payload={"symbol": "XAUUSD", "base_level": "1M", "rows": full_rows},
        rows=full_rows,
    )

    assert metadata["generation"] == 1
    assert metadata["deltas"] == []
    assert load_logical_rows(combined, symbol_dir=symbol_dir, stub=STUB) == full_rows
    assert not list(store_dir(symbol_dir, STUB).glob(f"{STUB}_delta_*.json"))
