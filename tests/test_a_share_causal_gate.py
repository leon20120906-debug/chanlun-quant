from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths
add_project_paths()

from a_share_scanner.causal import CausalObserver, daily_snapshot_causal_gate  # noqa: E402


def test_causal_observer_defaults_to_blocked_and_never_backfills(tmp_path: Path) -> None:
    observer = CausalObserver(symbol="sh.600000", state_root=tmp_path)
    result = observer.observe(event_bundle={"events": []}, clock={})
    assert result["publishable"] is False
    assert result["confirmed"] == []
    gate = daily_snapshot_causal_gate({"causal_observer_capability": "disabled"})
    assert gate["publishable"] is False
