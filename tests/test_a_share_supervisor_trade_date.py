from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
import sys

sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths  # noqa: E402

add_project_paths()

from a_share.run_daily_supervised import _parse_args, _resolve_trade_date, run_supervised  # noqa: E402
from a_share_scanner.production_runtime import CalendarDataError  # noqa: E402


CALENDAR = ROOT / "rust_core/config/a_share_trading_calendar_2026.json"


def _args(*, trade_date: str = ""):
    return _parse_args(["--calendar", str(CALENDAR), "--trade-date", trade_date])


def test_implicit_monday_before_close_uses_previous_friday() -> None:
    assert _resolve_trade_date(
        _args(), now=datetime(2026, 8, 3, 9, 0)
    ) == "2026-07-31"


def test_implicit_monday_after_close_uses_monday() -> None:
    assert _resolve_trade_date(
        _args(), now=datetime(2026, 8, 3, 19, 0)
    ) == "2026-08-03"


def test_implicit_weekend_uses_previous_friday() -> None:
    assert _resolve_trade_date(
        _args(), now=datetime(2026, 8, 1, 12, 0)
    ) == "2026-07-31"


@pytest.mark.parametrize(
    "when",
    [datetime(2027, 1, 4, 19, 0), datetime(2026, 8, 3, 9, 0)],
)
def test_unknown_or_explicit_intraday_date_fails_closed(when: datetime) -> None:
    args = _args(trade_date="" if when.year == 2027 else "2026-08-03")
    with pytest.raises(CalendarDataError):
        _resolve_trade_date(args, now=when)


def test_explicit_current_day_after_close_is_allowed() -> None:
    assert _resolve_trade_date(
        _args(trade_date="2026-08-03"), now=datetime(2026, 8, 3, 15, 0)
    ) == "2026-08-03"


def test_explicit_out_of_calendar_date_fails_closed() -> None:
    with pytest.raises(CalendarDataError, match="outside the explicit trading calendar"):
        _resolve_trade_date(_args(trade_date="2027-01-04"), now=datetime(2026, 8, 3, 19, 0))


def test_run_supervised_explicit_current_day_before_close_never_enters_open_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered: list[object] = []
    monkeypatch.setattr(
        "a_share.run_daily_supervised.now_shanghai",
        lambda: datetime(2026, 8, 3, 9, 0),
    )
    monkeypatch.setattr("a_share.run_daily_supervised._apply_local_overlay", lambda _args: None)
    monkeypatch.setattr(
        "a_share.run_daily_supervised._run_open_day",
        lambda *_args, **_kwargs: entered.append(True) or 0,
    )
    args = _parse_args(
        [
            "--trade-date",
            "2026-08-03",
            "--calendar",
            str(CALENDAR),
            "--runtime-root",
            str(tmp_path / "runtime"),
            "--state-root",
            str(tmp_path / "state"),
            "--no-send",
        ]
    )
    assert run_supervised(args) == 2
    assert not entered
