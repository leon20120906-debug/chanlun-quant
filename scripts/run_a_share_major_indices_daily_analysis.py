"""Compatibility shim — implementation lives in scripts/a_share/run_a_share_major_indices_daily_analysis.py.

Supports both ``python scripts/run_a_share_major_indices_daily_analysis.py`` and ``from run_a_share_major_indices_daily_analysis import ...`` used by tests.
"""
from __future__ import annotations

import importlib.util
import runpy
import sys
from pathlib import Path

_TARGET = Path(__file__).resolve().parent / "a_share" / "run_a_share_major_indices_daily_analysis.py"
_SPEC = importlib.util.spec_from_file_location("__chan_shim_run_a_share_major_indices_daily_analysis", _TARGET)
if _SPEC is None or _SPEC.loader is None:
    raise ImportError(f"unable to load moved script: {_TARGET}")
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
for _key, _value in vars(_MOD).items():
    if _key in {"__name__", "__file__", "__package__", "__loader__", "__spec__", "__cached__", "__builtins__"}:
        continue
    globals()[_key] = _value

if __name__ == "__main__":
    runpy.run_path(str(_TARGET), run_name="__main__")
