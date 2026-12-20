from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / 'rust_core/src', ROOT / 'delivery/src'):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))



def test_new_signal_revision_invalidates_old_signal_receipt_without_structure_rewrite(monkeypatch):
    from mt5_sync_support import higher_level
    from chan_bsp.live_generator.common import RULES_REVISION as BSP_RULES_REVISION
    monkeypatch.setattr(higher_level, '_fractal_signal_revision', lambda: 'new-fractal', raising=False)
    receipt = {'bsp_rules_revision': BSP_RULES_REVISION,
               'live_internal_rules_revision': 'old-live'}
    assert higher_level._bsp_receipt_rules_are_current(receipt) is False
    receipt['fractal_signal_revision'] = 'new-fractal'
    assert higher_level._bsp_receipt_rules_are_current(receipt) is False
    receipt['bsp_analysis_path'] = higher_level.MT5_L1_ANALYSIS_PATH
    assert higher_level._bsp_receipt_rules_are_current(receipt) is True
    receipt['signal_evidence_pending'] = True
    assert higher_level._bsp_receipt_rules_are_current(receipt) is False

