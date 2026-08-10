from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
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
    assert list(first["mt5_published_paths"])[-1] == "XAUUSD_1M_generation.json"
    assert all(Path(path).parent == mt5_files for path in first["mt5_published_paths"].values())
    assert list(output.glob("*.lock"))
    cached = run_l0_to_l4_sidepath_job(_segments(40), **kwargs)
    assert cached["status"] == "cache_hit"
    assert len(cached["mt5_published_paths"]) == 12
    assert list(cached["mt5_published_paths"])[-1] == "XAUUSD_1M_generation.json"

    # 文件存在不代表缓存有效。损坏任意一个带 revision 的旁路产物后，
    # 必须完整重算，不能把异常分组继续发布给 MT5。
    corrupt_cache = output / "XAUUSD_1M_L1.json"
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

    missing_live_file = mt5_files / "XAUUSD_1M_L4.json"
    expected = missing_live_file.read_bytes()
    missing_live_file.unlink()
    recovered = run_l0_to_l4_sidepath_job(_segments(40), **kwargs)
    assert recovered["status"] == "cache_hit"
    assert missing_live_file.read_bytes() == expected

    # A live publish failure may leave some atomic level files from the new
    # generation, but the commit marker must remain on the old generation.
    # The indicator therefore keeps the old complete drawing until retry.
    live_marker = mt5_files / "XAUUSD_1M_generation.json"
    old_marker = live_marker.read_bytes()
    original_copy = job_module._atomic_copy

    def fail_mid_live_publish(source, destination):  # type: ignore[no-untyped-def]
        if Path(destination).parent == mt5_files and Path(source).name.endswith("_L2.json"):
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
    assert list(output.glob("*.lock"))


def test_atomic_lock_uses_os_mutex_and_ignores_stale_metadata(tmp_path: Path) -> None:
    lock = tmp_path / ".sidepath.lock"
    lock.write_text(json.dumps({"pid": 999999, "owner_token": "stale"}), encoding="utf-8")
    old = time.time() - 7200
    os.utime(lock, (old, old))
    owner = job_module._acquire_lock(lock, stale_lock_seconds=1)
    job_module._release_lock(lock, owner)
    assert lock.is_file()


def test_sidepath_job_never_reads_valid_manifest_or_cache_before_foreign_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live foreign owner must win before any cache-hit read/publish path."""

    output = tmp_path / "output"
    output.mkdir()
    stub = "XAUUSD_1M"
    rows = _segments(2)
    manifest = output / f"{stub}_L0_to_L4_sidepath_manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "input_revision": job_module._revision(rows),
                "algorithm_revision": job_module.sidepath_algorithm_revision(),
                "contract_validation": {"passed": True},
            }
        ),
        encoding="utf-8",
    )
    lock = output / f".{stub}_L0_to_L4_sidepath.lock"
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import sys,time;"
                "sys.path.insert(0,sys.argv[2]);"
                "from chan_recursive_engine.pipeline.same_level_sidepath_job import _acquire_lock;"
                "h=_acquire_lock(__import__('pathlib').Path(sys.argv[1]), stale_lock_seconds=1);"
                "print('READY',flush=True); time.sleep(30)"
            ),
            str(lock),
            str(REPO_ROOT / "delivery" / "src"),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )

    def cache_read_must_not_happen(*args: object, **kwargs: object) -> bool:
        raise AssertionError("cache was read before the foreign lock was rejected")

    monkeypatch.setattr(job_module, "_cached_outputs_are_valid", cache_read_must_not_happen)
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "READY"
        with pytest.raises(RuntimeError, match="locked"):
            run_l0_to_l4_sidepath_job(
                rows,
                symbol="XAUUSD",
                base_level="1M",
                stub=stub,
                output_dir=output,
            )
    finally:
        child.terminate()
        child.wait(timeout=10)


def test_direct_job_lock_owner_token_prevents_old_finally_from_deleting_new_owner(
    tmp_path: Path,
) -> None:
    lock = tmp_path / ".sidepath.lock"
    first_handle = job_module._acquire_lock(lock, stale_lock_seconds=60)
    assert first_handle.owner_token
    first_handle.handle.seek(0)
    first_payload = json.loads(first_handle.handle.read().decode("utf-8"))
    assert first_payload["owner_token"] == first_handle.owner_token
    assert first_payload.get("process_identity")
    assert first_payload.get("created_at")

    # Release only unlocks/closes this descriptor; it never removes the stable
    # inode or performs a metadata-based takeover.
    job_module._release_lock(lock, first_handle)
    assert lock.is_file()
    assert json.loads(lock.read_text(encoding="utf-8"))["owner_token"] == first_handle.owner_token


def test_direct_job_lock_unknown_metadata_does_not_override_os_mutex(tmp_path: Path) -> None:
    lock = tmp_path / ".sidepath.lock"
    lock.write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                # Missing creation identity/token is intentionally ambiguous.
                "owner_token": "unknown-owner",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    old = time.time() - 7200
    os.utime(lock, (old, old))
    owner = job_module._acquire_lock(lock, stale_lock_seconds=1)
    job_module._release_lock(lock, owner)
    assert lock.is_file()


def test_direct_job_lock_subprocess_barrier_and_crash_release(tmp_path: Path) -> None:
    lock = tmp_path / ".subprocess.lock"
    source_root = str(REPO_ROOT / "delivery" / "src")
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import sys,time;"
                "sys.path.insert(0,sys.argv[2]);"
                "from chan_recursive_engine.pipeline.same_level_sidepath_job import _acquire_lock;"
                "h=_acquire_lock(__import__('pathlib').Path(sys.argv[1]), stale_lock_seconds=1);"
                "print('READY',flush=True); time.sleep(30)"
            ),
            str(lock),
            source_root,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "READY"
        with pytest.raises(RuntimeError, match="locked|owner"):
            job_module._acquire_lock(lock, stale_lock_seconds=1)
    finally:
        child.terminate()
        child.wait(timeout=10)
    # The kernel releases the advisory lock when the owner crashes/exits;
    # metadata is diagnostic only and never needs stale-file deletion.
    owner = job_module._acquire_lock(lock, stale_lock_seconds=1)
    job_module._release_lock(lock, owner)


def test_direct_job_lock_metadata_corruption_does_not_poison_mutex(tmp_path: Path) -> None:
    lock = tmp_path / ".metadata.lock"
    first = job_module._acquire_lock(lock, stale_lock_seconds=1)
    job_module._release_lock(lock, first)
    lock.write_bytes(b"not-json")
    second = job_module._acquire_lock(lock, stale_lock_seconds=1)
    job_module._release_lock(lock, second)
    assert lock.is_file()


def test_job_release_failure_preserves_keyboard_interrupt_and_adds_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(job_module, "_acquire_lock", lambda *args, **kwargs: object())

    def fail_business(*args: object, **kwargs: object) -> dict[str, object]:
        raise KeyboardInterrupt("business interrupt")

    monkeypatch.setattr(job_module, "_run_l0_to_l4_sidepath_job_unlocked", fail_business)
    monkeypatch.setattr(job_module, "_release_lock", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("unlock failed")))
    with pytest.raises(KeyboardInterrupt) as caught:
        run_l0_to_l4_sidepath_job(
            [],
            symbol="XAUUSD",
            base_level="1M",
            stub="X",
            output_dir=tmp_path,
        )
    assert any("unlock failed" in note for note in getattr(caught.value, "__notes__", []))


def test_job_release_failure_on_normal_return_is_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(job_module, "_acquire_lock", lambda *args, **kwargs: object())
    monkeypatch.setattr(
        job_module,
        "_run_l0_to_l4_sidepath_job_unlocked",
        lambda *args, **kwargs: {"status": "complete"},
    )
    monkeypatch.setattr(job_module, "_release_lock", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("unlock failed")))
    with pytest.raises(OSError, match="unlock failed"):
        run_l0_to_l4_sidepath_job(
            [],
            symbol="XAUUSD",
            base_level="1M",
            stub="X",
            output_dir=tmp_path,
        )


def test_job_lock_context_release_failure_keeps_body_exception(tmp_path: Path) -> None:
    lock = job_module._acquire_lock(tmp_path / ".context.lock", stale_lock_seconds=1)
    original_release = lock.release

    def release_then_fail() -> None:
        original_release()
        raise OSError("context unlock failed")

    lock.release = release_then_fail  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="body failure") as caught:
        with lock:
            raise RuntimeError("body failure")
    assert any("context unlock failed" in note for note in getattr(caught.value, "__notes__", []))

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
