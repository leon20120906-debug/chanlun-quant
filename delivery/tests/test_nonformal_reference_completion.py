"""Non-formal origin-prefix references stay observational at every recursion layer."""

from pathlib import Path

import pytest

from chan_recursive_engine.pipeline import l0_whole_priority as whole_priority
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.same_level_recursive import _classify_recursive_level


_PRICES = [
    157.247,
    158.572,
    157.989,
    158.359,
    157.661,
    158.839,
    158.680,
    158.882,
    158.817,
    159.929,
]
_ENVELOPES = [
    (157.247, 158.572),
    (157.989, 158.572),
    (157.989, 158.536),
    (157.661, 158.359),
    (157.661, 158.839),
    (158.680, 158.843),
    (158.680, 158.946),
    (158.700, 158.928),
    (158.817, 159.929),
]
_TIMES = [
    "2026.11.06 01:29:00",
    "2026.11.06 15:31:00",
    "2026.11.06 19:38:00",
    "2026.11.09 05:32:00",
    "2026.11.09 21:51:00",
    "2026.11.10 19:35:00",
    "2026.11.11 00:01:00",
    "2026.11.11 05:56:00",
    "2026.11.11 11:09:00",
    "2026.11.11 19:16:00",
]


def _rows(*, mirror: bool = False, formal_member_contact: bool = False):
    envelopes = list(_ENVELOPES)
    if formal_member_contact:
        envelopes[5] = (158.500, envelopes[5][1])
    rows = []
    for idx, ((p1, p2), (low, high)) in enumerate(
        zip(zip(_PRICES, _PRICES[1:]), envelopes), start=1
    ):
        if mirror:
            p1, p2, low, high = 320.0 - p1, 320.0 - p2, 320.0 - high, 320.0 - low
        direction = "up" if p2 > p1 else "down"
        rows.append(
            {
                "idx": idx,
                "name": f"seg{idx}",
                "t1": _TIMES[idx - 1],
                "t2": _TIMES[idx],
                "p1": p1,
                "p2": p2,
                "low": low,
                "high": high,
                "dir": direction.upper(),
                "direction": direction,
                "is_sure": True,
                "confirmation_status": "confirmed",
                "confirmation_reason": "all_source_atoms_confirmed",
                "confirmation_state": "confirmed",
                "source_all_atoms_sure": True,
                "source_atoms_all_confirmed": True,
                "source_atom_unconfirmed_indices": [],
                "source_followed_by_boundary_pending": False,
                "source_walk_right_boundary_pending": False,
                "source_walk_right_boundary_pending_range": None,
                "source": "recursive_same_level_confirmed_walk",
                "source_level": "L1",
                "source_level_local_indices": [idx],
                "source_root_l0_segment_indices": [idx],
                "source_final_unit_id": idx,
                "source_final_unit_label": f"source.{idx}",
                "source_walk_direction": direction,
                "source_layer": "ver9_whole_priority",
                "segment_count": 1,
            }
        )
    return rows


def _classify(monkeypatch, rows):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")
    return _classify_recursive_level(
        rows,
        symbol="GENERIC",
        level_name="L2",
        fixed_classification_head=True,
    )


@pytest.mark.parametrize("mirror", [False, True])
def test_nonformal_reference_cannot_complete_or_project(monkeypatch, mirror):
    assert Path(whole_priority.__file__).resolve().is_relative_to(
        Path(__file__).resolve().parents[1] / "src"
    )
    rows = _rows(mirror=mirror)

    raw_pending_entry = _classify(monkeypatch, rows[:8])
    raw_payload = raw_pending_entry["payload"]
    assert len(raw_payload["final_units"]) == 1
    raw_unit = raw_payload["final_units"][0]
    assert (raw_unit["start_seg_idx"], raw_unit["end_seg_idx"]) == (1, 8)
    assert raw_unit["unit_type"] == "boundary_pending"
    assert raw_unit["forming_kind"] == "raw_pending"
    assert raw_unit["direction"] == ("down" if mirror else "up")
    assert raw_unit.get("completion_confirmation_witness") is None
    assert raw_pending_entry["formal_next_segments"] == []
    assert raw_pending_entry["validation"]["confirmed_plus_pending_exactly_covers_input"]
    assert audit_final_same_level_walks(raw_payload)["fail_count"] == 0

    formed_live_entry = _classify(monkeypatch, rows)
    formed_payload = formed_live_entry["payload"]
    assert len(formed_payload["final_units"]) == 1
    formed_unit = formed_payload["final_units"][0]
    assert (formed_unit["start_seg_idx"], formed_unit["end_seg_idx"]) == (1, 9)
    assert formed_unit["unit_type"] == "boundary_pending"
    assert formed_unit["forming_kind"] == "formed_live"
    assert formed_unit["direction"] == ("down" if mirror else "up")
    assert len(formed_unit["forming_center_observations"]) == 2
    assert formed_unit.get("completion_confirmation_witness") is None
    assert formed_live_entry["formal_next_segments"] == []
    assert formed_live_entry["validation"]["confirmed_plus_pending_exactly_covers_input"]
    assert audit_final_same_level_walks(formed_payload)["fail_count"] == 0


def test_formal_member_contact_still_completes_and_projects(monkeypatch):
    entry = _classify(
        monkeypatch,
        _rows(formal_member_contact=True)[:6],
    )
    payload = entry["payload"]
    completed = [unit for unit in payload["final_units"] if unit["unit_type"] == "walk"]
    assert len(completed) == 1
    unit = completed[0]
    assert (unit["start_seg_idx"], unit["end_seg_idx"]) == (1, 5)
    assert unit["completion_confirming_seg_idx"] == 6
    assert (
        unit["completion_confirmation_witness"]["confirmation_channel"]
        == "same_direction_third_bsp_member_contact"
    )
    assert len(entry["formal_next_segments"]) == 1
    assert entry["formal_next_segments"][0]["source_level_local_indices"] == list(range(1, 6))
    assert entry["validation"]["confirmed_plus_pending_exactly_covers_input"]
    assert audit_final_same_level_walks(payload)["fail_count"] == 0
