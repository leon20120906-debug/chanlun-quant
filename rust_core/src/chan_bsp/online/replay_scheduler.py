"""Causal scheduling policy for prefix replay.

The scheduler deliberately knows nothing about BSP rules or bundle contents.
It only decides whether a replay prefix is allowed to reuse the last official
bundle.  The policy is fail-closed: any uncertainty routes to a full bundle
evaluation.  ``FINAL_SEGMENT`` is explicitly non-causal and never represents
an online observation.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
from typing import Any, Mapping


class ReplayMode(str, Enum):
    """Supported replay modes."""

    STRICT_BAR = "strict-bar"
    CAUSAL_HYBRID = "causal-hybrid"
    FINAL_SEGMENT = "final-segment"


class EvaluationPath(str, Enum):
    """How the current prefix was evaluated."""

    FULL = "FULL"
    LIGHT = "LIGHT"
    NON_CAUSAL = "NON_CAUSAL"


@dataclass(frozen=True)
class ReplayDecision:
    """Immutable scheduling result attached to each prefix observation."""

    mode: str
    path: EvaluationPath
    reason: str
    causal_status: str
    requires_bundle: bool
    light_safe: bool

    @property
    def evaluation_path(self) -> str:
        return self.path.value

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "evaluation_path": self.path.value,
            "reason": self.reason,
            "causal_status": self.causal_status,
            "requires_bundle": self.requires_bundle,
            "light_safe": self.light_safe,
        }


def _as_bool(value: Any) -> bool:
    return value is True


_ACTIVITY_SEQUENCE_KEYS = frozenset(
    {
        "events",
        "prospective_tail_setups",
        "prewatch_tail_setups",
        "macd_early_warning_observations",
        "macd_prewatch_warning_observations",
        "pending_diagnostics",
    }
)
_ACTIVITY_DIAGNOSTIC_KEYS = frozenset(
    {
        "prospective_tail_diagnostics",
        "macd_early_warning_diagnostics",
        "macd_prewatch_warning_diagnostics",
    }
)
_ACTIVITY_KEYS = _ACTIVITY_SEQUENCE_KEYS | _ACTIVITY_DIAGNOSTIC_KEYS
_IDLE_DIAGNOSTIC_STATUSES = frozenset(
    {"ok", "idle", "not_requested", "light_idle_prefix"}
)
_DIAGNOSTIC_REQUIRED_FIELDS = {
    "prospective_tail_diagnostics": frozenset(
        {
            "status",
            "families",
            "reason",
            "raw_setup_count",
            "watch_setup_count",
            "prewatch_setup_count",
            "prewatch_reason_counts",
        }
    ),
    "macd_early_warning_diagnostics": frozenset(
        {
            "status",
            "reason",
            "evaluated_prospective_setup_count",
            "status_counts",
            "reason_counts",
            "evaluations",
        }
    ),
    "macd_prewatch_warning_diagnostics": frozenset(
        {
            "status",
            "reason",
            "evaluated_prewatch_setup_count",
            "status_counts",
            "reason_counts",
            "evaluations",
        }
    ),
}
_DIAGNOSTIC_COUNT_FIELDS = {
    "prospective_tail_diagnostics": (
        "raw_setup_count",
        "watch_setup_count",
        "prewatch_setup_count",
    ),
    "macd_early_warning_diagnostics": ("evaluated_prospective_setup_count",),
    "macd_prewatch_warning_diagnostics": ("evaluated_prewatch_setup_count",),
}


def _strict_zero_count(value: Any) -> bool:
    """Accept only a finite, non-bool numeric value whose exact value is zero."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(numeric) and value == 0


def _diagnostic_is_explicit_idle(
    diagnostic_key: str, diagnostics: Mapping[str, Any]
) -> bool:
    """Validate one diagnostic lane without inferring missing idle evidence."""

    required_fields = _DIAGNOSTIC_REQUIRED_FIELDS.get(diagnostic_key)
    if required_fields is None or set(diagnostics) != required_fields:
        return False
    status = diagnostics.get("status")
    if not isinstance(status, str) or status not in _IDLE_DIAGNOSTIC_STATUSES:
        return False
    if diagnostics.get("reason") != "":
        return False
    for count_key in _DIAGNOSTIC_COUNT_FIELDS[diagnostic_key]:
        if not _strict_zero_count(diagnostics.get(count_key)):
            return False

    if diagnostic_key == "prospective_tail_diagnostics":
        if diagnostics.get("families") != ["first", "second", "third"]:
            return False
        prewatch_reasons = diagnostics.get("prewatch_reason_counts")
        return isinstance(prewatch_reasons, Mapping) and not prewatch_reasons

    evaluations = diagnostics.get("evaluations")
    if not isinstance(evaluations, list) or evaluations:
        return False
    status_counts = diagnostics.get("status_counts")
    reason_counts = diagnostics.get("reason_counts")
    return (
        isinstance(status_counts, Mapping)
        and not status_counts
        and isinstance(reason_counts, Mapping)
        and not reason_counts
    )


def _bundle_activity_is_active(activity: Mapping[str, Any] | None) -> bool:
    """Return whether a successful FULL bundle still carries live evidence.

    The hybrid path is only safe after the last FULL build has explicitly
    proven that no event, tail setup, prewatch observation, or pending
    diagnostic remains.  The scheduler deliberately receives a compact copy
    of those fields rather than inspecting a BSP bundle itself.
    """

    if activity is None:
        # A missing cache is not proof of idleness.  The first hybrid prefix
        # must establish a complete FULL envelope before LIGHT is eligible.
        return True
    if not isinstance(activity, Mapping):
        # A present but malformed activity envelope is uncertainty, not proof
        # of idleness; fail closed to FULL.
        return True
    # Only the exact envelope emitted by ``_full_bundle_activity_snapshot``
    # proves that every activity lane was inspected.  Missing or unknown
    # fields are ambiguity and therefore force FULL.
    if set(activity) != _ACTIVITY_KEYS:
        return True
    for key in _ACTIVITY_SEQUENCE_KEYS:
        value = activity.get(key)
        if not isinstance(value, list):
            return True
        if value:
            return True
    for key in _ACTIVITY_DIAGNOSTIC_KEYS:
        diagnostics = activity.get(key)
        if not isinstance(diagnostics, Mapping):
            return True
        if not _diagnostic_is_explicit_idle(key, diagnostics):
            return True
    return False


class ReplayScheduler:
    """Choose a safe evaluation path without inspecting future structure.

    ``decide`` accepts explicit event facts from the caller.  It intentionally
    does not infer safety from missing fields: missing/invalid facts force the
    full path.  The caller remains responsible for providing the current
    closed-bar clock and for allowing observers to consume a light bundle.
    """

    def __init__(self, mode: ReplayMode | str = ReplayMode.STRICT_BAR) -> None:
        try:
            self.mode = ReplayMode(mode)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"unsupported replay mode: {mode!r}") from exc

    def decide(
        self,
        *,
        prefix_count: int,
        warmup_count: int,
        l0_revision: str = "",
        previous_l0_revision: str | None = None,
        candidate_active: bool = False,
        ledger_changed: bool = False,
        restart_pending: bool = False,
        blocked_recovery: bool = False,
        terminal: bool = False,
        l0_revision_changed: bool | None = None,
        segment_changed: bool = False,
        l0_tail_changed: bool = False,
        tail_changed: bool = False,
        structure_changed: bool = False,
        clock_changed: bool = True,
        context_valid: bool = True,
        last_full_bundle_activity: Mapping[str, Any] | None = None,
    ) -> ReplayDecision:
        """Return the path for one already-selected closed-bar prefix.

        ``l0_revision_changed`` is accepted as an explicit fact for callers
        which track revision changes separately.  When omitted it is derived
        only from the two supplied revision strings; no segment look-ahead is
        performed.
        """

        try:
            prefix = int(prefix_count)
            warmup = int(warmup_count)
        except (TypeError, ValueError):
            return self._full("invalid_prefix_clock")

        if self.mode is ReplayMode.FINAL_SEGMENT:
            return ReplayDecision(
                mode=self.mode.value,
                path=EvaluationPath.NON_CAUSAL,
                reason="final_segment_history_audit",
                causal_status="NON_CAUSAL",
                requires_bundle=False,
                light_safe=False,
            )
        if self.mode is ReplayMode.STRICT_BAR:
            return self._full("strict_bar_baseline")

        # Hybrid decisions are intentionally ordered from strongest barriers
        # to weakest.  A malformed or uncertain observation never reaches
        # LIGHT, even if another flag appears idle.
        if not context_valid:
            return self._full("invalid_scheduler_context")
        if prefix < 1 or warmup < 1 or prefix < warmup:
            return self._full("invalid_prefix_clock")
        if not str(l0_revision or ""):
            return self._full("missing_l0_revision")
        if previous_l0_revision is None:
            return self._full("missing_previous_l0_revision")
        if not bool(clock_changed):
            return self._full("clock_not_advanced")
        derived_revision_changed = (
            previous_l0_revision is not None
            and str(previous_l0_revision or "") != str(l0_revision)
        )
        revision_changed = (
            derived_revision_changed
            if l0_revision_changed is None
            else _as_bool(l0_revision_changed)
        )
        if prefix == warmup:
            return self._full("warmup")
        if _as_bool(restart_pending):
            return self._full("restart_recovery")
        if _as_bool(blocked_recovery):
            return self._full("blocked_recovery")
        if _as_bool(terminal):
            return self._full("terminal")
        if revision_changed:
            return self._full("l0_revision_changed")
        if _as_bool(structure_changed):
            return self._full("structure_changed")
        if _as_bool(segment_changed):
            return self._full("l0_segment_changed")
        if _as_bool(l0_tail_changed):
            return self._full("l0_tail_changed")
        if _as_bool(tail_changed):
            return self._full("tail_changed")
        if _as_bool(ledger_changed):
            return self._full("ledger_changed")
        if _bundle_activity_is_active(last_full_bundle_activity):
            return self._full("last_full_bundle_activity")
        if _as_bool(candidate_active):
            return self._full("candidate_active")
        return ReplayDecision(
            mode=self.mode.value,
            path=EvaluationPath.LIGHT,
            reason="safe_idle_prefix",
            causal_status="CAUSAL",
            requires_bundle=False,
            light_safe=True,
        )

    def _full(self, reason: str) -> ReplayDecision:
        return ReplayDecision(
            mode=self.mode.value,
            path=EvaluationPath.FULL,
            reason=str(reason),
            causal_status="CAUSAL",
            requires_bundle=True,
            light_safe=False,
        )


def decide_replay_path(
    *, mode: ReplayMode | str = ReplayMode.STRICT_BAR, **facts: Any
) -> ReplayDecision:
    """Functional convenience wrapper used by replay adapters and tests."""

    return ReplayScheduler(mode=mode).decide(**facts)


__all__ = [
    "EvaluationPath",
    "ReplayDecision",
    "ReplayMode",
    "ReplayScheduler",
    "decide_replay_path",
]
