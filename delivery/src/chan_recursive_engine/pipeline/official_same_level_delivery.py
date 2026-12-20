"""Official-release adapter for validated same-level sidepath bundles."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any, Mapping

from .same_level_sidepath_contracts import (
    ValidatedSidepathContractProof,
    _manifest_revision,
    validate_l0_to_l4_sidepath_bundle,
)
from .publication_transaction import (
    SidepathPublicationTransaction,
    cleanup_transaction_group,
    commit_transaction_group,
    create_transaction_group,
)


OFFICIAL_ENGINE = "sidepath_same_level"
LEVELS = ("L0", "L1", "L2", "L3", "L4")


def _sidepath_signal_placeholders() -> dict[str, dict[str, Any]]:
    """Fallback for the local-only official BSP event audit."""
    reason = "sidepath_same_level_signal_not_provided"
    return {
        "bsp_events": {
            "schema_version": "chan_bsp_events_v1",
            "status": "unavailable",
            "reason": reason,
            "events": [],
            "triggered_events": [],
        },
    }


def _resolve_signal_payloads(
    signal_payloads: Mapping[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    """Merge caller-supplied signal payloads with safe placeholders."""
    resolved = _sidepath_signal_placeholders()
    if not isinstance(signal_payloads, Mapping):
        return resolved
    for key in ("bsp_events",):
        value = signal_payloads.get(key)
        if isinstance(value, Mapping):
            resolved[key] = dict(value)
    return resolved


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _revision(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8")


def _cleanup_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


def prepare_official_same_level_bundle(bundle: Mapping[str, Any]) -> dict[str, Any]:
    """Bind the canonical official-engine identity before downstream consumers run."""
    # The bundle's level/provenance payload can be tens of MiB for XAUUSD.
    # Only the manifest and generation envelopes are changed here; a shallow
    # top-level copy avoids a second full-memory deepcopy while preserving the
    # caller's nested structures.
    prepared = dict(bundle)
    manifest = dict(prepared.get("manifest") or {})
    manifest["official_engine"] = OFFICIAL_ENGINE
    manifest["revision"] = _manifest_revision(
        {key: value for key, value in manifest.items() if key != "revision"}
    )
    prepared["manifest"] = manifest

    generation = dict(prepared.get("mt5_generation") or {})
    generation["manifest_revision"] = manifest["revision"]
    generation["revision"] = _revision({key: value for key, value in generation.items() if key != "revision"})
    prepared["mt5_generation"] = generation
    return prepared


# Kept as a private alias for callers from earlier local revisions.
_prepare_official_bundle = prepare_official_same_level_bundle


def _build_local_payloads(
    bundle: Mapping[str, Any],
    *,
    stub: str,
    write_full: bool = True,
    signal_payloads: Mapping[str, Any] | None = None,
) -> tuple[dict[str, tuple[str, Any]], tuple[str, ...]]:
    payloads: dict[str, tuple[str, Any]] = {}
    order: list[str] = []
    mt5_segments = bundle.get("mt5_segments_by_level") or {}
    mt5_centers = bundle.get("mt5_centers_by_level") or {}
    for level in LEVELS:
        payload = mt5_segments[level]
        center_payload = mt5_centers[level]
        level_payloads = [
            (level, f"{stub}_{level}.json", payload),
            (f"{level}_centers", f"{stub}_{level}_centers.json", center_payload),
        ]
        if write_full:
            level_payloads.insert(
                1,
                (f"{level}_full", f"{stub}_{level}_full.json", payload),
            )
        for key, filename, value in level_payloads:
            payloads[key] = (filename, value)
            order.append(key)
    payloads["combined"] = (f"{stub}_combined.json", mt5_segments["L1"])
    if write_full:
        payloads["combined_full"] = (f"{stub}_combined_full.json", mt5_segments["L1"])
    payloads["mt5_display"] = (f"{stub}_mt5_display.json", bundle["mt5_combined_display"])
    payloads["generation"] = (f"{stub}_generation.json", bundle["mt5_generation"])
    for key, value in _resolve_signal_payloads(signal_payloads).items():
        payloads[key] = (f"{stub}_{key}.json", value)
    payloads["manifest"] = (f"{stub}_L0_to_L4_manifest.json", bundle["manifest"])
    payloads["provenance"] = (
        f"{stub}_L0_to_L4_provenance.json",
        {
            "schema_version": "same_level_sidepath_provenance_v1",
            "rows": list(bundle.get("provenance") or []),
        },
    )
    payloads["anomalies"] = (
        f"{stub}_L0_to_L4_anomalies.json",
        {
            "schema_version": "same_level_sidepath_anomalies_v1",
            "rows": list(bundle.get("anomalies") or []),
        },
    )
    if write_full:
        payloads["full"] = (f"{stub}_L0_to_L4_full.json", bundle)
    order.extend(("combined", *( ["combined_full"] if write_full else [] ), "mt5_display", "bsp_events", "provenance", "anomalies", *( ["full"] if write_full else [] ), "manifest", "generation"))
    return payloads, tuple(order)


def _build_mt5_payloads(
    bundle: Mapping[str, Any],
    *,
    stub: str,
    signal_payloads: Mapping[str, Any] | None = None,
) -> tuple[dict[str, tuple[str, Any]], tuple[str, ...]]:
    payloads: dict[str, tuple[str, Any]] = {}
    order: list[str] = []
    mt5_segments = bundle.get("mt5_segments_by_level") or {}
    mt5_centers = bundle.get("mt5_centers_by_level") or {}
    for level in LEVELS:
        payloads[level] = (f"{stub}_{level}.json", mt5_segments[level])
        payloads[f"{level}_centers"] = (f"{stub}_{level}_centers.json", mt5_centers[level])
        order.extend((level, f"{level}_centers"))
    payloads["mt5_display"] = (f"{stub}_mt5_display.json", bundle["mt5_combined_display"])
    payloads["generation"] = (f"{stub}_generation.json", bundle["mt5_generation"])
    order.extend(("mt5_display", "generation"))
    return payloads, tuple(order)


def _replace_staged_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    os.replace(source, destination)


def _transaction_api() -> tuple[Any, Any, Any, Any]:
    """Return the delivery-owned canonical WAL API for compatibility helpers."""
    return (
        SidepathPublicationTransaction,
        create_transaction_group,
        commit_transaction_group,
        cleanup_transaction_group,
    )


def _begin_publish_transaction(
    root: Path,
    *,
    stub: str,
    label: str,
    payloads: Mapping[str, tuple[str, Any]],
    order: tuple[str, ...],
    transaction_group: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    root = Path(root)
    transaction_class, _create_group, _commit_group, _cleanup_group = _transaction_api()
    canonical = transaction_class(root, stub=stub, label=label)
    if transaction_group is not None:
        canonical.bind_transaction_group(transaction_group)
    stage_dir = canonical.stage_dir
    rollback_dir = canonical.rollback_dir
    staged_file_hashes: dict[str, dict[str, Any]] = {}
    for key in order:
        filename, value = payloads[key]
        staged = stage_dir / filename
        staged.parent.mkdir(parents=True, exist_ok=True)
        # Serialize once.  The same bytes are atomically published below and
        # can therefore provide the receipt digest without rereading a large
        # staged JSON file after commit.
        if isinstance(value, Mapping) and value.get("schema_version") == "same_level_l0_to_l4_sidepath_bundle_v1":
            from .streamed_receipt_json import write_pretty_bytes
            staged_file_hashes[str(filename)] = write_pretty_bytes(staged, value)
        else:
            encoded = _json_bytes(value)
            staged.write_bytes(encoded)
            staged_file_hashes[str(filename)] = {
                "sha256": "sha256:" + hashlib.sha256(encoded).hexdigest(),
                "size": len(encoded),
            }
    return {
        "root": root,
        "stage_dir": stage_dir,
        "rollback_dir": rollback_dir,
        "payloads": dict(payloads),
        "order": tuple(order),
        "staged_file_hashes": staged_file_hashes,
        "committed": [],
        "published_paths": {},
        "canonical_transaction": canonical,
    }


def _rollback_publish_transaction(transaction: Mapping[str, Any]) -> None:
    canonical = transaction.get("canonical_transaction")
    if canonical is not None:
        canonical.abort()
        return
    _cleanup_dir(Path(transaction["stage_dir"]))
    _cleanup_dir(Path(transaction["rollback_dir"]))


def _finalize_publish_transaction(transaction: Mapping[str, Any]) -> None:
    canonical = transaction.get("canonical_transaction")
    if canonical is not None:
        canonical.finalize()
        return
    _cleanup_dir(Path(transaction["stage_dir"]))
    _cleanup_dir(Path(transaction["rollback_dir"]))


def _rollback_publication_journal(journal: Mapping[str, Any] | None) -> None:
    """Restore committed official files in reverse transaction order."""
    if not isinstance(journal, Mapping):
        return
    try:
        for transaction in reversed(list(journal.get("transactions") or [])):
            if isinstance(transaction, Mapping):
                _rollback_publish_transaction(transaction)
    finally:
        journal_dir = str(journal.get("journal_dir") or "").strip()
        if journal_dir:
            _cleanup_dir(Path(journal_dir))


def _finalize_publication_journal(journal: Mapping[str, Any] | None) -> None:
    """Discard same-volume rollback names after the outer commit succeeds."""
    if not isinstance(journal, Mapping):
        return
    transaction_group = journal.get("transaction_group")
    if isinstance(transaction_group, Mapping):
        _transaction_class, _create_group, commit_group, _cleanup_group = _transaction_api()
        commit_group(transaction_group)
    for transaction in list(journal.get("transactions") or []):
        if isinstance(transaction, Mapping):
            _finalize_publish_transaction(transaction)
    if isinstance(transaction_group, Mapping):
        _transaction_class, _create_group, _commit_group, cleanup_group = _transaction_api()
        cleanup_group(transaction_group)
    journal_dir = str(journal.get("journal_dir") or "").strip()
    if journal_dir:
        _cleanup_dir(Path(journal_dir))


def _commit_publish_transaction(transaction: dict[str, Any]) -> dict[str, str]:
    published_paths: dict[str, str] = {}
    try:
        pairs: list[tuple[Path, Path]] = []
        for key in transaction["order"]:
            filename, _value = transaction["payloads"][key]
            source = Path(transaction["stage_dir"]) / filename
            destination = Path(transaction["root"]) / filename
            pairs.append((source, destination))
            published_paths[key] = str(destination)
        canonical = transaction.get("canonical_transaction")
        if canonical is None:
            raise RuntimeError("official publication is missing canonical WAL transaction")
        canonical.commit(pairs, replace_staged_file=_replace_staged_file)
        transaction["committed"] = [dict(entry) for entry in canonical.entries]
        transaction["published_paths"] = dict(published_paths)
        return dict(published_paths)
    except Exception:
        _rollback_publish_transaction(transaction)
        raise


def publish_official_same_level_bundle(
    bundle: Mapping[str, Any],
    *,
    output_dir: Path,
    mt5_dir: Path | None,
    stub: str,
    write_full: bool = True,
    defer_cleanup: bool = False,
    signal_payloads: Mapping[str, Any] | None = None,
    contract_proof: ValidatedSidepathContractProof | None = None,
    transaction_group: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Publish a validated sidepath bundle under the canonical official filenames.

    Only local ``bsp_events`` are accepted.  BSP/EA publication to MT5 remains
    intentionally disconnected until the new official BSP system is accepted.
    """

    if (
        contract_proof is not None
        and contract_proof.matches(bundle)
        and str((bundle.get("manifest") or {}).get("official_engine") or "")
        == OFFICIAL_ENGINE
    ):
        # ``run_sidepath_high_level`` already prepared this exact object.  Do
        # not create a shallow copy here: object identity is part of the
        # process-local proof contract.
        prepared_bundle = bundle
        validation = contract_proof.validation_for(prepared_bundle)
    else:
        prepared_bundle = prepare_official_same_level_bundle(bundle)
        validation = validate_l0_to_l4_sidepath_bundle(prepared_bundle)
        if contract_proof is not None:
            # A stale proof must never silently become permission to publish.
            # We performed one full validation for diagnostics, then reject the
            # object/revision mismatch instead of accepting a new unbound
            # validation result.
            raise RuntimeError(
                "validated sidepath contract proof was invalidated before "
                "official publication"
            )
    errors = list(validation.get("errors") or [])
    if str((prepared_bundle.get("manifest") or {}).get("official_engine") or "") != OFFICIAL_ENGINE:
        errors.append(f"manifest official_engine must equal {OFFICIAL_ENGINE}")
    if errors:
        validation = {
            **dict(validation),
            "passed": False,
            "error_count": len(errors),
            "errors": errors,
        }
        raise RuntimeError(
            "official same-level validation failed: "
            + "; ".join(str(item) for item in errors[:10])
        )

    output_dir = Path(output_dir)
    mt5_path = Path(mt5_dir) if mt5_dir is not None else None
    resolved_signals = _resolve_signal_payloads(signal_payloads)
    local_payloads, local_order = _build_local_payloads(
        prepared_bundle,
        stub=stub,
        write_full=bool(write_full),
        signal_payloads=resolved_signals,
    )
    mt5_payloads, mt5_order = _build_mt5_payloads(
        prepared_bundle,
        stub=stub,
        signal_payloads=resolved_signals,
    )
    same_root = mt5_path is not None and output_dir.resolve() == mt5_path.resolve()
    _transaction_class, create_group, commit_group, cleanup_group = _transaction_api()
    resolved_group = (
        dict(transaction_group)
        if isinstance(transaction_group, Mapping)
        else create_group(output_dir, stub=stub)
    )

    local_tx = _begin_publish_transaction(
        output_dir,
        stub=stub,
        label="official_same_level_output",
        payloads=local_payloads,
        order=local_order,
        transaction_group=resolved_group,
    )
    mt5_tx = None
    if mt5_path is not None and not same_root:
        mt5_tx = _begin_publish_transaction(
            mt5_path,
            stub=stub,
            label="official_same_level_mt5",
            payloads=mt5_payloads,
            order=mt5_order,
            transaction_group=resolved_group,
        )

    committed: list[dict[str, Any]] = []
    pending = [local_tx, *( [mt5_tx] if mt5_tx is not None else [] )]
    try:
        published_paths = _commit_publish_transaction(local_tx)
        committed.append(local_tx)
        if mt5_tx is not None:
            mt5_published_paths = _commit_publish_transaction(mt5_tx)
            committed.append(mt5_tx)
        elif mt5_path is not None:
            mt5_published_paths = {key: published_paths[key] for key in mt5_order}
        else:
            mt5_published_paths = {}
        publication_journal = {
            "transactions": tuple(committed),
            "journal_dir": "",
            "transaction_group": resolved_group,
        }
        if not defer_cleanup:
            _finalize_publication_journal(publication_journal)
        return {
            "status": "published",
            "official_engine": OFFICIAL_ENGINE,
            "validation": validation,
            "manifest_revision": prepared_bundle["manifest"]["revision"],
            "generation_revision": prepared_bundle["mt5_generation"]["revision"],
            "published_paths": published_paths,
            "mt5_published_paths": mt5_published_paths,
            "staged_file_hashes": {
                "local": dict(local_tx.get("staged_file_hashes") or {}),
                "mt5": (
                    dict(mt5_tx.get("staged_file_hashes") or {})
                    if mt5_tx is not None
                    else dict(local_tx.get("staged_file_hashes") or {})
                ),
            },
            **(
                {"publication_journal": publication_journal}
                if defer_cleanup
                else {}
            ),
            "signal_payloads": resolved_signals,
        }
    except Exception:
        for transaction in reversed(committed):
            _rollback_publish_transaction(transaction)
        for transaction in pending:
            if transaction not in committed:
                _finalize_publish_transaction(transaction)
        raise


__all__ = [
    "_finalize_publication_journal",
    "_rollback_publication_journal",
    "prepare_official_same_level_bundle",
    "publish_official_same_level_bundle",
]
