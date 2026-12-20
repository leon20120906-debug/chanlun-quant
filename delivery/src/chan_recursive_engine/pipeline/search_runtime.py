"""Execution slices and content-bound replay for the unchanged V53 search.

An interrupted search never returns a publishable incumbent. Completed pure
work is atomically journalled; resuming replays the same control flow and
rebuilds its pools/deduplication from those exact results. No pickle, old cuts,
or cross-input cache is accepted. Final delivery audits still run normally.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from contextvars import Context, ContextVar
from copy import deepcopy
from dataclasses import fields, is_dataclass
from functools import wraps
import base64
import gzip
import hashlib
import importlib
import inspect
import json
import os
from pathlib import Path
from time import monotonic
from typing import Any, Callable, Iterator, Mapping

_ACTIVE: ContextVar[SearchRuntime | None] = ContextVar('v53_search_runtime', default=None)
_SEARCH_SCOPE: ContextVar[str] = ContextVar('v53_search_runtime_stage_scope', default='native')
_STATES = {
    'chan_recursive_engine.pipeline.joint_endpoint_incumbent._State',
    'chan_recursive_engine.pipeline.joint_endpoint_selection._State',
}


class RuntimeBudgetIncomplete(RuntimeError):
    failure_class = 'timeout_or_budget'
    search_status = 'incomplete'

    def __init__(self, stage: str, checkpoint_path: str = '', *, reason: str = 'execution_budget_exhausted'):
        self.stage = stage
        self.checkpoint_path = checkpoint_path
        self.resumable = bool(checkpoint_path)
        self.reason = reason
        super().__init__(f'{reason}:{stage}')


def _encode(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        return {'@': 'float', 'v': value.hex()}
    if is_dataclass(value) and not isinstance(value, type):
        name = type(value).__module__ + '.' + type(value).__name__
        if name not in _STATES:
            raise TypeError(f'unsupported checkpoint record: {name}')
        return {'@': 'state', 'name': name, 'v': _encode({f.name: getattr(value, f.name) for f in fields(value)})}
    if isinstance(value, Mapping):
        if not isinstance(value, Counter) and '@' not in value and all(
            isinstance(key, str) for key in value
        ):
            return {key: _encode(item) for key, item in value.items()}
        return {'@': 'counter' if isinstance(value, Counter) else 'dict',
                'v': [[_encode(k), _encode(v)] for k, v in value.items()]}
    if isinstance(value, (list, tuple, set, frozenset)):
        tag = 'list' if isinstance(value, list) else 'tuple' if isinstance(value, tuple) else 'frozenset' if isinstance(value, frozenset) else 'set'
        rows = [_encode(v) for v in value]
        if tag in ('set', 'frozenset'):
            rows.sort(key=lambda v: json.dumps(v, ensure_ascii=False, sort_keys=True))
        return {'@': tag, 'v': rows}
    raise TypeError(f'unsupported checkpoint type: {type(value).__name__}')


def _decode(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    if '@' not in value:
        return {key: _decode(item) for key, item in value.items()}
    tag = value.get('@')
    body = value.get('v')
    if tag == 'float':
        return float.fromhex(body)
    if tag in ('dict', 'counter'):
        result = {_decode(k): _decode(v) for k, v in body}
        return Counter(result) if tag == 'counter' else result
    if tag in ('list', 'tuple', 'set', 'frozenset'):
        return {'list': list, 'tuple': tuple, 'set': set, 'frozenset': frozenset}[tag](_decode(v) for v in body)
    if tag == 'state' and value.get('name') in _STATES:
        module, name = value['name'].rsplit('.', 1)
        return getattr(importlib.import_module(module), name)(**_decode(body))
    raise ValueError('search_checkpoint_unknown_record_type')


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(_encode(value), ensure_ascii=False, sort_keys=False,
                                     separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def _encoded_digest(value: Any) -> str:
    """Hash an already typed JSON record without encoding it a second time."""
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=False,
                                     separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def _atomic(path: Path, value: Any) -> None:
    path = _native_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f'.{os.getpid()}.tmp')
    # Buffer JSON tokens: writing each token into gzip makes large checkpoints
    # spend most of their time in tiny compression writes. Bound the buffer
    # rather than allocating another full serialized state in memory.
    with gzip.open(temporary, 'wt', encoding='utf-8', compresslevel=1) as stream:
        chunks, size = [], 0
        for chunk in json.JSONEncoder(ensure_ascii=False, separators=(',', ':')).iterencode(value):
            chunks.append(chunk)
            size += len(chunk)
            if size >= 1024 * 1024:
                stream.write(''.join(chunks))
                chunks, size = [], 0
        if chunks:
            stream.write(''.join(chunks))
    os.replace(temporary, path)


def _storage_key(digest: str) -> str:
    # Preserve all 256 bits while avoiding two 64-character components on
    # Windows. Full binding/key checks remain mandatory on every load.
    return base64.urlsafe_b64encode(bytes.fromhex(digest)).decode('ascii').rstrip('=')


def _native_path(path: Path | str) -> Path:
    path = Path(path)
    if os.name == 'nt':
        # Extended-length Windows paths bypass Win32's dot-component cleanup.
        # Normalize before adding the prefix, including already-prefixed roots.
        text = os.path.normpath(str(path.absolute()))
        if not text.startswith('\\\\?\\'):
            text = '\\\\?\\UNC\\' + text[2:] if text.startswith('\\\\') else '\\\\?\\' + text
        return Path(text)
    return path


def checkpoint_directory(root: Path | str, identity: str) -> Path:
    """Resolve one full SHA identity using the shared Windows-safe layout."""
    return _native_path(Path(root) / _storage_key(str(identity)))


def validated_checkpoint_directory(root: Path | str, identity: str) -> Path | None:
    """Read-only identity validation for an interrupted worker's checkpoint."""
    try:
        if len(str(identity)) != 64 or bytes.fromhex(str(identity)).hex() != str(identity):
            return None
        directory = checkpoint_directory(root, identity)
        if not directory.resolve().is_relative_to(_native_path(root).resolve()):
            return None
        binding = _decode(SearchRuntime._read(directory / 'binding.json.gz'))
        progress = SearchRuntime._read(directory / 'progress.json.gz')
        source = _decode(SearchRuntime._read(directory / 'input_snapshot.json.gz'))
        if (_digest(binding) != identity or _digest(source) != binding.get('input_revision')
                or progress.get('checkpoint_identity') != identity):
            return None
        return directory
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _checkpoint_io(function):
    @wraps(function)
    def wrapped(self, *args, **kwargs):
        with self.checkpoint_io():
            return function(self, *args, **kwargs)
    return wrapped


class SearchRuntime:
    def __init__(self, *, input_rows, algorithm_revision: str, mode: str,
                 scope_binding: Mapping[str, Any], budget_seconds: float,
                 checkpoint_root: Path | str | None = None, observer=None):
        if float(budget_seconds) <= 0:
            raise ValueError('sidepath_search_budget_must_be_positive')
        if mode not in ('cold_full', 'rebaseline', 'incremental'):
            raise ValueError('sidepath_search_budget_mode_invalid')
        self.started = monotonic()
        self.deadline = self.started + float(budget_seconds)
        self.observer = observer
        self.replayed_seconds = 0.0
        self.checkpoint_overhead_seconds = 0.0
        self._checkpoint_io_depth = 0
        self.hits = self.misses = 0
        self.binding = {'schema': 'v53_runtime_checkpoint_v1',
                        'checkpoint_codec': 'typed_json_v2_plain_ordered_str_maps',
                        'algorithm_revision': str(algorithm_revision),
                        'input_revision': _digest(input_rows), 'mode': mode,
                        'scope': deepcopy(dict(scope_binding)),
                        'policy': 'unchanged_v53_r2_r3_beam_caps_and_soft_fairness_resume_v1'}
        self.identity = _digest(self.binding)
        self.directory = checkpoint_directory(checkpoint_root, self.identity) if checkpoint_root else None
        self.flags: set[str] = set()
        self.stage = 'initializing'
        self.status = 'running'
        if self.directory:
            self.directory.mkdir(parents=True, exist_ok=True)
            path = self.directory / 'binding.json.gz'
            if path.exists():
                saved = _decode(self._read(path))
                if saved != self.binding:
                    raise RuntimeError('search_checkpoint_identity_mismatch')
            else:
                _atomic(path, _encode(self.binding))
                _atomic(self.directory / 'input_snapshot.json.gz', _encode(input_rows))
            flags = self.directory / 'yielded.json.gz'
            if flags.exists():
                self.flags = set(self._read(flags))
        self.completed_total = len(list((self.directory / 'work').glob('*.json.gz'))) if self.directory else 0
        self.cursor_generation = 0
        if self.directory:
            for cursor_path in (self.directory / 'cursors').glob('*.json.gz'):
                self.cursor_generation = max(self.cursor_generation, int(self._read(cursor_path).get('generation', 0)))

    @staticmethod
    def _read(path: Path):
        with gzip.open(_native_path(path), 'rt', encoding='utf-8') as stream:
            return json.load(stream)

    @contextmanager
    def checkpoint_io(self):
        outermost = self._checkpoint_io_depth == 0
        started = monotonic() if outermost else 0.0
        self._checkpoint_io_depth += 1
        try:
            yield
        finally:
            self._checkpoint_io_depth -= 1
            if outermost:
                self.checkpoint_overhead_seconds += monotonic() - started

    @_checkpoint_io
    def event(self, stage: str, **extra):
        self.stage = stage
        self.status = str(extra.get('search_status') or self.status)
        event = {'stage': stage, 'checkpoint_identity': self.identity, 'mode': self.binding['mode'],
                 'search_status': self.status, 'owner_pid': os.getpid(),
                 'checkpoint_path': str(self.directory or ''),
                 'elapsed_seconds': monotonic() - self.started,
                 'remaining_seconds': max(0.0, self.deadline - monotonic()),
                 'cache_hits': self.hits, 'completed_work_count': self.completed_total,
                 'checkpoint_overhead_seconds': self.checkpoint_overhead_seconds,
                 'cursor_generation': self.cursor_generation,
                 'resume_cursor': f'{self.identity}:{self.completed_total}:{len(self.flags)}:{self.cursor_generation}', **extra}
        if self.directory:
            _atomic(self.directory / 'progress.json.gz', event)
        if self.observer:
            self.observer(event)

    def check(self, stage: str):
        if monotonic() >= self.deadline:
            self.event(stage, search_status='incomplete', termination_reason='execution_budget_exhausted')
            raise self.incomplete(stage)

    def incomplete(self, stage: str, *, reason: str = 'execution_budget_exhausted'):
        if self.status != 'incomplete' or self.stage != stage:
            self.event(stage, search_status='incomplete', termination_reason=reason)
        error = RuntimeBudgetIncomplete(stage, str(self.directory or ''), reason=reason)
        error.checkpoint_identity = self.identity
        error.checkpoint_completed_work_count = self.completed_total
        error.resume_cursor = f'{self.identity}:{self.completed_total}:{len(self.flags)}:{self.cursor_generation}'
        return error

    @_checkpoint_io
    def _cursor_path(self, namespace: str, identity: Any):
        key = _digest({'runtime':self.binding, 'scope':_SEARCH_SCOPE.get(),
                       'namespace':namespace, 'identity':identity})
        return key, self.directory / 'cursors' / (_storage_key(key)+'.json.gz') if self.directory else None

    @_checkpoint_io
    def load_cursor(self, namespace: str, identity: Any):
        key, path = self._cursor_path(namespace, identity)
        if path is None or not path.exists():
            return None
        record = self._read(path)
        if record.get('key') != key or _encoded_digest(record.get('payload')) != record.get('payload_revision'):
            raise RuntimeError('search_checkpoint_cursor_binding_invalid')
        self.cursor_generation = max(self.cursor_generation, int(record.get('generation', 0)))
        return _decode(record['payload'])

    @_checkpoint_io
    def save_cursor(self, namespace: str, identity: Any, value: Any):
        """Persist incomplete DFS progress even after its execution slice expires."""
        key, path = self._cursor_path(namespace, identity)
        if path is None:
            return
        payload = _encode(value)
        revision = _encoded_digest(payload)
        # Diagnostic time is saved and authenticated, but it is not progress.
        # A repeatedly stalled DFS must retain its semantic resume cursor.
        semantic = value
        if isinstance(value, Mapping) and value.get('schema_version') == 'real_endpoint_local_dfs_cursor_v1':
            semantic = {k:v for k,v in value.items() if k != 'dfs_elapsed_seconds'}
        semantic_revision = _digest(semantic)
        advanced = True
        if path.exists():
            old = self._read(path)
            if old.get('key') != key or _encoded_digest(old.get('payload')) != old.get('payload_revision'):
                raise RuntimeError('search_checkpoint_cursor_binding_invalid')
            if old.get('payload_revision') == revision:
                return
            old_value = _decode(old['payload'])
            if isinstance(old_value, Mapping) and old_value.get('schema_version') == 'real_endpoint_local_dfs_cursor_v1':
                old_value = {k:v for k,v in old_value.items() if k != 'dfs_elapsed_seconds'}
            advanced = _digest(old_value) != semantic_revision
        if advanced:
            self.cursor_generation += 1
        _atomic(path, {'key':key,'payload':payload,'payload_revision':revision,
                       'semantic_revision':semantic_revision,
                       'generation':self.cursor_generation})
        self.event(namespace + ':cursor_saved')

    @_checkpoint_io
    def clear_cursor(self, namespace: str, identity: Any):
        _key, path = self._cursor_path(namespace, identity)
        if path is not None and path.exists():
            path.unlink()

    def yield_policy_once(self, key: str, stage: str):
        """Suspend once at the legacy soft boundary, then resume its fair phases.

        The old one-attempt-per-later-phase policy is retained, but those
        attempts require a fresh execution slice instead of overrunning now.
        """
        marker = _digest(key)
        if marker not in self.flags:
            self.flags.add(marker)
            if self.directory:
                _atomic(self.directory / 'yielded.json.gz', sorted(self.flags))
            self.event(stage, search_status='incomplete', termination_reason='selector_soft_budget_exhausted')
            raise self.incomplete(stage, reason='selector_soft_budget_exhausted')

    def cached(self, namespace: str, identity: Any, call: Callable[[], Any]):
        self.check(namespace + ':before_work')
        with self.checkpoint_io():
            key = _digest({'runtime': self.binding, 'scope': _SEARCH_SCOPE.get(), 'namespace': namespace, 'identity': identity})
            path = self.directory / 'work' / (_storage_key(key) + '.json.gz') if self.directory else None
            if path and _native_path(path).exists():
                record = self._read(path)
                if record.get('key') != key or _encoded_digest({'payload':record.get('payload'), 'logical_seconds':record.get('logical_seconds')}) != record.get('payload_revision'):
                    raise RuntimeError('search_checkpoint_work_binding_invalid')
                self.hits += 1
                self.replayed_seconds += float(record['logical_seconds'])
                return _decode(record['payload'])
        self.check(namespace)
        self.event(namespace, work_key=key, work_status='started')
        started, replayed, overhead = monotonic(), self.replayed_seconds, self.checkpoint_overhead_seconds
        result = call()
        logical = max(0.0, monotonic() - started - (self.checkpoint_overhead_seconds - overhead)) + self.replayed_seconds - replayed
        with self.checkpoint_io():
            if path:
                payload = _encode(result)
                _atomic(path, {'key': key, 'payload': payload, 'payload_revision': _encoded_digest({'payload':payload, 'logical_seconds':logical}), 'logical_seconds': logical})
            self.misses += 1
            self.completed_total += 1
            self.event(namespace, work_key=key, work_status='completed', logical_seconds=logical)
        self.check(namespace + ':after_completed_work')
        return result


@contextmanager
def use_search_runtime(**kwargs) -> Iterator[SearchRuntime]:
    current = _ACTIVE.get()
    if current is not None:
        raise RuntimeError('search_runtime_context_already_active')
    runtime = SearchRuntime(**kwargs)
    token = _ACTIVE.set(runtime)
    try:
        runtime.event('search_runtime_start', search_status='running')
        yield runtime
        runtime.check('search_runtime_complete')
        runtime.event('search_runtime_complete', search_status='completed_unpublished')
    finally:
        _ACTIVE.reset(token)


def current_search_runtime() -> SearchRuntime | None:
    return _ACTIVE.get()


def run_in_isolated_search_scope(scope: str, function, /, *args):
    """Isolate classifier state while keeping the caller's budget and checkpoint namespace."""
    context = Context()
    runtime = current_search_runtime()
    if runtime is not None:
        context.run(_ACTIVE.set, runtime)
        context.run(_SEARCH_SCOPE.set, f"{_SEARCH_SCOPE.get()}/{scope}")
    return context.run(function, *args)


def runtime_check(stage: str) -> None:
    runtime = _ACTIVE.get()
    if runtime:
        runtime.check(stage)


def require_complete_enumeration(result: Mapping[str, Any], stage: str) -> None:
    runtime = _ACTIVE.get()
    if runtime and result.get('status') == 'incomplete':
        raise runtime.incomplete(stage, reason='local_enumeration_budget_exhausted')


def runtime_cached(namespace: str, identity: Any, call: Callable[[], Any]):
    runtime = _ACTIVE.get()
    return runtime.cached(namespace, identity, call) if runtime else call()


def replayed_seconds() -> float:
    runtime = _ACTIVE.get()
    return runtime.replayed_seconds if runtime else 0.0


def checkpoint_overhead_seconds() -> float:
    runtime = _ACTIVE.get()
    return runtime.checkpoint_overhead_seconds if runtime else 0.0


@contextmanager
def use_search_scope(identity: str):
    token = _SEARCH_SCOPE.set(str(identity))
    try:
        yield
    finally:
        _SEARCH_SCOPE.reset(token)


def checkpointed_step(namespace: str):
    """Memoize only complete pure proposal/materialization work, not side effects."""
    def decorate(function):
        signature = inspect.signature(function)
        @wraps(function)
        def wrapped(*args, **kwargs):
            if _ACTIVE.get() is None:
                return function(*args, **kwargs)
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            identity = {k:v for k,v in bound.arguments.items() if k != 'enumeration_cache' and not callable(v)}
            return runtime_cached(namespace, identity, lambda:function(*args, **kwargs))
        return wrapped
    return decorate


def yield_selector_budget(key: str, stage: str):
    runtime = _ACTIVE.get()
    if runtime:
        runtime.yield_policy_once(key, stage)
    # Non-MT5 callers retain the existing fair-phase policy. Only callers
    # explicitly owning a resumable execution slice may suspend this search.


def checkpointed_classifier(function):
    @wraps(function)
    def wrapped(rows, *, symbol, level_name, **kwargs):
        runtime = _ACTIVE.get()
        if runtime is None:
            return function(rows, symbol=symbol, level_name=level_name, **kwargs)
        from . import deferred_completion_selection as capture
        from .v26_tail_scope import resolve_tail_scope, _COLD_FULL, _RULE_CHANGE_REBASELINE
        outer = capture._CAPTURE_SINKS.get().get(str(level_name).upper())
        identity = {'rows': rows, 'symbol': symbol, 'level': level_name, 'kwargs': kwargs,
                    'capture': outer is not None, 'scope': resolve_tail_scope(rows, level_name),
                    'cold_full': _COLD_FULL.get(), 'rebaseline': _RULE_CHANGE_REBASELINE.get(),
                    'prefix': capture.active_completion_selection_prefix(level_name)}
        def compute():
            frontier = {}
            token = None
            if outer is not None:
                sinks = dict(capture._CAPTURE_SINKS.get())
                sinks[str(level_name).upper()] = frontier
                token = capture._CAPTURE_SINKS.set(sinks)
            try:
                entry = function(rows, symbol=symbol, level_name=level_name, **kwargs)
                return entry, frontier
            finally:
                if token is not None:
                    capture._CAPTURE_SINKS.reset(token)
        entry, frontier = runtime.cached('classify:' + str(level_name), identity, compute)
        if outer is not None:
            capture.emit_completion_frontier(level_name, deepcopy(frontier))
        return entry
    return wrapped
