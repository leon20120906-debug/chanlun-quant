"""Describe shadow gates without giving the audit any signal authority."""

from __future__ import annotations


# A source contract failure is a separate outcome: it does not prove that a
# market structure is illegal. A known, current violation is recorded as such.
_HARD = {
    "authoritative_l0_owner_hard_failure",
    "authoritative_l0_owner_blocked",
    "authoritative_quality_gate_blocked",
    "center_segment_count_gte_9",
    "center_dd_gg_overlap",
    "later_center_overlaps_initial_extreme_segment",
    "selected_core_identity_changed",
    "return_touched_or_crossed_fixed_boundary",
    "current_extreme_broken_after_endpoint",
    "main_origin_not_directional_extreme",
    "open_role_prefix_hard_failure",
    "mandatory_ending_event_in_observed_main",
    "lower_confirmation_state_reversed",
    "lower_owner_geometry_not_contiguous_alternating",
    "lower_owner_indices_not_contiguous",
    "lower_roots_not_exact",
    "native_stroke_chain_not_contiguous",
}
_PENDING = {
    "lower_movement_not_yet_structural",
    "lower_role_not_qualified",
    "center_member_not_confirmed",
    "upper_source_not_confirmed_prefix",
    "native_terminal_local_structure_insufficient",
    "lower_terminal_not_visible_extreme",
    "C_visible_extreme_not_terminal",
    "lower_terminal_direction_not_owner",
    "insufficient_confirmed_structure",
    "no_legal_center",
    "first_departure_or_adjacent_return_missing",
    "forming_leg_not_parent_direction",
    "third_departure_or_direction_invalid",
    "centers_not_separated_in_direction",
    "center_zero_axis_pullback_not_passed",
    "A_directional_area_nonpositive",
    "C_not_beyond_A_or_envelope",
}
_STAGE_CHECK = {
    "evidence_contract": "predictive_observation_view.build_observation_view",
    "upper_roles": "predictive_observation_view._parse",
    "forming_L1_leg": "predictive_observation_view._forming_leg",
    "full_visible_roles": "predictive_observation_view._parse",
    "divergence": "predictive_observation_view.build_observation_view",
    "third_class": "third_class_watch_evidence.build_third_watch_from_source",
}


def annotate_view(view):
    """Retain the producing function and the meaning of every failed test."""
    for evaluation in view["evaluations"]:
        stage = evaluation["stage"]
        evaluation.setdefault("checked_by", _STAGE_CHECK.get(stage, stage))
        checks = []
        for reason in evaluation.get("reasons", []):
            short = reason.removeprefix("lower:").removeprefix("protected:")
            if stage == "third_class" and evaluation.get("evidence_category"):
                category = evaluation["evidence_category"]
            elif short in _HARD:
                category = "hard_rule_violation"
            elif short in _PENDING:
                category = "prerequisite_unmet"
            else:
                category = "evidence_unproven"
            checks.append({"condition": reason, "category": category})
        if checks:
            evaluation.setdefault("failed_checks", checks)
    return view
