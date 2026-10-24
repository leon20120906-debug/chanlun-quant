"""Generate the nine-case neutral comparison page for L0 three-walk candidates.

This is an audit-only annotation tool.  It compares the frozen blue current
three-walk partition with the frozen yellow candidate partition and exposes
only the rescued red block as read-only context.  The formal role-gate report
is used as mechanical input; its manual labels and gate metrics are never
copied into this payload.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
DELIVERY_SRC = ROOT / "delivery" / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(DELIVERY_SRC) not in sys.path:
    sys.path.insert(0, str(DELIVERY_SRC))

from scripts.audit import analyze_l0_three_walk_role_gate as role_gate  # noqa: E402
from scripts.audit.analyze_l0_manual_gold_current_code import _load_root_l0  # noqa: E402


SCHEMA_VERSION = "chan_l0_three_walk_three_seg_neutral_review_v1"
EXPORT_SCHEMA = "chan_l0_three_walk_three_seg_neutral_annotations_v1"
REPORT_SCHEMA = "l0_three_walk_role_gate_diagnostic_v1"
AS_OF_ROOT_IDX = 5020
DOMAIN = (1, AS_OF_ROOT_IDX)
SYMBOL = "XAUUSD"
BASE_LEVEL = "L0"
DOWNLOAD_FILENAME = "xauusd_l0_three_walk_three_seg_neutral_annotations_v1.json"
STORAGE_NAMESPACE = "chan_l0_three_walk_three_seg_neutral_v1_"

INPUT_PATH = role_gate.DEFAULT_ROOT_L0
ROLE_GATE_REPORT_PATH = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_three_walk_role_gate_asof5020_20260901.json"
)
OUTPUT_PATH = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_three_walk_three_seg_neutral_review_9_20260901.html"
)

EXPECTED_CANDIDATE_IDS = (
    "w929:3-3-9",
    "w947:7-3-3",
    "w988:7-9-3",
    "w989:9-3-3",
    "w1006:3-3-11",
    "w1136:5-3-9",
    "w1136:5-5-7",
    "w1136:5-9-3",
    "w1140:5-3-9",
)

# These are registered facts from the authoritative input files.  Runtime
# input is accepted only when it matches these values.
FROZEN_REPORT_SHA256 = "d41d1ebfd8b97640accf8b46e1ba4bd9b5d893232efdfb4f0c34e075b2bac024"
ROOT_PREFIX_SHA256 = "e1682ada4a9ec40e9fe8656b00625d3283211d2aaa280d572e9683f8226c810b"
FROZEN_CANDIDATE_SUMMARY_SHA256 = "cb609b2913abe0d51c8804dd80906c2cf6c42dd796ac8166964cf7206c43425f"
FROZEN_CANDIDATE_ID_MANIFEST_SHA256 = "3c5714517a57625a0adce6e263244de8cc7666ab08747847cc64980c3fd5840b"
FROZEN_FEATURE_MANIFEST_SHA256 = "d19f28fe46427b6284d1ce12ab8d8ae141ca2f359585caade356473ce4c96cbb"
SELECTED_CANDIDATE_MANIFEST_SHA256 = "84c7afc748617e78de490cb287d2343ecd1641e9cc8e5056768503196369b592"
CASE_MANIFEST_SHA256 = "d9407f768cf458f3957ed745b2af45ed21e81661a5c75a93dad1a30b0159a4e6"
COVERAGE_PATH = ROOT / "rengong" / "xauusd_l0_three_walk_dispute_annotations_v2.json"
COVERAGE_FILE_SHA256 = "ced28a710c72cf3adec6ceca34177e97a4f9ae2556a266a1aadb94575d1247f0"
COVERAGE_CASE_IDS = (
    "w880:7-3-3",
    "w905:5-5-9",
    "w906:5-9-3",
    "w1004:7-3-5",
    "w1135:5-5-9",
    "w1141:3-9-7",
)
COVERAGE_ID_MANIFEST_SHA256 = "a919e24e0f93036a61e7648baaf68534f197eefafe8a15da72ad3e745aed75ec"
MECHANICAL_GATE_COUNT = 15
MECHANICAL_GATE_FAILURE_COUNT = 1091
MECHANICAL_GATE_IDS = (
    "w880:7-3-3",
    "w905:5-5-9",
    "w906:5-9-3",
    "w929:3-3-9",
    "w947:7-3-3",
    "w988:7-9-3",
    "w989:9-3-3",
    "w1004:7-3-5",
    "w1006:3-3-11",
    "w1135:5-5-9",
    "w1136:5-3-9",
    "w1136:5-5-7",
    "w1136:5-9-3",
    "w1140:5-3-9",
    "w1141:3-9-7",
)
MECHANICAL_GATE_ID_MANIFEST_SHA256 = "f3319af42121208fee63c6055ca3a58ada75566e71d4481100f271b94651c5f2"
QUEUE_ID_MANIFEST_SHA256 = SELECTED_CANDIDATE_MANIFEST_SHA256

_STRICT_TIMESTAMP_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})"
    r"(?:\.\d{1,6})?(Z|[+-]\d{2}:\d{2})$"
)

CASE_KEYS = (
    "case_id",
    "window_id",
    "window_position",
    "main_range",
    "context_range",
    "outer_ranges",
    "current_partition",
    "candidate_partition",
    "red_range",
    "red_role_facts",
    "current_walks",
    "candidate_walks",
    "segments",
    "overlapping_case_ids",
    "default_annotation",
)
ANNOTATION_KEYS = (
    "case_id",
    "decision",
    "split_after_segment_indices",
    "derived_split_ranges",
    "explanation",
    "confirmed",
    "timestamp",
)
DECISIONS = ("A", "B", "C", "D")
FORBIDDEN_PAYLOAD_KEYS = frozenset(
    {
        "labels",
        "truth",
        "prediction",
        "predictions",
        "gate_scores",
        "gate_statuses",
        "recomputed_gates",
        "true_positive",
        "false_positive",
        "false_negative",
        "true_negative",
        "tp",
        "fp",
        "fn",
        "tn",
    }
)


def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _int(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("boolean is not an integer index")
    return int(value)


def _pair(value: Any, name: str) -> list[int]:
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 2
        or any(isinstance(item, bool) for item in value)
    ):
        raise ValueError(f"{name} must be an ordered pair")
    result = [_int(value[0]), _int(value[1])]
    if result[1] < result[0]:
        raise ValueError(f"{name} is reversed")
    return result


def _low(row: Mapping[str, Any]) -> float:
    value = row.get("low", row.get("l"))
    if value is not None:
        return float(value)
    return min(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))


def _high(row: Mapping[str, Any]) -> float:
    value = row.get("high", row.get("h"))
    if value is not None:
        return float(value)
    return max(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction", row.get("dir", "")) or "").strip().lower()
    if value in {"up", "down"}:
        return value
    try:
        return "up" if float(row.get("p2")) >= float(row.get("p1")) else "down"
    except (TypeError, ValueError):
        return ""


def _normalise_segments(rows: Sequence[Mapping[str, Any]]) -> dict[int, dict[str, Any]]:
    output: dict[int, dict[str, Any]] = {}
    for position, raw in enumerate(rows, start=1):
        if not isinstance(raw, Mapping):
            continue
        value = raw.get("global_idx", raw.get("idx", raw.get("local_idx", position)))
        index = _int(value)
        if index in output:
            raise ValueError(f"duplicate source segment {index}")
        row = dict(raw)
        row.update(
            {
                "global_idx": index,
                "low": _low(raw),
                "high": _high(raw),
                "direction": _direction(raw),
            }
        )
        output[index] = row
    if list(sorted(output)) != list(range(1, len(output) + 1)):
        raise ValueError("source segments must be one-based and continuous")
    return output


def _ranges_from_partition(candidate: Mapping[str, Any], key: str) -> list[list[int]]:
    partition = candidate.get(key)
    if not isinstance(partition, Mapping):
        raise ValueError(f"candidate {candidate.get('candidate_id')} missing {key}")
    raw = partition.get("ranges")
    if isinstance(raw, Mapping):
        raw_values = [raw.get(role) for role in ("left", "middle", "right")]
    elif isinstance(raw, list):
        raw_values = raw
    else:
        raise ValueError(f"candidate {candidate.get('candidate_id')} has invalid {key}")
    if len(raw_values) != 3:
        raise ValueError(f"candidate {candidate.get('candidate_id')} must contain three walks")
    return [_pair(value, f"{key} range") for value in raw_values]


def _validate_three_ranges(ranges: Sequence[Sequence[int]], scope: Sequence[int], name: str) -> None:
    scope_pair = _pair(scope, f"{name} scope")
    if len(ranges) != 3 or list(ranges[0])[:1] != scope_pair[:1] or list(ranges[-1])[1:] != scope_pair[1:]:
        raise ValueError(f"{name} must cover its scope with three walks")
    for left, right in zip(ranges, ranges[1:]):
        if int(left[1]) + 1 != int(right[0]):
            raise ValueError(f"{name} has a gap or overlap")
    for bounds in ranges:
        length = int(bounds[1]) - int(bounds[0]) + 1
        if length < 3 or length % 2 == 0:
            raise ValueError(f"{name} walks must be odd and at least 3")


def _walk_view(bounds: Sequence[int], segment_by_idx: Mapping[int, Mapping[str, Any]]) -> dict[str, Any]:
    start, end = _pair(bounds, "walk range")
    indices = list(range(start, end + 1))
    rows = [segment_by_idx.get(index) for index in indices]
    if any(row is None for row in rows):
        raise ValueError("walk source segment is unavailable")
    return {
        "range": [start, end],
        "segment_indices": indices,
        "length": len(indices),
        "direction": str((rows[0] or {}).get("direction") or ""),
    }


def _numeric(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result and abs(result) != float("inf") else None


def _block_length(block: Mapping[str, Any]) -> int | None:
    try:
        bounds = _pair(block.get("range"), "block range")
    except (TypeError, ValueError):
        return None
    return bounds[1] - bounds[0] + 1


def _candidate_id_shape(candidate: Mapping[str, Any]) -> tuple[str, tuple[int, ...]] | None:
    candidate_id = str(candidate.get("candidate_id") or "")
    if ":" not in candidate_id:
        return None
    window_id, encoded_lengths = candidate_id.split(":", 1)
    try:
        lengths = tuple(int(value) for value in encoded_lengths.split("-"))
    except (TypeError, ValueError):
        return None
    if len(lengths) != 3 or any(length < 3 or length % 2 == 0 for length in lengths):
        return None
    return window_id, lengths


def _partition_ranges_for_gate(candidate: Mapping[str, Any], key: str) -> list[list[int]] | None:
    try:
        ranges = _ranges_from_partition(candidate, key)
        window = _pair(candidate.get("window_range"), "candidate window")
        _validate_three_ranges(ranges, window, f"{key} gate")
        partition = candidate.get(key)
        declared_lengths = partition.get("lengths") if isinstance(partition, Mapping) else None
        if declared_lengths is not None and declared_lengths != [end - start + 1 for start, end in ranges]:
            return None
    except (TypeError, ValueError):
        return None
    return ranges


def _blocks_match_partition(blocks: Any, ranges: Sequence[Sequence[int]]) -> bool:
    if not isinstance(blocks, list) or len(blocks) != len(ranges):
        return False
    return all(
        isinstance(block, Mapping)
        and _pair(block.get("range"), "recomputed block range") == list(bounds)
        and _block_length(block) == int(bounds[1]) - int(bounds[0]) + 1
        for block, bounds in zip(blocks, ranges)
    )


def _three_walk_neutral_b_and_d_gate(candidate: Mapping[str, Any]) -> bool:
    """Return the labels-free mechanical B∧D gate for one report candidate."""
    try:
        if not isinstance(candidate, Mapping):
            return False
        shape = _candidate_id_shape(candidate)
        if shape is None or shape[0] != str(candidate.get("window_id") or ""):
            return False
        features = candidate.get("features")
        if not isinstance(features, Mapping):
            return False
        role_facts = features.get("role_facts")
        production = features.get("production_gates")
        feature_partition = features.get("partition")
        if (
            not isinstance(role_facts, Mapping)
            or role_facts.get("role_rescued") is not True
            or not isinstance(production, Mapping)
            or production.get("status") != "pass"
            or production.get("all_required_gates_pass") is not True
            or not isinstance(feature_partition, Mapping)
            or tuple(_int(value) for value in feature_partition.get("candidate_lengths", [])) != shape[1]
        ):
            return False
        recomputed = candidate.get("recomputed_gates")
        if not isinstance(recomputed, Mapping) or recomputed.get("status") != "pass":
            return False
        gate_statuses = recomputed.get("gate_statuses")
        if (
            not isinstance(gate_statuses, Mapping)
            or not gate_statuses
            or any(value != "pass" for value in gate_statuses.values())
        ):
            return False
        current_ranges = _partition_ranges_for_gate(candidate, "current_partition")
        candidate_ranges = _partition_ranges_for_gate(candidate, "candidate_partition")
        if current_ranges is None or candidate_ranges is None:
            return False
        if [end - start + 1 for start, end in candidate_ranges] != list(shape[1]):
            return False
        if not _blocks_match_partition(recomputed.get("current_blocks"), current_ranges):
            return False
        if not _blocks_match_partition(recomputed.get("candidate_blocks"), candidate_ranges):
            return False
        current_blocks = recomputed["current_blocks"]
        candidate_blocks = recomputed["candidate_blocks"]

        comparable = 0
        endpoint_delta = 0.0
        for current, candidate_block in zip(current_blocks, candidate_blocks):
            if _block_length(current) is None or _block_length(candidate_block) is None:
                return False
            if _block_length(current) >= 5 and _block_length(candidate_block) >= 5:
                current_score = _numeric(current.get("strict_endpoint_extreme_score"))
                candidate_score = _numeric(candidate_block.get("strict_endpoint_extreme_score"))
                if current_score is not None and candidate_score is not None:
                    comparable += 1
                    endpoint_delta += candidate_score - current_score
        if comparable < 1 or endpoint_delta < 0.0:
            return False

        if len(candidate_blocks) != 3 or any(
            block.get("formal_confirmation_status") != "pass" for block in candidate_blocks
        ):
            return False

        def movement_endpoint_means(blocks: Sequence[Mapping[str, Any]]) -> tuple[float, float] | None:
            values: list[tuple[float, float]] = []
            for block in blocks:
                if _block_length(block) is None or _block_length(block) < 5:
                    continue
                movement = _numeric(block.get("movement"))
                endpoint = _numeric(block.get("strict_endpoint_extreme_score"))
                if movement is None or endpoint is None:
                    return None
                values.append((movement, endpoint))
            if not values:
                return None
            return (
                sum(item[0] for item in values) / len(values),
                sum(item[1] for item in values) / len(values),
            )

        current_means = movement_endpoint_means(current_blocks)
        candidate_means = movement_endpoint_means(candidate_blocks)
        if current_means is None or candidate_means is None:
            return False
        tolerance = 1e-10
        return (
            candidate_means[0] >= current_means[0] - tolerance
            and candidate_means[1] >= current_means[1] - tolerance
        )
    except (TypeError, ValueError, KeyError, OverflowError):
        return False


def mechanical_gate_candidates(report: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Enumerate all report candidates and retain the frozen B∧D gate rows."""
    candidates = report.get("candidates") if isinstance(report, Mapping) else None
    if not isinstance(candidates, list):
        raise ValueError("role-gate report candidates are missing")
    output = [candidate for candidate in candidates if _three_walk_neutral_b_and_d_gate(candidate)]
    ids = [str(row.get("candidate_id") or "") for row in output]
    if len(output) != MECHANICAL_GATE_COUNT or ids != list(MECHANICAL_GATE_IDS):
        raise ValueError("mechanical B∧D gate does not match the frozen 15-candidate manifest")
    if selected_candidate_manifest(output)["sha256"] != MECHANICAL_GATE_ID_MANIFEST_SHA256:
        raise ValueError("mechanical B∧D gate manifest hash mismatch")
    return output


def coverage_case_ids(coverage_payload: Mapping[str, Any]) -> tuple[str, ...]:
    """Read only the six previously reviewed IDs; ignore every annotation value."""
    cases = coverage_payload.get("cases") if isinstance(coverage_payload, Mapping) else None
    if not isinstance(cases, list):
        raise ValueError("coverage annotations cases are missing")
    ids = tuple(str(case.get("case_id") or "") for case in cases if isinstance(case, Mapping))
    if ids != COVERAGE_CASE_IDS:
        raise ValueError("coverage candidate IDs do not match the frozen six-case manifest")
    if selected_candidate_manifest(ids)["sha256"] != COVERAGE_ID_MANIFEST_SHA256:
        raise ValueError("coverage ID manifest hash mismatch")
    return ids


def _queue_from_gate(
    gate_candidates: Sequence[Mapping[str, Any]], coverage_ids: Sequence[str],
) -> list[Mapping[str, Any]]:
    if tuple(coverage_ids) != COVERAGE_CASE_IDS:
        raise ValueError("coverage IDs are not the frozen six-case set")
    coverage = set(coverage_ids)
    output = [candidate for candidate in gate_candidates if str(candidate.get("candidate_id") or "") not in coverage]
    ids = [str(row.get("candidate_id") or "") for row in output]
    if ids != list(EXPECTED_CANDIDATE_IDS) or selected_candidate_manifest(output)["sha256"] != QUEUE_ID_MANIFEST_SHA256:
        raise ValueError("neutral queue does not match the frozen nine-candidate manifest")
    return output


def selected_mechanical_candidates(
    report: Mapping[str, Any], coverage_ids: Sequence[str] | None = None,
) -> list[Mapping[str, Any]]:
    """Return the 15-candidate gate minus the six reviewed coverage IDs."""
    gate = mechanical_gate_candidates(report)
    return _queue_from_gate(gate, COVERAGE_CASE_IDS if coverage_ids is None else coverage_ids)


def _validate_report(report: Mapping[str, Any]) -> None:
    if report.get("schema_version") != REPORT_SCHEMA or report.get("status") != "available":
        raise ValueError("formal role-gate report schema/status is not frozen")
    counts = report.get("counts")
    observed = counts.get("observed") if isinstance(counts, Mapping) else None
    if not isinstance(observed, Mapping) or {
        "candidate_count": observed.get("candidate_count"),
        "role_rescue_count": observed.get("role_rescue_count"),
        "partition_labelled_count": observed.get("partition_labelled_count"),
        "positive_count": observed.get("positive_count"),
        "negative_count": observed.get("negative_count"),
    } != {
        "candidate_count": 1106,
        "role_rescue_count": 235,
        "partition_labelled_count": 83,
        "positive_count": 6,
        "negative_count": 77,
    }:
        raise ValueError("formal role-gate report count contract is not frozen")
    input_freeze = report.get("input_freeze")
    if not isinstance(input_freeze, Mapping):
        raise ValueError("formal role-gate input freeze is missing")
    if (
        input_freeze.get("computed_candidate_summary_hash") != FROZEN_CANDIDATE_SUMMARY_SHA256
        or input_freeze.get("declared_candidate_summary_hash") != FROZEN_CANDIDATE_SUMMARY_SHA256
        or input_freeze.get("registered_candidate_summary_hash") != FROZEN_CANDIDATE_SUMMARY_SHA256
        or input_freeze.get("source_hash_checked") is not True
    ):
        raise ValueError("formal role-gate candidate summary is not fixed")
    if input_freeze.get("candidate_id_manifest", {}).get("sha256") != FROZEN_CANDIDATE_ID_MANIFEST_SHA256:
        raise ValueError("formal role-gate candidate ID manifest is not fixed")
    root_freeze = report.get("root_prefix_freeze")
    if not isinstance(root_freeze, Mapping) or root_freeze.get("canonical_sha256") != ROOT_PREFIX_SHA256:
        raise ValueError("formal role-gate root prefix is not fixed")
    if report.get("feature_manifest_hash") != FROZEN_FEATURE_MANIFEST_SHA256:
        raise ValueError("formal role-gate feature manifest is not fixed")
    temporal = report.get("temporal_safety")
    if not isinstance(temporal, Mapping) or (
        temporal.get("future_data_used_for_candidate_generation") != "not_verified"
        or temporal.get("production_partition_modified") is not False
    ):
        raise ValueError("formal role-gate temporal safety is not frozen")
    candidates = report.get("candidates")
    if not isinstance(candidates, list) or len(candidates) != 1106:
        raise ValueError("formal role-gate candidate list is not frozen")
    ids = [str(row.get("candidate_id") or "") for row in candidates if isinstance(row, Mapping)]
    if len(ids) != 1106 or len(ids) != len(set(ids)):
        raise ValueError("formal role-gate candidate IDs are not unique")


def _red_role_facts(
    candidate: Mapping[str, Any],
    position: int,
    bounds: Sequence[int],
) -> dict[str, Any]:
    role_blocks = candidate.get("role_blocks")
    if not isinstance(role_blocks, list) or position >= len(role_blocks):
        raise ValueError(f"candidate {candidate.get('candidate_id')} red role facts are missing")
    source = role_blocks[position]
    if not isinstance(source, Mapping) or source.get("range") != list(bounds):
        raise ValueError("red role fact range disagrees with candidate partition")
    start = int(bounds[0])
    roles = []
    for row in source.get("relative_roles") or []:
        if not isinstance(row, Mapping):
            raise ValueError("red role fact is invalid")
        roles.append(
            {
                "global_idx": start + _int(row.get("relative_offset")),
                "role": str(row.get("role") or ""),
                "center_id": row.get("center_id"),
            }
        )
    expected = list(range(int(bounds[0]), int(bounds[1]) + 1))
    if [row["global_idx"] for row in roles] != expected:
        raise ValueError("red roles must cover the rescued block")
    centers = []
    for center in source.get("centers") or []:
        if not isinstance(center, Mapping):
            raise ValueError("red center fact is invalid")
        mapped = {
            "center_id": _int(center.get("center_id")),
            "core_member_global_indices": [start + _int(value) for value in center.get("core_relative_offsets") or []],
            "extension_global_indices": [start + _int(value) for value in center.get("extension_relative_offsets") or []],
            "member_global_indices": [start + _int(value) for value in center.get("member_relative_offsets") or []],
            "member_count": _int(center.get("member_count", 0)),
            "dd": float(center.get("dd")),
            "gg": float(center.get("gg")),
        }
        centers.append(mapped)
    return {
        "block_position": int(position),
        "range": list(bounds),
        "roles": roles,
        "centers": centers,
        "connector_relative_offsets": [_int(value) for value in source.get("connector_relative_offsets") or []],
        "leave_relative_offsets": [_int(value) for value in source.get("leave_relative_offsets") or []],
    }


def _make_case(candidate: Mapping[str, Any], segment_by_idx: Mapping[int, Mapping[str, Any]]) -> dict[str, Any]:
    candidate_id = str(candidate.get("candidate_id") or "")
    main_range = _pair(candidate.get("window_range"), "candidate window")
    outer_raw = candidate.get("outer_ranges")
    if not isinstance(outer_raw, list) or len(outer_raw) != 2:
        raise ValueError(f"candidate {candidate_id} outer ranges are missing")
    outer_ranges = [_pair(value, "outer range") for value in outer_raw]
    if outer_ranges[0][1] + 1 != main_range[0] or main_range[1] + 1 != outer_ranges[1][0]:
        raise ValueError(f"candidate {candidate_id} outer ranges are not adjacent")
    current_ranges = _ranges_from_partition(candidate, "current_partition")
    candidate_ranges = _ranges_from_partition(candidate, "candidate_partition")
    _validate_three_ranges(current_ranges, main_range, f"{candidate_id} current")
    _validate_three_ranges(candidate_ranges, main_range, f"{candidate_id} candidate")
    context_range = [outer_ranges[0][0], outer_ranges[1][1]]
    context_indices = list(range(context_range[0], context_range[1] + 1))
    if any(index not in segment_by_idx for index in context_indices):
        raise ValueError(f"candidate {candidate_id} context source is unavailable")
    rescue = candidate.get("role_rescue")
    features = candidate.get("features")
    position = rescue.get("rescued_block_position") if isinstance(rescue, Mapping) else None
    if not isinstance(position, int) or position not in {0, 1, 2}:
        raise ValueError(f"candidate {candidate_id} has no unique rescued block")
    if not isinstance(features, Mapping) or features.get("role_facts", {}).get("role_rescued") is not True:
        raise ValueError(f"candidate {candidate_id} is not a mechanical role rescue")
    red_range = candidate_ranges[position]
    segments = []
    for index in context_indices:
        row = segment_by_idx[index]
        segments.append(
            {
                "global_idx": index,
                "t1": row.get("t1"),
                "t2": row.get("t2"),
                "p1": float(row.get("p1")),
                "p2": float(row.get("p2")),
                "low": float(row["low"]),
                "high": float(row["high"]),
                "direction": str(row.get("direction") or ""),
            }
        )
    current_walks = [_walk_view(bounds, segment_by_idx) for bounds in current_ranges]
    candidate_walks = [_walk_view(bounds, segment_by_idx) for bounds in candidate_ranges]
    return {
        "case_id": candidate_id,
        "window_id": str(candidate.get("window_id") or ""),
        "window_position": _int(candidate.get("window_position")),
        "main_range": main_range,
        "context_range": context_range,
        "outer_ranges": outer_ranges,
        "current_partition": {
            "ranges": current_ranges,
            "lengths": [view["length"] for view in current_walks],
            "directions": [view["direction"] for view in current_walks],
        },
        "candidate_partition": {
            "ranges": candidate_ranges,
            "lengths": [view["length"] for view in candidate_walks],
            "directions": [view["direction"] for view in candidate_walks],
            "boundary_after_segment_indices": [candidate_ranges[0][1], candidate_ranges[1][1]],
        },
        "red_range": list(red_range),
        "red_role_facts": _red_role_facts(candidate, position, red_range),
        "current_walks": current_walks,
        "candidate_walks": candidate_walks,
        "segments": segments,
        "overlapping_case_ids": [],
        "default_annotation": {
            "case_id": candidate_id,
            "decision": "D",
            "split_after_segment_indices": [],
            "derived_split_ranges": [],
            "explanation": "",
            "confirmed": False,
            "timestamp": None,
        },
    }


def _immutable_case_view(case: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: _copy(case[key])
        for key in CASE_KEYS
        if key != "default_annotation" and key in case
    }


def selected_candidate_manifest(candidates: Sequence[Mapping[str, Any]] | Sequence[str]) -> dict[str, Any]:
    ids = [
        str(row.get("case_id", row.get("candidate_id", ""))) if isinstance(row, Mapping) else str(row)
        for row in candidates
    ]
    return {
        "count": len(ids),
        "ordered_candidate_ids": ids,
        "sha256": _sha256_bytes(_canonical(ids).encode("utf-8")),
    }


def _manifest_hash(manifest: Sequence[Mapping[str, Any]]) -> str:
    return _sha256_bytes(_canonical(list(manifest)).encode("utf-8"))


def _annotation_pair(value: Any, name: str) -> list[int]:
    return _pair(value, name)


def _derived_split_ranges(scope: Sequence[int], boundaries: Sequence[int]) -> list[list[int]]:
    start, end = _pair(scope, "split scope")
    if len(boundaries) != 2 or list(boundaries) != sorted(set(boundaries)):
        raise ValueError("C requires two ordered split points")
    if any(isinstance(value, bool) or not isinstance(value, int) or value < start or value >= end for value in boundaries):
        raise ValueError("C split point is outside the window")
    ranges = [[start, boundaries[0]], [boundaries[0] + 1, boundaries[1]], [boundaries[1] + 1, end]]
    _validate_three_ranges(ranges, [start, end], "C corrected")
    return ranges


def _validate_timezone_timestamp(value: Any, name: str) -> None:
    if not isinstance(value, str) or not _STRICT_TIMESTAMP_RE.fullmatch(value):
        raise ValueError(f"{name} must be a strict ISO8601 timestamp with timezone")
    match = _STRICT_TIMESTAMP_RE.fullmatch(value)
    assert match is not None
    year, month, day, hour, minute, second = (int(match.group(index)) for index in range(1, 7))
    if year < 1:
        raise ValueError(f"{name} has an invalid year")
    zone = match.group(7)
    if zone != "Z":
        offset_hour = int(zone[1:3])
        offset_minute = int(zone[4:6])
        if offset_hour > 23 or offset_minute > 59:
            raise ValueError(f"{name} has an invalid timezone offset")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{name} must be an ISO8601 timestamp") from exc
    if (
        parsed.year != year
        or parsed.month != month
        or parsed.day != day
        or parsed.hour != hour
        or parsed.minute != minute
        or parsed.second != second
        or parsed.tzinfo is None
        or parsed.utcoffset() is None
    ):
        raise ValueError(f"{name} has an invalid date or time")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{name} must include a timezone")


def validate_annotation(annotation: Mapping[str, Any], case: Mapping[str, Any]) -> None:
    if not isinstance(annotation, Mapping) or set(annotation) != set(ANNOTATION_KEYS):
        raise ValueError("neutral annotation fields do not match schema")
    case_id = str(case.get("case_id") or "")
    if annotation.get("case_id") != case_id:
        raise ValueError("neutral annotation case_id does not match")
    decision = annotation.get("decision")
    if decision not in DECISIONS:
        raise ValueError("neutral decision must be A/B/C/D")
    points = annotation.get("split_after_segment_indices")
    ranges = annotation.get("derived_split_ranges")
    if (
        not isinstance(points, list)
        or any(isinstance(value, bool) or not isinstance(value, int) for value in points)
        or points != sorted(set(points))
        or not isinstance(ranges, list)
    ):
        raise ValueError("neutral split fields are invalid")
    main = _pair(case.get("main_range"), "case main range")
    if any(value < main[0] or value >= main[1] for value in points):
        raise ValueError("neutral split point is outside the window")
    if len(points) > 2:
        raise ValueError("C supports exactly two split points")
    if points:
        if len(points) == 2:
            expected = _derived_split_ranges(main, points)
            if ranges != expected:
                raise ValueError("derived_split_ranges must match C split points")
        elif ranges:
            raise ValueError("incomplete C draft cannot contain derived ranges")
    elif ranges:
        raise ValueError("derived ranges require C split points")
    if decision != "C" and (points or ranges):
        raise ValueError("only C may contain split fields")
    if not isinstance(annotation.get("explanation"), str) or len(annotation["explanation"]) > 4000:
        raise ValueError("neutral explanation is invalid")
    confirmed = annotation.get("confirmed")
    if not isinstance(confirmed, bool):
        raise ValueError("neutral confirmed must be boolean")
    if confirmed and decision == "C" and len(points) != 2:
        raise ValueError("confirmed C requires two split points")
    if confirmed and decision != "C" and (points or ranges):
        raise ValueError("confirmed A/B/D cannot contain C fields")
    timestamp = annotation.get("timestamp")
    if confirmed:
        _validate_timezone_timestamp(timestamp, "neutral timestamp")
    elif timestamp is not None:
        raise ValueError("unconfirmed neutral annotation timestamp must be null")


def validate_confirmed_case(annotation: Mapping[str, Any], case: Mapping[str, Any]) -> None:
    if annotation.get("confirmed") is not True:
        raise ValueError("annotation is not confirmed")
    validate_annotation(annotation, case)


def _walk_case_keys(case: Mapping[str, Any]) -> None:
    if not isinstance(case, Mapping) or set(case) != set(CASE_KEYS):
        raise ValueError("neutral case fields do not match schema")
    main = _pair(case.get("main_range"), "case main range")
    context = _pair(case.get("context_range"), "case context range")
    outer = case.get("outer_ranges")
    if not isinstance(outer, list) or len(outer) != 2:
        raise ValueError("case outer ranges are invalid")
    outer_ranges = [_pair(value, "case outer range") for value in outer]
    if outer_ranges[0][1] + 1 != main[0] or main[1] + 1 != outer_ranges[1][0]:
        raise ValueError("case context outer ranges are not adjacent")
    if context != [outer_ranges[0][0], outer_ranges[1][1]]:
        raise ValueError("case context range is inconsistent")
    for key in ("current_partition", "candidate_partition"):
        partition = case.get(key)
        if not isinstance(partition, Mapping) or not isinstance(partition.get("ranges"), list):
            raise ValueError(f"case {key} is invalid")
        ranges = [_pair(value, f"{key} range") for value in partition["ranges"]]
        _validate_three_ranges(ranges, main, key)
        if partition.get("lengths") != [end - start + 1 for start, end in ranges]:
            raise ValueError(f"case {key} lengths are inconsistent")
        if not isinstance(partition.get("directions"), list) or len(partition["directions"]) != 3:
            raise ValueError(f"case {key} directions are invalid")
    red = _pair(case.get("red_range"), "red range")
    if red[0] < main[0] or red[1] > main[1]:
        raise ValueError("red range must be inside the candidate window")
    red_facts = case.get("red_role_facts")
    if not isinstance(red_facts, Mapping) or _pair(red_facts.get("range"), "red role range") != red:
        raise ValueError("red role facts are inconsistent")
    roles = red_facts.get("roles")
    expected_red = list(range(red[0], red[1] + 1))
    if not isinstance(roles, list) or [row.get("global_idx") for row in roles] != expected_red:
        raise ValueError("red roles must cover exactly the red range")
    for row in roles:
        if not isinstance(row, Mapping) or set(row) != {"global_idx", "role", "center_id"}:
            raise ValueError("red role row is invalid")
    for walk_key, partition_key in (("current_walks", "current_partition"), ("candidate_walks", "candidate_partition")):
        walks = case.get(walk_key)
        ranges = case[partition_key]["ranges"]
        if not isinstance(walks, list) or len(walks) != 3:
            raise ValueError(f"case {walk_key} is invalid")
        for walk, bounds in zip(walks, ranges):
            if not isinstance(walk, Mapping) or _pair(walk.get("range"), "walk view range") != bounds:
                raise ValueError(f"case {walk_key} range disagrees with partition")
            if walk.get("length") != bounds[1] - bounds[0] + 1:
                raise ValueError(f"case {walk_key} length disagrees with partition")
    segments = case.get("segments")
    if not isinstance(segments, list) or [row.get("global_idx") for row in segments] != list(range(context[0], context[1] + 1)):
        raise ValueError("case segments must cover context continuously")
    validate_annotation(case.get("default_annotation"), case)


def _assert_no_forbidden_keys(value: Any) -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            if str(key).lower() in FORBIDDEN_PAYLOAD_KEYS:
                raise ValueError(f"neutral payload contains forbidden key: {key}")
            _assert_no_forbidden_keys(item)
    elif isinstance(value, list):
        for item in value:
            _assert_no_forbidden_keys(item)


def _validate_payload(payload: Mapping[str, Any]) -> None:
    if not isinstance(payload, Mapping):
        raise ValueError("neutral payload must be an object")
    if payload.get("schema_version") != SCHEMA_VERSION or payload.get("export_schema_version") != EXPORT_SCHEMA:
        raise ValueError("neutral payload schema mismatch")
    if payload.get("symbol") != SYMBOL or payload.get("base_level") != BASE_LEVEL:
        raise ValueError("neutral payload identity mismatch")
    if payload.get("as_of_root_idx") != AS_OF_ROOT_IDX or payload.get("domain") != list(DOMAIN):
        raise ValueError("neutral payload must be frozen to root 1..5020")
    source = payload.get("source")
    if not isinstance(source, Mapping) or (
        source.get("report_sha256") != FROZEN_REPORT_SHA256
        or source.get("root_prefix_sha256") != ROOT_PREFIX_SHA256
        or source.get("candidate_summary_sha256") != FROZEN_CANDIDATE_SUMMARY_SHA256
        or source.get("candidate_id_manifest_sha256") != FROZEN_CANDIDATE_ID_MANIFEST_SHA256
        or source.get("feature_manifest_sha256") != FROZEN_FEATURE_MANIFEST_SHA256
        or source.get("coverage_file_sha256") != COVERAGE_FILE_SHA256
        or source.get("coverage_id_manifest_sha256") != COVERAGE_ID_MANIFEST_SHA256
    ):
        raise ValueError("neutral source freeze mismatch")
    selection = payload.get("selection")
    if not isinstance(selection, Mapping) or (
        selection.get("candidate_ids") != list(EXPECTED_CANDIDATE_IDS)
        or selection.get("expected_case_count") != len(EXPECTED_CANDIDATE_IDS)
        or selection.get("manual_influenced_selection") is not False
        or selection.get("candidate_manifest_sha256") != SELECTED_CANDIDATE_MANIFEST_SHA256
        or selection.get("basis") != "mechanical_gate_15_minus_previous_review_coverage_6"
        or selection.get("mechanical_gate_candidate_count") != MECHANICAL_GATE_COUNT
        or selection.get("mechanical_gate_candidate_ids") != list(MECHANICAL_GATE_IDS)
        or selection.get("mechanical_gate_manifest_sha256") != MECHANICAL_GATE_ID_MANIFEST_SHA256
        or selection.get("queue_candidate_count") != len(EXPECTED_CANDIDATE_IDS)
    ):
        raise ValueError("neutral selection manifest mismatch")
    coverage = selection.get("previously_reviewed_coverage")
    if not isinstance(coverage, Mapping) or (
        coverage.get("count") != len(COVERAGE_CASE_IDS)
        or coverage.get("candidate_ids") != list(COVERAGE_CASE_IDS)
        or coverage.get("file_sha256") != COVERAGE_FILE_SHA256
        or coverage.get("id_manifest_sha256") != COVERAGE_ID_MANIFEST_SHA256
    ):
        raise ValueError("neutral coverage manifest mismatch")
    cases = payload.get("cases")
    if not isinstance(cases, list) or [case.get("case_id") for case in cases] != list(EXPECTED_CANDIDATE_IDS):
        raise ValueError("neutral cases must match the nine fixed IDs")
    for case in cases:
        _walk_case_keys(case)
    manifest = payload.get("case_immutable_manifest")
    if not isinstance(manifest, list) or [item.get("case_id") for item in manifest] != list(EXPECTED_CANDIDATE_IDS):
        raise ValueError("neutral immutable case manifest mismatch")
    expected_manifest = [_immutable_case_view(case) for case in cases]
    if (
        manifest != expected_manifest
        or payload.get("case_immutable_manifest_sha256") != _manifest_hash(manifest)
        or payload.get("case_immutable_manifest_sha256") != CASE_MANIFEST_SHA256
    ):
        raise ValueError("neutral immutable case manifest hash mismatch")
    if payload.get("case_immutable_manifest_sha256") != payload.get("registered_case_manifest_sha256"):
        raise ValueError("neutral case manifest is not registered")
    progress = payload.get("progress")
    if not isinstance(progress, Mapping) or progress.get("total_cases") != 9:
        raise ValueError("neutral payload progress is invalid")
    _assert_no_forbidden_keys(payload)


def validate_payload(payload: Mapping[str, Any]) -> None:
    _validate_payload(payload)


def make_annotation_document(
    payload: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    _validate_payload(payload)
    supplied: dict[str, Mapping[str, Any]] = {}
    for row in rows or []:
        if not isinstance(row, Mapping) or row.get("case_id") in supplied:
            raise ValueError("neutral export contains unknown or duplicate case")
        if row.get("case_id") not in EXPECTED_CANDIDATE_IDS:
            raise ValueError("neutral export contains unknown case")
        supplied[str(row["case_id"])] = row
    annotations: list[dict[str, Any]] = []
    for case in payload["cases"]:
        annotation = supplied.get(str(case["case_id"]), case["default_annotation"])
        validate_annotation(annotation, case)
        annotations.append(_copy(annotation))
    reviewed = sum(bool(row.get("confirmed") is True) for row in annotations)
    return {
        "schema_version": EXPORT_SCHEMA,
        "source": _copy(payload["source"]),
        "selection": _copy(payload["selection"]),
        "case_immutable_manifest": _copy(payload["case_immutable_manifest"]),
        "case_immutable_manifest_sha256": payload["case_immutable_manifest_sha256"],
        "progress": {
            "total_cases": len(annotations),
            "reviewed_cases": reviewed,
            "unreviewed_cases": len(annotations) - reviewed,
            "complete": reviewed == len(annotations),
        },
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "cases": annotations,
    }


def validate_annotation_document(document: Mapping[str, Any], payload: Mapping[str, Any]) -> dict[str, Any]:
    _validate_payload(payload)
    expected_keys = {
        "schema_version",
        "source",
        "selection",
        "case_immutable_manifest",
        "case_immutable_manifest_sha256",
        "progress",
        "exported_at",
        "cases",
    }
    if not isinstance(document, Mapping) or set(document) != expected_keys or document.get("schema_version") != EXPORT_SCHEMA:
        raise ValueError("neutral export schema mismatch")
    for key in ("source", "selection", "case_immutable_manifest", "case_immutable_manifest_sha256"):
        if document.get(key) != payload.get(key):
            raise ValueError("neutral export frozen source mismatch")
    _validate_timezone_timestamp(document.get("exported_at"), "neutral export timestamp")
    cases = document.get("cases")
    if not isinstance(cases, list) or [row.get("case_id") for row in cases] != list(EXPECTED_CANDIDATE_IDS):
        raise ValueError("neutral export case order mismatch")
    by_id = {case["case_id"]: case for case in payload["cases"]}
    for annotation in cases:
        validate_annotation(annotation, by_id[annotation["case_id"]])
    reviewed = sum(bool(row.get("confirmed") is True) for row in cases)
    progress = document.get("progress")
    if not isinstance(progress, Mapping) or set(progress) != {"total_cases", "reviewed_cases", "unreviewed_cases", "complete"}:
        raise ValueError("neutral export progress fields mismatch")
    if progress != {
        "total_cases": len(cases),
        "reviewed_cases": reviewed,
        "unreviewed_cases": len(cases) - reviewed,
        "complete": reviewed == len(cases),
    }:
        raise ValueError("neutral export progress mismatch")
    return dict(document)


def _build_payload(
    *,
    input_path: Path = INPUT_PATH,
    role_gate_report_path: Path = ROLE_GATE_REPORT_PATH,
    domain_end: int = AS_OF_ROOT_IDX,
) -> dict[str, Any]:
    if int(domain_end) != AS_OF_ROOT_IDX:
        raise ValueError("neutral review is frozen to root prefix 1..5020")
    report = _load_json(role_gate_report_path)
    _validate_report(report)
    if _sha256_path(role_gate_report_path) != FROZEN_REPORT_SHA256:
        raise ValueError("formal role-gate report file hash mismatch")
    root_rows, input_facts = _load_root_l0(input_path)
    root_prefix = list(root_rows[:AS_OF_ROOT_IDX])
    if len(root_prefix) != AS_OF_ROOT_IDX:
        raise ValueError("root L0 is shorter than the frozen prefix")
    root_check = role_gate.validate_root_prefix(root_prefix, expected_digest=ROOT_PREFIX_SHA256)
    if not root_check["valid"]:
        raise ValueError("root L0 prefix hash/continuity mismatch")
    segment_by_idx = _normalise_segments(root_prefix)
    gate_candidates = mechanical_gate_candidates(report)
    # The coverage file is deliberately read only after the labels-free gate
    # and feature manifest have been frozen.  Only its six case IDs can affect
    # this queue; decisions/roles/labels are never inspected.
    if report.get("feature_manifest_hash") != FROZEN_FEATURE_MANIFEST_SHA256:
        raise ValueError("formal role-gate feature manifest is not fixed")
    coverage_payload = _load_json(COVERAGE_PATH)
    if _sha256_path(COVERAGE_PATH) != COVERAGE_FILE_SHA256:
        raise ValueError("previous review coverage file hash mismatch")
    coverage_ids = coverage_case_ids(coverage_payload)
    selected = _queue_from_gate(gate_candidates, coverage_ids)
    cases = [_make_case(candidate, segment_by_idx) for candidate in selected]
    for case in cases:
        case["overlapping_case_ids"] = [
            other["case_id"]
            for other in cases
            if other["case_id"] != case["case_id"]
            and other["main_range"][0] <= case["main_range"][1]
            and case["main_range"][0] <= other["main_range"][1]
        ]
    immutable = [_immutable_case_view(case) for case in cases]
    case_manifest_hash = _manifest_hash(immutable)
    source = {
        "role_gate_report": role_gate_report_path.relative_to(ROOT).as_posix()
        if role_gate_report_path.is_absolute() and str(role_gate_report_path).startswith(str(ROOT))
        else str(role_gate_report_path),
        "report_sha256": FROZEN_REPORT_SHA256,
        "report_schema": REPORT_SCHEMA,
        "root_l0": str(input_path),
        "root_prefix_range": [1, AS_OF_ROOT_IDX],
        "root_prefix_sha256": ROOT_PREFIX_SHA256,
        "candidate_summary_sha256": FROZEN_CANDIDATE_SUMMARY_SHA256,
        "candidate_id_manifest_sha256": FROZEN_CANDIDATE_ID_MANIFEST_SHA256,
        "feature_manifest_sha256": FROZEN_FEATURE_MANIFEST_SHA256,
        "coverage_file": COVERAGE_PATH.relative_to(ROOT).as_posix(),
        "coverage_file_sha256": COVERAGE_FILE_SHA256,
        "coverage_id_manifest_sha256": COVERAGE_ID_MANIFEST_SHA256,
        "input_facts": _copy(input_facts),
    }
    storage_material = _canonical(
        {
            "schema_version": SCHEMA_VERSION,
            "report": source["report_sha256"],
            "root": source["root_prefix_sha256"],
            "manifest": case_manifest_hash,
        }
    ).encode("utf-8")
    payload = {
        "schema_version": SCHEMA_VERSION,
        "export_schema_version": EXPORT_SCHEMA,
        "title": "XAUUSD L0 三走势中性复核（9例）",
        "symbol": SYMBOL,
        "base_level": BASE_LEVEL,
        "as_of_root_idx": AS_OF_ROOT_IDX,
        "domain": list(DOMAIN),
        "source": source,
        "selection": {
            "basis": "mechanical_gate_15_minus_previous_review_coverage_6",
            "candidate_ids": list(EXPECTED_CANDIDATE_IDS),
            "candidate_manifest_sha256": SELECTED_CANDIDATE_MANIFEST_SHA256,
            "mechanical_gate_candidate_count": MECHANICAL_GATE_COUNT,
            "mechanical_gate_candidate_ids": list(MECHANICAL_GATE_IDS),
            "mechanical_gate_manifest_sha256": MECHANICAL_GATE_ID_MANIFEST_SHA256,
            "previously_reviewed_coverage": {
                "count": len(coverage_ids),
                "candidate_ids": list(coverage_ids),
                "file_sha256": COVERAGE_FILE_SHA256,
                "id_manifest_sha256": COVERAGE_ID_MANIFEST_SHA256,
            },
            "queue_candidate_count": len(selected),
            "expected_case_count": len(EXPECTED_CANDIDATE_IDS),
            "manual_influenced_selection": False,
        },
        "runner": {
            "mode": "frozen_formal_role_gate_posthoc",
            "as_of_root_idx": AS_OF_ROOT_IDX,
            "classified_input_row_count": AS_OF_ROOT_IDX,
            "previous_state_used": False,
            "manual_loaded_after_production_call": True,
            "coverage_loaded_after_mechanical_gate": True,
            "manual_json_passed_to_production": False,
        },
        "temporal_safety": {
            "future_data_used_for_candidate_generation": "not_verified",
            "raw_feature_rows_bounded_to_observation": True,
            "repainting": "not_verified",
            "incremental_full_recompute_parity": "not_verified",
            "production_partition_modified": False,
        },
        "case_immutable_manifest": immutable,
        "case_immutable_manifest_sha256": case_manifest_hash,
        "registered_case_manifest_sha256": CASE_MANIFEST_SHA256,
        "storage_fingerprint": _sha256_bytes(storage_material)[:24],
        "rules": {
            "scope": "整图显示3个相邻候选走势，不是一个走势；本例只判断黄色边界是否应替代蓝色",
            "selection": "先遍历全部1106个机械候选；必须通过role rescue、重算production gates、B与D机械条件，再扣除6个已复核case",
            "B_gate": "同位置current/candidate均不少于5段的可比走势，strict endpoint score差值总和非负且至少一个可比位置",
            "D_gate": "candidate三走势均formal pass；candidate相对current的5段以上走势movement均值与strict endpoint均值均不劣（容差1e-10）",
            "coverage": "仅使用既有复核文件中的6个case_id作为coverage；不读取decision、roles或其他人工字段",
            "A": "采用黄色新三走势",
            "B": "保留蓝色当前三走势",
            "C": "两者都不对；填写两个after-seg边界并派生覆盖window的三个连续奇数走势",
            "D": "不确定",
            "red_block": "红色仅为机械 rescued block/roles，只读",
            "independent_cases": "同一window的candidate逐例独立判断",
        },
        "progress": {
            "total_cases": len(cases),
            "reviewed_cases": 0,
            "unreviewed_cases": len(cases),
            "complete": False,
        },
        "cases": cases,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    _validate_payload(payload)
    return payload


def _replace_once(text: str, target: str, replacement: str) -> str:
    count = text.count(target)
    if count != 1:
        raise ValueError(f"neutral HTML placeholder {target!r} expected once, got {count}")
    return text.replace(target, replacement, 1)


NEUTRAL_HTML_TEMPLATE = r'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__NEUTRAL_TITLE__</title>
<style>
:root{--bg:#07111d;--panel:#0e1d2d;--line:#2b4b66;--text:#eaf3fb;--muted:#9db4c7;--blue:#4da3ff;--yellow:#f4c542;--red:#f04b5f;--green:#6ee7a0;--bad:#ff8796}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:"KaiTi","楷体","STKaiti","Times New Roman",serif}button,input,select,textarea{font:14px "KaiTi","楷体","Times New Roman",serif;background:#10273b;color:var(--text);border:1px solid #3b607c;border-radius:6px;padding:6px 8px}button{cursor:pointer}.numeric,svg text{font-family:"Times New Roman",serif}header{position:sticky;top:0;z-index:10;background:#081522f2;border-bottom:1px solid var(--line);padding:10px 14px}h1{font-size:21px;margin:0 0 6px}.toolbar,.decisionbar,.cbar{display:flex;align-items:center;gap:7px;flex-wrap:wrap}.grow{flex:1}.hint{color:var(--muted);font-size:13px;line-height:1.55}.primary{border-color:var(--yellow);color:var(--yellow)}main{padding:12px 14px}.panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px;margin-bottom:10px}.casebar{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.case-id{color:var(--yellow)}#viewport{width:100%;height:min(66vh,680px);min-height:410px;overflow-x:auto;overflow-y:hidden;background:#06131f;border-radius:8px;cursor:grab}#viewport.dragging{cursor:grabbing}#chart{display:block;height:100%;min-height:410px}.legend{display:flex;gap:13px;flex-wrap:wrap;margin-top:7px;font-size:13px}.legend span{white-space:nowrap}.swatch{display:inline-block;width:24px;height:3px;vertical-align:middle;margin-right:4px}.blue{background:var(--blue)}.yellow{background:var(--yellow)}.red{background:var(--red);height:10px;opacity:.65}.decisionbar{font-size:15px}.decisionbar label{display:flex;align-items:center;gap:6px}.decisionbar select{min-width:260px}.c-panel{display:none}.c-panel.visible{display:block}.grid{display:grid;grid-template-columns:minmax(280px,420px) 1fr;gap:10px}.field{display:flex;align-items:center;gap:6px;margin:5px 0}.field input{width:100%;min-width:0}textarea{width:100%;min-height:85px;resize:vertical}.status-ok{color:var(--green)}.status-bad{color:var(--bad)}#summary,#cRanges,#status{font-size:13px;line-height:1.55}@media(max-width:900px){.grid{grid-template-columns:1fr}#viewport{height:57vh}}
</style></head>
<body><header><h1>__NEUTRAL_HEADING__</h1><div class="hint">整图显示3个相邻候选走势，不是一个走势；本例只判断黄色边界是否应替代蓝色。蓝色=current，黄色=candidate，红色=rescue block/roles（只读）。</div><div class="toolbar"><button id="prevCase">上一例</button><button id="nextCase">下一例</button><label>跳转 <input id="caseJump" size="16" placeholder="case id"></label><button id="jumpCase">跳转</button><label>缩放 <input id="zoom" type="range" min="8" max="90" value="28"></label><button id="zoomOut">缩小</button><button id="zoomIn">放大</button><button id="fit">适合窗口</button><label><input id="prices" type="checkbox" checked> 显示端点价格</label><label><input id="segIds" type="checkbox" checked> 显示seg序号</label><span class="grow"></span><span id="progress" class="numeric">已完成 0/__NEUTRAL_PROGRESS_COUNT__</span><span id="saved" class="hint"></span><button id="exportNeutral" class="primary">导出标注</button><label>导入<input id="importNeutral" type="file" accept="application/json" hidden></label></div></header>
<main><section class="panel"><div id="casebar" class="casebar"></div><div id="viewport"><svg id="chart" aria-label="L0 三走势中性复核图"></svg></div><div class="legend"><span><i class="swatch blue"></i>蓝色 current 三走势</span><span><i class="swatch yellow"></i>黄色 candidate 三走势</span><span><i class="swatch red"></i>红色 rescued block/roles，只读</span><span>同一window的多个candidate逐例独立判断</span></div></section><section class="panel"><div class="decisionbar"><label>本例裁决 <select id="decision"><option value="D">D：不确定</option><option value="A">A：采用黄色新三走势</option><option value="B">B：保留蓝色当前三走势</option><option value="C">C：两者都不对</option></select></label><span id="decisionHint" class="hint"></span></div><div id="cPanel" class="c-panel"><div class="hint">C：填写两个 after-seg 边界；系统派生覆盖整个 window 的三个连续、奇数且不少于3段走势。</div><div class="cbar"><input id="cBoundaryInput" inputmode="numeric" size="12" placeholder="after seg"><button id="addCBoundary">添加切点</button><button id="removeCBoundary">删除最后切点</button><button id="clearCBoundaries">清空切点</button></div><div id="cBoundaryList" class="hint"></div><div id="cRanges" class="hint"></div></div></section><section class="grid"><section class="panel"><div id="summary"></div><div class="field"><label for="explanation">复核说明</label></div><textarea id="explanation" maxlength="4000" placeholder="记录为什么选择A/B/C/D；C请说明两个边界依据"></textarea></section><section class="panel"><button id="confirmCase" class="primary">确认本例</button> <span id="confirmationStatus" class="hint"></span><div id="status" class="hint"></div><div class="hint">确认后才计入进度；草稿会自动保存到本地浏览器。导入结果必须通过严格的冻结源、case顺序和C条件校验。</div></section></section></main>
<script id="role-data" type="application/json">__NEUTRAL_PAYLOAD__</script><script>
const data=JSON.parse(document.getElementById('role-data').textContent);const PAYLOAD_SCHEMA='__NEUTRAL_SCHEMA__';const EXPORT_SCHEMA='__NEUTRAL_EXPORT_SCHEMA__';const STORAGE_NAMESPACE='__NEUTRAL_STORAGE_NAMESPACE__';const DOWNLOAD_FILENAME='__NEUTRAL_DOWNLOAD_FILENAME__';const CASE_IDS=__NEUTRAL_CASE_IDS__;const CASE_COUNT=__NEUTRAL_JS_CASE_COUNT__;const DECISIONS=new Set(['A','B','C','D']);const ANNOTATION_KEYS=__NEUTRAL_ANNOTATION_KEYS__;const cases=data.cases||[];const caseById=new Map(cases.map(item=>[item.case_id,item]));const storageKey=STORAGE_NAMESPACE+data.storage_fingerprint;let currentIndex=0;let zoomPx=28;let dragging=false;let dragX=0;let scrollStart=0;let states=new Map(cases.map(item=>[item.case_id,clone(item.default_annotation)]));
function $(id){return document.getElementById(id)}function isRecord(value){return value!==null&&typeof value==='object'&&!Array.isArray(value)}function clone(value){return JSON.parse(JSON.stringify(value))}function same(a,b){if(a===b)return true;if(typeof a!==typeof b||a===null||b===null)return false;if(Array.isArray(a))return Array.isArray(b)&&a.length===b.length&&a.every((v,i)=>same(v,b[i]));if(isRecord(a)&&isRecord(b)){const ak=Object.keys(a).sort(),bk=Object.keys(b).sort();return same(ak,bk)&&ak.every(key=>same(a[key],b[key]))}return false}function exactKeys(object,keys){return isRecord(object)&&same(Object.keys(object).sort(),keys.slice().sort())}function pair(value,name){if(!Array.isArray(value)||value.length!==2||!Number.isSafeInteger(value[0])||!Number.isSafeInteger(value[1])||value[0]>value[1])throw new Error(name+'范围无效');return [value[0],value[1]]}function derive(scope,points){const s=pair(scope,'C scope');if(!Array.isArray(points)||points.length!==2||points[0]>=points[1]||points[0]<s[0]||points[1]>=s[1])throw new Error('C必须有两个window内部切点');const out=[[s[0],points[0]],[points[0]+1,points[1]],[points[1]+1,s[1]]];for(const walk of out){const n=walk[1]-walk[0]+1;if(n<3||n%2===0)throw new Error('C派生走势必须连续、奇数且不少于3段')}return out}function isoTimestamp(value,name,required){if(value===null||typeof value!=='string'||value.length===0){if(required)throw new Error(name+'必须为严格ISO8601时间');return}const match=/^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,6}))?(Z|[+-][0-9]{2}:[0-9]{2})$/.exec(value);if(!match)throw new Error(name+'必须为严格ISO8601时间');const year=Number(match[1]),month=Number(match[2]),day=Number(match[3]),hour=Number(match[4]),minute=Number(match[5]),second=Number(match[6]),zone=match[8];if(year<1||month<1||month>12||hour>23||minute>59||second>59)throw new Error(name+'日期或时间范围无效');const leap=year%4===0&&(year%100!==0||year%400===0),maxDay=[31,leap?29:28,31,30,31,30,31,31,30,31,30,31][month-1];if(day<1||day>maxDay)throw new Error(name+'日期或时间范围无效');if(zone!=='Z'){const offsetHour=Number(zone.slice(1,3)),offsetMinute=Number(zone.slice(4,6));if(offsetHour>23||offsetMinute>59)throw new Error(name+'时区偏移无效')}if(Number.isNaN(new Date(value).getTime()))throw new Error(name+'必须为严格ISO8601时间')}function validateAnnotation(annotation,item){if(!isRecord(annotation)||!exactKeys(annotation,ANNOTATION_KEYS))throw new Error('annotation字段不完整');if(annotation.case_id!==item.case_id||!DECISIONS.has(annotation.decision))throw new Error('annotation身份或decision无效');const main=pair(item.main_range,'window');const points=annotation.split_after_segment_indices,ranges=annotation.derived_split_ranges;if(!Array.isArray(points)||points.some(v=>!Number.isSafeInteger(v))||points.length>2||points.some(v=>v<main[0]||v>=main[1])||!Array.isArray(ranges))throw new Error('C字段无效');if(annotation.decision==='C'){if(points.length===2){const expected=derive(main,points);if(!same(ranges,expected))throw new Error('C派生范围不匹配')}else if(ranges.length)throw new Error('不完整C草稿不能有派生范围')}else if(points.length||ranges.length)throw new Error('A/B/D不能包含C字段');if(typeof annotation.explanation!=='string'||annotation.explanation.length>4000)throw new Error('说明无效');if(typeof annotation.confirmed!=='boolean')throw new Error('confirmed无效');if(annotation.confirmed&&annotation.decision==='C'&&points.length!==2)throw new Error('确认C必须有两个切点');if(annotation.confirmed&&annotation.decision!=='C'&&(points.length||ranges.length))throw new Error('确认A/B/D不能有C字段');if(annotation.confirmed)isoTimestamp(annotation.timestamp,'timestamp',true);else if(annotation.timestamp!==null)throw new Error('未确认标注的timestamp必须为null')}function validateConfirmedCase(annotation,item){if(annotation.confirmed!==true)throw new Error('本例尚未确认');validateAnnotation(annotation,item)}function validatePayload(){if(data.schema_version!==PAYLOAD_SCHEMA||data.export_schema_version!==EXPORT_SCHEMA)throw new Error('payload schema mismatch');if(data.as_of_root_idx!==5020||!same(data.domain,[1,5020]))throw new Error('payload root mismatch');if(!isRecord(data.source)||typeof data.source.report_sha256!=='string'||typeof data.source.root_prefix_sha256!=='string'||typeof data.source.feature_manifest_sha256!=='string'||typeof data.source.coverage_file_sha256!=='string'||typeof data.source.coverage_id_manifest_sha256!=='string')throw new Error('payload source freeze missing');const selection=data.selection,coverage=selection&&selection.previously_reviewed_coverage;if(!isRecord(selection)||!same(selection.candidate_ids,CASE_IDS)||selection.basis!=='mechanical_gate_15_minus_previous_review_coverage_6'||selection.expected_case_count!==CASE_COUNT||selection.queue_candidate_count!==CASE_COUNT||selection.mechanical_gate_candidate_count!==15||selection.manual_influenced_selection!==false||!isRecord(coverage)||coverage.count!==6||!Array.isArray(coverage.candidate_ids)||typeof coverage.file_sha256!=='string'||typeof coverage.id_manifest_sha256!=='string')throw new Error('payload selection mismatch');if(!Array.isArray(data.cases)||data.cases.length!==CASE_COUNT||!same(data.cases.map(c=>c.case_id),CASE_IDS))throw new Error('payload case order mismatch');for(const item of data.cases){if(!Array.isArray(item.current_walks)||!Array.isArray(item.candidate_walks))throw new Error('mechanical walks missing');validateAnnotation(item.default_annotation,item)}if(!Array.isArray(data.case_immutable_manifest)||!same(data.case_immutable_manifest.map(c=>c.case_id),CASE_IDS)||typeof data.case_immutable_manifest_sha256!=='string')throw new Error('payload manifest mismatch')}function reviewed(annotation){try{validateConfirmedCase(annotation,caseById.get(annotation.case_id))}catch(error){return false}return true}function currentCase(){return cases[currentIndex]}function currentState(){return states.get(currentCase().case_id)}function touch(annotation){annotation.confirmed=false;annotation.timestamp=null}function showError(message){$('status').textContent=String(message);$('status').className='hint status-bad'}function clearError(){$('status').textContent='';$('status').className='hint'}function clearC(annotation){annotation.split_after_segment_indices=[];annotation.derived_split_ranges=[]}function setDecision(){const annotation=currentState(),next=$('decision').value;if(next!=='C')clearC(annotation);annotation.decision=next;touch(annotation);save();render()}function recomputeC(annotation){if(annotation.split_after_segment_indices.length===2){try{annotation.derived_split_ranges=derive(currentCase().main_range,annotation.split_after_segment_indices)}catch(error){annotation.derived_split_ranges=[];showError(error.message)}}else{annotation.derived_split_ranges=[]}}function addBoundary(){const annotation=currentState(),value=Number.parseInt($('cBoundaryInput').value.trim(),10);if(!Number.isSafeInteger(value)){showError('请输入整数after-seg切点');return}const main=currentCase().main_range;if(value<main[0]||value>=main[1]){showError('切点必须在window内部');return}const basePoints=annotation.decision==='C'?annotation.split_after_segment_indices:[],nextPoints=Array.from(new Set(basePoints.concat([value]))).sort((a,b)=>a-b);if(nextPoints.length>2){showError('C只允许两个切点');return}if(annotation.decision!=='C'){annotation.decision='C';clearC(annotation)}annotation.split_after_segment_indices=nextPoints;recomputeC(annotation);touch(annotation);save();render()}function removeBoundary(){const annotation=currentState();annotation.split_after_segment_indices.pop();recomputeC(annotation);touch(annotation);save();render()}function clearBoundaries(){const annotation=currentState();clearC(annotation);touch(annotation);save();render()}function makeDocument(){const annotations=cases.map(item=>clone(states.get(item.case_id)));const doc={schema_version:EXPORT_SCHEMA,source:clone(data.source),selection:clone(data.selection),case_immutable_manifest:clone(data.case_immutable_manifest),case_immutable_manifest_sha256:data.case_immutable_manifest_sha256,progress:{total_cases:annotations.length,reviewed_cases:annotations.filter(reviewed).length,unreviewed_cases:annotations.filter(annotation=>!reviewed(annotation)).length,complete:annotations.every(reviewed)},exported_at:new Date().toISOString(),cases:annotations};validateDocument(doc);return doc}function validateDocument(doc){if(!isRecord(doc)||doc.schema_version!==EXPORT_SCHEMA||!same(doc.source,data.source)||!same(doc.selection,data.selection)||!same(doc.case_immutable_manifest,data.case_immutable_manifest)||doc.case_immutable_manifest_sha256!==data.case_immutable_manifest_sha256)throw new Error('导入结果冻结源不匹配');isoTimestamp(doc.exported_at,'exported_at',true);if(!Array.isArray(doc.cases)||!same(doc.cases.map(c=>c.case_id),CASE_IDS))throw new Error('导入结果case顺序不匹配');for(const annotation of doc.cases)validateAnnotation(annotation,caseById.get(annotation.case_id));const reviewedCount=doc.cases.filter(reviewed).length;if(!isRecord(doc.progress)||doc.progress.total_cases!==CASE_COUNT||doc.progress.reviewed_cases!==reviewedCount||doc.progress.unreviewed_cases!==CASE_COUNT-reviewedCount||doc.progress.complete!==(reviewedCount===CASE_COUNT))throw new Error('导入结果progress无效')}function save(){try{const doc=makeDocument();localStorage.setItem(storageKey,JSON.stringify(doc));$('saved').textContent='已保存 '+new Date().toLocaleTimeString();clearError();return true}catch(error){showError('保存失败：'+error.message);return false}}function load(){try{const raw=localStorage.getItem(storageKey);if(raw){const doc=JSON.parse(raw);validateDocument(doc);states=new Map(doc.cases.map(annotation=>[annotation.case_id,clone(annotation)]))}}catch(error){showError('本地草稿已拒绝：'+error.message)}}function render(){const item=currentCase(),annotation=currentState();$('casebar').innerHTML='';const text=document.createElement('span');text.className='case-id';text.textContent='第 '+(currentIndex+1)+'/'+CASE_COUNT+' 例 · '+item.case_id+' · window '+item.main_range[0]+'–'+item.main_range[1]+' · red '+item.red_range[0]+'–'+item.red_range[1];$('casebar').append(text);$('decision').value=annotation.decision;$('cPanel').className='c-panel '+(annotation.decision==='C'?'visible':'');$('cBoundaryList').textContent=annotation.split_after_segment_indices.length?'当前切点：'+annotation.split_after_segment_indices.join('，'):'尚无C切点';$('cRanges').textContent=annotation.derived_split_ranges.length?'派生走势：'+annotation.derived_split_ranges.map(v=>v[0]+'–'+v[1]).join('，'):'尚未形成合法三走势';$('explanation').value=annotation.explanation||'';$('summary').textContent='蓝色 current：'+item.current_partition.lengths.join(' / ')+'段；黄色 candidate：'+item.candidate_partition.lengths.join(' / ')+'段；红色只读范围：'+item.red_range[0]+'–'+item.red_range[1];$('confirmationStatus').textContent=annotation.confirmed?'当前已确认；编辑后会取消确认':'当前未确认';$('confirmationStatus').className='hint '+(annotation.confirmed?'status-ok':'');$('decisionHint').textContent={A:'A：采用黄色新三走势',B:'B：保留蓝色当前三走势',C:'C：两者都不对，填写两个切点',D:'D：不确定'}[annotation.decision];const done=cases.filter(item=>reviewed(states.get(item.case_id))).length;$('progress').textContent='已完成 '+done+'/'+CASE_COUNT;draw()}function draw(){const item=currentCase(),segments=item.segments||[];if(!segments.length)return;const lows=segments.map(s=>s.low),highs=segments.map(s=>s.high),lo=Math.min(...lows),hi=Math.max(...highs),pad=(hi-lo||1)*.08,y0=25,y1=390,scale=v=>y1-(v-(lo-pad))/(hi-lo+2*pad)*(y1-y0),start=item.context_range[0],width=Math.max(900,segments.length*zoomPx+100);$('chart').setAttribute('width',String(width));$('chart').setAttribute('height','420');$('chart').replaceChildren();const ns='http://www.w3.org/2000/svg';const add=(tag,attrs,text)=>{const node=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs||{}))node.setAttribute(k,String(v));if(text!==undefined)node.textContent=String(text);$('chart').append(node);return node};const xPoint=idx=>45+(idx-start)*zoomPx;const red=item.red_range;add('rect',{x:xPoint(red[0]),y:y0,width:(red[1]-red[0]+1)*zoomPx,height:y1-y0,fill:'#f04b5f','fill-opacity':.16});for(const seg of segments){const x1=xPoint(seg.global_idx),x2=xPoint(seg.global_idx+1),xm=(x1+x2)/2,color=seg.global_idx>=item.red_range[0]&&seg.global_idx<=item.red_range[1]?'#f04b5f':'#cbd5e1';add('line',{x1:x1,y1:scale(seg.p1),x2:x2,y2:scale(seg.p2),stroke:color,'stroke-width':2});if($('prices').checked){add('text',{x:x1-4,y:scale(seg.p1)-6,fill:'#dbeafe','font-size':10},Number(seg.p1).toFixed(2));add('text',{x:x2-4,y:scale(seg.p2)-6,fill:'#dbeafe','font-size':10},Number(seg.p2).toFixed(2))}if($('segIds').checked)add('text',{x:xm,y:410,fill:'#a8c4d9','font-size':10,'text-anchor':'middle'},seg.global_idx)}for(const bounds of item.current_partition.ranges.slice(0,2))add('line',{x1:xPoint(bounds[1]+1),y1:y0,x2:xPoint(bounds[1]+1),y2:y1,stroke:'#4da3ff','stroke-width':2,'stroke-dasharray':'7 5'});for(const bounds of item.candidate_partition.ranges.slice(0,2))add('line',{x1:xPoint(bounds[1]+1),y1:y0+12,x2:xPoint(bounds[1]+1),y2:y1,stroke:'#f4c542','stroke-width':3});add('text',{x:8,y:18,fill:'#9db4c7','font-size':12},'blue=current / yellow=candidate / red=rescue')}
function fit(){const usable=Math.max(160,$('viewport').clientWidth-90);zoomPx=Math.max(8,Math.min(90,usable/Math.max(1,currentCase().segments.length)));$('zoom').value=Math.round(zoomPx);$('viewport').scrollLeft=0;draw()}function move(delta){currentIndex=(currentIndex+delta+CASE_COUNT)%CASE_COUNT;render()}function confirmCurrent(){const annotation=currentState();if(annotation.confirmed){annotation.confirmed=false;annotation.timestamp=null;save();render();return}const next=clone(annotation);next.confirmed=true;next.timestamp=new Date().toISOString();try{validateConfirmedCase(next,currentCase())}catch(error){showError('确认失败：'+error.message);return}states.set(currentCase().case_id,next);save();render()}function exportNeutral(){try{const doc=makeDocument();const blob=new Blob([JSON.stringify(doc,null,2)],{type:'application/json;charset=utf-8'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=DOWNLOAD_FILENAME;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}catch(error){showError('导出失败：'+error.message)}}async function importNeutral(file){try{const doc=JSON.parse(await file.text());validateDocument(doc);states=new Map(doc.cases.map(annotation=>[annotation.case_id,clone(annotation)]));localStorage.setItem(storageKey,JSON.stringify(doc));render()}catch(error){showError('导入失败：'+error.message)}}validatePayload();load();$('prevCase').addEventListener('click',()=>move(-1));$('nextCase').addEventListener('click',()=>move(1));$('decision').addEventListener('change',setDecision);$('addCBoundary').addEventListener('click',addBoundary);$('removeCBoundary').addEventListener('click',removeBoundary);$('clearCBoundaries').addEventListener('click',clearBoundaries);$('confirmCase').addEventListener('click',confirmCurrent);$('exportNeutral').addEventListener('click',exportNeutral);$('importNeutral').addEventListener('change',event=>{const file=event.target.files&&event.target.files[0];if(file)importNeutral(file);event.target.value=''});$('explanation').addEventListener('input',()=>{const annotation=currentState();annotation.explanation=$('explanation').value.slice(0,4000);touch(annotation);save()});$('prices').addEventListener('change',draw);$('segIds').addEventListener('change',draw);$('zoom').addEventListener('input',event=>{zoomPx=event.target.valueAsNumber;draw()});$('zoomIn').addEventListener('click',()=>{zoomPx=Math.min(90,zoomPx+3);$('zoom').value=Math.round(zoomPx);draw()});$('zoomOut').addEventListener('click',()=>{zoomPx=Math.max(8,zoomPx-3);$('zoom').value=Math.round(zoomPx);draw()});$('fit').addEventListener('click',fit);$('caseJump').addEventListener('keydown',event=>{if(event.key==='Enter')$('jumpCase').click()});$('jumpCase').addEventListener('click',()=>{const query=$('caseJump').value.trim(),position=cases.findIndex(item=>item.case_id===query);if(position>=0){currentIndex=position;render()}else showError('未找到case')});const viewport=$('viewport');viewport.addEventListener('mousedown',event=>{if(event.target&&event.target.dataset&&event.target.dataset.segIndex!==undefined)return;dragging=true;dragX=event.clientX;scrollStart=viewport.scrollLeft;viewport.classList.add('dragging')});window.addEventListener('mousemove',event=>{if(!dragging)return;viewport.scrollLeft=scrollStart-(event.clientX-dragX)});window.addEventListener('mouseup',()=>{dragging=false;viewport.classList.remove('dragging')});viewport.addEventListener('wheel',event=>{if(event.shiftKey){viewport.scrollLeft+=event.deltaY;event.preventDefault();return}event.preventDefault();const old=zoomPx,mouse=event.clientX-viewport.getBoundingClientRect().left,anchor=(viewport.scrollLeft+mouse)/old;zoomPx=Math.max(8,Math.min(90,zoomPx*(event.deltaY<0?1.14:.88)));$('zoom').value=Math.round(zoomPx);draw();viewport.scrollLeft=anchor*zoomPx-mouse});window.addEventListener('resize',draw);render();
</script></body></html>'''


def render_role_annotation_html(payload: Mapping[str, Any]) -> str:
    _validate_payload(payload)
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    replacements = {
        "__NEUTRAL_TITLE__": str(payload.get("title") or "XAUUSD L0 三走势中性复核（9例）"),
        "__NEUTRAL_HEADING__": str(payload.get("title") or "XAUUSD L0 三走势中性复核（9例）"),
        "__NEUTRAL_PROGRESS_COUNT__": str(len(EXPECTED_CANDIDATE_IDS)),
        "__NEUTRAL_JS_CASE_COUNT__": str(len(EXPECTED_CANDIDATE_IDS)),
        "__NEUTRAL_PAYLOAD__": encoded,
        "__NEUTRAL_SCHEMA__": SCHEMA_VERSION,
        "__NEUTRAL_EXPORT_SCHEMA__": EXPORT_SCHEMA,
        "__NEUTRAL_STORAGE_NAMESPACE__": STORAGE_NAMESPACE,
        "__NEUTRAL_DOWNLOAD_FILENAME__": DOWNLOAD_FILENAME,
        "__NEUTRAL_CASE_IDS__": json.dumps(list(EXPECTED_CANDIDATE_IDS), ensure_ascii=False, separators=(",", ":")),
        "__NEUTRAL_ANNOTATION_KEYS__": json.dumps(list(ANNOTATION_KEYS), ensure_ascii=False, separators=(",", ":")),
    }
    output = NEUTRAL_HTML_TEMPLATE
    for target, replacement in replacements.items():
        output = _replace_once(output, target, replacement)
    if "__NEUTRAL_" in output:
        raise ValueError("neutral HTML contains unresolved placeholders")
    return output


render_html = render_role_annotation_html


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-json", type=Path, default=INPUT_PATH)
    parser.add_argument("--role-gate-report", type=Path, default=ROLE_GATE_REPORT_PATH)
    parser.add_argument("--html-out", type=Path, default=OUTPUT_PATH)
    args = parser.parse_args(argv)
    payload = _build_payload(input_path=args.input_json, role_gate_report_path=args.role_gate_report)
    args.html_out.parent.mkdir(parents=True, exist_ok=True)
    args.html_out.write_text(render_role_annotation_html(payload), encoding="utf-8")
    print(
        f"output={args.html_out} schema={payload['schema_version']} cases={len(payload['cases'])} "
        f"manifest={payload['case_immutable_manifest_sha256']} bytes={args.html_out.stat().st_size}"
    )
    return 0


__all__ = [
    "ANNOTATION_KEYS",
    "AS_OF_ROOT_IDX",
    "CASE_KEYS",
    "CASE_MANIFEST_SHA256",
    "DOMAIN",
    "DOWNLOAD_FILENAME",
    "EXPORT_SCHEMA",
    "EXPECTED_CANDIDATE_IDS",
    "COVERAGE_CASE_IDS",
    "COVERAGE_FILE_SHA256",
    "COVERAGE_ID_MANIFEST_SHA256",
    "COVERAGE_PATH",
    "FROZEN_CANDIDATE_ID_MANIFEST_SHA256",
    "FROZEN_CANDIDATE_SUMMARY_SHA256",
    "FROZEN_FEATURE_MANIFEST_SHA256",
    "FROZEN_REPORT_SHA256",
    "INPUT_PATH",
    "MECHANICAL_GATE_COUNT",
    "MECHANICAL_GATE_FAILURE_COUNT",
    "MECHANICAL_GATE_IDS",
    "MECHANICAL_GATE_ID_MANIFEST_SHA256",
    "OUTPUT_PATH",
    "QUEUE_ID_MANIFEST_SHA256",
    "ROLE_GATE_REPORT_PATH",
    "ROOT_PREFIX_SHA256",
    "SCHEMA_VERSION",
    "SELECTED_CANDIDATE_MANIFEST_SHA256",
    "_build_payload",
    "_validate_payload",
    "make_annotation_document",
    "render_html",
    "render_role_annotation_html",
    "selected_candidate_manifest",
    "mechanical_gate_candidates",
    "coverage_case_ids",
    "selected_mechanical_candidates",
    "_three_walk_neutral_b_and_d_gate",
    "validate_annotation",
    "validate_annotation_document",
    "validate_confirmed_case",
    "validate_payload",
]


if __name__ == "__main__":
    raise SystemExit(main())
