from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

from .complex_group_stage2 import Stage2Center, Stage2GroupResult, split_complex_group_stage2


class PureChanSplitDecider:
    """
    FSM adapter layer for stage2 split decisions.

    This class keeps the pipeline entry stable while the internal decision
    engine evolves to a pure Chan FSM.
    """

    def __init__(
        self,
        *,
        split_func: Callable[..., Stage2GroupResult] | None = None,
    ) -> None:
        self._split_func = split_func or split_complex_group_stage2

    def decide(
        self,
        *,
        group_label: str,
        segments: Sequence[Mapping[str, Any]],
        centers: Sequence[Stage2Center],
        stage1_decision: str,
        all_segments: Sequence[Mapping[str, Any]] | None = None,
    ) -> Stage2GroupResult:
        return self._split_func(
            group_label=group_label,
            segments=segments,
            centers=centers,
            stage1_decision=stage1_decision,
            all_segments=all_segments,
        )


__all__ = ["PureChanSplitDecider"]
