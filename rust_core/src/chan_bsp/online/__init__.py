"""Causal, restart-safe online observation over prefix-recomputed BSP snapshots."""

from .orchestrator import OnlineBspOrchestrator
from .first_class_observer import observe_prospective_first_class_setups
from .macd_early_warning import (
    MACD_EARLY_WARNING_RULES_REVISION,
    MACD_PREWATCH_WARNING_RULES_REVISION,
    MACD_WARNING_BSP_CONTRACT,
    build_macd_early_warning_observations,
    build_macd_prewatch_warning_observations,
    estimate_tail_l0_macd_early_warning,
)
from .macd_early_warning_observer import (
    MacdEarlyWarningObserver,
    MacdPrewatchWarningObserver,
)
from .second_class_observer import observe_prospective_second_class_setups
from .tail_projection import project_active_l1_tail
from .third_class_observer import observe_prospective_third_class_setups
from .replay_scheduler import (
    EvaluationPath,
    ReplayDecision,
    ReplayMode,
    ReplayScheduler,
    decide_replay_path,
)

__all__ = [
    "OnlineBspOrchestrator",
    "MacdEarlyWarningObserver",
    "MacdPrewatchWarningObserver",
    "MACD_EARLY_WARNING_RULES_REVISION",
    "MACD_PREWATCH_WARNING_RULES_REVISION",
    "MACD_WARNING_BSP_CONTRACT",
    "build_macd_early_warning_observations",
    "build_macd_prewatch_warning_observations",
    "estimate_tail_l0_macd_early_warning",
    "observe_prospective_first_class_setups",
    "observe_prospective_second_class_setups",
    "observe_prospective_third_class_setups",
    "project_active_l1_tail",
    "EvaluationPath",
    "ReplayDecision",
    "ReplayMode",
    "ReplayScheduler",
    "decide_replay_path",
]
