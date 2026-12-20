"""Compatibility entry point for the current official A-share scanner."""
from __future__ import annotations

if __name__ == "__main__":
    raise SystemExit("A股分析与推送已停用。")

import importlib.util
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    source = Path(__file__).resolve().parents[2] / "scripts/a_share/run_daily_recommendation.py"
    spec = importlib.util.spec_from_file_location("_official_a_share_daily_recommendation", source)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"official scanner unavailable: {source}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.main(argv)
