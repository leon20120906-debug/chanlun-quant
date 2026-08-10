from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_flat_v8_paths_and_authoritative_defaults() -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import _paths

    assert _paths.REPO_ROOT == ROOT
    assert _paths.DELIVERY_ROOT == ROOT / "delivery"
    assert _paths.RUST_CORE_ROOT == ROOT / "rust_core"
    defaults = json.loads(
        (ROOT / "rust_core" / "config" / "mt5_sync.defaults.json").read_text(
            encoding="utf-8"
        )
    )
    assert defaults["higher_level_engine"] == "sidepath"


def test_rust_core_does_not_import_pipeline_internals() -> None:
    offenders: list[str] = []
    for path in (ROOT / "rust_core" / "src").rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        if "chan_recursive_engine.pipeline" in path.read_text(encoding="utf-8"):
            offenders.append(str(path))
    assert offenders == []


def test_delivery_entries_delegate_authoritative_rust_runner() -> None:
    once = (ROOT / "delivery/scripts/run_mt5_sync_once.cmd").read_text(
        encoding="utf-8"
    )
    periodic = (
        ROOT / "delivery/scripts/run_mt5_sync_half_hourly.cmd"
    ).read_text(encoding="utf-8")
    assert "rust_core\\run_once.cmd" in once
    assert "rust_core\\run_half_hourly.cmd" in periodic
    assert (ROOT / "run_mt5_sync_half_hourly.bat").is_file()
    assert (ROOT / "run_mt5_sync_once.bat").is_file()
    assert (ROOT / "setup_new_machine.cmd").is_file()


def test_active_docs_use_real_relative_entries_and_no_machine_path() -> None:
    readme = (ROOT / "delivery/README.md").read_text(encoding="utf-8")
    quickstart = (ROOT / "delivery/docs/NEW_MACHINE_QUICKSTART.md").read_text(
        encoding="utf-8"
    )
    runbook = (ROOT / "docs/A_SHARE_PRODUCTION_RUNBOOK.md").read_text(
        encoding="utf-8"
    )
    for text in (readme, quickstart):
        assert "setup_new_machine.cmd" in text
        assert "run_mt5_sync_once.bat" in text
        assert "run_mt5_sync_half_hourly.bat" in text
    assert "D:\\trading" not in runbook
    assert "Resolve-Path" in runbook


def test_verify_clone_tracks_the_neutral_regression_fixture_name() -> None:
    verify_clone = (ROOT / "scripts/verify_clone.py").read_text(encoding="utf-8")
    assert "same_level_l1_minor_endpoint_regression.json" in verify_clone
    assert "nasdaq100_l1_minor_endpoint_1212_1222.json" not in verify_clone


def test_sidepath_contract_profile_is_centralized() -> None:
    sys.path.insert(0, str(ROOT / "delivery" / "src"))
    from chan_recursive_engine.production_api import expected_mt5_output_files

    assert len(expected_mt5_output_files("sidepath")) == 12
    assert len(expected_mt5_output_files("legacy")) == 5
    assert len(expected_mt5_output_files("shadow")) == 5



def test_sync_from_ver7_is_explicit_dry_run_and_fail_closed(tmp_path: Path, monkeypatch) -> None:
    script_path = ROOT / "scripts/_sync_from_ver7.py"
    script = script_path.read_text(encoding="utf-8")
    assert "--source" in script
    assert "--destination" in script
    assert "--confirm-maintenance" in script
    assert "required=True" in script
    assert "if not confirm_maintenance" in script
    assert "git" in script and "status" in script and "--porcelain" in script
    assert "source == destination" in script or "source.resolve() == destination.resolve()" in script
    assert "V7 = Path(r\"D:\\trading\\chan.py_ver7\")" not in script
    assert "V8 = Path(r\"D:\\trading\\chan.py_ver8\")" not in script

    spec = importlib.util.spec_from_file_location("_sync_from_ver7_test", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = tmp_path / "source"
    (source / "delivery" / "src").mkdir(parents=True)
    (source / "rust_core").mkdir()
    monkeypatch.setattr(module, "_checkout_root", lambda: ROOT)
    monkeypatch.setattr(module, "_git_worktree_is_clean", lambda _path: True)
    called = False

    def forbidden_write() -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(module, "run_confirmed_sync", forbidden_write)
    assert module.main(["--source", str(source), "--destination", str(ROOT)]) == 0
    assert called is False

    monkeypatch.setattr(module, "_git_worktree_is_clean", lambda _path: False)
    assert module.main(
        ["--source", str(source), "--destination", str(ROOT), "--confirm-maintenance"]
    ) == 2
    assert module.main(["--source", str(ROOT), "--destination", str(ROOT)]) == 2



def test_sync_from_ver7_transform_text_preserves_windows_paths() -> None:
    script_path = ROOT / "scripts/_sync_from_ver7.py"
    spec = importlib.util.spec_from_file_location("_sync_from_ver7_transform_test", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.DESTINATION = Path(r"C:\Users\alice\chan.py_ver8")
    source = r"legacy=D:\trading\chan.py_ver7; old=D:/trading/chan.py_ver6"
    output = module.transform_text(source)
    expected = r"legacy=C:\Users\alice\chan.py_ver8; old=C:\Users\alice\chan.py_ver8"
    assert output == expected
