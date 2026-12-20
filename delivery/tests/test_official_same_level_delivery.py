from __future__ import annotations

import copy
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

import chan_recursive_engine.pipeline.official_same_level_delivery as official_module
from chan_recursive_engine.pipeline import publication_transaction as transaction_module
from chan_recursive_engine.pipeline.official_same_level_delivery import publish_official_same_level_bundle
from chan_recursive_engine.pipeline.same_level_delivery import (
    _display_revision,
    _manifest_revision,
    build_l0_to_l4_delivery,
)
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import validate_l0_to_l4_sidepath_bundle


REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_four_center_dedup_containment_midpoint_trends_500.json"
LEVELS = ("L0", "L1", "L2", "L3", "L4")


@pytest.mark.skipif(os.name != "nt", reason="Windows process identity probe")
def test_windows_publication_owner_probe_distinguishes_dead_from_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    ) as child:
        live = transaction_module._windows_process_identity(child.pid)
        assert live["alive"] is True
        assert live["creation_token"]
        assert live["probe"] == "windows_api"
        child.terminate()
        child.wait(timeout=10)

    completed = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    dead_pid = int(completed.stdout.strip())
    dead = transaction_module._windows_process_identity(dead_pid)
    assert dead == {
        "alive": False,
        "creation_token": None,
        "probe": "open_process:87",
    }

    class _OpenProcessFailure:
        argtypes = None
        restype = None

        def __call__(self, *_args: object) -> None:
            return None

    class _Kernel32Failure:
        def __init__(self) -> None:
            self.OpenProcess = _OpenProcessFailure()

    monkeypatch.setattr(ctypes, "WinDLL", lambda *_args, **_kwargs: _Kernel32Failure())
    for error in (5, 6):
        monkeypatch.setattr(ctypes, "get_last_error", lambda error=error: error)
        unknown = transaction_module._windows_process_identity(dead_pid)
        assert unknown == {
            "alive": None,
            "creation_token": None,
            "probe": f"open_process:{error}",
        }


def _segments(count: int) -> list[dict]:
    return json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:count]


def _bundle(count: int) -> dict:
    bundle = build_l0_to_l4_delivery(_segments(count), symbol="XAUUSD", base_level="1M")
    assert validate_l0_to_l4_sidepath_bundle(bundle)["passed"] is True
    return bundle


def test_independent_builds_preserve_official_structure_without_cross_run_cache() -> None:
    from chan_recursive_engine.pipeline import l0_movement_classifier

    source = _segments(120)
    assert not hasattr(l0_movement_classifier, "_TERMINAL_SOLUTION_CROSS_PREFIX_CACHE")
    first = build_l0_to_l4_delivery(source, symbol="XAUUSD", base_level="1M")
    second = build_l0_to_l4_delivery(source, symbol="XAUUSD", base_level="1M")

    assert second["levels"] == first["levels"]
    assert second["centers_by_level"] == first[
        "centers_by_level"
    ]
    assert second["mt5_segments_by_level"] == first["mt5_segments_by_level"]
    assert second["mt5_centers_by_level"] == first["mt5_centers_by_level"]
    assert second["manifest"]["level_revisions"] == first["manifest"][
        "level_revisions"
    ]
    assert second["manifest"]["center_level_revisions"] == first["manifest"][
        "center_level_revisions"
    ]


def test_manifest_revision_ignores_runtime_level_timings_but_keeps_them_visible() -> None:
    """Timing noise must not invalidate the official structure manifest."""

    manifest_core = {
        "schema_version": "same_level_l0_to_l4_sidepath_manifest_v1",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "level_runs": [
            {
                "level": "L0",
                "input_segment_count": 10,
                "output_segment_count": 3,
                "validation": {"structural": True},
                "timings_ms": {"total": 1.25, "solver": 0.5},
            }
        ],
    }
    slower = copy.deepcopy(manifest_core)
    slower["level_runs"][0]["timings_ms"] = {
        "total": 999.0,
        "solver": 777.0,
    }

    assert _manifest_revision(manifest_core) == _manifest_revision(slower)
    assert manifest_core["level_runs"][0]["timings_ms"]["total"] != slower[
        "level_runs"
    ][0]["timings_ms"]["total"]

    # Job-level runtime metadata is also report-only.  Changing elapsed time,
    # update mode, or validation diagnostics must not create a new structure
    # identity for the same official levels/centers.
    runtime_variant = copy.deepcopy(manifest_core)
    runtime_variant.update(
        {
            "input_segment_count": 10,
            "input_revision": "sha256:source",
            "update_mode": "full_recompute",
            "elapsed_seconds": 0.001,
            "contract_validation": {
                "passed": True,
                "bundle_revision": "sha256:bundle-a",
                "warnings": [],
            },
        }
    )
    runtime_variant["elapsed_seconds"] = 123.456
    runtime_variant["update_mode"] = "append_detected_full_recompute"
    runtime_variant["contract_validation"] = {
        "passed": True,
        "bundle_revision": "sha256:bundle-b",
        "warnings": ["diagnostic-only"],
    }
    assert _manifest_revision(runtime_variant) == _manifest_revision(
        {
            **manifest_core,
            "input_segment_count": 10,
            "input_revision": "sha256:source",
        }
    )

    display = {
        "schema_version": "mt5_sidepath_display_v1",
        "generated_at": "2026.08.02 19:00:00",
        "segments": {"L0": [{"p1": 1.0, "p2": 2.0}]},
        "centers": {"L0": []},
    }
    later_display = copy.deepcopy(display)
    later_display["generated_at"] = "2026.08.02 19:05:00"
    assert _display_revision(display) == _display_revision(later_display)


def test_publish_official_same_level_bundle_writes_complete_canonical_outputs(tmp_path: Path) -> None:
    output_dir = tmp_path / "official_output"
    mt5_dir = tmp_path / "mt5_files"
    stub = "XAUUSD_1M"
    bundle = _bundle(40)

    result = publish_official_same_level_bundle(
        bundle,
        output_dir=output_dir,
        mt5_dir=mt5_dir,
        stub=stub,
    )

    assert result["status"] == "published"
    assert result["official_engine"] == "sidepath_same_level"
    assert result["validation"]["passed"] is True
    assert set(result["published_paths"]) == {
        *(LEVELS),
        *tuple(f"{level}_full" for level in LEVELS),
        *tuple(f"{level}_centers" for level in LEVELS),
        "combined",
        "combined_full",
        "mt5_display",
        "bsp_events",
        "generation",
        "manifest",
        "provenance",
        "anomalies",
        "full",
    }
    assert set(result["mt5_published_paths"]) == {
        *(LEVELS),
        *tuple(f"{level}_centers" for level in LEVELS),
        "mt5_display",
        "generation",
    }
    assert list(result["mt5_published_paths"])[-1] == "generation"
    assert all(Path(path).is_file() for path in result["published_paths"].values())
    assert all(Path(path).is_file() for path in result["mt5_published_paths"].values())

    for level in LEVELS:
        expected_mt5 = bundle["mt5_segments_by_level"][level]
        expected_centers = bundle["mt5_centers_by_level"][level]
        assert json.loads(Path(result["published_paths"][level]).read_text(encoding="utf-8")) == expected_mt5
        assert json.loads(Path(result["published_paths"][f"{level}_full"]).read_text(encoding="utf-8")) == expected_mt5
        assert json.loads(Path(result["published_paths"][f"{level}_centers"]).read_text(encoding="utf-8")) == expected_centers
        assert json.loads(Path(result["mt5_published_paths"][level]).read_text(encoding="utf-8")) == expected_mt5
        assert json.loads(Path(result["mt5_published_paths"][f"{level}_centers"]).read_text(encoding="utf-8")) == expected_centers

    assert json.loads(Path(result["published_paths"]["L1"]).read_text(encoding="utf-8")) == bundle["mt5_segments_by_level"]["L1"]
    assert json.loads(Path(result["published_paths"]["combined"]).read_text(encoding="utf-8")) == bundle["mt5_segments_by_level"]["L1"]
    assert json.loads(Path(result["published_paths"]["combined_full"]).read_text(encoding="utf-8")) == bundle["mt5_segments_by_level"]["L1"]
    assert json.loads(Path(result["published_paths"]["mt5_display"]).read_text(encoding="utf-8")) == bundle["mt5_combined_display"]
    bsp_events = json.loads(Path(result["published_paths"]["bsp_events"]).read_text(encoding="utf-8"))
    assert bsp_events["status"] == "unavailable"
    assert bsp_events["reason"] == "sidepath_same_level_signal_not_provided"
    assert "bsp_live" not in result["published_paths"]
    assert "ea_signal" not in result["published_paths"]
    assert "bsp_events" not in result["mt5_published_paths"]

    manifest = json.loads(Path(result["published_paths"]["manifest"]).read_text(encoding="utf-8"))
    generation = json.loads(Path(result["published_paths"]["generation"]).read_text(encoding="utf-8"))
    full_bundle = json.loads(Path(result["published_paths"]["full"]).read_text(encoding="utf-8"))
    assert manifest["official_engine"] == "sidepath_same_level"
    assert full_bundle["manifest"]["official_engine"] == "sidepath_same_level"
    assert generation["manifest_revision"] == manifest["revision"]
    assert validate_l0_to_l4_sidepath_bundle(full_bundle)["passed"] is True


def test_publish_official_same_level_incremental_retains_full_baseline(tmp_path: Path) -> None:
    output_dir = tmp_path / "official_output"
    mt5_dir = tmp_path / "mt5_files"
    stub = "XAUUSD_1M"

    first = publish_official_same_level_bundle(
        _bundle(40),
        output_dir=output_dir,
        mt5_dir=mt5_dir,
        stub=stub,
    )
    full_paths = [
        Path(first["published_paths"][f"{level}_full"])
        for level in LEVELS
    ] + [
        Path(first["published_paths"]["combined_full"]),
        Path(first["published_paths"]["full"]),
    ]
    baseline = {
        path.name: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in full_paths
    }

    second = publish_official_same_level_bundle(
        _bundle(42),
        output_dir=output_dir,
        mt5_dir=mt5_dir,
        stub=stub,
        write_full=False,
    )

    assert not {
        f"{level}_full" for level in LEVELS
    }.intersection(second["published_paths"])
    assert "combined_full" not in second["published_paths"]
    assert "full" not in second["published_paths"]
    for path in full_paths:
        assert (path.read_bytes(), path.stat().st_mtime_ns) == baseline[path.name]


def test_publish_official_same_level_bundle_keeps_official_bsp_events_local_only(tmp_path: Path) -> None:
    output_dir = tmp_path / "official_output"
    mt5_dir = tmp_path / "mt5_files"
    stub = "XAUUSD_1M"
    signal_payloads = {
        "bsp_events": {
            "schema_version": "chan_bsp_events_v1",
            "status": "ok",
            "symbol": "XAUUSD",
            "base_level": "1M",
            "events": [{"event_id": "BSP-1", "side": "buy"}],
            "triggered_events": [],
        },
        # Retired MT5 payloads must be ignored even if an old caller supplies them.
        "bsp_live": {"schema_version": "mt5_bsp_live_v1", "status": "ok"},
        "ea_signal": {
            "schema_version": "mt5_ea_signal_v1",
            "status": "ok",
            "symbol": "XAUUSD",
            "base_level": "1M",
            "signal": {"action": "enter", "side": "buy"},
        },
    }

    result = publish_official_same_level_bundle(
        _bundle(40),
        output_dir=output_dir,
        mt5_dir=mt5_dir,
        stub=stub,
        signal_payloads=signal_payloads,
    )

    bsp_events = json.loads(Path(result["published_paths"]["bsp_events"]).read_text(encoding="utf-8"))
    assert bsp_events["status"] == "ok"
    assert bsp_events["events"][0]["event_id"] == "BSP-1"
    assert set(result["signal_payloads"]) == {"bsp_events"}
    assert "bsp_live" not in result["published_paths"]
    assert "ea_signal" not in result["published_paths"]
    assert "bsp_events" not in result["mt5_published_paths"]


def test_publish_official_same_level_bundle_rejects_invalid_bundle_without_publishing(tmp_path: Path) -> None:
    output_dir = tmp_path / "official_output"
    mt5_dir = tmp_path / "mt5_files"
    corrupt = copy.deepcopy(_bundle(40))
    corrupt["levels"]["L0"]["revision"] = "sha256:broken"

    with pytest.raises(RuntimeError, match="official same-level validation failed"):
        publish_official_same_level_bundle(
            corrupt,
            output_dir=output_dir,
            mt5_dir=mt5_dir,
            stub="XAUUSD_1M",
        )

    assert not output_dir.exists()
    assert not mt5_dir.exists()


def test_publish_official_same_level_bundle_rolls_back_output_and_mt5_on_publish_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output_dir = tmp_path / "official_output"
    mt5_dir = tmp_path / "mt5_files"
    stub = "XAUUSD_1M"
    initial = publish_official_same_level_bundle(
        _bundle(40),
        output_dir=output_dir,
        mt5_dir=mt5_dir,
        stub=stub,
    )
    old_manifest = Path(initial["published_paths"]["manifest"]).read_bytes()
    old_generation = Path(initial["published_paths"]["generation"]).read_bytes()
    old_mt5_generation = Path(initial["mt5_published_paths"]["generation"]).read_bytes()

    original_replace = official_module._replace_staged_file

    def fail_mid_mt5_publish(source: Path, destination: Path) -> None:
        if Path(destination).parent == mt5_dir and Path(destination).name == f"{stub}_L2.json":
            raise RuntimeError("forced mt5 publish failure")
        original_replace(source, destination)

    monkeypatch.setattr(official_module, "_replace_staged_file", fail_mid_mt5_publish)
    with pytest.raises(RuntimeError, match="forced mt5 publish failure"):
        publish_official_same_level_bundle(
            _bundle(41),
            output_dir=output_dir,
            mt5_dir=mt5_dir,
            stub=stub,
        )

    assert (output_dir / f"{stub}_L0_to_L4_manifest.json").read_bytes() == old_manifest
    assert (output_dir / f"{stub}_generation.json").read_bytes() == old_generation
    assert (mt5_dir / f"{stub}_generation.json").read_bytes() == old_mt5_generation
    assert not any(path.name.startswith(f".{stub}.official_same_level") for path in output_dir.iterdir())
    assert not any(path.name.startswith(f".{stub}.official_same_level") for path in mt5_dir.iterdir())
