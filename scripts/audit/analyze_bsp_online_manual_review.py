from __future__ import annotations

if __name__ == "__main__":
    raise SystemExit("历史买卖点和旧版分析入口已停用。当前分析请使用 V70。")

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Fail-closed metrics for exported online BSP human review JSON."""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping


ALLOWED_VERDICTS = {"match", "false_positive", "future_function", "wrong_time"}


def _minutes(start: Any, end: Any) -> float | None:
    if not start or not end:
        return None
    try:
        left = datetime.strptime(str(start)[:19].replace(".", "-"), "%Y-%m-%d %H:%M:%S")
        right = datetime.strptime(str(end)[:19].replace(".", "-"), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return round((right - left).total_seconds() / 60.0, 6)


def analyze(payload: Mapping[str, Any]) -> dict[str, Any]:
    if payload.get("schema_version") != "chan_bsp_online_manual_review_v1":
        raise ValueError("unsupported online manual review schema")
    events = [dict(row) for row in (payload.get("machine_events") or []) if isinstance(row, Mapping)]
    annotations = dict(payload.get("annotations") or {})
    missed = [dict(row) for row in (payload.get("missed_events") or []) if isinstance(row, Mapping)]
    verdicts: list[str] = []
    for index in range(len(events)):
        annotation = annotations.get(str(index), {})
        verdict = str(dict(annotation).get("verdict") or "")
        if verdict not in ALLOWED_VERDICTS:
            raise ValueError(f"incomplete or invalid annotation at machine event {index}")
        verdicts.append(verdict)
    true_positive = verdicts.count("match")
    false_positive = verdicts.count("false_positive")
    future_function = verdicts.count("future_function")
    wrong_time = verdicts.count("wrong_time")
    false_negative = len(missed)
    precision_denominator = true_positive + false_positive + future_function + wrong_time
    recall_denominator = true_positive + false_negative
    latencies = []
    for event in events:
        decision_time = event.get("signal_time") or event.get("ready_time")
        latencies.append(
            {
                "signal_id": str(
                    event.get("signal_id")
                    or event.get("event_id")
                    or ""
                ),
                "bsp_code": str(
                    event.get("bsp_code")
                    or event.get("display_code")
                    or ""
                ),
                "readiness_basis": str(event.get("readiness_basis") or ""),
                "anchor_to_first_seen_minutes": _minutes(
                    event.get("anchor_time"), event.get("first_seen_time")
                ),
                "first_seen_to_evidence_minutes": _minutes(
                    event.get("first_seen_time"), event.get("evidence_complete_time")
                ),
                "evidence_to_signal_minutes": _minutes(
                    event.get("evidence_complete_time"), decision_time
                ),
                "anchor_to_signal_minutes": _minutes(
                    event.get("anchor_time"), decision_time
                ),
            }
        )
    return {
        "schema_version": "chan_bsp_online_manual_analysis_v1",
        "status": "complete",
        "counts": {
            "machine_events": len(events),
            "reviewed": len(verdicts),
            "true_positive": true_positive,
            "false_positive": false_positive,
            "false_negative": false_negative,
            "future_function": future_function,
            "wrong_time": wrong_time,
        },
        "precision": round(true_positive / precision_denominator, 6)
        if precision_denominator
        else None,
        "recall": round(true_positive / recall_denominator, 6)
        if recall_denominator
        else None,
        "latencies": latencies,
        "missed_events": missed,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("review", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        payload = json.loads(args.review.read_text(encoding="utf-8"))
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
