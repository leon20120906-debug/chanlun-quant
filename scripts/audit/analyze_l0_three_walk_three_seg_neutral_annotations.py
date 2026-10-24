"""Evaluate the nine-case L0 three-walk neutral annotation export.

The review page is deliberately a labels-only input.  This companion turns
the reviewed A/B/C/D choices into an audit report without changing the
production partitioner:

* confirmed A means that this candidate is the observed positive;
* confirmed B or C means that this candidate is an observed false positive;
* D and every unconfirmed annotation are unknown;
* candidates sharing a ``main_range`` must resolve to one manual target.

The lifecycle report is used only as a frozen availability certificate.  Its
``source_complete_at`` field is intentionally never consulted when deciding
causal finality; the incremental lifecycle predicates are evaluated instead.
"""

from __future__ import annotations

import argparse
from collections import OrderedDict
import copy
import hashlib
import json
from pathlib import Path
import sys
from typing import Any, Iterable, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
DELIVERY_SRC = ROOT / "delivery" / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(DELIVERY_SRC) not in sys.path:
    sys.path.insert(0, str(DELIVERY_SRC))

from scripts.audit import generate_l0_three_walk_three_seg_neutral_review_html as generator  # noqa: E402


SCHEMA_VERSION = "l0_three_walk_three_seg_neutral_annotation_evaluation_v1"
EVALUATOR_RULE_VERSION = "l0_three_walk_three_seg_neutral_annotation_evaluator_v1"
SYMBOL = "XAUUSD"
BASE_LEVEL = "1M"
AS_OF_ROOT_IDX = 5020
EXPECTED_GATE_COUNT = 15
EXPECTED_NEUTRAL_COUNT = 9

DEFAULT_ANNOTATION_PATH = ROOT / "rengong" / generator.DOWNLOAD_FILENAME
DEFAULT_LIFECYCLE_REPORT_PATH = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_three_walk_prefix_replay_failure_diagnostic_20260901.json"
)
DEFAULT_OUTPUT = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_three_walk_three_seg_neutral_annotation_evaluation_20260901.json"
)

# The lifecycle artifact is a frozen diagnostic input.  It is intentionally
# registered by bytes rather than reconstructed from parsed JSON.
FROZEN_LIFECYCLE_REPORT_SHA256 = (
    "2754fec31e49e991606955fe4ed99c2b5c23c26ecc2972ebb526435ea5dff47f"
)
FROZEN_LIFECYCLE_SCHEMA = "l0_three_walk_prefix_replay_failure_diagnostic_v1"
FROZEN_LIFECYCLE_RULE_VERSION = "l0_three_walk_prefix_replay_failure_frozen_root_v1"
FROZEN_SOURCE_FAILURE_MANIFEST_SHA256 = (
    "6b1209bd6023a78f7079a8e6bcd918c9865d9c1b145d537680e651caf946a278"
)
FROZEN_SEMANTIC_FACT_MANIFEST_SHA256 = (
    "56ccaa608e092c426b8aa71014faa40210233297b4bf4a4e3fe28078e2dc26af"
)

_LIFECYCLE_STATUSES = ("causal_final", "not_final", "unavailable")


class NeutralEvaluationUnavailable(ValueError):
    """Raised only by the CLI-facing loader when a frozen input is absent."""


def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _copy(value: Any) -> Any:
    return copy.deepcopy(value)


def _sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _pair(value: Any) -> tuple[int, int] | None:
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 2
        or any(isinstance(item, bool) or not isinstance(item, int) for item in value)
        or value[1] < value[0]
    ):
        return None
    return int(value[0]), int(value[1])


def _ranges(value: Any) -> tuple[tuple[int, int], ...] | None:
    if not isinstance(value, list):
        return None
    output: list[tuple[int, int]] = []
    for item in value:
        bounds = _pair(item)
        if bounds is None:
            return None
        output.append(bounds)
    return tuple(output)


def _range_key(value: Any) -> tuple[int, int] | None:
    return _pair(value)


def _target_signature(ranges: Sequence[Sequence[int]]) -> str:
    return _canonical([[int(bounds[0]), int(bounds[1])] for bounds in ranges])


def _target_ranges(case: Mapping[str, Any], annotation: Mapping[str, Any]) -> tuple[tuple[tuple[int, int], ...] | None, str | None, str | None]:
    """Return ``(target, source, error)`` for one confirmed annotation."""
    decision = annotation.get("decision")
    if decision == "A":
        partition = case.get("candidate_partition")
        raw = partition.get("ranges") if isinstance(partition, Mapping) else None
        target = _ranges(raw)
        return target, "candidate", None if target is not None else "candidate_partition_invalid"
    if decision == "B":
        partition = case.get("current_partition")
        raw = partition.get("ranges") if isinstance(partition, Mapping) else None
        target = _ranges(raw)
        return target, "current", None if target is not None else "current_partition_invalid"
    if decision == "C":
        target = _ranges(annotation.get("derived_split_ranges"))
        if target is None:
            return None, "manual", "manual_target_invalid"
        current = _ranges(
            (case.get("current_partition") or {}).get("ranges")
            if isinstance(case.get("current_partition"), Mapping)
            else None
        )
        candidate = _ranges(
            (case.get("candidate_partition") or {}).get("ranges")
            if isinstance(case.get("candidate_partition"), Mapping)
            else None
        )
        # The C answer is useful only when it supplies a genuinely new target.
        if target == current or target == candidate:
            return None, "manual", "target_equals_current_or_candidate"
        return target, "manual", None
    return None, None, "decision_is_not_targeting"


def _annotation_observation(case: Mapping[str, Any], annotation: Mapping[str, Any]) -> dict[str, Any]:
    case_id = str(case.get("case_id") or "")
    decision = str(annotation.get("decision") or "")
    confirmed = annotation.get("confirmed") is True
    row: dict[str, Any] = {
        "case_id": case_id,
        "main_range": _copy(case.get("main_range")),
        "decision": decision,
        "confirmed": confirmed,
        "classification": "unknown",
        "target": None,
        "target_signature": None,
        "target_source": None,
        "reason": None,
    }
    if not confirmed or decision == "D":
        row["reason"] = "unconfirmed" if not confirmed else "decision_D"
        return row
    target, source, error = _target_ranges(case, annotation)
    if error is not None or target is None:
        row["reason"] = error or "target_unavailable"
        row["classification"] = "invalid"
        return row
    row["target"] = [[start, end] for start, end in target]
    row["target_signature"] = _target_signature(row["target"])
    row["target_source"] = source
    row["classification"] = "positive" if decision == "A" else "false_positive"
    return row


def _groups(observations: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    grouped: "OrderedDict[tuple[int, int], list[Mapping[str, Any]]]" = OrderedDict()
    for observation in observations:
        key = _range_key(observation.get("main_range"))
        if key is None:
            continue
        grouped.setdefault(key, []).append(observation)
    output: list[dict[str, Any]] = []
    for key, rows in grouped.items():
        targets: "OrderedDict[str, Mapping[str, Any]]" = OrderedDict()
        for row in rows:
            signature = row.get("target_signature")
            if isinstance(signature, str):
                targets.setdefault(signature, row)
        invalid = [row for row in rows if row.get("classification") == "invalid"]
        if invalid:
            status = "invalid"
        elif len(targets) > 1:
            status = "conflict"
        elif targets:
            status = "resolved"
        else:
            status = "unknown"
        target_row = next(iter(targets.values()), None)
        output.append(
            {
                "main_range": [key[0], key[1]],
                "case_ids": [str(row.get("case_id") or "") for row in rows],
                "confirmed_case_ids": [
                    str(row.get("case_id") or "")
                    for row in rows
                    if row.get("confirmed") is True
                ],
                "target_signatures": list(targets),
                "target": _copy(target_row.get("target")) if target_row else None,
                "status": status,
                "reason": (
                    "manual_target_invalid"
                    if invalid
                    else "multiple_manual_targets_for_main_range"
                    if len(targets) > 1
                    else None
                ),
            }
        )
    return output


def _metrics(observations: Sequence[Mapping[str, Any]], *, blocked: bool) -> dict[str, Any]:
    counts = {
        "positive": sum(row.get("classification") == "positive" for row in observations),
        "false_positive": sum(row.get("classification") == "false_positive" for row in observations),
        "unknown": sum(row.get("classification") in {"unknown", "invalid"} for row in observations),
    }
    denominator = counts["positive"] + counts["false_positive"]
    precision = None if blocked or denominator == 0 else counts["positive"] / denominator
    return {
        "observed_precision": precision,
        "positive_count": counts["positive"],
        "false_positive_count": counts["false_positive"],
        "unknown_count": counts["unknown"],
        # The annotation protocol has positives, observed false positives, and
        # unknowns, but no exhaustive negative denominator.  These must remain
        # null instead of being inferred from unreviewed candidates.
        "false_negatives": None,
        "fn": None,
        "recall": None,
        "accuracy": None,
    }


def _recommendation(
    metrics: Mapping[str, Any],
    *,
    blocked: bool,
    lifecycle_valid: bool,
) -> str:
    if blocked or not lifecycle_valid:
        return "insufficient"
    positive = int(metrics.get("positive_count") or 0)
    false_positive = int(metrics.get("false_positive_count") or 0)
    unknown = int(metrics.get("unknown_count") or 0)
    # A partial review cannot support either promotion or rule refinement.
    # Unknown includes D and every unconfirmed annotation by contract.
    if unknown > 0:
        return "insufficient"
    if positive == 0 and false_positive == 0:
        return "insufficient"
    if false_positive == 0:
        return "promote"
    return "refine"


def _semantic_lifecycle_status(lane: Mapping[str, Any]) -> str:
    """Derive causal finality from lifecycle predicates only.

    ``source_complete_at`` is deliberately absent from this function.  A
    following outer walk can be present in the source prefix while still being
    dynamic or inside the live dependency closure.
    """
    exact = lane.get("exact_outer_materialized")
    if exact is not True:
        return "unavailable"
    if lane.get("outer_dynamic") is True:
        return "not_final"
    if lane.get("outer_dynamic") is not False:
        return "unavailable"
    formal = lane.get("formal_confirmed")
    if formal is False:
        return "not_final"
    if formal is not True:
        return "unavailable"
    pending = lane.get("direct_suffix_pending")
    if pending is True:
        return "not_final"
    if pending is not False:
        return "unavailable"
    outside = lane.get("outside_live_dependency")
    if outside is False:
        return "not_final"
    if outside is not True:
        return "unavailable"
    return "causal_final"


def _expected_gate_ids() -> tuple[str, ...]:
    return tuple(str(value) for value in generator.MECHANICAL_GATE_IDS)


def _expected_neutral_ids() -> tuple[str, ...]:
    return tuple(str(value) for value in generator.EXPECTED_CANDIDATE_IDS)


def _count_statuses(statuses: Mapping[str, str], ids: Iterable[str]) -> dict[str, int]:
    values = [statuses.get(str(case_id), "unavailable") for case_id in ids]
    return {
        "total": len(values),
        "causal_final": sum(value == "causal_final" for value in values),
        "not_final": sum(value == "not_final" for value in values),
        "unavailable": sum(value == "unavailable" for value in values),
    }


def _latest_lifecycle_statuses(
    report: Mapping[str, Any],
    candidate_by_id: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Join the latest certificate for each frozen candidate identity.

    The join key is an immutable candidate ID/range pair from the frozen
    payload.  No candidate ID is used as a rule branch.
    """
    candidate_by_id = candidate_by_id or {}
    latest: dict[str, str] = {}
    reasons: list[str] = []
    certificates = report.get("lifecycle_certificates")
    if not isinstance(certificates, list):
        return latest, ["lifecycle_certificates_missing"]
    for certificate in certificates:
        if not isinstance(certificate, Mapping):
            reasons.append("lifecycle_certificate_not_object")
            continue
        candidate_id = str(certificate.get("candidate_id") or "")
        if candidate_id not in set(_expected_gate_ids()):
            reasons.append("lifecycle_certificate_candidate_not_in_gate_manifest")
            continue
        if candidate_id in candidate_by_id:
            expected_outer = _pair(
                (candidate_by_id[candidate_id].get("outer_ranges") or [None, None])[-1]
                if isinstance(candidate_by_id[candidate_id].get("outer_ranges"), list)
                else None
            )
            observed_outer = _pair(certificate.get("following_outer_range"))
            if expected_outer is None or observed_outer != expected_outer:
                reasons.append("lifecycle_certificate_outer_range_mismatch")
                continue
        lane = certificate.get("incremental")
        if not isinstance(lane, Mapping):
            reasons.append("lifecycle_incremental_lane_missing")
            continue
        derived = _semantic_lifecycle_status(lane)
        declared = lane.get("causal_finality_status")
        if declared not in _LIFECYCLE_STATUSES or declared != derived:
            reasons.append("lifecycle_incremental_semantics_mismatch")
            continue
        # Certificates are ordered by the diagnostic's replay chronology.  A
        # later certificate supersedes an earlier unavailable-at-prefix view.
        latest[candidate_id] = derived
    return latest, list(dict.fromkeys(reasons))


def _base_lifecycle_check() -> dict[str, Any]:
    return {
        "valid": False,
        "reasons": [],
        "hash_checked": False,
        "sha256": None,
        "neutral_queue": _count_statuses({}, _expected_neutral_ids()),
        "gate15": _count_statuses({}, _expected_gate_ids()),
        "candidate_statuses": {},
        "finality_basis": "incremental_lifecycle_predicates_not_source_complete_at",
    }


def validate_lifecycle_report(
    report: Mapping[str, Any],
    *,
    report_path: Path | None = None,
    candidate_cases: Sequence[Mapping[str, Any]] | None = None,
    strict_hash: bool = True,
    report_bytes: bytes | None = None,
    verified_sha256: str | None = None,
) -> dict[str, Any]:
    """Validate and summarize the frozen lifecycle evidence.

    Strict callers must provide either ``report_path`` or ``report_bytes``.
    In both cases the bytes are parsed again and compared with ``report`` so a
    valid path cannot be paired with a different in-memory object.  A parsed
    in-memory report can be semantically checked in unit tests only when the
    caller explicitly sets ``strict_hash=False``.
    """
    checked = _base_lifecycle_check()
    reasons: list[str] = []
    if not isinstance(report, Mapping):
        checked["reasons"] = ["lifecycle_report_not_object"]
        return checked
    if report.get("schema_version") != FROZEN_LIFECYCLE_SCHEMA:
        reasons.append("lifecycle_schema_mismatch")
    if report.get("diagnostic_rule_version") != FROZEN_LIFECYCLE_RULE_VERSION:
        reasons.append("lifecycle_rule_version_mismatch")
    if report.get("production_eligible") is not False:
        reasons.append("lifecycle_production_eligibility_not_false")
    runner = report.get("runner")
    if not isinstance(runner, Mapping) or {
        "symbol": runner.get("symbol") if isinstance(runner, Mapping) else None,
        "base_level": runner.get("base_level") if isinstance(runner, Mapping) else None,
        "root_as_of": runner.get("root_as_of") if isinstance(runner, Mapping) else None,
        "manual_input": runner.get("manual_input") if isinstance(runner, Mapping) else None,
        "manual_loaded": runner.get("manual_loaded") if isinstance(runner, Mapping) else None,
        "production_partition_modified": runner.get("production_partition_modified") if isinstance(runner, Mapping) else None,
        "calls_are_isolated": runner.get("calls_are_isolated") if isinstance(runner, Mapping) else None,
    } != {
        "symbol": SYMBOL,
        "base_level": BASE_LEVEL,
        "root_as_of": AS_OF_ROOT_IDX,
        "manual_input": False,
        "manual_loaded": False,
        "production_partition_modified": False,
        "calls_are_isolated": True,
    }:
        reasons.append("lifecycle_runner_semantics_mismatch")
    calls = report.get("calls")
    if not isinstance(calls, Mapping) or {
        "total": calls.get("total") if isinstance(calls, Mapping) else None,
        "force_full": calls.get("force_full") if isinstance(calls, Mapping) else None,
        "incremental": calls.get("incremental") if isinstance(calls, Mapping) else None,
    } != {"total": 8, "force_full": 5, "incremental": 3}:
        reasons.append("lifecycle_call_contract_mismatch")
    baseline = report.get("baseline")
    if not isinstance(baseline, Mapping) or {
        "candidate_count": baseline.get("candidate_count") if isinstance(baseline, Mapping) else None,
        "role_rescue_count": baseline.get("role_rescue_count") if isinstance(baseline, Mapping) else None,
        "mechanical_gate_count": baseline.get("mechanical_gate_count") if isinstance(baseline, Mapping) else None,
        "semantic_fact_manifest_sha256": baseline.get("semantic_fact_manifest_sha256") if isinstance(baseline, Mapping) else None,
    } != {
        "candidate_count": 1106,
        "role_rescue_count": 235,
        "mechanical_gate_count": EXPECTED_GATE_COUNT,
        "semantic_fact_manifest_sha256": FROZEN_SEMANTIC_FACT_MANIFEST_SHA256,
    }:
        reasons.append("lifecycle_baseline_semantics_mismatch")
    source_failure = report.get("source_failure_manifest")
    if not isinstance(source_failure, Mapping) or (
        source_failure.get("valid") is not True
        or source_failure.get("canonical_sha256") != FROZEN_SOURCE_FAILURE_MANIFEST_SHA256
    ):
        reasons.append("lifecycle_source_failure_manifest_mismatch")

    raw_bytes: bytes | None = report_bytes
    path_bytes: bytes | None = None
    if report_path is not None:
        try:
            path_bytes = Path(report_path).read_bytes()
        except OSError:
            path_bytes = None
            reasons.append("lifecycle_report_hash_unreadable")
        if raw_bytes is None:
            raw_bytes = path_bytes
        elif path_bytes is not None and path_bytes != raw_bytes:
            reasons.append("lifecycle_report_bytes_path_mismatch")
    if strict_hash:
        if raw_bytes is None:
            reasons.append("lifecycle_report_hash_unverified")
        else:
            digest = _sha256_bytes(raw_bytes)
            checked["hash_checked"] = True
            checked["sha256"] = digest
            if digest != FROZEN_LIFECYCLE_REPORT_SHA256:
                reasons.append("lifecycle_report_hash_mismatch")
            if verified_sha256 is not None and digest != str(verified_sha256):
                reasons.append("verified_lifecycle_sha256_mismatch")
            try:
                parsed_bytes = json.loads(raw_bytes.decode("utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                parsed_bytes = None
            if not isinstance(parsed_bytes, Mapping) or dict(parsed_bytes) != dict(report):
                reasons.append("lifecycle_report_content_mismatch")
    else:
        checked["hash_checked"] = False

    candidate_by_id = {
        str(case.get("case_id") or ""): case
        for case in candidate_cases or []
        if isinstance(case, Mapping)
    }
    statuses, semantic_reasons = _latest_lifecycle_statuses(report, candidate_by_id)
    reasons.extend(semantic_reasons)
    checked["candidate_statuses"] = dict(statuses)
    checked["neutral_queue"] = _count_statuses(statuses, _expected_neutral_ids())
    checked["gate15"] = _count_statuses(statuses, _expected_gate_ids())
    if checked["neutral_queue"] != {
        "total": EXPECTED_NEUTRAL_COUNT,
        "causal_final": 8,
        "not_final": 1,
        "unavailable": 0,
    }:
        reasons.append("neutral_queue_lifecycle_count_mismatch")
    if checked["gate15"] != {
        "total": EXPECTED_GATE_COUNT,
        "causal_final": 13,
        "not_final": 2,
        "unavailable": 0,
    }:
        reasons.append("gate15_lifecycle_count_mismatch")
    checked["reasons"] = list(dict.fromkeys(reasons))
    checked["valid"] = not checked["reasons"] and (
        not strict_hash
        or (
            checked["hash_checked"] is True
            and checked["sha256"] == FROZEN_LIFECYCLE_REPORT_SHA256
        )
    )
    checked["finality_basis"] = "incremental_lifecycle_predicates_not_source_complete_at"
    return checked


def _unavailable_report(
    reasons: Sequence[str],
    *,
    lifecycle: Mapping[str, Any] | None = None,
    annotation_count: int = 0,
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "evaluator_rule_version": EVALUATOR_RULE_VERSION,
        "status": "unavailable",
        "production_eligible": False,
        "reasons": list(dict.fromkeys(str(reason) for reason in reasons if reason)),
        "annotation_summary": {
            "total": annotation_count,
            "confirmed": 0,
            "unconfirmed": annotation_count,
        },
        "candidate_observations": {"positive": 0, "false_positive": 0, "unknown": annotation_count},
        "groups": [],
        "invalid_annotations": [],
        "metrics": _metrics([], blocked=True),
        "observed_precision": None,
        "recommendation": "insufficient",
        "lifecycle": _copy(lifecycle) if lifecycle is not None else _base_lifecycle_check(),
        "temporal_safety": {
            "future_data_used_for_evaluation": "not_verified",
            "source_complete_at_used_as_finality": False,
            "production_partition_modified": False,
            "manual_labels_attached_after_payload_generation": True,
        },
    }


def evaluate_annotation_document(
    document: Mapping[str, Any],
    *,
    payload: Mapping[str, Any] | None = None,
    lifecycle_report: Mapping[str, Any] | None = None,
    lifecycle_report_path: Path | None = None,
    lifecycle_report_bytes: bytes | None = None,
    verified_lifecycle_sha256: str | None = None,
    strict_hash: bool = True,
) -> dict[str, Any]:
    """Evaluate one validated neutral annotation document.

    ``payload`` is accepted for deterministic tests and callers that already
    froze the mechanical payload.  The normal CLI path obtains it through
    ``generator._build_payload``.
    """
    if payload is None:
        try:
            payload = generator._build_payload()
        except (OSError, KeyError, TypeError, ValueError, IndexError) as exc:
            return _unavailable_report([f"payload_build_failed:{type(exc).__name__}"])
    try:
        # Use the generator's strict export contract as the single source of
        # truth for schema, frozen identities, C derivation, and timestamps.
        generator.validate_annotation_document(document, payload)
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        return _unavailable_report([f"annotation_document_invalid:{type(exc).__name__}"])

    if lifecycle_report is None:
        return _unavailable_report(["lifecycle_report_missing"], annotation_count=len(document.get("cases") or []))
    lifecycle = validate_lifecycle_report(
        lifecycle_report,
        report_path=lifecycle_report_path,
        candidate_cases=payload.get("cases") if isinstance(payload, Mapping) else None,
        report_bytes=lifecycle_report_bytes,
        verified_sha256=verified_lifecycle_sha256,
        strict_hash=strict_hash,
    )
    annotations = document.get("cases")
    cases = payload.get("cases") if isinstance(payload, Mapping) else None
    if not isinstance(annotations, list) or not isinstance(cases, list) or len(annotations) != len(cases):
        return _unavailable_report(["annotation_case_count_mismatch"], lifecycle=lifecycle)
    case_by_id = {
        str(case.get("case_id") or ""): case
        for case in cases
        if isinstance(case, Mapping)
    }
    observations: list[dict[str, Any]] = []
    for annotation in annotations:
        if not isinstance(annotation, Mapping):
            continue
        case = case_by_id.get(str(annotation.get("case_id") or ""))
        if case is not None:
            observations.append(_annotation_observation(case, annotation))
    groups = _groups(observations)
    invalid_annotations = [
        {
            "case_id": row.get("case_id"),
            "main_range": row.get("main_range"),
            "reason": row.get("reason"),
        }
        for row in observations
        if row.get("classification") == "invalid"
    ]
    conflicts = [row for row in groups if row.get("status") == "conflict"]
    blocked = bool(invalid_annotations or conflicts)
    metrics = _metrics(observations, blocked=blocked)
    lifecycle_valid = bool(lifecycle.get("valid"))
    recommendation = _recommendation(
        metrics,
        blocked=blocked,
        lifecycle_valid=lifecycle_valid,
    )
    confirmed_count = sum(row.get("confirmed") is True for row in observations)
    unknown_count = sum(row.get("classification") in {"unknown", "invalid"} for row in observations)
    known_counts = {
        "positive": int(metrics["positive_count"]),
        "false_positive": int(metrics["false_positive_count"]),
        "unknown": unknown_count,
    }
    reasons: list[str] = []
    if invalid_annotations:
        reasons.append("invalid_manual_target")
    if conflicts:
        reasons.append("manual_target_conflict_within_main_range")
    if not lifecycle_valid:
        reasons.extend(str(item) for item in lifecycle.get("reasons") or [])
    if not lifecycle_valid:
        status = "unavailable"
    elif not reasons and recommendation in {"promote", "refine"}:
        status = "available"
    else:
        status = "insufficient"
    return {
        "schema_version": SCHEMA_VERSION,
        "evaluator_rule_version": EVALUATOR_RULE_VERSION,
        "status": status,
        "production_eligible": False,
        "reasons": list(dict.fromkeys(reasons)),
        "annotation_summary": {
            "total": len(observations),
            "confirmed": confirmed_count,
            "unconfirmed": len(observations) - confirmed_count,
        },
        "candidate_observations": known_counts,
        "observations": observations,
        "groups": groups,
        "invalid_annotations": invalid_annotations,
        "metrics": metrics,
        "observed_precision": metrics["observed_precision"],
        "recommendation": recommendation,
        "lifecycle": lifecycle,
        "lifecycle_counts": {
            "neutral_queue": lifecycle.get("neutral_queue"),
            "gate15": lifecycle.get("gate15"),
        },
        "temporal_safety": {
            "future_data_used_for_evaluation": "not_verified",
            "source_complete_at_used_as_finality": False,
            "production_partition_modified": False,
            "manual_labels_attached_after_payload_generation": True,
        },
    }


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _read_json_bytes(path: Path) -> tuple[dict[str, Any], bytes]:
    raw = path.read_bytes()
    value = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value, raw


def run(
    *,
    annotation_path: Path = DEFAULT_ANNOTATION_PATH,
    lifecycle_report_path: Path = DEFAULT_LIFECYCLE_REPORT_PATH,
    payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the frozen payload, load the export, and produce the report."""
    if payload is None:
        try:
            # The mechanical payload is always built before reading manual
            # labels, preserving the HTML generator's non-overwriting order.
            payload = generator._build_payload()
        except (OSError, KeyError, TypeError, ValueError, IndexError) as exc:
            return _unavailable_report([f"payload_build_failed:{type(exc).__name__}"])
    try:
        document = _read_json(Path(annotation_path))
    except FileNotFoundError:
        return _unavailable_report(["annotation_file_missing"])
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return _unavailable_report([f"annotation_file_unreadable:{type(exc).__name__}"])
    try:
        lifecycle_report, lifecycle_bytes = _read_json_bytes(Path(lifecycle_report_path))
        lifecycle_digest = _sha256_bytes(lifecycle_bytes)
        if lifecycle_digest != FROZEN_LIFECYCLE_REPORT_SHA256:
            return _unavailable_report(["lifecycle_report_hash_mismatch"])
    except FileNotFoundError:
        return _unavailable_report(["lifecycle_report_missing"])
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return _unavailable_report([f"lifecycle_report_unreadable:{type(exc).__name__}"])
    result = evaluate_annotation_document(
        document,
        payload=payload,
        lifecycle_report=lifecycle_report,
        lifecycle_report_path=Path(lifecycle_report_path),
        lifecycle_report_bytes=lifecycle_bytes,
        verified_lifecycle_sha256=lifecycle_digest,
        strict_hash=True,
    )
    result["runner"] = {
        "annotation_path": str(annotation_path),
        "lifecycle_report_path": str(lifecycle_report_path),
        "payload_built_by": "generate_l0_three_walk_three_seg_neutral_review_html._build_payload",
        "annotation_validated_by": "generate_l0_three_walk_three_seg_neutral_review_html.validate_annotation_document",
        "manual_labels_passed_to_production": False,
    }
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", "--annotation-json", "--manual", type=Path, default=DEFAULT_ANNOTATION_PATH)
    parser.add_argument("--lifecycle-report", type=Path, default=DEFAULT_LIFECYCLE_REPORT_PATH)
    parser.add_argument("--json-out", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    result = run(annotation_path=args.annotations, lifecycle_report_path=args.lifecycle_report)
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "schema_version": result["schema_version"],
                "status": result["status"],
                "recommendation": result["recommendation"],
                "observed_precision": result.get("observed_precision"),
                "neutral_queue_lifecycle": (result.get("lifecycle_counts") or {}).get("neutral_queue"),
                "gate15_lifecycle": (result.get("lifecycle_counts") or {}).get("gate15"),
            },
            ensure_ascii=False,
        )
    )
    status = result.get("status")
    if status == "available" and result.get("recommendation") in {"promote", "refine"}:
        return 0
    if status == "insufficient":
        return 1
    return 2


__all__ = [
    "DEFAULT_ANNOTATION_PATH",
    "DEFAULT_LIFECYCLE_REPORT_PATH",
    "DEFAULT_OUTPUT",
    "EVALUATOR_RULE_VERSION",
    "FROZEN_LIFECYCLE_REPORT_SHA256",
    "NeutralEvaluationUnavailable",
    "evaluate_annotation_document",
    "main",
    "run",
    "validate_lifecycle_report",
]


if __name__ == "__main__":
    raise SystemExit(main())
