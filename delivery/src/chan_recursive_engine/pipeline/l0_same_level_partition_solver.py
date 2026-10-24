"""L0 同级别走势的统一窗口分段求解器。

本模块不负责发现中枢、A 类升级或 GG/DD 重叠；这些属于前置结构事实。
它只在一个已经确定的连续 L0 seg 窗口中，根据统一规则选择最终分段。

设计目标：把残段吸收、端点极值调整、前向一组重组等“如何重切”的
逻辑收敛为同一个 DP 求解器，而不是继续增加新的专用补丁函数。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence


CandidateFactory = Callable[[int, int], Mapping[str, Any] | None]


@dataclass(frozen=True)
class PartitionRuleProfile:
    """一个窗口的可执行分段规则。

    前置阶段只负责决定要处理哪个窗口；本配置决定该窗口允许什么样的
    最终 simple walk。所有规则先作为硬约束过滤，再按 score 选优。
    """

    name: str
    # Empty means every length up to the current solve window.  L0 has no
    # artificial 3/5/7/9/11/13 upper bound; callers that need a legacy cap
    # provide an explicit tuple (the ordinary endpoint path does so).
    allowed_block_lengths: tuple[int, ...] = ()
    min_segments: int = 3
    odd_only: bool = True
    require_direction_alternation: bool = True
    max_output_blocks: int | None = None
    long_walk_min_segments: int = 5
    require_strict_long_endpoints: bool = False
    allow_first_segment_full_range_terminal_exception: bool = False
    allow_last_segment_full_range_initial_exception: bool = False
    require_positive_favorable_move: bool = True
    # Optional, solver-level handling for an incomplete physical right edge.
    # Disabled by default so all existing callers retain exact full-cover
    # behavior until they opt in explicitly.
    allow_right_boundary_pending: bool = False
    # Stronger boundary mode used by the final-tail repair: a result must
    # leave a positive suffix pending.  This is deliberately separate from
    # ``allow_right_boundary_pending`` so existing callers that merely allow
    # a pending suffix keep their full-cover preference unchanged.
    require_right_boundary_pending: bool = False
    allowed_right_pending_lengths: tuple[int, ...] = ()
    pre_pending_min_endpoint_extreme_score: int = 0
    pre_pending_min_strict_endpoint_score: int = 0
    # 评分只在全部硬约束通过后使用，字段顺序即优先级。
    prefer_fewer_blocks: bool = True
    prefer_strict_endpoints: bool = True
    prefer_pivot_count: bool = True
    prefer_favorable_move: bool = True
    # 迁移期允许复现已验收求解器的词典序评分；新规则不再新增专用 DP。
    scoring_mode: str = "default"
    # Optional V8 reference partition.  Values are global ``seg`` indices at
    # which the reference partition has a cut (the right hand segment of a
    # block).  The reference objective is deliberately opt-in so callers that
    # do not have an immutable baseline retain the historical score ordering.
    reference_cut_indices: tuple[int, ...] = ()
    # A caller may freeze a known clean subset of the reference cuts.  An empty
    # value leaves all reference cuts as objective terms (so an unavoidable
    # dirty cut can still be changed); final-walk repair supplies the clean
    # subset explicitly after its hard-dirty seed pass.
    preserved_cut_indices: tuple[int, ...] | None = None


@dataclass(frozen=True)
class CandidateAssessment:
    """单个候选块的合法性与端点状态。"""

    valid: bool
    endpoint_status: str
    strict_endpoint_score: int
    score: tuple[int, int, int, int]
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class PartitionDecision:
    """统一求解器的可审计输出。"""

    profile_name: str
    blocks: tuple[dict[str, Any], ...]
    block_endpoint_statuses: tuple[str, ...]
    score: tuple[int, ...]
    source_segment_count: int
    right_boundary_pending_count: int = 0
    reasons: tuple[str, ...] = ()
    reference_cut_indices: tuple[int, ...] = ()
    preserved_cut_indices: tuple[int, ...] = ()
    deleted_cut_indices: tuple[int, ...] = ()
    added_cut_indices: tuple[int, ...] = ()
    changed_cut_count: int = 0


def _direction(candidate: Mapping[str, Any]) -> str:
    return str(candidate.get("direction") or "")


def _segment_count(candidate: Mapping[str, Any]) -> int:
    return int(candidate.get("segment_count") or 0)


def _favorable_move(candidate: Mapping[str, Any]) -> float:
    return float(candidate.get("favorable_move") or 0.0)


def assess_candidate(
    candidate: Mapping[str, Any],
    *,
    profile: PartitionRuleProfile,
) -> CandidateAssessment:
    """按 RuleProfile 检查一个已生成的 simple-walk 候选。"""
    count = _segment_count(candidate)
    reasons: list[str] = []
    if count < int(profile.min_segments):
        reasons.append("segment_count_below_minimum")
    if profile.odd_only and count % 2 == 0:
        reasons.append("even_segment_count")
    if not _direction(candidate):
        reasons.append("missing_direction")
    if profile.require_positive_favorable_move and _favorable_move(candidate) <= 1e-10:
        reasons.append("non_positive_favorable_move")

    strict_score = int(candidate.get("strict_endpoint_extreme_score") or 0)
    endpoint_status = "short_block"
    if count >= int(profile.long_walk_min_segments):
        if strict_score >= 2:
            endpoint_status = "strict_both_endpoints"
        elif (
            profile.allow_first_segment_full_range_terminal_exception
            and bool(candidate.get("first_segment_spans_full_range"))
            and bool(candidate.get("start_is_expected_strict_extreme"))
        ):
            endpoint_status = "first_segment_spans_full_range_terminal_exception"
        elif (
            profile.allow_last_segment_full_range_initial_exception
            and bool(candidate.get("last_segment_spans_full_range"))
            and bool(candidate.get("end_is_expected_strict_extreme"))
        ):
            endpoint_status = "last_segment_spans_full_range_initial_exception"
        elif profile.require_strict_long_endpoints:
            reasons.append("long_walk_non_strict_endpoints")
            endpoint_status = "long_block_non_extreme"
        else:
            endpoint_status = "long_block_non_strict_allowed"

    strict_rank = 2 if endpoint_status == "strict_both_endpoints" else (1 if endpoint_status.endswith("exception") else 0)
    score = (
        strict_rank,
        strict_score,
        int(candidate.get("pivot_window_count") or 0),
        int(round(_favorable_move(candidate) * 1_000_000_000)),
    )
    return CandidateAssessment(
        valid=not reasons,
        endpoint_status=endpoint_status,
        strict_endpoint_score=strict_score,
        score=score,
        reasons=tuple(reasons),
    )


def solve_partition_window(
    segment_indices: Sequence[int],
    *,
    candidate_factory: CandidateFactory,
    profile: PartitionRuleProfile,
    previous_direction: str = "",
    next_direction: str = "",
) -> PartitionDecision | None:
    """在连续窗口中选择一个全覆盖、可审计的最优 simple-walk 分段。

    ``candidate_factory(start_offset, block_length)`` 由业务层提供，用来
    将 L0 seg 切片转换成候选 simple walk；本模块不耦合中枢计算细节。
    """
    indices = tuple(int(index) for index in segment_indices)
    if not indices:
        return None
    reference_cut_set = {
        int(value)
        for value in (profile.reference_cut_indices or ())
    }
    # The physical right edge of a solve window is not an internal cut.  A
    # pending suffix still leaves the last selected block's end as a real
    # internal cut, which is handled by ``_result_cut_metrics`` below.
    reference_scope = {
        int(value)
        for value in reference_cut_set
        if int(value) in set(indices[:-1])
    }
    preserved_cut_set = {
        int(value)
        for value in (profile.preserved_cut_indices or ())
        if int(value) in reference_scope
    }
    reference_objective_enabled = bool(reference_cut_set) or profile.preserved_cut_indices is not None

    def candidate_indices(candidate: Mapping[str, Any]) -> tuple[int, ...]:
        raw = candidate.get("segment_indices")
        if isinstance(raw, (list, tuple)):
            try:
                return tuple(int(value) for value in raw)
            except (TypeError, ValueError):
                return ()
        try:
            start = int(candidate.get("start_offset", -1))
            end = int(candidate.get("end_offset", -1))
        except (TypeError, ValueError):
            return ()
        if start < 0 or end < start or end >= len(indices):
            return ()
        return tuple(indices[start : end + 1])

    def crosses_preserved_cut(candidate: Mapping[str, Any]) -> bool:
        values = candidate_indices(candidate)
        if len(values) < 2 or not preserved_cut_set:
            return False
        return any(
            int(left) in preserved_cut_set
            for left in values[:-1]
        )

    def result_cut_metrics(
        blocks: Sequence[Mapping[str, Any]],
    ) -> tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...], int]:
        if not reference_objective_enabled:
            return (), (), (), 0
        selected: set[int] = set()
        for block in blocks:
            values = candidate_indices(block)
            if len(values) >= 2 and int(values[-1]) != int(indices[-1]):
                selected.add(int(values[-1]))
        # The final physical edge is not a partition cut.  A block ending
        # before a required right-edge pending suffix remains a real cut and
        # is therefore retained in ``selected``.
        deleted = tuple(sorted(reference_scope - selected))
        added = tuple(sorted(selected - reference_scope))
        preserved = tuple(sorted(reference_scope & selected))
        return preserved, deleted, added, len(deleted) + len(added)
    configured_lengths = profile.allowed_block_lengths or tuple(
        range(int(profile.min_segments), len(indices) + 1)
    )
    lengths = tuple(
        sorted(
            {
                int(length)
                for length in configured_lengths
                if int(length) >= int(profile.min_segments)
                and int(length) <= len(indices)
                and (not profile.odd_only or int(length) % 2 == 1)
            }
        )
    )
    if not lengths:
        return None

    # score: strict-endpoint quality, strict score, pivot evidence,
    # favorable movement, then fewer output blocks.
    score_width = {
        "terminal_legacy": 9,
        # Reproduces the ordering formerly embedded in the isolated
        # one-segment residual repair: strict endpoints first, then a coarser
        # partition, then pivot/endpoint quality, and finally a balanced tail.
        "residual_rebalance_legacy": 6,
    }.get(profile.scoring_mode, 5)
    zero_score = (0,) * score_width
    Result = tuple[
        tuple[int, ...],
        tuple[dict[str, Any], ...],
        tuple[str, ...],
        int,
    ]
    memo: dict[tuple[int, str], Result | None] = {}

    allowed_pending_lengths = {
        int(length)
        for length in profile.allowed_right_pending_lengths
        if int(length) > 0
    }

    def can_leave_right_pending(
        candidate: Mapping[str, Any],
        assessment: CandidateAssessment,
        pending_count: int,
    ) -> bool:
        """Return whether ``candidate`` may precede a physical right-edge gap."""
        return bool(
            (profile.allow_right_boundary_pending or profile.require_right_boundary_pending)
            and int(pending_count) in allowed_pending_lengths
            and int(candidate.get("endpoint_extreme_score") or 0)
            >= int(profile.pre_pending_min_endpoint_extreme_score)
            and int(assessment.strict_endpoint_score)
            >= int(profile.pre_pending_min_strict_endpoint_score)
        )

    def add(left: tuple[int, ...], right: tuple[int, ...]) -> tuple[int, ...]:
        return tuple(a + b for a, b in zip(left, right))

    def candidate_total_score(
        candidate: Mapping[str, Any],
        assessment: CandidateAssessment,
        *,
        is_terminal_block: bool,
    ) -> tuple[int, ...]:
        if profile.scoring_mode == "terminal_legacy":
            # 与原 terminal DP 的 block_score 保持同一词典序，便于新
            # solver 在旁路/切换期复现已确认的 HTML 分段结果。
            strict_score = int(assessment.strict_endpoint_score)
            segment_count = _segment_count(candidate)
            weak_long = int(segment_count >= profile.long_walk_min_segments and strict_score < 2)
            weak_any = int(strict_score < 2)
            strict_both = int(str(candidate.get("strict_endpoint_extreme_level") or "") == "both_strict")
            return (
                -weak_long * 1000,
                -weak_any * 100,
                strict_both * 40,
                strict_score * 20,
                int(candidate.get("endpoint_extreme_score") or 0) * 8,
                int(candidate.get("pivot_window_count") or 0),
                int(round(_favorable_move(candidate) * 1_000_000_000)),
                -segment_count,
                -1,
            )
        if profile.scoring_mode == "residual_rebalance_legacy":
            # This is intentionally a direct expression of the accepted
            # residual-repartition ordering, rather than another bespoke DP:
            #
            # 1. strict endpoint quality wins;
            # 2. fewer simple walks wins;
            # 3. the legacy walk score rewards endpoint/pivot evidence;
            # 4. only as a tie-breaker, avoid ending on a 3-seg stub and keep
            #    blocks close to five segments.
            #
            # The total segment count is fixed for a full-cover window, but it
            # remains in the fourth field to make the rule auditable and to
            # preserve the old score definition exactly.
            segment_count = _segment_count(candidate)
            min_length = min(profile.allowed_block_lengths or (profile.min_segments,))
            strict_both = int(str(candidate.get("strict_endpoint_extreme_level") or "") == "both_strict")
            legacy_walk_score = (
                segment_count * 100
                - 20
                + int(candidate.get("endpoint_extreme_score") or 0) * 5
                + int(candidate.get("pivot_window_count") or 0)
            )
            terminal_min_stub = int(is_terminal_block and segment_count == int(min_length))
            balance_penalty = abs(segment_count - 5)
            return (
                strict_both,
                int(assessment.strict_endpoint_score),
                -1,
                legacy_walk_score,
                -terminal_min_stub,
                -balance_penalty,
            )
        strict_rank, strict_score, pivots, favorable = assessment.score
        # Negative block count is applied once per chosen candidate.
        return (strict_rank, strict_score, pivots, favorable, -1)

    def better(left: tuple[int, ...], right: tuple[int, ...]) -> bool:
        # Rule profile keeps extension points explicit without changing hard
        # constraints.  Current profiles share the same lexicographic order.
        return left > right

    def better_result(left: Result, right: Result) -> bool:
        """Compare complete DP results, including the pending suffix.

        Required-pending mode must choose the shortest positive suffix before
        consulting the legacy score.  When a reference partition is present,
        legality is still decided first, then the smallest cut delta, and only
        then the historical score.
        """
        if reference_objective_enabled:
            left_preserved, left_deleted, _left_added, left_changed = result_cut_metrics(left[1])
            right_preserved, right_deleted, _right_added, right_changed = result_cut_metrics(right[1])
            if left_changed != right_changed:
                return left_changed < right_changed
            # Prefer deleting fewer reference cuts when two alternatives have
            # the same symmetric delta.
            if len(left_deleted) != len(right_deleted):
                return len(left_deleted) < len(right_deleted)
        if profile.require_right_boundary_pending:
            left_pending = int(left[3])
            right_pending = int(right[3])
            if left_pending != right_pending:
                if left_pending <= 0:
                    return False
                if right_pending <= 0:
                    return True
                return left_pending < right_pending
        return better(left[0], right[0])

    def solve_recursive(
        offset: int,
        prior_direction: str,
    ) -> Result | None:
        key = (int(offset), str(prior_direction))
        if key in memo:
            return memo[key]
        if offset == len(indices):
            memo[key] = None if profile.require_right_boundary_pending else (zero_score, (), (), 0)
            return memo[key]
        best: Result | None = None
        for length in lengths:
            candidate = candidate_factory(int(offset), int(length))
            if candidate is None:
                continue
            row = dict(candidate)
            if crosses_preserved_cut(row):
                continue
            direction = _direction(row)
            if profile.require_direction_alternation and prior_direction and direction == prior_direction:
                continue
            assessment = assess_candidate(row, profile=profile)
            if not assessment.valid:
                continue
            end_offset = int(row.get("end_offset") or -1)
            if end_offset < offset:
                continue
            next_offset = end_offset + 1
            tails: list[Result] = []
            tail = solve_recursive(next_offset, direction)
            if tail is not None:
                tails.append(tail)
            pending_count = len(indices) - next_offset
            if can_leave_right_pending(row, assessment, pending_count):
                tails.append((zero_score, (), (), pending_count))
            for tail_option in tails:
                blocks = (row, *tail_option[1])
                if profile.max_output_blocks is not None and len(blocks) > int(profile.max_output_blocks):
                    continue
                score = add(
                    candidate_total_score(
                        row,
                        assessment,
                        is_terminal_block=(next_offset + tail_option[3] == len(indices)),
                    ),
                    tail_option[0],
                )
                statuses = (assessment.endpoint_status, *tail_option[2])
                result = (score, blocks, statuses, tail_option[3])
                if best is None or better_result(result, best):
                    best = result
        memo[key] = best
        return best

    # 普通窗口继续走原有递归路径，避免改变已认可样本的性能和行为。
    # 只有超长历史窗口才切到逆序迭代 DP，规避 Python 调用栈上限。
    if len(indices) <= 1800:
        result = solve_recursive(0, str(previous_direction or ""))
    else:
        memo.clear()
        result = None

    # 这里必须为超长窗口使用逆序迭代 DP。真实 M1 历史输入可能包含
    # 数千根待重分配线段；递归版即使每次合法前进 3 段，也会超过 Python
    # 的调用栈上限。逆序填表与原递归状态转移完全相同，只改变执行方式，
    # 不改变候选、硬约束、评分和择优顺序。
    directions = {"", "up", "down", str(previous_direction or ""), str(next_direction or "")}
    if len(indices) > 1800:
        candidate_cache: dict[tuple[int, int], tuple[dict[str, Any], CandidateAssessment] | None] = {}
        for offset in range(len(indices)):
            for length in lengths:
                candidate = candidate_factory(int(offset), int(length))
                if candidate is None:
                    candidate_cache[(offset, int(length))] = None
                    continue
                row = dict(candidate)
                candidate_cache[(offset, int(length))] = (row, assess_candidate(row, profile=profile))
        terminal_result: Result | None = None if profile.require_right_boundary_pending else (zero_score, (), (), 0)
        for prior in directions:
            memo[(len(indices), prior)] = terminal_result

    for offset in range(len(indices) - 1, -1, -1) if len(indices) > 1800 else ():
        for prior_direction in directions:
            best: Result | None = None
            for length in lengths:
                cached = candidate_cache[(offset, int(length))]
                if cached is None:
                    continue
                row, assessment = cached
                direction = _direction(row)
                if crosses_preserved_cut(row):
                    continue
                if profile.require_direction_alternation and prior_direction and direction == prior_direction:
                    continue
                if not assessment.valid:
                    continue
                end_offset = int(row.get("end_offset") or -1)
                if end_offset < offset:
                    continue
                next_offset = end_offset + 1
                tails: list[Result] = []
                tail = memo.get((next_offset, direction))
                if tail is not None:
                    tails.append(tail)
                pending_count = len(indices) - next_offset
                if can_leave_right_pending(row, assessment, pending_count):
                    tails.append((zero_score, (), (), pending_count))
                for tail_option in tails:
                    blocks = (row, *tail_option[1])
                    if profile.max_output_blocks is not None and len(blocks) > int(profile.max_output_blocks):
                        continue
                    score = add(
                        candidate_total_score(
                            row,
                            assessment,
                            is_terminal_block=(next_offset + tail_option[3] == len(indices)),
                        ),
                        tail_option[0],
                    )
                    statuses = (assessment.endpoint_status, *tail_option[2])
                    result = (score, blocks, statuses, tail_option[3])
                    if best is None or better_result(result, best):
                        best = result
            memo[(offset, prior_direction)] = best

    if len(indices) > 1800:
        result = memo.get((0, str(previous_direction or "")))
    if result is None:
        return None
    score, blocks, statuses, right_boundary_pending_count = result
    if profile.require_direction_alternation and next_direction and blocks:
        if _direction(blocks[-1]) == str(next_direction):
            return None
    preserved_cuts, deleted_cuts, added_cuts, changed_cut_count = result_cut_metrics(blocks)
    return PartitionDecision(
        profile_name=str(profile.name),
        blocks=blocks,
        block_endpoint_statuses=statuses,
        score=score,
        source_segment_count=len(indices),
        right_boundary_pending_count=right_boundary_pending_count,
        reasons=(),
        reference_cut_indices=tuple(sorted(reference_scope)),
        preserved_cut_indices=preserved_cuts,
        deleted_cut_indices=deleted_cuts,
        added_cut_indices=added_cuts,
        changed_cut_count=int(changed_cut_count),
    )


__all__ = [
    "CandidateAssessment",
    "PartitionDecision",
    "PartitionRuleProfile",
    "assess_candidate",
    "solve_partition_window",
]
