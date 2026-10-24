"""Regression for the saved Nasdaq L2 71--81 front-prefix third sell."""
from copy import deepcopy

import pytest

from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.same_level_recursive import _classify_recursive_level
from chan_recursive_engine.pipeline.l0_whole_priority import _forming_tail_third_bsp_facts


def nasdaq_rows(mirror=False):
    # Saved L2 endpoints; the complete source envelopes stay separate.
    prices = [23829.6, 25627.4, 25496.0, 25836.9, 24809.4, 25256.6,
              24951.5, 25704.5, 25079.6, 25876.2, 24954.2, 26218.3]
    rows = []
    for offset, (p1, p2) in enumerate(zip(prices, prices[1:])):
        low, high = min(p1, p2), max(p1, p2)
        low = {1: 25372.0, 5: 24652.2, 9: 24944.1, 10: 24883.8}.get(offset, low)
        high = {1: 25646.2}.get(offset, high)
        if mirror:
            p1, p2, low, high = 60000 - p1, 60000 - p2, 60000 - high, 60000 - low
        rows.append(dict(idx=71 + offset, p1=p1, p2=p2, low=low, high=high,
                         direction="up" if p2 > p1 else "down", is_sure=True))
    return rows


@pytest.mark.parametrize("mirror", [False, True])
def test_confirmed_origin_bsp_survives_later_role_reinterpretation(monkeypatch, mirror):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")
    rows = nasdaq_rows(mirror)
    original = deepcopy(rows)
    for size in (5, 11):
        entry = _classify_recursive_level(
            rows[:size], symbol="NASDAQ", level_name="L2", fixed_classification_head=True,
        )
        units = entry["payload"]["final_units"]
        assert (units[0]["start_seg_idx"], units[0]["end_seg_idx"], units[0]["unit_type"]) == (71, 73, "walk")
        assert not any(u["start_seg_idx"] == 71 and u["end_seg_idx"] >= 74 for u in units)
        assert entry["validation"]["confirmed_plus_pending_exactly_covers_input"]
        assert audit_final_same_level_walks(entry["payload"])["fail_count"] == 0
        assert all(u.get("recursive_projection_blocked") is True
                   for u in units if u["unit_type"] == "boundary_pending")
    assert rows == original


def test_origin_reference_requires_confirmed_full_envelope_separation():
    rows = nasdaq_rows()[:5]
    role = dict(valid=True, walk_direction="up", centers=[])

    def events(source, enabled=True):
        return L0ThirdBspContext(source, protect_origin_prefix=enabled).events_for_role_payload(
            candidate_rows=source[:3], role_payload=role,
        )

    event, = events(rows)
    assert event["event_type"] == "third_sell"
    assert event["center_core_global_indices"] == [71, 72, 73]
    assert (event["cut_extreme_global_idx"], event["leave_global_idx"], event["confirm_global_idx"]) == (73, 74, 75)
    assert event["confirmation_outside_candidate"] is True
    assert events(rows, enabled=False) == []
    for changed_position, field, value in [(4, "high", 25496.0), (4, "high", 25520.0),
                                          (4, "is_sure", False), (1, "is_sure", False)]:
        changed = deepcopy(rows)
        changed[changed_position][field] = value
        assert events(changed) == []


def test_raw_tail_guard_is_independent_of_the_selected_role_diagnostic():
    rows = nasdaq_rows()
    context = L0ThirdBspContext(rows, protect_origin_prefix=True)
    facts = _forming_tail_third_bsp_facts(
        rows, third_bsp_context=context, preserve_non_extreme_front_members=True,
    )
    assert facts["passed"] is False
    assert "third_bsp_reverse_boundary_overrun" in facts["violations"]
    events = [event for evidence in facts["violation_evidence"]
              for event in evidence["third_bsp_events"]]
    assert any(event.get("origin_prefix_reference") is True
               and event["confirm_global_idx"] == 75 for event in events)
