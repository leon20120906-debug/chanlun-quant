"""The faster typed gate must preserve rejection, aliases and legacy callbacks."""
from __future__ import annotations

import math
import random

import pytest

from chan_recursive_engine.pipeline import final_walk_audit as audit


def _cycle():
    value = {"items": []}
    value["items"].append(value)
    return value


@pytest.mark.parametrize("make,expected", [
    (lambda: None, True),
    (lambda: [True, 2, "x", b"x", 1.25], True),
    (lambda: {("x", 2): frozenset((1, "v")), 4: [None]}, True),
    (_cycle, True),
    (lambda: {"nested": [[float("nan")]]}, False),
    (lambda: {float("inf"): "value"}, False),
    (lambda: [float("-inf")], False),
    (lambda: {"v": {1, 2}}, False),
    (lambda: [complex(1, 2)], False),
    (lambda: bytearray(b"value"), False),
    (lambda: memoryview(b"value"), False),
])
@pytest.mark.parametrize("json_keys", [False, True])
def test_known_shapes_keep_exact_typed_gate(make, expected, json_keys):
    value = make()
    before = audit._plain_independent_graph_cache_value_legacy(value, json_keys=json_keys)
    after = audit._plain_independent_graph_cache_value(value, json_keys=json_keys)
    assert after is before
    if not json_keys:
        assert after is expected


def test_random_nested_aliases_match_original_gate():
    randomizer = random.Random(26012026)
    pool = [None, False, True, 0, 1, -2, "value", b"x", 1.5,
            float("nan"), float("inf"), frozenset((1, "a"))]
    for _ in range(500):
        values = [randomizer.choice(pool) for _ in range(randomizer.randrange(5))]
        choice = randomizer.randrange(3)
        value = values if choice == 0 else tuple(values) if choice == 1 else {
            str(i): item for i, item in enumerate(values)}
        assert audit._plain_independent_graph_cache_value(value) is (
            audit._plain_independent_graph_cache_value_legacy(value))
        pool.append(value)


def test_custom_mapping_subclass_is_rejected_without_reading_it():
    class NoReadDict(dict):
        def items(self):
            raise AssertionError("custom items must not run")

        def values(self):
            raise AssertionError("custom values must not run")

        def __iter__(self):
            raise AssertionError("custom iterator must not run")

    value = {"nested": NoReadDict(x=1)}
    assert audit._plain_independent_graph_cache_value(value) is False


@pytest.mark.parametrize("nan_first", [False, True])
def test_unknown_metaclass_replays_original_callback_order(nan_first):
    def run(check):
        calls = []

        class Meta(type):
            def __eq__(cls, other):
                calls.append(getattr(other, "__name__", repr(other)))
                return False

            __hash__ = type.__hash__

        class Strange(metaclass=Meta):
            pass

        value = [float("nan"), Strange()]
        if not nan_first:
            value.reverse()
        return check(value), calls

    assert run(audit._plain_independent_graph_cache_value) == run(
        audit._plain_independent_graph_cache_value_legacy)


def test_non_bool_flag_preserves_truth_calls_and_order():
    def run(check):
        calls = []

        class Flag:
            def __bool__(self):
                calls.append("bool")
                return False

        value = [{"a": b"x"}, {(1, "s"): [0.0]}, frozenset((1, 2))]
        return check(value, json_keys=Flag()), calls

    assert run(audit._plain_independent_graph_cache_value) == run(
        audit._plain_independent_graph_cache_value_legacy)


def test_replaced_finite_helper_uses_original_order(monkeypatch):
    def run(check):
        calls = []

        def finite(value):
            calls.append(value)
            return value != 2.0

        monkeypatch.setattr(audit, "isfinite", finite)
        return check([1.0, 2.0, 3.0]), calls

    assert run(audit._plain_independent_graph_cache_value) == run(
        audit._plain_independent_graph_cache_value_legacy)


def test_alias_mutation_is_rechecked_on_next_call():
    shared = {"price": 1.0}
    value = [shared, shared, {"also": shared}]
    assert audit._plain_independent_graph_cache_value(value) is True
    shared["price"] = float("nan")
    assert audit._plain_independent_graph_cache_value(value) is False
    shared["price"] = 2.0
    assert audit._plain_independent_graph_cache_value(value) is True


def test_unknown_buffer_provider_is_not_invoked():
    class Buffer:
        def __buffer__(self, flags):
            raise AssertionError("typed validation must not request a user buffer")

    assert audit._plain_independent_graph_cache_value([Buffer()]) is False
