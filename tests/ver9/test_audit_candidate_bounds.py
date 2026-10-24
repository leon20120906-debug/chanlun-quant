"""Audit queries retain exact candidate evidence without enumerating later ends."""
from copy import deepcopy

import pytest

from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.l0_whole_priority import build_candidates, normalize_source


@pytest.mark.parametrize("policy", ["legacy_compatible", "strict"])
@pytest.mark.parametrize("points,limits", [
    # Confirmed reverse origin break, with subsequent continuation outside the query.
    ([2903.29, 2914.31, 2909.63, 2921.47, 2912.91, 2922.33,
      2908.78, 2919.03, 2894.13, 2923.62, 2911.18, 2921.27,
      2916.57, 2920.20, 2915.77, 2926.41], {0: 8, 5: 7, 8: 12}),
    # Prefix-three endpoint exception must see the short candidate first.
    ([105, 115, 100, 120, 110, 130, 105, 140], {0: 4, 2: 6}),
    # Mirrored prices exercise the downward endpoint comparisons.
    ([-105, -115, -100, -120, -110, -130, -105, -140], {0: 4, 2: 6}),
])
def test_bounded_audit_query_preserves_complete_candidate_records(policy, points, limits):
    rows = normalize_source([
        {"idx": offset + 611, "p1": first, "p2": second, "is_sure": True}
        for offset, (first, second) in enumerate(zip(points, points[1:]))
    ])
    before = deepcopy(rows)
    starts = tuple(limits)
    full, _ = build_candidates(
        rows, endpoint_policy=policy, _start_offsets=starts,
        third_bsp_context=L0ThirdBspContext(rows),
    )
    bounded, _ = build_candidates(
        rows, endpoint_policy=policy, _start_offsets=starts, _end_limits=limits,
        third_bsp_context=L0ThirdBspContext(rows),
    )
    expected = {
        start: [candidate for candidate in options if candidate["end_offset"] <= limits[start]]
        for start, options in full.items()
    }
    assert {start: options for start, options in bounded.items() if options} == {
        start: options for start, options in expected.items() if options
    }
    assert rows == before


def test_end_limits_cannot_silently_truncate_the_production_graph():
    rows = normalize_source([
        {"idx": i + 1, "p1": a, "p2": b, "is_sure": True}
        for i, (a, b) in enumerate(zip([0, 6, 4], [6, 4, 8]))
    ])
    with pytest.raises(ValueError, match="explicit start"):
        build_candidates(rows, _end_limits={0: 2})
