"""Compare two completed but contract-failed runs for diagnosis only.

This deliberately separate entry never emits acceptance_passed=true.  Original
failure artifacts are retained.  It reuses the same reviewed narrow exclusions
and exact ordered-tree comparison as the passing-run comparator.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import compare_full_outputs as exact


RECEIPTS = (*exact.RECEIPT_FILES, 'failure.json')


def completed_receipts(path, *, allow_passed=False):
    run = path.parent
    receipt_names = list(exact.RECEIPT_FILES)
    if (run / 'failure.json').exists():
        receipt_names.append('failure.json')
    docs = {name: exact.read_json(run / name) for name in receipt_names if name != 'events.jsonl'}
    manifest, summary = docs['run_manifest.json'], docs['summary.json']
    contract, integrity = docs['contract_validation.json'], docs['source_integrity.json']
    failure = docs.get('failure.json')
    if not (summary.get('status') == 'completed' and type(summary.get('passed')) is bool
            and summary.get('report_status') == 'complete' and summary.get('report_blocked') is False):
        raise ValueError('Diagnostic input must be a complete, unblocked full run')
    if summary['passed'] is True:
        if not allow_passed:
            raise ValueError('This failure-only entry does not accept passing runs; use the completed-run diagnostic entry')
        if not (failure is None and contract.get('passed') is True
                and contract.get('error_count') == 0 and contract.get('errors') == []):
            raise ValueError('Passing run has contradictory contract or failure receipts')
    else:
        if not (contract.get('passed') is False and contract.get('error_count', 0) > 0
                and bool(contract.get('errors')) and isinstance(failure, dict)):
            raise ValueError('Failed diagnostic input must retain its original final contract failure')
        if failure.get('exception') != "RuntimeError('complete acceptance did not pass; inspect saved summary and contract')":
            raise ValueError('A failure before full acceptance completion cannot enter this diagnostic')
    if not (integrity.get('all_production_files_unchanged') is True
            and integrity.get('input_file_unchanged') is True
            and integrity.get('input_rows_unchanged') is True):
        raise ValueError('Input or production-source integrity failed')
    if not (manifest.get('force_full') is True and manifest.get('previous_state') is None
            and manifest.get('cold_isolated_run') is True and manifest.get('scope') == 'off'
            and manifest.get('no_search_budget_changes') is True):
        raise ValueError('Diagnostic requires recorded isolated full-source recomputation')
    ended = False
    with (run / 'events.jsonl').open() as stream:
        for line in stream:
            event = json.loads(line)
            ended = ended or event.get('kind') == 'run_end' and event.get('passed') is summary['passed']
    if not ended:
        raise ValueError('Matching complete run_end event is missing')
    return docs, {name: exact.file_sha(run / name) for name in receipt_names}


def failed_receipts(path):
    return completed_receipts(path, allow_passed=False)


def bind(path, market_path, frozen_path, *, allow_passed=False):
    docs, receipt_hashes = completed_receipts(path, allow_passed=allow_passed)
    manifest = docs['run_manifest.json']
    rows = exact.read_json(market_path)['segments']
    frozen = exact.read_json(frozen_path)
    hashes = frozen.get('source_hashes', frozen.get('source_files'))
    if (manifest.get('input_file_sha256') != exact.file_sha(market_path)
            or manifest.get('input_segments_sha256') != exact.sha(rows)
            or manifest.get('input_count') != len(rows)
            or manifest.get('confirmed_count') != sum(row.get('is_sure') is True for row in rows)):
        raise ValueError('Run is not bound to supplied complete actual market input')
    if (not isinstance(hashes, dict) or not hashes
            or manifest.get('source_revision') != frozen.get('source_revision')
            or manifest.get('source_hashes') != hashes):
        raise ValueError('Run is not bound to supplied separately frozen source files')
    return {'input_and_source_bindings_verified': True, 'passed': True,
            'binding_scope': 'Actual complete input and separately frozen source identity only; does not grant run acceptance',
            'market_input_path': str(market_path.resolve()), 'market_input_sha256': exact.file_sha(market_path),
            'market_segments_sha256': exact.sha(rows), 'market_count': len(rows),
            'source_manifest_path': str(frozen_path.resolve()), 'source_manifest_sha256': exact.file_sha(frozen_path),
            'source_revision': frozen['source_revision'], 'source_file_count': len(hashes),
            'original_summary_passed': docs['summary.json']['passed'],
            'original_contract_passed': docs['contract_validation.json']['passed'],
            'original_contract_errors': docs['contract_validation.json']['errors'],
            'original_failure': docs.get('failure.json'), 'receipt_sha256': receipt_hashes}


def index_failed(path, store_path, policy_path, *, allow_passed=False):
    tick = time.perf_counter()
    if store_path.exists():
        raise ValueError('Refusing to overwrite an index')
    docs, receipt_hashes = completed_receipts(path, allow_passed=allow_passed)
    manifest, contract = docs['run_manifest.json'], docs['contract_validation.json']
    obj = exact.read_json(path)
    raw_checks = exact.diagnostic_readonly_invariants(obj)
    if contract.get('bundle_revision') != exact.sha(obj['bundle']):
        raise ValueError('Original contract does not bind exact complete saved bundle')
    fingerprints = {'outcome_algorithm_revision': obj.get('algorithm_revision'),
                    'next_state_algorithm_revision': obj['next_state'].get('algorithm_revision'),
                    'bundle_algorithm_revision': obj['bundle']['manifest'].get('algorithm_revision')}
    if set(fingerprints.values()) != {manifest['source_revision']}:
        raise ValueError('Outcome and source manifest fingerprints disagree')
    norm = exact.Normalizer(exact.read_json(policy_path))
    normalized = norm.normalize(obj)
    summary = exact.scalar_summary(normalized)
    building = store_path.with_name(store_path.name + '.building')
    if building.exists():
        raise ValueError('Incomplete index exists; use a fresh directory')
    tree = exact.TreeStore(building)
    root_hash = tree.put(normalized, force=True)
    metadata = {
        'schema_version': 'completed_run_diagnostic_merkle_v1' if allow_passed else 'failed_run_diagnostic_merkle_v1',
        'acceptance_passed': False,
        'input_file': str(path.resolve()), 'input_file_sha256': exact.file_sha(path),
        'run_manifest_sha256': receipt_hashes['run_manifest.json'], 'acceptance_receipt_sha256': receipt_hashes,
        'source_revision': manifest['source_revision'], 'policy_sha256': exact.file_sha(policy_path),
        'market_input_sha256': manifest['input_file_sha256'], 'market_segments_sha256': manifest['input_segments_sha256'],
        'root_merkle_sha256': root_hash, 'node_count': tree.count,
        'original_source_fingerprints': fingerprints, 'raw_diagnostic_readonly_invariants': raw_checks,
        'business_summary': summary, 'matched_exclusions': norm.report(),
        'saved_acceptance': {'summary_passed': docs['summary.json']['passed'], 'contract_passed': contract['passed'],
            'original_contract': contract, 'original_failure': docs.get('failure.json'),
            'source_integrity': docs['source_integrity.json'],
            'summary_total_seconds': docs['summary.json'].get('total_seconds'),
            'summary_build_seconds': docs['summary.json'].get('build_seconds')},
        'seconds': time.perf_counter() - tick,
    }
    tree.metadata('index', metadata); tree.db.commit(); tree.db.close(); building.replace(store_path)
    store_path.with_suffix('.summary.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2))
    print(json.dumps({'diagnostic_indexed': str(path), 'acceptance_passed': False,
                      'seconds': metadata['seconds'], 'root_merkle_sha256': root_hash}, ensure_ascii=False), flush=True)


def main(*, allow_passed=False):
    p = argparse.ArgumentParser(description=(
        'Compare completed full classifications for diagnosis, retaining each original run status; never grants acceptance.'
        if allow_passed else __doc__
    ))
    p.add_argument('--before', type=Path); p.add_argument('--after', type=Path)
    p.add_argument('--market-input', type=Path)
    p.add_argument('--before-source-manifest', type=Path); p.add_argument('--after-source-manifest', type=Path)
    p.add_argument('--directory', type=Path, required=True)
    p.add_argument('--policy', type=Path, default=Path(__file__).with_name('comparison_policy.json'))
    p.add_argument('--cpu', type=int)
    p.add_argument('--max-diffs', type=int, default=200)
    p.add_argument('--reuse-only', action='store_true',
                   help='Require both already-validated indices; never decode an outcome')
    p.add_argument('--worker-input', type=Path, help=argparse.SUPPRESS)
    p.add_argument('--worker-store', type=Path, help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.cpu is not None:
        os.sched_setaffinity(0, {a.cpu})
    if a.worker_input:
        index_failed(a.worker_input, a.worker_store, a.policy, allow_passed=allow_passed)
        return 0
    for name in ('before', 'after', 'market_input', 'before_source_manifest', 'after_source_manifest'):
        if getattr(a, name) is None:
            p.error('--' + name.replace('_', '-') + ' is required')
    a.directory.mkdir(parents=True, exist_ok=True)
    bindings = {}
    for side in ('before', 'after'):
        path = getattr(a, side)
        bindings[side] = bind(path, a.market_input, getattr(a, side + '_source_manifest'), allow_passed=allow_passed)
        store = a.directory / (side + '.sqlite')
        if store.exists():
            meta = exact.read_json(store.with_suffix('.summary.json'))
            if (meta['input_file_sha256'] != exact.file_sha(path)
                    or meta['policy_sha256'] != exact.file_sha(a.policy)
                    or meta.get('acceptance_receipt_sha256') != bindings[side]['receipt_sha256']):
                raise ValueError('Diagnostic cache no longer matches evidence; use a fresh directory')
        else:
            if a.reuse_only:
                raise ValueError('--reuse-only forbids decoding a missing diagnostic index')
            subprocess.run([sys.executable, str(Path(sys.argv[0]).resolve()), '--directory', str(a.directory),
                '--policy', str(a.policy.resolve()), '--worker-input', str(path.resolve()),
                '--worker-store', str(store.resolve())], check=True)
    output = a.directory / 'diagnostic_equivalence.json'
    temporary = a.directory / 'diagnostic_equivalence.next.json'
    # No acceptance bindings are passed: the shared comparator cannot emit a
    # passing acceptance result even if its normalized trees are identical.
    exact.compare_trees(a.directory / 'before.sqlite', a.directory / 'after.sqlite', temporary, a.max_diffs)
    result = exact.read_json(temporary)
    equal = (result['different_field_count'] == 0 and result['complete_business_summary_equal']
             and result['raw_diagnostic_readonly_invariants_passed'])
    result.update(schema_version='completed_run_diagnostic_equivalence_v1' if allow_passed else 'failed_run_diagnostic_equivalence_v2',
        passed=False, acceptance_passed=False,
        diagnostic_completed=True, normalized_business_equal=equal,
        scope='Diagnostic only: complete saved outcomes with each original acceptance/contract status retained. Same exact narrow exclusion policy; this comparison grants no acceptance.',
        independent_input_and_frozen_source_bindings=bindings,
        independent_input_and_frozen_source_bindings_passed=all(row['input_and_source_bindings_verified'] for row in bindings.values()),
        original_run_statuses={side: {key: row[key] for key in ('original_summary_passed', 'original_contract_passed', 'original_contract_errors')}
                               for side, row in bindings.items()})
    if not allow_passed:
        result['failed_run_input_and_frozen_source_bindings'] = bindings
    previous = None
    if output.exists():
        version = 1
        while output.with_name(f'diagnostic_equivalence.v{version}.json').exists():
            version += 1
        archive = output.with_name(f'diagnostic_equivalence.v{version}.json')
        original = output.read_bytes()
        archive.write_bytes(original)
        previous = {'path': str(archive.resolve()), 'sha256': exact.file_sha(archive)}
    result['previous_receipt_preserved'] = previous
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    temporary.replace(output)
    print(json.dumps({'diagnostic_completed': True, 'acceptance_passed': False,
                      'independent_input_and_frozen_source_bindings_passed': result['independent_input_and_frozen_source_bindings_passed'],
                      'normalized_business_equal': equal, 'different_field_count': result['different_field_count']}, ensure_ascii=False), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
