"""Shared mapping from one prefix's structural event to an online setup state."""
from __future__ import annotations

from typing import Any, Mapping


def _formal_publish_contract_satisfied(event: Mapping[str, Any]) -> bool:
    """Keep research/prospective payloads physically outside READY_NOW."""
    actionability = dict(event.get("actionability") or {})
    trigger = dict(event.get("trigger") or {})
    delivery = dict(event.get("delivery") or {})
    execution_authorization = dict(event.get("execution_authorization") or {})
    return bool(
        str(event.get("schema_version") or "") == "chan_bsp_event_v1"
        and str(event.get("_online_source_lane") or "") == "formal_events"
        and event.get("is_prospective") is not True
        and event.get("formal_bsp") is not False
        and str(event.get("research_layer") or "") == ""
        and str(actionability.get("status") or "") != "RESEARCH_ONLY"
        and execution_authorization.get("local_audit_allowed") is True
        and str(trigger.get("status") or "") == "TRIGGERED"
        and str(delivery.get("status") or "") != "BLOCKED"
    )


def observe_event_state(event: Mapping[str, Any]) -> str:
    locator = dict(event.get("locator_confirmation") or {})
    analysis_state = str(event.get("analysis_state") or event.get("state") or "")
    if analysis_state == "INVALIDATED":
        return "CANCELLED"
    if (
        analysis_state == "TRIGGERED"
        and _formal_publish_contract_satisfied(event)
        and str(locator.get("status") or "") == "CONFIRMED"
        and locator.get("is_current_snapshot_tail") is True
        and str(dict(event.get("readiness") or {}).get("status") or "")
        == "NESTING_CONFIRMED"
    ):
        return "READY_NOW"
    if str(dict(event.get("readiness") or {}).get("status") or "") == "NESTING_SCOPE_READY":
        return "WAIT_L0_CONFIRM"
    return "WATCH_L1"


__all__ = ["observe_event_state"]
