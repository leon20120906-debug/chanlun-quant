from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from _paths import add_project_paths  # noqa: E402

add_project_paths()


def _import_chan_py():
    try:
        import chan_py  # type: ignore
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"chan_py extension is unavailable in this environment: {exc}")
    return chan_py


def test_chan_py_compute_level0_bridge_smoke():
    chan_py = _import_chan_py()
    klines = [
        {"time": "2024-01-01 09:30:00", "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.05, "volume": 1000},
        {"time": "2024-01-01 09:31:00", "open": 1.05, "high": 1.2, "low": 1.0, "close": 1.15, "volume": 2000},
        {"time": "2024-01-01 09:32:00", "open": 1.15, "high": 1.3, "low": 1.1, "close": 1.25, "volume": 1500},
        {"time": "2024-01-01 09:33:00", "open": 1.25, "high": 1.4, "low": 1.2, "close": 1.35, "volume": 1800},
        {"time": "2024-01-01 09:34:00", "open": 1.35, "high": 1.5, "low": 1.3, "close": 1.1, "volume": 2500},
        {"time": "2024-01-01 09:35:00", "open": 1.1, "high": 1.2, "low": 0.9, "close": 0.95, "volume": 3000},
    ]

    result = json.loads(chan_py.compute_level0(json.dumps(klines)))

    assert set(result) >= {"klus", "klcs", "bis", "segs"}
    assert len(result["klus"]) == len(klines)
    assert isinstance(result["bis"], list)
    assert isinstance(result["segs"], list)


def test_recursive_engine_rust_and_python_paths_return_segment_lists():
    _import_chan_py()
    from chan_recursive_engine.io.models import KlineRecord
    from chan_recursive_engine.levels import compute_level0_from_klines

    klines = []
    for i in range(30):
        t = f"2024-01-01 09:{i:02d}:00"
        if i < 10:
            o, c = 100.0 + i * 0.5, 100.0 + i * 0.5 + 0.2
            h, l = 100.0 + i * 0.5 + 0.5, 100.0 + i * 0.5 - 0.2
        elif i < 18:
            o, c = 105.0 - (i - 10) * 0.4, 105.0 - (i - 10) * 0.4 - 0.2
            h, l = 105.0 - (i - 10) * 0.4 + 0.3, 105.0 - (i - 10) * 0.4 - 0.5
        else:
            o, c = 101.8 + (i - 18) * 0.3, 101.8 + (i - 18) * 0.3 + 0.2
            h, l = 101.8 + (i - 18) * 0.3 + 0.4, 101.8 + (i - 18) * 0.3 - 0.1
        klines.append(KlineRecord(time=t, open=round(o, 2), high=round(h, 2), low=round(l, 2), close=round(c, 2), volume=1000))

    py_result = compute_level0_from_klines(symbol="TEST", base_level="1M", klines=klines, use_rust=False)
    rust_result = compute_level0_from_klines(symbol="TEST", base_level="1M", klines=klines, use_rust=True)

    assert isinstance(py_result.data.all_segments(), list)
    assert isinstance(rust_result.data.all_segments(), list)
    assert rust_result.data.meta.get("engine") in {"rust_chan_py", "rust", "python", None}
