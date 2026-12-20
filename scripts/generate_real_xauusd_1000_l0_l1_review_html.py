"""Import-only compatibility for offline tests. The command is retired."""
from __future__ import annotations

if __name__ == "__main__":
    raise SystemExit("历史买卖点和旧版分析入口已停用。当前分析请使用 V70。")

import importlib.util
import sys
from pathlib import Path

_TARGET = Path(__file__).resolve().parent / "audit" / "generate_real_xauusd_1000_l0_l1_review_html.py"
_SPEC = importlib.util.spec_from_file_location("__chan_shim_generate_real_xauusd_1000_l0_l1_review_html", _TARGET)
if _SPEC is None or _SPEC.loader is None:
    raise ImportError(f"unable to load moved script: {_TARGET}")
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
for _key, _value in vars(_MOD).items():
    if _key in {"__name__", "__file__", "__package__", "__loader__", "__spec__", "__cached__", "__builtins__"}:
        continue
    globals()[_key] = _value
