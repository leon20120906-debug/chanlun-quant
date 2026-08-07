from __future__ import annotations

import csv
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _real_prefix() -> tuple[dict, dict, list[dict]]:
    from mt5_sync_support.higher_level import (
        build_l0_to_l4_delivery,
        validate_l0_to_l4_sidepath_bundle,
    )

    fixture_dir = ROOT / "test_data" / "sync_test"
    l0_segments = json.loads(
        (fixture_dir / "_tmp.json").read_text(encoding="utf-8")
    )["segments"]
    # Keep the test directed while retaining enough full history for every
    # MACD lane and the online tail observers.
    official = build_l0_to_l4_delivery(
        l0_segments[:280], symbol="XAUUSD", base_level="1M"
    )
    validation = validate_l0_to_l4_sidepath_bundle(official)
    assert validation["passed"] is True, validation["errors"]
    with (fixture_dir / "EURUSD_1M_klines.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        klines = list(csv.DictReader(handle))
    return official, validation, klines


def test_compact_signal_view_preserves_full_bsp_macd_online_revision_parity() -> None:
    from chan_bsp.bundle import build_official_bsp_event_bundle
    from chan_bsp.macd_input import KlinePrefixView, resolve_prefix_macd_rows
    from mt5_sync_support.higher_level import _compact_signal_bundle

    official, validation, klines = _real_prefix()
    full_rows = KlinePrefixView(klines)
    shared_macd = resolve_prefix_macd_rows(full_rows)

    # The signal path must consume the complete proven-closed prefix, not a
    # shortened MACD warm-up window.
    assert shared_macd.source_count == len(klines)
    assert full_rows[0] is klines[0]
    assert full_rows[-1] is klines[-1]

    full = build_official_bsp_event_bundle(
        bundle=official,
        symbol="XAUUSD",
        base_level="1M",
        klines=full_rows,
        macd_rows=shared_macd,
        contract_validation=validation,
    )
    compact_view = _compact_signal_bundle(official)
    compact = build_official_bsp_event_bundle(
        bundle=compact_view,
        symbol="XAUUSD",
        base_level="1M",
        klines=full_rows,
        macd_rows=shared_macd,
        contract_validation=validation,
        bundle_revision=validation["bundle_revision"],
    )

    assert full["status"] == compact["status"] == "ok"
    assert full == compact
    assert full["input_validation"]["bundle_revision"] == validation[
        "bundle_revision"
    ]
    assert compact["macd_diagnostics"]["status"] == "ok"
    assert compact["macd_diagnostics"]["levels"] == full["macd_diagnostics"][
        "levels"
    ]

    # The compact projection is shallow: large structure maps and rows are
    # shared rather than deep-copied.  Only the minimum L0 analysis report is
    # retained for the prospective-tail gate.
    assert compact_view["levels"] is official["levels"]
    assert compact_view["centers_by_level"] is official["centers_by_level"]
    assert compact_view["manifest"] is official["manifest"]
    assert compact_view["analysis_report"]["levels"][0] is official[
        "analysis_report"
    ]["levels"][0]
    assert len(compact_view["analysis_report"]["levels"]) == 1
