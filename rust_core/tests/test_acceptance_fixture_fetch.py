from __future__ import annotations

import importlib.util
from pathlib import Path


SCRIPT = (
    Path(__file__).resolve().parents[3]
    / "artifacts"
    / "mt5_engine_acceptance_20260806"
    / "run_mt5_engine_acceptance.py"
)


def _module():
    spec = importlib.util.spec_from_file_location("acceptance_fixture", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_fixture_fetch_indexes_once_and_preserves_half_open_boundaries(monkeypatch):
    module = _module()
    rows = [
        {"time": "2026-01-01 00:02:00", "id": "late"},
        {"time": "2026-01-01 00:00:00", "id": "first"},
        {"time": "2026-01-01 00:01:00", "id": "middle"},
        {"time": "2026-01-01 00:01:00", "id": "duplicate"},
    ]
    fetch = module._fetch_fixture(rows)

    def fail_if_reparsed(_value):
        raise AssertionError("fetch reparsed the full fixture")

    monkeypatch.setattr(module, "_parse_time", fail_if_reparsed)
    selected = fetch(
        "XAUUSD",
        "1M",
        module.datetime(2026, 1, 1, 0, 1),
        module.datetime(2026, 1, 1, 0, 2),
    )
    assert selected == [
        {"time": "2026-01-01 00:01:00", "id": "middle"},
        {"time": "2026-01-01 00:01:00", "id": "duplicate"},
    ]

