from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Summarize read-only official movement-proxy evidence in a prefix replay."""

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence


def _rows(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(
        value, (str, bytes, bytearray)
    ):
        return []
    return [dict(row) for row in value if isinstance(row, Mapping)]


def _event_row(event: Mapping[str, Any], *, layer: str) -> dict[str, Any] | None:
    semantic = event.get("semantic_mapping")
    if not isinstance(semantic, Mapping):
        return None
    legs: list[dict[str, Any]] = []
    for leg in _rows(semantic.get("legs")):
        qualification = leg.get("movement_proxy_qualification")
        if not isinstance(qualification, Mapping):
            continue
        legs.append(
            {
                "role": str(leg.get("role") or ""),
                "status": str(qualification.get("status") or ""),
                "proxy_type": str(qualification.get("proxy_type") or ""),
                "direct_child_count": int(
                    qualification.get("direct_child_count") or 0
                ),
                "confirmed_child_center_count": int(
                    qualification.get("confirmed_child_center_count") or 0
                ),
                "leave_qualified_child_center_count": int(
                    qualification.get("leave_qualified_child_center_count") or 0
                ),
                "reasons": [
                    str(reason) for reason in (qualification.get("reasons") or [])
                ],
            }
        )
    if not legs:
        return None
    return {
        "layer": layer,
        "event_id": str(event.get("event_id") or ""),
        "code": str(
            event.get("bsp_code")
            or event.get("display_code")
            or ""
        ),
        "event_time": str(event.get("event_time") or ""),
        "all_legs_proxy_qualified": bool(legs)
        and all(leg["status"] == "QUALIFIED_PROXY" for leg in legs),
        "claims_original_text_equivalence": False,
        "legs": legs,
    }


def analyze_snapshots(snapshots: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    rows = [dict(snapshot) for snapshot in snapshots if isinstance(snapshot, Mapping)]
    if not rows:
        raise ValueError("prefix review snapshots are empty")
    latest = rows[-1]
    events: list[dict[str, Any]] = []
    for event in _rows(latest.get("events")):
        row = _event_row(event, layer="formal")
        if row is not None:
            events.append(row)
    identities = [
        (event["layer"], event["event_id"], event["code"], event["event_time"])
        for event in events
    ]
    if len(identities) != len(set(identities)):
        raise ValueError("duplicate movement-proxy event identity in latest snapshot")

    reason_counts: Counter[str] = Counter()
    proxy_leg_counts: Counter[str] = Counter()
    for event in events:
        for leg in event["legs"]:
            if leg["status"] == "QUALIFIED_PROXY":
                proxy_leg_counts[leg["proxy_type"] or "unspecified"] += 1
            else:
                reason_counts.update(leg["reasons"])

    all_qualified = sum(event["all_legs_proxy_qualified"] for event in events)
    by_layer: dict[str, dict[str, int]] = {}
    for layer in ("formal",):
        layer_events = [event for event in events if event["layer"] == layer]
        layer_qualified = sum(
            event["all_legs_proxy_qualified"] for event in layer_events
        )
        by_layer[layer] = {
            "events": len(layer_events),
            "all_legs_proxy_qualified": layer_qualified,
            "hypothetical_hard_gate_blocked": len(layer_events) - layer_qualified,
        }
    return {
        "schema_version": "chan_bsp_movement_proxy_audit_v1",
        "status": "complete",
        "audit_mode": "read_only_does_not_change_formal_trigger",
        "as_of_bar_close_time": str(
            dict(latest.get("clock") or {}).get("as_of_bar_close_time") or ""
        ),
        "claims_original_text_equivalence": False,
        "counts": {
            "events": len(events),
            "all_legs_proxy_qualified": all_qualified,
            "hypothetical_hard_gate_blocked": len(events) - all_qualified,
        },
        "by_layer": by_layer,
        "qualified_leg_proxy_type_counts": dict(sorted(proxy_leg_counts.items())),
        "unqualified_reason_counts": dict(sorted(reason_counts.items())),
        "events": events,
    }


def render_markdown(report: Mapping[str, Any]) -> str:
    counts = dict(report.get("counts") or {})
    lines = [
        "# Official逐腿走势代理资格审计",
        "",
        "- 性质：**只读审计，不改变正式触发**。",
        "- 语义边界：只证明official工程结构代理资格，不证明等价于缠论原文完整次级别走势类型。",
        f"- 截止：`{report.get('as_of_bar_close_time') or ''}`",
        (
            f"- 事件：{counts.get('events', 0)}；全腿通过："
            f"{counts.get('all_legs_proxy_qualified', 0)}；若硬门控将阻断："
            f"{counts.get('hypothetical_hard_gate_blocked', 0)}。"
        ),
        "",
        "|层|类型|结构时间|全腿通过|逐腿证据|",
        "|---|---|---|---|---|",
    ]
    for event in report.get("events") or []:
        leg_details: list[str] = []
        for leg in event.get("legs") or []:
            if leg.get("status") == "QUALIFIED_PROXY":
                outcome = str(leg.get("proxy_type") or "proxy")
            else:
                outcome = "UNQUALIFIED:" + ",".join(leg.get("reasons") or [])
            leg_details.append(
                f"{leg.get('role')}={outcome}"
                f"(child={leg.get('direct_child_count')},"
                f"center={leg.get('confirmed_child_center_count')})"
            )
        lines.append(
            f"|{event.get('layer')}|{event.get('code')}|{event.get('event_time')}|"
            f"{'是' if event.get('all_legs_proxy_qualified') else '否'}|"
            f"{'<br>'.join(leg_details)}|"
        )
    lines.extend(
        [
            "",
            "## 不合格原因统计",
            "",
        ]
    )
    reasons = dict(report.get("unqualified_reason_counts") or {})
    if reasons:
        lines.extend(f"- `{reason}`：{count}" for reason, count in reasons.items())
    else:
        lines.append("- 无。")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review_snapshots", type=Path)
    parser.add_argument("--json-output", type=Path)
    parser.add_argument("--markdown-output", type=Path)
    args = parser.parse_args()
    snapshots = json.loads(
        args.review_snapshots.read_text(encoding="utf-8-sig")
    )
    report = analyze_snapshots(snapshots)
    json_text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json_output:
        args.json_output.parent.mkdir(parents=True, exist_ok=True)
        args.json_output.write_text(json_text, encoding="utf-8")
    if args.markdown_output:
        args.markdown_output.parent.mkdir(parents=True, exist_ok=True)
        args.markdown_output.write_text(render_markdown(report), encoding="utf-8")
    print(json_text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
