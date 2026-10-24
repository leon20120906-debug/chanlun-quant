from __future__ import annotations

import json
import csv
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path

import pytest

from chan_recursive_engine import levels
from chan_recursive_engine.levels_time import klines_to_klu, sortable_time_key


def _bar(time: str = "2026-10-01 09:30:00") -> dict[str, object]:
    return {
        "time": time,
        "open": 10.0,
        "high": 11.0,
        "low": 9.0,
        "close": 10.5,
        "volume": 1.0,
    }


def test_rust_adapter_uses_stable_endpoints_and_utc() -> None:
    timestamps = [
        int(datetime(2026, 10, 1, 1, minute, tzinfo=timezone.utc).timestamp() * 1000)
        for minute in range(4)
    ]
    output = {
        "klus": [
            {"idx": idx, "time": ts, "high": 11.0 + idx, "low": 8.0 + idx}
            for idx, ts in enumerate(timestamps)
        ],
        "klcs": [],
        "bis": [],
        "segs": [
            {
                "id": 3,
                "dir": "Up",
                "is_sure": True,
                "start_endpoint": {"begin_klu_idx": 1, "begin_val": 9.25},
                "end_endpoint": {"end_klu_idx": 2, "end_val": 12.75},
            }
        ],
    }

    record = levels._build_segment_records_from_rust(output)[0]
    assert (record.begin_idx, record.end_idx, record.p1, record.p2) == (1, 2, 9.25, 12.75)
    assert (record.t1, record.t2) == ("2026-10-01 01:01:00", "2026-10-01 01:02:00")

    del output["segs"][0]["start_endpoint"]
    with pytest.raises(ValueError, match="missing start_endpoint"):
        levels._build_segment_records_from_rust(output)


def test_saved_rust_segments_round_trip_stable_endpoints() -> None:
    chan_py = pytest.importorskip("chan_py")
    sample = Path(__file__).resolve().parents[2] / "rust_core" / "test_data" / "test_50k.csv"
    with sample.open(encoding="utf-8") as handle:
        rows = [
            {
                "time": row["time"],
                **{key: float(row[key]) for key in ("open", "high", "low", "close")},
                "volume": 1.0,
            }
            for row in islice(csv.DictReader(handle), 1500)
        ]

    raw = json.loads(chan_py.compute_level0(json.dumps(rows)))
    converted = levels._build_segment_records_from_rust(raw)
    assert len(converted) == len(raw["segs"])
    for source, record in zip(raw["segs"], converted, strict=True):
        assert (record.begin_idx, record.end_idx, record.p1, record.p2) == (
            source["start_endpoint"]["begin_klu_idx"],
            source["end_endpoint"]["end_klu_idx"],
            source["start_endpoint"]["begin_val"],
            source["end_endpoint"]["end_val"],
        )


def test_mixed_minute_and_second_times_sort_on_one_scale() -> None:
    rows = [_bar("2026-10-01 09:30:00"), _bar("2026-10-01 09:31")]
    assert [sortable_time_key(row["time"]) for row in rows] == [20261001093000, 20261001093100]
    assert [item.time.minute for item in klines_to_klu(reversed(rows))] == [30, 31]


def test_supported_config_is_forwarded_to_rust(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[object, ...]] = []

    def compute(*args: object) -> str:
        calls.append(args)
        return json.dumps({"klus": [], "klcs": [], "bis": [], "segs": []})

    monkeypatch.setattr(levels, "_CHAN_PY_AVAILABLE", True)
    monkeypatch.setattr(levels.chan_py, "compute_level0", compute)
    levels.compute_level0_from_klines_rust("AUDIT", "1M", [_bar()])
    levels.compute_level0_from_klines_rust(
        "AUDIT", "1M", [_bar()], config={"bi_strict": False}
    )

    assert [len(call) for call in calls] == [1, 2]
    config = json.loads(calls[1][1])
    assert config["bi_config"]["is_strict"] is False
    assert config["bi_config"]["bi_fx_check"] == "Loose"


def test_generator_survives_rust_failure_and_unsupported_config_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[list[object]] = []

    def fallback(**kwargs: object) -> object:
        captured.append(list(kwargs["klines"]))
        return object()

    monkeypatch.setattr(levels, "_CHAN_PY_AVAILABLE", True)
    monkeypatch.setattr(levels, "compute_level0_from_klines", fallback)
    rust_calls = 0

    def fail(*_args: object) -> object:
        nonlocal rust_calls
        rust_calls += 1
        raise RuntimeError("simulated Rust failure")

    monkeypatch.setattr(levels.chan_py, "compute_level0", fail)

    rows = [_bar(), _bar("2026-10-01 09:31:00")]
    levels.compute_level0_from_klines_rust("AUDIT", "1M", iter(rows))
    levels.compute_level0_from_klines_rust(
        "AUDIT", "1M", iter(rows), config={"print_warning": False}
    )
    assert captured == [rows, rows]
    assert rust_calls == 1
