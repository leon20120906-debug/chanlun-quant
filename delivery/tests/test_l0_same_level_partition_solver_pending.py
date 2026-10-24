from __future__ import annotations

import pytest

from chan_recursive_engine.pipeline.l0_same_level_partition_solver import (
    PartitionRuleProfile,
    solve_partition_window,
)


def _factory(
    valid_blocks: set[tuple[int, int]],
    *,
    endpoint_score: int = 2,
    strict_score: int = 2,
):
    def build(start: int, length: int):
        if (start, length) not in valid_blocks:
            return None
        return {
            "start_offset": start,
            "end_offset": start + length - 1,
            "segment_count": length,
            "direction": "up" if start % 2 == 0 else "down",
            "favorable_move": 1.0,
            "endpoint_extreme_score": endpoint_score,
            "strict_endpoint_extreme_score": strict_score,
            "strict_endpoint_extreme_level": "both_strict" if strict_score >= 2 else "partial",
        }

    return build


def _profile(**overrides) -> PartitionRuleProfile:
    values = {
        "name": "solver_pending_test",
        "allowed_block_lengths": (3,),
    }
    values.update(overrides)
    return PartitionRuleProfile(**values)


def test_default_profile_accepts_a_fifteen_segment_candidate() -> None:
    calls: list[tuple[int, int]] = []

    def factory(start: int, length: int):
        calls.append((start, length))
        if start != 0 or length != 15:
            return None
        return {
            "start_offset": 0,
            "end_offset": 14,
            "segment_count": 15,
            "direction": "up",
            "favorable_move": 1.0,
        }

    decision = solve_partition_window(
        range(15),
        candidate_factory=factory,
        profile=PartitionRuleProfile(name="default_length_test"),
    )

    assert decision is not None
    assert [row["segment_count"] for row in decision.blocks] == [15]
    assert {length for _, length in calls} == set(range(3, 16, 2))


def test_explicit_allowed_lengths_still_reject_fifteen_segment_candidate() -> None:
    def factory(start: int, length: int):
        if start == 0 and length == 15:
            return {
                "start_offset": 0,
                "end_offset": 14,
                "segment_count": 15,
                "direction": "up",
                "favorable_move": 1.0,
            }
        return None

    decision = solve_partition_window(
        range(15),
        candidate_factory=factory,
        profile=PartitionRuleProfile(
            name="explicit_length_test",
            allowed_block_lengths=(3, 5, 7),
        ),
    )

    assert decision is None


def test_default_length_normalization_filters_below_minimum_and_even_lengths() -> None:
    calls: list[tuple[int, int]] = []

    def factory(start: int, length: int):
        calls.append((start, length))
        return None

    decision = solve_partition_window(
        range(15),
        candidate_factory=factory,
        profile=PartitionRuleProfile(name="length_filter_test"),
    )

    assert decision is None
    assert {length for _, length in calls} == set(range(3, 16, 2))
    assert all(length >= 3 and length % 2 == 1 for _, length in calls)


def test_absent_reference_partition_does_not_bias_toward_fewer_blocks() -> None:
    def factory(start: int, length: int):
        if (start, length) not in {(0, 9), (0, 3), (3, 3), (6, 3)}:
            return None
        return {
            "start_offset": start,
            "end_offset": start + length - 1,
            "segment_count": length,
            "direction": "up" if start in {0, 6} else "down",
            "favorable_move": 1.0 if length == 9 else 10.0,
            "endpoint_extreme_score": 2,
            "strict_endpoint_extreme_score": 2,
            "strict_endpoint_extreme_level": "both_strict",
        }

    decision = solve_partition_window(
        range(9),
        candidate_factory=factory,
        profile=PartitionRuleProfile(
            name="no_reference_regression",
            allowed_block_lengths=(3, 9),
            long_walk_min_segments=99,
        ),
    )

    assert decision is not None
    assert [row["segment_count"] for row in decision.blocks] == [3, 3, 3]
    assert decision.changed_cut_count == 0


def test_right_boundary_pending_is_disabled_by_default() -> None:
    decision = solve_partition_window(
        range(4),
        candidate_factory=_factory({(0, 3)}),
        profile=_profile(),
    )

    assert decision is None


def test_allows_one_segment_only_at_right_boundary() -> None:
    decision = solve_partition_window(
        range(4),
        candidate_factory=_factory({(0, 3)}),
        profile=_profile(
            allow_right_boundary_pending=True,
            allowed_right_pending_lengths=(1,),
        ),
    )

    assert decision is not None
    assert [row["start_offset"] for row in decision.blocks] == [0]
    assert decision.right_boundary_pending_count == 1


def test_does_not_allow_pending_inside_the_window() -> None:
    decision = solve_partition_window(
        range(7),
        candidate_factory=_factory({(0, 3), (4, 3)}),
        profile=_profile(
            allow_right_boundary_pending=True,
            allowed_right_pending_lengths=(1,),
        ),
    )

    assert decision is None


@pytest.mark.parametrize(
    ("endpoint_score", "strict_score", "min_endpoint", "min_strict", "expected"),
    [
        (1, 2, 2, 0, False),
        (2, 1, 0, 2, False),
        (2, 1, 2, 1, True),
    ],
)
def test_pre_pending_block_must_meet_endpoint_thresholds(
    endpoint_score: int,
    strict_score: int,
    min_endpoint: int,
    min_strict: int,
    expected: bool,
) -> None:
    decision = solve_partition_window(
        range(4),
        candidate_factory=_factory(
            {(0, 3)},
            endpoint_score=endpoint_score,
            strict_score=strict_score,
        ),
        profile=_profile(
            allow_right_boundary_pending=True,
            allowed_right_pending_lengths=(1,),
            pre_pending_min_endpoint_extreme_score=min_endpoint,
            pre_pending_min_strict_endpoint_score=min_strict,
        ),
    )

    assert (decision is not None) is expected


def test_iterative_solver_supports_right_boundary_pending() -> None:
    segment_count = 1801
    valid_blocks = {(offset, 3) for offset in range(0, 1800, 3)}

    decision = solve_partition_window(
        range(segment_count),
        candidate_factory=_factory(valid_blocks),
        profile=_profile(
            allow_right_boundary_pending=True,
            allowed_right_pending_lengths=(1,),
        ),
    )

    assert decision is not None
    assert len(decision.blocks) == 600
    assert decision.right_boundary_pending_count == 1


def test_required_pending_prefers_shortest_pending_over_stronger_score() -> None:
    def factory(start: int, length: int):
        if start != 0 or length not in {3, 5}:
            return None
        # The longer candidate leaves the shorter pending suffix.  The
        # three-segment candidate intentionally has stronger evidence so a
        # score-only comparator would choose the longer pending suffix.
        return {
            "start_offset": 0,
            "end_offset": length - 1,
            "segment_count": length,
            "direction": "up",
            "favorable_move": 100.0 if length == 3 else 1.0,
            "endpoint_extreme_score": 2,
            "strict_endpoint_extreme_score": 2,
            "strict_endpoint_extreme_level": "both_strict",
            "pivot_window_count": 100 if length == 3 else 1,
        }

    decision = solve_partition_window(
        range(6),
        candidate_factory=factory,
        profile=_profile(
            allowed_block_lengths=(3, 5),
            allow_right_boundary_pending=True,
            require_right_boundary_pending=True,
            allowed_right_pending_lengths=(1, 3),
        ),
    )

    assert decision is not None
    assert decision.right_boundary_pending_count == 1
    assert decision.blocks[0]["segment_count"] == 5


def test_required_pending_rejects_full_cover_while_default_allows_it() -> None:
    full_cover = _factory({(0, 3)})
    required = solve_partition_window(
        range(3),
        candidate_factory=full_cover,
        profile=_profile(require_right_boundary_pending=True),
    )
    default = solve_partition_window(
        range(3),
        candidate_factory=full_cover,
        profile=_profile(),
    )

    assert required is None
    assert default is not None
    assert default.right_boundary_pending_count == 0
