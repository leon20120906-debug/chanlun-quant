from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_mt5_periodic_sync.py"
sys.path.insert(0, str(SCRIPT.parent))
spec = importlib.util.spec_from_file_location("run_mt5_periodic_sync_grid", SCRIPT)
periodic = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(periodic)


def test_periodic_grid_uses_monotonic_quarter_hour_slots_and_skips_missed_slots() -> None:
    now = {"value": 901.0}
    sleeps: list[float] = []
    cycles: list[int] = []

    def clock() -> float:
        return now["value"]

    def sleeper(delay: float) -> None:
        sleeps.append(delay)
        now["value"] += delay + 1_801.0

    periodic._run_periodic_grid(
        lambda cycle: cycles.append(cycle),
        clock=clock,
        sleeper=sleeper,
        grid_seconds=900,
        start_cycle=1,
        max_cycles=3,
    )

    assert cycles == [2, 3, 4]
    assert sleeps[0] == 899.0
    assert all(delay >= 0 for delay in sleeps)
