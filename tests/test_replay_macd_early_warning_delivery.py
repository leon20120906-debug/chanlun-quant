from __future__ import annotations

import ast
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def _module_ast() -> ast.Module:
    source = (SCRIPTS / "replay_bsp_online_prefixes.py").read_text(
        encoding="utf-8"
    )
    return ast.parse(source)


def _function_ast(name: str) -> ast.FunctionDef:
    tree = _module_ast()
    return next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == name
    )


def _replay_function_ast() -> ast.FunctionDef:
    return _function_ast("replay")


def test_replay_prefix_loop_wires_warning_observer_and_artifacts() -> None:
    """The sidecar must observe every prefix, including blocked continuity gaps."""

    replay_node = _replay_function_ast()
    imports = {
        alias.name
        for node in ast.walk(replay_node)
        if isinstance(node, ast.ImportFrom)
        and node.module == "chan_bsp.online.macd_early_warning_observer"
        for alias in node.names
    }
    calls = list(
        node for node in ast.walk(replay_node) if isinstance(node, ast.Call)
    )

    assert "MacdEarlyWarningObserver" in imports
    assert any(
        isinstance(call.func, ast.Name)
        and call.func.id == "MacdEarlyWarningObserver"
        for call in calls
    )
    assert any(
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "observe"
        and isinstance(call.func.value, ast.Name)
        and "warning" in call.func.value.id
        for call in calls
    )
    assert any(
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "record_blocked_observation"
        and isinstance(call.func.value, ast.Name)
        and "warning" in call.func.value.id
        for call in calls
    )

    for function_name in ("build_replay_report", "write_online_artifacts"):
        matching = [
            call
            for call in calls
            if isinstance(call.func, ast.Name) and call.func.id == function_name
        ]
        assert matching
        assert any(
            any(
                keyword.arg == "macd_early_warning_state"
                for keyword in call.keywords
            )
            for call in matching
        )


def test_replay_contract_uses_distinct_prewatch_state_and_restart_metadata() -> None:
    replay_node = _replay_function_ast()
    artifact_node = _function_ast("write_online_artifacts")
    replay_strings = {
        node.value
        for node in ast.walk(replay_node)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    artifact_strings = {
        node.value
        for node in ast.walk(artifact_node)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }

    assert any(
        value.endswith("_bsp_prewatch_state.json")
        for value in replay_strings
    )
    assert "prewatch_restart_idempotency_verified" in replay_strings
    assert "macd_early_warning_restart_idempotency_verified" in replay_strings
    assert "macd_prewatch_state" in artifact_strings
    assert "macd_prewatch_journal" in artifact_strings
    assert "macd_prewatch_alerts" in artifact_strings


def test_write_online_artifacts_emits_dedicated_prewatch_files(
    tmp_path: Path,
) -> None:
    from replay_bsp_online_prefixes import write_online_artifacts

    state = {
        "signal_journal": [],
        "outbox": [],
        "historical_annotations": [],
        "current_decision": {},
        "market_structure_snapshot": {},
        "open_setups": [],
        "realtime_first_class_anchor_ledger": [],
    }
    report = {
        "observation_count": 0,
        "future_function_violations": 0,
        "macd_early_warning": {"alert_count": 1, "revoked_count": 0},
    }
    prewatch_state = {
        "schema_version": "chan_bsp_macd_prewatch_warning_state_v1",
        "open_predictions": [{"prediction_id": "visible"}],
        "journal": [
            {
                "prediction_id": "visible",
                "to_state": "PREDICTION_VISIBLE",
                "decision_cutoff_time": "2026-01-01 09:02:00",
            }
        ],
        "alerts": [
            {
                "alert_id": "alert-visible",
                "prediction_id": "visible",
                "display_code": "1B~",
                "event_time": "2026-01-01 09:02:00",
                "first_seen_time": "2026-01-01 09:02:00",
                "warning_time": "2026-01-01 09:02:00",
                "decision_cutoff_time": "2026-01-01 09:02:00",
                "observation": {
                    "display_code": "1B~",
                    "evidence": {"estimated_area_ratio": 0.7},
                },
            }
        ],
        "blocked_observations": [],
    }

    paths = write_online_artifacts(
        output_dir=tmp_path,
        state=state,
        report=report,
        observations=[],
        title="prewatch artifact contract",
        macd_prewatch_state=prewatch_state,
    )

    assert paths["macd_prewatch_state"].endswith("macd_prewatch_state.json")
    assert paths["macd_prewatch_journal"].endswith(
        "macd_prewatch_journal.jsonl"
    )
    assert paths["macd_prewatch_alerts"].endswith(
        "macd_prewatch_alerts.jsonl"
    )


def test_warning_causal_audit_rejects_future_time_root_and_as_of() -> None:
    from replay_bsp_online_prefixes import (
        audit_macd_early_warning_snapshot,
    )

    checks, violations = audit_macd_early_warning_snapshot(
        {
            "as_of_root_l0_idx": 5,
            "macd_early_warning_observations": [
                {
                    "prediction_id": "future-warning",
                    "event_time": "2026-01-01 09:11:00",
                    "marker_root_l0_idx": 6,
                    "evidence": {
                        "evidence_complete_at_root_l0_idx": 6,
                    },
                    "as_of": {
                        "root_l0_idx": 6,
                        "verified": False,
                    },
                }
            ],
        },
        as_of_bar_close_time="2026-01-01 09:10:00",
    )

    assert checks == 4
    assert {row["kind"] for row in violations} == {
        "warning_time_after_cutoff",
        "warning_marker_root_after_cutoff",
        "warning_evidence_root_after_cutoff",
        "warning_as_of_contract_mismatch",
    }


def test_build_replay_report_counts_prewatch_prefix_observations_separately() -> None:
    from replay_bsp_online_prefixes import build_replay_report

    report = build_replay_report(
        {
            "signal_journal": [],
            "outbox": [],
            "historical_annotations": [],
            "market_structure_snapshot": {},
        },
        metadata={
            "causal_checks_run": 0,
            "future_function_violations": 0,
            "restart_idempotency_verified": True,
            "formal_restart_idempotency_verified": True,
            "prewatch_restart_idempotency_verified": True,
        },
        observations=[
            {
                "macd_prewatch_observation_status": "warmup",
                "macd_prewatch_observation_reason": (
                    "initial_or_formal_recovery_warning_warmup"
                ),
            },
            {
                "macd_prewatch_observation_status": "blocked",
                "macd_prewatch_observation_reason": (
                    "formal_closed_bar_clock_reconstructed_as_blocked_gap"
                ),
            },
        ],
        macd_prewatch_state={
            "open_predictions": [],
            "journal": [],
            "alerts": [],
            "blocked_observations": [],
        },
    )

    assert report["macd_prewatch"]["observation_count"] == 2
    assert report["macd_prewatch"]["observation_status_counts"] == {
        "warmup": 1,
        "blocked": 1,
    }
    assert report["macd_prewatch"]["observation_reason_counts"] == {
        "initial_or_formal_recovery_warning_warmup": 1,
        "formal_closed_bar_clock_reconstructed_as_blocked_gap": 1,
    }
    assert report["macd_prewatch"]["restart_idempotency_verified"] is True


def test_build_replay_report_exposes_all_six_warning_code_counts() -> None:
    from replay_bsp_online_prefixes import build_replay_report

    codes = ["1B", "1S", "2B", "2S", "3B", "3S"]
    alerts = [
        {
            "alert_id": f"alert-{code.lower()}",
            "bsp_code": code,
            "observation": {"bsp_code": code},
        }
        for code in codes
    ]
    report = build_replay_report(
        {
            "signal_journal": [],
            "outbox": [],
            "historical_annotations": [],
            "market_structure_snapshot": {},
        },
        metadata={
            "causal_checks_run": 0,
            "future_function_violations": 0,
            "restart_idempotency_verified": True,
            "prewatch_restart_idempotency_verified": True,
        },
        observations=[],
        macd_prewatch_state={
            "open_predictions": [],
            "journal": [],
            "alerts": alerts,
            "blocked_observations": [],
        },
    )

    assert report["macd_prewatch"]["supported_bsp_codes"] == codes
    assert report["macd_prewatch"]["alert_counts_by_bsp_code"] == {
        code: 1 for code in codes
    }
    assert report["macd_prewatch"]["current_visible_counts_by_bsp_code"] == {
        code: 0 for code in codes
    }


def test_warning_lifecycle_is_drawn_on_prefix_chart_with_distinct_markers() -> None:
    from replay_bsp_online_prefixes import render_online_review_html

    def alert(
        prediction_id: str,
        *,
        code: str,
        side: str,
        price: float,
        root: int,
    ) -> dict:
        return {
            "schema_version": "chan_bsp_macd_early_warning_alert_v1",
            "alert_id": f"alert-{prediction_id}",
            "prediction_id": prediction_id,
            "bsp_code": code,
            "display_code": f"{code}?",
            "side": side,
            "event_time": "2026-01-01 09:02:00",
            "event_price": price,
            "marker_root_l0_idx": root,
            "first_seen_time": "2026-01-01 09:02:00",
            "warning_time": "2026-01-01 09:02:00",
            "decision_cutoff_time": "2026-01-01 09:02:00",
            "is_backfilled": False,
            "observation": {
                "display_code": f"{code}?",
                "side": side,
                "event_time": "2026-01-01 09:02:00",
                "event_price": price,
                "marker_root_l0_idx": root,
                "formal_bsp": False,
                "evidence": {
                    "estimated_area_ratio": 0.7,
                    "histogram_peak_rolled_over": True,
                },
            },
        }

    warning_state = {
        "schema_version": "chan_bsp_macd_early_warning_state_v1",
        "open_predictions": [{"prediction_id": "visible"}],
        "journal": [
            {
                "prediction_id": "visible",
                "to_state": "PREDICTION_VISIBLE",
            },
            {
                "prediction_id": "revoked",
                "to_state": "PREDICTION_VISIBLE",
            },
            {
                "prediction_id": "revoked",
                "to_state": "PREDICTION_REVOKED",
                "reason": "area_estimate_invalidated",
            },
        ],
        "alerts": [
            alert("visible", code="1B", side="buy", price=99.0, root=1),
            alert("revoked", code="1S", side="sell", price=102.0, root=2),
        ],
        "blocked_observations": [],
    }
    snapshot = {
        "clock": {
            "as_of_bar_close_time": "2026-01-01 09:03:00",
            "generation_seq": 3,
        },
        "l0_segments": [
            {
                "idx": 0,
                "direction": "down",
                "p1": 101.0,
                "p2": 99.0,
                "low": 99.0,
                "high": 101.0,
                "source_root_l0_segment_indices": [1],
            },
            {
                "idx": 1,
                "direction": "up",
                "p1": 99.0,
                "p2": 102.0,
                "low": 99.0,
                "high": 102.0,
                "source_root_l0_segment_indices": [2],
            },
        ],
        "l1_segments": [
            {
                "idx": 0,
                "direction": "up",
                "p1": 99.0,
                "p2": 102.0,
                "low": 99.0,
                "high": 102.0,
                "source_root_l0_segment_indices": [1, 2],
            }
        ],
        "l1_centers": [],
        "events": [],
        "prospective_events": [],
        "macd_early_warnings": [
            {
                **dict(warning_state["alerts"][0]["observation"]),
                "prediction_id": "visible",
                "display_code": "1B?",
                "bsp_code": "1B",
                "side": "buy",
                "event_price": 99.0,
                "marker_root_l0_idx": 1,
                "prediction_state": "PREDICTION_VISIBLE",
                "warning_time": "2026-01-01 09:02:00",
                "decision_cutoff_time": "2026-01-01 09:02:00",
            },
            {
                **dict(warning_state["alerts"][1]["observation"]),
                "prediction_id": "revoked",
                "display_code": "1S?",
                "bsp_code": "1S",
                "side": "sell",
                "event_price": 102.0,
                "marker_root_l0_idx": 2,
                "prediction_state": "PREDICTION_REVOKED",
                "warning_time": "2026-01-01 09:02:00",
                "decision_cutoff_time": "2026-01-01 09:02:00",
                "revoked_at": "2026-01-01 09:03:00",
                "revocation_reason": "area_estimate_invalidated",
            },
        ],
    }

    document = render_online_review_html(
        {
            "outbox": [],
            "historical_annotations": [],
        },
        {
            "observation_count": 3,
            "future_function_violations": 0,
            "macd_early_warning": {
                "alert_count": 2,
                "revoked_count": 1,
            },
        },
        title="warning lifecycle",
        review_snapshots=[snapshot],
        macd_early_warning_state=warning_state,
    )

    assert "class='warning-marker warning-visible-marker'" in document
    assert "class='warning-marker warning-revoked-marker'" in document
    assert "1B?" in document
    assert "1S?" in document
    assert "PREDICTION_REVOKED" in document
    assert "预判标记" in document


def test_warning_review_html_uses_prewatch_tilde_marker_class() -> None:
    from replay_bsp_online_prefixes import render_online_review_html

    def alert(
        prediction_id: str,
        *,
        code: str,
        side: str,
        price: float,
        root: int,
    ) -> dict:
        return {
            "alert_id": f"alert-{prediction_id}",
            "prediction_id": prediction_id,
            "bsp_code": code,
            "display_code": f"{code}~",
            "side": side,
            "event_time": "2026-01-01 09:02:00",
            "event_price": price,
            "marker_root_l0_idx": root,
            "first_seen_time": "2026-01-01 09:02:00",
            "warning_time": "2026-01-01 09:02:00",
            "decision_cutoff_time": "2026-01-01 09:02:00",
            "is_backfilled": False,
            "observation": {
                "display_code": f"{code}~",
                "side": side,
                "event_time": "2026-01-01 09:02:00",
                "event_price": price,
                "marker_root_l0_idx": root,
                "formal_bsp": False,
                "evidence": {
                    "estimated_area_ratio": 0.7,
                    "histogram_peak_rolled_over": True,
                },
            },
        }

    rendered = render_online_review_html(
        {"outbox": [], "historical_annotations": []},
        {
            "observation_count": 2,
            "future_function_violations": 0,
            "macd_prewatch": {
                "alert_count": 2,
                "revoked_count": 1,
            },
        },
        title="prewatch marker contract",
        review_snapshots=[
            {
                "clock": {
                    "as_of_bar_close_time": "2026-01-01 09:03:00",
                    "generation_seq": 3,
                },
                "l0_segments": [
                    {
                        "idx": 0,
                        "direction": "down",
                        "p1": 101.0,
                        "p2": 99.0,
                        "low": 99.0,
                        "high": 101.0,
                        "source_root_l0_segment_indices": [1],
                    },
                    {
                        "idx": 1,
                        "direction": "up",
                        "p1": 99.0,
                        "p2": 102.0,
                        "low": 99.0,
                        "high": 102.0,
                        "source_root_l0_segment_indices": [2],
                    },
                ],
                "l1_segments": [
                    {
                        "idx": 0,
                        "direction": "up",
                        "p1": 99.0,
                        "p2": 102.0,
                        "low": 99.0,
                        "high": 102.0,
                        "source_root_l0_segment_indices": [1, 2],
                    }
                ],
                "l1_centers": [],
                "events": [],
                "prospective_events": [],
                "macd_prewatch_warnings": [
                    {
                        **dict(
                            alert(
                                "visible",
                                code="1B",
                                side="buy",
                                price=99.0,
                                root=1,
                            )["observation"]
                        ),
                        "prediction_id": "visible",
                        "display_code": "1B~",
                        "bsp_code": "1B",
                        "side": "buy",
                        "event_price": 99.0,
                        "marker_root_l0_idx": 1,
                        "prediction_state": "PREDICTION_VISIBLE",
                        "warning_time": "2026-01-01 09:02:00",
                        "decision_cutoff_time": "2026-01-01 09:02:00",
                    },
                    {
                        **dict(
                            alert(
                                "revoked",
                                code="1S",
                                side="sell",
                                price=102.0,
                                root=2,
                            )["observation"]
                        ),
                        "prediction_id": "revoked",
                        "display_code": "1S~",
                        "bsp_code": "1S",
                        "side": "sell",
                        "event_price": 102.0,
                        "marker_root_l0_idx": 2,
                        "prediction_state": "PREDICTION_REVOKED",
                        "warning_time": "2026-01-01 09:02:00",
                        "decision_cutoff_time": "2026-01-01 09:02:00",
                        "revoked_at": "2026-01-01 09:03:00",
                        "revocation_reason": "area_estimate_invalidated",
                    },
                ],
            }
        ],
        macd_prewatch_state={
            "alerts": [
                alert(
                    "visible",
                    code="1B",
                    side="buy",
                    price=99.0,
                    root=1,
                ),
                alert(
                    "revoked",
                    code="1S",
                    side="sell",
                    price=102.0,
                    root=2,
                ),
            ],
            "journal": [
                {
                    "prediction_id": "visible",
                    "episode_seq": 1,
                    "to_state": "PREDICTION_VISIBLE",
                },
                {
                    "prediction_id": "revoked",
                    "episode_seq": 1,
                    "to_state": "PREDICTION_VISIBLE",
                },
                {
                    "prediction_id": "revoked",
                    "episode_seq": 1,
                    "to_state": "PREDICTION_REVOKED",
                    "reason": "area_estimate_invalidated",
                },
            ],
            "open_predictions": [{"prediction_id": "visible"}],
        },
    )

    assert "class='prewatch-marker prewatch-visible-marker'" in rendered
    assert "class='prewatch-marker prewatch-revoked-marker'" in rendered
    assert "1B~" in rendered
    assert "1S~" in rendered
    assert "warning-marker" not in rendered


def test_warning_review_keeps_distinct_episodes_without_rewriting_history() -> None:
    from replay_bsp_online_prefixes import render_online_review_html

    def episode_alert(episode: int, event_time: str, price: float) -> dict:
        return {
            "alert_id": f"alert-episode-{episode}",
            "prediction_id": "stable-prediction",
            "episode_seq": episode,
            "bsp_code": "1S",
            "display_code": "1S?",
            "side": "sell",
            "event_time": event_time,
            "event_price": price,
            "first_seen_time": event_time,
            "warning_time": event_time,
            "decision_cutoff_time": event_time,
            "is_backfilled": False,
            "observation": {
                "prediction_id": "stable-prediction",
                "display_code": "1S?",
                "event_time": event_time,
                "event_price": price,
                "evidence": {"estimated_area_ratio": 0.7},
            },
        }

    rendered = render_online_review_html(
        {"outbox": [], "historical_annotations": []},
        {
            "observation_count": 4,
            "counts": {},
            "macd_early_warning": {
                "alert_count": 2,
                "revoked_count": 1,
            },
        },
        title="episode review",
        macd_early_warning_state={
            "alerts": [
                episode_alert(1, "2026-01-01 09:02:00", 101.0),
                episode_alert(2, "2026-01-01 09:04:00", 103.0),
            ],
            "journal": [
                {
                    "prediction_id": "stable-prediction",
                    "episode_seq": 1,
                    "to_state": "PREDICTION_VISIBLE",
                },
                {
                    "prediction_id": "stable-prediction",
                    "episode_seq": 1,
                    "to_state": "PREDICTION_REVOKED",
                    "decision_cutoff_time": "2026-01-01 09:03:00",
                    "reason": "warning_absent_from_next_prefix",
                },
                {
                    "prediction_id": "stable-prediction",
                    "episode_seq": 2,
                    "to_state": "PREDICTION_VISIBLE",
                },
            ],
            "open_predictions": [],
        },
    )

    assert '"event_id": "alert-episode-1"' in rendered
    assert '"event_id": "alert-episode-2"' in rendered
    assert "2026-01-01 09:02:00" in rendered
    assert "2026-01-01 09:04:00" in rendered
