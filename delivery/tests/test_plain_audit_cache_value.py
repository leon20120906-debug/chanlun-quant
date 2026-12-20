"""Exact behavior of the independent auditor's builtin-value validation."""
from __future__ import annotations

import math
import random

import pytest

from chan_recursive_engine.pipeline import final_walk_audit as audit


def _baseline_plain(value, *, json_keys=False):
    """Frozen pre-optimization predicate, including its traversal order."""
    pending = [value]
    visited = set()
    while pending:
        item = pending.pop()
        kind = type(item)
        if item is None or kind in (bool, int, str) or (kind is bytes and not json_keys):
            continue
        if kind is float:
            if not audit.isfinite(item):
                return False
            continue
        if kind not in (dict, list, tuple) and not (kind is frozenset and not json_keys):
            return False
        identity = id(item)
        if identity in visited:
            continue
        visited.add(identity)
        if kind is dict:
            if json_keys and any(
                key is not None and type(key) not in (bool, int, float, str)
                for key in item
            ):
                return False
            pending.extend(item.keys())
            pending.extend(item.values())
        else:
            pending.extend(item)
    return True


def _outcome(fn, value, **kwargs):
    try:
        return ('value', fn(value, **kwargs))
    except Exception as error:
        return ('error', type(error), error.args)


class _IntSubclass(int):
    pass


class _StringSubclass(str):
    pass


class _DictSubclass(dict):
    pass


class _ListSubclass(list):
    pass


@pytest.mark.parametrize('json_keys', [False, True])
@pytest.mark.parametrize('value', [
    None, False, True, 0, 10 ** 5000, 0.0, -0.0, float('nan'),
    float('inf'), -float('inf'), b'opaque', bytearray(b'opaque'),
    memoryview(b'opaque'), frozenset({1, 2}), {1, 2}, object(),
    {'name': 'source', 'confirmed': True, 'prices': [1.0, 2.0]},
    {'name': {'nested': (_IntSubclass(2),)}},
    {None: 'none', 1: 'int', 2.0: 'float'},
    {(1, 'up', True): {'x': [1.0, 2.0]}},
    {frozenset({b'a', 1}): {'x': b'opaque'}},
    {float('nan'): {'x': 1}}, {float('inf'): {'x': 1}},
    {_StringSubclass('x'): 1},
    {'x': _StringSubclass('value')},
    {'x': _DictSubclass(key=1)}, {'x': _ListSubclass([1])},
], ids=lambda value: type(value).__name__)
def test_preserves_builtin_and_unsupported_value_semantics(value, json_keys):
    assert _outcome(audit._plain_independent_graph_cache_value, value, json_keys=json_keys) == _outcome(
        _baseline_plain, value, json_keys=json_keys
    )


@pytest.mark.parametrize('json_keys', [False, True])
def test_preserves_shared_references_and_cycles(json_keys):
    shared = {'price': [0.0, -0.0, 3.0], 'direction': 'up'}
    cycle = {'shared': shared}
    cycle['cycle'] = cycle
    sequence = [shared, shared, cycle]
    sequence.append(sequence)
    root = {'source': sequence, 'lookup': {1: shared}, 'proofs': cycle}
    assert audit._plain_independent_graph_cache_value(root, json_keys=json_keys) is _baseline_plain(
        root, json_keys=json_keys
    )


@pytest.mark.parametrize('json_keys', [False, True])
def test_random_nested_typed_inputs_match_baseline(json_keys):
    rng = random.Random(679042)
    atoms = [None, True, False, 0, -7, 2 ** 100, 0.0, -0.0, 1e-300,
             float('inf'), float('nan'), 'x', b'y', _IntSubclass(3), object()]
    keys = ['name', 'value', 0, None, 2.5, (1, 'up', False), b'key',
            frozenset({1, 2}), _StringSubclass('custom')]

    def build(depth):
        if depth == 0 or rng.random() < .35:
            return rng.choice(atoms)
        kind = rng.randrange(4)
        if kind == 0:
            return {rng.choice(keys): build(depth-1) for _ in range(rng.randrange(6))}
        if kind == 1:
            return tuple(build(depth-1) for _ in range(rng.randrange(6)))
        if kind == 2:
            return [build(depth-1) for _ in range(rng.randrange(6))]
        return frozenset(rng.choice(atoms[:-1]) for _ in range(rng.randrange(6)))

    for _ in range(750):
        value = build(5)
        assert _outcome(audit._plain_independent_graph_cache_value, value, json_keys=json_keys) == _outcome(
            _baseline_plain, value, json_keys=json_keys
        )


@pytest.mark.parametrize('json_keys', [False, True])
def test_float_checks_and_rejection_order_are_unchanged(monkeypatch, json_keys):
    calls = []
    actual_isfinite = math.isfinite

    def traced_isfinite(value):
        calls.append(value.hex())
        return actual_isfinite(value)

    monkeypatch.setattr(audit, 'isfinite', traced_isfinite)
    values = [
        {'a': [2.5, {'x': -0.0, 'y': float('inf')}], 'b': [1.25, 7.75]},
        {2.5: {'x': 1.0}, 'string': [float('nan')]},
        {'x': {'deep': 1.0}, 'y': {4.5: (6.0, 8.0)}},
    ]
    for value in values:
        calls.clear()
        expected = _outcome(_baseline_plain, value, json_keys=json_keys)
        expected_calls = list(calls)
        calls.clear()
        actual = _outcome(audit._plain_independent_graph_cache_value, value, json_keys=json_keys)
        assert actual == expected
        assert calls == expected_calls


@pytest.mark.parametrize('json_keys', [False, True])
def test_unknown_metaclass_comparisons_keep_side_effect_order(json_keys):
    calls = []

    class TrackingMeta(type):
        def __eq__(cls, other):
            calls.append(('type-equality', cls.__name__, getattr(other, '__name__', '?')))
            return other is bool

        __hash__ = type.__hash__

    class Unknown(metaclass=TrackingMeta):
        def __hash__(self):
            calls.append(('object-hash',))
            return 715

    unknown = Unknown()
    # Construct before taking the trace: the validator must not hash keys.
    roots = [{'plain': unknown}, {unknown: {'plain': 1.0}},
             {'first': unknown, 'second': [unknown, {'last': unknown}]}]
    for root in roots:
        calls.clear()
        expected = _outcome(_baseline_plain, root, json_keys=json_keys)
        expected_calls = list(calls)
        calls.clear()
        actual = _outcome(audit._plain_independent_graph_cache_value, root, json_keys=json_keys)
        assert actual == expected
        assert calls == expected_calls


def test_nonboolean_mode_flag_retains_truth_calls_and_mutations():
    def run(fn):
        trace = []
        value = {'safe': {'nested': 2.5}}

        class Flag:
            def __bool__(self):
                trace.append('mode-truth')
                # Source mutation before key validation must still be visible.
                value[(1, 'typed')] = 3
                return True

        return _outcome(fn, value, json_keys=Flag()), trace

    assert run(audit._plain_independent_graph_cache_value) == run(_baseline_plain)
