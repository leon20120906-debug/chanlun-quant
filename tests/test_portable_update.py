"""Synthetic installations only. No network, running terminals or real scheduled tasks."""
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
import github_update as updater


def _folder(root, files):
    hashes = {}
    for name, contents in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
        hashes[name] = hashlib.sha256(contents).hexdigest()
    return hashes


@pytest.fixture
def pair(tmp_path, monkeypatch):
    live, stage = tmp_path / "live", tmp_path / "stage"
    (live / updater.STORE).mkdir(parents=True)
    old = _folder(live, {"scripts/main.py": b"old", "scripts/gone.py": b"gone",
                         updater.INDEX: b"old manifest"})
    new = _folder(stage, {"scripts/main.py": b"new", "scripts/extra.py": b"extra",
                          updater.INDEX: b"new manifest"})
    monkeypatch.setattr(updater, "assert_idle", lambda root: None)
    monkeypatch.setattr(updater, "smoke", lambda root: None)
    monkeypatch.setattr(updater, "inventory", lambda root: (None, new))
    return live, stage, {"tag": "test", "sha256": "1"*64}, old, new


def test_preserve_machine_data_and_task_paths(pair):
    live, stage, _, old, new = pair
    names = ["config/telegram.local.json", "rust_core/config/mt5_sync.18.json",
             "delivery/config/local.json", "var/a_share/state/current_l0/recipient.dpapi",
             "var/output/a_share_current_l0/intraday/state/anchor.json", "artifacts/mt5_sync_v24/history",
             "deploy/mt5-files.txt", "output/report.html", ".env"]
    old.update(_folder(live, {name: b"local" for name in names}))
    new.update(_folder(stage, {name: b"upstream" for name in names}))
    (live / "custom.txt").write_text("keep")
    updater.install(*pair)
    assert all((live / name).read_bytes() == b"local" for name in names)
    assert (live / "custom.txt").read_text() == "keep"
    assert (live / "scripts/main.py").read_bytes() == b"new"
    assert not (live / "scripts/gone.py").exists()
    assert (live / "scripts/extra.py").is_file()
    assert not (live / updater.STORE / "pending.json").exists()


def test_rollback_on_failed_postcheck(pair, monkeypatch):
    live = pair[0]
    def broken(root):
        assert (live / "scripts/main.py").read_bytes() == b"new"
        raise RuntimeError("failed check")
    monkeypatch.setattr(updater, "smoke", broken)
    with pytest.raises(RuntimeError, match="failed check"):
        updater.install(*pair)
    assert (live / "scripts/main.py").read_bytes() == b"old"
    assert (live / "scripts/gone.py").read_bytes() == b"gone"
    assert not (live / "scripts/extra.py").exists()
    assert (live / updater.INDEX).read_bytes() == b"old manifest"


def test_interruption_then_restore(pair, monkeypatch):
    live = pair[0]
    real = updater.restore
    monkeypatch.setattr(updater, "smoke", lambda _: pytest.fail("stop after replace"))
    def interrupted(root):
        raise OSError("interrupted")
    monkeypatch.setattr(updater, "restore", interrupted)
    with pytest.raises(OSError, match="interrupted"):
        updater.install(*pair)
    assert (live / updater.STORE / "pending.json").exists()
    monkeypatch.setattr(updater, "restore", real)
    updater.update(live)
    assert (live / "scripts/main.py").read_bytes() == b"old"
    assert not (live / updater.STORE / "pending.json").exists()


@pytest.mark.parametrize("conflict", ["scripts/main.py", "scripts/extra.py"])
def test_user_edits_block_overwrite(pair, conflict):
    live = pair[0]
    (live / conflict).write_bytes(b"user work")
    with pytest.raises(RuntimeError, match="本地改动"):
        updater.install(*pair)
    assert (live / conflict).read_bytes() == b"user work"
    assert (live / "scripts/gone.py").exists()


def test_busy_install_rejected_before_mutation(pair, monkeypatch):
    def busy(_):
        raise RuntimeError("busy")
    monkeypatch.setattr(updater, "assert_idle", busy)
    with pytest.raises(RuntimeError, match="busy"):
        updater.install(*pair)
    assert (pair[0] / "scripts/main.py").read_bytes() == b"old"


def test_cannot_restore_over_config(pair):
    root = pair[0]
    plan = {"root": str(root), "backup": "backup-123", "changes": [
        ["config/private.json", None, "0"*64]]}
    (root / updater.STORE / "backup-123").mkdir()
    (root / updater.STORE / "pending.json").write_text(json.dumps(plan))
    with pytest.raises(RuntimeError, match="无效"):
        updater.restore(root)
