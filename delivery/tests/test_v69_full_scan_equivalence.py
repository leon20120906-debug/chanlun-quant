"""Lossless V69 long-window fast paths for the MT5 full analysis."""
import random

from chan_recursive_engine.pipeline import classifier_candidate_graph_cache as graph_cache
from chan_recursive_engine.pipeline import l0_whole_priority as whole


def _rows(count):
    rng = random.Random(69)
    price = 100.0
    result = []
    for i in range(count):
        direction = "up" if i % 2 == 0 else "down"
        delta = rng.uniform(0.1, 2.0) * (1 if direction == "up" else -1)
        last = price + delta
        result.append({
            "idx": i + 1, "direction": direction, "p1": price, "p2": last,
            "low": min(price, last) - rng.random(), "high": max(price, last) + rng.random(),
            "t1": str(i), "t2": str(i + 1), "is_sure": True,
        })
        price = last
    return result


def test_reachable_roles_match_eager_table_in_both_query_orders(monkeypatch):
    rows = _rows(164)
    windows = [(start, end) for start in range(0, 36, 3) for end in range(47, 164, 4)]
    for bridge in (False, True):
        eager = whole.V9NineRoleFeasibilityIndex(rows, allow_failed_breakout_return=bridge)
        fast = whole.V9NineRoleFeasibilityIndex(rows, allow_failed_breakout_return=bridge)
        monkeypatch.setattr(eager, "_can_trace_role_chain", lambda: False)
        assert fast._can_trace_role_chain()
        for start, end in windows + windows[::-1]:
            assert fast.has_nine_clean_role_interpretation(start, end) == eager.has_nine_clean_role_interpretation(start, end)


def test_complete_candidate_graph_and_diagnostics_match_scalar_scan(monkeypatch):
    rows = _rows(365)
    kwargs = {"endpoint_policy": "legacy_compatible", "_apply_reverse_origin_gate": False,
              "allow_single_center_one_sided_directional_endpoint": True}
    counted = []
    original = whole._EndpointScanBlock.rejected_count

    def counter(block, *args):
        count = original(block, *args)
        if count is not None:
            counted.append(count)
        return count

    monkeypatch.setattr(whole._EndpointScanBlock, "rejected_count", counter)
    batched = whole.build_candidates(rows, **kwargs)
    assert counted and sum(counted) > 0
    monkeypatch.setattr(whole, "_endpoint_scan_blocks", lambda *args: [])
    assert batched == whole.build_candidates(rows, **kwargs)


def test_typed_cache_predicate_preserves_aliases_cycles_and_unusual_keys():
    shared = {"value": -0.0}
    cycle = []
    cycle.append(cycle)
    for value in ([shared, shared], cycle, {1.5: ("a", False)}, {float("nan"): 1},
                  {"a": float("inf")}, {("a",): 0}, [b"unexpected"]):
        assert graph_cache._plain_cache_identity(value) == graph_cache._plain_cache_identity_legacy(value)
