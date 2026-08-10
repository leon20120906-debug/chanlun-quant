"""Compatibility shim for the V8 BSP candidate-window pilot.

The implementation lives under ``scripts/audit``; this path remains stable for
operators and tests that used the previous root command.
"""
from __future__ import annotations

import importlib.util
import runpy
from pathlib import Path

_TARGET = Path(__file__).resolve().parent / "audit" / "run_bsp_candidate_window_pilot.py"
_SPEC = importlib.util.spec_from_file_location("__chan_v8_bsp_candidate_window_pilot", _TARGET)
if _SPEC is None or _SPEC.loader is None:
    raise ImportError(f"unable to load moved script: {_TARGET}")
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
for _key, _value in vars(_MOD).items():
    if _key not in {"__name__", "__file__", "__package__", "__loader__", "__spec__", "__cached__", "__builtins__"}:
        globals()[_key] = _value

if __name__ == "__main__":
    runpy.run_path(str(_TARGET), run_name="__main__")
