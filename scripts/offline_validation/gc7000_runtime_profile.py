"""Explicit, process-local GC profile for the versioned offline full-job runner.

No production imports, implicit startup hook, collector disabling, freezing, or
manual collection. The immutable profile binds this helper and the entry script.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import sys
import time


PHASE = 'PERF9_GC7000'
PROFILE_SCHEMA = 'v66_offline_gc7000_profile_v1'
RECEIPT_SCHEMA = 'v66_offline_gc7000_runtime_receipt_v1'
SCOPE = 'after_imports_and_preflight_through_original_job_finally'
SOURCE_REVISION = 'sha256:74a6ac8ce72bb5a4c53e6b3a605ae2a681719ef5361ebae92ff1f9b779dfa713'
ORIGINAL_RUNNER_SHA256 = '5f1572d5a515e3fb3448f2b11e262f5d7bb2e5616a39cc42a2e9e854e8a056d6'
STAGES = ('entry', 'active', 'core_return', 'before_restore', 'restored')


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def utc():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + '.next')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2,
                                    allow_nan=False) + '\n', encoding='utf-8')
    temporary.replace(path)


def load_profile(path, expected_sha256, runner):
    """Validate static identity before changing any interpreter setting."""
    path, runner = Path(path).resolve(), Path(runner).resolve()
    if not isinstance(expected_sha256, str):
        raise ValueError('Expected profile SHA-256 must be an explicit string')
    expected_sha256 = expected_sha256.removeprefix('sha256:')
    actual_sha = sha256(path)
    if actual_sha != expected_sha256:
        raise ValueError('Runtime profile SHA-256 differs from explicitly requested profile')
    profile = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(profile, dict):
        raise ValueError('Runtime profile must be a JSON object')
    if profile.get('schema_version') != PROFILE_SCHEMA or profile.get('profile_id') != PHASE:
        raise ValueError('Unexpected runtime profile schema or phase')
    if profile.get('source_revision') != SOURCE_REVISION or profile.get('scope') != SCOPE:
        raise ValueError('Runtime profile source revision or application scope differs')
    entry = profile.get('expected_entry_thresholds')
    if not isinstance(entry, list) or len(entry) != 3 or any(type(v) is not int or v < 0 for v in entry):
        raise ValueError('Profile must freeze three exact integer entry thresholds')
    if entry[0] != 700 or type(profile.get('active_threshold0')) is not int or profile['active_threshold0'] != 7000:
        raise ValueError('Only the observed 700 to 7000 threshold0 profile is supported')
    if profile.get('preserve_threshold1_and_threshold2') is not True or profile.get('gc_enabled') is not True:
        raise ValueError('GC must stay enabled and thresholds1/2 must remain unchanged')
    if profile.get('python_implementation') != platform.python_implementation() or profile.get('python_version') != platform.python_version():
        raise ValueError('Interpreter differs from the frozen runtime profile')
    expected_paths = {'runner': runner, 'helper': Path(__file__).resolve(),
        'original_runner': runner.parent / 'run_symbol_full.py',
        'observer': runner.parent / 'performance_observers.py'}
    files = profile.get('files')
    if not isinstance(files, dict) or set(files) != set(expected_paths):
        raise ValueError('Runtime profile does not bind the exact runner/helper/original/observer files')
    bound_files = {}
    for role, actual in expected_paths.items():
        value = files[role]
        if not isinstance(value, dict) or set(value) != {'name', 'sha256'}:
            raise ValueError('Runtime profile dependency must contain an exact name and hash: ' + role)
        if value.get('name') != actual.name or value.get('sha256') != sha256(actual):
            raise ValueError('Runtime profile dependency differs: ' + role)
        bound_files[role] = {'path': str(actual), 'sha256': value['sha256']}
    if files['original_runner']['sha256'] != ORIGINAL_RUNNER_SHA256:
        raise ValueError('Original harness provenance changed')
    return {'schema_version': PROFILE_SCHEMA, 'profile_id': PHASE, 'profile_path': str(path),
        'profile_sha256': actual_sha, 'scope': SCOPE, 'source_revision': SOURCE_REVISION,
        'expected_entry_thresholds': entry, 'active_thresholds': [7000, *entry[1:]],
        'gc_enabled': True, 'python_implementation': platform.python_implementation(),
        'python_version': platform.python_version(), 'files': bound_files,
        'receipt_path_name': 'runtime_profile_receipt.json',
        'events_path_name': 'runtime_profile_events.jsonl'}


def snapshot(stage, sequence):
    callbacks = [{'id': id(callback), 'module': getattr(callback, '__module__', None),
                  'qualname': getattr(callback, '__qualname__', type(callback).__qualname__)}
                 for callback in gc.callbacks]
    return {'stage': stage, 'sequence': sequence, 'utc': utc(), 'pid': os.getpid(),
        'monotonic_seconds': time.perf_counter(), 'process_cpu_seconds': time.process_time(),
        'gc': {'thresholds': list(gc.get_threshold()), 'enabled': gc.isenabled(),
               'debug': gc.get_debug(), 'freeze_count': gc.get_freeze_count(),
               'callbacks': callbacks, 'counts': list(gc.get_count()), 'stats': gc.get_stats()}}


class RuntimeSession:
    def __init__(self, directory, binding):
        self.directory = Path(directory).resolve()
        self.binding = binding
        self.events = []
        self.events_path = self.directory / binding['events_path_name']

    def capture(self, stage):
        if stage in {event['stage'] for event in self.events}:
            raise ValueError('Duplicate runtime-profile lifecycle stage: ' + stage)
        event = snapshot(stage, len(self.events))
        self.events.append(event)
        return event

    def persist_event(self, event):
        with self.events_path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + '\n')

    def checkpoint(self, stage):
        if stage != 'core_return' or [event['stage'] for event in self.events] != ['entry', 'active']:
            raise ValueError('Only one core_return checkpoint is permitted after profile activation')
        event = self.capture(stage)
        self.persist_event(event)
        if event['gc']['thresholds'] != self.binding['active_thresholds'] or event['gc']['enabled'] is not True:
            raise RuntimeError('GC profile changed before the public build returned')


def lifecycle_checks(events, binding):
    """Pure checks also used by the metadata acceptance layer; no GC mutation."""
    shape = isinstance(events, list) and all(isinstance(row, dict) for row in events)
    rows = events if shape else []
    by_stage = {row['stage']: row for row in rows if isinstance(row.get('stage'), str)}
    complete = shape and len(rows) == len(STAGES) and [row.get('stage') for row in rows] == list(STAGES)
    exact_pids = complete and all(type(row.get('pid')) is int and row['pid'] > 0 for row in rows)
    checks = {'event_objects': shape, 'all_lifecycle_stages': complete,
        'sequence': complete and all(type(row.get('sequence')) is int and row['sequence'] == i for i, row in enumerate(rows)),
        'one_process': exact_pids and len({row['pid'] for row in rows}) == 1}
    expected_entry = binding.get('expected_entry_thresholds') if isinstance(binding, dict) else None
    active = binding.get('active_thresholds') if isinstance(binding, dict) else None
    def thresholds_valid(value):
        return isinstance(value, list) and len(value) == 3 and all(type(item) is int and item >= 0 for item in value)
    checks['profile_integer_thresholds'] = thresholds_valid(expected_entry) and expected_entry[0] == 700 \
        and thresholds_valid(active) and active == [7000, *expected_entry[1:]]
    for stage in STAGES:
        candidate = (by_stage.get(stage) or {}).get('gc')
        value = candidate if isinstance(candidate, dict) else {}
        thresholds = value.get('thresholds')
        expected = expected_entry if stage in ('entry', 'restored') else active
        checks[stage + '_thresholds'] = thresholds_valid(thresholds) and thresholds == expected
        checks[stage + '_gc_enabled'] = value.get('enabled') is True
        checks[stage + '_debug_shape'] = type(value.get('debug')) is int and value['debug'] >= 0
        checks[stage + '_freeze_count_shape'] = type(value.get('freeze_count')) is int and value['freeze_count'] >= 0
        callbacks = value.get('callbacks')
        checks[stage + '_callbacks_shape'] = isinstance(callbacks, list) and all(
            isinstance(item, dict) and set(item) == {'id', 'module', 'qualname'}
            and type(item.get('id')) is int and item['id'] > 0
            and (item.get('module') is None or isinstance(item.get('module'), str))
            and isinstance(item.get('qualname'), str) and bool(item['qualname']) for item in callbacks)
    candidate = (by_stage.get('entry') or {}).get('gc')
    entry_gc = candidate if isinstance(candidate, dict) else {}
    for key in ('debug', 'freeze_count', 'callbacks'):
        checks[key + '_unchanged'] = complete and key in entry_gc and all(
            isinstance(row.get('gc'), dict) and key in row['gc'] and row['gc'][key] == entry_gc[key] for row in rows)
    for key in ('monotonic_seconds', 'process_cpu_seconds'):
        values = [row.get(key) for row in rows]
        checks[key + '_ordered'] = complete and all(type(value) in (float, int) and math.isfinite(value) and value >= 0 for value in values) \
            and all(left <= right for left, right in zip(values, values[1:]))
    return checks


@contextmanager
def applied_profile(binding, directory):
    """Run after preflight; restore after the original job's complete finally."""
    directory = Path(directory).resolve()
    manifest_path = directory / 'run_manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if manifest.get('runtime_profile_binding') != binding or manifest.get('runtime_phase') != PHASE:
        raise ValueError('Run manifest is not bound to this runtime profile')
    if manifest.get('source_revision') != SOURCE_REVISION or manifest.get('pid') != os.getpid():
        raise ValueError('Profile source or process identity differs from run manifest')
    manifest_sha = sha256(manifest_path)
    session = RuntimeSession(directory, binding)
    receipt_path = directory / binding['receipt_path_name']
    if receipt_path.exists() or session.events_path.exists():
        raise ValueError('Refusing to overwrite runtime-profile evidence')
    entry = session.capture('entry')
    original_thresholds = tuple(entry['gc']['thresholds'])
    if list(original_thresholds) != binding['expected_entry_thresholds'] or entry['gc']['enabled'] is not True:
        raise ValueError('Actual preflight GC state differs from the frozen entry profile')
    body_exception = None
    restore_exception = None
    # set_threshold itself is protected. There is no mutation-to-try gap.
    try:
        session.persist_event(entry)
        gc.set_threshold(7000, *original_thresholds[1:])
        active = session.capture('active')
        session.persist_event(active)
        if active['gc']['thresholds'] != binding['active_thresholds'] or active['gc']['enabled'] is not True:
            raise RuntimeError('GC profile did not become active')
        yield session
    except BaseException as exc:
        body_exception = {'type': type(exc).__name__, 'repr': repr(exc)}
        raise
    finally:
        before_restore = None
        try:
            before_restore = session.capture('before_restore')
        finally:
            try:
                gc.set_threshold(*original_thresholds)
                if not gc.isenabled():
                    # Entry was required to be enabled. An unexpected body
                    # change is recorded as failure, then the entry state is restored.
                    gc.enable()
            except BaseException as exc:
                restore_exception = {'type': type(exc).__name__, 'repr': repr(exc)}
                raise
            finally:
                restored = session.capture('restored')
                if before_restore is not None:
                    session.persist_event(before_restore)
                session.persist_event(restored)
                checks = lifecycle_checks(session.events, binding)
                checks['run_manifest_unchanged'] = sha256(manifest_path) == manifest_sha
                checks['restore_without_exception'] = restore_exception is None
                receipt = {'schema_version': RECEIPT_SCHEMA, 'phase': PHASE, 'profile_binding': binding,
                    'pid': os.getpid(), 'job_id': manifest.get('job_id'), 'created_utc': utc(),
                    'run_manifest': {'path': str(manifest_path), 'sha256': manifest_sha},
                    'source_revision': manifest.get('source_revision'),
                    'input_file_sha256': manifest.get('input_file_sha256'),
                    'input_segments_sha256': manifest.get('input_segments_sha256'),
                    'source_manifest_binding': manifest.get('source_manifest_binding'),
                    'events_file': {'path': str(session.events_path), 'sha256': sha256(session.events_path)},
                    'original_job_files': {name: {'path': str(directory / name), 'sha256': sha256(directory / name)}
                        for name in ('events.jsonl', 'summary.json', 'contract_validation.json',
                            'source_integrity.json', 'resource_usage.json', 'performance_observers.json',
                            'origin_gate_metrics.json') if (directory / name).is_file()},
                    'events': session.events, 'checks': checks,
                    'body_exception': body_exception, 'restore_exception': restore_exception,
                    'body_completed_normally': body_exception is None,
                    'passed': all(checks.values()) and body_exception is None}
                write_json(receipt_path, receipt)
                if body_exception is None and not receipt['passed']:
                    raise RuntimeError('Complete GC runtime profile evidence did not pass')
