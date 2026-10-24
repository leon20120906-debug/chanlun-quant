from __future__ import annotations

import json
from contextlib import nullcontext
from pathlib import Path

from chan_recursive_engine.pipeline import final_walk_audit as audit
from chan_recursive_engine.pipeline import same_level_delivery as delivery


def _without_timings(value):
    if isinstance(value, dict):
        return {
            key: _without_timings(item)
            for key, item in value.items()
            if key not in {"timings_ms", "elapsed_ms"}
        }
    if isinstance(value, list):
        return [_without_timings(item) for item in value]
    return value


def test_scoped_replay_reuses_independent_graph_and_preserves_complete_bundle(monkeypatch):
    source = Path(__file__).parent / "fixtures" / "same_level_l1_minor_endpoint_regression.json"
    rows = json.loads(source.read_text(encoding="utf-8"))["segments"][:200]
    original = audit._compute_v27_completion_audit_replay
    calls = []

    def observe(*args, **kwargs):
        calls.append(kwargs["base_level"])
        return original(*args, **kwargs)

    monkeypatch.setattr(audit, "_compute_v27_completion_audit_replay", observe)
    context = delivery.use_independent_audit_replay_cache
    monkeypatch.setattr(delivery, "use_independent_audit_replay_cache", lambda **kwargs: nullcontext())
    uncached = delivery.build_authoritative_l0_to_l4_outcome(rows, symbol="CACHE_PARITY")
    uncached_calls = len(calls)
    calls.clear()
    monkeypatch.setattr(delivery, "use_independent_audit_replay_cache", context)
    cached = delivery.build_authoritative_l0_to_l4_outcome(rows, symbol="CACHE_PARITY")
    assert len(calls) < uncached_calls
    assert _without_timings(cached["bundle"]) == _without_timings(uncached["bundle"])
    assert audit._AUDIT_REPLAY_CACHE.get() is None


def test_replay_cache_binds_all_sources_policy_and_domain_and_expires(monkeypatch):
    rows = [{"idx": 1, "p1": 1.0, "p2": 2.0, "is_sure": True}]
    calls = []

    def compute(*args, **kwargs):
        calls.append(kwargs["base_level"])
        return {"serial": len(calls)}

    monkeypatch.setattr(audit, "_compute_v27_completion_audit_replay", compute)

    def replay(source=rows, **overrides):
        return audit._build_v27_completion_audit_replay(
            source,
            replay_start_seg_idx=1,
            replay_end_seg_idx=None,
            domain_start_seg_idx=overrides.get("domain_start_seg_idx", 1),
            endpoint_policy=overrides.get("endpoint_policy", "legacy_compatible"),
            third_bsp_context=audit.L0ThirdBspContext(source),
            retained_source_edges=overrides.get("retained_source_edges", []),
            base_level="L0",
            segment_by_idx={row["idx"]: row for row in source},
        )

    with audit.use_independent_audit_replay_cache(binding="source-and-baseline"):
        assert replay() == replay()
        assert len(calls) == 1
        replay([{**rows[0], "is_sure": False}])
        replay([{**rows[0], "p2": 3.0}])
        replay(endpoint_policy="strict")
        replay(domain_start_seg_idx=2)
        replay(retained_source_edges=[{"baseline_revision": "changed"}])
        assert len(calls) == 6
    replay()
    assert len(calls) == 7
