from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from chan_recursive_engine.analysis import json_builders
from chan_recursive_engine.analysis.json_builders import (
    build_bsp_flow_export_payload,
    build_ea_signal_export_payload,
    build_mt5_display_payload,
    build_stock_signals_payload,
)
from chan_recursive_engine.analysis.json_writer import (
    build_display_payloads_for_export,
    write_mt5_symbol_level_exports,
)

DRAWING_TOP_LEVEL_KEYS = {"revision", "combined_date", "segment_count", "segments"}
DRAWING_SEGMENT_KEYS = {"name", "t1", "p1", "t2", "p2", "color", "is_sure"}
REVISION_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def _parse_contract_time(value: str) -> datetime:
    for fmt in ("%Y.%m.%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    raise AssertionError(f"invalid contract time: {value!r}")


def _assert_drawing_payload_contract(payload: dict[str, Any]) -> None:
    assert set(payload) == DRAWING_TOP_LEVEL_KEYS
    assert isinstance(payload["revision"], str)
    assert REVISION_RE.match(payload["revision"])
    assert isinstance(payload["combined_date"], str)
    _parse_contract_time(payload["combined_date"])
    assert isinstance(payload["segment_count"], int)
    assert isinstance(payload["segments"], list)
    assert payload["segment_count"] == len(payload["segments"])
    for segment in payload["segments"]:
        assert set(segment) == DRAWING_SEGMENT_KEYS
        assert isinstance(segment["name"], str)
        assert isinstance(segment["t1"], str)
        assert isinstance(segment["t2"], str)
        _parse_contract_time(segment["t1"])
        _parse_contract_time(segment["t2"])
        assert isinstance(segment["p1"], (int, float))
        assert isinstance(segment["p2"], (int, float))
        assert isinstance(segment["color"], str)
        assert isinstance(segment["is_sure"], bool)


def _sample_segments() -> dict[str, list[dict[str, Any]]]:
    return {
        "L0": [
            {"t1": "2026-05-27 09:30:00", "p1": 1.10, "t2": "2026-05-27 09:31:00", "p2": 1.12, "is_sure": True},
            {"t1": "2026-05-27 09:31:00", "p1": 1.12, "t2": "2026-05-27 09:32:00", "p2": 1.09, "is_sure": False},
            {"t1": "2026-05-27 09:32:00", "p1": 1.09, "t2": "2026-05-27 09:33:00", "p2": 1.13, "is_sure": True},
        ],
        "L1": [
            {"t1": "2026-05-27 09:30:00", "p1": 1.10, "t2": "2026-05-27 09:32:00", "p2": 1.09, "is_sure": True},
            {"t1": "2026-05-27 09:32:00", "p1": 1.09, "t2": "2026-05-27 09:33:00", "p2": 1.13, "is_sure": True},
        ],
        "L2": [
            {"t1": "2026-05-27 09:30:00", "p1": 1.10, "t2": "2026-05-27 09:33:00", "p2": 1.13, "is_sure": True},
        ],
    }


def _sample_klines() -> list[dict[str, Any]]:
    return [
        {"time": "2026-05-27 09:30:00", "open": 1.10, "high": 1.13, "low": 1.09, "close": 1.12, "volume": 100},
        {"time": "2026-05-27 09:31:00", "open": 1.12, "high": 1.14, "low": 1.08, "close": 1.09, "volume": 120},
        {"time": "2026-05-27 09:32:00", "open": 1.09, "high": 1.15, "low": 1.07, "close": 1.13, "volume": 110},
    ]


def _write_json(path: Path, payload: Any, **kwargs: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, **kwargs), encoding="utf-8")
    return path


def _copy_file(src: Path, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return dst


def test_mt5_display_payload_contract() -> None:
    payload = build_mt5_display_payload(
        _sample_segments()["L0"],
        generated_at="2026-05-28 12:00:00",
        prefer_display_endpoint=False,
    )

    _assert_drawing_payload_contract(payload)
    assert payload["segments"][0] == {
        "name": "seg1",
        "t1": "2026.05.27 09:30:00",
        "p1": 1.10,
        "t2": "2026.05.27 09:31:00",
        "p2": 1.12,
        "color": "red",
        "is_sure": True,
    }
    assert payload["segments"][1]["is_sure"] is False


def test_display_payloads_lock_combined_as_l1_payload() -> None:
    fixed_builder = lambda rows: build_mt5_display_payload(rows, generated_at="2026-05-28 12:00:00")
    display_segments, display_payloads = build_display_payloads_for_export(
        stitched_full_segments=_sample_segments(),
        build_display_payload=fixed_builder,
    )

    assert set(display_segments) == {"L0", "L1", "L2"}
    for key in ("L0", "L1", "L2", "L0_full", "L1_full", "L2_full", "combined", "combined_full"):
        _assert_drawing_payload_contract(display_payloads[key])
    assert display_payloads["combined"] == display_payloads["L1"]
    assert display_payloads["combined_full"] == display_payloads["L1_full"]


def test_mt5_writer_outputs_contract_files(tmp_path: Path) -> None:
    stub = "EURUSD_KL_TYPE_K_1M"
    local_paths = {
        key: tmp_path / "local" / f"{stub}_{suffix}.json"
        for key, suffix in {
            "L0": "L0",
            "L1": "L1",
            "L2": "L2",
            "L0_full": "L0_full",
            "L1_full": "L1_full",
            "L2_full": "L2_full",
            "combined": "combined",
            "combined_full": "combined_full",
        }.items()
    }
    provenance_paths = {
        "segment_provenance": tmp_path / "local" / f"{stub}_segment_provenance.json",
        "L1_groups": tmp_path / "local" / f"{stub}_L1_groups.json",
        "L2_groups": tmp_path / "local" / f"{stub}_L2_groups.json",
        "bsp_flow": tmp_path / "local" / f"{stub}_bsp_flow.json",
        "ea_signal": tmp_path / "local" / f"{stub}_ea_signal.json",
        "centers": tmp_path / "local" / f"{stub}_centers.json",
        "L1_centers": tmp_path / "local" / f"{stub}_L1_centers.json",
        "L2_centers": tmp_path / "local" / f"{stub}_L2_centers.json",
    }
    mt5_paths = {key: tmp_path / "mt5" / path.name for key, path in {**local_paths, **provenance_paths}.items()}
    fixed_builder = lambda rows: build_mt5_display_payload(rows, generated_at="2026-05-28 12:00:00")
    display_segments, display_payloads = build_display_payloads_for_export(
        stitched_full_segments=_sample_segments(),
        build_display_payload=fixed_builder,
    )

    segment_provenance, bsp_flow_payload, ea_signal_payload = write_mt5_symbol_level_exports(
        symbol="EURUSD",
        base_level="1M",
        update_mode="full",
        payload={
            "segment_provenance": {
                "l1": {"mappings": [], "mismatch_count": 0, "mismatches": []},
                "l2": {"mappings": [], "mismatch_count": 0, "mismatches": []},
                "l2_expanded_to_l0": [],
            },
            "centers": {"L0": [], "L1": [], "L2": []},
        },
        local_paths=local_paths,
        provenance_paths=provenance_paths,
        mt5_paths=mt5_paths,
        display_segments=display_segments,
        display_payloads=display_payloads,
        merged_rows=_sample_klines(),
        write_json_atomic=_write_json,
        copy_file_atomic=_copy_file,
    )

    for key in local_paths:
        local_payload = json.loads(local_paths[key].read_text(encoding="utf-8"))
        mt5_payload = json.loads(mt5_paths[key].read_text(encoding="utf-8"))
        assert mt5_payload == local_payload
        _assert_drawing_payload_contract(local_payload)
    assert json.loads(local_paths["combined"].read_text(encoding="utf-8")) == json.loads(local_paths["L1"].read_text(encoding="utf-8"))
    assert json.loads(local_paths["combined_full"].read_text(encoding="utf-8")) == json.loads(local_paths["L1_full"].read_text(encoding="utf-8"))

    provenance = json.loads(provenance_paths["segment_provenance"].read_text(encoding="utf-8"))
    assert provenance == segment_provenance
    assert {
        "symbol",
        "base_level",
        "update_mode",
        "scope",
        "geometry_source",
        "drawing_json_schema",
    }.issubset(provenance)
    assert provenance["drawing_json_schema"] == "segments_v2_with_is_sure"

    l1_groups = json.loads(provenance_paths["L1_groups"].read_text(encoding="utf-8"))
    l2_groups = json.loads(provenance_paths["L2_groups"].read_text(encoding="utf-8"))
    assert l1_groups["schema_version"] == "mt5_l1_groups_v1"
    assert l2_groups["schema_version"] == "mt5_l2_groups_v1"

    centers = json.loads(provenance_paths["centers"].read_text(encoding="utf-8"))
    assert centers["schema_version"] == "centers_v1"
    assert centers["symbol"] == "EURUSD"
    assert centers["base_level"] == "1M"
    assert set(centers["layers"]) == {"L0", "L1", "L2"}
    assert json.loads(mt5_paths["centers"].read_text(encoding="utf-8")) == centers

    for key, level in (("L1_centers", "L1"), ("L2_centers", "L2")):
        center_payload = json.loads(provenance_paths[key].read_text(encoding="utf-8"))
        assert center_payload["schema_version"] == "mt5_centers_v1"
        assert center_payload["level"] == level
        assert center_payload["center_count"] == len(center_payload["centers"])
        assert REVISION_RE.match(center_payload["revision"])
        assert json.loads(mt5_paths[key].read_text(encoding="utf-8")) == center_payload

    for payload in (bsp_flow_payload, json.loads(provenance_paths["bsp_flow"].read_text(encoding="utf-8"))):
        _assert_bsp_flow_contract(payload)
    for payload in (ea_signal_payload, json.loads(provenance_paths["ea_signal"].read_text(encoding="utf-8"))):
        _assert_ea_signal_contract(payload)


def _assert_bsp_flow_contract(payload: dict[str, Any]) -> None:
    assert payload["schema_version"] == "mt5_l2_l1_l0_bsp_flow_v1"
    assert {"status", "symbol", "base_level", "case_count", "counts", "selected_case", "recent_cases", "cases"}.issubset(payload)
    assert isinstance(payload["case_count"], int)
    assert isinstance(payload["counts"], dict)
    assert isinstance(payload["selected_case"], dict)
    assert isinstance(payload["recent_cases"], list)
    assert isinstance(payload["cases"], list)


def _assert_ea_signal_contract(payload: dict[str, Any]) -> None:
    assert payload["schema_version"] == "mt5_ea_signal_v1"
    assert {"status", "symbol", "base_level", "generated_at", "signal", "reason"}.issubset(payload)
    assert isinstance(payload["signal"], dict)
    assert payload["signal"] != None
    assert isinstance(payload["reason"], str)
    _parse_contract_time(payload["generated_at"])


def test_ea_signal_no_signal_contract() -> None:
    payload = build_ea_signal_export_payload(
        symbol="EURUSD",
        base_level="1M",
        bsp_flow_payload={
            "schema_version": "mt5_l2_l1_l0_bsp_flow_v1",
            "status": "ok",
            "recent_cases": [],
            "cases": [],
            "selected_case": {},
        },
        l0_segments=[],
        klines=_sample_klines(),
    )

    _assert_ea_signal_contract(payload)
    assert payload["status"] == "no_signal"
    assert payload["signal"] == {}
    assert payload["reason"] == "no_fresh_enter_signal"


def test_bsp_flow_error_contract_keeps_stable_shape(monkeypatch) -> None:
    def _raise(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("forced bsp failure")

    monkeypatch.setattr(json_builders, "analyze_l2_l1_l0_bsp_flow", _raise)

    payload = build_bsp_flow_export_payload(
        symbol="EURUSD",
        base_level="1M",
        provenance={},
        l0_segments=[],
        klines=[],
    )

    _assert_bsp_flow_contract(payload)
    assert payload["status"] == "error"
    assert payload["reason"] == "forced bsp failure"
    assert isinstance(payload["traceback"], str)


def test_stock_signals_payload_contract() -> None:
    payload = build_stock_signals_payload(
        symbol="600000",
        name="浦发银行",
        base_level="1D",
        candidates=[{"action": "buy", "reason": "sample"}],
        diagnostics={"l2_direction": "up"},
    )

    assert payload["schema_version"] == "stock_signals_v1"
    assert payload["symbol"] == "600000"
    assert payload["name"] == "浦发银行"
    assert payload["base_level"] == "1D"
    _parse_contract_time(payload["generated_at"])
    assert isinstance(payload["signals"], list)
    assert payload["signals"] == [{"action": "buy", "reason": "sample"}]
    assert payload["summary"] == {
        "candidate_count": 1,
        "buy_count": 1,
        "sell_count": 0,
        "latest_l2_direction": "up",
    }
