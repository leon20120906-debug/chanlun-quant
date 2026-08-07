from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
VER5_SRC = (
    ROOT.parents[1]
    / "ver5_delivery_layer"
    / "delivery"
    / "src"
)
for path in (SRC, VER5_SRC):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


def test_post_publish_receipt_failure_rolls_back_all_rename_journals(
    tmp_path: Path,
) -> None:
    from chan_recursive_engine.pipeline import official_same_level_delivery as official
    from mt5_sync_support import higher_level

    symbol_dir = tmp_path / "symbol"
    mt5_dir = tmp_path / "mt5"
    symbol_dir.mkdir()
    mt5_dir.mkdir()
    stub = "XAUUSD_KL_TYPE_K_1M"
    old_local = symbol_dir / f"{stub}_L1.json"
    old_mt5 = mt5_dir / f"{stub}_L1.json"
    old_state = symbol_dir / f"{stub}_state.json"
    old_audit = symbol_dir / "sidepath_audit" / f"{stub}_manifest.json"
    retained_full = symbol_dir / f"{stub}_L0_to_L4_full.json"
    old_files = {
        old_local: b"old-local",
        old_mt5: b"old-mt5",
        old_state: b"old-state",
        old_audit: b"old-audit",
        retained_full: b"old-retained-full" * 100,
    }
    for path, payload in old_files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)

    # Simulate the real publisher's local/MT5 transactions and keep their
    # rollback names alive while the outer state/audit transaction proceeds.
    local_tx = official._begin_publish_transaction(
        symbol_dir,
        stub=stub,
        label="journal_local",
        payloads={"level": (old_local.name, {"new": "local"})},
        order=("level",),
    )
    mt5_tx = official._begin_publish_transaction(
        mt5_dir,
        stub=stub,
        label="journal_mt5",
        payloads={"level": (old_mt5.name, {"new": "mt5"})},
        order=("level",),
    )
    official._commit_publish_transaction(local_tx)
    official._commit_publish_transaction(mt5_tx)
    publication_journal = {
        "transactions": (local_tx, mt5_tx),
        "journal_dir": "",
    }

    state_stage = tmp_path / "state_stage.json"
    audit_stage = tmp_path / "audit_stage.json"
    state_stage.write_bytes(b"new-state")
    audit_stage.write_bytes(b"new-audit")
    commit_journal = higher_level._begin_commit_journal(symbol_dir, stub=stub)
    higher_level._commit_staged_files(
        commit_journal,
        [
            (audit_stage, old_audit),
            (state_stage, old_state),
        ],
    )

    # Failure is injected at the receipt boundary after publisher + state/audit
    # commits.  Both journals must restore every previous byte.
    try:
        raise RuntimeError("injected receipt commit failure")
    except RuntimeError:
        higher_level._rollback_commit_journal(commit_journal)
        official._rollback_publication_journal(publication_journal)

    for path, payload in old_files.items():
        assert path.read_bytes() == payload
    assert commit_journal["rollback_bytes_on_disk"] == 0
    assert commit_journal["rollback_method_counts"]["rename"] == 2
    assert not list(symbol_dir.glob(f".{stub}.production_rollback.*"))
    assert not list(symbol_dir.glob(f".{stub}.journal_local.rollback.*"))
    assert not list(mt5_dir.glob(f".{stub}.journal_mt5.rollback.*"))


def test_state_commit_failure_rolls_back_reverse_rename_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mt5_sync_support import higher_level

    stub = "XAUUSD_KL_TYPE_K_1M"
    root = tmp_path / "symbol"
    root.mkdir()
    first = root / f"{stub}_state_1.json"
    second = root / f"{stub}_state_2.json"
    first.write_text("old-1", encoding="utf-8")
    second.write_text("old-2", encoding="utf-8")
    source1 = tmp_path / "stage_1.json"
    source2 = tmp_path / "stage_2.json"
    source1.write_text("new-1", encoding="utf-8")
    source2.write_text("new-2", encoding="utf-8")

    journal = higher_level._begin_commit_journal(root, stub=stub)
    real_replace = higher_level.os.replace
    failed = False

    def fail_second_once(source: str, destination: str) -> None:
        nonlocal failed
        if Path(destination).name == second.name and not failed:
            failed = True
            raise OSError("injected state commit failure")
        real_replace(source, destination)

    monkeypatch.setattr(higher_level.os, "replace", fail_second_once)
    with pytest.raises(OSError, match="injected state commit failure"):
        higher_level._commit_staged_files(
            journal,
            [(source1, first), (source2, second)],
        )

    assert first.read_text(encoding="utf-8") == "old-1"
    assert second.read_text(encoding="utf-8") == "old-2"
    assert not list(root.glob(f".{stub}.production_rollback.*"))

