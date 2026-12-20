"""Strict saved-outcome comparison with explicit exclusions and bounded memory.

The two gzip inputs are decoded in separate sequential worker processes. Each
worker creates a content-addressed SQLite tree; comparison loads only differing
small chunks and reports exact JSON pointers. No engine module is imported.
"""
from __future__ import annotations

import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import zlib


MAX_CHUNK_BYTES = 2 * 1024 * 1024
ARRAY_BLOCK_SIZE = 64
EXCLUDED = object()
RECEIPT_FILES = ('run_manifest.json', 'summary.json', 'contract_validation.json',
                 'source_integrity.json', 'events.jsonl')


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('utf-8')


def sha(value):
    return 'sha256:' + hashlib.sha256(canonical(value)).hexdigest()


def file_sha(path):
    with Path(path).open('rb') as h:
        return hashlib.file_digest(h, 'sha256').hexdigest()


def read_json(path):
    path = Path(path)
    opener = gzip.open if path.suffix == '.gz' else open
    with opener(path, 'rt', encoding='utf-8-sig') as h:
        return json.load(h)


def pointer(parts):
    return ''.join('/' + str(p).replace('~', '~0').replace('/', '~1') for p in parts)


def parse_pointer(path):
    return tuple(p.replace('~1', '/').replace('~0', '~') for p in path.split('/')[1:])


class Normalizer:
    def __init__(self, policy):
        self.rules = policy['exclusions']
        self.trie = {}
        for i, row in enumerate(self.rules):
            node = self.trie
            for token in parse_pointer(row['path']):
                node = node.setdefault(token, {})
            if '$rule' in node:
                raise ValueError('Duplicate exclusion rule: ' + row['path'])
            node['$rule'] = i
        self.counts = Counter()
        self.examples = {}

    def normalize(self, value):
        return self._walk(value, (), (self.trie,))

    def _walk(self, value, path, states):
        for node in states:
            if '$rule' in node:
                i = node['$rule']
                rule = self.rules[i]
                kind = rule['kind']
                if kind == 'fingerprint':
                    valid = isinstance(value, str) and value.startswith('sha256:') and len(value) == 71
                elif kind == 'boolean_counter':
                    valid = type(value) is bool
                elif kind == 'number':
                    valid = type(value) in (int, float) and value >= 0
                elif kind == 'number_map':
                    valid = isinstance(value, dict) and all(type(v) in (int, float) and v >= 0 for v in value.values())
                    allowed = rule.get('allowed_keys')
                    if allowed is not None:
                        valid = valid and set(value) <= set(allowed)
                else:
                    raise ValueError('Unknown exclusion kind: ' + kind)
                if not valid:
                    raise ValueError('Excluded field has unexpected type/value: ' + pointer(path))
                self.counts[i] += 1
                self.examples.setdefault(i, []).append({'path': pointer(path), 'value': value})
                if len(self.examples[i]) > 3:
                    self.examples[i].pop()
                return EXCLUDED
        if not states:
            return value
        if isinstance(value, dict):
            for key in list(value):
                following = tuple(child for node in states for child in
                                  (node.get(key), node.get('*')) if child is not None)
                if not following:
                    continue
                replacement = self._walk(value[key], (*path, key), following)
                if replacement is EXCLUDED:
                    del value[key]
                else:
                    value[key] = replacement
        elif isinstance(value, list):
            following = tuple(node['*'] for node in states if '*' in node)
            if following:
                for i, child in enumerate(value):
                    replacement = self._walk(child, (*path, i), following)
                    if replacement is EXCLUDED:
                        raise ValueError('Excluding complete array members is forbidden')
                    value[i] = replacement
        return value

    def report(self):
        return [{'rule': self.rules[i], 'matched_count': n,
                 'examples': self.examples.get(i, [])}
                for i, n in sorted(self.counts.items())]


def scalar_summary(obj):
    report = obj['report']
    levels = []
    for entry in report['levels']:
        payload = entry['payload']
        units = payload['final_units']
        levels.append({
            'level': entry['level'],
            'input_count': len(payload['segments']),
            'final_unit_count': len(units),
            'unit_types': dict(Counter(u.get('unit_type') for u in units)),
            'formal_next_count': len(entry['formal_next_segments']),
            'source_rows_sha256': sha(payload['segments']),
            'final_units_sha256': sha(units),
            'complete_payload_sha256': sha(payload),
            'formal_next_sha256': sha(entry['formal_next_segments']),
            'complete_entry_sha256': sha(entry),
            'audit_sha256': sha(payload.get('fallback_repair')),
            'validation_sha256': sha(entry['validation']),
        })
    staged = report['staged_finalization']
    chain = [{key: attempt.get(key) for key in (
        'attempt_id', 'level', 'iteration', 'scope_position', 'focus', 'window',
        'proposal_prefix', 'adopted', 'endpoint_improvement_proved_against_incumbent',
        'endpoint_improvement_proved_against_original',
    )} for attempt in staged['attempts']]
    return {
        'levels': levels,
        'highest_materialized_level': report['highest_materialized_level'],
        'report_status': report['status'], 'report_blocked': report['blocked'],
        'accepted_attempt_ids': staged['accepted_attempt_ids'],
        'candidate_attempt_count': len(staged['attempts']),
        'candidate_adoption_chain_sha256': sha(chain),
        'complete_attempts_sha256': sha(staged['attempts']),
        'terminal_L4_count': len(obj['bundle']['levels']['L4']['segments']),
        'terminal_L4_sha256': sha(obj['bundle']['levels']['L4']['segments']),
        'all_formal_levels_sha256': sha({k: v['segments'] for k, v in obj['bundle']['levels'].items()}),
        'all_watch_levels_sha256': sha(obj['bundle']['watch_segments_by_level']),
        'quality_gate_sha256': sha(obj['bundle']['manifest']['quality_gate']),
    }


def diagnostic_readonly_invariants(obj):
    """Validate raw diagnostic immutability before any normalization occurs."""
    checks = []
    for location, report in (
        ('/report', obj.get('report')),
        ('/bundle/analysis_report', (obj.get('bundle') or {}).get('analysis_report')),
    ):
        diagnostic = (report or {}).get('endpoint_quality_diagnostic_after') or {}
        before = diagnostic.get('classification_input_revision')
        after = diagnostic.get('classification_input_revision_after')
        valid_hash = (
            isinstance(before, str) and len(before) == 71
            and before.startswith('sha256:')
            and all(c in '0123456789abcdef' for c in before[7:])
        )
        item = {
            'path': location + '/endpoint_quality_diagnostic_after',
            'read_only': (diagnostic.get('policy') or {}).get('read_only') is True,
            'classification_unchanged': diagnostic.get('classification_unchanged') is True,
            'classification_input_revision': before,
            'classification_input_revision_after': after,
            'equal_valid_before_after_hashes': valid_hash and before == after,
        }
        item['passed'] = all(item[k] for k in (
            'read_only', 'classification_unchanged', 'equal_valid_before_after_hashes',
        ))
        checks.append(item)
    if not all(check['passed'] for check in checks):
        raise ValueError('Raw diagnostic read-only invariant failed: ' + json.dumps(checks, ensure_ascii=False))
    return checks


class TreeStore:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute('PRAGMA journal_mode=OFF')
        self.db.execute('CREATE TABLE nodes(path TEXT PRIMARY KEY, kind TEXT, digest TEXT, payload BLOB)')
        self.db.execute('CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT)')
        self.count = 0

    def put(self, value, path='', depth=0, force=False):
        data = None if force else canonical(value)
        if not force and len(data) <= MAX_CHUNK_BYTES:
            kind = 'json'
            digest = 'sha256:' + hashlib.sha256(data).hexdigest()
            payload = zlib.compress(data, 1)
        elif isinstance(value, dict):
            kind = 'object'
            members = []
            for key in sorted(value):
                child_path = path + pointer((key,))
                child_hash = self.put(value[key], child_path, depth + 1,
                                      force=depth < 2 and isinstance(value[key], (dict, list)))
                members.append([key, child_path, child_hash])
            digest = sha({'kind': kind, 'members': [[k, h] for k, _, h in members]})
            payload = canonical(members)
        elif isinstance(value, list) and value:
            kind = 'array'
            members = []
            if len(value) > ARRAY_BLOCK_SIZE:
                for i in range(0, len(value), ARRAY_BLOCK_SIZE):
                    block = value[i:i + ARRAY_BLOCK_SIZE]
                    child_path = path + '/@block:' + str(i)
                    child_hash = self.put(block, child_path, depth + 1)
                    members.append([i, child_path, child_hash, True])
            else:
                for i, child in enumerate(value):
                    child_path = path + '/' + str(i)
                    child_hash = self.put(child, child_path, depth + 1)
                    members.append([i, child_path, child_hash, False])
            digest = sha({'kind': kind, 'length': len(value),
                          'members': [[i, h, block] for i, _, h, block in members]})
            payload = canonical({'length': len(value), 'members': members})
        else:
            kind = 'json'
            data = canonical(value)
            digest = 'sha256:' + hashlib.sha256(data).hexdigest()
            payload = zlib.compress(data, 1)
        self.db.execute('INSERT INTO nodes VALUES (?,?,?,?)', (path, kind, digest, payload))
        self.count += 1
        return digest

    def metadata(self, key, value):
        self.db.execute('INSERT INTO metadata VALUES (?,?)', (key, json.dumps(value, ensure_ascii=False)))


def validate_receipts(input_path):
    """Check current completion evidence, including when reusing an index."""
    run_dir = input_path.parent
    if (run_dir / 'failure.json').exists():
        raise ValueError('Run has failure.json: ' + str(run_dir))
    saved_summary = read_json(run_dir / 'summary.json')
    contract = read_json(run_dir / 'contract_validation.json')
    integrity = read_json(run_dir / 'source_integrity.json')
    if saved_summary.get('passed') is not True or contract.get('passed') is not True:
        raise ValueError('Run summary/contract did not pass: ' + str(run_dir))
    if integrity.get('all_production_files_unchanged') is not True or integrity.get('input_file_unchanged') is not True:
        raise ValueError('Recorded input/production integrity did not pass: ' + str(run_dir))
    with (run_dir / 'events.jsonl').open('rb') as h:
        h.seek(0, 2)
        size = h.tell()
        h.seek(max(0, size - 131072))
        tail = h.read().decode('utf-8', errors='replace').splitlines()
    ended = False
    for line in tail:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        ended = ended or event.get('kind') == 'run_end' and event.get('passed') is True
    if not ended:
        raise ValueError('Passing run_end not found at the end of events.jsonl')
    manifest = read_json(run_dir / 'run_manifest.json')
    if not (manifest.get('force_full') is True
            and manifest.get('previous_state') is None
            and manifest.get('cold_isolated_run') is True
            and manifest.get('scope') == 'off'):
        raise ValueError('Run was not recorded as isolated full-source recomputation')
    return manifest, saved_summary, contract, integrity, ended


def validate_independent_bindings(input_path, market_path, source_manifest_path):
    """Bind recorded evidence to supplied input and separately frozen source."""
    manifest, _, _, _, _ = validate_receipts(input_path)
    market = read_json(market_path)
    rows = market['segments']
    market_sha = file_sha(market_path)
    market_rows_sha = sha(rows)
    if (manifest.get('input_file_sha256') != market_sha
            or manifest.get('input_segments_sha256') != market_rows_sha
            or manifest.get('input_count') != len(rows)
            or manifest.get('confirmed_count') != sum(row.get('is_sure') is True for row in rows)):
        raise ValueError('Recorded run does not bind the supplied complete market input')
    frozen = read_json(source_manifest_path)
    hashes = frozen.get('source_hashes', frozen.get('source_files'))
    if not isinstance(hashes, dict) or not hashes:
        raise ValueError('Supplied source manifest has no frozen source file hashes')
    if (manifest.get('source_revision') != frozen.get('source_revision')
            or manifest.get('source_hashes') != hashes):
        raise ValueError('Run source revision/files differ from separately frozen source manifest')
    return {
        'market_input_path': str(market_path.resolve()),
        'market_input_sha256': market_sha,
        'market_segments_sha256': market_rows_sha,
        'market_count': len(rows),
        'source_manifest_path': str(source_manifest_path.resolve()),
        'source_manifest_sha256': file_sha(source_manifest_path),
        'source_revision': frozen['source_revision'],
        'source_file_count': len(hashes),
        'passed': True,
    }


def index_one(input_path, store_path, policy_path):
    started = time.perf_counter()
    if store_path.exists():
        raise ValueError('Refusing to overwrite existing index: ' + str(store_path))
    manifest, saved_summary, contract, integrity, ended = validate_receipts(input_path)
    policy = read_json(policy_path)
    obj = read_json(input_path)
    raw_diagnostic_checks = diagnostic_readonly_invariants(obj)
    if contract.get('bundle_revision') != sha(obj['bundle']):
        raise ValueError('Saved passing contract does not bind the complete saved bundle')
    manifest_path = input_path.parent / 'run_manifest.json'
    manifest = read_json(manifest_path)
    original_fingerprints = {
        'outcome_algorithm_revision': obj.get('algorithm_revision'),
        'next_state_algorithm_revision': obj['next_state'].get('algorithm_revision'),
        'bundle_algorithm_revision': obj['bundle']['manifest'].get('algorithm_revision'),
    }
    if set(original_fingerprints.values()) != {manifest['source_revision']}:
        raise ValueError('Outcome and manifest source fingerprints do not agree')
    normalizer = Normalizer(policy)
    normalized = normalizer.normalize(obj)
    summary = scalar_summary(normalized)
    building_path = store_path.with_name(store_path.name + '.building')
    if building_path.exists():
        raise ValueError('Incomplete index exists; inspect it before using a fresh directory: ' + str(building_path))
    tree = TreeStore(building_path)
    root_hash = tree.put(normalized, force=True)
    metadata = {
        'schema_version': 'saved_full_outcome_merkle_v1',
        'input_file': str(input_path.resolve()), 'input_file_sha256': file_sha(input_path),
        'run_manifest_path': str(manifest_path.resolve()),
        'run_manifest_sha256': file_sha(manifest_path),
        'acceptance_receipt_sha256': {name: file_sha(input_path.parent / name) for name in RECEIPT_FILES},
        'policy_sha256': file_sha(policy_path), 'source_revision': manifest['source_revision'],
        'market_input_sha256': manifest['input_file_sha256'],
        'market_segments_sha256': manifest['input_segments_sha256'],
        'original_source_fingerprints': original_fingerprints,
        'raw_diagnostic_readonly_invariants': raw_diagnostic_checks,
        'root_merkle_sha256': root_hash, 'node_count': tree.count,
        'business_summary': summary, 'matched_exclusions': normalizer.report(),
        'saved_acceptance': {
            'summary_passed': saved_summary['passed'],
            'contract_passed': contract['passed'],
            'passing_run_end_present': ended,
            'source_integrity': integrity,
            'summary_total_seconds': saved_summary.get('total_seconds'),
            'summary_build_seconds': saved_summary.get('build_seconds'),
        },
        'seconds': time.perf_counter() - started,
    }
    tree.metadata('index', metadata)
    tree.db.commit()
    tree.db.close()
    building_path.replace(store_path)
    store_path.with_suffix('.summary.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'indexed': str(input_path), 'nodes': metadata['node_count'], 'root_merkle_sha256': root_hash, 'seconds': metadata['seconds']}, ensure_ascii=False), flush=True)


def get_node(db, path):
    row = db.execute('SELECT kind,digest,payload FROM nodes WHERE path=?', (path,)).fetchone()
    if row is None:
        raise ValueError('Index node missing: ' + path)
    return row


def materialize(db, path):
    kind, _, payload = get_node(db, path)
    if kind == 'json':
        return json.loads(zlib.decompress(payload))
    raw = json.loads(payload)
    if kind == 'object':
        return {key: materialize(db, child) for key, child, _ in raw}
    result = []
    for _, child, _, block in raw['members']:
        value = materialize(db, child)
        result.extend(value) if block else result.append(value)
    return result


def describe(value):
    if isinstance(value, (dict, list)):
        return {'type': type(value).__name__, 'length': len(value), 'sha256': sha(value)}
    if isinstance(value, str) and len(value) > 500:
        return {'type': 'str', 'length': len(value), 'prefix': value[:500], 'sha256': sha(value)}
    return value


def compare_trees(before_store, after_store, output, max_diffs, independent_bindings=None):
    left = sqlite3.connect(before_store)
    right = sqlite3.connect(after_store)
    lm = json.loads(left.execute("SELECT value FROM metadata WHERE key='index'").fetchone()[0])
    rm = json.loads(right.execute("SELECT value FROM metadata WHERE key='index'").fetchone()[0])
    diffs = []
    mismatched_nodes = []
    diff_count = 0
    equal_nodes = 0

    def add(path, reason, a, b):
        nonlocal diff_count
        diff_count += 1
        if len(diffs) < max_diffs:
            diffs.append({'path': pointer(path), 'reason': reason,
                          'before': describe(a), 'after': describe(b)})

    def diff_values(a, b, path):
        if type(a) is not type(b):
            add(path, 'type_changed', a, b)
        elif isinstance(a, dict):
            for key in sorted(a.keys() | b.keys()):
                if key not in a:
                    add((*path, key), 'added', None, b[key])
                elif key not in b:
                    add((*path, key), 'removed', a[key], None)
                else:
                    diff_values(a[key], b[key], (*path, key))
        elif isinstance(a, list):
            if len(a) != len(b):
                add(path, 'array_length_changed', len(a), len(b))
            for i, (av, bv) in enumerate(zip(a, b)):
                diff_values(av, bv, (*path, i))
            for i in range(min(len(a), len(b)), max(len(a), len(b))):
                add((*path, i), 'array_item_added_or_removed', a[i] if i < len(a) else None, b[i] if i < len(b) else None)
        elif a != b:
            add(path, 'value_changed', a, b)

    def descend(lp, rp, actual_path):
        nonlocal equal_nodes
        lk, lh, lb = get_node(left, lp)
        rk, rh, rb = get_node(right, rp)
        if lk == rk and lh == rh:
            equal_nodes += 1
            return
        mismatched_nodes.append({'path': pointer(actual_path), 'before_sha256': lh, 'after_sha256': rh})
        if lk != rk or lk == 'json':
            diff_values(materialize(left, lp), materialize(right, rp), actual_path)
            return
        la, ra = json.loads(lb), json.loads(rb)
        if lk == 'object':
            ld = {k: p for k, p, _ in la}
            rd = {k: p for k, p, _ in ra}
            for key in sorted(ld.keys() | rd.keys()):
                if key not in ld:
                    add((*actual_path, key), 'added', None, materialize(right, rd[key]))
                elif key not in rd:
                    add((*actual_path, key), 'removed', materialize(left, ld[key]), None)
                else:
                    descend(ld[key], rd[key], (*actual_path, key))
        else:
            if la['length'] != ra['length'] or [(x[0], x[3]) for x in la['members']] != [(x[0], x[3]) for x in ra['members']]:
                diff_values(materialize(left, lp), materialize(right, rp), actual_path)
                return
            for lrow, rrow in zip(la['members'], ra['members']):
                i, lchild, lhash, block = lrow
                _, rchild, rhash, _ = rrow
                if lhash == rhash:
                    equal_nodes += 1
                elif block:
                    aa, bb = materialize(left, lchild), materialize(right, rchild)
                    for j, (av, bv) in enumerate(zip(aa, bb)):
                        diff_values(av, bv, (*actual_path, i + j))
                    if len(aa) != len(bb):
                        add(actual_path, 'block_length_changed', len(aa), len(bb))
                else:
                    descend(lchild, rchild, (*actual_path, i))

    if lm['policy_sha256'] != rm['policy_sha256']:
        raise ValueError('Before/after indices used different exclusion policies')
    if lm['market_input_sha256'] != rm['market_input_sha256'] or lm['market_segments_sha256'] != rm['market_segments_sha256']:
        raise ValueError('Before/after market inputs differ')
    descend('', '', ())
    critical_equal = lm['business_summary'] == rm['business_summary']
    raw_diagnostic_checks = (lm.get('raw_diagnostic_readonly_invariants') or []) + (rm.get('raw_diagnostic_readonly_invariants') or [])
    raw_diagnostic_passed = len(raw_diagnostic_checks) == 4 and all(check.get('passed') is True for check in raw_diagnostic_checks)
    independent_bindings_passed = (
        isinstance(independent_bindings, dict)
        and set(independent_bindings) == {'before', 'after'}
        and all(row.get('passed') is True for row in independent_bindings.values())
    )
    result = {
        'schema_version': 'full_saved_outcome_equivalence_v1',
        'passed': diff_count == 0 and critical_equal and raw_diagnostic_passed and independent_bindings_passed,
        'scope': 'All saved outcome fields, list order, types and values; only exact listed performance/source-fingerprint fields excluded. No engine invocation.',
        'before': {**{k: lm[k] for k in ('input_file', 'input_file_sha256', 'source_revision', 'root_merkle_sha256')},
                   'outcome_sha256': lm['input_file_sha256'],
                   'run_manifest_sha256': lm.get('run_manifest_sha256')},
        'after': {**{k: rm[k] for k in ('input_file', 'input_file_sha256', 'source_revision', 'root_merkle_sha256')},
                  'outcome_sha256': rm['input_file_sha256'],
                  'run_manifest_sha256': rm.get('run_manifest_sha256')},
        'same_market_input_sha256': lm['market_input_sha256'],
        'same_market_segments_sha256': lm['market_segments_sha256'],
        'before_saved_acceptance': lm.get('saved_acceptance'),
        'after_saved_acceptance': rm.get('saved_acceptance'),
        'policy_sha256': lm['policy_sha256'],
        'independent_input_and_frozen_source_bindings': independent_bindings,
        'independent_input_and_frozen_source_bindings_passed': independent_bindings_passed,
        'complete_business_summary_equal': critical_equal,
        'raw_diagnostic_readonly_invariants_passed': raw_diagnostic_passed,
        'before_raw_diagnostic_readonly_invariants': lm.get('raw_diagnostic_readonly_invariants'),
        'after_raw_diagnostic_readonly_invariants': rm.get('raw_diagnostic_readonly_invariants'),
        'before_business_summary': lm['business_summary'],
        'after_business_summary': rm['business_summary'],
        'different_field_count': diff_count,
        'reported_difference_count': len(diffs),
        'differences_truncated': diff_count > len(diffs),
        'differences': diffs,
        'mismatched_subtree_hashes': mismatched_nodes[:max_diffs],
        'equal_subtrees_skipped_by_hash': equal_nodes,
        'excluded_before': lm['matched_exclusions'],
        'excluded_after': rm['matched_exclusions'],
    }
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    left.close()
    right.close()
    print(json.dumps({key: result[key] for key in ('passed', 'complete_business_summary_equal', 'different_field_count', 'reported_difference_count')}, ensure_ascii=False), flush=True)
    return 0 if result['passed'] else 1


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--before', type=Path)
    p.add_argument('--after', type=Path)
    p.add_argument('--directory', type=Path, required=True)
    p.add_argument('--policy', type=Path, default=Path(__file__).with_name('comparison_policy.json'))
    p.add_argument('--max-diffs', type=int, default=200)
    p.add_argument('--index-only', choices=('before', 'after'))
    p.add_argument('--market-input', type=Path,
                   help='Actual complete input JSON, bound independently to both run manifests')
    p.add_argument('--before-source-manifest', type=Path,
                   help='Separately frozen before-source file hash manifest')
    p.add_argument('--after-source-manifest', type=Path,
                   help='Separately frozen after-source file hash manifest')
    p.add_argument('--worker-input', type=Path, help=argparse.SUPPRESS)
    p.add_argument('--worker-store', type=Path, help=argparse.SUPPRESS)
    args = p.parse_args()
    if args.worker_input:
        index_one(args.worker_input.resolve(), args.worker_store, args.policy)
        return 0
    args.directory.mkdir(parents=True, exist_ok=True)
    if args.market_input is None:
        p.error('--market-input is required')
    sides = (args.index_only,) if args.index_only else ('before', 'after')
    bindings = {}
    for side in sides:
        path = getattr(args, side)
        if path is None:
            p.error('--' + side + ' is required')
        frozen_manifest = getattr(args, side + '_source_manifest')
        if frozen_manifest is None:
            p.error('--' + side + '-source-manifest is required')
        bindings[side] = validate_independent_bindings(path, args.market_input, frozen_manifest)
        store = args.directory / (side + '.sqlite')
        if store.exists():
            meta = read_json(store.with_suffix('.summary.json'))
            if meta['input_file_sha256'] != file_sha(path) or meta['policy_sha256'] != file_sha(args.policy):
                raise ValueError('Existing index is not bound to this file/policy; use a fresh directory')
            current_receipts = {name: file_sha(path.parent / name) for name in RECEIPT_FILES}
            if meta.get('acceptance_receipt_sha256') != current_receipts:
                raise ValueError('Existing index completion receipts changed; use a fresh directory')
            continue
        command = [sys.executable, str(Path(__file__).resolve()), '--directory', str(args.directory),
                   '--policy', str(args.policy.resolve()), '--worker-input', str(path.resolve()),
                   '--worker-store', str(store)]
        subprocess.run(command, check=True)
    if args.index_only:
        return 0
    return compare_trees(args.directory / 'before.sqlite', args.directory / 'after.sqlite',
                         args.directory / 'equivalence.json', args.max_diffs, bindings)


if __name__ == '__main__':
    raise SystemExit(main())
