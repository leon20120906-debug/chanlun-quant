"""Native Windows V66 offline harness, derived from the frozen GC7000 runner."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
import platform
import signal
from pathlib import Path
import sys
import threading
import time
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent))

from win_runtime import applied_profile, bind_cpu, peak_rss_kib, validate_profile


parser = argparse.ArgumentParser()
parser.add_argument('--source-root', type=Path, required=True)
parser.add_argument('--input', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--symbol', required=True)
parser.add_argument('--base-level', default='1M')
parser.add_argument('--expected-source-revision', required=True)
parser.add_argument('--input-sha256', required=True)
parser.add_argument('--source-manifest', type=Path, required=True)
parser.add_argument('--dataset-manifest', type=Path, required=True)
parser.add_argument('--baseline-run', type=Path)
parser.add_argument('--save-native', action='store_true', help='Save extra native classifier snapshots; default keeps only the complete outcome.')
parser.add_argument('--preflight-only', action='store_true')
parser.add_argument('--run-kind', choices=('full_acceptance', 'runner_smoke'), default='full_acceptance')
parser.add_argument('--runtime-profile', type=Path, required=True)
parser.add_argument('--runtime-profile-sha256', required=True)
parser.add_argument('--job-id', required=True)
args = parser.parse_args()
root = args.source_root.resolve()
out = args.output.resolve()
if out.exists() and any(out.iterdir()):
    raise SystemExit('Refusing to overwrite a non-empty run directory: ' + str(out))
out.mkdir(parents=True, exist_ok=True)
sys.dont_write_bytecode = True


def early_failure(exc_type, exc, tb):
    # Preflight errors occur before the engine's structured exception block.
    path = out / 'failure.json'
    if not path.exists():
        path.write_text(json.dumps({'status': 'preflight_failed', 'exception': repr(exc),
            'traceback': ''.join(traceback.format_exception(exc_type, exc, tb)),
            'symbol': args.symbol, 'source_root': str(root)}, ensure_ascii=False, indent=2), encoding='utf-8')
    sys.__excepthook__(exc_type, exc, tb)


sys.excepthook = early_failure
if sys.flags.hash_randomization or os.environ.get('PYTHONHASHSEED') != '0':
    raise ValueError('Use the Windows supervisor with PYTHONHASHSEED=0')
runtime_profile_binding = validate_profile(args.runtime_profile, args.runtime_profile_sha256, root,
                                           args.source_manifest.resolve(), args.dataset_manifest.resolve())
cpu_affinity = bind_cpu(runtime_profile_binding['cpu_index'])
os.environ.update(CHAN_L0_RULESET='ver9', CHAN_L0_ENDPOINT_POLICY='legacy_compatible',
                  CHAN_INCREMENTAL_SCOPE='off', CHAN_SIDE_PATH_CLASSIFIER='',
                  CHAN_EXPECTED_ALGORITHM_REVISION=args.expected_source_revision)
sys.path.insert(0, str(root / 'delivery/src'))

from chan_recursive_engine import production_api
from chan_recursive_engine.pipeline import l0_whole_priority as whole
from chan_recursive_engine.pipeline import same_level_recursive as recursive
from chan_recursive_engine.pipeline import staged_finalization as staged
from chan_recursive_engine.pipeline import postfilter_recursive as postfilter
from chan_recursive_engine.pipeline import v66_completeness as completeness
from chan_recursive_engine.pipeline import staged_upper_comparison as upper_comparison
from chan_recursive_engine.pipeline import final_walk_audit as audit_module
offline_tools = root / 'scripts' / 'offline_validation'
sys.path.insert(1, str(offline_tools))
from performance_observers import PerformanceObservers
from chan_recursive_engine.pipeline.same_level_delivery import sidepath_rule_revision
from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization


def digest(value):
    return 'sha256:' + hashlib.sha256(json.dumps(value, ensure_ascii=False,
        sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def write_json(name, value):
    path = out / name
    temp = path.with_suffix(path.suffix + '.next')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    temp.replace(path)


def write_gzip(name, value):
    path = out / name
    temp = path.with_suffix(path.suffix + '.next')
    with gzip.open(temp, 'wt', encoding='utf-8', compresslevel=2) as handle:
        json.dump(value, handle, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    temp.replace(path)


raw_bytes = args.input.read_bytes()
input_file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
if input_file_sha256 != args.input_sha256.removeprefix('sha256:'):
    raise ValueError('Input bytes differ from explicitly expected SHA-256')
document = json.loads(raw_bytes.decode('utf-8-sig'))
rows = document['segments']
if not isinstance(rows, list) or not rows:
    raise ValueError('Expected a non-empty complete segments list')
if [row['idx'] for row in rows] != list(range(1, len(rows) + 1)):
    raise ValueError('Canonical input indices must be 1..N; runner does not renumber')
if any(type(row.get('is_sure')) is not bool for row in rows):
    raise ValueError('Source confirmation must be an explicit boolean on every row')
input_segments_sha256 = digest(rows)
if 'sha256' in document and document['sha256'] != input_segments_sha256:
    raise ValueError('Document canonical source SHA-256 does not match')
confirmed_count = sum(row['is_sure'] for row in rows)
unconfirmed_indices = [row['idx'] for row in rows if not row['is_sure']]
first_sure = next((i for i, row in enumerate(rows) if row['is_sure']), len(rows))
last_sure = next((i for i in range(len(rows)-1, -1, -1) if rows[i]['is_sure']), -1)
confirmation_profile = {
    'confirmed': confirmed_count, 'unconfirmed': len(rows) - confirmed_count,
    'unconfirmed_indices': unconfirmed_indices,
    'leading_unconfirmed': first_sure,
    'trailing_unconfirmed': len(rows) - 1 - last_sure if last_sure >= 0 else len(rows),
    'interior_unconfirmed': sum(not row['is_sure'] for row in rows[first_sure:last_sure+1]),
}
source_revision = sidepath_rule_revision()
if source_revision != args.expected_source_revision:
    raise ValueError('Source revision differs from the explicitly requested revision')
if whole.RULE_VERSION != 'ver9_legal_whole_priority_v66_completeness_and_nine_member_upgrade':
    raise ValueError('Expected the frozen V66 rule version')
source_hashes = {
    p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
    for p in (root / 'delivery/src/chan_recursive_engine').rglob('*.py')
}
source_manifest_binding = None
if args.source_manifest:
    frozen_bytes = args.source_manifest.read_bytes()
    frozen = json.loads(frozen_bytes)
    expected = frozen.get('source_files') or frozen.get('source_hashes')
    if not expected or source_hashes != expected or frozen.get('source_revision') != source_revision:
        raise ValueError('Production files differ from the supplied frozen source manifest')
    source_manifest_binding = {'path': str(args.source_manifest.resolve()),
        'sha256': hashlib.sha256(frozen_bytes).hexdigest(), 'file_count': len(expected)}
dataset_binding = None
if args.dataset_manifest:
    dataset_bytes = args.dataset_manifest.read_bytes()
    dataset = json.loads(dataset_bytes)
    matches = [v for v in dataset['symbols'] if v['symbol'] == args.symbol and v['base_level'] == args.base_level]
    if len(matches) != 1:
        raise ValueError('Dataset must name the requested symbol and base level exactly once')
    metadata = matches[0]
    member = metadata['files']['recursive_sources']['path']
    file_binding = dataset['files'][member]
    if file_binding['sha256'].removeprefix('sha256:') != input_file_sha256 or file_binding['bytes'] != len(raw_bytes):
        raise ValueError('Input bytes differ from the dataset member binding')
    if metadata['files']['recursive_sources']['segments_canonical_sha256'] != input_segments_sha256:
        raise ValueError('Canonical input differs from the dataset member binding')
    if metadata['sources']['count'] != len(rows) or metadata['sources']['confirmed'] != confirmed_count:
        raise ValueError('Input counts differ from dataset metadata')
    dataset_binding = {'path': str(args.dataset_manifest.resolve()),
        'sha256': hashlib.sha256(dataset_bytes).hexdigest(), 'member': member,
        'export_created_at_asia_shanghai': dataset.get('created_at_asia_shanghai'),
        'source_time_start': metadata['sources']['start'], 'source_time_end': metadata['sources']['end'],
        'saved_snapshot_ready': metadata.get('saved_snapshot_ready'),
        'current_live_frontier_verified': metadata.get('current_live_frontier_verified'),
        'export_code_identity': dataset.get('code_identity')}
baseline_binding = None
if args.baseline_run:
    baseline_manifest_path = args.baseline_run.resolve() / 'run_manifest.json'
    baseline_manifest_bytes = baseline_manifest_path.read_bytes()
    baseline_manifest = json.loads(baseline_manifest_bytes)
    if baseline_manifest['input_file_sha256'] != input_file_sha256:
        raise ValueError('Baseline input file differs')
    if baseline_manifest['input_segments_sha256'] != input_segments_sha256:
        raise ValueError('Baseline canonical input differs')
    if baseline_manifest['symbol'] != args.symbol or baseline_manifest['base_level'] != args.base_level:
        raise ValueError('Baseline market identity differs')
    baseline_binding = {'path': str(args.baseline_run.resolve()),
        'manifest_sha256': hashlib.sha256(baseline_manifest_bytes).hexdigest(),
        'source_revision': baseline_manifest['source_revision']}
if source_revision != runtime_profile_binding['source_revision']:
    raise ValueError('The authority revision differs from the bound Windows profile')

write_json('run_manifest.json', {
    'schema_version': 'v66_multi_symbol_full_runner_windows_v1',
    'runtime_phase': runtime_profile_binding['profile_id'], 'job_id': args.job_id,
    'runtime_profile_binding': runtime_profile_binding,
    'pid': os.getpid(), 'started_utc': datetime.now(timezone.utc).isoformat(),
    'python': sys.version, 'platform': platform.platform(),
    'python_executable': str(Path(sys.executable).resolve()),
    'cpu_affinity': cpu_affinity,
    'source_root': str(root), 'input_file': str(args.input.resolve()),
    'input_file_sha256': input_file_sha256, 'input_segments_sha256': input_segments_sha256,
    'input_count': len(rows), 'confirmed_count': confirmed_count, 'confirmation_profile': confirmation_profile,
    'rule_version': whole.RULE_VERSION, 'source_revision': source_revision,
    'source_hashes': source_hashes, 'source_manifest_binding': source_manifest_binding,
    'dataset_binding': dataset_binding,
    'entry': 'production_api.build_authoritative_sidepath_outcome',
    'symbol': args.symbol, 'base_level': args.base_level, 'force_full': True,
    'previous_state': None, 'cold_isolated_run': True, 'scope': 'off',
    'run_kind': args.run_kind,
    'observer_only': False, 'passive_observers': True, 'no_search_budget_changes': True,
    'native_snapshot_writes_inside_build': args.save_native,
    'baseline_binding': baseline_binding,
    'runner_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    'observer_sha256': hashlib.sha256((offline_tools / 'performance_observers.py').read_bytes()).hexdigest(),
    'environment': {k: os.environ.get(k) for k in ('CHAN_L0_RULESET', 'CHAN_L0_ENDPOINT_POLICY',
        'CHAN_INCREMENTAL_SCOPE', 'CHAN_SIDE_PATH_CLASSIFIER', 'CHAN_EXPECTED_ALGORITHM_REVISION', 'PYTHONHASHSEED')},
    'timing_scope': 'Fresh-process full recursive source-to-L4 public build with passive observers; excludes setup/input verification and post-build persistence/contract. Raw K-line-to-L0 generation is not run.',
})
if args.preflight_only:
    write_json('preflight.json', {'passed': True, 'symbol': args.symbol, 'input_count': len(rows),
        'source_revision': source_revision, 'input_file_sha256': input_file_sha256,
        'input_segments_sha256': input_segments_sha256, 'source_file_count': len(source_hashes),
        'engine_executed': False})
    print(json.dumps({'kind': 'preflight_passed', 'symbol': args.symbol, 'count': len(rows)}, ensure_ascii=False))
    raise SystemExit(0)

with applied_profile(runtime_profile_binding, out) as runtime_session:
    started = time.perf_counter()
    cpu_started = time.process_time()
    finished = threading.Event()
    event_lock = threading.Lock()
    rescues = []
    active_rescues = []
    gate_counts = Counter()
    native_entries = {}


    def emit(event):
        item = {'run_seconds': round(time.perf_counter() - started, 6), **event}
        line = json.dumps(item, ensure_ascii=False, allow_nan=False)
        with event_lock:
            with (out / 'events.jsonl').open('a', encoding='utf-8') as handle:
                handle.write(line + '\n')
            print(line, flush=True)


    def emit_performance(event):
        item = {'run_seconds': round(time.perf_counter() - started, 6), **event}
        with (out / 'performance_events.jsonl').open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(item, ensure_ascii=False, allow_nan=False) + '\n')


    performance = PerformanceObservers(
        upper_module=upper_comparison, audit_module=audit_module,
        staged_module=staged, emit=emit_performance, save=write_json)
    performance.install()
    write_json('observer_specification.json', {
        'baseline_runner': 'de40_v66_perf8_20261120/run_full_acceptance.py',
        'baseline_runner_sha256': 'cbe8374d9b608bee8fdde692ded342fa1ee7f7b6d29c7ed535d2d5260b4b6f2d',
        'native_snapshot_writes_inside_build': args.save_native,
        'new_helpers': performance.installed,
        'changes_to_engine_inputs_returns_or_gates': False,
        'audit_builder_or_receipt_key_wrappers': False,
        'new_events_file': 'performance_events.jsonl',
        'time_comparison': 'Use common events.jsonl run_seconds boundaries; helper timings are nested diagnostic intervals and are not added to the run wall clock.',
    })


    original_staged = staged.run_staged_finalization
    def observed_staged(*a, **kw):
        previous_emit = kw.get('emit')
        def chained(event):
            emit({'kind': 'staged', **event})
            performance.observe_staged(event)
            if previous_emit is not None:
                previous_emit(event)
        kw['emit'] = chained
        return original_staged(*a, **kw)
    staged.run_staged_finalization = observed_staged

    original_level = recursive._classify_recursive_level
    def observed_level(*a, **kw):
        level = str(kw.get('level_name') or '')
        count = len(a[0]) if a else 0
        tick = time.perf_counter()
        phase = staged.active_staged_phase()
        emit({'kind': 'classifier_start', 'level': level, 'source_count': count, 'phase': phase})
        result = original_level(*a, **kw)
        elapsed = time.perf_counter() - tick
        if (phase or {}).get('mode') == 'full':
            native_entries[level] = {'source_count': count, 'seconds': elapsed}
            if args.save_native:
                write_gzip('native_'+level+'.json.gz', result)
        audit = ((result.get('payload') or {}).get('fallback_repair') or {}).get('after_audit') or {}
        emit({'kind': 'classifier_end', 'level': level, 'seconds': elapsed,
              'formal_next_count': len(result.get('formal_next_segments') or []),
              'audit_fail_count': audit.get('fail_count'), 'phase': phase})
        return result
    recursive._classify_recursive_level = observed_level
    postfilter._native_classify_recursive_level = observed_level

    original_graph = whole._v27_completed_candidate_graph
    def observed_graph(domain, qualified, **kw):
        tick = time.perf_counter()
        emit({'kind': 'completion_graph_start', 'source_count': len(domain),
              'source_range': [domain[0]['idx'], domain[-1]['idx']] if domain else [],
              'qualified_count': sum(map(len, qualified.values())),
              'terminal_callback': kw.get('terminal_pending_allowed') is not None})
        result = original_graph(domain, qualified, **kw)
        emit({'kind': 'completion_graph_end', 'source_count': len(domain),
              'seconds': time.perf_counter() - tick,
              'completed_count': sum(map(len, result[0].values())), 'certificate_count': len(result[1])})
        return result
    whole._v27_completed_candidate_graph = observed_graph

    original_rescue = completeness.apply_dead_end_unabsorbable_successor_rescue
    def observed_rescue(domain, qualified, completed, confirmations, **kw):
        item = {'number': len(rescues) + 1, 'source_count': len(domain),
                'source_range': [domain[0]['idx'], domain[-1]['idx']] if domain else [],
                'terminal_callback': kw.get('terminal_pending_allowed') is not None,
                'origin_checks': 0, 'origin_rejects': 0, 'heavy_tail_calls': 0,
                'rejected_ranges': [], 'finished': False}
        rescues.append(item)
        active_rescues.append(item)
        tick = time.perf_counter()
        emit({'kind': 'rescue_start', **{k:v for k,v in item.items() if k!='rejected_ranges'}})
        try:
            return original_rescue(domain, qualified, completed, confirmations, **kw)
        finally:
            item['seconds'] = time.perf_counter() - tick
            item['unique_rejected_starts'] = len({r[0] for r in item['rejected_ranges']})
            item['finished'] = True
            active_rescues.pop()
            write_json('origin_gate_metrics.json', {'counts': dict(gate_counts), 'rescues': rescues})
            emit({'kind': 'rescue_end', **{k:v for k,v in item.items() if k!='rejected_ranges'}})
    completeness.apply_dead_end_unabsorbable_successor_rescue = observed_rescue

    original_origin = completeness._continuation_breaks_origin
    def observed_origin(domain_span, physical_span):
        answer = original_origin(domain_span, physical_span)
        caller = sys._getframe(1)
        if caller.f_code.co_name == 'can_form_tail':
            gate_counts['tail_origin_checks'] += 1
            gate_counts['tail_origin_rejects'] += int(answer)
            if active_rescues:
                item = active_rescues[-1]
                item['origin_checks'] += 1
                item['origin_rejects'] += int(answer)
                if answer:
                    item['rejected_ranges'].append([domain_span[0]['idx'], domain_span[-1]['idx']])
        return answer
    completeness._continuation_breaks_origin = observed_origin

    original_reasons = completeness._unsplit_continuation_blocked_reasons
    def observed_reasons(*a, **kw):
        caller_name = sys._getframe(1).f_code.co_name
        if caller_name != 'can_form_tail':
            is_witness = caller_name == 'unabsorbable_continuation_successor_completion_witness'
            if is_witness:
                gate_counts['witness_boolean_checks' if kw.get('stop_after_first_block') else 'witness_detail_calls'] += 1
            long_detail = is_witness and not kw.get('stop_after_first_block') and len(a[0]) >= 200
            tick = time.perf_counter()
            if long_detail:
                emit({'kind': 'long_detail_start', 'source_range': [a[0][0]['idx'], a[0][-1]['idx']], 'source_count':len(a[0])})
            result = original_reasons(*a, **kw)
            if long_detail:
                emit({'kind': 'long_detail_end', 'source_range': [a[0][0]['idx'], a[0][-1]['idx']], 'seconds':time.perf_counter()-tick, 'reasons':result})
            return result
        gate_counts['heavy_tail_calls'] += 1
        if active_rescues:
            active_rescues[-1]['heavy_tail_calls'] += 1
        called = set()
        ddgg = kw['stable_ddgg_fn']
        bsp = kw['forming_bsp_fn']
        def observed_ddgg(*aa, **kk):
            called.add('ddgg')
            gate_counts['tail_ddgg_calls'] += 1
            return ddgg(*aa, **kk)
        def observed_bsp(*aa, **kk):
            called.add('bsp')
            gate_counts['tail_bsp_calls'] += 1
            return bsp(*aa, **kk)
        kw['stable_ddgg_fn'] = observed_ddgg
        kw['forming_bsp_fn'] = observed_bsp
        result = original_reasons(*a, **kw)
        if result and 'ddgg' not in called:
            gate_counts['tail_role_rejects'] += 1
        elif result and 'bsp' not in called:
            gate_counts['tail_ddgg_rejects'] += 1
        elif result:
            gate_counts['tail_bsp_rejects'] += 1
        else:
            gate_counts['tail_all_gates_passed'] += 1
        return result
    completeness._unsplit_continuation_blocked_reasons = observed_reasons


    def monitor():
        while not finished.wait(30):
            if (out / 'STOP_REQUESTED').exists():
                import _thread
                _thread.interrupt_main()
                return
            frame = sys._current_frames().get(threading.main_thread().ident)
            stack = []
            while frame is not None:
                item = {'file': Path(frame.f_code.co_filename).name,
                        'function': frame.f_code.co_name, 'line': frame.f_lineno}
                span = frame.f_locals.get('domain_span')
                if isinstance(span, (list,tuple)) and span and isinstance(span[0],dict):
                    item['source_range'] = [span[0].get('idx'),span[-1].get('idx')]
                    item['source_count'] = len(span)
                stack.append(item)
                frame = frame.f_back
            snapshot = {'elapsed_seconds': time.perf_counter() - started,
                        'cpu_seconds': time.process_time() - cpu_started,
                        'peak_rss_kib': peak_rss_kib(),
                        'counts': dict(gate_counts), 'current_stack': stack[:16],
                        'active_rescue': {k:v for k,v in active_rescues[-1].items() if k!='rejected_ranges'} if active_rescues else None,
                        'native_levels_returned': list(native_entries)}
            write_json('progress.json', snapshot)
            emit({'kind': 'heartbeat', 'elapsed_seconds': snapshot['elapsed_seconds'],
                  'cpu_seconds': snapshot['cpu_seconds'], 'peak_rss_kib': snapshot['peak_rss_kib'],
                  'origin_rejects': gate_counts['tail_origin_rejects'],
                  'native_levels_returned': list(native_entries),
                  'current_function': stack[0] if stack else None})


    def cancelled(signum, frame):
        raise InterruptedError('Run cancelled by signal ' + str(signum))


    signal.signal(signal.SIGTERM, cancelled)
    threading.Thread(target=monitor, daemon=True).start()
    try:
        emit({'kind': 'run_start', 'input_count': len(rows), 'source_revision': source_revision})
        with use_cold_full_initialization(enabled=True):
            outcome = production_api.build_authoritative_sidepath_outcome(
                rows, symbol=args.symbol, base_level=args.base_level, previous_state=None, force_full=True)
        build_seconds = time.perf_counter() - started
        build_cpu_seconds = time.process_time() - cpu_started
        build_peak_rss_kib = peak_rss_kib()
        runtime_session.checkpoint('core_return')
        emit({'kind': 'public_build_returned', 'build_seconds': build_seconds})
        persistence_started = time.perf_counter()
        write_gzip('outcome.json.gz', outcome)
        outcome_write_seconds = time.perf_counter() - persistence_started
        tick = time.perf_counter()
        contract = production_api.validate_l0_to_l4_sidepath_bundle(outcome['bundle'])
        contract_seconds = time.perf_counter() - tick
        write_json('contract_validation.json', contract)
        assert digest(rows) == input_segments_sha256, 'original source content changed'
        assert sidepath_rule_revision() == source_revision, 'production source revision changed during run'
        final_source_hashes = {
            p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (root / 'delivery/src/chan_recursive_engine').rglob('*.py')
        }
        assert final_source_hashes == source_hashes, 'production source bytes changed during run'
        assert args.input.read_bytes() == raw_bytes, 'original input file bytes changed during run'
        write_json('source_integrity.json', {'all_production_files_unchanged': True,
            'production_file_count':len(source_hashes), 'input_file_unchanged':True,
            'source_revision':source_revision})
        report = outcome['report']
        manifest = outcome['bundle'].get('manifest') or {}
        levels = []
        for entry in report.get('levels') or []:
            payload = entry.get('payload') or {}
            audit = (payload.get('fallback_repair') or {}).get('after_audit') or {}
            units = payload.get('final_units') or []
            supplied = [r['idx'] for r in payload.get('segments') or []]
            consumed = [idx for unit in units for idx in unit.get('segment_indices') or []]
            levels.append({'level': entry.get('level'), 'input_count': len(supplied),
                           'unit_counts': dict(Counter(u.get('unit_type') for u in units)),
                           'formal_next_count': len(entry.get('formal_next_segments') or []),
                           'source_exact_once': supplied == consumed and len(consumed) == len(set(consumed)),
                           'audit_pass_count': audit.get('pass_count'), 'audit_fail_count': audit.get('fail_count'),
                           'validation': entry.get('validation'), 'timings_ms': entry.get('timings_ms'),
                           'tail': [{k:u.get(k) for k in ('unit_type','start_seg_idx','end_seg_idx','direction','completion_state','start_price','end_price')} for u in units[-3:]]})
        summary = {'status': 'completed', 'input_count': len(rows), 'input_sha256': input_segments_sha256,
                   'symbol': args.symbol, 'base_level': args.base_level, 'run_kind': args.run_kind,
                   'confirmation_profile': confirmation_profile,
                   'source_revision': source_revision, 'build_seconds': build_seconds,
                   'build_cpu_seconds': build_cpu_seconds, 'build_peak_rss_kib': build_peak_rss_kib,
                   'outcome_write_seconds': outcome_write_seconds, 'contract_seconds': contract_seconds, 'total_seconds': time.perf_counter()-started,
                   'report_status': report.get('status'), 'report_blocked': report.get('blocked'),
                   'highest_materialized_level': report.get('highest_materialized_level'),
                   'update_mode': outcome.get('update_mode'),
                   'contract_passed': contract.get('passed'), 'contract_errors': contract.get('errors'),
                   'contract_warnings': contract.get('warnings'), 'quality_gate': manifest.get('quality_gate'),
                   'formal_level_counts': {k:len(v.get('segments') or []) for k,v in outcome['bundle'].get('levels',{}).items()},
                   'levels': levels, 'gate_counts': dict(gate_counts),
                   'total_cpu_seconds': time.process_time()-cpu_started,
                   'peak_rss_kib': peak_rss_kib(),
                   'production_inputs_unchanged': True, 'production_source_unchanged': True}
        summary['passed'] = bool(contract.get('passed') and all(r['source_exact_once'] and r['audit_fail_count']==0 for r in levels) and not report.get('blocked'))
        write_json('summary.json', summary)
        emit({'kind': 'run_end', 'passed': summary['passed'], 'build_seconds': build_seconds,
              'highest_materialized_level': summary['highest_materialized_level'],
              'formal_level_counts': summary['formal_level_counts']})
        if not summary['passed']:
            raise RuntimeError('complete acceptance did not pass; inspect saved summary and contract')
    except BaseException as exc:
        failure = {'status': 'failed', 'exception': repr(exc), 'elapsed_seconds': time.perf_counter()-started,
                   'cpu_seconds': time.process_time()-cpu_started,
                   'peak_rss_kib': peak_rss_kib(),
                   'symbol': args.symbol, 'run_kind': args.run_kind,
                   'traceback': traceback.format_exc(), 'gate_counts': dict(gate_counts),
                   'native_levels_returned': list(native_entries), 'source_revision': source_revision}
        write_json('failure.json', failure)
        trace = exc.__traceback__
        while trace is not None:
            frame = trace.tb_frame
            if frame.f_code.co_name == '_classify_postfilter_suffix':
                captured = {key:frame.f_locals.get(key) for key in
                            ('number','current','expected','level_inputs')}
                write_gzip('suffix_failure_context.json.gz', captured)
                break
            trace = trace.tb_next
        write_json('native_levels_returned.json', native_entries)
        emit({'kind': 'run_failed', 'exception': repr(exc), 'elapsed_seconds': failure['elapsed_seconds']})
        raise
    finally:
        finished.set()
        # Failure/cancellation is evidence too: check the frozen bytes in every run.
        try:
            final_source_hashes = {
                p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (root / 'delivery/src/chan_recursive_engine').rglob('*.py')
            }
            write_json('source_integrity.json', {
                'all_production_files_unchanged': final_source_hashes == source_hashes,
                'production_file_count': len(final_source_hashes),
                'input_file_unchanged': args.input.read_bytes() == raw_bytes,
                'input_rows_unchanged': digest(rows) == input_segments_sha256,
                'source_revision': source_revision,
                'verification_stage': 'finally_after_success_failure_or_cancellation',
            })
        except BaseException as integrity_error:
            write_json('source_integrity.json', {
                'status': 'integrity_verification_failed', 'exception': repr(integrity_error),
                'source_revision': source_revision,
            })
        write_json('resource_usage.json', {'wall_seconds': time.perf_counter()-started,
            'cpu_seconds': time.process_time()-cpu_started,
            'peak_rss_kib': peak_rss_kib()})
        write_json('performance_observers.json', performance.snapshot())
        write_json('origin_gate_metrics.json', {'counts': dict(gate_counts), 'rescues': rescues})
