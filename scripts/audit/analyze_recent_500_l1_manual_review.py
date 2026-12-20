from __future__ import annotations

if __name__ == "__main__":
    raise SystemExit("历史买卖点和旧版分析入口已停用。当前分析请使用 V70。")

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Analyze the recent-500 formal L1 BSP manual-review export."""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence


SCHEMA_VERSION = "recent500_l1_manual_review_v2"
DECIDED_VERDICTS = {
    "match",
    "wrong_type",
    "false_positive",
    "wrong_time",
    "future_function",
}


def _ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 6) if denominator else None


def _rows(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    return [dict(row) for row in value if isinstance(row, Mapping)]


def analyze(payload: Mapping[str, Any]) -> dict[str, Any]:
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"unsupported schema_version: {payload.get('schema_version')!r}")
    formal = _rows(payload.get("verdicts"))
    rows = [("formal", row) for row in formal]
    source = dict(payload.get("source") or {})
    expected_formal = list(source.get("events") or [])
    if len(formal) != len(expected_formal):
        raise ValueError("incomplete review: exported rows do not match source bindings")
    signatures = [(kind, str(row.get("event_id") or "")) for kind, row in rows]
    if any(not event_id for _, event_id in signatures) or len(signatures) != len(
        set(signatures)
    ):
        raise ValueError("incomplete review: event identity missing or duplicated")
    undecided = [
        f"{kind}:{row.get('event_id') or 'UNKNOWN'}:{row.get('verdict') or 'blank'}"
        for kind, row in rows
        if str(row.get("verdict") or "") not in DECIDED_VERDICTS
    ]
    if undecided:
        raise ValueError("incomplete review: " + ", ".join(undecided))

    verdict_counts = Counter(str(row["verdict"]) for _, row in rows)
    missed_points = [
        line.strip()
        for line in str(payload.get("missed_points_raw") or "").splitlines()
        if line.strip()
    ]
    position_tp = verdict_counts["match"] + verdict_counts["wrong_type"]
    machine_count = len(rows)
    false_negative = len(missed_points)
    return {
        "schema_version": "recent500_l1_manual_analysis_v1",
        "status": "complete",
        "reviewer": str(payload.get("reviewer") or ""),
        "source": source,
        "counts": {
            "machine_events": machine_count,
            "formal_events": len(formal),
            "reviewed": machine_count,
            "match": verdict_counts["match"],
            "wrong_type": verdict_counts["wrong_type"],
            "false_positive": verdict_counts["false_positive"],
            "wrong_time": verdict_counts["wrong_time"],
            "future_function": verdict_counts["future_function"],
            "false_negative": false_negative,
        },
        "position_agreement": {
            "tp": position_tp,
            "fp_or_timing_or_future": machine_count - position_tp,
            "fn": false_negative,
            "precision": _ratio(position_tp, machine_count),
            "recall": _ratio(position_tp, position_tp + false_negative),
        },
        "exact_type_agreement": {
            "tp": verdict_counts["match"],
            "wrong_type": verdict_counts["wrong_type"],
            "precision": _ratio(verdict_counts["match"], machine_count),
            "recall": _ratio(
                verdict_counts["match"],
                verdict_counts["match"]
                + verdict_counts["wrong_type"]
                + false_negative,
            ),
        },
        "by_layer": {
            kind: dict(
                sorted(
                    Counter(
                        str(row["verdict"])
                        for row_kind, row in rows
                        if row_kind == kind
                    ).items()
                )
            )
            for kind in ("formal",)
        },
        "missed_points": missed_points,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        payload = json.loads(args.review.read_text(encoding="utf-8-sig"))
        result = analyze(payload)
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        print(f"incomplete review: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0
