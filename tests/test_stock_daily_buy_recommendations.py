from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
from _paths import add_project_paths
add_project_paths()
from a_share_scanner import scanner
from a_share_scanner.report import write_daily_reports


def _candidate(symbol, code, gap, identity):
    return {'symbol': symbol, 'name': '样本股票', 'side': 'sell' if code.endswith('S') else 'buy',
            'bsp_code': code, 'bsp_label': '一买' if code == '1B' else '三买', 'event_id': identity,
            'target_level': 'L0', 'candidate_bucket': 'confirmed', 'event_time': '2026-09-24 14:00:00',
            'confirmation_time': '2026-09-24 14:55:00', 'event_price': 100, 'current_price': 101,
            'entry_gap_pct': gap, 'recommendation_basis': 'authoritative_l0_movement_centers',
            'freshness': {'event_age_bars': 12, 'max_event_age_bars': 48, 'confirmation_age_minutes': 5},
            'invalidation': {'price': 100}}


def test_daily_only_1b_3b_filters_before_limits_and_deduplicates(monkeypatch, tmp_path):
    def fake_scan(*, stock, **kwargs):
        symbol = stock['symbol']
        candidates = [_candidate(symbol, code, gap, symbol+code) for code, gap in
                      [('1B', 1), ('2B', 0), ('3B', 2), ('1S', 0)]]
        candidates.append(_candidate(symbol, '1B', 3, symbol+'duplicate'))
        return {'ok': True, 'symbol': symbol, 'candidates': candidates}
    monkeypatch.setattr(scanner, 'scan_symbol', fake_scan)
    scan = scanner.run_daily_scan(stocks=[{'symbol': 'sh.600000'}, {'symbol': 'sz.000001'}],
        config={'end_date': '2026-09-24', 'max_workers': 1, 'top_n': 2, 'watch_n': 0,
                'include_sides': ['buy'], 'include_bsp_codes': ['1B', '3B'],
                'limit_per_bsp_code': True, 'deduplicate_stocks_per_bsp_code': True})
    assert scan['publishable'] is True
    assert [row['bsp_code'] for row in scan['candidates']].count('1B') == 2
    assert [row['bsp_code'] for row in scan['candidates']].count('3B') == 2
    assert len({(row['symbol'], row['bsp_code']) for row in scan['candidates']}) == 4
    assert all(row['side'] == 'buy' for row in scan['candidates'])
    files = write_daily_reports(scan=scan, output_dir=tmp_path, trade_date='2026-09-24')
    page = Path(files['html']).read_text(encoding='utf-8')
    payload = json.loads(Path(files['json']).read_text(encoding='utf-8'))
    assert payload['include_bsp_codes'] == ['1B', '3B']
    assert '一买候选 · 2 只' in page and '三买候选 · 2 只' in page
    assert '距买点：' in page and '买点龄：' in page
    assert page.count('<table>') == 1  # Existing canonical HTML table remains available.
    from a_share.run_daily_supervised import _csv_matches_canonical_candidates, _html_matches_canonical_candidates
    assert _csv_matches_canonical_candidates(Path(files['csv']), payload['candidates'])
    assert _html_matches_canonical_candidates(page, payload['candidates'])


def test_daily_local_entry_forces_no_send_and_keeps_sample_success_separate(monkeypatch, tmp_path):
    path = ROOT/'scripts/a_share/run_daily_buy_recommendation.py'
    spec = importlib.util.spec_from_file_location('stock_buy_daily_entry', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'now_shanghai', lambda: datetime(2026, 9, 24, 16, 0, tzinfo=ZoneInfo('Asia/Shanghai')))
    universe = tmp_path/'stocks.csv'
    universe.write_text('fixture', encoding='utf-8')
    calls = []
    def fake_main(argv):
        calls.append(argv)
        output = Path(argv[argv.index('--output-dir')+1])
        output.mkdir(parents=True, exist_ok=True)
        run_revision = json.loads(Path(
            argv[argv.index('--run-revision-evidence')+1]
        ).read_text(encoding='utf-8'))
        (output/'daily_candidates.json').write_text(json.dumps({'trade_date': '2026-09-24',
            'candidates': [_candidate('sh.600000', '1B', 1, 'fixture')]}), encoding='utf-8')
        (output/'scan_summary.json').write_text(json.dumps({'run_revision': {
            **run_revision, 'worker_validation': {'passed': True,
                'checked_successful_workers': 1, 'mismatch_count': 0}}}), encoding='utf-8')
        (output/'scan_results.json').write_text('[]', encoding='utf-8')
        return 0
    monkeypatch.setattr(module, 'scan_main', fake_main)
    assert module.main(['--universe-csv', str(universe), '--no-refresh', '--limit', '1',
                        '--output-root', str(tmp_path/'reports'), '--state-root', str(tmp_path/'state')]) == 0
    assert '--no-send' in calls[0] and '--no-refresh' in calls[0] and '--refresh-universe' not in calls[0]
    assert (tmp_path/'state/daily_buy/latest_sample_success.json').is_file()
    assert not (tmp_path/'state/daily_buy/latest_success.json').exists()


def test_daily_revision_mismatch_records_failure_without_replacing_success(monkeypatch, tmp_path):
    path = ROOT/'scripts/a_share/run_daily_buy_recommendation.py'
    spec = importlib.util.spec_from_file_location('stock_buy_revision_failure', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'now_shanghai', lambda: datetime(
        2026, 9, 24, 16, 0, tzinfo=ZoneInfo('Asia/Shanghai')))
    universe = tmp_path/'stocks.csv'
    universe.write_text('fixture', encoding='utf-8')
    latest = tmp_path/'state/daily_buy/latest_success.json'
    latest.parent.mkdir(parents=True)
    latest.write_text(json.dumps({'status': 'SUCCEEDED', 'report_path': 'old.html'}),
                      encoding='utf-8')
    before = latest.read_bytes()

    def fake_main(argv):
        output = Path(argv[argv.index('--output-dir')+1])
        output.mkdir(parents=True, exist_ok=True)
        (output/'daily_candidates.json').write_text(json.dumps({
            'trade_date': '2026-09-24', 'candidates': []}), encoding='utf-8')
        (output/'scan_summary.json').write_text(json.dumps({'run_revision': {
            'run_revision_id': 'sha256:wrong',
            'worker_validation': {'passed': True}}}), encoding='utf-8')
        (output/'scan_results.json').write_text('[]', encoding='utf-8')
        return 0

    monkeypatch.setattr(module, 'scan_main', fake_main)
    assert module.main(['--universe-csv', str(universe), '--no-refresh-universe',
                        '--output-root', str(tmp_path/'reports'),
                        '--state-root', str(tmp_path/'state')]) == 1
    assert latest.read_bytes() == before
    last_run = json.loads((latest.parent/'last_run.json').read_text(encoding='utf-8'))
    assert last_run['status'] == 'FAILED'
    assert last_run['run_revision_id'] != 'sha256:wrong'
    assert Path(last_run['diagnostics_path']).is_file()


def test_daily_rejects_legacy_structure_without_formal_fractal_proof(tmp_path):
    event = dict(_candidate('sh.600000', '1B', 1, 'eligible-l0'),
                 analysis_lane='historical_morphology', recommendation_status='eligible',
                 internal_divergence={'qualified': True, 'rule': 'l0_internal_trend_structure_required_v2',
                                      'strict_internal_structure_verified': True, 'strict_lower_level_trend_claimed': True},
                 first_discovered_at=None,
                 confirmation_time_basis='v33_completion_witness_endpoint_not_first_discovery')
    candidates = scanner.l0_recommendation_candidates(
        {'recommendations': [event]}, symbol='sh.600000', name='样本股票')
    assert candidates == []
    scan = {'recommendation_level': 'L0', 'include_bsp_codes': ['1B', '3B'],
            'candidates': candidates, 'results': []}
    files = write_daily_reports(scan=scan, output_dir=tmp_path/'l0', trade_date='2026-09-24')
    payload = json.loads(Path(files['json']).read_text(encoding='utf-8'))
    assert payload['candidates'] == []
    assert '一买候选 · 0 只' in Path(files['html']).read_text(encoding='utf-8')

    legacy = dict(event, target_level='L1', recommendation_basis='other_historical_lane')
    legacy_files = write_daily_reports(
        scan=dict(scan, candidates=[legacy]), output_dir=tmp_path/'legacy', trade_date='2026-09-24')
    assert json.loads(Path(legacy_files['json']).read_text(encoding='utf-8'))['candidates'] == []


def test_daily_failed_scan_preserves_previous_success_and_forces_no_send(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location(
        'stock_buy_daily_failure_entry', ROOT/'scripts/a_share/run_daily_buy_recommendation.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'now_shanghai', lambda: datetime(2026, 9, 24, 16, 0, tzinfo=ZoneInfo('Asia/Shanghai')))
    universe = tmp_path/'stocks.csv'
    universe.write_text('fixture', encoding='utf-8')
    previous = tmp_path/'state/daily_buy/latest_success.json'
    previous.parent.mkdir(parents=True)
    old_states = tmp_path/'previous_end_states'
    old_states.mkdir()
    (old_states/'sh_600000.json').write_text('{"records":{"old":"retained"}}', encoding='utf-8')
    previous.write_text(json.dumps({'status': 'SUCCEEDED', 'report_path': 'previous-success.html',
                                    'l0_end_state_dir': str(old_states)}), encoding='utf-8')
    before = previous.read_bytes()
    calls = []
    monkeypatch.setattr(module, 'scan_main', lambda argv: calls.append(argv) or 1)
    assert module.main(['--universe-csv', str(universe), '--no-refresh-universe',
                        '--output-root', str(tmp_path/'reports'), '--state-root', str(tmp_path/'state')]) == 1
    assert '--no-send' in calls[0]
    assert calls[0][calls[0].index('--l0-end-state-generation')+1] == str(old_states)
    assert json.loads((old_states/'sh_600000.json').read_text(encoding='utf-8'))['records'] == {'old': 'retained'}
    assert previous.read_bytes() == before
    assert json.loads((previous.parent/'last_run.json').read_text(encoding='utf-8'))['status'] == 'FAILED'
    assert not list((tmp_path/'reports').rglob('daily_candidates.html'))


def test_end_observer_generation_stages_success_and_retains_failed_symbol(tmp_path):
    spec = importlib.util.spec_from_file_location(
        'stock_end_state_entry', ROOT/'scripts/a_share/run_daily_buy_recommendation.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    previous = tmp_path/'old'
    previous.mkdir()
    (previous/'sh_600000.json').write_text('{"old":true}', encoding='utf-8')
    (previous/'sh_600009.json').write_text('{"failed_symbol":"retained"}', encoding='utf-8')
    output = tmp_path/'new'
    output.mkdir()
    proposal = {'schema_version': 'a_share_l0_end_observer_state_v2', 'symbol': 'sh.600000',
                'replay': False, 'records': {'observation': {'state': 'WATCH', 'formal_bsp': False}}}
    (output/'scan_results.json').write_text(json.dumps([
        {'symbol': 'sh.600000', 'ok': True, 'l0_end_state_proposal': proposal},
        {'symbol': 'sh.600009', 'ok': False}]), encoding='utf-8')
    generation = module._stage_end_states(output, previous)
    assert json.loads((generation/'sh_600000.json').read_text(encoding='utf-8')) == proposal
    assert (generation/'sh_600009.json').read_bytes() == (previous/'sh_600009.json').read_bytes()
    assert json.loads((previous/'sh_600000.json').read_text(encoding='utf-8')) == {'old': True}


def test_l0_daily_explains_zero_and_keeps_observations_out_of_candidates(tmp_path):
    historical = {'bsp_code': '1B', 'recommendation_status': 'invalidated',
                  'freshness': {'reasons': ['invalidation_boundary_broken_after_price_event',
                                           'price_event_too_old_in_closed_bars']}}
    observation = {'bsp_code': '1B', 'event_time': '2026-10-09 14:30:00',
                   'event_price': 9, 'confirmation_time': None, 'state': 'WATCH'}
    results = [{'ok': True, 'symbol': 'sh.600000', 'name': '样本股票',
                'market_data_time': '2026-10-09 15:00:00',
                'snapshot_evaluated_at': '2026-10-10T10:00:00+08:00',
                'l0_signal_bundle': {'events': [historical]},
                'l0_watch_bundle': {'events': [observation]}}]
    summary = scanner._l0_screening_summary(results)
    scan = {'recommendation_level': 'L0', 'include_bsp_codes': ['1B', '3B'],
            'candidates': [], 'results': results, 'l0_screening_summary': summary}
    files = write_daily_reports(scan=scan, output_dir=tmp_path, trade_date='2026-10-09')
    payload = json.loads(Path(files['json']).read_text(encoding='utf-8'))
    page = Path(files['html']).read_text(encoding='utf-8')
    assert payload['candidates'] == []
    first = payload['l0_screening_summary']['by_code']['1B']
    assert first['historical_morphology_count'] == 1 and first['eligible_count'] == 0
    assert first['exclusion_reason_counts']['price_event_too_old_in_closed_bars'] == 1
    assert first['internal_divergence_status_counts'] == {'INSUFFICIENT_EVIDENCE': 1}
    assert first['forming_observations'][0]['confirmation_time'] is None
    assert '结构确认：尚未完成' in page and '2026-10-10T10:00:00+08:00' in page
    assert '未保存逐前缀发现记录' in page and '楷体' in page and 'Times New Roman' in page
    assert '内部证据不足' in page and '固定末三笔' in page


def test_explicit_process_preserves_parent_progress_and_worker_retry_history():
    progress = []
    scan = scanner.run_daily_scan(stocks=[{'symbol': 'bj.920001'}, {'symbol': 'sh.510300'}],
        config={'max_workers': 2, 'executor': 'process', 'scan_max_attempts': 3,
                'min_success_ratio': 0, 'progress_callback': lambda event: progress.append(event)})
    assert scan['executor'] == 'process'
    assert scan['stock_count'] == 2 and scan['failure_count'] == 2
    assert all(row['failure_code'] == 'symbol_filtered' and row['scan_attempts'] == 1
               for row in scan['results'])
    assert len(progress) == 2 and all(event['event'] == 'scan_finished' for event in progress)


def test_session_violation_keeps_provider_evidence_without_accepting_1300():
    import pytest
    from chan_recursive_engine.a_share.kline_cache import validate_kline_rows, KlineValidationError
    evidence = {'endpoint': 'fixture:7709', 'raw_timestamp_fields': {'datetime': '2026-10-09 13:00'},
                'raw_timestamp_occurrences': 1, 'response_sha256': 'fixture'}
    row = {'time': '2026-10-09 13:00:00', 'open': 10, 'high': 10, 'low': 10,
           'close': 10, 'volume': 0, '_provider_time_evidence': evidence}
    with pytest.raises(KlineValidationError) as failure:
        validate_kline_rows([row])
    context = scanner.build_official_failure_diagnostics('sh.600004', failure.value)['failure_context']
    assert context['provider_time_evidence'] == evidence
    assert context['neighbor_rows'][0]['time'] == row['time']


def test_contract_failure_preserves_errors_beyond_display_limit(monkeypatch):
    import pytest
    monkeypatch.setattr(scanner, 'run_rust_l0', lambda *args: {'segments': [{'idx': 0, 'is_sure': True}]})
    monkeypatch.setattr(scanner, 'build_l0_to_l4_delivery', lambda *args, **kwargs: {})
    monkeypatch.setattr(scanner, 'prepare_official_same_level_bundle', lambda value: value)
    errors = ['coordinate error'] * 22 + ['actual hard suffix failure']
    monkeypatch.setattr(scanner, 'validate_l0_to_l4_sidepath_bundle', lambda value: {'passed': False, 'errors': errors})
    with pytest.raises(scanner.OfficialAnalysisError) as failure:
        scanner.analyze_official_snapshot(symbol='sh.600000', base_level='5M',
            klines=[{'time': '2026-10-09 15:00:00'}], rust_bin='fixture')
    context = scanner.build_official_failure_diagnostics('sh.600000', failure.value)['failure_context']
    assert context['contract_validation']['errors'] == errors
