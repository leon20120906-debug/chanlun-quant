from __future__ import annotations

from copy import deepcopy
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _complete_idle_activity() -> dict[str, object]:
    """Exact activity envelope emitted by a successful idle FULL bundle."""

    return {
        "events": [],
        "prospective_tail_setups": [],
        "prewatch_tail_setups": [],
        "macd_early_warning_observations": [],
        "macd_prewatch_warning_observations": [],
        "pending_diagnostics": [],
        "prospective_tail_diagnostics": {
            "status": "ok",
            "families": ["first", "second", "third"],
            "reason": "",
            "raw_setup_count": 0,
            "watch_setup_count": 0,
            "prewatch_setup_count": 0,
            "prewatch_reason_counts": {},
        },
        "macd_early_warning_diagnostics": {
            "status": "ok",
            "reason": "",
            "evaluated_prospective_setup_count": 0,
            "status_counts": {},
            "reason_counts": {},
            "evaluations": [],
        },
        "macd_prewatch_warning_diagnostics": {
            "status": "ok",
            "reason": "",
            "evaluated_prewatch_setup_count": 0,
            "status_counts": {},
            "reason_counts": {},
            "evaluations": [],
        },
    }


def test_scheduler_uses_light_only_for_safe_idle_hybrid_prefix() -> None:
    from chan_bsp.online.replay_scheduler import (
        EvaluationPath,
        ReplayMode,
        ReplayScheduler,
    )

    scheduler = ReplayScheduler(mode=ReplayMode.CAUSAL_HYBRID)
    decision = scheduler.decide(
        prefix_count=12,
        warmup_count=10,
        l0_revision="sha256:same",
        previous_l0_revision="sha256:same",
        candidate_active=False,
        ledger_changed=False,
        restart_pending=False,
        blocked_recovery=False,
        terminal=False,
        last_full_bundle_activity={
            "events": [],
            "prospective_tail_setups": [],
            "prewatch_tail_setups": [],
            "macd_early_warning_observations": [],
            "macd_prewatch_warning_observations": [],
            "pending_diagnostics": [],
            "prospective_tail_diagnostics": {
                "status": "ok",
                "families": ["first", "second", "third"],
                "reason": "",
                "raw_setup_count": 0,
                "watch_setup_count": 0,
                "prewatch_setup_count": 0,
                "prewatch_reason_counts": {},
            },
            "macd_early_warning_diagnostics": {
                "status": "ok",
                "reason": "",
                "evaluated_prospective_setup_count": 0,
                "status_counts": {},
                "reason_counts": {},
                "evaluations": [],
            },
            "macd_prewatch_warning_diagnostics": {
                "status": "ok",
                "reason": "",
                "evaluated_prewatch_setup_count": 0,
                "status_counts": {},
                "reason_counts": {},
                "evaluations": [],
            },
        },
    )

    assert decision.path is EvaluationPath.LIGHT
    assert decision.reason == "safe_idle_prefix"


@pytest.mark.parametrize(
    "kwargs,reason",
    [
        ({"prefix_count": 10, "warmup_count": 10}, "warmup"),
        ({"restart_pending": True}, "restart_recovery"),
        ({"blocked_recovery": True}, "blocked_recovery"),
        ({"candidate_active": True}, "candidate_active"),
        ({"ledger_changed": True}, "ledger_changed"),
        ({"terminal": True}, "terminal"),
        ({"l0_revision": "sha256:new", "previous_l0_revision": "sha256:old"}, "l0_revision_changed"),
    ],
)
def test_scheduler_fails_closed_to_full_on_structural_or_recovery_barriers(
    kwargs: dict[str, object], reason: str
) -> None:
    from chan_bsp.online.replay_scheduler import (
        EvaluationPath,
        ReplayMode,
        ReplayScheduler,
    )

    scheduler = ReplayScheduler(mode=ReplayMode.CAUSAL_HYBRID)
    defaults = {
        "prefix_count": 12,
        "warmup_count": 10,
        "l0_revision": "sha256:same",
        "previous_l0_revision": "sha256:same",
        "candidate_active": False,
        "ledger_changed": False,
        "restart_pending": False,
        "blocked_recovery": False,
        "terminal": False,
        "last_full_bundle_activity": {
            "events": [],
            "prospective_tail_setups": [],
            "prewatch_tail_setups": [],
            "macd_early_warning_observations": [],
            "macd_prewatch_warning_observations": [],
            "pending_diagnostics": [],
            "prospective_tail_diagnostics": {
                "status": "ok",
                "families": ["first", "second", "third"],
                "reason": "",
                "raw_setup_count": 0,
                "watch_setup_count": 0,
                "prewatch_setup_count": 0,
                "prewatch_reason_counts": {},
            },
            "macd_early_warning_diagnostics": {
                "status": "ok",
                "reason": "",
                "evaluated_prospective_setup_count": 0,
                "status_counts": {},
                "reason_counts": {},
                "evaluations": [],
            },
            "macd_prewatch_warning_diagnostics": {
                "status": "ok",
                "reason": "",
                "evaluated_prewatch_setup_count": 0,
                "status_counts": {},
                "reason_counts": {},
                "evaluations": [],
            },
        },
    }
    defaults.update(kwargs)
    decision = scheduler.decide(**defaults)

    assert decision.path is EvaluationPath.FULL
    assert decision.reason == reason


def test_scheduler_modes_are_explicit_and_final_segment_is_non_causal() -> None:
    from chan_bsp.online.replay_scheduler import (
        EvaluationPath,
        ReplayMode,
        ReplayScheduler,
    )

    assert ReplayScheduler(mode=ReplayMode.STRICT_BAR).decide(
        prefix_count=12,
        warmup_count=10,
        l0_revision="sha256:same",
        previous_l0_revision="sha256:same",
    ).path is EvaluationPath.FULL
    final = ReplayScheduler(mode=ReplayMode.FINAL_SEGMENT).decide(
        prefix_count=12,
        warmup_count=10,
        l0_revision="sha256:same",
        previous_l0_revision="sha256:same",
    )
    assert final.path is EvaluationPath.NON_CAUSAL
    assert final.causal_status == "NON_CAUSAL"


def test_scheduler_rejects_unknown_mode_and_fails_closed_on_missing_revision() -> None:
    from chan_bsp.online.replay_scheduler import ReplayMode, ReplayScheduler

    with pytest.raises(ValueError):
        ReplayScheduler(mode="not-a-mode")
    decision = ReplayScheduler(mode=ReplayMode.CAUSAL_HYBRID).decide(
        prefix_count=12,
        warmup_count=10,
        l0_revision="",
        previous_l0_revision="sha256:same",
    )
    assert decision.path.value == "FULL"
    assert decision.reason == "missing_l0_revision"


def test_scheduler_forces_full_when_last_full_bundle_has_pending_activity() -> None:
    from chan_bsp.online.replay_scheduler import (
        EvaluationPath,
        ReplayMode,
        ReplayScheduler,
    )

    decision = ReplayScheduler(mode=ReplayMode.CAUSAL_HYBRID).decide(
        prefix_count=13,
        warmup_count=10,
        l0_revision="sha256:same",
        previous_l0_revision="sha256:same",
        last_full_bundle_activity={
            "macd_prewatch_warning_diagnostics": {
                "status": "ok",
                "status_counts": {"PENDING": 1},
                "evaluations": [{"status": "PENDING"}],
            }
        },
    )

    assert decision.path is EvaluationPath.FULL
    assert decision.reason == "last_full_bundle_activity"


def test_scheduler_allows_light_after_full_bundle_proves_idle() -> None:
    from chan_bsp.online.replay_scheduler import (
        EvaluationPath,
        ReplayMode,
        ReplayScheduler,
    )

    decision = ReplayScheduler(mode=ReplayMode.CAUSAL_HYBRID).decide(
        prefix_count=13,
        warmup_count=10,
        l0_revision="sha256:same",
        previous_l0_revision="sha256:same",
        last_full_bundle_activity={
            "events": [],
            "prospective_tail_setups": [],
            "prewatch_tail_setups": [],
            "macd_early_warning_observations": [],
            "macd_prewatch_warning_observations": [],
            "pending_diagnostics": [],
            "prospective_tail_diagnostics": {
                "status": "ok",
                "families": ["first", "second", "third"],
                "reason": "",
                "raw_setup_count": 0,
                "watch_setup_count": 0,
                "prewatch_setup_count": 0,
                "prewatch_reason_counts": {},
            },
            "macd_early_warning_diagnostics": {
                "status": "ok",
                "reason": "",
                "evaluated_prospective_setup_count": 0,
                "status_counts": {},
                "reason_counts": {},
                "evaluations": [],
            },
            "macd_prewatch_warning_diagnostics": {
                "status": "ok",
                "reason": "",
                "evaluated_prewatch_setup_count": 0,
                "status_counts": {},
                "reason_counts": {},
                "evaluations": [],
            },
        },
    )

    assert decision.path is EvaluationPath.LIGHT
    assert decision.reason == "safe_idle_prefix"


def test_scheduler_fails_closed_on_malformed_activity_envelope() -> None:
    from chan_bsp.online.replay_scheduler import EvaluationPath, ReplayMode, ReplayScheduler

    decision = ReplayScheduler(mode=ReplayMode.CAUSAL_HYBRID).decide(
        prefix_count=13,
        warmup_count=10,
        l0_revision="sha256:same",
        previous_l0_revision="sha256:same",
        last_full_bundle_activity=["not-a-mapping"],
    )

    assert decision.path is EvaluationPath.FULL
    assert decision.reason == "last_full_bundle_activity"


@pytest.mark.parametrize(
    "activity",
    [
        None,
        {},
        {"events": []},
        {
            "events": [],
            "prospective_tail_setups": [],
            "prewatch_tail_setups": [],
            "macd_early_warning_observations": [],
            "macd_prewatch_warning_observations": [],
            "pending_diagnostics": [],
            # A missing diagnostics envelope is not proof of idleness.
            "prospective_tail_diagnostics": {},
        },
    ],
)
def test_scheduler_fails_closed_without_explicit_complete_idle_activity_envelope(
    activity: object,
) -> None:
    """First/warmup and cache-loss states may never fall through to LIGHT."""

    from chan_bsp.online.replay_scheduler import EvaluationPath, ReplayMode, ReplayScheduler

    decision = ReplayScheduler(mode=ReplayMode.CAUSAL_HYBRID).decide(
        prefix_count=13,
        warmup_count=10,
        l0_revision="sha256:same",
        previous_l0_revision="sha256:same",
        last_full_bundle_activity=activity,  # type: ignore[arg-type]
    )

    assert decision.path is EvaluationPath.FULL
    assert decision.reason == "last_full_bundle_activity"


def test_scheduler_forces_full_after_realtime_anchor_ledger_grows_without_l0_revision_change() -> None:
    """A newly emitted 1B/1S anchor must be consumed by the next FULL build."""

    from chan_bsp.online.replay_scheduler import EvaluationPath, ReplayMode, ReplayScheduler

    decision = ReplayScheduler(mode=ReplayMode.CAUSAL_HYBRID).decide(
        prefix_count=14,
        warmup_count=10,
        l0_revision="sha256:unchanged",
        previous_l0_revision="sha256:unchanged",
        ledger_changed=True,
        last_full_bundle_activity={
            "events": [],
            "prospective_tail_setups": [],
            "prewatch_tail_setups": [],
            "macd_early_warning_observations": [],
            "macd_prewatch_warning_observations": [],
            "macd_early_warning_diagnostics": {
                "status": "ok",
                "status_counts": {},
                "evaluations": [],
            },
            "macd_prewatch_warning_diagnostics": {
                "status": "ok",
                "status_counts": {},
                "evaluations": [],
            },
            "prospective_tail_diagnostics": {
                "status": "ok",
                "families": ["first", "second", "third"],
                "reason": "",
                "raw_setup_count": 0,
                "watch_setup_count": 0,
                "prewatch_setup_count": 0,
                "prewatch_reason_counts": {},
            },
        },
    )

    assert decision.path is EvaluationPath.FULL
    assert decision.reason == "ledger_changed"


@pytest.mark.parametrize(
    "diagnostic_key, operation, field, value",
    [
        ("prospective_tail_diagnostics", "pop", "raw_setup_count", None),
        ("macd_early_warning_diagnostics", "pop", "evaluations", None),
        ("macd_prewatch_warning_diagnostics", "set", "evaluated_prewatch_setup_count", -1),
        ("macd_early_warning_diagnostics", "set", "evaluated_prospective_setup_count", True),
        ("prospective_tail_diagnostics", "set", "watch_setup_count", float("nan")),
        ("macd_early_warning_diagnostics", "set", "evaluated_prospective_setup_count", float("inf")),
        ("macd_prewatch_warning_diagnostics", "set", "evaluated_prewatch_setup_count", "0"),
        ("prospective_tail_diagnostics", "set", "status", "unknown"),
        ("macd_prewatch_warning_diagnostics", "set", "reason", "not_idle"),
        ("prospective_tail_diagnostics", "set", "prewatch_reason_counts", {"blocked": 0}),
        ("macd_early_warning_diagnostics", "set", "status_counts", {"READY": 0}),
        ("macd_prewatch_warning_diagnostics", "set", "reason_counts", {"": 0}),
        ("macd_prewatch_warning_diagnostics", "set", "evaluations", [{}]),
        ("prospective_tail_diagnostics", "set", "unexpected", 0),
    ],
)
def test_scheduler_fails_closed_on_malformed_nested_idle_diagnostics(
    diagnostic_key: str,
    operation: str,
    field: str,
    value: object,
) -> None:
    """Nested diagnostic facts must be complete, finite, and exactly idle."""

    from chan_bsp.online.replay_scheduler import EvaluationPath, ReplayMode, ReplayScheduler

    activity = _complete_idle_activity()
    diagnostics = activity[diagnostic_key]
    assert isinstance(diagnostics, dict)
    if operation == "pop":
        diagnostics.pop(field)
    else:
        diagnostics[field] = value
    decision = ReplayScheduler(mode=ReplayMode.CAUSAL_HYBRID).decide(
        prefix_count=13,
        warmup_count=10,
        l0_revision="sha256:same",
        previous_l0_revision="sha256:same",
        last_full_bundle_activity=activity,
    )

    assert decision.path is EvaluationPath.FULL
    assert decision.reason == "last_full_bundle_activity"


def test_scheduler_accepts_only_the_complete_nested_idle_envelope() -> None:
    from chan_bsp.online.replay_scheduler import EvaluationPath, ReplayMode, ReplayScheduler

    decision = ReplayScheduler(mode=ReplayMode.CAUSAL_HYBRID).decide(
        prefix_count=13,
        warmup_count=10,
        l0_revision="sha256:same",
        previous_l0_revision="sha256:same",
        last_full_bundle_activity=deepcopy(_complete_idle_activity()),
    )

    assert decision.path is EvaluationPath.LIGHT
    assert decision.reason == "safe_idle_prefix"
