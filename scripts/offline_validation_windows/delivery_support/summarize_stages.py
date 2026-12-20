"""Summarize the existing passive runner observations without doubling nested times."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from pathlib import Path
import json


def read_events(path):
    # A live writer may have a partial final line.
    return [json.loads(line) for line in path.read_bytes().splitlines() if line.endswith(b"}")]


def read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def group_stats():
    return {"calls": 0, "inclusive_seconds": 0.0, "same_range_after_first_calls": 0,
            "same_range_after_first_inclusive_seconds": 0.0}


def analyze(attempt):
    run = attempt / "run"
    events = read_events(run / "events.jsonl")
    graphs = defaultdict(lambda: {"calls": 0, "inclusive_seconds": 0.0})
    comparisons = defaultdict(list)
    started = defaultdict(list)
    long_details = defaultdict(group_stats)
    duplicate_conditions = 0
    rescue = None
    rescue_seen = {}
    coarse_stages = []
    for event in events:
        kind = event["kind"]
        if kind == "rescue_start":
            rescue = event["source_count"]
            rescue_seen = {}
        elif kind == "rescue_end":
            rescue = None
            rescue_seen = {}
        elif kind == "long_detail_end":
            scope = str(rescue) if rescue is not None else "unattributed"
            key = tuple(event["source_range"])
            stats = long_details[scope]
            stats["calls"] += 1
            stats["inclusive_seconds"] += event["seconds"]
            if key in rescue_seen and event["reasons"] == rescue_seen[key]:
                stats["same_range_after_first_calls"] += 1
                stats["same_range_after_first_inclusive_seconds"] += event["seconds"]
                duplicate_conditions += 1
            rescue_seen[key] = event["reasons"]
        elif kind == "completion_graph_end":
            stats = graphs[str(event["source_count"])]
            stats["calls"] += 1
            stats["inclusive_seconds"] += event["seconds"]
        elif kind == "staged":
            name = event["event"]
            level = event.get("level")
            if name in ("level_full_start", "level_full_end", "level_finalized", "candidate_start", "candidate_end"):
                coarse_stages.append({key: event[key] for key in ("run_seconds", "event", "level", "attempt_id") if key in event})
            if name == "targeted_upper_comparison_start":
                started[level].append(event["run_seconds"])
            elif name == "targeted_upper_comparison_end" and started[level]:
                comparisons[level].append(event["run_seconds"] - started[level].pop())
    summary = read(run / "summary.json")
    post_exit = read(attempt / "parent_exit.json")
    observer = read(run / "performance_observers.json")
    return {
        "schema_version": "v66_windows_existing_stage_aggregates_v1",
        "attempt": str(attempt.resolve()), "event_count": len(events),
        "observation_boundary_seconds": events[-1]["run_seconds"],
        "complete_result_available": summary is not None and post_exit is not None,
        "scope": "Inherited passive observer intervals. Graph, long-detail, staged and audit intervals can overlap.",
        "completion_graphs_by_source_count": dict(graphs),
        "targeted_upper_comparison_spans": {key: {"calls": len(v), "inclusive_seconds": sum(v)}
                                            for key, v in comparisons.items()},
        "long_details_within_same_rescue_by_source_count": dict(long_details),
        "long_details_repeats_with_matching_reasons": duplicate_conditions,
        "stages": coarse_stages,
        "audit_cache_work": observer["last_audit_cache_work"] if observer else None,
        "passive_helper_observations": observer["helper_totals"] if observer else None,
        "build_seconds": summary.get("build_seconds") if summary else None,
        "contract_seconds": summary.get("contract_seconds") if summary else None,
        "outcome_write_seconds": summary.get("outcome_write_seconds") if summary else None,
        "runner_total_seconds": summary.get("total_seconds") if summary else None,
        "subprocess_launch_to_exit_seconds": post_exit["wall_seconds"] if post_exit else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attempt", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = analyze(args.attempt)
    temp = args.out.with_suffix(args.out.suffix + ".next")
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(args.out)
    print(args.out)
