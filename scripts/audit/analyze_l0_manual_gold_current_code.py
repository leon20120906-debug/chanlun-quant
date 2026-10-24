"""Run the current authoritative L0 classifier and compare it with manual gold.

This adapter is deliberately separate from the production classifier.  It
does not import the manual JSON until after the authoritative call has
completed, and it never passes manual labels into production.  The adapter
normalizes the production report into the read-only payload shape consumed by
``analyze_l0_manual_gold_partition`` and refuses to write a report when the
requested domain is not continuous or when the walk count has drifted
substantially from the established 395-walk baseline.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
DELIVERY_SRC = ROOT / "delivery" / "src"
if str(DELIVERY_SRC) not in sys.path:
    sys.path.insert(0, str(DELIVERY_SRC))

from scripts.audit.analyze_l0_manual_gold_partition import (  # noqa: E402
    DEFAULT_DOMAIN,
    DEFAULT_MANUAL,
    DEFAULT_HOLDOUT_START,
    DEFAULT_TRAIN_END,
    _load_json,
    _normalize_repair_events,
    analyze,
)


DEFAULT_EXPECTED_DOMAIN_WALK_COUNT = 395
DEFAULT_SIGNIFICANT_DRIFT_FRACTION = 0.05
RUNNER_SCHEMA_VERSION = "l0_manual_gold_current_code_runner_v1"


class CurrentCodeSanityError(RuntimeError):
    """Raised when the current-code adapter cannot produce comparable data."""


def _load_root_l0(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    payload = _load_json(path)
    raw_rows = payload.get("segments")
    if not isinstance(raw_rows, list) or not raw_rows:
        raise CurrentCodeSanityError(f"L0 input does not contain segments: {path}")

    rows: list[dict[str, Any]] = []
    raw_indices: list[int] = []
    for position, raw in enumerate(raw_rows, start=1):
        if not isinstance(raw, Mapping):
            raise CurrentCodeSanityError(
                f"L0 input row {position} is not an object: {path}"
            )
        if raw.get("idx") is not None:
            try:
                raw_indices.append(int(raw["idx"]))
            except (TypeError, ValueError):
                pass
        row = dict(raw)
        # The authoritative production boundary uses the one-based root
        # identity.  Do this once here so raw MT5 exports without ``idx`` and
        # legacy zero-based fixtures cannot silently become incomparable.
        row["idx"] = int(position)
        rows.append(row)

    expected = list(range(1, len(rows) + 1))
    actual = [int(row["idx"]) for row in rows]
    if actual != expected:
        raise CurrentCodeSanityError("normalized root L0 indices are not continuous")
    return rows, {
        "input_row_count": int(len(rows)),
        "input_raw_idx_min": min(raw_indices) if raw_indices else None,
        "input_raw_idx_max": max(raw_indices) if raw_indices else None,
        "normalized_index_base": 1,
    }


def _level(report: Mapping[str, Any], level_name: str) -> Mapping[str, Any]:
    for entry in report.get("levels") or []:
        if isinstance(entry, Mapping) and str(entry.get("level") or "") == level_name:
            return entry
    raise CurrentCodeSanityError(f"authoritative report has no {level_name} level")


def _analysis_payload_from_authoritative(
    report: Mapping[str, Any],
    *,
    expected_input_count: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    entry = _level(report, "L0")
    payload = entry.get("payload")
    if not isinstance(payload, Mapping):
        raise CurrentCodeSanityError("authoritative L0 entry has no payload object")
    raw_segments = payload.get("segments")
    if not isinstance(raw_segments, list) or len(raw_segments) != expected_input_count:
        raise CurrentCodeSanityError(
            "authoritative L0 payload segment count does not match input: "
            f"expected {expected_input_count}, got "
            f"{len(raw_segments) if isinstance(raw_segments, list) else 'missing'}"
        )

    l0_rows: list[dict[str, Any]] = []
    for position, raw in enumerate(raw_segments, start=1):
        if not isinstance(raw, Mapping):
            raise CurrentCodeSanityError(f"authoritative L0 segment {position} is invalid")
        try:
            idx = int(raw.get("idx", position))
        except (TypeError, ValueError) as exc:
            raise CurrentCodeSanityError(
                f"authoritative L0 segment {position} has invalid idx"
            ) from exc
        if idx != position:
            raise CurrentCodeSanityError(
                "authoritative L0 payload indices are not one-based continuous: "
                f"position {position} has idx {idx}"
            )
        row = dict(raw)
        row["global_idx"] = idx
        row.setdefault("local_idx", idx)
        l0_rows.append(row)

    raw_units = payload.get("final_units") or []
    if not isinstance(raw_units, list):
        raise CurrentCodeSanityError("authoritative L0 payload final_units is not a list")
    units: list[dict[str, Any]] = []
    covered: list[int] = []
    for position, raw in enumerate(raw_units, start=1):
        if not isinstance(raw, Mapping):
            continue
        unit = dict(raw)
        try:
            start = int(unit.get("global_start", unit.get("start_seg_idx")))
            end = int(unit.get("global_end", unit.get("end_seg_idx")))
        except (TypeError, ValueError) as exc:
            raise CurrentCodeSanityError(
                f"authoritative L0 final unit {position} has no valid range"
            ) from exc
        if end < start:
            raise CurrentCodeSanityError(
                f"authoritative L0 final unit {position} has reversed range"
            )
        raw_indices = unit.get("segment_indices")
        if not isinstance(raw_indices, (list, tuple)):
            raise CurrentCodeSanityError(
                f"authoritative L0 final unit {position} has no segment_indices"
            )
        try:
            segment_indices = [int(value) for value in raw_indices]
        except (TypeError, ValueError) as exc:
            raise CurrentCodeSanityError(
                f"authoritative L0 final unit {position} has invalid segment_indices"
            ) from exc
        expected_unit_indices = list(range(start, end + 1))
        if segment_indices != expected_unit_indices:
            raise CurrentCodeSanityError(
                "authoritative L0 final unit indices are not continuous/equal to "
                f"[start,end]: unit={position}, range=({start},{end}), "
                f"indices={segment_indices}"
            )
        if "global_indices" in unit:
            raw_global_indices = unit.get("global_indices")
            if not isinstance(raw_global_indices, (list, tuple)):
                raise CurrentCodeSanityError(
                    f"authoritative L0 final unit {position} has invalid global_indices"
                )
            try:
                global_indices = [int(value) for value in raw_global_indices]
            except (TypeError, ValueError) as exc:
                raise CurrentCodeSanityError(
                    f"authoritative L0 final unit {position} has invalid global_indices"
                ) from exc
            if global_indices != expected_unit_indices:
                raise CurrentCodeSanityError(
                    "authoritative L0 final unit global_indices are not continuous/equal "
                    f"to [start,end]: unit={position}"
                )
        unit["global_start"] = start
        unit["global_end"] = end
        units.append(unit)
        covered.extend(segment_indices)

    expected_indices = list(range(1, expected_input_count + 1))
    if sorted(covered) != expected_indices:
        raise CurrentCodeSanityError(
            "authoritative final_units do not cover root L0 exactly once: "
            f"covered_count={len(covered)}, unique_count={len(set(covered))}, "
            f"expected_count={expected_input_count}"
        )

    normalized_events = _normalize_repair_events(payload)
    final_assembly_repairs = [
        dict(event)
        for event in normalized_events
        if str(event.get("event_container") or "") == "final_assembly_repairs"
    ]
    analysis_payload = {
        "schema_version": report.get("schema_version"),
        "l0": l0_rows,
        "units": units,
        # Preserve authoritative event evidence for the read-only comparison.
        # The manual payload is loaded only after the production call and is
        # never used to create or alter these events.
        "final_assembly_repairs": final_assembly_repairs,
        "repair_events": normalized_events,
    }
    return analysis_payload, {
        "authoritative_l0_input_count": int(len(l0_rows)),
        "authoritative_final_unit_count": int(len(units)),
        "authoritative_final_unit_coverage": "exact_once_continuous",
        "authoritative_level_entry": "report.levels[level='L0'].payload",
        "authoritative_repair_event_count": int(len(normalized_events)),
        "authoritative_final_assembly_repair_count": int(len(final_assembly_repairs)),
        "authoritative_repair_event_containers": sorted(
            {
                str(event["event_container"])
                for event in normalized_events
                if event.get("event_container") is not None
            }
        ),
        "authoritative_repair_event_types": sorted(
            {
                str(event["event_type"])
                for event in normalized_events
                if event.get("event_type") is not None
            }
        ),
    }


def _domain_walk_count(
    units: Sequence[Mapping[str, Any]],
    *,
    domain_start: int,
    domain_end: int,
) -> int:
    return sum(
        str(unit.get("unit_type") or "") == "walk"
        and int(unit.get("global_end", unit.get("end_seg_idx", -1))) >= domain_start
        and int(unit.get("global_end", unit.get("end_seg_idx", -1))) <= domain_end
        for unit in units
    )


def run_current_code(
    *,
    input_path: Path,
    manual_path: Path = DEFAULT_MANUAL,
    domain_start: int = DEFAULT_DOMAIN[0],
    domain_end: int = DEFAULT_DOMAIN[1],
    train_end: int = DEFAULT_TRAIN_END,
    holdout_start: int = DEFAULT_HOLDOUT_START,
    train_start: int | None = None,
    symbol: str = "XAUUSD",
    base_level: str = "1M",
    algorithm_revision: str = "current-code-audit",
    expected_domain_walk_count: int | None = None,
    allow_count_drift: bool = False,
    no_low_confidence_exclusions: bool = False,
) -> dict[str, Any]:
    if domain_start < 1 or domain_end < domain_start:
        raise CurrentCodeSanityError("invalid requested domain")

    root_rows, input_facts = _load_root_l0(input_path)
    if domain_end > len(root_rows):
        raise CurrentCodeSanityError(
            f"requested domain ends at {domain_end}, input has {len(root_rows)} rows"
        )

    # This is the only production call in this runner.  The manual payload is
    # loaded below and is never passed to this function or any production
    # classifier.
    from chan_recursive_engine.pipeline.same_level_recursive import (  # noqa: PLC0415
        classify_same_level_authoritative,
    )

    # The comparison is as-of the requested root endpoint.  Rows after
    # ``domain_end`` belong to a later market state and must not be allowed to
    # repaint the historical 3328–5020 result.
    classified_rows = root_rows[: int(domain_end)]
    if len(classified_rows) != int(domain_end):
        raise CurrentCodeSanityError(
            "classified prefix is shorter than requested as-of root endpoint"
        )
    authoritative = classify_same_level_authoritative(
        classified_rows,
        symbol=str(symbol),
        base_level=str(base_level),
        algorithm_revision=str(algorithm_revision),
        force_full=True,
    )
    production_report = authoritative.get("report")
    if not isinstance(production_report, Mapping):
        raise CurrentCodeSanityError("authoritative entry returned no report")
    analysis_payload, production_facts = _analysis_payload_from_authoritative(
        production_report,
        expected_input_count=len(classified_rows),
    )

    actual_domain_walk_count = _domain_walk_count(
        analysis_payload["units"],
        domain_start=int(domain_start),
        domain_end=int(domain_end),
    )
    # The 395 baseline belongs to the established 3328–5020 comparison
    # domain.  A caller selecting another domain must opt into its own count
    # rather than accidentally inheriting that unrelated baseline.
    baseline_explicitly_disabled = (
        expected_domain_walk_count is not None
        and int(expected_domain_walk_count) < 0
    )
    if (
        not baseline_explicitly_disabled
        and expected_domain_walk_count is None
        and (
        int(domain_start), int(domain_end)
        ) == tuple(int(value) for value in DEFAULT_DOMAIN)
    ):
        expected_domain_walk_count = DEFAULT_EXPECTED_DOMAIN_WALK_COUNT
    expected_count = (
        None
        if baseline_explicitly_disabled or expected_domain_walk_count is None
        else int(expected_domain_walk_count)
    )
    baseline_mode = (
        "disabled_explicitly"
        if baseline_explicitly_disabled
        else "default_395_for_default_domain"
        if expected_domain_walk_count == DEFAULT_EXPECTED_DOMAIN_WALK_COUNT
        and (int(domain_start), int(domain_end)) == tuple(int(value) for value in DEFAULT_DOMAIN)
        else "explicit"
        if expected_count is not None
        else None
    )
    count_delta = None if expected_count is None else actual_domain_walk_count - expected_count
    drift_threshold = (
        None
        if expected_count is None
        else max(1, int(math.ceil(abs(expected_count) * DEFAULT_SIGNIFICANT_DRIFT_FRACTION)))
    )
    significant_drift = bool(
        expected_count is not None
        and drift_threshold is not None
        and abs(int(count_delta or 0)) > drift_threshold
    )
    sanity_checks = {
        "root_input_continuous": True,
        "source_input_row_count": int(len(root_rows)),
        "classified_input_row_count": int(len(classified_rows)),
        "as_of_root_idx": int(domain_end),
        "authoritative_l0_payload_count_matches_input": True,
        "authoritative_final_units_exact_coverage": True,
        "domain": [int(domain_start), int(domain_end)],
        "domain_walk_count": int(actual_domain_walk_count),
        "baseline_domain_walk_count": expected_count,
        "baseline_count_delta": count_delta,
        "significant_drift_threshold": drift_threshold,
        "significant_count_drift": significant_drift,
        "count_check_status": "not_requested" if expected_count is None else (
            "failed" if significant_drift else "passed"
        ),
        "baseline_mode": baseline_mode,
    }
    if significant_drift and not allow_count_drift:
        raise CurrentCodeSanityError(
            "authoritative domain walk count differs materially from baseline: "
            f"actual={actual_domain_walk_count}, expected={expected_count}, "
            f"threshold={drift_threshold}; pass --allow-count-drift only to inspect"
        )

    # Loading the manual file is intentionally downstream of the production
    # call.  It is an analysis target, never an input to production behavior.
    manual_payload = _load_json(manual_path)
    comparison = analyze(
        manual_payload,
        analysis_payload,
        manual_path=manual_path,
        # The analyzer needs a path only for source metadata; this is not an
        # HTML snapshot and is explicitly labeled as such below.
        html_path=input_path,
        domain_start=int(domain_start),
        domain_end=int(domain_end),
        train_end=int(train_end),
        holdout_start=int(holdout_start),
        train_start=train_start,
        low_confidence_ranges=() if no_low_confidence_exclusions else None,
    )
    comparison["runner"] = {
        "schema_version": RUNNER_SCHEMA_VERSION,
        "entry_point": "chan_recursive_engine.pipeline.same_level_recursive.classify_same_level_authoritative",
        "mode": "force_full_recompute",
        "symbol": str(symbol),
        "base_level": str(base_level),
        "algorithm_revision": str(algorithm_revision),
        "input_path": str(input_path),
        "source_input_row_count": int(len(root_rows)),
        "classified_input_row_count": int(len(classified_rows)),
        "as_of_root_idx": int(domain_end),
        "manual_path_loaded_after_production_call": True,
        "manual_json_passed_to_production": False,
        "low_confidence_mode": (
            "disabled_explicitly"
            if no_low_confidence_exclusions
            else "analyzer_default_for_default_manual_else_none"
        ),
        "input_facts": input_facts,
        "production_facts": {
            **production_facts,
            "unit_type_counts": dict(
                sorted(
                    Counter(
                        str(unit.get("unit_type") or "")
                        for unit in analysis_payload["units"]
                    ).items()
                )
            ),
            "unit_ranges": [
                {
                    "unit_type": str(unit.get("unit_type") or ""),
                    "start": int(unit["global_start"]),
                    "end": int(unit["global_end"]),
                }
                for unit in analysis_payload["units"]
            ],
        },
        "sanity_checks": sanity_checks,
        "temporal_safety": {
            "future_data_leakage": "not_proven_by_this_full_history_diagnostic",
            "repainting": "full_recompute_snapshot_only; prefix_stability_not_run",
            "temporal_alignment": "root_rows_normalized_one_based_and_ordered",
            "state_contamination": "force_full=True; no previous_state supplied",
            "incremental_full_consistency": "not_run_by_default",
        },
    }
    return comparison


def _print_summary(report: Mapping[str, Any]) -> None:
    print("current-code authoritative L0 manual comparison")
    print("entry=" + str(report["runner"]["entry_point"]))
    print("mode=" + str(report["runner"]["mode"]))
    print("sanity=" + json.dumps(report["runner"]["sanity_checks"], ensure_ascii=False, sort_keys=True))
    for name, comparison in (report.get("comparisons") or {}).items():
        print(
            f"{name}: gold={comparison['manual_hard_compatible_count']} "
            f"algo={comparison['algorithm_walk_count']} "
            f"full_range={comparison['full_range_exact_count']} "
            f"error_families={json.dumps(comparison.get('error_family_counts') or {}, ensure_ascii=False, sort_keys=True)}"
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-json", type=Path, required=True)
    parser.add_argument("--manual", type=Path, default=DEFAULT_MANUAL)
    parser.add_argument("--json-out", type=Path)
    parser.add_argument("--domain-start", type=int, default=DEFAULT_DOMAIN[0])
    parser.add_argument("--domain-end", type=int, default=DEFAULT_DOMAIN[1])
    parser.add_argument("--train-end", type=int, default=DEFAULT_TRAIN_END)
    parser.add_argument("--train-start", type=int)
    parser.add_argument("--holdout-start", type=int, default=DEFAULT_HOLDOUT_START)
    parser.add_argument("--symbol", default="XAUUSD")
    parser.add_argument("--base-level", default="1M")
    parser.add_argument("--algorithm-revision", default="current-code-audit")
    parser.add_argument(
        "--expected-domain-walk-count",
        type=int,
        default=None,
        help="optional baseline; the default 3328-5020 domain uses 395 when omitted; use -1 to disable",
    )
    parser.add_argument(
        "--allow-count-drift",
        action="store_true",
        help="write a diagnostic report even when the baseline count drifts materially",
    )
    parser.add_argument(
        "--no-low-confidence-exclusions",
        action="store_true",
        help="explicitly disable the analyzer's default low-confidence mask",
    )
    args = parser.parse_args(argv)
    raw_expected = args.expected_domain_walk_count
    expected = None if raw_expected is None else int(raw_expected)
    try:
        report = run_current_code(
            input_path=args.input_json,
            manual_path=args.manual,
            domain_start=int(args.domain_start),
            domain_end=int(args.domain_end),
            train_end=int(args.train_end),
            holdout_start=int(args.holdout_start),
            train_start=args.train_start,
            symbol=args.symbol,
            base_level=args.base_level,
            algorithm_revision=args.algorithm_revision,
            expected_domain_walk_count=expected,
            allow_count_drift=bool(args.allow_count_drift),
            no_low_confidence_exclusions=bool(args.no_low_confidence_exclusions),
        )
    except CurrentCodeSanityError as exc:
        print(f"current-code runner refused report: {exc}", file=sys.stderr)
        return 2
    _print_summary(report)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"json_out={args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
