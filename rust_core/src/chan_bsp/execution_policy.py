"""Fail-closed boundary between BSP timing audit and order execution."""
from __future__ import annotations

from typing import Any, Mapping


def current_execution_policy() -> dict[str, Any]:
    """Expose the current non-executable acceptance policy."""
    return {
        "status": "BLOCKED",
        "human_acceptance_status": "PENDING",
        "semantic_equivalence_status": "UNPROVEN",
        "local_audit_allowed": True,
        "ea_export_allowed": False,
        "reasons": [
            "human_acceptance_not_recorded",
            "original_text_entity_equivalence_unproven",
        ],
    }


def event_execution_authorization(event: Mapping[str, Any]) -> dict[str, Any]:
    """Keep causal timing audit available while order export stays blocked."""
    mapping = dict(event.get("semantic_mapping") or {})
    reasons = ["human_acceptance_not_recorded"]
    if (
        str(mapping.get("status") or "") != "original_text_equivalent"
        or mapping.get("claims_original_text_equivalence") is not True
    ):
        reasons.append("original_text_entity_equivalence_unproven")
    return {
        "status": "BLOCKED",
        "local_audit_allowed": True,
        "ea_export_allowed": False,
        "reasons": reasons,
    }


def ea_export_authorized(
    payload: Mapping[str, Any],
    event: Mapping[str, Any],
) -> bool:
    """Require every approval layer; missing fields always fail closed."""
    policy = dict(payload.get("execution_policy") or {})
    authorization = dict(event.get("execution_authorization") or {})
    semantics = dict(event.get("semantic_mapping") or {})
    return bool(
        str(policy.get("status") or "") == "APPROVED"
        and str(policy.get("human_acceptance_status") or "") == "APPROVED"
        and str(policy.get("semantic_equivalence_status") or "") == "PROVEN"
        and policy.get("ea_export_allowed") is True
        and str(authorization.get("status") or "") == "APPROVED"
        and authorization.get("ea_export_allowed") is True
        and str(semantics.get("status") or "") == "original_text_equivalent"
        and semantics.get("claims_original_text_equivalence") is True
    )


__all__ = [
    "current_execution_policy",
    "ea_export_authorized",
    "event_execution_authorization",
]
