"""Compatibility shim — scripts/a_share/run_a_share_major_indices_daily_analysis.py"""
from __future__ import annotations
import importlib.util, runpy, sys
from pathlib import Path
_TARGET = Path(__file__).resolve().parent / 'a_share' / 'run_a_share_major_indices_daily_analysis.py'
_SPEC = importlib.util.spec_from_file_location('__chan_shim_a_share_major', _TARGET)
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
for k,v in vars(_MOD).items():
    if k in {'__name__','__file__','__package__','__loader__','__spec__','__cached__','__builtins__'}: continue
    globals()[k]=v
if __name__ == '__main__':
    runpy.run_path(str(_TARGET), run_name='__main__')
