from __future__ import annotations

import json
import shutil
from pathlib import Path

from chan_recursive_engine.analysis.json_builders import (
    build_bsp_flow_export_payload,
    build_ea_signal_export_payload,
    build_mt5_center_layer_payload,
    build_mt5_display_payload,
)
from chan_recursive_engine.analysis.json_writer import write_mt5_symbol_level_exports


def _segment(name: str, t1: str, p1: float, t2: str, p2: float) -> dict:
    return {"name": name, "t1": t1, "p1": p1, "t2": t2, "p2": p2, "is_sure": True}


def test_mt5_segment_payload_keeps_mq5_readable_contract() -> None:
    payload = build_mt5_display_payload(
        [_segment("raw", "2026-05-01 09:30:00", 10.0, "2026-05-01 09:31:00", 11.0)]
    )

    assert payload["revision"].startswith("sha256:")
    assert payload["segment_count"] == 1
    assert payload["segments"][0] == {
        "name": "seg1",
        "t1": "2026.05.01 09:30:00",
        "p1": 10.0,
        "t2": "2026.05.01 09:31:00",
        "p2": 11.0,
        "color": "red",
        "is_sure": True,
    }


def test_mt5_center_payload_uses_top_level_centers_for_l1_and_l2() -> None:
    segments = [
        _segment("seg1", "2026-05-01 09:30:00", 10.0, "2026-05-01 09:31:00", 15.0),
        _segment("seg2", "2026-05-01 09:31:00", 14.0, "2026-05-01 09:32:00", 11.0),
        _segment("seg3", "2026-05-01 09:32:00", 12.0, "2026-05-01 09:33:00", 16.0),
    ]

    for level in ("L1", "L2"):
        payload = build_mt5_center_layer_payload(
            symbol="XAUUSD",
            base_level="KL_TYPE_K_1M",
            level=level,
            segments=segments,
        )

        assert payload["schema_version"] == "mt5_centers_v1"
        assert payload["level"] == level
        assert "centers" in payload
        assert "layers" not in payload
        assert payload["center_count"] == 1
        center = payload["centers"][0]
        assert center["level"] == level
        assert center["start_time"] == "2026.05.01 09:30:00"
        assert center["end_time"] == "2026.05.01 09:33:00"
        assert center["zd"] == 12.0
        assert center["zg"] == 14.0
        assert center["dd"] == 10.0
        assert center["gg"] == 16.0


def test_ea_signal_payload_statuses_are_stable() -> None:
    source_error = build_ea_signal_export_payload(
        symbol="XAUUSD",
        base_level="KL_TYPE_K_1M",
        bsp_flow_payload={"status": "error", "reason": "bad_source"},
        l0_segments=[],
        klines=[],
    )
    assert source_error["status"] == "source_error"
    assert source_error["signal"] == {}

    no_signal = build_ea_signal_export_payload(
        symbol="XAUUSD",
        base_level="KL_TYPE_K_1M",
        bsp_flow_payload={"status": "ok", "cases": []},
        l0_segments=[],
        klines=[],
    )
    assert no_signal["status"] == "no_signal"
    assert no_signal["signal"] == {}


def test_bsp_flow_timeout_degrades_to_error_payload(monkeypatch) -> None:
    import chan_recursive_engine.analysis.json_builders as json_builders

    def raise_timeout(**kwargs: object) -> dict:
        raise TimeoutError("bsp_flow_analysis_timeout")

    monkeypatch.setattr(json_builders, "analyze_l2_l1_l0_bsp_flow", raise_timeout)

    payload = build_bsp_flow_export_payload(
        symbol="XAUUSD",
        base_level="KL_TYPE_K_1M",
        provenance={"l1": {"mappings": []}, "l2": {"mappings": []}},
        l0_segments=[],
        klines=[],
        analysis_timeout_seconds=0.01,
    )

    assert payload["schema_version"] == "mt5_l2_l1_l0_bsp_flow_v1"
    assert payload["status"] == "error"
    assert payload["reason"] == "bsp_flow_analysis_timeout"
    assert payload["analysis_timeout_seconds"] == 0.01
    assert payload["selected_case"] == {}
    assert payload["cases"] == []


def test_mt5_symbol_level_export_writes_bsp_and_ea_when_bsp_builder_errors(tmp_path: Path, monkeypatch) -> None:
    local_dir = tmp_path / "local"
    mt5_dir = tmp_path / "mt5"
    local_dir.mkdir()
    mt5_dir.mkdir()
    stub = "XAUUSD_KL_TYPE_K_1M"

    def write_json_atomic(path: Path, payload: object, **kwargs: object) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def copy_file_atomic(src: Path, dst: Path) -> Path:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        return dst

    local_paths = {
        key: local_dir / f"{stub}_{suffix}.json"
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
        "segment_provenance": local_dir / f"{stub}_segment_provenance.json",
        "L1_groups": local_dir / f"{stub}_L1_groups.json",
        "L2_groups": local_dir / f"{stub}_L2_groups.json",
        "bsp_flow": local_dir / f"{stub}_bsp_flow.json",
        "ea_signal": local_dir / f"{stub}_ea_signal.json",
        "centers": local_dir / f"{stub}_centers.json",
        "L1_centers": local_dir / f"{stub}_L1_centers.json",
        "L2_centers": local_dir / f"{stub}_L2_centers.json",
    }
    mt5_paths = {key: mt5_dir / path.name for key, path in {**local_paths, **provenance_paths}.items()}

    def fake_bsp_flow_export_payload(**kwargs: object) -> dict:
        return {
            "schema_version": "mt5_l2_l1_l0_bsp_flow_v1",
            "status": "error",
            "symbol": "XAUUSD",
            "base_level": "KL_TYPE_K_1M",
            "source": "test",
            "case_count": 0,
            "recent_case_count": 5,
            "counts": {},
            "selected_case": {},
            "recent_cases": [],
            "cases": [],
            "reason": "forced_timeout",
        }

    import chan_recursive_engine.analysis.json_writer as json_writer

    monkeypatch.setattr(json_writer, "build_bsp_flow_export_payload", fake_bsp_flow_export_payload)

    write_mt5_symbol_level_exports(
        symbol="XAUUSD",
        base_level="KL_TYPE_K_1M",
        update_mode="full",
        payload={"segment_provenance": {}},
        local_paths=local_paths,
        provenance_paths=provenance_paths,
        mt5_paths=mt5_paths,
        display_segments={"L0": [], "L1": [], "L2": []},
        display_payloads={key: {"revision": "sha256:test", "segments": []} for key in local_paths},
        merged_rows=[],
        write_json_atomic=write_json_atomic,
        copy_file_atomic=copy_file_atomic,
    )

    bsp_payload = json.loads(mt5_paths["bsp_flow"].read_text(encoding="utf-8"))
    ea_payload = json.loads(mt5_paths["ea_signal"].read_text(encoding="utf-8"))
    assert bsp_payload["status"] == "error"
    assert bsp_payload["reason"] == "forced_timeout"
    assert ea_payload["schema_version"] == "mt5_ea_signal_v1"
    assert ea_payload["status"] == "source_error"
    assert ea_payload["signal"] == {}


def test_mt5_symbol_level_export_writes_l1_l2_center_files(tmp_path: Path) -> None:
    local_dir = tmp_path / "local"
    mt5_dir = tmp_path / "mt5"
    local_dir.mkdir()
    mt5_dir.mkdir()
    stub = "XAUUSD_KL_TYPE_K_1M"

    def write_json_atomic(path: Path, payload: object, **kwargs: object) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def copy_file_atomic(src: Path, dst: Path) -> Path:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        return dst

    local_paths = {
        key: local_dir / f"{stub}_{suffix}.json"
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
        "segment_provenance": local_dir / f"{stub}_segment_provenance.json",
        "L1_groups": local_dir / f"{stub}_L1_groups.json",
        "L2_groups": local_dir / f"{stub}_L2_groups.json",
        "bsp_flow": local_dir / f"{stub}_bsp_flow.json",
        "ea_signal": local_dir / f"{stub}_ea_signal.json",
        "centers": local_dir / f"{stub}_centers.json",
        "L1_centers": local_dir / f"{stub}_L1_centers.json",
        "L2_centers": local_dir / f"{stub}_L2_centers.json",
    }
    mt5_paths = {key: mt5_dir / path.name for key, path in {**local_paths, **provenance_paths}.items()}

    display_segments = {
        "L0": [],
        "L1": [
            _segment("seg1", "2026-05-01 09:30:00", 10.0, "2026-05-01 09:31:00", 15.0),
            _segment("seg2", "2026-05-01 09:31:00", 14.0, "2026-05-01 09:32:00", 11.0),
            _segment("seg3", "2026-05-01 09:32:00", 12.0, "2026-05-01 09:33:00", 16.0),
        ],
        "L2": [
            _segment("seg1", "2026-05-01 09:30:00", 100.0, "2026-05-01 09:40:00", 150.0),
            _segment("seg2", "2026-05-01 09:40:00", 140.0, "2026-05-01 09:50:00", 110.0),
            _segment("seg3", "2026-05-01 09:50:00", 120.0, "2026-05-01 10:00:00", 160.0),
        ],
    }
    display_payloads = {key: {"revision": "sha256:test", "segments": []} for key in local_paths}

    write_mt5_symbol_level_exports(
        symbol="XAUUSD",
        base_level="KL_TYPE_K_1M",
        update_mode="full",
        payload={"segment_provenance": {}},
        local_paths=local_paths,
        provenance_paths=provenance_paths,
        mt5_paths=mt5_paths,
        display_segments=display_segments,
        display_payloads=display_payloads,
        merged_rows=[],
        write_json_atomic=write_json_atomic,
        copy_file_atomic=copy_file_atomic,
    )

    for key, expected_level in (("L1_centers", "L1"), ("L2_centers", "L2")):
        local_payload = json.loads(provenance_paths[key].read_text(encoding="utf-8"))
        mt5_payload = json.loads(mt5_paths[key].read_text(encoding="utf-8"))
        assert local_payload == mt5_payload
        assert local_payload["schema_version"] == "mt5_centers_v1"
        assert local_payload["level"] == expected_level
        assert "centers" in local_payload
        assert "layers" not in local_payload
        assert local_payload["center_count"] == 1
