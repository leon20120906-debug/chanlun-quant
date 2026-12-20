from __future__ import annotations

if __name__ == "__main__":
    raise SystemExit("历史买卖点和旧版分析入口已停用。当前分析请使用 V70。")

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Validate a BSP manual-review export and calculate agreement metrics."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Mapping


SCHEMA_VERSION = "chan_bsp_manual_review_v1"
BSP_CODES = {"1B", "2B", "3B", "1S", "2S", "3S"}
STRUCTURE_DECISIONS = {"match", "wrong_type", "false_positive"}
CONFIRMATION_DECISIONS = {
    "match",
    "wrong_location",
    "should_confirm",
    "should_not_confirm",
    "not_applicable",
}
SOURCE_BINDING_FIELDS = {
    "symbol",
    "base_level",
    "as_of_root_l0_idx",
    "rules_revision",
    "snapshot_revision",
    "manifest_revision",
    "generation_revision",
}


def _ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 6) if denominator else None


def analyze_review(payload: Mapping[str, Any], *, allow_incomplete: bool = False) -> dict[str, Any]:
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"unsupported schema_version: {payload.get('schema_version')!r}")
    events = [dict(row) for row in (payload.get("machine_events") or []) if isinstance(row, Mapping)]
    missed = [dict(row) for row in (payload.get("missed_events") or []) if isinstance(row, Mapping)]
    source = dict(payload.get("source") or {})
    errors = [f"source:{field}_missing" for field in SOURCE_BINDING_FIELDS if source.get(field) in (None, "")]
    signatures = [(str(row.get("event_id") or ""), str(row.get("event_revision") or "")) for row in events]
    if any(not event_id or not revision for event_id, revision in signatures):
        errors.append("events:event_id_or_revision_missing")
    if len(signatures) != len(set(signatures)):
        errors.append("events:duplicate_id_revision")

    valid_structure: list[dict[str, Any]] = []
    valid_confirmation: list[dict[str, Any]] = []
    for row in events:
        event_id = str(row.get("event_id") or "UNKNOWN")
        machine_code = str(row.get("machine_bsp_code") or "")
        manual_code = str(row.get("manual_bsp_code") or "")
        structure = str(row.get("structure_verdict") or "unreviewed")
        structure_valid = structure in STRUCTURE_DECISIONS
        if not structure_valid:
            errors.append(f"{event_id}:structure_not_decided")
        elif structure == "match" and manual_code != machine_code:
            structure_valid = False
            errors.append(f"{event_id}:match_code_mismatch")
        elif structure == "wrong_type" and (manual_code not in BSP_CODES or manual_code == machine_code):
            structure_valid = False
            errors.append(f"{event_id}:wrong_type_code_invalid")
        elif structure == "false_positive" and manual_code != "NOT_BSP":
            structure_valid = False
            errors.append(f"{event_id}:false_positive_code_invalid")
        if structure in {"match", "wrong_type"} and (
            not row.get("manual_structure_time") or row.get("manual_structure_price") is None
        ):
            structure_valid = False
            errors.append(f"{event_id}:manual_structure_location_missing")
        if structure_valid:
            valid_structure.append(row)

        confirmation = str(row.get("confirmation_verdict") or "unreviewed")
        confirmation_valid = confirmation in CONFIRMATION_DECISIONS
        if not confirmation_valid:
            errors.append(f"{event_id}:confirmation_not_decided")
        confirmation_location = (
            row.get("manual_confirmation_time"),
            row.get("manual_confirmation_root"),
            row.get("manual_confirmation_price"),
        )
        machine_location = (
            row.get("machine_confirmation_time"),
            row.get("machine_confirmation_root"),
            row.get("machine_confirmation_price"),
        )
        location_complete = (
            bool(confirmation_location[0])
            and confirmation_location[1] is not None
            and confirmation_location[2] is not None
        )
        if confirmation in {"wrong_location", "should_confirm"} and not location_complete:
            confirmation_valid = False
            errors.append(f"{event_id}:manual_confirmation_location_missing")
        if row.get("machine_confirmed") and confirmation == "should_confirm":
            confirmation_valid = False
            errors.append(f"{event_id}:confirmed_cannot_should_confirm")
        if not row.get("machine_confirmed") and confirmation in {"wrong_location", "should_not_confirm"}:
            confirmation_valid = False
            errors.append(f"{event_id}:pending_confirmation_verdict_invalid")
        if confirmation == "match" and row.get("machine_confirmed") and confirmation_location != machine_location:
            confirmation_valid = False
            errors.append(f"{event_id}:confirmation_match_location_mismatch")
        if (
            confirmation == "wrong_location"
            and row.get("machine_confirmed")
            and location_complete
            and confirmation_location == machine_location
        ):
            confirmation_valid = False
            errors.append(f"{event_id}:wrong_location_equals_machine")
        if confirmation == "match" and not row.get("machine_confirmed") and any(
            value not in (None, "") for value in confirmation_location
        ):
            confirmation_valid = False
            errors.append(f"{event_id}:pending_match_has_confirmation_location")
        if confirmation_valid:
            valid_confirmation.append(row)

    valid_missed = [
        row for row in missed if row.get("manual_bsp_code") in BSP_CODES and row.get("manual_event_time")
    ]
    invalid_missed = [row for row in missed if row not in valid_missed]
    errors.extend(f"missed_{index}:code_or_time_missing" for index, _ in enumerate(invalid_missed))
    complete = bool(events) and len(valid_structure) == len(events) and len(valid_confirmation) == len(events) and not errors
    declared_status = payload.get("comparison_status")
    if declared_status and declared_status != ("COMPLETE" if complete else "INCOMPLETE"):
        errors.append("comparison_status:declared_status_mismatch")
        complete = False
    if not complete and not allow_incomplete:
        raise ValueError("manual review is incomplete; finish all rows or pass --allow-incomplete")

    raw_structure_counts = Counter(str(row.get("structure_verdict") or "unreviewed") for row in events)
    raw_confirmation_counts = Counter(str(row.get("confirmation_verdict") or "unreviewed") for row in events)
    structure_counts = Counter(str(row.get("structure_verdict")) for row in valid_structure)
    confirmation_counts = Counter(str(row.get("confirmation_verdict")) for row in valid_confirmation)
    match = structure_counts["match"]
    wrong_type = structure_counts["wrong_type"]
    false_positive = structure_counts["false_positive"]
    false_negative = len(valid_missed)
    position_tp = match + wrong_type
    confirmation_decided = sum(
        confirmation_counts[value]
        for value in ("match", "wrong_location", "should_confirm", "should_not_confirm")
    )

    by_machine_code: dict[str, Counter[str]] = defaultdict(Counter)
    for row in events:
        by_machine_code[str(row.get("machine_bsp_code") or "UNKNOWN")][
            str(row.get("structure_verdict") or "unreviewed")
        ] += 1

    return {
        "schema_version": "chan_bsp_manual_comparison_report_v1",
        "status": "COMPLETE" if complete else "INCOMPLETE",
        "source": source,
        "reviewer": payload.get("reviewer") or "",
        "counts": {
            "machine_events": len(events),
            "manual_missed_events": false_negative,
            "invalid_manual_missed_events": len(invalid_missed),
            "structure_verdicts": dict(sorted(raw_structure_counts.items())),
            "confirmation_verdicts": dict(sorted(raw_confirmation_counts.items())),
            "validation_errors": errors,
        },
        "position_agreement": {
            "tp": position_tp,
            "fp": false_positive,
            "fn": false_negative,
            "precision": _ratio(position_tp, position_tp + false_positive),
            "recall": _ratio(position_tp, position_tp + false_negative),
        },
        "exact_type_agreement": {
            "tp": match,
            "wrong_type": wrong_type,
            "fp": false_positive,
            "fn": false_negative,
            "precision": _ratio(match, match + wrong_type + false_positive),
            "recall": _ratio(match, match + wrong_type + false_negative),
        },
        "confirmation_agreement": {
            "agreed": confirmation_counts["match"],
            "decided": confirmation_decided,
            "agreement_rate": _ratio(confirmation_counts["match"], confirmation_decided),
            "not_applicable": raw_confirmation_counts["not_applicable"],
            "uncertain": raw_confirmation_counts["uncertain"],
        },
        "by_machine_bsp_code": {
            code: dict(sorted(counts.items())) for code, counts in sorted(by_machine_code.items())
        },
        "warnings": [
            warning
            for warning in (
                "review is incomplete; metrics exclude unreviewed/uncertain rows" if not complete else "",
                "position agreement treats wrong BSP type as a correct position but exact-type agreement does not"
                if wrong_type
                else "",
            )
            if warning
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("review", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--allow-incomplete", action="store_true")
    args = parser.parse_args()
    payload = json.loads(args.review.read_text(encoding="utf-8-sig"))
    report = analyze_review(payload, allow_incomplete=args.allow_incomplete)
    output = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output, encoding="utf-8")
    print(output)
    return 0
