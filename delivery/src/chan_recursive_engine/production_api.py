"""Stable production boundary for the V9 authoritative side-path.

The recursive implementation intentionally remains under ``pipeline``.  This
module is the only production-facing import surface for callers in
``rust_core`` and for compatibility runners.  Keeping the adapter here means
the pipeline can be reorganised without making MT5/A-share callers understand
its private module layout.

The authoritative chain defaults to L0-to-L4; MT5 requests its bounded view.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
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
    MT5_L2_OUTPUT_SCOPE,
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


def mt5_sidepath_algorithm_revision() -> str:
    """Fingerprint used by MT5 preflight, workers and publication caches."""
    return sidepath_algorithm_revision(output_scope=MT5_L2_OUTPUT_SCOPE)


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
    tail_scope_baseline: Mapping[str, Any] | None = None,
    builder: Any | None = None,
    incremental_window_start: str | None = None,
    frozen_baseline_proof: Mapping[str, Any] | None = None,
    unpublished_baseline_proof: Any | None = None,
    unpublished_baseline_input_rows: Sequence[Mapping[str, Any]] | None = None,
    output_scope: str | None = None,
) -> dict[str, Any]:
    """Build the authoritative outcome (full depth unless explicitly scoped)."""

    return build_authoritative_l0_to_l4_outcome(
        l0_segments,
        symbol=symbol,
        base_level=base_level,
        previous_state=previous_state,
        force_full=force_full,
        tail_scope_baseline=tail_scope_baseline,
        builder=builder,
        incremental_window_start=incremental_window_start,
        frozen_baseline_proof=frozen_baseline_proof,
        unpublished_baseline_proof=unpublished_baseline_proof,
        unpublished_baseline_input_rows=unpublished_baseline_input_rows,
        output_scope=output_scope,
    )


def build_official_sidepath_snapshot(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "1M",
    report: Mapping[str, Any] | None = None,
    formal_report_override: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one stateless official L0-to-L4 snapshot.

    This is deliberately distinct from the incremental outcome API: callers
    that do not own persisted recursive state cannot accidentally claim an
    append-only update.  An authoritative caller may supply its already
    computed report so delivery does not repeat the recursive classification.
    """

    return build_l0_to_l4_delivery(
        l0_segments,
        symbol=symbol,
        base_level=base_level,
        report=report,
        formal_report_override=formal_report_override,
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


def expected_mt5_output_files(
    profile: str = "sidepath", *, stub: str = "{stub}"
) -> tuple[str, ...]:
    """Return the single source of truth for MT5 JSON output contracts.

    ``sidepath`` is the authoritative profile: five levels, five center
    payloads, display and generation, twelve files in one transaction.
    """

    normalized = str(profile or "sidepath").strip().lower()
    if normalized == "sidepath":
        files: list[str] = []
        for level in ("L0", "L1", "L2", "L3", "L4"):
            files.extend((f"{stub}_{level}.json", f"{stub}_{level}_centers.json"))
        files.extend((f"{stub}_mt5_display.json", f"{stub}_generation.json"))
        return tuple(files)
    raise ValueError("only the authoritative sidepath profile is supported")


_SIDE_PATH_LEVELS = ("L0", "L1", "L2", "L3", "L4")
_SIDE_PATH_REVISION_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def _is_revision(value: Any) -> bool:
    return isinstance(value, str) and bool(_SIDE_PATH_REVISION_RE.fullmatch(value))


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _load_json_object(path: Path, label: str, errors: list[str]) -> Mapping[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError) as exc:
        errors.append(f"{label}: invalid JSON ({type(exc).__name__})")
        return None
    if not isinstance(payload, Mapping):
        errors.append(f"{label}: top-level payload must be object")
        return None
    return payload


def _validate_revision(payload: Mapping[str, Any], label: str, errors: list[str]) -> str | None:
    revision = payload.get("revision")
    if not _is_revision(revision):
        errors.append(f"{label}: revision must be sha256 hex")
        return None
    return str(revision)


def _validate_sidepath_segment_payload(
    payload: Mapping[str, Any], level: str, label: str, errors: list[str]
) -> str | None:
    revision = _validate_revision(payload, label, errors)
    rows = payload.get("segments")
    if not isinstance(rows, list):
        errors.append(f"{label}: segments must be array")
        rows = []
    count = payload.get("segment_count")
    if type(count) is not int or count < 0:
        errors.append(f"{label}: segment_count must be non-negative integer")
    elif count != len(rows):
        errors.append(f"{label}: segment_count != len(segments)")
    for index, row in enumerate(rows):
        row_label = f"{label}: segments[{index}]"
        if not isinstance(row, Mapping):
            errors.append(f"{row_label} must be object")
            continue
        for key in ("t1", "t2"):
            if not isinstance(row.get(key), str) or not str(row.get(key)).strip():
                errors.append(f"{row_label}.{key} must be non-empty string")
        for key in ("p1", "p2"):
            if not _is_number(row.get(key)):
                errors.append(f"{row_label}.{key} must be finite number")
        if type(row.get("is_sure")) is not bool:
            errors.append(f"{row_label}.is_sure must be boolean")
    return revision


def _validate_sidepath_center_payload(
    payload: Mapping[str, Any], level: str, label: str, errors: list[str]
) -> str | None:
    if payload.get("schema_version") != "mt5_centers_v1":
        errors.append(f"{label}: schema_version != mt5_centers_v1")
    if payload.get("level") != level:
        errors.append(f"{label}: level != {level}")
    revision = _validate_revision(payload, label, errors)
    rows = payload.get("centers")
    if not isinstance(rows, list):
        errors.append(f"{label}: centers must be array")
        rows = []
    count = payload.get("center_count")
    if type(count) is not int or count < 0:
        errors.append(f"{label}: center_count must be non-negative integer")
    elif count != len(rows):
        errors.append(f"{label}: center_count != len(centers)")
    for index, row in enumerate(rows):
        row_label = f"{label}: centers[{index}]"
        if not isinstance(row, Mapping):
            errors.append(f"{row_label} must be object")
            continue
        if row.get("level") != level:
            errors.append(f"{row_label}.level != {level}")
        for key in ("start_time", "end_time"):
            if not isinstance(row.get(key), str) or not str(row.get(key)).strip():
                errors.append(f"{row_label}.{key} must be non-empty string")
        for key in ("zd", "zg"):
            if not _is_number(row.get(key)):
                errors.append(f"{row_label}.{key} must be finite number")
        if type(row.get("is_sure")) is not bool:
            errors.append(f"{row_label}.is_sure must be boolean")
        if type(row.get("is_live_tail")) is not bool:
            errors.append(f"{row_label}.is_live_tail must be boolean")
        segment_count = row.get("segment_count")
        if type(segment_count) is not int or segment_count < 0:
            errors.append(f"{row_label}.segment_count must be non-negative integer")
    preview_present = (
        "preview_centers" in payload or "preview_center_count" in payload
    )
    if preview_present:
        preview_rows = payload.get("preview_centers")
        if not isinstance(preview_rows, list):
            errors.append(f"{label}: preview_centers must be array")
            preview_rows = []
        preview_count = payload.get("preview_center_count")
        if type(preview_count) is not int or preview_count < 0:
            errors.append(
                f"{label}: preview_center_count must be non-negative integer"
            )
        elif preview_count != len(preview_rows):
            errors.append(
                f"{label}: preview_center_count != len(preview_centers)"
            )
        for index, row in enumerate(preview_rows):
            row_label = f"{label}: preview_centers[{index}]"
            if not isinstance(row, Mapping):
                errors.append(f"{row_label} must be object")
                continue
            if row.get("level") != level:
                errors.append(f"{row_label}.level != {level}")
            for key in ("start_time", "end_time"):
                if not isinstance(row.get(key), str) or not str(row.get(key)).strip():
                    errors.append(f"{row_label}.{key} must be non-empty string")
            for key in ("zd", "zg"):
                if not _is_number(row.get(key)):
                    errors.append(f"{row_label}.{key} must be finite number")
            if row.get("is_sure") is not False:
                errors.append(f"{row_label}.is_sure must be false")
            if row.get("watch_only") is not True:
                errors.append(f"{row_label}.watch_only must be true")
            if row.get("coordinate_lane") not in {"formal", "watch"}:
                errors.append(
                    f"{row_label}.coordinate_lane must be formal or watch"
                )
            segment_count = row.get("segment_count")
            if type(segment_count) is not int or segment_count < 3:
                errors.append(f"{row_label}.segment_count must be integer >= 3")
    return revision


def _validate_sidepath_display_payload(
    payload: Mapping[str, Any], label: str, errors: list[str]
) -> str | None:
    if payload.get("schema_version") != "mt5_sidepath_display_v1":
        errors.append(f"{label}: schema_version != mt5_sidepath_display_v1")
    revision = _validate_revision(payload, label, errors)
    for field in ("segments", "centers"):
        groups = payload.get(field)
        if not isinstance(groups, Mapping):
            errors.append(f"{label}: {field} must be object")
            continue
        for level in _SIDE_PATH_LEVELS:
            if not isinstance(groups.get(level), list):
                errors.append(f"{label}: {field}.{level} must be array")
    watch_centers = payload.get("watch_centers")
    if watch_centers is not None:
        if not isinstance(watch_centers, Mapping):
            errors.append(f"{label}: watch_centers must be object")
        else:
            for level in _SIDE_PATH_LEVELS:
                if not isinstance(watch_centers.get(level), list):
                    errors.append(f"{label}: watch_centers.{level} must be array")
    preview_centers = payload.get("preview_centers")
    if preview_centers is not None:
        if not isinstance(preview_centers, Mapping):
            errors.append(f"{label}: preview_centers must be object")
        else:
            for level in _SIDE_PATH_LEVELS:
                if not isinstance(preview_centers.get(level), list):
                    errors.append(f"{label}: preview_centers.{level} must be array")
    return revision


def _validate_sidepath_mt5_files(
    root: Path, stub: str, required: Sequence[str], info: dict[str, Any], errors: list[str]
) -> None:
    start_errors = len(errors)
    statuses = {name: "not_validated" for name in required}
    info["statuses"] = statuses
    segment_payloads: dict[str, Mapping[str, Any]] = {}
    center_payloads: dict[str, Mapping[str, Any]] = {}
    segment_revisions: dict[str, str] = {}
    center_revisions: dict[str, str] = {}
    for level in _SIDE_PATH_LEVELS:
        segment_name = f"{stub}_{level}.json"
        center_name = f"{stub}_{level}_centers.json"
        segment_path = root / segment_name
        center_path = root / center_name
        before = len(errors)
        segment_payload = _load_json_object(segment_path, segment_name, errors)
        if segment_payload is not None:
            segment_payloads[level] = segment_payload
            revision = _validate_sidepath_segment_payload(
                segment_payload, level, segment_name, errors
            )
            if revision is not None:
                segment_revisions[level] = revision
        statuses[segment_name] = "ok" if len(errors) == before else "invalid"
        before = len(errors)
        center_payload = _load_json_object(center_path, center_name, errors)
        if center_payload is not None:
            center_payloads[level] = center_payload
            revision = _validate_sidepath_center_payload(
                center_payload, level, center_name, errors
            )
            if revision is not None:
                center_revisions[level] = revision
        statuses[center_name] = "ok" if len(errors) == before else "invalid"
    generation_name = f"{stub}_generation.json"
    generation_start = len(errors)
    generation = _load_json_object(root / generation_name, generation_name, errors)
    expected_segment_revisions: Mapping[str, Any] = {}
    expected_center_revisions: Mapping[str, Any] = {}
    expected_display_revision: Any = None
    if generation is not None:
        if generation.get("schema_version") != "sidepath_mt5_generation_v1":
            errors.append(f"{generation_name}: schema_version != sidepath_mt5_generation_v1")
        _validate_revision(generation, generation_name, errors)
        for field, expected in (
            ("segment_level_revisions", segment_revisions),
            ("center_level_revisions", center_revisions),
        ):
            revision_map = generation.get(field)
            if not isinstance(revision_map, Mapping):
                errors.append(f"{generation_name}: {field} must be object")
                continue
            missing = [level for level in _SIDE_PATH_LEVELS if level not in revision_map]
            if missing:
                errors.append(f"{generation_name}: {field} missing {','.join(missing)}")
            for level in _SIDE_PATH_LEVELS:
                value = revision_map.get(level)
                if not _is_revision(value):
                    errors.append(f"{generation_name}: {field}.{level} invalid revision")
                elif level in expected and value != expected[level]:
                    errors.append(f"{generation_name}: {field}.{level} != file revision")
            if field == "segment_level_revisions":
                expected_segment_revisions = revision_map
            else:
                expected_center_revisions = revision_map
        expected_display_revision = generation.get("combined_display_revision")
        if not _is_revision(expected_display_revision):
            errors.append(f"{generation_name}: combined_display_revision invalid")
    statuses[generation_name] = "ok" if len(errors) == generation_start else "invalid"
    display_name = f"{stub}_mt5_display.json"
    display_start = len(errors)
    display = _load_json_object(root / display_name, display_name, errors)
    display_revision: str | None = None
    if display is not None:
        display_revision = _validate_sidepath_display_payload(display, display_name, errors)
        if (
            display_revision is not None
            and _is_revision(expected_display_revision)
            and display_revision != expected_display_revision
        ):
            errors.append(f"{generation_name}: combined_display_revision != display revision")
            statuses[generation_name] = "invalid"
    statuses[display_name] = "ok" if len(errors) == display_start else "invalid"
    for level in _SIDE_PATH_LEVELS:
        if level in segment_payloads and level in expected_segment_revisions:
            actual = segment_payloads[level].get("revision")
            if actual != expected_segment_revisions[level]:
                errors.append(f"{stub}_{level}.json: revision != generation segment revision")
                statuses[f"{stub}_{level}.json"] = "invalid"
                statuses[generation_name] = "invalid"
        if level in center_payloads and level in expected_center_revisions:
            actual = center_payloads[level].get("revision")
            if actual != expected_center_revisions[level]:
                errors.append(f"{stub}_{level}_centers.json: revision != generation center revision")
                statuses[f"{stub}_{level}_centers.json"] = "invalid"
                statuses[generation_name] = "invalid"
    if len(errors) > start_errors:
        statuses["contract"] = "invalid"
    else:
        statuses["contract"] = "ok"


def validate_mt5_output_contract(
    files_dir: Path | str,
    stubs: Sequence[str],
    *,
    profile: str = "sidepath",
) -> tuple[list[str], dict[str, Any]]:
    """Validate the JSON file set named by :func:`expected_mt5_output_files`.

    The authoritative ``sidepath`` profile is a twelve-file transaction.  Its
    segment, center, generation, and combined-display payloads are validated
    together so MT5 cannot consume a structurally valid but mixed-generation
    publication.
    """

    root = Path(files_dir)
    normalized = str(profile or "sidepath").strip().lower()
    names = expected_mt5_output_files(normalized, stub="{stub}")
    errors: list[str] = []
    summary: dict[str, Any] = {
        "profile": normalized,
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
            info["statuses"] = {
                name: "missing" if name in missing else "not_validated"
                for name in required
            }
            info["statuses"]["contract"] = "invalid"
            summary["stubs"][stub] = info
            continue
        summary["complete_count"] += 1
        before = len(errors)
        _validate_sidepath_mt5_files(root, str(stub), required, info, errors)
        if len(errors) == before:
            info["statuses"] = {name: "ok" for name in required}
        summary["stubs"][stub] = info
    return errors, summary


# Public journal hooks keep rollback/finalize opaque to rust_core callers.
def rollback_publication_journal(journal: Mapping[str, Any] | None) -> None:
    _rollback_publication_journal(journal)


def finalize_publication_journal(journal: Mapping[str, Any] | None) -> None:
    _finalize_publication_journal(journal)


def analyze_nested_bsp(
    bundle: Mapping[str, Any],
    *,
    klines: Sequence[Mapping[str, Any]] = (),
    observed_at: str | None = None,
    direction_policy: str = "with_trend",
    macd_periods: tuple[int, int, int] = (24, 52, 18),
) -> dict[str, Any]:
    """Analyze a formal snapshot without publishing or sending orders.

    Observation time is distinct from a retrospectively selected endpoint.
    """
    from .signals.nested_bsp import analyze_nested_bsp as analyze

    return analyze(
        bundle, klines=klines, observed_at=observed_at,
        direction_policy=direction_policy, macd_periods=macd_periods,
    )


def analyze_nested_live(
    bundle: Mapping[str, Any], *, klines: Sequence[Mapping[str, Any]] = (),
    observed_at: str | None = None, market_time: str | None = None,
    current_price: float | None = None, direction_policy: str = "with_trend",
    mode: str = "live_observation", source_revision: str | None = None,
    terminal_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate evolving, retractable BSP hypotheses without executing orders."""
    from .signals.nested_live import analyze_nested_live as analyze
    return analyze(bundle, klines=klines, observed_at=observed_at,
                   market_time=market_time, current_price=current_price,
                   direction_policy=direction_policy, mode=mode,
                   source_revision=source_revision, terminal_source=terminal_source)


__all__ = [
    "analyze_nested_live",
    "analyze_nested_bsp",
    "OFFICIAL_ENGINE",
    "MT5_L2_OUTPUT_SCOPE",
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
    "mt5_sidepath_algorithm_revision",
    "prepare_validated_official_sidepath_bundle",
    "publish_official_sidepath_bundle",
    "rollback_publication_journal",
    "run_sidepath_job",
    "sidepath_algorithm_revision",
    "validate_l0_to_l4_sidepath_bundle",
    "write_l0_to_l4_delivery",
]
