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


def _seed_receipt_tree(tmp_path: Path) -> tuple[object, dict[str, Path], dict]:
    from mt5_sync_support import higher_level as module

    stub = "XAUUSD_KL_TYPE_K_1M"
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
        "revision": "sha256:manifest",
        "input_revision": "sha256:input",
    }
    state = {
        "revision": "sha256:state",
        "current_manifest_revision": "sha256:manifest",
        "market_input_revision": "sha256:market",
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


def _proof(module, paths: dict[str, Path], metadata: dict) -> tuple:
    return module._cache_proof_is_valid(
        symbol_dir=paths["symbol_dir"],
        mt5_dir=paths["mt5_dir"],
        audit_dir=paths["audit_dir"],
        stub=metadata["stub"],
        current_input_revision="sha256:input",
        current_market_input_revision="sha256:market",
    )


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
