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


def _payload_segments(payload: Mapping[str, Any], *, key: str = "segments") -> list[dict[str, Any]]:
    items = payload.get(key)
    if isinstance(items, list):
        return [dict(item) for item in items if isinstance(item, Mapping)]
    data = payload.get("data")
    if isinstance(data, Mapping) and isinstance(data.get(key), list):
        return [dict(item) for item in data.get(key) if isinstance(item, Mapping)]
    return []


def _parse_time(value: Any) -> datetime | None:
    text = str(value or "").strip().replace("T", " ").replace("Z", "")
    if not text:
        return None
    for fmt in ("%Y.%m.%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y.%m.%d %H:%M", "%Y-%m-%d %H:%M", "%Y.%m.%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    return None


def _interval(segment: Mapping[str, Any]) -> tuple[datetime, datetime] | None:
    t1 = _parse_time(segment.get("t1"))
    t2 = _parse_time(segment.get("t2"))
    if t1 is None or t2 is None:
        return None
    return (t2, t1) if t2 < t1 else (t1, t2)


def _seconds(delta) -> float:
    return abs(float(delta.total_seconds()))


def _overlap_seconds(left: Mapping[str, Any], right: Mapping[str, Any]) -> float:
    li = _interval(left)
    ri = _interval(right)
    if li is None or ri is None:
        return 0.0
    start = max(li[0], ri[0])
    end = min(li[1], ri[1])
    return max(0.0, float((end - start).total_seconds()))


def _duration_seconds(segment: Mapping[str, Any]) -> float:
    iv = _interval(segment)
    if iv is None:
        return 0.0
    return max(0.0, float((iv[1] - iv[0]).total_seconds()))


def _midpoint(segment: Mapping[str, Any]) -> datetime | None:
    iv = _interval(segment)
    if iv is None:
        return None
    return iv[0] + (iv[1] - iv[0]) / 2


def _dir(segment: Mapping[str, Any]) -> str:
    raw = str(segment.get("dir") or "").strip().upper()
    if raw in {"UP", "DOWN"}:
        return raw
    p1 = float(segment.get("p1", 0.0) or 0.0)
    p2 = float(segment.get("p2", 0.0) or 0.0)
    if p2 > p1:
        return "UP"
    if p2 < p1:
        return "DOWN"
    return "FLAT"


def _nearest_by_overlap(candidate: Mapping[str, Any], existing: Sequence[Mapping[str, Any]]) -> tuple[int, dict[str, Any] | None, float, float]:
    best_idx = -1
    best: dict[str, Any] | None = None
    best_overlap = -1.0
    for idx, seg in enumerate(existing):
        overlap = _overlap_seconds(candidate, seg)
        if overlap > best_overlap:
            best_idx = idx
            best = dict(seg)
            best_overlap = overlap
    cand_duration = _duration_seconds(candidate)
    overlap_ratio = best_overlap / cand_duration if cand_duration else 0.0
    if best is not None and best_overlap > 0:
        return best_idx, best, best_overlap, overlap_ratio
    cm = _midpoint(candidate)
    if cm is None or not existing:
        return -1, None, 0.0, 0.0
    nearest_idx = -1
    nearest = None
    nearest_delta = float("inf")
    for idx, seg in enumerate(existing):
        sm = _midpoint(seg)
        if sm is None:
            continue
        delta = _seconds(cm - sm)
        if delta < nearest_delta:
            nearest_delta = delta
            nearest_idx = idx
            nearest = dict(seg)
    return nearest_idx, nearest, 0.0, 0.0


def _endpoint_delta_minutes(candidate: Mapping[str, Any], existing: Mapping[str, Any]) -> tuple[float | None, float | None]:
    c1 = _parse_time(candidate.get("t1")); c2 = _parse_time(candidate.get("t2"))
    e1 = _parse_time(existing.get("t1")); e2 = _parse_time(existing.get("t2"))
    d1 = round(_seconds(c1 - e1) / 60.0, 3) if c1 and e1 else None
    d2 = round(_seconds(c2 - e2) / 60.0, 3) if c2 and e2 else None
    return d1, d2


def _find_symbol_dirs(input_root: Path) -> list[Path]:
    return sorted(path for path in input_root.iterdir() if path.is_dir())


def _stub_from_dir(symbol_dir: Path) -> str:
    return symbol_dir.name


def _load_candidate_payload(symbol_dir: Path, stub: str, trend_min_center_count: int) -> dict[str, Any]:
    sidecar = symbol_dir / f"{stub}_L0_movements.json"
    if sidecar.exists():
        payload = _load_json(sidecar)
        if payload.get("candidate_l1_segments"):
            return payload
    l0_full = symbol_dir / f"{stub}_L0_full.json"
    if not l0_full.exists():
        raise FileNotFoundError(f"missing L0 full: {l0_full}")
    l0_payload = _load_json(l0_full)
    l0_segments = _payload_segments(l0_payload)
    symbol, base_level = _infer_symbol_level_from_stub(stub)
    return classify_l0_movements(l0_segments, symbol=symbol, base_level=base_level, trend_min_center_count=trend_min_center_count)


def _infer_symbol_level_from_stub(stub: str) -> tuple[str, str]:
    marker = "_KL_TYPE_"
    if marker in stub:
        symbol, tail = stub.split(marker, 1)
        return symbol, "KL_TYPE_" + tail
    return stub, ""


def _compare_candidate_set(
    *,
    candidates: Sequence[Mapping[str, Any]],
    existing_segments: Sequence[Mapping[str, Any]],
    sample_limit: int,
) -> dict[str, Any]:
    exact_endpoint_matches = 0
    direction_matches = 0
    overlap_50_matches = 0
    overlap_80_matches = 0
    t1_deltas: list[float] = []
    t2_deltas: list[float] = []
    overlap_ratios: list[float] = []
    matched_existing_indices: set[int] = set()
    samples: list[dict[str, Any]] = []

    for candidate in candidates:
        match_idx, match, _overlap, overlap_ratio = _nearest_by_overlap(candidate, existing_segments)
        if match is None:
            continue
        matched_existing_indices.add(match_idx)
        overlap_ratios.append(round(overlap_ratio, 6))
        if overlap_ratio >= 0.5:
            overlap_50_matches += 1
        if overlap_ratio >= 0.8:
            overlap_80_matches += 1
        if str(candidate.get("t1")) == str(match.get("t1")) and str(candidate.get("t2")) == str(match.get("t2")):
            exact_endpoint_matches += 1
        if _dir(candidate) == _dir(match):
            direction_matches += 1
        d1, d2 = _endpoint_delta_minutes(candidate, match)
        if d1 is not None:
            t1_deltas.append(d1)
        if d2 is not None:
            t2_deltas.append(d2)
        if len(samples) < sample_limit:
            samples.append({
                "candidate_idx": candidate.get("idx"),
                "candidate_walk_id": candidate.get("source_walk_id"),
                "candidate_movement_id": candidate.get("source_movement_id"),
                "candidate_trend_type": candidate.get("trend_type"),
                "candidate_t1": candidate.get("t1"),
                "candidate_t2": candidate.get("t2"),
                "candidate_dir": _dir(candidate),
                "matched_l1_index": match_idx,
                "matched_l1_t1": match.get("t1"),
                "matched_l1_t2": match.get("t2"),
                "matched_l1_dir": _dir(match),
                "overlap_ratio": round(overlap_ratio, 6),
                "t1_delta_minutes": d1,
                "t2_delta_minutes": d2,
            })

    candidate_count = len(candidates)
    existing_count = len(existing_segments)
    def avg(values: Sequence[float]) -> float:
        return round(sum(values) / len(values), 6) if values else 0.0
    def pct(count: int, total: int) -> float:
        return round(count / total, 6) if total else 0.0
    return {
        "candidate_l1_count": candidate_count,
        "existing_l1_count": existing_count,
        "count_ratio_candidate_to_existing": round(candidate_count / existing_count, 6) if existing_count else 0.0,
        "existing_l1_matched_count": len(matched_existing_indices),
        "existing_l1_matched_ratio": pct(len(matched_existing_indices), existing_count),
        "candidate_exact_endpoint_match_count": exact_endpoint_matches,
        "candidate_exact_endpoint_match_ratio": pct(exact_endpoint_matches, candidate_count),
        "candidate_direction_match_count": direction_matches,
        "candidate_direction_match_ratio": pct(direction_matches, candidate_count),
        "candidate_overlap_50_match_count": overlap_50_matches,
        "candidate_overlap_50_match_ratio": pct(overlap_50_matches, candidate_count),
        "candidate_overlap_80_match_count": overlap_80_matches,
        "candidate_overlap_80_match_ratio": pct(overlap_80_matches, candidate_count),
        "avg_overlap_ratio": avg(overlap_ratios),
        "avg_t1_delta_minutes": avg(t1_deltas),
        "avg_t2_delta_minutes": avg(t2_deltas),
        "candidate_trend_distribution": dict(Counter(str(item.get("trend_type") or "unknown") for item in candidates)),
        "candidate_role_distribution": dict(Counter(str(item.get("role") or "ordinary") for item in candidates)),
        "samples": samples,
    }


def _prefixed(prefix: str, values: Mapping[str, Any]) -> dict[str, Any]:
    return {f"{prefix}_{key}": value for key, value in values.items() if key not in {"samples"}}


def _summarize_symbol(symbol_dir: Path, *, trend_min_center_count: int, sample_limit: int) -> dict[str, Any]:
    stub = _stub_from_dir(symbol_dir)
    l1_path = symbol_dir / f"{stub}_L1_full.json"
    if not l1_path.exists():
        l1_path = symbol_dir / f"{stub}_L1.json"
    if not l1_path.exists():
        raise FileNotFoundError(f"missing L1: {symbol_dir}")
    l1_segments = _payload_segments(_load_json(l1_path))
    movement_payload = _load_candidate_payload(symbol_dir, stub, trend_min_center_count)
    coarse_candidates = _payload_segments(movement_payload, key="candidate_l1_segments")
    refined_candidates = _payload_segments(movement_payload, key="candidate_l1_refined_segments")
    coarse = _compare_candidate_set(candidates=coarse_candidates, existing_segments=l1_segments, sample_limit=sample_limit)
    refined = _compare_candidate_set(candidates=refined_candidates, existing_segments=l1_segments, sample_limit=sample_limit)
    return {
        "symbol_dir": str(symbol_dir),
        "stub": stub,
        "existing_l1_count": len(l1_segments),
        **_prefixed("coarse", coarse),
        **_prefixed("refined", refined),
        "coarse_samples": coarse["samples"],
        "refined_samples": refined["samples"],
    }


def _write_csv(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    fields = [
        "stub", "existing_l1_count",
        "coarse_candidate_l1_count", "coarse_count_ratio_candidate_to_existing",
        "coarse_existing_l1_matched_ratio", "coarse_candidate_direction_match_ratio",
        "coarse_candidate_overlap_50_match_ratio", "coarse_candidate_overlap_80_match_ratio", "coarse_avg_overlap_ratio",
        "refined_candidate_l1_count", "refined_count_ratio_candidate_to_existing",
        "refined_existing_l1_matched_ratio", "refined_candidate_direction_match_ratio",
        "refined_candidate_overlap_50_match_ratio", "refined_candidate_overlap_80_match_ratio", "refined_avg_overlap_ratio",
        "coarse_candidate_trend_distribution", "refined_candidate_trend_distribution", "symbol_dir",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(row.get(key), ensure_ascii=False) if isinstance(row.get(key), (dict, list)) else row.get(key) for key in fields})


def _write_markdown(path: Path, report: Mapping[str, Any]) -> None:
    def metric(prefix: str, key: str) -> Any:
        return report["aggregate"].get(f"{prefix}_{key}", 0.0)

    lines = [
        "# Candidate L1 vs existing L1 audit",
        "",
        f"Generated at: `{report['generated_at']}`",
        f"Input root: `{report['input_root']}`",
        f"Files audited: **{report['file_count']}**",
        f"Trend min center count: `{report['trend_min_center_count']}`",
        "",
        "## Aggregate",
        "",
        "### Coarse walk candidates",
        "",
        f"- candidate/existing count ratio avg: `{metric('coarse', 'avg_count_ratio_candidate_to_existing')}`",
        f"- existing L1 matched ratio avg: `{metric('coarse', 'avg_existing_l1_matched_ratio')}`",
        f"- candidate direction match ratio avg: `{metric('coarse', 'avg_candidate_direction_match_ratio')}`",
        f"- candidate overlap >=50% ratio avg: `{metric('coarse', 'avg_candidate_overlap_50_match_ratio')}`",
        f"- candidate overlap >=80% ratio avg: `{metric('coarse', 'avg_candidate_overlap_80_match_ratio')}`",
        f"- avg overlap ratio: `{metric('coarse', 'avg_overlap_ratio')}`",
        "",
        "### Refined movement candidates",
        "",
        f"- candidate/existing count ratio avg: `{metric('refined', 'avg_count_ratio_candidate_to_existing')}`",
        f"- existing L1 matched ratio avg: `{metric('refined', 'avg_existing_l1_matched_ratio')}`",
        f"- candidate direction match ratio avg: `{metric('refined', 'avg_candidate_direction_match_ratio')}`",
        f"- candidate overlap >=50% ratio avg: `{metric('refined', 'avg_candidate_overlap_50_match_ratio')}`",
        f"- candidate overlap >=80% ratio avg: `{metric('refined', 'avg_candidate_overlap_80_match_ratio')}`",
        f"- avg overlap ratio: `{metric('refined', 'avg_overlap_ratio')}`",
        "",
        "## Files",
        "",
    ]
    for item in report["files"]:
        lines.append(f"### {item['stub']}")
        lines.append("")
        lines.append(
            f"- coarse candidate/existing: `{item['coarse_candidate_l1_count']}/{item['existing_l1_count']}` "
            f"ratio=`{item['coarse_count_ratio_candidate_to_existing']}`"
        )
        lines.append(
            f"  - matched=`{item['coarse_existing_l1_matched_ratio']}`, "
            f"direction=`{item['coarse_candidate_direction_match_ratio']}`, "
            f"overlap50/80=`{item['coarse_candidate_overlap_50_match_ratio']}`/`{item['coarse_candidate_overlap_80_match_ratio']}`, "
            f"avg_overlap=`{item['coarse_avg_overlap_ratio']}`"
        )
        lines.append(f"  - trends: `{json.dumps(item['coarse_candidate_trend_distribution'], ensure_ascii=False)}`")
        lines.append(
            f"- refined candidate/existing: `{item['refined_candidate_l1_count']}/{item['existing_l1_count']}` "
            f"ratio=`{item['refined_count_ratio_candidate_to_existing']}`"
        )
        lines.append(
            f"  - matched=`{item['refined_existing_l1_matched_ratio']}`, "
            f"direction=`{item['refined_candidate_direction_match_ratio']}`, "
            f"overlap50/80=`{item['refined_candidate_overlap_50_match_ratio']}`/`{item['refined_candidate_overlap_80_match_ratio']}`, "
            f"avg_overlap=`{item['refined_avg_overlap_ratio']}`"
        )
        lines.append(f"  - trends: `{json.dumps(item['refined_candidate_trend_distribution'], ensure_ascii=False)}`")
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _aggregate(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    def avg(key: str) -> float:
        values = [float(row.get(key) or 0.0) for row in rows]
        return round(sum(values) / len(values), 6) if values else 0.0
    result: dict[str, Any] = {}
    for prefix in ("coarse", "refined"):
        result.update({
            f"{prefix}_avg_count_ratio_candidate_to_existing": avg(f"{prefix}_count_ratio_candidate_to_existing"),
            f"{prefix}_avg_existing_l1_matched_ratio": avg(f"{prefix}_existing_l1_matched_ratio"),
            f"{prefix}_avg_candidate_exact_endpoint_match_ratio": avg(f"{prefix}_candidate_exact_endpoint_match_ratio"),
            f"{prefix}_avg_candidate_direction_match_ratio": avg(f"{prefix}_candidate_direction_match_ratio"),
            f"{prefix}_avg_candidate_overlap_50_match_ratio": avg(f"{prefix}_candidate_overlap_50_match_ratio"),
            f"{prefix}_avg_candidate_overlap_80_match_ratio": avg(f"{prefix}_candidate_overlap_80_match_ratio"),
            f"{prefix}_avg_overlap_ratio": avg(f"{prefix}_avg_overlap_ratio"),
            f"{prefix}_avg_t1_delta_minutes": avg(f"{prefix}_avg_t1_delta_minutes"),
            f"{prefix}_avg_t2_delta_minutes": avg(f"{prefix}_avg_t2_delta_minutes"),
        })
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare L0-walk candidate L1 segments against existing L1 outputs.")
    parser.add_argument("--input-root", default=str(REPO_ROOT / "rust_core" / "artifacts" / "mt5_sync"))
    parser.add_argument("--output-dir", default=str(REPO_ROOT / "artifacts" / "candidate_l1_vs_existing_audit"))
    parser.add_argument("--max-files", type=int, default=0)
    parser.add_argument("--trend-min-center-count", type=int, default=3)
    parser.add_argument("--sample-limit", type=int, default=5)
    args = parser.parse_args(argv)

    input_root = Path(args.input_root)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    symbol_dirs = _find_symbol_dirs(input_root)
    if int(args.max_files or 0) > 0:
        symbol_dirs = symbol_dirs[: int(args.max_files)]
    summaries = []
    for symbol_dir in symbol_dirs:
        try:
            summaries.append(_summarize_symbol(symbol_dir, trend_min_center_count=int(args.trend_min_center_count), sample_limit=int(args.sample_limit)))
        except FileNotFoundError:
            continue
    report = {
        "schema_version": "candidate_l1_vs_existing_audit_v1",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "input_root": str(input_root),
        "trend_min_center_count": int(args.trend_min_center_count),
        "file_count": len(summaries),
        "aggregate": _aggregate(summaries),
        "files": summaries,
    }
    json_path = output_dir / "candidate_l1_vs_existing_report.json"
    csv_path = output_dir / "candidate_l1_vs_existing_summary.csv"
    md_path = output_dir / "candidate_l1_vs_existing_report.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_csv(csv_path, summaries)
    _write_markdown(md_path, report)
    print(json.dumps({"json": str(json_path), "csv": str(csv_path), "markdown": str(md_path), "file_count": len(summaries), "aggregate": report["aggregate"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
