from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _row(minute: int) -> dict:
    return {
        "time": f"2026-01-01 09:{minute:02d}:00",
        "open": 100.0,
        "high": 101.0,
        "low": 99.0,
        "close": 100.5,
        "volume": 1.0,
    }


def test_select_proven_closed_rows_excludes_only_still_open_tail() -> None:
    from mt5_sync_support.closed_bars import select_proven_closed_rows

    rows = [_row(0), _row(1), _row(2)]
    closed = select_proven_closed_rows(
        rows,
        base_level="1M",
        as_of_utc=datetime(2026, 1, 1, 9, 2, 30),
    )

    assert [row["time"] for row in closed] == [
        "2026-01-01 09:00:00",
        "2026-01-01 09:01:00",
    ]


def test_default_production_proof_requires_a_strictly_later_source_row() -> None:
    from mt5_sync_support.closed_bars import select_proven_closed_rows

    rows = [_row(0), _row(1), _row(2)]
    assert select_proven_closed_rows(rows, base_level="1M") == rows[:-1]


def test_select_proven_closed_rows_keeps_latest_immediately_after_close() -> None:
    from mt5_sync_support.closed_bars import select_proven_closed_rows

    rows = [_row(0), _row(1), _row(2)]
    closed = select_proven_closed_rows(
        rows,
        base_level="1M",
        as_of_utc=datetime(2026, 1, 1, 9, 3, 0),
    )

    assert closed == rows


@pytest.mark.parametrize(
    ("base_level", "open_time", "as_of", "expected"),
    [
        ("5M", "2026-01-01 09:00:00", datetime(2026, 1, 1, 9, 4, 59), False),
        ("5M", "2026-01-01 09:00:00", datetime(2026, 1, 1, 9, 5, 0), True),
        ("1H", "2026-01-01 09:00:00", datetime(2026, 1, 1, 10, 0, 0), True),
        ("4H", "2026-01-01 09:00:00", datetime(2026, 1, 1, 12, 59, 59), False),
    ],
)
def test_closed_bar_selection_uses_configured_period(
    base_level: str,
    open_time: str,
    as_of: datetime,
    expected: bool,
) -> None:
    from mt5_sync_support.closed_bars import select_proven_closed_rows

    row = {**_row(0), "time": open_time}
    assert bool(select_proven_closed_rows([row], base_level=base_level, as_of_utc=as_of)) is expected


def test_closed_bar_selection_fails_closed_for_unknown_period_or_bad_time() -> None:
    from mt5_sync_support.closed_bars import select_proven_closed_rows

    with pytest.raises(ValueError, match="unsupported base level"):
        select_proven_closed_rows([_row(0)], base_level="2M")
    with pytest.raises(ValueError, match="invalid kline time"):
        select_proven_closed_rows([{**_row(0), "time": "bad"}], base_level="1M")
