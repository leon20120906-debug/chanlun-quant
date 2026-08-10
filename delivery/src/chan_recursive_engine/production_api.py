"""Stable production boundary for the V8 authoritative side-path.

The recursive implementation intentionally remains under ``pipeline``.  This
module is the only production-facing import surface for callers in
``rust_core`` and for compatibility runners.  Keeping the adapter here means
the pipeline can be reorganised without making MT5/A-share callers understand
its private module layout.

The legacy L1/L2 API is *not* routed through this module; it remains available
from :mod:`chan_recursive_engine.api` with its historical behaviour.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from .pipeline.official_same_level_delivery import (
    OFFICIAL_ENGINE,
    _finalize_publication_journal,
    _rollback_publication_journal,
    prepare_official_same_level_bundle,
    publish_official_same_level_bundle,
)
from .pipeline.same_level_delivery import (
    audit_lifecycle_metadata,
    build_authoritative_l0_to_l4_outcome,
    build_l0_to_l4_delivery,
    sidepath_algorithm_revision,
    write_l0_to_l4_delivery,
)
from .pipeline.same_level_recursive import (
    bind_market_input_revision,
    canonical_input_revision,
)
from .pipeline.same_level_sidepath_contracts import (
    ValidatedSidepathContractProof,
    validate_l0_to_l4_sidepath_bundle,
)
from .pipeline.same_level_sidepath_job import (
    _load_current_sidepath_bundle,
    run_l0_to_l4_sidepath_job,
)


def canonical_revision(value: Any) -> str:
    """Return the canonical SHA-256 revision used at the production seam."""

    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def bind_market_context(
    state: Mapping[str, Any], market_input_revision: str
) -> dict[str, Any]:
    """Bind a closed-market revision without exposing recursive internals."""

    return bind_market_input_revision(dict(state), str(market_input_revision))


def build_authoritative_sidepath_outcome(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "1M",
    previous_state: Mapping[str, Any] | None = None,
    force_full: bool = False,
    builder: Any | None = None,
) -> dict[str, Any]:
    """Build the complete authoritative L0-to-L4 outcome."""

    return build_authoritative_l0_to_l4_outcome(
        l0_segments,
        symbol=symbol,
        base_level=base_level,
        previous_state=previous_state,
        force_full=force_full,
        builder=builder,
    )


def build_official_sidepath_snapshot(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "1M",
) -> dict[str, Any]:
    """Build one stateless official L0-to-L4 snapshot.

    This is deliberately distinct from the incremental outcome API: callers
    that do not own persisted recursive state cannot accidentally claim an
    append-only update.
    """

    return build_l0_to_l4_delivery(
        l0_segments,
        symbol=symbol,
        base_level=base_level,
    )


def prepare_validated_official_sidepath_bundle(
    bundle: Mapping[str, Any],
) -> dict[str, Any]:
    """Prepare and validate one bundle, returning its process-local proof.

    The prepared mapping is returned by identity.  Consumers must pass that
    exact object to :func:`publish_official_sidepath_bundle`; copying it would
    invalidate :class:`ValidatedSidepathContractProof` by design.
    """

    prepared = prepare_official_same_level_bundle(bundle)
    validation = validate_l0_to_l4_sidepath_bundle(prepared)
    proof = ValidatedSidepathContractProof.from_validation(prepared, validation)
    return {
        "bundle": prepared,
        "prepared_bundle": prepared,
        "validation": validation,
        "contract_proof": proof,
    }


def publish_official_sidepath_bundle(
    bundle: Mapping[str, Any],
    *,
    output_dir: Path,
    mt5_dir: Path | None,
    stub: str,
    write_full: bool = True,
    defer_cleanup: bool = False,
    signal_payloads: Mapping[str, Any] | None = None,
    contract_proof: ValidatedSidepathContractProof | None = None,
) -> dict[str, Any]:
    """Publish a validated official bundle using the canonical journal."""

    return publish_official_same_level_bundle(
        bundle,
        output_dir=output_dir,
        mt5_dir=mt5_dir,
        stub=stub,
        write_full=write_full,
        defer_cleanup=defer_cleanup,
        signal_payloads=signal_payloads,
        contract_proof=contract_proof,
    )


def load_current_sidepath_bundle(output_dir: Path, stub: str) -> dict[str, Any]:
    """Load a current side-path bundle through the public boundary."""

    return _load_current_sidepath_bundle(Path(output_dir), str(stub))


def run_sidepath_job(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """Run the recoverable side-path batch adapter."""

    return run_l0_to_l4_sidepath_job(*args, **kwargs)


def build_l0_movement_payload(*args: Any, **kwargs: Any) -> Any:
    """Compatibility wrapper for the L0 movement classifier."""

    from .pipeline.l0_movement_classifier import classify_l0_movements

    return classify_l0_movements(*args, **kwargs)


def run_legacy_l1_l2_flow(*args: Any, **kwargs: Any) -> Any:
    """Keep the historical alternating L1/L2 flow behind one name."""

    from .pipeline.alternating_group_flow import (
        run_alternating_group_flow_from_l0_segments,
    )

    return run_alternating_group_flow_from_l0_segments(*args, **kwargs)


def expected_mt5_output_files(
    profile: str = "sidepath", *, stub: str = "{stub}"
) -> tuple[str, ...]:
    """Return the single source of truth for MT5 JSON output contracts.

    ``sidepath`` is the authoritative V8 profile (five levels, five center
    payloads, display and generation = 12 files).  ``legacy`` and ``shadow``
    intentionally retain their historical five-file compatibility contract.
    """

    normalized = str(profile or "sidepath").strip().lower()
    if normalized == "sidepath":
        files: list[str] = []
        for level in ("L0", "L1", "L2", "L3", "L4"):
            files.extend((f"{stub}_{level}.json", f"{stub}_{level}_centers.json"))
        files.extend((f"{stub}_mt5_display.json", f"{stub}_generation.json"))
        return tuple(files)
    if normalized in {"legacy", "shadow"}:
        return (
            f"{stub}_L0.json",
            f"{stub}_L1.json",
            f"{stub}_L2.json",
            f"{stub}_L1_centers.json",
            f"{stub}_L2_centers.json",
        )
    raise ValueError("profile must be one of sidepath, legacy, shadow")


def validate_mt5_output_contract(
    files_dir: Path | str,
    stubs: Sequence[str],
    *,
    profile: str = "sidepath",
) -> tuple[list[str], dict[str, Any]]:
    """Validate the JSON file set named by :func:`expected_mt5_output_files`.

    Runner scripts call this function rather than carrying divergent filename
    lists.  Payload checks intentionally stay conservative: malformed JSON,
    missing segment/center arrays, or a wrong center level fail closed without
    reading any local credentials.
    """

    root = Path(files_dir)
    names = expected_mt5_output_files(profile, stub="{stub}")
    errors: list[str] = []
    summary: dict[str, Any] = {
        "profile": str(profile).lower(),
        "stub_count": len(stubs),
        "complete_count": 0,
        "stubs": {},
    }
    for stub in stubs:
        required = [name.format(stub=stub) for name in names]
        missing = [name for name in required if not (root / name).is_file()]
        info: dict[str, Any] = {"missing": missing, "statuses": {}}
        if missing:
            errors.extend(f"{stub}: missing {name}" for name in missing)
            summary["stubs"][stub] = info
            continue
        summary["complete_count"] += 1
        for name in required:
            path = root / name
            try:
                payload = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
                errors.append(f"{name}: invalid JSON ({type(exc).__name__})")
                continue
            if not isinstance(payload, Mapping):
                errors.append(f"{name}: top-level payload must be object")
                continue
            stem = name[len(stub) + 1 : -5]
            if stem in {"L0", "L1", "L2", "L3", "L4"} and not isinstance(
                payload.get("segments"), list
            ):
                errors.append(f"{name}: missing top-level segments[]")
            if stem.endswith("_centers"):
                if not isinstance(payload.get("centers"), list):
                    errors.append(f"{name}: missing top-level centers[]")
                expected_level = stem.split("_", 1)[0]
                if payload.get("level") not in {None, expected_level}:
                    errors.append(f"{name}: level != {expected_level}")
        summary["stubs"][stub] = info
    return errors, summary


# Public journal hooks keep rollback/finalize opaque to rust_core callers.
def rollback_publication_journal(journal: Mapping[str, Any] | None) -> None:
    _rollback_publication_journal(journal)


def finalize_publication_journal(journal: Mapping[str, Any] | None) -> None:
    _finalize_publication_journal(journal)


__all__ = [
    "OFFICIAL_ENGINE",
    "ValidatedSidepathContractProof",
    "audit_lifecycle_metadata",
    "bind_market_context",
    "build_authoritative_sidepath_outcome",
    "build_l0_movement_payload",
    "build_official_sidepath_snapshot",
    "canonical_input_revision",
    "canonical_revision",
    "expected_mt5_output_files",
    "validate_mt5_output_contract",
    "finalize_publication_journal",
    "load_current_sidepath_bundle",
    "prepare_validated_official_sidepath_bundle",
    "publish_official_sidepath_bundle",
    "rollback_publication_journal",
    "run_legacy_l1_l2_flow",
    "run_sidepath_job",
    "sidepath_algorithm_revision",
    "validate_l0_to_l4_sidepath_bundle",
    "write_l0_to_l4_delivery",
]
