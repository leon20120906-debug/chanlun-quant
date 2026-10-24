from copy import deepcopy
from test_stock_fractal_bsp import _proofs
from a_share_scanner import internal_trend_proof as proof_api


def test_single_center_return_proof_is_explicit_and_does_not_lower_first_gate():
    _outer, original = _proofs('down')
    proof = deepcopy(original)
    proof['comparison_mode'] = 'single_center_consolidation'
    proof['centers'] = [{**proof['centers'][-1], 'segment_indices': [2,3,4],
                         'core_segment_indices': [2,3,4]}]
    proof['role_evidence']['centers'] = deepcopy(proof['centers'])
    proof['role_evidence']['segment_roles'] = [
        {'relative_offset': i, 'role': role}
        for i, role in enumerate(['connector','center_member','center_member','center_member','leave'])]
    proof['role_evidence']['candidate_selection']['entry_relative_offsets'] = [0]
    proof['proof_revision'] = proof_api.internal_front_proof_revision(proof)
    assert not proof_api.internal_front_proof_verified(proof, expected_direction='down')
    assert proof_api.internal_front_proof_verified(
        proof, expected_direction='down', allow_single_center=True)
    proof['full_front_candidate']['third_bsp_boundary_violations'] = ['conflict']
    proof['proof_revision'] = proof_api.internal_front_proof_revision(proof)
    assert not proof_api.internal_front_proof_verified(
        proof, expected_direction='down', allow_single_center=True)

def test_first_class_anchor_survives_display_withdrawal_and_rejects_epoch_or_price_break(monkeypatch):
    from test_stock_fractal_signal_integration import _fixture, _patch_producer
    from a_share_scanner import l0_signal_state
    bundle, rows, raw = _fixture()
    _patch_producer(monkeypatch, raw)
    raw['confirmation_time'] = rows[-1]['closed_at']
    first, _ = l0_signal_state.reconcile_confirmed_signal_state(
        {}, [raw], rows=rows, signal_revision='same-rule', strategy_revision='same-strategy',
        observed_at='first', replay=True)
    assert raw['event_id'] in first['first_class_history']
    rows.append({**rows[-1], 'time':'2026-10-09 10:00:00', 'closed_at':'2026-10-09 10:00:00'})
    second, _ = l0_signal_state.reconcile_confirmed_signal_state(
        first, [], rows=rows, signal_revision='same-rule', strategy_revision='same-strategy',
        observed_at='later', replay=True)
    assert second['records'][raw['event_id']]['state'] == 'WITHDRAWN'
    repeated, annotations = l0_signal_state.reconcile_confirmed_signal_state(
        second, [raw], rows=rows, signal_revision='same-rule', strategy_revision='same-strategy',
        observed_at='repeated', replay=True)
    assert repeated['records'][raw['event_id']]['state'] == 'WITHDRAWN'
    assert repeated['records'][raw['event_id']]['first_observed_market_time'] == raw['confirmation_time']
    assert raw['event_id'] not in annotations
    options = dict(rows=rows, signal_revision='same-rule', strategy_revision='same-strategy', replay=True)
    anchors = l0_signal_state.first_class_anchors_for_prefix(second, **options)
    assert len(anchors) == 1
    assert anchors[0]['first_signal_time'] == raw['confirmation_time']
    assert anchors[0]['anchor_source_prefix_verified'] is True
    assert not l0_signal_state.first_class_anchors_for_prefix(
        second, **{**options, 'signal_revision':'different-rule'})
    broken_rows = [*rows, {**rows[-1], 'time':'2026-10-09 10:05:00',
                          'closed_at':'2026-10-09 10:05:00', 'low':89}]
    assert not l0_signal_state.first_class_anchors_for_prefix(second, **{**options, 'rows':broken_rows})

def test_followup_state_keeps_its_structural_invalidation_boundary(monkeypatch):
    from test_stock_fractal_signal_integration import _fixture, _patch_producer
    from a_share_scanner import l0_signal_state
    from mt5_sync_support.fractal_bsp import _price_breach_time
    _bundle, rows, raw = _fixture()
    _patch_producer(monkeypatch, raw)
    raw.update(bsp_code='3B', bsp_family='third', event_price=90,
               invalidation={'price':85, 'operator':'<'})
    first, _ = l0_signal_state.reconcile_confirmed_signal_state(
        {}, [raw], rows=rows, signal_revision='same-rule', strategy_revision='same-strategy',
        observed_at='first')
    rows.append({**rows[-1], 'time':'2026-10-09 10:00:00', 'closed_at':'2026-10-09 10:00:00', 'low':89})
    second, _ = l0_signal_state.reconcile_confirmed_signal_state(
        first, [], rows=rows, signal_revision='same-rule', strategy_revision='same-strategy', observed_at='later')
    record = second['records'][raw['event_id']]
    assert record['invalidation']['price'] == 85
    assert record['state'] == 'WITHDRAWN'
    assert _price_breach_time(record, rows) is None
    rows.append({**rows[-1], 'time':'2026-10-09 10:05:00', 'closed_at':'2026-10-09 10:05:00', 'low':84})
    assert _price_breach_time(record, rows) == rows[-1]['closed_at']
