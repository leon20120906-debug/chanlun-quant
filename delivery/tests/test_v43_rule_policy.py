from __future__ import annotations

from chan_recursive_engine.pipeline.l0_rule_policy import (
    CompletionPriority,
    RootedCompletionPriority,
    prefer_legal_path_entries,
    resolve_endpoint_rule_profile,
    select_completion_witness,
)


def _witness(confirm_idx: int, channel: str) -> dict[str, object]:
    return {
        "confirmation_effective_seg_idx": confirm_idx,
        "confirmation_channel": channel,
    }


def _entry(
    *, end: int, direction: str, kind: str, score: tuple[object, ...]
) -> tuple[object, ...]:
    return ({"end_offset": end - 1}, end, kind == "complete", direction, kind, score, None)


def test_v43_completion_selection_keeps_earliest_confirmation_and_legacy_rank() -> None:
    options = [
        (CompletionPriority.PRIMARY, _witness(87, "primary")),
        (
            CompletionPriority.DIRECT_REVERSE_THIRD_BSP,
            _witness(83, "direct_bsp"),
        ),
    ]

    assert select_completion_witness(
        options, earliest_confirmation=True
    )["confirmation_channel"] == "direct_bsp"
    assert select_completion_witness(
        options, earliest_confirmation=False
    )["confirmation_channel"] == "primary"

    rooted = [
        (RootedCompletionPriority.IMMEDIATE, _witness(91, "immediate")),
        (RootedCompletionPriority.SUCCESSOR_CHAIN, _witness(85, "chain")),
    ]
    assert select_completion_witness(
        rooted, earliest_confirmation=True
    )["confirmation_channel"] == "chain"


def test_v43_path_preference_preserves_whole_live_then_directional_extreme() -> None:
    formed = _entry(
        end=9, direction="up", kind="formed_live", score=(-1, 1, 0, (), 0, 0)
    )
    early = _entry(
        end=3, direction="up", kind="complete", score=(-1, 2, 0, (), 0, 0)
    )
    far = _entry(
        end=5, direction="up", kind="complete", score=(-1, 2, 0, (), 0, 0)
    )

    whole = prefer_legal_path_entries(
        [early, formed],
        terminal_p2_by_end={3: 12.0, 9: 15.0},
        extreme_first_completed_cut=True,
        origin_priority=True,
        prefer_long_forming_tail=True,
        structure_domain_reaches_physical_tail=True,
        v35_terminal_start_priority=False,
        epsilon=1e-10,
    )
    assert whole.entries == (formed,)
    assert whole.whole_formed_live_priority_state_count == 1

    extreme = prefer_legal_path_entries(
        [early, far],
        terminal_p2_by_end={3: 12.0, 5: 14.0},
        extreme_first_completed_cut=True,
        origin_priority=True,
        prefer_long_forming_tail=True,
        structure_domain_reaches_physical_tail=True,
        v35_terminal_start_priority=False,
        epsilon=1e-10,
    )
    assert extreme.entries == (far,)
    assert extreme.dominated_early_cut_count == 1
    assert extreme.extreme_first_comparison_state_count == 1


def test_resolved_profile_keeps_strict_and_legacy_paths_separate() -> None:
    legacy = resolve_endpoint_rule_profile("legacy_compatible")
    strict = resolve_endpoint_rule_profile("strict")

    assert legacy.allow_reverse_third_bsp_completion is True
    assert legacy.prefer_long_forming_tail is True
    assert legacy.preserve_non_extreme_front_members is True
    assert strict.allow_reverse_third_bsp_completion is False
    assert strict.prefer_long_forming_tail is False
    assert strict.require_strict_endpoints is True
