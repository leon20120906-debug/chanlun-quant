from __future__ import annotations

import importlib.util
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "scripts" / "analyze_movement_proxy_evidence.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("analyze_movement_proxy_evidence", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _event(event_id: str, code: str, statuses: list[tuple[str, str, str]]) -> dict:
    return {
        "event_id": event_id,
        "bsp_code": code,
        "event_time": "2026-01-01 00:01:00",
        "semantic_mapping": {
            "status": "engineering_only",
            "claims_original_text_equivalence": False,
            "target_legs_all_official_proxy_qualified": all(
                status == "QUALIFIED_PROXY" for _, status, _ in statuses
            ),
            "legs": [
                {
                    "role": role,
                    "movement_proxy_qualification": {
                        "status": status,
                        "proxy_type": proxy_type,
                        "direct_child_count": 5,
                        "confirmed_child_center_count": 1 if status == "QUALIFIED_PROXY" else 0,
                        "leave_qualified_child_center_count": 0,
                        "reasons": [] if status == "QUALIFIED_PROXY" else ["confirmed_child_center_missing"],
                    },
                }
                for role, status, proxy_type in statuses
            ],
        },
    }


def test_summarizes_hypothetical_proxy_gate_without_claiming_original_equivalence():
    module = _load_module()
    snapshots = [
        {
            "clock": {"as_of_bar_close_time": "2026-01-01 00:02:00"},
            "events": [
                _event(
                    "formal-1",
                    "3B",
                    [
                        ("departure_leg", "QUALIFIED_PROXY", "range"),
                        ("first_return_leg", "UNQUALIFIED", ""),
                    ],
                ),
                _event(
                    "formal-2",
                    "3S",
                    [
                        ("departure_leg", "QUALIFIED_PROXY", "range"),
                        ("first_return_leg", "QUALIFIED_PROXY", "range"),
                    ],
                ),
            ],
        }
    ]

    report = module.analyze_snapshots(snapshots)

    assert report["claims_original_text_equivalence"] is False
    assert report["counts"]["events"] == 2
    assert report["counts"]["all_legs_proxy_qualified"] == 1
    assert report["counts"]["hypothetical_hard_gate_blocked"] == 1
    assert report["by_layer"]["formal"]["all_legs_proxy_qualified"] == 1
    assert report["unqualified_reason_counts"] == {
        "confirmed_child_center_missing": 1
    }
    markdown = module.render_markdown(report)
    assert "只读审计" in markdown
    assert "3S" in markdown
