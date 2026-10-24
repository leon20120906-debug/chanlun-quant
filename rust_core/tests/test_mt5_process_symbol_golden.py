from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
VER5_SRC = ROOT.parents[1] / "delivery" / "src"
if str(VER5_SRC) not in sys.path:
    sys.path.append(str(VER5_SRC))

import mt5_sync_engine


def test_process_symbol_rejects_retired_legacy_mode(tmp_path):
    with pytest.raises(ValueError, match="must be sidepath"):
        mt5_sync_engine.process_symbol({
            "higher_level_engine": "legacy",
            "symbol": "EURUSD",
            "base_level": "1M",
            "output_dir": str(tmp_path / "local"),
            "mt5_dir": str(tmp_path / "mt5"),
        })
