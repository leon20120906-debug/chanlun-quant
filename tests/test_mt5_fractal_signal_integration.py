from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / 'rust_core/src', ROOT / 'delivery/src'):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


def test_mt5_actual_fractal_signal_is_in_formal_payload_not_watch(monkeypatch):
    from mt5_sync_support import higher_level
    from chan_bsp import bundle as bsp_bundle

    bundle = {'analysis_report': {'levels': []}}
    previous = {'previous': True}
    actual = {'event_id': 'real-point', 'bsp_code': '1B', 'signal_confirmed': True,
              'formal_bsp': True, 'formal_completion': False, 'signal_price': 14.8}
    result = {'events': [actual], 'state': {'retained_first_time': True},
              'display': {'schema_version': 'mt5_fractal_bsp_v1', 'markers': []},
              'diagnostics': {}}
    monkeypatch.setattr(higher_level, 'validate_l0_to_l4_sidepath_bundle', lambda _: {'passed': True})
    monkeypatch.setattr(bsp_bundle, 'build_official_bsp_event_bundle', lambda **_: {
        'status': 'ok', 'events': [], 'triggered_events': [], 'prospective_tail_setups': []})
    calls = []
    def produce(**kwargs):
        calls.append(kwargs)
        return result
    monkeypatch.setattr(higher_level, '_build_mt5_fractal_signals', produce, raising=False)
    output = higher_level.build_sidepath_signal_payloads(
        bundle, symbol='EURUSD', base_level='1M', klines=[], terminal_source={},
        l0_segments=[{'idx': 1}], fractal_previous_state=previous,
    )
    assert calls[0]['bundle'] is bundle
    assert calls[0]['previous_state'] is previous
    assert calls[0]['expire_minutes'] == 30
    assert output['bsp_events']['fractal_bsp_signals'] == [actual]
    assert output['fractal_bsp'] == result
    assert output['bsp_events']['prospective_tail_setups'] == []


def test_new_signal_revision_invalidates_old_signal_receipt_without_structure_rewrite(monkeypatch):
    from mt5_sync_support import higher_level
    from chan_bsp.events import BSP_RULES_REVISION
    monkeypatch.setattr(higher_level, '_live_internal_revision', lambda: 'old-live')
    monkeypatch.setattr(higher_level, '_fractal_signal_revision', lambda: 'new-fractal', raising=False)
    receipt = {'bsp_rules_revision': BSP_RULES_REVISION,
               'live_internal_rules_revision': 'old-live'}
    assert higher_level._bsp_receipt_rules_are_current(receipt) is False
    receipt['fractal_signal_revision'] = 'new-fractal'
    assert higher_level._bsp_receipt_rules_are_current(receipt) is True

def test_stock_signal_builder_does_not_enter_mt5_native_adapter(monkeypatch):
    from mt5_sync_support import higher_level
    from chan_bsp import bundle as bsp_bundle
    monkeypatch.setattr(higher_level, 'validate_l0_to_l4_sidepath_bundle', lambda _: {'passed': True})
    monkeypatch.setattr(bsp_bundle, 'build_official_bsp_event_bundle', lambda **_: {
        'status': 'ok', 'events': [], 'triggered_events': []})
    def wrong_market(**_kwargs):
        raise AssertionError('end-labelled stock data entered MT5 native adapter')
    monkeypatch.setattr(higher_level, '_build_mt5_fractal_signals', wrong_market)
    output = higher_level.build_sidepath_signal_payloads(
        {'analysis_report': {'levels': []}}, symbol='sh.600000', base_level='5M',
        klines=[], _include_mt5_fractal_signals=False)
    assert output['bsp_events']['status'] == 'ok'
    assert output['fractal_bsp'] == {}
