from __future__ import annotations

import importlib.util
import json
import sys
import types
import uuid
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "run_l0_to_l4_sidepath_batch.py"
SCRIPTS_DIR = SCRIPT_PATH.parent


def _load_sidepath_batch_module(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.syspath_prepend(str(SCRIPTS_DIR))
    module_name = f"test_sidepath_batch_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(module_name, SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_l0_full(main_output_dir: Path, stub: str, *, segments: list[dict] | None = None) -> Path:
    symbol_dir = main_output_dir / stub
    symbol_dir.mkdir(parents=True, exist_ok=True)
    source_path = symbol_dir / f"{stub}_L0_full.json"
    source_path.write_text(
        json.dumps({"segments": segments or [{"idx": 1}]}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return source_path


def test_shadow_mode_is_default_and_never_passes_mt5_files_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_sidepath_batch_module(monkeypatch)
    main_output_dir = tmp_path / "main"
    output_root = tmp_path / "sidepath"
    shadow_root = tmp_path / "shadow"
    mt5_files_dir = tmp_path / "mt5"
    stub = "EURUSD_KL_TYPE_K_1M"
    _write_l0_full(main_output_dir, stub)

    captured: list[dict] = []

    def fake_job(segments, **kwargs):
        captured.append({"segments": list(segments), **kwargs})
        return {
            "status": "complete",
            "manifest": {"quality_gate": {"sidepath_core_stable": True}},
            "progress_path": str(output_root / "progress.json"),
            "mt5_published_paths": {},
        }

    monkeypatch.setattr(module, "run_l0_to_l4_sidepath_job", fake_job)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_l0_to_l4_sidepath_batch.py",
            "--main-output-dir",
            str(main_output_dir),
            "--output-root",
            str(output_root),
            "--shadow-root",
            str(shadow_root),
            "--mt5-files-dir",
            str(mt5_files_dir),
            "--symbols",
            "EURUSD",
            "--base-levels",
            "1M",
        ],
    )

    module.main()

    assert len(captured) == 1
    assert captured[0]["stub"] == stub
    assert captured[0]["mt5_shadow_dir"] == shadow_root / stub
    assert "mt5_publish_dir" not in captured[0]

    manifest = json.loads((output_root / "sidepath_batch_manifest.json").read_text(encoding="utf-8"))
    assert manifest["publish_mode"] == "shadow"
    assert manifest["official_published_count"] == 0
    assert manifest["results"][0]["publish_mode"] == "shadow"
    assert manifest["results"][0]["official_published_count"] == 0
    assert manifest["health"]["mt5_publish_enabled"] is False


def test_official_mode_publishes_bundle_after_isolated_job(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_sidepath_batch_module(monkeypatch)
    main_output_dir = tmp_path / "main"
    output_root = tmp_path / "sidepath"
    mt5_files_dir = tmp_path / "mt5"
    stub = "EURUSD_KL_TYPE_K_1M"
    _write_l0_full(main_output_dir, stub)

    job_calls: list[dict] = []

    def fake_job(segments, **kwargs):
        job_calls.append({"segments": list(segments), **kwargs})
        output_dir = Path(kwargs["output_dir"])
        output_dir.mkdir(parents=True, exist_ok=True)
        bundle = {
            "symbol": kwargs["symbol"],
            "base_level": kwargs["base_level"],
            "contract_validation": {"passed": True},
            "manifest": {
                "contract_validation": {"passed": True},
                "quality_gate": {"sidepath_core_stable": True},
            },
        }
        (output_dir / f"{kwargs['stub']}_L0_to_L4_sidepath_full.json").write_text(
            json.dumps(bundle, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return {
            "status": "complete",
            "manifest": {"quality_gate": {"sidepath_core_stable": True}},
            "progress_path": str(output_dir / "progress.json"),
            "mt5_published_paths": {},
        }

    publish_calls: list[dict] = []
    official_module = types.ModuleType("chan_recursive_engine.pipeline.official_same_level_delivery")

    def publish_official_same_level_bundle(bundle, *, output_dir, mt5_dir, stub):
        canonical_dir = Path(output_dir)
        canonical_dir.mkdir(parents=True, exist_ok=True)
        mt5_files_dir = Path(mt5_dir)
        mt5_files_dir.mkdir(parents=True, exist_ok=True)
        canonical_file = canonical_dir / f"{stub}_official.json"
        mt5_file = mt5_files_dir / f"{stub}_official.json"
        canonical_file.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
        mt5_file.write_text(json.dumps({"stub": stub}, ensure_ascii=False), encoding="utf-8")
        publish_calls.append(
            {
                "stub": stub,
                "main_output_dir": canonical_dir,
                "mt5_files_dir": mt5_files_dir,
            }
        )
        return {
            "official_published_count": module.EXPECTED_OFFICIAL_PUBLISHED_OUTPUTS_PER_JOB,
            "published_paths": [str(canonical_file)],
            "mt5_published_paths": [str(mt5_file)],
        }

    official_module.publish_official_same_level_bundle = publish_official_same_level_bundle
    monkeypatch.setattr(module, "run_l0_to_l4_sidepath_job", fake_job)
    monkeypatch.setitem(
        sys.modules,
        "chan_recursive_engine.pipeline.official_same_level_delivery",
        official_module,
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_l0_to_l4_sidepath_batch.py",
            "--main-output-dir",
            str(main_output_dir),
            "--output-root",
            str(output_root),
            "--mt5-files-dir",
            str(mt5_files_dir),
            "--publish-mode",
            "official",
            "--symbols",
            "EURUSD",
            "--base-levels",
            "1M",
        ],
    )

    module.main()

    assert len(job_calls) == 1
    assert job_calls[0]["stub"] == stub
    assert job_calls[0]["mt5_shadow_dir"] is None
    assert "mt5_publish_dir" not in job_calls[0]
    assert len(publish_calls) == 1
    assert publish_calls[0]["main_output_dir"] == main_output_dir / stub
    assert publish_calls[0]["mt5_files_dir"] == mt5_files_dir
    assert (main_output_dir / stub / f"{stub}_official.json").is_file()
    assert (mt5_files_dir / f"{stub}_official.json").is_file()

    manifest = json.loads((output_root / "sidepath_batch_manifest.json").read_text(encoding="utf-8"))
    assert manifest["publish_mode"] == "official"
    assert manifest["official_published_count"] == module.EXPECTED_OFFICIAL_PUBLISHED_OUTPUTS_PER_JOB
    assert manifest["results"][0]["publish_mode"] == "official"
    assert manifest["results"][0]["official_published_count"] == module.EXPECTED_OFFICIAL_PUBLISHED_OUTPUTS_PER_JOB
    assert manifest["health"]["mt5_publish_enabled"] is True
    assert manifest["health"]["mt5_publish_complete"] is True


def test_missing_input_is_nonzero_in_strict_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_sidepath_batch_module(monkeypatch)
    main_output_dir = tmp_path / "main"
    output_root = tmp_path / "sidepath"
    main_output_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_l0_to_l4_sidepath_batch.py",
            "--main-output-dir",
            str(main_output_dir),
            "--output-root",
            str(output_root),
            "--symbols",
            "EURUSD",
            "--base-levels",
            "1M",
            "--strict",
        ],
    )

    with pytest.raises(SystemExit) as exc_info:
        module.main()

    assert exc_info.value.code == 1
    manifest = json.loads((output_root / "sidepath_batch_manifest.json").read_text(encoding="utf-8"))
    assert manifest["publish_mode"] == "shadow"
    assert manifest["status"] == "partial"
    assert manifest["skipped_count"] == 1
    assert manifest["results"][0]["status"] == "skipped"


def test_scanning_finds_precise_l0_full_when_stub_candidates_are_wrong(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_sidepath_batch_module(monkeypatch)
    main_output_dir = tmp_path / "main"
    output_root = tmp_path / "sidepath"
    shadow_root = tmp_path / "shadow"
    raw_symbol = "中证A50/主连"
    actual_stub = "中证A50_主连_KL_TYPE_K_1M"
    _write_l0_full(main_output_dir, actual_stub)

    captured_stubs: list[str] = []

    def fake_job(segments, **kwargs):
        captured_stubs.append(kwargs["stub"])
        return {
            "status": "complete",
            "manifest": {"quality_gate": {"sidepath_core_stable": True}},
            "progress_path": str(output_root / "progress.json"),
            "mt5_published_paths": {},
        }

    monkeypatch.setattr(module, "_build_stub_candidates", lambda symbol, base_level: ["WRONG_KL_TYPE_K_1M"])
    monkeypatch.setattr(module, "run_l0_to_l4_sidepath_job", fake_job)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_l0_to_l4_sidepath_batch.py",
            "--main-output-dir",
            str(main_output_dir),
            "--output-root",
            str(output_root),
            "--shadow-root",
            str(shadow_root),
            "--symbols",
            raw_symbol,
            "--base-levels",
            "1M",
        ],
    )

    module.main()

    assert captured_stubs == [actual_stub]
    manifest = json.loads((output_root / "sidepath_batch_manifest.json").read_text(encoding="utf-8"))
    assert manifest["results"][0]["stub"] == actual_stub
