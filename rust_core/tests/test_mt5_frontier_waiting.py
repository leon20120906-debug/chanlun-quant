from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT.parent / 'delivery/src')]
from mt5_sync_support import frontier_waiting as wait
from chan_recursive_engine.pipeline import frozen_pending_incremental as native


def _rejection(previous_state, variant='valid'):
    """Minimal legacy frame contract; real four-symbol cases run in acceptance."""
    level_name = 'L0'
    pending_start = 1
    frozen_units = []
    current_input = [dict(idx=i, t1=f'2026-01-01 00:0{i}:00', t2=f'2026-01-01 00:0{i+1}:00', p1=a, p2=b, low=min(a, b), high=max(a, b), direction=d, is_sure=True, source_root_l0_segment_indices=[i]) for i, a, b, d in [(1, 10, 9, 'down'), (2, 9, 12, 'up')]]
    merged_l0 = current_input
    units = [dict(unit_type='residual', forming_kind='blocked_suffix', completion_state='blocked', recursive_projection_blocked=True, unresolved_reason='confirmed_tail_hard_failure_not_pending', start_seg_idx=1, end_seg_idx=2, segment_indices=[1, 2], hard_structure_violations=['forming_walk_origin_not_directional_p1_p2_extreme', 'no_hard_clean_structural_completion_path_in_source_closure'])]
    validation = {key: True for key in wait._REQUIRED}
    validation.update(no_internal_residual=False, recursive_projection_hard_gap_count=0, final_residual_count=1, missing_input_segment_indices=[], duplicate_input_segment_indices=[], unknown_input_segment_indices=[])
    failed = ['no_internal_residual']
    if variant == 'coverage':
        validation['confirmed_plus_pending_exactly_covers_input'] = False
    elif variant == 'interior':
        units[0]['end_seg_idx'] = 1
    elif variant == 'unknown':
        units[0]['hard_structure_violations'].append('unknown_program_failure')
    elif variant == 'open_role_frontier':
        units[0]['hard_structure_violations'].append('forming_no_legal_role_frontier')
    raise RuntimeError('pending_only_stitch_validation_failed:L0:no_internal_residual:' + repr(validation))


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.setattr(native, 'classify_frozen_pending_only', _rejection)
    state = dict(revision='sha256:old-state', algorithm_revision='sha256:rules', symbol='WAIT', base_level='1M')
    directory = tmp_path / 'out' / 'WAIT_KL_TYPE_K_1M'
    directory.mkdir(parents=True)
    state_path, receipt_path = directory / 'state.json', directory / 'receipt.json'
    state_path.write_text(json.dumps(state), encoding='utf-8')
    receipt_path.write_text('{"previous_publication":"verified by caller"}', encoding='utf-8')
    return dict(binding=dict(previous_state_revision=state['revision'], algorithm_revision=state['algorithm_revision'], physical_l0_revision='sha256:input', force_full=False, rule_change_rebaseline=False), previous_state=state, checkpoint_verified=True, checkpoint_paths=[state_path, receipt_path], checkpoint_path=directory / 'logs' / 'waiting_state.json', market_revision='sha256:closed-bars')


def _create(context, variant='valid'):
    try:
        _rejection(context['previous_state'], variant)
    except RuntimeError as error:
        return wait.create_waiting(error, **context)


@pytest.mark.parametrize('variant', ['valid', 'open_role_frontier'])
def test_verified_wait_preserves_publication_and_reuses_exact_source(context, variant):
    before = [path.read_bytes() for path in context['checkpoint_paths']]
    first = _create(context, variant)
    assert isinstance(first, wait.MarketFrontierWaiting)
    proof = json.loads(Path(first.waiting_evidence_path).read_text(encoding='utf-8'))
    assert proof['fresh_analysis_completed'] is False
    assert proof['tail_completed'] is False and proof['tail_projected'] is False
    assert proof['native_evidence']['affected_root_l0_sources']
    again = wait.load_waiting(**context)
    assert again.waiting_evidence_reused is True
    assert first.waiting_evidence_revision == again.waiting_evidence_revision
    assert before == [path.read_bytes() for path in context['checkpoint_paths']]
    changed = dict(context, binding=dict(context['binding'], physical_l0_revision='sha256:new-input'))
    assert wait.load_waiting(**changed) is None
    wait.clear_waiting(context['checkpoint_path'])
    assert Path(first.waiting_evidence_path).exists()


@pytest.mark.parametrize('variant', ['coverage', 'interior', 'unknown'])
def test_execution_or_interior_failure_stays_failure(context, variant):
    assert _create(context, variant) is None
    assert not context['checkpoint_path'].exists()


def test_unverified_baseline_and_fake_message_cannot_wait(context):
    assert _create(dict(context, checkpoint_verified=False)) is None
    assert wait.create_waiting(RuntimeError('pending_only_stitch_validation_failed:L0:no_internal_residual:{}'), **context) is None


@pytest.mark.parametrize('variant', ['valid', 'wrong_baseline', 'changed_effective_state', 'untrusted_frame'])
def test_successful_bundle_migration_retains_published_identity(context, monkeypatch, variant):
    from copy import deepcopy
    from chan_recursive_engine.pipeline import same_level_delivery as delivery

    original = context['previous_state']
    original['current_manifest_revision'] = 'sha256:published-manifest'
    baseline = {'manifest': {'revision': original['current_manifest_revision']}}
    proof = dict(valid=True, state_revision=original['revision'],
                 baseline_manifest_revision=original['current_manifest_revision'])
    migrated = dict(original, processing_policy=native.PENDING_ONLY_POLICY,
                    incremental_scope='pending_only', frozen_baseline_proof=proof,
                    migrated_from_manifest_revision=original['current_manifest_revision'])
    migrated['revision'] = wait._revision({k: v for k, v in migrated.items() if k != 'revision'})

    def rebuild(bundle, *, frozen_baseline_proof, previous_state_revision, **kwargs):
        assert bundle == baseline
        assert frozen_baseline_proof == proof
        assert previous_state_revision == original['revision']
        return deepcopy(migrated)

    def authoritative_frame(previous_state):
        symbol, base_level = previous_state['symbol'], previous_state['base_level']
        algorithm_revision = previous_state['algorithm_revision']
        pending_mode, force_full, rebaseline_mode = True, False, False
        unpublished_baseline_proof = None
        tail_scope_baseline, frozen_baseline_proof = baseline, dict(proof)
        effective_previous_state = deepcopy(migrated)
        if variant == 'wrong_baseline':
            frozen_baseline_proof['state_revision'] = 'sha256:other-state'
        elif variant == 'changed_effective_state':
            effective_previous_state['unexpected_change'] = True
            effective_previous_state['revision'] = wait._revision(
                {k: v for k, v in effective_previous_state.items() if k != 'revision'})
        _rejection(effective_previous_state)

    monkeypatch.setattr(native, 'migrate_successful_bundle_state', rebuild)
    trusted_frame = authoritative_frame if variant != 'untrusted_frame' else lambda: None
    monkeypatch.setattr(delivery, 'build_authoritative_l0_to_l4_outcome', trusted_frame)
    try:
        authoritative_frame(original)
    except RuntimeError as error:
        result = wait.create_waiting(error, **context)
    if variant == 'valid':
        assert isinstance(result, wait.MarketFrontierWaiting)
        saved = json.loads(Path(result.waiting_evidence_path).read_text(encoding='utf-8'))
        assert saved['binding']['previous_state_revision'] == original['revision']
        assert result.retained_state_revision == original['revision']
    else:
        assert result is None


def test_corrupt_wait_evidence_is_not_reused(context):
    first = _create(context)
    path = Path(first.waiting_evidence_path)
    proof = json.loads(path.read_text(encoding='utf-8'))
    proof['native_evidence']['blocked_sources'][0]['p2'] = 999
    path.write_text(json.dumps(proof), encoding='utf-8')
    with pytest.raises(RuntimeError, match='market_frontier_wait_evidence_invalid'):
        wait.load_waiting(**context)


def test_corrupt_pointer_binding_is_not_silently_reclassified(context):
    _create(context)
    pointer = json.loads(context['checkpoint_path'].read_text(encoding='utf-8'))
    pointer['binding']['physical_l0_revision'] = 'corrupt-input-revision'
    context['checkpoint_path'].write_text(json.dumps(pointer), encoding='utf-8')
    with pytest.raises(RuntimeError, match='market_frontier_wait_checkpoint_invalid'):
        wait.load_waiting(**context)


def _row(value):
    return dict(symbol='WAIT', base_level='1M', status='waiting', ok=False, waiting=True, fresh_analysis_completed=False, failure_class='market_frontier_blocked', bars=0, waiting_evidence_path=value.waiting_evidence_path, waiting_evidence_revision=value.waiting_evidence_revision, retained_state_revision=value.retained_state_revision)


@pytest.mark.parametrize('with_failure', [False, True])
def test_cycle_accounts_waiting_separately_from_real_failures(context, monkeypatch, with_failure):
    import mt5_sync_engine as engine
    waiting = _row(_create(context))
    rows = [dict(symbol='OK', base_level='1M', status='ok', ok=True, bars=3), waiting]
    if with_failure:
        rows.append(dict(symbol='FAIL', base_level='1M', status='failed', ok=False, error='unexpected worker exception', exception_type='RuntimeError'))
    monkeypatch.setattr(engine, '_run_jobs_supervised', lambda *args, **kwargs: rows)
    manifest = engine.run_cycle(symbols=[row['symbol'] for row in rows], base_levels=['1M'], output_dir=context['checkpoint_path'].parents[2], mt5_dir=context['checkpoint_path'].parents[2] / 'mt5', rust_bin='unused', window_days=1, overlap_days=0, fetch_chunk_days=1, max_depth=4, start_date='2026-01-01', end_date='2026-01-02', max_workers=1, job_timeout_seconds=7)
    assert manifest['ok'] == 1 and manifest['waiting'] == 1
    assert manifest['failed'] == int(with_failure)
    assert manifest['all_analyses_passed'] is False
    assert manifest['execution_status'] == ('failed' if with_failure else 'completed_with_waiting')
    assert [row['symbol'] for row in manifest['failed_jobs']] == (['FAIL'] if with_failure else [])


def test_periodic_wait_keeps_all_symbols_in_normal_next_cycle(context, monkeypatch):
    script = ROOT / 'scripts/run_mt5_periodic_sync.py'
    monkeypatch.syspath_prepend(str(script.parent))
    spec = importlib.util.spec_from_file_location('periodic_frontier_wait_test', script)
    periodic = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(periodic)
    calls = []
    row = _row(_create(context))
    def run(cycle, symbols):
        calls.append((cycle, symbols))
        return {'waiting_jobs': [row]}
    periodic._run_periodically(run, symbols=['OK', 'WAIT'], sleeper=lambda delay: None, rest_seconds=1, max_cycles=2)
    assert calls == [(1, ['OK', 'WAIT']), (2, ['OK', 'WAIT'])]
    assert periodic._cycle_failure_class({'results': [row], 'failed_jobs': []}) == ''


def test_rebaseline_right_edge_tail_wait_reuses_and_expires_on_new_l0(context):
    binding = dict(
        context['binding'],
        force_full=True,
        rule_change_rebaseline=True,
        market_input_revision='market-bar-1',
    )
    segments = [
        {'idx': idx, 't1': f'2026-01-01 00:0{idx}:00', 't2': f'2026-01-01 00:0{idx+1}:00',
         'p1': 100.0 + idx, 'p2': 101.0 + idx, 'low': 100.0 + idx, 'high': 101.0 + idx,
         'direction': 'up' if idx % 2 == 0 else 'down', 'is_sure': True}
        for idx in range(1, 5)
    ]
    outcome = {
        'report': {
            'levels': [{
                'level': 0,
                'level_name': 'L0',
                'payload': {
                    'segments': segments,
                    'final_units': [
                        {'final_unit_id': 0, 'unit_type': 'historical_prefix_residual', 'segment_indices': [1]},
                        {
                            'final_unit_id': 1,
                            'unit_type': 'residual',
                            'direction': 'up',
                            'segment_indices': [2, 3, 4],
                            'unresolved_reason': 'confirmed_tail_hard_failure_not_pending',
                            'recursive_projection_blocked': True,
                        },
                    ],
                    'whole_priority_diagnostics': {
                        'tail_window_optimization': {
                            'status': 'scope_unresolved',
                            'reason': 'no_hard_clean_structural_completion_path_in_source_closure',
                        }
                    },
                    'fallback_repair': {
                        'after_audit': {
                            'fail_count': 1,
                            'contract_checks': {
                                'window_reaches_physical_tail': True,
                                'window_unresolved_independently_rechecked': True,
                            },
                            'issue_counts': {
                                'no_hard_clean_structural_completion_path_in_source_closure': 1,
                            },
                        }
                    },
                },
            }]
        }
    }
    validation = {
        'passed': False,
        'errors': [
            'L0: V26 tail window unresolved: scope_unresolved: no_hard_clean_structural_completion_path_in_source_closure',
            'quality gate structural validation failed',
            'quality gate contains severe anomalies',
        ],
    }
    created = wait.create_rebaseline_waiting(
        RuntimeError('L0: V26 tail window unresolved: scope_unresolved: no_hard_clean_structural_completion_path_in_source_closure'),
        outcome=outcome,
        validation=validation,
        binding=binding,
        previous_state=context['previous_state'],
        checkpoint_verified=True,
        checkpoint_paths=context['checkpoint_paths'],
        checkpoint_path=context['checkpoint_path'],
        market_revision='market-bar-1',
    )
    assert created is not None
    assert created.waiting_evidence_reused is False
    # Advancing 1M bar without changing physical L0 reuses the verified WAIT.
    reused = wait.load_waiting(
        binding={**binding, 'market_input_revision': 'market-bar-2'},
        previous_state=context['previous_state'],
        checkpoint_verified=True,
        checkpoint_paths=context['checkpoint_paths'],
        checkpoint_path=context['checkpoint_path'],
        market_revision='market-bar-2',
    )
    assert reused is not None and reused.waiting_evidence_reused is True
    assert reused.waiting_evidence_revision == created.waiting_evidence_revision
    # New physical L0 segment immediately expires the WAIT so rebaseline retries.
    expired = wait.load_waiting(
        binding={**binding, 'physical_l0_revision': 'input-2'},
        previous_state=context['previous_state'],
        checkpoint_verified=True,
        checkpoint_paths=context['checkpoint_paths'],
        checkpoint_path=context['checkpoint_path'],
        market_revision='market-bar-3',
    )
    assert expired is None

