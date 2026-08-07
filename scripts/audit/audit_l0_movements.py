from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))


import argparse
import csv
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
from _paths import VER5_SRC, REPO_ROOT, add_project_paths  # noqa: E402
add_project_paths()
if str(VER5_SRC) not in sys.path:
    sys.path.insert(0, str(VER5_SRC))

from chan_recursive_engine.pipeline.l0_movement_classifier import classify_l0_movements


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _payload_segments(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    segments = payload.get("segments")
    if isinstance(segments, list):
        return [dict(item) for item in segments if isinstance(item, Mapping)]
    data = payload.get("data")
    if isinstance(data, Mapping) and isinstance(data.get("segments"), list):
        return [dict(item) for item in data.get("segments") if isinstance(item, Mapping)]
    return []


def _infer_symbol_level(path: Path) -> tuple[str, str]:
    stem = path.name
    for suffix in ("_L0_full.json", "_L0.json"):
        if stem.endswith(suffix):
            stub = stem[: -len(suffix)]
            break
    else:
        stub = path.stem
    marker = "_KL_TYPE_"
    if marker in stub:
        symbol, level_tail = stub.split(marker, 1)
        return symbol, "KL_TYPE_" + level_tail
    return path.parent.name, ""


def _find_l0_files(input_root: Path) -> list[Path]:
    candidates = sorted(input_root.rglob("*_L0_full.json"))
    if not candidates:
        candidates = sorted(input_root.rglob("*_L0.json"))
    return [path for path in candidates if "_klines_l0" not in path.name.lower()]


def _walk_distribution(walks: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    return dict(Counter(str(walk.get("trend_type") or "unknown") for walk in walks))


def _role_distribution(walks: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    return dict(Counter(str(walk.get("role") or "ordinary") for walk in walks))


def _audit_payload(payload: Mapping[str, Any]) -> list[str]:
    issues: list[str] = []
    segments = list(payload.get("segments") or [])
    centers = list(payload.get("centers") or [])
    movements = list(payload.get("movements") or [])
    walks = list(payload.get("walks") or [])
    candidates = list(payload.get("candidate_l1_segments") or [])
    refined_candidates = list(payload.get("candidate_l1_refined_segments") or [])
    if int(payload.get("segment_count") or 0) != len(segments):
        issues.append("segment_count_mismatch")
    if int(payload.get("center_count") or 0) != len(centers):
        issues.append("center_count_mismatch")
    if int(payload.get("movement_count") or 0) != len(movements):
        issues.append("movement_count_mismatch")
    if int(payload.get("walk_count") or 0) != len(walks):
        issues.append("walk_count_mismatch")
    if int(payload.get("candidate_l1_count") or 0) != len(candidates):
        issues.append("candidate_l1_count_mismatch")
    if int(payload.get("candidate_l1_refined_count") or 0) != len(refined_candidates):
        issues.append("candidate_l1_refined_count_mismatch")
    if len(candidates) != len(walks):
        issues.append("candidate_l1_walk_count_mismatch")
    if len(refined_candidates) != len(movements):
        issues.append("candidate_l1_refined_movement_count_mismatch")
    walk_ids = [int(walk.get("walk_id", -1)) for walk in walks if isinstance(walk, Mapping)]
    if walk_ids != list(range(len(walk_ids))):
        issues.append("walk_ids_not_contiguous")
    for walk in walks:
        trend_type = str(walk.get("trend_type") or "")
        center_count = int(walk.get("center_count") or 0)
        relation_count = len(walk.get("center_relations") or [])
        if trend_type in {"uptrend", "downtrend"} and center_count < 2:
            issues.append(f"trend_walk_without_two_centers:{walk.get('walk_id')}")
        if trend_type in {"uptrend", "downtrend"} and relation_count != center_count - 1:
            issues.append(f"trend_relation_count_mismatch:{walk.get('walk_id')}")
        if trend_type == "sideways" and center_count <= 0:
            issues.append(f"sideways_without_center:{walk.get('walk_id')}")
    candidate_walk_ids = sorted(int(item.get("source_walk_id", -1)) for item in candidates)
    if candidate_walk_ids != list(range(len(walks))):
        issues.append("candidate_l1_source_walk_ids_not_contiguous")
    refined_movement_ids = sorted(int(item.get("source_movement_id", -1)) for item in refined_candidates)
    if refined_movement_ids != list(range(len(movements))):
        issues.append("candidate_l1_refined_source_movement_ids_not_contiguous")
    return issues


def _quality_warnings_for(*, movements: Sequence[Mapping[str, Any]], walks: Sequence[Mapping[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    mixed_movement_count = sum(1 for item in movements if str(item.get("aggregate_trend_type") or "") == "mixed")
    movement_count = len(movements)
    walk_count = len(walks)
    trend_walk_count = sum(1 for item in walks if str(item.get("trend_type") or "") in {"uptrend", "downtrend"})
    sideways_walk_count = sum(1 for item in walks if str(item.get("trend_type") or "") == "sideways")
    quality_warnings: list[str] = []
    if movement_count and mixed_movement_count / movement_count >= 0.8:
        quality_warnings.append("high_mixed_movement_ratio")
    if walk_count >= 20 and sideways_walk_count / walk_count < 0.02:
        quality_warnings.append("low_sideways_walk_ratio")
    if trend_walk_count >= 20 and trend_walk_count / max(1, walk_count) > 0.95:
        quality_warnings.append("trend_walk_dominates")
    return {
        "walk_count": walk_count,
        "walk_distribution": _walk_distribution(walks),
        "role_distribution": _role_distribution(walks),
        "mixed_movement_count": mixed_movement_count,
        "mixed_movement_ratio": round(mixed_movement_count / movement_count, 6) if movement_count else 0.0,
        "sideways_walk_ratio": round(sideways_walk_count / walk_count, 6) if walk_count else 0.0,
        "trend_walk_ratio": round(trend_walk_count / walk_count, 6) if walk_count else 0.0,
        "quality_warning_count": len(quality_warnings),
        "quality_warnings": quality_warnings,
    }, quality_warnings


def _summarize_file(
    path: Path,
    *,
    write_sidecar: bool,
    trend_min_center_count: int,
    compare_trend_min_center_count: int,
) -> dict[str, Any]:
    payload = _load_json(path)
    segments = _payload_segments(payload)
    symbol, base_level = _infer_symbol_level(path)
    classified = classify_l0_movements(
        segments,
        symbol=symbol,
        base_level=base_level,
        upgrade_segment_count=9,
        trend_min_center_count=trend_min_center_count,
    )
    compared = classify_l0_movements(
        segments,
        symbol=symbol,
        base_level=base_level,
        upgrade_segment_count=9,
        trend_min_center_count=compare_trend_min_center_count,
    )
    classified["audit_source_file"] = str(path)
    if write_sidecar:
        out_path = path.with_name(path.name.replace("_L0_full.json", "_L0_movements.json").replace("_L0.json", "_L0_movements.json"))
        out_path.write_text(json.dumps(classified, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        out_path = path.with_name(path.name.replace("_L0_full.json", "_L0_movements.json").replace("_L0.json", "_L0_movements.json"))
    walks = list(classified.get("walks") or [])
    movements = list(classified.get("movements") or [])
    issues = _audit_payload(classified)
    compared_walks = list(compared.get("walks") or [])
    compared_movements = list(compared.get("movements") or [])
    compared_issues = _audit_payload(compared)
    quality, quality_warnings = _quality_warnings_for(movements=movements, walks=walks)
    compared_quality, compared_quality_warnings = _quality_warnings_for(
        movements=compared_movements,
        walks=compared_walks,
    )
    movement_count = int(classified.get("movement_count") or 0)
    return {
        "source_file": str(path),
        "sidecar_file": str(out_path),
        "symbol": symbol,
        "base_level": base_level,
        "segment_count": int(classified.get("segment_count") or 0),
        "center_count": int(classified.get("center_count") or 0),
        "movement_count": movement_count,
        "trend_min_center_count": int(trend_min_center_count),
        "compare_trend_min_center_count": int(compare_trend_min_center_count),
        "walk_count": int(quality["walk_count"]),
        "candidate_l1_count": int(classified.get("candidate_l1_count") or 0),
        "candidate_l1_refined_count": int(classified.get("candidate_l1_refined_count") or 0),
        "event_count": len(classified.get("events") or []),
        **quality,
        "compare_walk_count": int(compared_quality["walk_count"]),
        "compare_candidate_l1_count": int(compared.get("candidate_l1_count") or 0),
        "compare_candidate_l1_refined_count": int(compared.get("candidate_l1_refined_count") or 0),
        "compare_walk_distribution": compared_quality["walk_distribution"],
        "compare_role_distribution": compared_quality["role_distribution"],
        "compare_mixed_movement_count": compared_quality["mixed_movement_count"],
        "compare_mixed_movement_ratio": compared_quality["mixed_movement_ratio"],
        "compare_sideways_walk_ratio": compared_quality["sideways_walk_ratio"],
        "compare_trend_walk_ratio": compared_quality["trend_walk_ratio"],
        "compare_quality_warning_count": compared_quality["quality_warning_count"],
        "compare_quality_warnings": compared_quality_warnings,
        "issue_count": len(issues),
        "issues": issues,
        "compare_issue_count": len(compared_issues),
        "compare_issues": compared_issues,
        "sample_walks": [
            {
                "walk_id": walk.get("walk_id"),
                "trend_type": walk.get("trend_type"),
                "role": walk.get("role", "ordinary"),
                "center_ids": walk.get("center_ids"),
                "start_seg_idx": walk.get("start_seg_idx"),
                "end_seg_idx": walk.get("end_seg_idx"),
            }
            for walk in walks[:5]
        ],
    }


def _write_csv(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    fields = [
        "symbol", "base_level", "segment_count", "center_count", "movement_count",
        "trend_min_center_count", "walk_count", "candidate_l1_count", "candidate_l1_refined_count",
        "event_count", "mixed_movement_count", "mixed_movement_ratio", "sideways_walk_ratio",
        "trend_walk_ratio", "quality_warning_count", "quality_warnings", "issue_count",
        "walk_distribution", "role_distribution",
        "compare_trend_min_center_count", "compare_walk_count", "compare_candidate_l1_count", "compare_candidate_l1_refined_count", "compare_mixed_movement_ratio",
        "compare_sideways_walk_ratio", "compare_trend_walk_ratio", "compare_quality_warning_count",
        "compare_quality_warnings", "compare_walk_distribution", "source_file",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(row.get(key), ensure_ascii=False) if isinstance(row.get(key), (dict, list)) else row.get(key) for key in fields})


def _write_markdown(path: Path, report: Mapping[str, Any]) -> None:
    lines = [
        "# L0 movement audit",
        "",
        f"Generated at: `{report['generated_at']}`",
        f"Input root: `{report['input_root']}`",
        f"Files audited: **{report['file_count']}**",
        f"Files with issues: **{report['files_with_issues']}**",
        f"Files with quality warnings: **{report['files_with_quality_warnings']}**",
        f"Compare files with quality warnings: **{report['compare_files_with_quality_warnings']}**",
        f"Trend min center count: `{report['trend_min_center_count']}`; compare: `{report['compare_trend_min_center_count']}`",
        "",
        "## Aggregate walk distribution",
        "",
    ]
    for key, value in sorted(dict(report["aggregate_walk_distribution"]).items()):
        lines.append(f"- `{key}`: {value}")
    lines.extend(["", "## Compare aggregate walk distribution", ""])
    for key, value in sorted(dict(report["compare_aggregate_walk_distribution"]).items()):
        lines.append(f"- `{key}`: {value}")
    lines.extend(["", "## Files", ""])
    for item in report["files"]:
        lines.append(f"### {item['symbol']} {item['base_level']}")
        lines.append("")
        lines.append(f"- segments/centers/movements/walks: `{item['segment_count']}/{item['center_count']}/{item['movement_count']}/{item['walk_count']}`")
        lines.append(f"- candidate L1 segments: `{item['candidate_l1_count']}`")
        lines.append(f"- refined candidate L1 segments: `{item['candidate_l1_refined_count']}`")
        lines.append(f"- walks: `{json.dumps(item['walk_distribution'], ensure_ascii=False)}`")
        lines.append(f"- roles: `{json.dumps(item['role_distribution'], ensure_ascii=False)}`")
        lines.append(f"- mixed movements: `{item['mixed_movement_count']}` ratio=`{item['mixed_movement_ratio']}`")
        lines.append(f"- quality warnings: `{json.dumps(item['quality_warnings'], ensure_ascii=False)}`")
        lines.append(f"- compare walks: `{json.dumps(item['compare_walk_distribution'], ensure_ascii=False)}`")
        lines.append(f"- compare candidate L1 segments: `{item['compare_candidate_l1_count']}`")
        lines.append(f"- compare refined candidate L1 segments: `{item['compare_candidate_l1_refined_count']}`")
        lines.append(f"- compare ratios: mixed=`{item['compare_mixed_movement_ratio']}` sideways=`{item['compare_sideways_walk_ratio']}` trend=`{item['compare_trend_walk_ratio']}`")
        lines.append(f"- compare quality warnings: `{json.dumps(item['compare_quality_warnings'], ensure_ascii=False)}`")
        lines.append(f"- issues: `{json.dumps(item['issues'], ensure_ascii=False)}`")
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit L0 movement sidecar classification on real L0 JSON files.")
    parser.add_argument("--input-root", default=str(REPO_ROOT / "rust_core" / "artifacts" / "mt5_sync"))
    parser.add_argument("--output-dir", default=str(REPO_ROOT / "artifacts" / "l0_movement_audit"))
    parser.add_argument("--max-files", type=int, default=0, help="0 means all files")
    parser.add_argument("--trend-min-center-count", type=int, default=3)
    parser.add_argument("--compare-trend-min-center-count", type=int, default=2)
    parser.add_argument("--write-sidecars", action="store_true", help="overwrite sibling *_L0_movements.json files")
    args = parser.parse_args(argv)

    input_root = Path(args.input_root)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    files = _find_l0_files(input_root)
    if int(args.max_files or 0) > 0:
        files = files[: int(args.max_files)]
    summaries = [
        _summarize_file(
            path,
            write_sidecar=bool(args.write_sidecars),
            trend_min_center_count=int(args.trend_min_center_count),
            compare_trend_min_center_count=int(args.compare_trend_min_center_count),
        )
        for path in files
    ]
    aggregate_walk_distribution = Counter()
    aggregate_role_distribution = Counter()
    compare_aggregate_walk_distribution = Counter()
    compare_aggregate_role_distribution = Counter()
    for item in summaries:
        aggregate_walk_distribution.update(item["walk_distribution"])
        aggregate_role_distribution.update(item["role_distribution"])
        compare_aggregate_walk_distribution.update(item["compare_walk_distribution"])
        compare_aggregate_role_distribution.update(item["compare_role_distribution"])
    report = {
        "schema_version": "l0_movement_audit_v1",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "input_root": str(input_root),
        "write_sidecars": bool(args.write_sidecars),
        "trend_min_center_count": int(args.trend_min_center_count),
        "compare_trend_min_center_count": int(args.compare_trend_min_center_count),
        "file_count": len(summaries),
        "files_with_issues": sum(1 for item in summaries if item["issue_count"]),
        "files_with_quality_warnings": sum(1 for item in summaries if item["quality_warning_count"]),
        "compare_files_with_issues": sum(1 for item in summaries if item["compare_issue_count"]),
        "compare_files_with_quality_warnings": sum(1 for item in summaries if item["compare_quality_warning_count"]),
        "aggregate_walk_distribution": dict(aggregate_walk_distribution),
        "aggregate_role_distribution": dict(aggregate_role_distribution),
        "compare_aggregate_walk_distribution": dict(compare_aggregate_walk_distribution),
        "compare_aggregate_role_distribution": dict(compare_aggregate_role_distribution),
        "files": summaries,
    }
    json_path = output_dir / "l0_movement_audit_report.json"
    csv_path = output_dir / "l0_movement_audit_summary.csv"
    md_path = output_dir / "l0_movement_audit_report.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_csv(csv_path, summaries)
    _write_markdown(md_path, report)
    print(json.dumps({
        "json": str(json_path),
        "csv": str(csv_path),
        "markdown": str(md_path),
        "file_count": len(summaries),
        "files_with_issues": report["files_with_issues"],
        "files_with_quality_warnings": report["files_with_quality_warnings"],
        "compare_files_with_issues": report["compare_files_with_issues"],
        "compare_files_with_quality_warnings": report["compare_files_with_quality_warnings"],
    }, ensure_ascii=False, indent=2))
    return 1 if report["files_with_issues"] or report["compare_files_with_issues"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
