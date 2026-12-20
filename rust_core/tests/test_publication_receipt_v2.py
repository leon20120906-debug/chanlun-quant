from __future__ import annotations

import json
import hashlib
import os
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _seed_receipt_tree(
    tmp_path: Path, stub: str = "XAUUSD_KL_TYPE_K_1M"
) -> tuple[object, dict[str, Path], dict]:
    from mt5_sync_support import higher_level as module

    symbol_dir = tmp_path / "symbol"
    mt5_dir = tmp_path / "mt5"
    audit_dir = symbol_dir / module.SIDEPATH_AUDIT_DIRNAME
    symbol_dir.mkdir(parents=True)
    mt5_dir.mkdir(parents=True)
    audit_dir.mkdir(parents=True)

    for name in module._official_local_names(stub):
        (symbol_dir / name).write_text(json.dumps({"name": name}), encoding="utf-8")
    for name in module._official_mt5_names(stub):
        (mt5_dir / name).write_text(json.dumps({"name": name}), encoding="utf-8")

    manifest = {
        "output_scope": module.MT5_L2_OUTPUT_SCOPE,
        "revision": "sha256:manifest",
        "input_revision": "sha256:input",
        "quality_gate": {"sidepath_production_ready": True},
    }
    state = {
        "output_scope": module.MT5_L2_OUTPUT_SCOPE,
        "revision": "sha256:state",
        "current_manifest_revision": "sha256:manifest",
        "market_input_revision": "sha256:market",
        "incremental_scope": "pending_only",
    }
    (symbol_dir / f"{stub}_L0_to_L4_sidepath_state.json").write_text(
        json.dumps(state), encoding="utf-8"
    )
    (symbol_dir / f"{stub}_L0_to_L4_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    audit_manifest_name = f"{stub}_L0_to_L4_sidepath_manifest.json"
    (audit_dir / audit_manifest_name).write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    # The remaining observer state files are part of the receipt's state
    # scope, even when they contain only an empty initial snapshot.
    for name in (
        f"{stub}_bsp_online_state.json",
        f"{stub}_bsp_macd_early_warning_state.json",
        f"{stub}_bsp_prewatch_state.json",
        f"{stub}_fractal_bsp_state.json",
        f"{stub}_live_bsp.json",
        f"{stub}_market_structure_snapshot.json",
    ):
        (symbol_dir / name).write_text("{}", encoding="utf-8")

    receipt = module._build_publication_receipt(
        symbol_dir=symbol_dir,
        mt5_dir=mt5_dir,
        audit_dir=audit_dir,
        stub=stub,
        manifest=manifest,
        state=state,
        market_input_revision="sha256:market",
        audit_names=[audit_manifest_name],
        generation="sha256:generation",
    )
    assert receipt is not None
    receipt_path = module._publication_receipt_path(symbol_dir, stub)
    module._atomic_write_json_file(receipt_path, receipt)
    paths = {
        "symbol_dir": symbol_dir,
        "mt5_dir": mt5_dir,
        "audit_dir": audit_dir,
        "receipt": receipt_path,
    }
    return module, paths, {
        "stub": stub,
        "manifest": manifest,
        "state": state,
        "audit_name": audit_manifest_name,
    }


def test_bsp_rule_upgrade_expires_signals_without_invalidating_structure(tmp_path):
    module, paths, metadata = _seed_receipt_tree(tmp_path)
    receipt = json.loads(paths["receipt"].read_text(encoding="utf-8"))
    assert module._bsp_receipt_rules_are_current(receipt)
    assert _proof(module, paths, metadata)[0] is True
    receipt["bsp_rules_revision"] = "chan-l1-bsp-history-all-families-current-nesting-l0-movement-v10"
    receipt["self_revision"] = module._receipt_self_revision(receipt)
    module._atomic_write_json_file(paths["receipt"], receipt)
    assert module._receipt_is_trusted(receipt)
    assert _proof(module, paths, metadata)[0] is True
    assert not module._bsp_receipt_rules_are_current(receipt)
    assert not module._bsp_receipt_rules_are_current({})


def _proof(module, paths: dict[str, Path], metadata: dict, **kwargs) -> tuple:
    return module._cache_proof_is_valid(
        symbol_dir=paths["symbol_dir"],
        mt5_dir=paths["mt5_dir"],
        audit_dir=paths["audit_dir"],
        stub=metadata["stub"],
        current_input_revision="sha256:input",
        current_market_input_revision="sha256:market",
        **kwargs,
    )


def test_old_signal_receipt_proves_only_structure_and_new_receipt_binds_the_compatibility_chart(tmp_path):
    module, paths, metadata = _seed_receipt_tree(tmp_path)
    new = json.loads(paths["receipt"].read_text(encoding="utf-8"))
    chart = f"{metadata['stub']}_bsp_chart.json"
    (paths["mt5_dir"] / chart).unlink()
    assert not _proof(module, paths, metadata)[0]
    old = {**new, "fractal_signal_revision": "old-l0"}
    old.pop("bsp_analysis_path")
    old["required_files"] = [row for row in new["required_files"] if row["name"] != chart]
    old["self_revision"] = module._receipt_self_revision(old)
    module._atomic_write_json_file(paths["receipt"], old)
    assert _proof(module, paths, metadata)[0]
    assert not module._bsp_receipt_rules_are_current(old)


@pytest.mark.parametrize("symbol", ["XAUUSD", "EURUSD"])
def test_legacy_checkpoint_migrates_without_retroactive_display_requirement(tmp_path, symbol):
    module, paths, metadata = _seed_receipt_tree(tmp_path, f"{symbol}_KL_TYPE_K_1M")
    stub = metadata["stub"]
    display_name = f"{stub}_live_nesting.json"
    receipt = json.loads(paths["receipt"].read_text(encoding="utf-8"))
    receipt["file_contract_version"] = 2
    receipt.pop("bsp_analysis_path")
    receipt["required_files"] = [
        row for row in receipt["required_files"]
        if (row["scope"], row["name"]) != ("mt5", display_name)
    ]
    receipt["self_revision"] = module._receipt_self_revision(receipt)
    module._atomic_write_json_file(paths["receipt"], receipt)
    display_path = paths["mt5_dir"] / display_name
    display_path.unlink(missing_ok=True)
    before = paths["receipt"].read_bytes()

    # Every symbol can migrate a verified v2 checkpoint. A current cache hit
    # and a new receipt require the complete set of display files.
    assert not _proof(module, paths, metadata)[0]
    assert module._verify_pending_checkpoint(
        symbol_dir=paths["symbol_dir"], mt5_dir=paths["mt5_dir"], stub=stub,
        previous_state=metadata["state"], baseline_bundle=None,
    ) is None
    assert paths["receipt"].read_bytes() == before
    build_kwargs = dict(
        symbol_dir=paths["symbol_dir"], mt5_dir=paths["mt5_dir"],
        audit_dir=paths["audit_dir"], stub=stub, manifest=metadata["manifest"],
        state=metadata["state"], market_input_revision="sha256:market",
        audit_names=[metadata["audit_name"]],
    )
    assert module._build_publication_receipt(**build_kwargs) is None
    display_path.write_text("{}", encoding="utf-8")
    current = module._build_publication_receipt(**build_kwargs)
    assert current["file_contract_version"] == module.PUBLICATION_FILE_CONTRACT_VERSION


@pytest.mark.parametrize("failure", [
    "current_missing_display_entry", "legacy_missing_core_entry",
    "legacy_bound_display_missing", "legacy_core_corrupt", "legacy_untrusted",
])
def test_legacy_checkpoint_compatibility_preserves_file_guards(tmp_path, failure):
    module, paths, metadata = _seed_receipt_tree(tmp_path)
    receipt = json.loads(paths["receipt"].read_text(encoding="utf-8"))
    stub = metadata["stub"]
    display = f"{stub}_live_nesting.json"
    if failure != "current_missing_display_entry":
        receipt["file_contract_version"] = 2
        receipt.pop("bsp_analysis_path")
    if failure != "legacy_bound_display_missing":
        receipt["required_files"] = [
            row for row in receipt["required_files"]
            if (row["scope"], row["name"]) != ("mt5", display)
        ]
    if failure == "legacy_missing_core_entry":
        receipt["required_files"] = [
            row for row in receipt["required_files"]
            if (row["scope"], row["name"]) != ("mt5", f"{stub}_L0.json")
        ]
    elif failure == "legacy_bound_display_missing":
        (paths["mt5_dir"] / display).unlink()
    elif failure == "legacy_core_corrupt":
        (paths["mt5_dir"] / f"{stub}_L0.json").write_text("corrupt", encoding="utf-8")
    receipt["self_revision"] = module._receipt_self_revision(receipt)
    if failure == "legacy_untrusted":
        receipt["self_revision"] = "sha256:untrusted"
    module._atomic_write_json_file(paths["receipt"], receipt)
    assert _proof(module, paths, metadata, allow_legacy_checkpoint=True)[0] is False


def test_receipt_v2_unchanged_stats_do_not_hash_any_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module, paths, metadata = _seed_receipt_tree(tmp_path)
    calls: list[Path] = []

    def counted(path: Path):  # type: ignore[no-untyped-def]
        calls.append(Path(path))
        return module._stream_sha256(path)

    monkeypatch.setattr(module, "_stream_sha256", counted)
    valid, *_ = _proof(module, paths, metadata)

    assert valid is True
    assert calls == []


def test_receipt_v2_stat_change_hashes_only_that_file_and_refreshes_mtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module, paths, metadata = _seed_receipt_tree(tmp_path)
    target = paths["mt5_dir"] / module._official_mt5_names(metadata["stub"])[0]
    before = json.loads(paths["receipt"].read_text(encoding="utf-8"))
    old_mtime = int(
        next(
            row["mtime_ns"]
            for row in before["required_files"]
            if row["scope"] == "mt5" and row["name"] == target.name
        )
    )
    os.utime(target, ns=(old_mtime + 1_000_000, old_mtime + 1_000_000))
    calls: list[Path] = []
    real_hash = module._stream_sha256

    def counted(path: Path):  # type: ignore[no-untyped-def]
        calls.append(Path(path))
        return real_hash(path)

    monkeypatch.setattr(module, "_stream_sha256", counted)
    valid, *_ = _proof(module, paths, metadata)

    assert valid is True
    assert calls == [target]
    after = json.loads(paths["receipt"].read_text(encoding="utf-8"))
    refreshed = next(
        row
        for row in after["required_files"]
        if row["scope"] == "mt5" and row["name"] == target.name
    )
    assert refreshed["mtime_ns"] == target.stat().st_mtime_ns
    assert after["self_revision"] == module._receipt_self_revision(after)


@pytest.mark.parametrize("scope", ["local", "mt5"])
def test_receipt_v2_missing_or_corrupt_published_file_fails_closed(
    tmp_path: Path, scope: str
) -> None:
    module, paths, metadata = _seed_receipt_tree(tmp_path)
    name = (
        module._official_local_names(metadata["stub"])[0]
        if scope == "local"
        else module._official_mt5_names(metadata["stub"])[0]
    )
    path = paths["symbol_dir" if scope == "local" else "mt5_dir"] / name
    if scope == "local":
        path.unlink()
    else:
        path.write_text('{"corrupt":true}', encoding="utf-8")
    valid, *_ = _proof(module, paths, metadata)

    assert valid is False


def test_untrusted_receipt_does_not_accept_matching_mtime_without_hashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module, paths, metadata = _seed_receipt_tree(tmp_path)
    payload = json.loads(paths["receipt"].read_text(encoding="utf-8"))
    payload["self_revision"] = "sha256:untrusted"
    module._atomic_write_json_file(paths["receipt"], payload)
    calls: list[Path] = []
    real_hash = module._stream_sha256

    def counted(path: Path):  # type: ignore[no-untyped-def]
        calls.append(Path(path))
        return real_hash(path)

    monkeypatch.setattr(module, "_stream_sha256", counted)
    valid, *_ = _proof(module, paths, metadata)

    assert valid is True
    assert len(calls) == len(payload["required_files"])
    refreshed = json.loads(paths["receipt"].read_text(encoding="utf-8"))
    assert refreshed["self_revision"] == module._receipt_self_revision(refreshed)


def test_staging_hash_is_derived_from_serialized_bytes_once(tmp_path: Path) -> None:
    from chan_recursive_engine.pipeline import official_same_level_delivery as official

    payload = {"value": [1, 2, 3]}
    transaction = official._begin_publish_transaction(
        tmp_path,
        stub="XAUUSD_KL_TYPE_K_1M",
        label="receipt_test",
        payloads={"sample": ("sample.json", payload)},
        order=("sample",),
    )
    try:
        encoded = (Path(transaction["stage_dir"]) / "sample.json").read_bytes()
        entry = transaction["staged_file_hashes"]["sample.json"]
        assert entry["size"] == len(encoded)
        assert entry["sha256"] == "sha256:" + hashlib.sha256(encoded).hexdigest()
    finally:
        official._cleanup_dir(Path(transaction["stage_dir"]))
        official._cleanup_dir(Path(transaction["rollback_dir"]))
