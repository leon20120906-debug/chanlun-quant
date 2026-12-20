from __future__ import annotations

if __name__ == "__main__":
    raise SystemExit("历史买卖点和旧版分析入口已停用。当前分析请使用 V70。")

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Generate a fail-closed, source-backed XAUUSD L0/L1 review artifact.

The script deliberately keeps the publication boundary narrow: it accepts an
MT5 synchronisation raw L0 file and its combined 1M kline file, normalises the
raw source order to a global zero-based index, selects the latest window, and
passes that window through the official ``sidepath_same_level`` delivery
functions.  No trading signal is inferred or emitted.
"""


import argparse
import hashlib
import html
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence


REPO_ROOT = Path(__file__).resolve().parents[1]
from _paths import RUST_CORE_ROOT as CORE_ROOT, REPO_ROOT, add_project_paths  # noqa: E402
add_project_paths()
from _paths import VER5_SRC, REPO_ROOT, add_project_paths  # noqa: E402
add_project_paths()
for _source in (CORE_ROOT / "src", VER5_SRC, Path(__file__).resolve().parent):
    if str(_source) not in sys.path:
        sys.path.insert(0, str(_source))

from mt5_sync_support.higher_level import (  # noqa: E402
    build_l0_to_l4_delivery,
    validate_l0_to_l4_sidepath_bundle,
)
from chan_recursive_engine.pipeline.final_walk_audit import (  # noqa: E402
    audit_final_same_level_walks,
    classify_final_walk_issue_severity,
)
from generate_l1_bsp_signal_review_html import (  # noqa: E402
    _rows,
    _segment_payload,
)


SYMBOL = "XAUUSD"
BASE_LEVEL = "1M"
DEFAULT_LIMIT = 1000
LEVELS = ("L0", "L1")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _float_or_none(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _normalise_direction(value: Any) -> str:
    direction = str(value or "").strip().lower()
    if direction in {"up", "upward", "1"}:
        return "up"
    if direction in {"down", "downward", "-1"}:
        return "down"
    return ""


def _direction_from_endpoints(first: Mapping[str, Any], last: Mapping[str, Any]) -> str:
    try:
        return "up" if float(last.get("p2")) >= float(first.get("p1")) else "down"
    except (TypeError, ValueError):
        return ""


def _normalize_raw_l0(raw_payload: Any) -> list[dict[str, Any]]:
    """Return source-order rows with a stable global zero-based ``idx``.

    Existing MT5 L0 files intentionally omit an index.  If a producer ever
    includes one, it is still not trusted for provenance: source order is the
    only deterministic identity used by this report.
    """

    rows = _rows(raw_payload, "segments")
    normalized: list[dict[str, Any]] = []
    for source_order, source in enumerate(rows):
        row = dict(source)
        row["idx"] = source_order
        row["source_original_idx"] = source_order
        row["source_original_name"] = str(source.get("name") or "")
        normalized.append(row)
    return normalized


def _continuity_gaps(rows: Sequence[Mapping[str, Any]]) -> int:
    return sum(
        str(previous.get("t2") or "") != str(current.get("t1") or "")
        for previous, current in zip(rows, rows[1:])
    )


def _times_monotonic(rows: Sequence[Mapping[str, Any]]) -> bool:
    values: list[tuple[str, str]] = []
    for row in rows:
        t1 = str(row.get("t1") or "")
        t2 = str(row.get("t2") or "")
        if not t1 or not t2:
            return False
        values.append((t1, t2))
    return all(a[0] <= b[0] and a[1] <= b[1] for a, b in zip(values, values[1:]))


def _scope_for_unit(row: Mapping[str, Any], input_count: int) -> str:
    start = int(row.get("start_seg_idx") or -1)
    end = int(row.get("end_seg_idx") or -1)
    if start <= 1 and end >= input_count:
        return "both"
    if start <= 1:
        return "head"
    if end >= input_count:
        return "tail"
    return "middle"


def _compact_unit_audit(row: Mapping[str, Any], *, input_count: int) -> dict[str, Any]:
    endpoint = dict(row.get("endpoint_audit") or {})
    status = str(row.get("status") or "")
    severity = (
        classify_final_walk_issue_severity(row, input_segment_count=input_count)
        if status != "pending"
        else "edge_unconfirmed"
    )
    return {
        "final_unit_id": int(row.get("final_unit_id", -1)),
        "label": str(row.get("label") or ""),
        "status": status,
        "scope": _scope_for_unit(row, input_count),
        "severity": severity,
        "issue_types": [str(value) for value in row.get("issue_types") or []],
        "start_seg_idx": int(row.get("start_seg_idx", -1)),
        "end_seg_idx": int(row.get("end_seg_idx", -1)),
        "segment_count": int(row.get("segment_count") or 0),
        "direction": _normalise_direction(row.get("direction")),
        "geometric_direction": _normalise_direction(row.get("geometric_direction")),
        "start_is_strict_extreme": bool(endpoint.get("start_is_strict_extreme")),
        "end_is_strict_extreme": bool(endpoint.get("end_is_strict_extreme")),
        "endpoint_status": str(endpoint.get("status") or ""),
        "start_shift_segments": int(endpoint.get("start_shift_segments") or 0),
        "end_shift_segments": int(endpoint.get("end_shift_segments") or 0),
        "first_last_segment_direction_same": row.get("first_last_segment_direction_same"),
    }


def summarize_level_audit(
    level: str,
    payload: Mapping[str, Any],
    *,
    input_count: int,
) -> dict[str, Any]:
    """Summarise the official final-walk audit without changing its result."""

    audit = audit_final_same_level_walks(payload)
    units = [
        _compact_unit_audit(row, input_count=input_count)
        for row in audit.get("unit_audits") or []
    ]
    walks = [row for row in units if row["status"] != "pending"]
    pending = [row for row in units if row["status"] == "pending"]
    start_non_extreme = [row for row in walks if not row["start_is_strict_extreme"]]
    direction_mismatch = [
        row
        for row in units
        if "net_direction_mismatch" in set(row["issue_types"])
    ]
    middle_severe = [
        row for row in units if row["scope"] == "middle" and row["severity"] == "severe"
    ]
    # Pending units do not participate in the formal walk audit.  We still
    # check their endpoint direction so a quarantined reversal is visible.
    pending_direction_anomalies: list[dict[str, Any]] = []
    segment_by_idx = {
        int(row["idx"]): row
        for row in _rows(payload.get("segments"))
        if row.get("idx") is not None
    }
    for raw_unit in payload.get("final_units") or []:
        if str(raw_unit.get("unit_type") or "") != "boundary_pending":
            continue
        indices = [int(value) for value in raw_unit.get("segment_indices") or []]
        member_rows = [segment_by_idx[value] for value in indices if value in segment_by_idx]
        if not member_rows:
            continue
        expected = _direction_from_endpoints(member_rows[0], member_rows[-1])
        actual = _normalise_direction(raw_unit.get("direction"))
        if expected and actual and expected != actual:
            pending_direction_anomalies.append(
                {
                    "final_unit_id": int(raw_unit.get("final_unit_id", -1)),
                    "scope": _scope_for_unit(raw_unit, input_count),
                    "direction": actual,
                    "geometric_direction": expected,
                    "segment_indices": indices,
                }
            )
    issue_counts = Counter(
        issue
        for row in units
        for issue in row.get("issue_types") or []
    )
    return {
        "level": str(level),
        "input_segment_count": int(input_count),
        "final_unit_count": len(units),
        "walk_count": len(walks),
        "pending_count": len(pending),
        "pass_count": sum(row["status"] == "pass" for row in units),
        "fail_count": sum(row["status"] == "fail" for row in units),
        "issue_counts": dict(issue_counts),
        "start_non_direction_extreme_count": len(start_non_extreme),
        "start_non_direction_extreme_3_count": sum(
            row["segment_count"] == 3 for row in start_non_extreme
        ),
        "start_non_direction_extreme_ge5_count": sum(
            row["segment_count"] >= 5 for row in start_non_extreme
        ),
        "direction_mismatch_count": len(direction_mismatch),
        "pending_direction_anomaly_count": len(pending_direction_anomalies),
        "middle_severe_anomaly_count": len(middle_severe),
        "pending_direction_anomalies": pending_direction_anomalies,
        "unit_audits": units,
        "official_audit": {
            "schema_version": audit.get("schema_version"),
            "rules": audit.get("rules"),
            "final_unit_count": audit.get("final_unit_count"),
            "audited_walk_count": audit.get("audited_walk_count"),
            "pass_count": audit.get("pass_count"),
            "fail_count": audit.get("fail_count"),
            "pending_count": audit.get("pending_count"),
            "issue_counts": audit.get("issue_counts"),
            "center_shapes": audit.get("center_shapes"),
        },
    }


def _compact_levels(bundle: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    levels: dict[str, list[dict[str, Any]]] = {}
    for level in LEVELS:
        levels[level] = [
            item
            for row in _rows((bundle.get("levels") or {}).get(level))
            if (item := _segment_payload(row)) is not None
        ]
    return levels


def _formal_l1_root_and_direction_contract(
    levels: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    selected_root_range: Sequence[int],
) -> dict[str, Any]:
    l1_rows = list(levels.get("L1") or [])
    root_ranges: list[list[int]] = []
    all_roots: list[int] = []
    direction_mismatches: list[dict[str, Any]] = []
    for row in l1_rows:
        start = int(row["root_start"])
        end = int(row["root_end"])
        roots = list(range(start, end + 1))
        root_ranges.append([start, end])
        all_roots.extend(roots)
        expected = "up" if float(row["p2"]) >= float(row["p1"]) else "down"
        actual = _normalise_direction(row.get("direction"))
        if actual != expected:
            direction_mismatches.append(
                {
                    "idx": row.get("idx"),
                    "direction": actual,
                    "geometric_direction": expected,
                }
            )
    root_start, root_end = (int(selected_root_range[0]), int(selected_root_range[1]))
    unique_roots = sorted(set(all_roots))
    roots_contiguous = bool(
        root_ranges
        and not any(right[0] != left[1] + 1 for left, right in zip(root_ranges, root_ranges[1:]))
        and len(unique_roots) == len(all_roots)
        and unique_roots[0] == root_start
        and unique_roots[-1] <= root_end
    )
    return {
        "formal_l1_count": len(l1_rows),
        "formal_source_root_ranges": root_ranges,
        "formal_source_roots_contiguous": roots_contiguous,
        "formal_source_root_start": unique_roots[0] if unique_roots else None,
        "formal_source_root_end": unique_roots[-1] if unique_roots else None,
        "formal_direction_mismatch_count": len(direction_mismatches),
        "formal_direction_mismatches": direction_mismatches,
        "selected_root_range": [root_start, root_end],
    }


def build_review_payload(
    bundle: Mapping[str, Any],
    *,
    raw_l0_path: Path | str = "",
    klines_path: Path | str = "",
    full_raw_l0_count: int,
    selected_rows: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
    contract_validation: Mapping[str, Any],
    sync_manifest: Mapping[str, Any] | None = None,
    sync_config: Mapping[str, Any] | None = None,
    requested_cutoff_utc: str = "",
) -> dict[str, Any]:
    selected_rows = [dict(row) for row in selected_rows]
    levels = _compact_levels(bundle)
    if not levels["L0"]:
        raise RuntimeError("official sidepath bundle has no L0 segments")
    if not levels["L1"]:
        raise RuntimeError("official sidepath bundle has no formal L1 segments")
    selected_root_range = [int(selected_rows[0]["idx"]), int(selected_rows[-1]["idx"])]
    level_payloads = {
        str(row.get("level")): dict(row.get("payload") or {})
        for row in (bundle.get("analysis_report") or {}).get("levels") or []
    }
    audits = {
        level: summarize_level_audit(
            level,
            level_payloads[level],
            input_count=int(level_payloads[level].get("segment_count") or 0),
        )
        for level in LEVELS
        if level in level_payloads
    }
    # The report is deliberately strict for formal L1: a reversed direction
    # is not a pending state and cannot be silently displayed as valid.
    l1_contract = _formal_l1_root_and_direction_contract(
        levels, selected_root_range=selected_root_range
    )
    if not l1_contract["formal_source_roots_contiguous"]:
        raise RuntimeError("formal L1 source roots are not contiguous")
    if l1_contract["formal_direction_mismatch_count"]:
        raise RuntimeError("formal L1 direction disagrees with p1/p2")
    l1_audit = audits.get("L1") or {}
    if int(l1_audit.get("direction_mismatch_count") or 0):
        raise RuntimeError("official L1 audit reports direction mismatch")
    middle_severe = sum(
        int((audits.get(level) or {}).get("middle_severe_anomaly_count") or 0)
        for level in LEVELS
    )
    if middle_severe:
        raise RuntimeError("middle severe same-level anomaly blocks publication")

    pending: dict[str, list[dict[str, Any]]] = {}
    for level in LEVELS:
        payload = level_payloads.get(level) or {}
        level_segments = {
            int(row.get("idx")): row
            for row in levels.get(level, [])
            if row.get("idx") is not None
        }
        pending[level] = [
            {
                **dict(unit),
                "source_root_l0_segment_indices": sorted(
                    {
                        int(root)
                        for segment_idx in unit.get("segment_indices") or []
                        for root in (
                            range(
                                int(level_segments.get(int(segment_idx), {}).get("root_start")),
                                int(level_segments.get(int(segment_idx), {}).get("root_end")) + 1,
                            )
                            if level_segments.get(int(segment_idx))
                            and level_segments.get(int(segment_idx), {}).get("root_start") is not None
                            and level_segments.get(int(segment_idx), {}).get("root_end") is not None
                            else []
                        )
                    }
                ),
            }
            for unit in payload.get("final_units") or []
            if str(unit.get("unit_type") or "") == "boundary_pending"
        ]

    manifest = dict(bundle.get("manifest") or {})
    sync_manifest = dict(sync_manifest or {})
    sync_config = dict(sync_config or {})
    latest_kline = dict(klines[-1]) if klines else {}
    source = {
        "kind": "real_broker_mt5_feed",
        "broker_terminal": sync_manifest.get("broker_terminal"),
        "account_server": sync_manifest.get("account_server"),
        "timezone_semantics": (
            sync_manifest.get("timezone_semantics")
            or "MT5 source timestamps are broker/server timestamps; offset was not recorded by the sync artifact"
        ),
        "cutoff_semantics": "requested end_date is a reproducible cutoff; actual latest source bar is reported separately and no broker UTC offset is inferred",
        "symbol": SYMBOL,
        "base_level": BASE_LEVEL,
        "raw_l0_path": str(raw_l0_path),
        "raw_l0_sha256": _sha256(Path(raw_l0_path)) if raw_l0_path else "",
        "klines_path": str(klines_path),
        "klines_sha256": _sha256(Path(klines_path)) if klines_path else "",
        "full_raw_l0_count": int(full_raw_l0_count),
        "selected_l0_count": len(selected_rows),
        "selected_root_range": selected_root_range,
        "requested_cutoff_utc": str(requested_cutoff_utc or sync_config.get("end_date") or ""),
        "sync_manifest_path": str(sync_manifest.get("manifest_path") or ""),
        "sync_config_path": str(sync_config.get("config_path") or ""),
        "latest_kline_time": str(latest_kline.get("time") or ""),
        "latest_kline_close": _float_or_none(latest_kline.get("close")),
    }
    payload: dict[str, Any] = {
        "schema_version": "xauusd_real_1000_l0_l1_sidepath_review_v1",
        "algorithm_revision": str(manifest.get("algorithm_revision") or ""),
        "manifest_revision": str(manifest.get("revision") or ""),
        "symbol": SYMBOL,
        "base_level": BASE_LEVEL,
        "historical_snapshot_only": True,
        "input_l0_count": len(selected_rows),
        "requested_l0_count": len(selected_rows),
        "full_raw_l0_count": int(full_raw_l0_count),
        "source_global_root_range": selected_root_range,
        "selected_time_range": [
            str(selected_rows[0].get("t1") or ""),
            str(selected_rows[-1].get("t2") or ""),
        ],
        "selected_times_monotonic": _times_monotonic(selected_rows),
        "continuity_gap_count": _continuity_gaps(selected_rows),
        "selected_tail_is_sure": bool(selected_rows[-1].get("is_sure")),
        "latest_kline_time": str(latest_kline.get("time") or ""),
        "latest_kline_close": _float_or_none(latest_kline.get("close")),
        "source": source,
        "data_source": source,
        "raw_l0_sha256": source["raw_l0_sha256"],
        "klines_sha256": source["klines_sha256"],
        "contract_validation": dict(contract_validation),
        "levels": levels,
        "level_counts": {level: len(levels[level]) for level in LEVELS},
        "pending": pending,
        "audits": audits,
        "l1_contract": l1_contract,
        "level_payload_audit": {
            "L0": {
                "final_units": list((level_payloads.get("L0") or {}).get("final_units") or []),
                "pre_fallback_final_units": list(
                    (level_payloads.get("L0") or {}).get("pre_fallback_final_units") or []
                ),
                "fallback_repair": dict((level_payloads.get("L0") or {}).get("fallback_repair") or {}),
            }
        },
        "anomaly_stats": {
            "L0_start_non_direction_extreme_3_count": int(
                (audits.get("L0") or {}).get("start_non_direction_extreme_3_count") or 0
            ),
            "L0_start_non_direction_extreme_ge5_count": int(
                (audits.get("L0") or {}).get("start_non_direction_extreme_ge5_count") or 0
            ),
            "L1_start_non_direction_extreme_3_count": int(
                (audits.get("L1") or {}).get("start_non_direction_extreme_3_count") or 0
            ),
            "L1_start_non_direction_extreme_ge5_count": int(
                (audits.get("L1") or {}).get("start_non_direction_extreme_ge5_count") or 0
            ),
            "start_non_direction_extreme_3_count": sum(
                int((audits.get(level) or {}).get("start_non_direction_extreme_3_count") or 0)
                for level in LEVELS
            ),
            "start_non_direction_extreme_ge5_count": sum(
                int((audits.get(level) or {}).get("start_non_direction_extreme_ge5_count") or 0)
                for level in LEVELS
            ),
            "formal_l1_direction_mismatch_count": int(
                l1_contract["formal_direction_mismatch_count"]
            ),
            "l1_direction_mismatch_count": int(l1_audit.get("direction_mismatch_count") or 0),
            "pending_direction_anomaly_count": sum(
                int((audits.get(level) or {}).get("pending_direction_anomaly_count") or 0)
                for level in LEVELS
            ),
            "middle_severe_anomaly_count": int(middle_severe),
        },
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    payload["report_revision"] = "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return payload


def _pending_table(pending: Mapping[str, Sequence[Mapping[str, Any]]]) -> str:
    rows: list[str] = []
    for level in LEVELS:
        for unit in pending.get(level) or []:
            rows.append(
                "<tr>"
                f"<td>{html.escape(level)}</td>"
                f"<td>{int(unit.get('final_unit_id', -1))}</td>"
                f"<td>{html.escape(str(unit.get('boundary_pending_side') or ''))}</td>"
                f"<td>{int(unit.get('start_seg_idx', -1))}-{int(unit.get('end_seg_idx', -1))}</td>"
                f"<td>{html.escape(str(unit.get('boundary_pending_reason') or ''))}</td>"
                "</tr>"
            )
    return "".join(rows) or "<tr><td colspan='5'>无 pending 边界单元</td></tr>"


def build_review_html(payload: Mapping[str, Any]) -> str:
    """Render a self-contained L0/L1 SVG review page."""

    embedded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    counts = dict(payload.get("level_counts") or {})
    audits = dict(payload.get("audits") or {})
    stats = dict(payload.get("anomaly_stats") or {})
    source = dict(payload.get("source") or {})
    validation = dict(payload.get("contract_validation") or {})
    pending = dict(payload.get("pending") or {})
    validation_text = "通过" if validation.get("passed") is True else "未通过"
    status_class = "ok" if validation.get("passed") is True else "bad"
    metrics = [
        ("L0", counts.get("L0", 0)),
        ("L1", counts.get("L1", 0)),
        ("L0 pending", len(pending.get("L0") or [])),
        ("L1 pending", len(pending.get("L1") or [])),
        ("L0 起点非极值·3段", stats.get("L0_start_non_direction_extreme_3_count", 0)),
        ("L0 起点非极值·≥5段", stats.get("L0_start_non_direction_extreme_ge5_count", 0)),
        ("L1 direction反向", stats.get("formal_l1_direction_mismatch_count", 0)),
        ("中部严重异常", stats.get("middle_severe_anomaly_count", 0)),
    ]
    metric_html = "".join(
        f"<div class='metric'><span>{html.escape(str(label))}</span><b>{int(value or 0)}</b></div>"
        for label, value in metrics
    )
    pretty = html.escape(json.dumps(payload, ensure_ascii=False, indent=2))
    time_range = payload.get("selected_time_range") or []
    template = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>XAUUSD 1M L0/L1 sidepath review</title>
<style>
:root{--bg:#07111d;--panel:#0d1b2a;--line:#29445e;--text:#e8f0f8;--muted:#9bb0c3;--ok:#39d98a;--bad:#ff6b7a;--gold:#ffd166;--blue:#5bb8ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:"Times New Roman","楷体","KaiTi",serif;font-size:15px;line-height:1.5}.wrap{max-width:1680px;margin:auto;padding:22px}h1{margin:0;font-size:28px}.sub{color:var(--muted);margin:5px 0 14px}.panel,.metric{background:var(--panel);border:1px solid var(--line);border-radius:12px}.panel{padding:14px;margin:12px 0}.metrics{display:grid;grid-template-columns:repeat(8,minmax(95px,1fr));gap:8px;margin:12px 0}.metric{padding:10px 12px}.metric span{display:block;color:var(--muted);font-size:12px}.metric b{font-family:"Times New Roman",serif;font-size:21px}.banner{padding:12px 15px;border:1px solid #776021;background:#2b2515;border-radius:9px}.ok{color:var(--ok)}.bad{color:var(--bad)}.mono,code,pre{font-family:"Times New Roman",Consolas,monospace;font-size:12px;overflow-wrap:anywhere}.fact{background:#091724;border-left:3px solid var(--blue);padding:8px 11px;margin:7px 0}.warn{border-left-color:var(--gold)}.toolbar{display:flex;gap:7px;flex-wrap:wrap;align-items:center;margin-bottom:8px}.toolbar button,.toggle{font-family:"Times New Roman","KaiTi","楷体","STKaiti",serif;color:var(--text);background:#102338;border:1px solid #355873;border-radius:8px;padding:7px 10px;cursor:pointer}.toolbar button.active{border-color:var(--ok);color:var(--ok)}#chart{display:block;width:100%;height:auto;background:#071521;border-radius:8px}.legend{color:var(--muted);font-size:12px;margin-top:8px}.swatch{display:inline-block;width:18px;height:4px;margin:0 4px 2px 12px}.two{display:grid;grid-template-columns:1fr 1fr;gap:12px}table{width:100%;border-collapse:collapse}th,td{padding:7px;border-bottom:1px solid #223b52;text-align:left;vertical-align:top}th{color:var(--muted);font-weight:500}.table-scroll{overflow:auto}details pre{white-space:pre-wrap;max-height:560px;overflow:auto;background:#071521;padding:10px;border-radius:8px}@media(max-width:1100px){.metrics{grid-template-columns:repeat(4,1fr)}.two{grid-template-columns:1fr}}@media(max-width:650px){.wrap{padding:10px}.metrics{grid-template-columns:repeat(2,1fr)}}
</style></head><body><main class="wrap">
<h1>XAUUSD 1M：最近 __L0_COUNT__ 条真实 L0 → L1 sidepath 审查</h1>
<div class="sub">仅展示官方 L0/L1 结构与 pending；不生成交易信号。raw L0、combined klines、合同校验和算法 revision 均保留在 JSON 中，可按 SHA-256 复核。</div>
<div class="banner"><b>数据语义：</b>真实 MT5 经纪商源（非合成数据）；时间为源文件记录的 MT5 broker/server 时间，未在 artifact 中猜测 UTC 偏移。请求采集截止 <code>__CUTOFF__</code>；最新 kline <code>__LATEST__</code>。合同 <b class="__VALIDATION_CLASS__">__VALIDATION__</b>；页面不是实时执行信号。</div>
<section class="metrics">__METRICS__</section>
<section class="panel"><div class="toolbar"><button data-window="1000" class="active">全 1000</button><button data-window="300">最近 300</button><button data-window="100">最近 100</button><label class="toggle"><input type="checkbox" data-level="L0" checked> L0</label><label class="toggle"><input type="checkbox" data-level="L1" checked> L1</label></div><svg id="chart" viewBox="0 0 1580 820" role="img" aria-label="L0 L1 sidepath segments"></svg><div class="legend"><span class="swatch" style="background:#7890a8"></span>L0<span class="swatch" style="background:#5bb8ff"></span>L1<span class="swatch" style="background:#ffd166"></span>pending（虚线）</div></section>
<section class="two"><div class="panel"><h2>真实来源与时间范围</h2><div class="fact">source kind <code>__SOURCE_KIND__</code>；broker <code>__BROKER__</code>；server <code>__SERVER__</code></div><div class="fact">raw L0 <code>__RAW_PATH__</code><br>SHA-256 <code>__RAW_SHA__</code></div><div class="fact">combined klines <code>__KLINES_PATH__</code><br>SHA-256 <code>__KLINES_SHA__</code></div><div class="fact">global root <code>__ROOT_RANGE__</code>；时间 <code>__TIME_RANGE__</code>；时间连续缺口 <code>__GAPS__</code></div></div><div class="panel"><h2>审查统计</h2><div class="fact">L1 formal source roots 连续：<b class="__L1_ROOT_CLASS__">__L1_ROOTS__</b>；direction 与 p1/p2 反向：<code>__L1_DIRECTION__</code>（正式 L1 必须 0）</div><div class="fact">起点非方向极值：普通 3 段 <code>__START3__</code>；≥5 段 <code>__START5__</code></div><div class="fact">隔离 pending 的方向异常 <code>__PENDING_DIRECTION__</code>；中部严重异常 <code>__MIDDLE_SEVERE__</code></div><div class="fact warn">结论只描述结构快照；pending 允许未来数据补全，不被当作已确认 L1。</div></div></section>
<section class="panel"><h2>pending 边界单元（L0/L1）</h2><div class="table-scroll"><table><thead><tr><th>level</th><th>unit</th><th>side</th><th>local segment range</th><th>reason</th></tr></thead><tbody>__PENDING_TABLE__</tbody></table></div></section>
<section class="panel"><details><summary>展开 L0 payload.final_units / fallback audit 与 L0/L1 compact JSON</summary><pre>__PAYLOAD_PRETTY__</pre></details></section>
</main><script id="payload" type="application/json">__PAYLOAD__</script><script>
const data=JSON.parse(document.getElementById('payload').textContent),svg=document.getElementById('chart'),NS='http://www.w3.org/2000/svg';
const colors={L0:'#7890a8',L1:'#5bb8ff'},widths={L0:1.2,L1:2.8},visible={L0:true,L1:true};let windowCount=1000;
function el(tag,attrs={},text=''){const n=document.createElementNS(NS,tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);if(text)n.textContent=text;return n}
function render(){svg.replaceChildren();const lo=Number(data.source_global_root_range[0]),hi=Number(data.source_global_root_range[1]),count=Math.min(windowCount,hi-lo+1),xmin=hi-count+1,xmax=hi,W=1580,H=820,L=80,R=28,T=32,B=58,rows=[];for(const lv of ['L1','L0'])if(visible[lv])for(const s of data.levels[lv]||[])if(Number(s.root_end)>=xmin&&Number(s.root_start)<=xmax)rows.push([lv,s]);const pending=[];for(const lv of ['L1','L0'])for(const u of data.pending[lv]||[])if(Number(u.end_seg_idx)>=0)pending.push([lv,u]);const prices=[];for(const [,s] of rows)for(const v of [s.p1,s.p2,s.low,s.high])if(Number.isFinite(Number(v)))prices.push(Number(v));if(!prices.length){svg.append(el('text',{x:100,y:200,fill:'#e8f0f8','font-size':20},'无可绘制的 L0/L1'));return}let ymin=Math.min(...prices),ymax=Math.max(...prices),pad=(ymax-ymin)*.08||1;ymin-=pad;ymax+=pad;const x=r=>L+(r-xmin)/(Math.max(1,xmax-xmin+1))*(W-L-R),y=p=>T+(ymax-p)/(ymax-ymin)*(H-T-B);svg.append(el('rect',{x:0,y:0,width:W,height:H,fill:'#071521'}));for(let i=0;i<=7;i++){const p=ymin+(ymax-ymin)*i/7,yy=y(p);svg.append(el('line',{x1:L,y1:yy,x2:W-R,y2:yy,stroke:'#173047'}));svg.append(el('text',{x:8,y:yy+4,fill:'#7890a8','font-size':11},p.toFixed(2)))}for(const [lv,s] of rows){const line=el('line',{x1:x(Number(s.root_start)),y1:y(Number(s.p1)),x2:x(Number(s.root_end)+1),y2:y(Number(s.p2)),stroke:colors[lv],'stroke-width':widths[lv],opacity:lv==='L0'?.38:.9,'stroke-linecap':'round'});line.append(el('title',{},`${lv} ${s.idx} root ${s.root_start}-${s.root_end}`));svg.append(line)}for(const [lv,u] of pending){const roots=(u.source_root_l0_segment_indices||[]).map(Number);if(!roots.length)continue;const a=Math.min(...roots),b=Math.max(...roots)+1;svg.append(el('line',{x1:x(a),y1:y(Number(u.start_price)),x2:x(b),y2:y(Number(u.end_price)),stroke:'#ffd166','stroke-width':4,'stroke-dasharray':'8 6',opacity:.9}));}svg.append(el('text',{x:L,y:20,fill:'#91a8bc','font-size':12},`root ${xmin}-${xmax} · L0 ${data.level_counts.L0} · L1 ${data.level_counts.L1}`))}
document.querySelectorAll('[data-window]').forEach(b=>b.onclick=()=>{windowCount=Number(b.dataset.window);document.querySelectorAll('[data-window]').forEach(x=>x.classList.toggle('active',x===b));render()});document.querySelectorAll('[data-level]').forEach(c=>c.onchange=()=>{visible[c.dataset.level]=c.checked;render()});render();
</script></body></html>'''
    replacements = {
        "__L0_COUNT__": int(payload.get("input_l0_count") or 0),
        "__CUTOFF__": html.escape(str(source.get("requested_cutoff_utc") or "未记录")),
        "__LATEST__": html.escape(str(payload.get("latest_kline_time") or "未记录")),
        "__VALIDATION__": validation_text,
        "__VALIDATION_CLASS__": status_class,
        "__METRICS__": metric_html,
        "__SOURCE_KIND__": html.escape(str(source.get("kind") or "")),
        "__BROKER__": html.escape(str(source.get("broker_terminal") or "未记录")),
        "__SERVER__": html.escape(str(source.get("account_server") or "未记录")),
        "__RAW_PATH__": html.escape(str(source.get("raw_l0_path") or "")),
        "__RAW_SHA__": html.escape(str(source.get("raw_l0_sha256") or "")),
        "__KLINES_PATH__": html.escape(str(source.get("klines_path") or "")),
        "__KLINES_SHA__": html.escape(str(source.get("klines_sha256") or "")),
        "__ROOT_RANGE__": html.escape("-".join(str(v) for v in payload.get("source_global_root_range") or [])),
        "__TIME_RANGE__": html.escape(" → ".join(str(v) for v in time_range)),
        "__GAPS__": int(payload.get("continuity_gap_count") or 0),
        "__L1_ROOTS__": "是" if (payload.get("l1_contract") or {}).get("formal_source_roots_contiguous") else "否",
        "__L1_ROOT_CLASS__": "ok" if (payload.get("l1_contract") or {}).get("formal_source_roots_contiguous") else "bad",
        "__L1_DIRECTION__": int(stats.get("formal_l1_direction_mismatch_count") or 0),
        "__START3__": int(stats.get("L0_start_non_direction_extreme_3_count") or 0),
        "__START5__": int(stats.get("L0_start_non_direction_extreme_ge5_count") or 0),
        "__PENDING_DIRECTION__": int(stats.get("pending_direction_anomaly_count") or 0),
        "__MIDDLE_SEVERE__": int(stats.get("middle_severe_anomaly_count") or 0),
        "__PENDING_TABLE__": _pending_table(pending),
        "__PAYLOAD_PRETTY__": pretty,
        "__PAYLOAD__": embedded,
    }
    for key, value in replacements.items():
        template = template.replace(key, str(value))
    return template


def _load_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def analyze(
    raw_l0_path: Path,
    klines_path: Path,
    *,
    limit: int = DEFAULT_LIMIT,
    sync_manifest_path: Path | None = None,
    sync_config_path: Path | None = None,
    requested_cutoff_utc: str = "",
) -> dict[str, Any]:
    if limit <= 0:
        raise ValueError("limit must be positive")
    raw_payload = _load_json(raw_l0_path)
    all_rows = _normalize_raw_l0(raw_payload)
    if len(all_rows) < limit:
        raise ValueError(f"raw L0 contains only {len(all_rows)} segments, requested {limit}")
    selected = all_rows[-limit:]
    if not _times_monotonic(selected):
        raise RuntimeError("selected L0 timestamps are not monotonic")
    if _continuity_gaps(selected):
        raise RuntimeError("selected L0 endpoints are not continuous")
    klines_payload = _load_json(klines_path)
    klines = _rows(klines_payload, "rows")
    if not klines:
        raise RuntimeError("combined klines are empty")
    bundle = build_l0_to_l4_delivery(selected, symbol=SYMBOL, base_level=BASE_LEVEL)
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    if validation.get("passed") is not True:
        raise RuntimeError(
            "official sidepath contract failed: "
            + "; ".join(str(item) for item in validation.get("errors") or [])
        )
    sync_manifest = _load_json(sync_manifest_path) if sync_manifest_path else {}
    sync_config = _load_json(sync_config_path) if sync_config_path else {}
    if sync_manifest_path:
        sync_manifest["manifest_path"] = str(sync_manifest_path)
    if sync_config_path:
        sync_config["config_path"] = str(sync_config_path)
    payload = build_review_payload(
        bundle,
        raw_l0_path=raw_l0_path,
        klines_path=klines_path,
        full_raw_l0_count=len(all_rows),
        selected_rows=selected,
        klines=klines,
        contract_validation=validation,
        sync_manifest=sync_manifest,
        sync_config=sync_config,
        requested_cutoff_utc=requested_cutoff_utc,
    )
    return {
        "payload": payload,
        "bundle": bundle,
        "selected_input_l0": selected,
        "klines": klines,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-l0", type=Path, required=True)
    parser.add_argument("--klines", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--sync-manifest", type=Path)
    parser.add_argument("--sync-config", type=Path)
    parser.add_argument("--cutoff-utc", default="")
    args = parser.parse_args(argv)
    result = analyze(
        args.raw_l0,
        args.klines,
        limit=args.limit,
        sync_manifest_path=args.sync_manifest,
        sync_config_path=args.sync_config,
        requested_cutoff_utc=args.cutoff_utc,
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{SYMBOL}_{BASE_LEVEL}_last_{args.limit}_L0_L1_sidepath"
    report_path = args.output_dir / f"{stem}_review.json"
    html_path = args.output_dir / f"{stem}_review.html"
    report_path.write_text(json.dumps(result["payload"], ensure_ascii=False, indent=2), encoding="utf-8")
    html_path.write_text(build_review_html(result["payload"]), encoding="utf-8")
    summary = {
        "status": "ok",
        "html": str(html_path),
        "json": str(report_path),
        "input_l0_count": result["payload"]["input_l0_count"],
        "full_raw_l0_count": result["payload"]["full_raw_l0_count"],
        "level_counts": result["payload"]["level_counts"],
        "pending_counts": {level: len(result["payload"]["pending"][level]) for level in LEVELS},
        "anomaly_stats": result["payload"]["anomaly_stats"],
        "contract_passed": result["payload"]["contract_validation"].get("passed") is True,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0
