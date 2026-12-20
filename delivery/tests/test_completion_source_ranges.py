"""The complete tail remains checked while repeated scans become range queries."""
from copy import deepcopy
import random

import pytest

from chan_recursive_engine.pipeline.completion_source_ranges import CompletionSourceRanges
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline import l0_whole_priority as core


def rows_for_prices(prices):
    return [dict(idx=100 + i * 3, p1=float(a), p2=float(b),
                 low=float(min(a, b)), high=float(max(a, b)),
                 direction='up' if b > a else 'down', is_sure=True)
            for i, (a, b) in enumerate(zip(prices, prices[1:]))]


def padded_bsp_rows(mirror=False):
    prices = [23829.6, 25627.4, 25496.0, 25836.9, 24809.4, 25256.6]
    prices = [prices[0] + (i % 2) for i in range(140)] + prices
    rows = rows_for_prices(prices)
    for position, row in enumerate(rows):
        row['idx'] = 100 + position
    rows[141]['low'] = 25372.0
    rows[141]['high'] = 25646.2
    if mirror:
        for row in rows:
            row['p1'], row['p2'] = 60000-row['p1'], 60000-row['p2']
            row['low'], row['high'] = 60000-row['high'], 60000-row['low']
            row['direction'] = 'down' if row['direction'] == 'up' else 'up'
    return rows


def test_range_queries_equal_literal_scans_in_any_order():
    rng = random.Random(90271)
    rows = rows_for_prices([float((i % 2) * 10) for i in range(301)])
    for row in rows:
        row['is_sure'] = rng.choice([True, True, True, False, None])
        row['direction'] = rng.choice(['up', 'down', '', None, 'invalid'])
    index = CompletionSourceRanges.build(rows)
    assert index is not None
    ranges = [(start, stop) for start in range(len(rows)+1)
              for stop in range(start, len(rows)+1)]
    rng.shuffle(ranges)
    for start, stop in ranges:
        chunk = rows[start:stop]
        assert index.all_confirmed(start, stop) == (not any(r.get('is_sure') is False for r in chunk))
        assert index.alternates(start, stop) == (not any(
            str(a.get('direction') or '') == str(b.get('direction') or '')
            for a, b in zip(chunk, chunk[1:])))


@pytest.mark.parametrize('mirror', [False, True])
@pytest.mark.parametrize('change', ['none', 'tail_false', 'gap_false', 'same_direction', 'invalid_direction', 'touch'])
def test_terminal_bsp_full_witness_equal_with_future_tail_rejections(mirror, change):
    rows = padded_bsp_rows(mirror)
    if change == 'tail_false':
        rows[-1]['is_sure'] = False
    elif change == 'gap_false':
        rows[141]['is_sure'] = False
    elif change == 'same_direction':
        rows[-1]['direction'] = rows[-2]['direction']
    elif change == 'invalid_direction':
        rows[-2]['direction'] = 'invalid'
    elif change == 'touch':
        rows[-1]['low' if mirror else 'high'] = 60000-25496.0 if mirror else 25496.0
    candidate = dict(start_offset=140, end_offset=142,
                     direction='down' if mirror else 'up', segment_count=3)
    graph = {140: [candidate]}
    outputs = []
    for use_index in (False, True):
        context = L0ThirdBspContext(rows, protect_origin_prefix=True)
        kwargs = dict(physical_end_offset=len(rows)-1,
                      terminal_pending_allowed=lambda _start: True,
                      third_bsp_context=context)
        if use_index:
            kwargs['_source_ranges'] = CompletionSourceRanges.build(rows)
        outputs.append(core._v40_terminal_reverse_third_bsp_confirmation_witness(rows, graph, candidate, **kwargs))
    assert outputs[0] == outputs[1]
    if change == 'none':
        assert outputs[0] is not None
        assert outputs[0]['confirmation_effective_seg_idx'] == rows[-1]['idx']
    else:
        assert outputs[0] is None


def test_range_index_rejects_unusual_source_without_coercing_it():
    class CustomRow(dict):
        pass

    class CustomDirection:
        def __str__(self):
            raise AssertionError('optional index must not coerce source values')

    rows = padded_bsp_rows()
    assert CompletionSourceRanges.build(rows[:10]) is None
    modified = deepcopy(rows)
    modified[0] = CustomRow(modified[0])
    assert CompletionSourceRanges.build(modified) is None
    modified = deepcopy(rows)
    modified[0]['direction'] = CustomDirection()
    assert CompletionSourceRanges.build(modified) is None
    assert not CompletionSourceRanges.build(rows).matches(list(rows))


@pytest.mark.parametrize('numeric_kind', ['float', 'int', 'float_subclass'])
def test_full_domain_endpoint_query_matches_every_old_suffix(numeric_kind):
    class Number(float):
        pass

    conversion = {'float': float, 'int': int, 'float_subclass': Number}[numeric_kind]
    rng = random.Random(701)
    rows = rows_for_prices([rng.randrange(-20, 21) for _ in range(301)])
    # Ties, negative prices and non-contiguous source idx are intentional.
    for row in rows:
        row['p1'], row['p2'] = conversion(row['p1']), conversion(row['p2'])
    context = L0ThirdBspContext(rows, protect_origin_prefix=True)
    cache = core._new_v28_endpoint_proof_cache(rows, third_bsp_context=context,
                                              segment_by_idx={r['idx']: r for r in rows})
    for start in range(len(rows)):
        suffix = rows[start:]
        for direction in ('up', 'down', 'invalid'):
            original = core._candidate_start_is_directional_p1_p2_extreme(
                suffix, dict(start_offset=0, end_offset=len(suffix)-1, direction=direction))
            indexed = core._candidate_start_is_directional_p1_p2_extreme(
                rows, dict(start_offset=start, end_offset=len(rows)-1, direction=direction), proof_cache=cache)
            assert original == indexed
    assert cache._endpoint_geometry_bind_count == 1
    if numeric_kind == 'float':
        assert cache._endpoint_geometry_query_count == len(rows) * 3
    else:
        assert cache._endpoint_geometry_query_count == 0


@pytest.mark.parametrize('direction', ['up', 'down'])
@pytest.mark.parametrize('distance', [0.0, 0.5e-10, 1.0e-10, 2.0e-10])
def test_suffix_origin_range_preserves_epsilon_at_both_endpoint_kinds(direction, distance):
    rows = rows_for_prices([float(i % 2) for i in range(301)])
    start = 127
    if direction == 'up':
        for row in rows:
            row['p1'], row['p2'] = 1.0, 2.0
        rows[start]['p1'] = 0.0
        rows[-2]['p1'] = -distance
        rows[-1]['p2'] = -distance
    else:
        for row in rows:
            row['p1'], row['p2'] = -1.0, -2.0
        rows[start]['p1'] = 0.0
        rows[-2]['p1'] = distance
        rows[-1]['p2'] = distance
    suffix = rows[start:]
    context = L0ThirdBspContext(rows, protect_origin_prefix=True)
    cache = core._new_v28_endpoint_proof_cache(rows, third_bsp_context=context,
                                              segment_by_idx={r['idx']: r for r in rows})
    expected = core._candidate_start_is_directional_p1_p2_extreme(
        suffix, dict(start_offset=0, end_offset=len(suffix)-1, direction=direction))
    actual = core._candidate_start_is_directional_p1_p2_extreme(
        rows, dict(start_offset=start, end_offset=len(rows)-1, direction=direction), proof_cache=cache)
    assert expected == actual == (distance <= core.EPSILON)


@pytest.mark.parametrize('mirror', [False, True])
@pytest.mark.parametrize('later_change', ['none', 'unconfirmed', 'origin_break', 'same_direction'])
def test_early_bsp_still_checks_the_later_whole_physical_tail(mirror, later_change):
    rows = padded_bsp_rows(False)
    prices = [rows[-1]['p2'], 24951.5, 25704.5, 25079.6, 25814.6]
    for new in rows_for_prices(prices):
        new['idx'] = rows[-1]['idx'] + 1
        rows.append(new)
    if later_change == 'unconfirmed':
        rows[-1]['is_sure'] = False
    elif later_change == 'origin_break':
        rows[-1]['p2'] = rows[142]['p2'] + 1.0
        rows[-1]['high'] = rows[-1]['p2']
    elif later_change == 'same_direction':
        rows[-1]['direction'] = rows[-2]['direction']
    if mirror:
        for row in rows:
            row['p1'], row['p2'] = 60000-row['p1'], 60000-row['p2']
            row['low'], row['high'] = 60000-row['high'], 60000-row['low']
            row['direction'] = 'down' if row['direction'] == 'up' else 'up'
    candidate = dict(start_offset=140, end_offset=142,
                     direction='down' if mirror else 'up', segment_count=3)
    outputs = []
    for use_index in (False, True):
        outputs.append(core._v40_terminal_reverse_third_bsp_confirmation_witness(
            rows, {140: [candidate]}, candidate,
            physical_end_offset=len(rows)-1,
            terminal_pending_allowed=lambda _start: True,
            third_bsp_context=L0ThirdBspContext(rows, protect_origin_prefix=True),
            _source_ranges=CompletionSourceRanges.build(rows) if use_index else None))
    assert outputs[0] == outputs[1]
    if later_change == 'none':
        assert outputs[0]['confirmation_effective_seg_idx'] == rows[144]['idx']
        assert outputs[0]['reverse_physical_tail_range'][-1] == rows[-1]['idx']
        assert outputs[0]['reverse_physical_tail_segment_count'] == 6
    else:
        assert outputs[0] is None
