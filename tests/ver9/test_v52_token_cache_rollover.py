"""A bounded token cache may forget work, but never changes path ordering."""
from __future__ import annotations

import random

import pytest

from chan_recursive_engine.pipeline import l0_whole_priority as whole


def tokens(node):
    values = []
    while node.head is not None:
        values.append(node.head)
        node = node.tail
    return tuple(values)


def sign(left, right):
    return -1 if left < right else 1 if left > right else 0


def test_default_capacity_rolls_forward_without_recycling_node_identity():
    context = whole._V52NativeTokenContext([{"p2": 1.0}])
    first_head = (0, 0, 0, 1.0, -1)
    first = context.make_node(first_head, context.empty)
    capacity = whole.V52_NATIVE_TOKEN_CACHE_LIMIT
    for index in range(1, capacity + 33):
        node = context.make_node((0, index, 0, float(index), -index), context.empty)
        assert node.uid == index + 1
        assert whole._v52_compare_native_token_nodes(context, first, node) == -1
    assert len(context.interner) == capacity
    assert len(context.token_pair_memo) == capacity
    assert (first_head, context.empty.uid) not in context.interner
    newest_pair = (first.uid, node.uid)
    assert newest_pair in context.token_pair_memo
    recreated = context.make_node(first_head, context.empty)
    assert recreated.uid > node.uid > first.uid
    assert recreated is not first
    assert whole._v52_compare_native_token_nodes(context, first, recreated) == 0
    assert tokens(first) == tokens(recreated)
    assert len(context.interner) <= capacity
    assert len(context.token_pair_memo) <= capacity


@pytest.mark.parametrize("capacity", [0, 1, 7, 31])
def test_evicted_long_chains_compare_identically_to_materialized_tokens(monkeypatch, capacity):
    monkeypatch.setattr(whole, "V52_NATIVE_TOKEN_CACHE_LIMIT", capacity)
    context = whole._V52NativeTokenContext([{"p2": 1.0}])
    randomizer = random.Random(69052)
    nodes = [context.empty]
    for index in range(800):
        tail = nodes[randomizer.randrange(len(nodes))]
        head = (index % 3, index % 13, index % 2,
                float(randomizer.randrange(5)), -index % 17)
        nodes.append(context.make_node(head, tail))
        # Reinsertion can create a new uid for the same token sequence.
        if index % 11 == 0:
            nodes.append(context.make_node(head, tail))
        for _ in range(3):
            left, right = randomizer.choice(nodes), randomizer.choice(nodes)
            assert whole._v52_compare_native_token_nodes(
                context, left, right) == sign(tokens(left), tokens(right))
    assert len(context.interner) <= capacity
    assert len(context.token_pair_memo) <= capacity


def path(context, boundaries, origin, penalty, direction_offset):
    value = whole._v52_native_path_alternative(
        context, head_edge=None, head_direction="", head_kind="", suffix=None,
        origin_nonextreme_count=0, endpoint_penalty=0, raw_pending_count=0,
        terminal_start=len(context.domain), terminal_kind="",
    )
    for number in range(len(boundaries) - 2, -1, -1):
        value = whole._v52_native_path_alternative(
            context,
            head_edge=(boundaries[number], boundaries[number + 1], True),
            head_direction="up" if (number + direction_offset) % 2 == 0 else "down",
            head_kind="complete", suffix=value,
            origin_nonextreme_count=origin, endpoint_penalty=penalty,
            raw_pending_count=0, terminal_start=len(context.domain), terminal_kind="",
        )
    return value


def test_rollover_preserves_whole_path_ranking_and_stable_ties(monkeypatch):
    monkeypatch.setattr(whole, "V52_NATIVE_TOKEN_CACHE_LIMIT", 17)
    randomizer = random.Random(69053)
    domain = [{"p2": float(randomizer.randrange(20))} for _ in range(80)]
    context = whole._V52NativeTokenContext(domain)
    for _ in range(100):
        values = []
        for _ in range(18):
            boundaries = [0]
            while boundaries[-1] < len(domain):
                boundaries.append(min(len(domain), boundaries[-1] + randomizer.randrange(1, 10)))
            origin = randomizer.randrange(2)
            penalty = randomizer.randrange(4)
            direction_offset = randomizer.randrange(2)
            first = path(context, boundaries, origin, penalty, direction_offset)
            values.append(first)
            values.append(path(context, boundaries, origin, penalty, direction_offset))
        expected = whole._v52_rank_path_alternatives(values, domain=domain)
        actual = whole._v52_rank_path_alternatives(
            values, domain=domain, _native_token_context=context)
        assert len(expected) == len(actual)
        assert all(left is right for left, right in zip(expected, actual))
        assert len(context.interner) <= 17
        assert len(context.token_pair_memo) <= 17
