"""Compatibility shim — implementation lives in scripts/sidepath/compare_l0_to_l4_sidepath_with_main.py.

Supports both `python scripts/compare_l0_to_l4_sidepath_with_main.py` and `from compare_l0_to_l4_sidepath_with_main import ...` used by tests.
"""
from __future__ import annotations

import importlib.util
import runpy
import sys
from pathlib import Path

_TARGET = Path(__file__).resolve().parent / "sidepath" / "compare_l0_to_l4_sidepath_with_main.py"
_SPEC = importlib.util.spec_from_file_location("__chan_shim_compare_l0_to_l4_sidepath_with_main", _TARGET)
if _SPEC is None or _SPEC.loader is None:
    raise ImportError(f"unable to load moved script: {_TARGET}")
_MOD = importlib.util.module_from_spec(_SPEC)
# Register under the public shim module name so dataclasses / pickle see a stable home.
sys.modules[__name__] = sys.modules.get(__name__)
_SPEC.loader.exec_module(_MOD)
for _key, _value in vars(_MOD).items():
    if _key in {"__name__", "__file__", "__package__", "__loader__", "__spec__", "__cached__", "__builtins__"}:
        continue
    globals()[_key] = _value

if __name__ == "__main__":
    runpy.run_path(str(_TARGET), run_name="__main__")
