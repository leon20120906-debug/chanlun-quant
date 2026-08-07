from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

import chan_recursive_engine.pipeline.same_level_sidepath_job as job_module
from chan_recursive_engine.pipeline.same_level_sidepath_job import run_l0_to_l4_sidepath_job


REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_four_center_dedup_containment_midpoint_trends_500.json"


def test_incremental_baseline_revision_carries_initial_full_manifest() -> None:
    initial = {"revision": "sha256:full", "baseline_not_current": False}
    inc1 = {
        "revision": "sha256:inc1",
        "baseline_not_current": True,
        "audit_lifecycle": {
            "baseline_not_current": True,
            "baseline_manifest_revision": "sha256:full",
        },
    }
    assert job_module._baseline_manifest_revision(initial) == "sha256:full"
    assert job_module._baseline_manifest_revision(inc1) == "sha256:full"


def _segments(count: int) -> list[dict]:
    return json.loads(SOURCE.read_text(encoding="utf-8"))["segments"][:count]


def test_sidepath_job_cache_append_detection_shadow_and_recovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = tmp_path / "output"
    shadow = tmp_path / "shadow"
    mt5_files = tmp_path / "mt5_files"
    kwargs = {
        "symbol": "XAUUSD",
        "base_level": "1M",
        "stub": "XAUUSD_1M",
        "output_dir": output,
        "mt5_shadow_dir": shadow,
        "mt5_publish_dir": mt5_files,
    }
    first = run_l0_to_l4_sidepath_job(_segments(40), **kwargs)
    assert first["status"] == "complete"
    assert first["manifest"]["update_mode"] == "full_recompute"
    assert first["mt5_shadow_paths"]
    assert len(first["mt5_published_paths"]) == 12
    assert list(first["mt5_published_paths"])[-1] == "XAUUSD_1M_sidepath_generation.json"
    assert all(Path(path).parent == mt5_files for path in first["mt5_published_paths"].values())
    assert not list(output.glob("*.lock"))
    cached = run_l0_to_l4_sidepath_job(_segments(40), **kwargs)
    assert cached["status"] == "cache_hit"
    assert len(cached["mt5_published_paths"]) == 12
    assert list(cached["mt5_published_paths"])[-1] == "XAUUSD_1M_sidepath_generation.json"

    # 文件存在不代表缓存有效。损坏任意一个带 revision 的旁路产物后，
    # 必须完整重算，不能把异常分组继续发布给 MT5。
    corrupt_cache = output / "XAUUSD_1M_L1_sidepath_mt5.json"
    corrupt_payload = json.loads(corrupt_cache.read_text(encoding="utf-8"))
    corrupt_payload["revision"] = "sha256:corrupt"
    corrupt_cache.write_text(json.dumps(corrupt_payload), encoding="utf-8")
    recovered_cache = run_l0_to_l4_sidepath_job(_segments(40), **kwargs)
    assert recovered_cache["status"] == "complete"
    assert json.loads(corrupt_cache.read_text(encoding="utf-8"))["revision"] != "sha256:corrupt"

    # A self-consistent file from another generation must also invalidate the
    # cache even when its own segment revision still verifies.
    mixed_generation = json.loads(corrupt_cache.read_text(encoding="utf-8"))
    mixed_generation["symbol"] = "OTHER"
    corrupt_cache.write_text(json.dumps(mixed_generation), encoding="utf-8")
    recovered_generation = run_l0_to_l4_sidepath_job(_segments(40), **kwargs)
    assert recovered_generation["status"] == "complete"
    assert "symbol" not in json.loads(corrupt_cache.read_text(encoding="utf-8"))

    missing_live_file = mt5_files / "XAUUSD_1M_L4_sidepath_mt5.json"
    expected = missing_live_file.read_bytes()
    missing_live_file.unlink()
    recovered = run_l0_to_l4_sidepath_job(_segments(40), **kwargs)
    assert recovered["status"] == "cache_hit"
    assert missing_live_file.read_bytes() == expected

    # A live publish failure may leave some atomic level files from the new
    # generation, but the commit marker must remain on the old generation.
    # The indicator therefore keeps the old complete drawing until retry.
    live_marker = mt5_files / "XAUUSD_1M_sidepath_generation.json"
    old_marker = live_marker.read_bytes()
    original_copy = job_module._atomic_copy

    def fail_mid_live_publish(source, destination):  # type: ignore[no-untyped-def]
        if Path(destination).parent == mt5_files and Path(source).name.endswith("_L2_sidepath_mt5.json"):
            raise RuntimeError("forced live publish failure")
        return original_copy(source, destination)

    monkeypatch.setattr(job_module, "_atomic_copy", fail_mid_live_publish)
    with pytest.raises(RuntimeError, match="forced live publish failure"):
        run_l0_to_l4_sidepath_job(_segments(41), **kwargs)
    assert live_marker.read_bytes() == old_marker

    monkeypatch.setattr(job_module, "_atomic_copy", original_copy)

    recovered_publish = run_l0_to_l4_sidepath_job(_segments(41), **kwargs)
    assert recovered_publish["status"] == "cache_hit"
    assert live_marker.read_bytes() != old_marker

    appended = run_l0_to_l4_sidepath_job(_segments(42), **kwargs)
    assert appended["status"] == "complete"
    assert appended["manifest"]["update_mode"] == "append_detected_full_recompute"
    assert appended["manifest"]["contract_validation"]["passed"] is True
    assert appended["history_archive"]
    assert Path(appended["history_archive"]).is_dir()
    valid_manifest = (output / "XAUUSD_1M_L0_to_L4_sidepath_manifest.json").read_text(encoding="utf-8")

    original_write = job_module.write_l0_to_l4_delivery

    def fail_staged_write(bundle, *, output_dir, stub):  # type: ignore[no-untyped-def]
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / f"{stub}_L0_sidepath.json").write_text("partial", encoding="utf-8")
        raise RuntimeError("forced staged write failure")

    monkeypatch.setattr(job_module, "write_l0_to_l4_delivery", fail_staged_write)
    with pytest.raises(RuntimeError, match="forced staged write failure"):
        run_l0_to_l4_sidepath_job(_segments(43), force=True, **kwargs)
    assert (output / "XAUUSD_1M_L0_to_L4_sidepath_manifest.json").read_text(encoding="utf-8") == valid_manifest
    assert not list(output.glob("*.generation.*"))
    monkeypatch.setattr(job_module, "write_l0_to_l4_delivery", original_write)

    def fail_build(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise RuntimeError("forced test failure")

    monkeypatch.setattr(job_module, "build_l0_to_l4_delivery", fail_build)
    with pytest.raises(RuntimeError, match="forced test failure"):
        run_l0_to_l4_sidepath_job(_segments(43), force=True, **kwargs)
    assert (output / "XAUUSD_1M_L0_to_L4_sidepath_manifest.json").read_text(encoding="utf-8") == valid_manifest
    assert (output / "XAUUSD_1M_L0_to_L4_sidepath_error.json").is_file()
    assert not list(output.glob("*.lock"))


def test_atomic_lock_does_not_steal_old_lock_from_live_owner(tmp_path: Path) -> None:
    lock = tmp_path / ".sidepath.lock"
    lock.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    old = time.time() - 7200
    os.utime(lock, (old, old))
    with pytest.raises(RuntimeError, match="owner is still alive"):
        job_module._acquire_lock(lock, stale_lock_seconds=1)
    assert lock.is_file()

def test_atomic_copy_retries_transient_locked_destination_and_closes_temp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.json"
    destination = tmp_path / "destination.json"
    source.write_text("new", encoding="utf-8")
    destination.write_text("old", encoding="utf-8")
    original_replace = job_module.os.replace
    calls: list[tuple[Path, Path]] = []

    def flaky_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        calls.append((Path(src), Path(dst)))
        if len(calls) <= 2:
            raise PermissionError("destination is temporarily locked")
        original_replace(src, dst)

    monkeypatch.setattr(job_module.os, "replace", flaky_replace)
    job_module._atomic_copy(source, destination)

    assert destination.read_text(encoding="utf-8") == "new"
    assert len(calls) == 3
    assert not list(tmp_path.glob(f".{destination.name}.*.tmp"))


def test_atomic_copy_locked_destination_is_bounded_and_cleans_temp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.json"
    destination = tmp_path / "destination.json"
    source.write_text("new", encoding="utf-8")
    destination.write_text("old", encoding="utf-8")
    calls: list[tuple[Path, Path]] = []

    def locked_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        calls.append((Path(src), Path(dst)))
        raise PermissionError("destination remains locked")

    monkeypatch.setattr(job_module.os, "replace", locked_replace)
    with pytest.raises(PermissionError, match="destination remains locked"):
        job_module._atomic_copy(source, destination)

    assert len(calls) == 5
    assert destination.read_text(encoding="utf-8") == "old"
    assert not list(tmp_path.glob(f".{destination.name}.*.tmp"))
