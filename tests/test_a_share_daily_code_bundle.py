from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from a_share import daily_code_bundle as bundles  # noqa: E402
from a_share import run_daily_durable as durable  # noqa: E402


pytestmark = pytest.mark.skipif(
    os.name != "nt", reason="the durable daily bundle is Windows-specific"
)


def _copy_source_fixture(destination: Path) -> Path:
    source = destination / "source"
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    shutil.copytree(ROOT / "delivery" / "src", source / "delivery" / "src", ignore=ignore)
    shutil.copytree(ROOT / "rust_core" / "src", source / "rust_core" / "src", ignore=ignore)
    (source / "scripts" / "a_share").mkdir(parents=True)
    shutil.copy2(ROOT / "scripts" / "_paths.py", source / "scripts" / "_paths.py")
    for path in (ROOT / "scripts" / "a_share").glob("*.py"):
        shutil.copy2(path, source / "scripts" / "a_share" / path.name)
    (source / "rust_core" / "config").mkdir(parents=True)
    for name in (
        "a_share_daily_scanner.json",
        "a_share_trading_calendar_2026.json",
    ):
        shutil.copy2(
            ROOT / "rust_core" / "config" / name,
            source / "rust_core" / "config" / name,
        )
    shutil.copy2(
        ROOT / "rust_core" / "Cargo.toml", source / "rust_core" / "Cargo.toml"
    )
    release = source / "rust_core" / "target" / "release"
    release.mkdir(parents=True)
    for path in (ROOT / "rust_core" / "target" / "release").iterdir():
        if path.is_file() and (
            path.name in {"seg_runner.exe", "cache_filter.exe", "chan_py.dll"}
            or path.suffix.lower() == ".dll"
        ):
            shutil.copy2(path, release / path.name)
    return source


def _probe_bundle(bundle_root: Path) -> dict:
    script = r"""
import json
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path[:0] = [
    str(root / "scripts"),
    str(root / "delivery" / "src"),
    str(root / "rust_core" / "src"),
]
from chan_recursive_engine import production_api
import a_share_scanner
import mt5_sync_support
from a_share_scanner.run_revision import (
    capture_run_revision,
    validate_current_run_revision,
)

config = root / "rust_core" / "config" / "a_share_daily_scanner.json"
captured = capture_run_revision(config_path=config)
validated = validate_current_run_revision(captured, config_path=config)
origins = {
    "production_api": str(Path(production_api.__file__).resolve()),
    "a_share_scanner": str(Path(a_share_scanner.__file__).resolve()),
    "mt5_sync_support": str(Path(mt5_sync_support.__file__).resolve()),
}
source_paths = [str(value["path"]) for value in captured["source_files"].values()]
print(json.dumps({
    "origins": origins,
    "all_origins_frozen": all(Path(value).is_relative_to(root) for value in origins.values()),
    "all_revision_sources_frozen": all(Path(value).resolve().is_relative_to(root) for value in source_paths),
    "revision_validated": captured["run_revision_id"] == validated["run_revision_id"],
    "config_path": captured["config"]["path"],
}, sort_keys=True))
"""
    environment = dict(os.environ)
    environment.pop("PYTHONPATH", None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PYTHONNOUSERSITE"] = "1"
    environment["CHAN_INCREMENTAL_SCOPE"] = "off"
    completed = subprocess.run(
        [sys.executable, "-B", "-c", script, str(bundle_root)],
        cwd=bundle_root,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    assert lines, completed.stderr
    return json.loads(lines[-1])


def test_bundle_is_content_addressed_isolated_and_tamper_evident(tmp_path: Path) -> None:
    source = _copy_source_fixture(tmp_path)
    # Keep the content-addressed root short enough for legacy Windows MAX_PATH;
    # pytest's basetemp is already isolated and located on D:.
    store = tmp_path.parent / "b"
    config = source / "rust_core" / "config" / "a_share_daily_scanner.json"
    calendar = source / "rust_core" / "config" / "a_share_trading_calendar_2026.json"

    first = bundles.build_bundle(
        source_root=source,
        bundle_base=store,
        config_path=config,
        calendar_path=calendar,
    )
    second = bundles.build_bundle(
        source_root=source,
        bundle_base=store,
        config_path=config,
        calendar_path=calendar,
    )
    assert second["bundle_id"] == first["bundle_id"]
    assert second["bundle_root"] == first["bundle_root"]

    bundle_root = Path(first["bundle_root"])
    manifest_path = Path(first["manifest_path"])
    assert bundle_root == store / first["bundle_id"] / "repo"
    assert not (bundle_root / "config" / "telegram.local.json").exists()
    assert not (bundle_root / "var").exists()
    assert not (bundle_root / "data").exists()
    assert not (bundle_root / "tests").exists()

    fixture_production_api = (
        source / "delivery" / "src" / "chan_recursive_engine" / "production_api.py"
    )
    frozen_production_api = (
        bundle_root
        / "delivery"
        / "src"
        / "chan_recursive_engine"
        / "production_api.py"
    )
    frozen_before = frozen_production_api.read_bytes()
    fixture_production_api.write_bytes(
        fixture_production_api.read_bytes() + b"\n# isolated fixture mutation\n"
    )
    assert frozen_production_api.read_bytes() == frozen_before

    probe = _probe_bundle(bundle_root)
    assert probe["all_origins_frozen"] is True
    assert probe["all_revision_sources_frozen"] is True
    assert probe["revision_validated"] is True
    assert Path(probe["config_path"]) == (
        bundle_root / "rust_core" / "config" / "a_share_daily_scanner.json"
    )
    bundles.verify_bundle(
        bundle_root, manifest_path, expected_id=str(first["bundle_id"])
    )

    frozen_production_api.write_bytes(frozen_before + b"\n# tampered bundle\n")
    with pytest.raises(bundles.CodeBundleError, match="content mismatch"):
        bundles.verify_bundle(
            bundle_root, manifest_path, expected_id=str(first["bundle_id"])
        )


def test_worker_argv_remaps_only_frozen_inputs(tmp_path: Path) -> None:
    raw = [
        "--trade-date",
        "2026-11-06",
        "--config",
        str(tmp_path / "live-config.json"),
        "--calendar",
        str(tmp_path / "live-calendar.json"),
        "--runtime-root",
        str(tmp_path / "runtime"),
        "--state-root",
        str(tmp_path / "state"),
        "--cache-root",
        str(tmp_path / "cache"),
        "--output-root",
        str(tmp_path / "output"),
        "--universe-csv",
        str(tmp_path / "universe.csv"),
        "--telegram-config",
        str(tmp_path / "telegram.local.json"),
        "--no-send",
    ]
    args = durable.daily._parser().parse_args(raw)
    normalized = durable._normalized_argv(raw, args, "2026-11-06")
    bundle_root = (tmp_path / "bundle" / "repo").resolve()
    worker = durable._remap_frozen_inputs(normalized, bundle_root)

    def option_map(values: list[str]) -> dict[str, str]:
        return {
            option: values[values.index(option) + 1]
            for option, _field in durable.PATH_ARGUMENTS
        }

    original_paths = option_map(normalized)
    worker_paths = option_map(worker)
    assert worker_paths["--config"] == str(
        bundle_root / "rust_core" / "config" / "a_share_daily_scanner.json"
    )
    assert worker_paths["--calendar"] == str(
        bundle_root
        / "rust_core"
        / "config"
        / "a_share_trading_calendar_2026.json"
    )
    for option in original_paths.keys() - {"--config", "--calendar"}:
        assert worker_paths[option] == original_paths[option]
    assert durable._argv_digest(worker) != durable._argv_digest(normalized)


def test_frozen_diagnostics_are_written_outside_bundle_after_late_env_restore(
    tmp_path: Path,
) -> None:
    source = _copy_source_fixture(tmp_path)
    config = source / "rust_core" / "config" / "a_share_daily_scanner.json"
    calendar = source / "rust_core" / "config" / "a_share_trading_calendar_2026.json"
    manifest = bundles.build_bundle(
        source_root=source,
        bundle_base=tmp_path.parent / "diagnostics-bundle",
        config_path=config,
        calendar_path=calendar,
    )
    bundle_root = Path(manifest["bundle_root"])
    diagnostics_root = (tmp_path.parent / "diagnostics-output").resolve()
    assert not (bundle_root / "var").exists()

    script = r"""
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

root = Path(sys.argv[1]).resolve()
diagnostics = Path(sys.argv[2]).resolve()
sys.path[:0] = [
    str(root / "scripts"),
    str(root / "delivery" / "src"),
    str(root / "rust_core" / "src"),
]
from chan_recursive_engine.a_share import baostock_fallback
from chan_recursive_engine.io import data_sources

defaults = {
    "baostock": str(baostock_fallback._RESPONSE_ROOT),
    "tdx": str(data_sources._TDX_REJECTED_RESPONSE_ROOT),
}
os.environ["A_SHARE_DIAGNOSTICS_ROOT"] = str(diagnostics)

def timed_out(command, **kwargs):
    raise subprocess.TimeoutExpired(command, kwargs["timeout"])

baostock_fallback.subprocess.run = timed_out
_response, baostock_path = baostock_fallback.fetch_baostock_response(
    symbol="sh.600060",
    start_dt=datetime(2026, 11, 6),
    end_dt_exclusive=datetime(2026, 11, 7),
    timeout_seconds=5,
)
tdx_path = data_sources._persist_tdx_rejected_response(
    symbol="sh.600060",
    payload={"status": "REJECTED", "raw_pages": []},
)
print(json.dumps({
    "defaults": defaults,
    "baostock_path": str(baostock_path),
    "tdx_path": str(tdx_path),
    "bundle_var_exists": (root / "var").exists(),
}, sort_keys=True))
"""
    environment = dict(os.environ)
    environment.pop("PYTHONPATH", None)
    environment.pop("A_SHARE_DIAGNOSTICS_ROOT", None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PYTHONNOUSERSITE"] = "1"
    completed = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            script,
            str(bundle_root),
            str(diagnostics_root),
        ],
        cwd=bundle_root,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    result = json.loads(lines[-1])

    assert result["defaults"] == {
        "baostock": str(
            bundle_root / "var" / "a_share" / "diagnostics" / "baostock_fallback"
        ),
        "tdx": str(
            bundle_root / "var" / "a_share" / "diagnostics" / "tdx_rejected"
        ),
    }
    baostock_path = Path(result["baostock_path"])
    tdx_path = Path(result["tdx_path"])
    assert baostock_path.is_file() and baostock_path.is_relative_to(
        diagnostics_root / "baostock_fallback"
    )
    assert tdx_path.is_file() and tdx_path.is_relative_to(
        diagnostics_root / "tdx_rejected"
    )
    assert result["bundle_var_exists"] is False
    assert not (bundle_root / "var").exists()
    bundles.verify_bundle(
        bundle_root,
        manifest["manifest_path"],
        expected_id=str(manifest["bundle_id"]),
    )
