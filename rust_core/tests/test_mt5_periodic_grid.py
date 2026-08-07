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


def test_periodic_runner_runs_immediately_then_sleeps_fixed_interval() -> None:
    events: list[tuple[str, int | float]] = []

    def run(cycle: int) -> None:
        events.append(("run", cycle))

    def sleeper(delay: float) -> None:
        events.append(("sleep", delay))

    periodic._run_periodically(
        run,
        sleeper=sleeper,
        rest_seconds=7,
        start_cycle=1,
        max_cycles=3,
    )

    assert events == [
        ("run", 1),
        ("sleep", 7),
        ("run", 2),
        ("sleep", 7),
        ("run", 3),
    ]


def test_rest_interval_must_be_a_positive_integer() -> None:
    assert periodic._normalize_rest_between_cycles_seconds("1800") == 1800
    for value in (0, -1, 1.5, True, None):
        try:
            periodic._normalize_rest_between_cycles_seconds(value)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected ValueError for {value!r}")
