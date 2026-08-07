from __future__ import annotations

import random

from chan_recursive_engine.pipeline.same_level_delivery import build_l0_to_l4_delivery
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import validate_l0_to_l4_sidepath_bundle


def _alternating_segments(seed: int) -> list[dict]:
    rng = random.Random(seed)
    count = rng.randint(15, 90)
    price = 100.0
    rows: list[dict] = []
    for idx in range(1, count + 1):
        direction = "UP" if idx % 2 else "DOWN"
        p1 = price
        p2 = p1 + (1.0 if direction == "UP" else -1.0) * rng.uniform(0.2, 3.0)
        rows.append(
            {
                "idx": idx,
                "t1": f"2026.01.01 {((idx - 1) // 60) % 24:02d}:{(idx - 1) % 60:02d}:00",
                "t2": f"2026.01.01 {(idx // 60) % 24:02d}:{idx % 60:02d}:00",
                "p1": p1,
                "p2": p2,
                "low": min(p1, p2),
                "high": max(p1, p2),
                "dir": direction,
            }
        )
        price = p2
    return rows


def test_deterministic_generated_l0_inputs_preserve_all_sidepath_invariants() -> None:
    # These are valid atomic L0 segments: connected endpoints, alternating
    # direction, and endpoint-defined extrema. Varying lengths and amplitudes
    # exercise recursion without encoding any one historical fixture.
    for seed in range(20):
        bundle = build_l0_to_l4_delivery(
            _alternating_segments(seed),
            symbol=f"SYNTH-{seed}",
            base_level="1M",
        )
        gate = bundle["manifest"]["quality_gate"]
        contract = validate_l0_to_l4_sidepath_bundle(bundle)
        assert gate["sidepath_production_ready"] is True, (seed, gate)
        assert contract["passed"] is True, (seed, contract["errors"])
        for run in bundle["manifest"]["level_runs"]:
            validation = run["validation"]
            assert validation["confirmed_plus_pending_exactly_covers_input"] is True
            assert validation["boundary_pending_only_at_edges"] is True
            assert validation["no_same_direction_adjacent_walk"] is True
            assert validation["no_even_confirmed_unit"] is True


def test_boundary_normalization_repartitions_long_middle_failure_before_tail() -> None:
    """A mutable suffix must not leave a false middle anomaly behind.

    Seed 17 produces the smallest synthetic prefixes that previously exposed
    two edge cases: a seven-segment middle walk whose endpoint extreme only
    becomes legal after quarantining a four-atom tail, and a terminal
    upgrade-A walk adjacent to a pending tail.  Both must be repaired into
    confirmed odd walks plus an explicit edge-pending unit; no middle failure
    may be hidden by relaxing the quality gate.
    """
    rows = _alternating_segments(17)
    for prefix in (61, 71, 72):
        bundle = build_l0_to_l4_delivery(rows[:prefix], symbol="SYNTH-17", base_level="1M")
        gate = bundle["manifest"]["quality_gate"]
        contract = validate_l0_to_l4_sidepath_bundle(bundle)
        assert gate["sidepath_production_ready"] is True, (prefix, gate)
        assert gate["middle_severe_failure_count"] == 0, (prefix, gate)
        assert contract["passed"] is True, (prefix, contract["errors"])
