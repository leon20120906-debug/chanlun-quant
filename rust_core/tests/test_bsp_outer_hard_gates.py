"""Directed acceptance on saved, authoritative EURUSD and oil structures."""
from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'rust_core/src'), str(ROOT / 'delivery/src')]
from chan_bsp.outer_intervals import (
    center_range_violations, complete_outer_intervals, interval_macd_metrics,
    interval_span, role_centers,
)
from chan_bsp.first_class import detect_first_class_events
from chan_bsp.online.l0_internal import _outer_evidence


def saved(stub, name):
    return json.loads((ROOT / 'artifacts/mt5_sync_v24' / stub /
                       'sidepath_audit' / name).read_text(encoding='utf-8-sig'))


@pytest.fixture(scope='module')
def eur():
    stub = 'EURUSD_KL_TYPE_K_1M'
    bundle = saved(stub, stub + '_L0_to_L4_sidepath_full.json')
    centers = saved(stub, stub + '_L1_centers_sidepath.json')['centers']
    pair = [c for c in centers if c['center_id'] in (44, 45)]
    atoms = {r['idx']: r for r in bundle['levels']['L1']['segments']}
    report = next(r['payload'] for r in bundle['analysis_report']['levels'] if r['level'] == 'L1')
    owner = next(u for u in report['final_units'] if u['final_unit_id'] == 61)
    return bundle, pair, atoms, owner


def test_real_complete_intervals_and_same_authority_roles(eur, monkeypatch):
    import chan_recursive_engine.pipeline.l0_movement_classifier as classifier
    def forbidden(*args, **kwargs):
        raise AssertionError('a second structure division was attempted')
    monkeypatch.setattr(classifier, 'classify_l0_movements', forbidden)
    bundle, pair, atoms, owner = eur
    assert {c['parent_segment_idx'] for c in pair} == {61}
    a, c = complete_outer_intervals(*pair, atoms, direction='up')
    assert [r['idx'] for r in a] == [413, 414, 415]
    assert [r['idx'] for r in c] == [421, 422, 423]
    from_roles = complete_outer_intervals(*role_centers(owner), atoms, direction='up')
    assert [[r['idx'] for r in rows] for rows in from_roles] == [[413, 414, 415], [421, 422, 423]]
    assert interval_span(c, direction='up')['source_root_l0_segment_indices'] == list(range(2971, 2986))
    assert not center_range_violations(pair, atoms)
    bad = deepcopy(pair)
    bad[1]['connector_global_indices'].remove(414)
    with pytest.raises(ValueError, match='complete_A_or_C_missing'):
        complete_outer_intervals(*bad, atoms, direction='up')
    with pytest.raises(ValueError, match='role_evidence_missing'):
        role_centers({'segment_indices': owner['segment_indices']})


def bound_metrics(a, c):
    # Controlled strength values on real source geometry test detector wiring;
    # they are not empirical probabilities or claimed market MACD values.
    return {r['idx']: {
        'segment_idx': r['idx'], 'segment_t1': r['t1'], 'segment_t2': r['t2'],
        'source_root_l0_segment_indices': r['source_root_l0_segment_indices'],
        'macd_revision': 'same-prefix', 'bar_count': 1,
        'positive_area': 10. if r in a else 1., 'negative_area': 0.,
    } for r in [*a, *c]}


def run_first(bundle, pair, metrics):
    return detect_first_class_events(
        symbol='EURUSD', base_level='1M', target_level='L1',
        levels=bundle['levels'], centers_by_level={'L1': pair},
        macd_metrics_by_level={'L1': metrics},
        as_of_root_l0_idx=max(r for s in bundle['levels']['L0']['segments']
                              for r in s['source_root_l0_segment_indices']),
        input_snapshot_mode='saved_review_only', structure_manifest_revision='saved',
        algorithm_revision='V33', level_revision='saved', macd_revision='same-prefix',
        require_stable_parent_scope=True,
    )


def test_formal_detector_uses_full_intervals_and_terminal_atom(eur):
    bundle, pair, atoms, owner = eur
    a, c = complete_outer_intervals(*pair, atoms, direction='up')
    metrics = bound_metrics(a, c)
    assert interval_macd_metrics(a, metrics, direction='up', revision='same-prefix')['positive_area'] == 30.
    assert interval_macd_metrics(c, metrics, direction='up', revision='same-prefix')['positive_area'] == 3.
    events = run_first(bundle, pair, metrics)
    assert len(events) == 1, events
    event = events[0]
    assert event['critical_leg']['segment_idx'] == 423
    assert event['critical_leg']['root_l0_segment_indices'] == list(range(2983, 2986))
    assert event['event_time'] == atoms[423]['t2']
    assert event['evidence']['previous_leg_macd_area'] == 30.
    assert event['evidence']['current_leg_macd_area'] == 3.
    assert event['semantic_mapping']['status'] != 'original_chan_semantics_verified'
    bad = deepcopy(metrics)
    bad[414]['source_root_l0_segment_indices'] = [999]
    assert not run_first(bundle, pair, bad)
    # A whole extension member, not the center's fixed ZD/ZG, breaks DD/GG.
    bad_bundle = deepcopy(bundle)
    row = next(r for r in bad_bundle['levels']['L1']['segments'] if r['idx'] == 419)
    row['low'] = 1.15498
    assert not run_first(bad_bundle, pair, metrics)
    empirical = json.loads((ROOT / 'review/bsp_hard_gates_20261011/repro/outer_intervals_repro.json')
                           .read_text(encoding='utf-8'))['eurusd']
    real_metrics = {int(idx): {**metric, 'macd_revision': 'same-prefix'}
                    for idx, metric in empirical['six_atom_metrics'].items()}
    assert real_metrics[421]['positive_area'] > real_metrics[415]['positive_area']
    real_events = run_first(bundle, pair, real_metrics)
    assert len(real_events) == 1
    assert real_events[0]['evidence']['previous_leg_macd_area'] == pytest.approx(0.13890819)
    assert real_events[0]['evidence']['current_leg_macd_area'] == pytest.approx(0.07648303)
    assert real_events[0]['critical_leg']['segment_idx'] == 423
    assert real_events[0]['trigger']['status'] == 'PENDING'


def test_real_oil_overlap_is_explicit_outer_hard_failure():
    stub = '美国原油_-_现货__KL_TYPE_K_1M'
    bundle = saved(stub, stub + '_L0_to_L4_sidepath_full.json')
    report = next(r['payload'] for r in bundle['analysis_report']['levels'] if r['level'] == 'L0')
    owner = report['final_units'][-1]
    atoms = {r['idx']: r for r in report['segments']}
    centers = owner['forming_center_observations']
    assert center_range_violations(centers, atoms) == ['center_dd_gg_overlap']
    atom = atoms[4288]
    result = _outer_evidence(unit=owner, atoms=atoms, atom=atom,
                             native={**atom, 'end_bar_idx': 0}, rows=[], macd_rows=[])
    assert result['qualified'] is False
    assert 'center_dd_gg_overlap' in result['reasons']
    assert 'outer_complete_role_evidence_missing' in result['reasons']


def test_dd_gg_touch_all_centers_and_role_exclusions():
    atoms = {i: {'idx': i, 'p1': lo, 'p2': hi, 'low': lo, 'high': hi}
             for i, lo, hi in [(1, 1., 2.), (2, 3., 4.), (3, 2., 2.5), (4, -100., 100.)]}
    centers = [{'segment_indices': [1]}, {'segment_indices': [2]}, {'segment_indices': [3]}]
    assert center_range_violations(centers, atoms) == ['center_dd_gg_overlap']
    centers = [{'segment_indices': [1], 'connector_global_indices': [4]},
               {'segment_indices': [2], 'leave_global_indices': [4]}]
    assert not center_range_violations(centers, atoms)


def test_unselected_observations_cannot_veto_selected_authority_roles(eur):
    bundle = eur[0]
    report = next(r['payload'] for r in bundle['analysis_report']['levels'] if r['level'] == 'L0')
    atoms = {r['idx']: r for r in report['segments']}
    owner = next(u for u in report['final_units']
                 if u.get('l0_whole_priority_role_facts', {}).get('valid') is True
                 and len(u['l0_whole_priority_role_facts'].get('centers', [])) >= 2)
    selected = role_centers(owner)
    assert not center_range_violations(selected, atoms)
    # Controlled corruption of unselected chart observations must not change
    # the already selected, unchanged real V33 role interpretation.
    owner = {**owner, 'forming_center_observations': [selected[0], selected[0]]}
    atom = atoms[owner['segment_indices'][-1]]
    result = _outer_evidence(unit=owner, atoms=atoms, atom=atom,
                             native={**atom, 'end_bar_idx': 0}, rows=[], macd_rows=[])
    assert 'center_dd_gg_overlap' not in result['reasons']
