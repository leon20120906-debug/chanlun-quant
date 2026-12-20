"""Auditor range queries preserve the whole open-role failure witness."""
from copy import deepcopy
import random

import pytest

from chan_recursive_engine.pipeline.l0_role_prefix import V9OpenRolePrefixIndex


def _rows(seed, size=192):
    rng = random.Random(seed)
    prices = [100.0]
    for i in range(size):
        prices.append(prices[-1] + (1 if i % 2 == 0 else -1) * rng.uniform(0.5, 8))
    return [dict(idx=301+i, p1=a, p2=b, low=min(a, b)-rng.random(),
                 high=max(a, b)+rng.random(), direction='up' if b>a else 'down',
                 is_sure=True)
            for i, (a, b) in enumerate(zip(prices, prices[1:]))]


@pytest.mark.parametrize('variant', ['normal', 'mirror', 'unsure', 'same_direction', 'touching'])
def test_shared_auditor_role_index_matches_fresh_complete_suffixes(variant):
    rows = _rows(7331)
    if variant == 'mirror':
        for row in rows:
            row['p1'], row['p2'] = -row['p1'], -row['p2']
            row['low'], row['high'] = -row['high'], -row['low']
            row['direction'] = 'down' if row['direction'] == 'up' else 'up'
    elif variant == 'unsure':
        rows[77]['is_sure'] = False
        rows[-1]['is_sure'] = False
    elif variant == 'same_direction':
        rows[72]['direction'] = rows[73]['direction']
    elif variant == 'touching':
        for i, row in enumerate(rows):
            row['p1'], row['p2'] = (0.0, 1.0) if i % 2 == 0 else (1.0, 0.0)
            row['low'], row['high'] = 0.0, 1.0
    before = deepcopy(rows)
    shared = V9OpenRolePrefixIndex(rows, preserve_non_extreme_front_members=True)
    ranges = [(start, len(rows)-1) for start in range(len(rows))]
    ranges += [(start, start+31) for start in range(0, len(rows)-31, 3)]
    random.Random(8294).shuffle(ranges)
    for start, end in ranges:
        expected = V9OpenRolePrefixIndex(
            rows[start:end+1], preserve_non_extreme_front_members=True,
        ).witness()
        assert shared.witness(start, end) == expected
    assert rows == before


def test_auditor_index_keeps_long_center_and_noncontiguous_source_identities():
    rows = _rows(62, size=165)
    for i, row in enumerate(rows):
        row['idx'] = 500 + 3*i
        row['low'], row['high'] = min(row['low'], 95.0), max(row['high'], 105.0)
    shared = V9OpenRolePrefixIndex(rows, preserve_non_extreme_front_members=True)
    for start in range(0, len(rows), 2):
        assert shared.witness(start, len(rows)-1) == V9OpenRolePrefixIndex(
            rows[start:], preserve_non_extreme_front_members=True,
        ).witness()


def _actual_terminal_gate(rows):
    """Isolate the real nested callback without rebuilding unrelated graphs."""
    import ast
    from pathlib import Path
    from chan_recursive_engine.pipeline import final_walk_audit as audit
    from chan_recursive_engine.pipeline.l0_rule_policy import resolve_endpoint_rule_profile

    source_path = Path(audit.__file__)
    tree = ast.parse(source_path.read_text())
    outer = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name == '_compute_v27_completion_audit_replay')
    namespace = dict(vars(audit))
    for node in outer.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            exec(compile(ast.Module(body=[node], type_ignores=[]), str(source_path), 'exec'), namespace)
    first = next(i for i, node in enumerate(outer.body)
                 if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                 and node.target.id == 'terminal_pending_cache')
    last = next(i for i, node in enumerate(outer.body)
                if isinstance(node, ast.FunctionDef) and node.name == 'terminal_pending_allowed')
    args = ('replay_rows, third_bsp_context, segment_by_idx, proof_cache, '
            'endpoint_policy, rule_profile, unconfirmed_prefix')
    factory = ast.parse('def make_gate(' + args + '):\n    pass\n').body[0]
    factory.body = outer.body[first:last+1] + [ast.Return(ast.Name('terminal_pending_allowed', ast.Load()))]
    program = ast.fix_missing_locations(ast.Module(body=[factory], type_ignores=[]))
    exec(compile(program, str(source_path), 'exec'), namespace)
    context = audit.L0ThirdBspContext(rows, protect_origin_prefix=True)
    prefix = [0]
    for row in rows:
        prefix.append(prefix[-1] + int(row.get('is_sure') is False))
    return namespace['make_gate'](
        rows, context, {row['idx']: row for row in rows}, None,
        'legacy_compatible', resolve_endpoint_rule_profile('legacy_compatible'), prefix)


@pytest.mark.parametrize('outside_prefix_field', ['empty_direction', 'bridge_metadata'])
def test_noncanonical_prefix_outside_tail_keeps_literal_gate_fallback(monkeypatch, outside_prefix_field):
    monkeypatch.setenv('CHAN_L0_RULESET', 'ver9')
    monkeypatch.setenv('CHAN_L0_ENDPOINT_POLICY', 'legacy_compatible')
    rows = [dict(idx=i+1, p1=float(i % 2), p2=float((i+1) % 2),
                 low=0.0, high=1.0, direction='up' if i % 2 == 0 else 'down',
                 is_sure=True) for i in range(256)]
    if outside_prefix_field == 'empty_direction':
        class UnexpectedDirection:
            def __str__(self):
                raise AssertionError('source outside this tail must not be coerced')
        rows[0]['direction'] = ''
        rows[0]['dir'] = UnexpectedDirection()
    else:
        # A valid geometric prefix includes a failed-breakout-return pair.
        # Its malformed declaration is outside the requested physical suffix.
        prefix_geometry = [
            (0.0, 1.0, 0.0, 1.0), (1.0, -2.0, -2.0, 1.0),
            (-2.0, -1.0, -2.0, 1.0), (-1.0, -1.5, -1.5, -1.0),
            (-1.5, 0.5, -1.5, 0.5), (0.5, 0.0, 0.0, 0.5),
        ]
        for row, (p1, p2, low, high) in zip(rows, prefix_geometry):
            row.update(p1=p1, p2=p2, low=low, high=high)
        rows[3]['_v60_observation_explicit_source_fields'] = 42
    # The preceding 128 rows never enter the old literal tail constructor.
    gate = _actual_terminal_gate(rows)
    assert gate(128) is True
    assert gate(128) is True
