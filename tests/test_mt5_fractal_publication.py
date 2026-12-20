from __future__ import annotations

import copy
import json
import math
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
DELIVERY_SRC = REPO_ROOT / "delivery" / "src"
RUST_SRC = REPO_ROOT / "rust_core" / "src"
for source in (DELIVERY_SRC, RUST_SRC):
    while str(source) in sys.path:
        sys.path.remove(str(source))
    sys.path.insert(0, str(source))

from mt5_sync_support.fractal_publication import (
    build_fractal_bsp_display,
    stage_fractal_bsp_display,
    validate_fractal_bsp_display,
)
from mt5_sync_support.sidepath_transaction import create_transaction_group


GENERATION = "sha256:" + "1" * 64


def _markers() -> list[dict]:
    return [
        {
            "event_id": "fractal-buy-1",
            "bsp_code": "1B",
            "side": "buy",
            "target_level": "L1",
            "signal_time": "2026.10.20 10:10:00",
            "signal_price": 14.8,
            "event_time": "2026.10.20 10:05:00",
            "event_price": 14.73,
            "fractal_confirmation_time": "2026.10.20 10:10:00",
            "evidence_confirmation_time": "2026.10.20 10:10:00",
            "confirmation_time": "2026.10.20 10:10:00",
            "state": "TRIGGERED",
        },
        {
            "event_id": "fractal-sell-1",
            "bsp_code": "1S",
            "side": "sell",
            "target_level": "L1",
            "signal_time": "2026.10.20 10:25:00",
            "signal_price": 15.2,
            "event_time": "2026.10.20 10:20:00",
            "event_price": 15.3,
            "fractal_confirmation_time": "2026.10.20 10:25:00",
            "evidence_confirmation_time": "2026.10.20 10:25:00",
            "confirmation_time": "2026.10.20 10:25:00",
            "state": "TRIGGERED",
        },
    ]


def _display() -> dict:
    return build_fractal_bsp_display(
        markers=_markers(),
        symbol="XAUUSD",
        base_level="1M",
        source_generation_revision=GENERATION,
    )


def test_safe_empty_placeholder_is_generation_bound() -> None:
    display = build_fractal_bsp_display(
        status="unavailable",
        reason="fractal_signal_payload_not_provided",
        symbol="XAUUSD",
        base_level="1M",
        source_generation_revision=GENERATION,
    )

    assert display["status"] == "unavailable"
    assert display["markers"] == []
    assert display["near_markers"] == []
    assert display["target_level"] == "L1"
    assert display["analysis_path"] == "v70_right_edge_live_bsp"
    assert display["source_generation_revision"] == GENERATION
    assert display["execution_allowed"] is False
    assert display["formal_bsp"] is True
    assert display["formal_completion"] is False
    assert validate_fractal_bsp_display(
        display,
        GENERATION,
        expected_symbol="XAUUSD",
        expected_base_level="1M",
    ) == []


def test_stage_publishes_actual_1b_1s_markers_in_active_group_without_trading_files(
    tmp_path: Path,
) -> None:
    mt5_dir = tmp_path / "mt5"
    group = create_transaction_group(mt5_dir, stub="XAUUSD_1M")
    journal: dict = {"transaction_group": group, "transactions": []}
    display = _display()

    destination = stage_fractal_bsp_display(
        display=display,
        mt5_dir=mt5_dir,
        stub="XAUUSD_1M",
        publication_journal=journal,
        source_generation_revision=GENERATION,
        symbol="XAUUSD",
        base_level="1M",
    )

    assert destination == mt5_dir / "XAUUSD_1M_fractal_bsp.json"
    assert destination.is_file()
    retired = json.loads((mt5_dir / "XAUUSD_1M_bsp_chart.json").read_text(encoding="utf-8"))
    assert retired["status"] == "unavailable"
    assert retired["history"] == retired["predictions"] == []
    assert [(row["bsp_code"], row["side"]) for row in display["markers"]] == [
        ("1B", "buy"),
        ("1S", "sell"),
    ]
    assert len(journal["transactions"]) == 1
    transaction = journal["transactions"][0]["canonical_transaction"]
    assert transaction.committed is True
    assert {Path(row["destination"]).name for row in transaction.entries} == {
        "XAUUSD_1M_fractal_bsp.json", "XAUUSD_1M_bsp_chart.json"
    }
    assert not (mt5_dir / "XAUUSD_1M_bsp_live.json").exists()
    assert not (mt5_dir / "XAUUSD_1M_ea_signal.json").exists()


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda payload: payload.update({"schema_version": "wrong"}), "schema_version"),
        (lambda payload: payload.update({"execution_allowed": True}), "execution_allowed"),
        (lambda payload: payload.update({"formal_completion": True}), "formal_completion"),
        (lambda payload: payload.update({"target_level": "L0"}), "target_level"),
        (lambda payload: payload.update({"revision": "sha256:" + "0" * 64}), "revision"),
        (
            lambda payload: payload.update(
                {"source_generation_revision": "sha256:" + "0" * 64}
            ),
            "source_generation_revision",
        ),
        (lambda payload: payload["markers"][0].update({"side": "sell"}), "side"),
        (
            lambda payload: payload["markers"][0].update({"signal_price": math.inf}),
            "signal_price",
        ),
        (
            lambda payload: payload["markers"][0].update({"formal_completion": True}),
            "formal_completion",
        ),
    ],
)
def test_invalid_display_contract_is_rejected_before_transaction_registration(
    tmp_path: Path, mutate, expected: str
) -> None:
    display = copy.deepcopy(_display())
    mutate(display)
    journal: dict = {
        "transaction_group": create_transaction_group(
            tmp_path / "mt5", stub="XAUUSD_1M"
        ),
        "transactions": [],
    }

    errors = validate_fractal_bsp_display(
        display,
        GENERATION,
        expected_symbol="XAUUSD",
        expected_base_level="1M",
    )
    assert any(expected in error for error in errors)
    with pytest.raises(ValueError, match="invalid MT5 fractal BSP display"):
        stage_fractal_bsp_display(
            display=display,
            mt5_dir=tmp_path / "mt5",
            stub="XAUUSD_1M",
            publication_journal=journal,
            source_generation_revision=GENERATION,
            symbol="XAUUSD",
            base_level="1M",
        )
    assert journal["transactions"] == []
    assert not (tmp_path / "mt5" / "XAUUSD_1M_fractal_bsp.json").exists()


def test_watch_replay_and_reversed_times_are_not_formal_markers() -> None:
    display = copy.deepcopy(_display())
    marker = display["markers"][0]
    marker["state"] = "WATCH"
    marker["replay_only"] = True
    marker["fractal_confirmation_time"] = "2026.10.20 10:15:00"
    marker["signal_time"] = "2026.10.20 10:10:00"

    errors = validate_fractal_bsp_display(
        display,
        GENERATION,
        expected_symbol="XAUUSD",
        expected_base_level="1M",
    )
    assert any("state must be TRIGGERED" in error for error in errors)
    assert any("replay_only" in error for error in errors)
    assert any("event_time <=" in error for error in errors)


def test_near_marker_is_explicitly_nonformal_and_separate() -> None:
    display = build_fractal_bsp_display(
        near_markers=[{
            "event_id": "near-buy-1", "bsp_code": "2B", "side": "buy",
            "target_level": "L1", "event_time": "2026.10.20 10:20:00",
            "event_price": 14.75, "formal_bsp": False, "state": "NEAR",
            "missing_confirmation": ["endpoint_fractal_confirmation"],
        }],
        symbol="XAUUSD", base_level="1M",
        source_generation_revision=GENERATION,
    )
    assert display["markers"] == []
    assert display["near_markers"][0]["formal_bsp"] is False
    assert validate_fractal_bsp_display(display, GENERATION) == []


@pytest.mark.parametrize("symbol", ["美国原油 - 现货.", "天然气 - 现货.", "中国A50指数 Micro", "XAUUSD"])
def test_cycle_validator_uses_generation_identity_and_keeps_stub_binding(monkeypatch, symbol):
    import importlib.util
    from mt5_sync_support.naming import build_symbol_level_stub

    spec = importlib.util.spec_from_file_location(
        "cycle_fractal_contract", REPO_ROOT / "rust_core/scripts/validate_mt5_json_contracts.py"
    )
    validator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validator)
    stub = build_symbol_level_stub(symbol, "1M")
    generation = dict(symbol=symbol, base_level="1M", revision=GENERATION)
    display = build_fractal_bsp_display(
        symbol=symbol, base_level="1M", source_generation_revision=GENERATION,
    )
    monkeypatch.setattr(validator, "validate_mt5_output_contract", lambda *a, **kw: (
        [], {"stubs": {stub: {"statuses": {}}}}
    ))
    monkeypatch.setattr(validator, "_load_json", lambda path:
                        copy.deepcopy(generation if path.name.endswith("_generation.json") else display))
    assert validator.validate(Path("."), [stub])[0] == []

    # A correctly rehashed marker for a different symbol must still fail.
    display = build_fractal_bsp_display(
        symbol="OTHER", base_level="1M", source_generation_revision=GENERATION,
    )
    assert any("symbol does not match" in error for error in validator.validate(Path("."), [stub])[0])
    # Matching the wrong generation cannot bypass the filename binding.
    generation["symbol"] = "OTHER"
    assert any("identity does not match publication stub" in error
               for error in validator.validate(Path("."), [stub])[0])
    generation.pop("symbol")
    assert any("generation symbol/base_level" in error
               for error in validator.validate(Path("."), [stub])[0])
