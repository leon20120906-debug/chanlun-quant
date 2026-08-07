from __future__ import annotations

import hashlib
import io
import json
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping, Sequence

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def test_terminal_review_snapshot_is_always_retained_at_the_real_last_cutoff() -> None:
    from replay_bsp_online_prefixes import retain_terminal_review_snapshot

    captured = [
        {
            "clock": {
                "as_of_bar_close_time": f"2026-01-01 09:{minute:02d}:00",
                "generation_seq": minute,
            },
            "marker": f"event-{minute}",
        }
        for minute in range(50)
    ]
    terminal = {
        "clock": {
            "as_of_bar_close_time": "2026-01-01 10:00:00",
            "generation_seq": 60,
        },
        "marker": "terminal-latest-500",
    }

    retained = retain_terminal_review_snapshot(
        captured,
        terminal,
        max_snapshots=50,
    )

    assert len(retained) == 50
    assert retained[:49] == captured[:49]
    assert retained[-1] == terminal
    assert captured[-1]["marker"] == "event-49"

    replacement = {
        **terminal,
        "marker": "terminal-refreshed",
    }
    replaced = retain_terminal_review_snapshot(
        retained,
        replacement,
        max_snapshots=50,
    )
    assert len(replaced) == 50
    assert replaced[-1]["marker"] == "terminal-refreshed"


def test_warning_review_snapshot_replaces_non_warning_when_event_cap_is_full() -> None:
    from replay_bsp_online_prefixes import retain_priority_review_snapshot

    captured = [
        {
            "clock": {"generation_seq": index},
            "marker": f"formal-{index}",
            "macd_early_warnings": (
                [{"prediction_id": "kept-warning"}] if index == 1 else []
            ),
        }
        for index in range(4)
    ]
    incoming = {
        "clock": {"generation_seq": 5},
        "marker": "new-warning",
        "macd_early_warnings": [{"prediction_id": "new-warning"}],
    }

    retained = retain_priority_review_snapshot(
        captured,
        incoming,
        max_snapshots=4,
    )

    assert len(retained) == 4
    assert any(row["marker"] == "new-warning" for row in retained)
    assert any(row["marker"] == "formal-1" for row in retained)
    assert sum(bool(row.get("macd_early_warnings")) for row in retained) == 2


def test_online_replay_artifacts_expose_causal_times_and_audit_isolation(tmp_path: Path) -> None:
    from replay_bsp_online_prefixes import build_replay_report, write_online_artifacts

    signal = {
        "signal_id": "signal_1",
        "bsp_code": "3B",
        "anchor_time": "2026-01-01 09:00:00",
        "first_seen_time": "2026-01-01 09:01:00",
        "evidence_complete_time": "2026-01-01 09:02:00",
        "signal_time": "2026-01-01 09:03:00",
        "decision_cutoff_time": "2026-01-01 09:03:00",
        "is_backfilled": False,
    }
    state = {
        "schema_version": "chan_bsp_online_state_v1",
        "current_decision": {"emitted": True, "signal": signal},
        "market_structure_snapshot": {
            "schema_version": "chan_market_structure_snapshot_v1",
            "status": "ok",
            "price_position": {"code": "ABOVE_CENTER"},
            "chan_state": {"code": "ABOVE_CENTER_AFTER_THIRD_BUY"},
            "decision": {
                "action": "WAIT",
                "entry_authorized": False,
                "ea_export_allowed": False,
            },
        },
        "open_setups": [],
        "signal_journal": [
            {"to_state": "READY_NOW"},
            {"to_state": "EMITTED"},
        ],
        "outbox": [signal],
        "historical_annotations": [
            {
                "event_id": "late",
                "bsp_code": "1B",
                "state": "BACKFILLED_HISTORICAL_ANCHOR",
                "anchor_time": "2026-01-01 09:00:00",
                "first_seen_time": "2026-01-01 09:03:00",
                "first_seen_generation": 2,
                "evidence_complete_time": "",
                "signal_time": "",
                "decision_cutoff_time": "2026-01-01 09:03:00",
                "is_backfilled": True,
                "event": {
                    "semantic_mapping": {
                        "target_legs_all_official_proxy_qualified": False,
                        "legs": [
                            {
                                "role": "departure_leg",
                                "movement_proxy_qualification": {
                                    "status": "QUALIFIED_PROXY",
                                    "proxy_type": "range",
                                    "reasons": [],
                                },
                            },
                            {
                                "role": "first_return_leg",
                                "movement_proxy_qualification": {
                                    "status": "UNQUALIFIED",
                                    "proxy_type": "",
                                    "reasons": ["confirmed_child_center_missing"],
                                },
                            },
                        ],
                    }
                },
            }
        ],
        "realtime_first_class_anchor_ledger": [],
        "blocked_observations": [
            {
                "schema_version": "chan_bsp_blocked_observation_v1",
                "reason": "official_prefix_contract_failed",
            }
        ],
    }
    observations = [{"as_of_bar_seq": 1}, {"as_of_bar_seq": 2}]
    warning_alert = {
        "schema_version": "chan_bsp_macd_early_warning_alert_v1",
        "alert_id": "macdalert_1",
        "prediction_id": "macdpred_1",
        "bsp_code": "1S",
        "display_code": "1S?",
        "side": "sell",
        "event_time": "2026-01-01 09:02:00",
        "event_price": 110.0,
        "marker_root_l0_idx": 3,
        "first_seen_time": "2026-01-01 09:02:00",
        "warning_time": "2026-01-01 09:02:00",
        "decision_cutoff_time": "2026-01-01 09:02:00",
        "is_backfilled": False,
        "local_audit_only": True,
        "execution_allowed": False,
        "observation": {
            "formal_bsp": False,
            "research_layer": "macd_area_estimate",
            "evidence": {
                "formula": (
                    "2 * current_directional_area "
                    "< reference_directional_area"
                ),
                "reference_directional_area": 10.0,
                "current_directional_area": 3.5,
                "estimated_total_directional_area": 7.0,
                "estimated_area_ratio": 0.7,
                "histogram_peak_rolled_over": True,
            },
        },
    }
    warning_state = {
        "schema_version": "chan_bsp_macd_early_warning_state_v1",
        "open_predictions": [],
        "journal": [
            {
                "prediction_id": "macdpred_1",
                "from_state": "",
                "to_state": "PREDICTION_VISIBLE",
                "decision_cutoff_time": "2026-01-01 09:02:00",
            },
            {
                "prediction_id": "macdpred_1",
                "from_state": "PREDICTION_VISIBLE",
                "to_state": "PREDICTION_REVOKED",
                "decision_cutoff_time": "2026-01-01 09:03:00",
            },
        ],
        "alerts": [warning_alert],
        "blocked_observations": [],
        "current_advisory": {
            "alerted": False,
            "alert": None,
            "visible_prediction_ids": [],
        },
    }
    report = build_replay_report(
        state,
        metadata={
            "symbol": "XAUUSD",
            "causal_checks_run": 8,
            "future_function_violations": 0,
            "restart_idempotency_verified": True,
        },
        observations=observations,
        macd_early_warning_state=warning_state,
    )
    paths = write_online_artifacts(
        output_dir=tmp_path,
        state=state,
        macd_early_warning_state=warning_state,
        report=report,
        observations=observations,
        title="online review",
    )

    assert report["replay_granularity"] == "one_observation_per_closed_base_bar"
    assert report["future_function_violations"] == 0
    assert report["causal_checks_run"] == 8
    assert report["restart_idempotency_verified"] is True
    assert report["outbox_count"] == 1
    assert report["historical_annotation_count"] == 1
    assert report["blocked_observation_count"] == 1
    assert report["macd_early_warning"]["alert_count"] == 1
    assert report["macd_early_warning"]["visible_count"] == 1
    assert report["macd_early_warning"]["revoked_count"] == 1
    assert report["semantic_mapping"]["status"] == "engineering_only"
    assert report["market_structure_snapshot"] == {
        "schema_version": "chan_market_structure_snapshot_v1",
        "status": "ok",
        "bar_close_time": "",
        "close": None,
        "reference_center_id": None,
        "price_position": "ABOVE_CENTER",
        "chan_state": "ABOVE_CENTER_AFTER_THIRD_BUY",
        "entry_authorized": False,
        "ea_export_allowed": False,
    }
    assert report["latencies"][0] == {
        "signal_id": "signal_1",
        "bsp_code": "3B",
        "anchor_to_first_seen_minutes": 1.0,
        "first_seen_to_evidence_minutes": 1.0,
        "evidence_to_signal_minutes": 1.0,
    }
    assert report["historical_discovery_latencies"] == [
        {
            "layer": "formal",
            "event_id": "late",
            "code": "1B",
            "structure_time": "2026-01-01 09:00:00",
            "first_seen_time": "2026-01-01 09:03:00",
            "first_seen_generation": 2,
            "structure_to_first_seen_minutes": 3.0,
            "observation_start_censored": False,
        }
    ]
    assert report["warmup_censored_historical_count"] == 0
    html_text = Path(paths["review_html"]).read_text(encoding="utf-8")
    assert "结构时间" in html_text
    assert "首次观察" in html_text
    assert "证据完成" in html_text
    assert "信号时间" in html_text
    assert "未来函数" in html_text
    assert "BACKFILLED_HISTORICAL_ANCHOR" in html_text
    assert "工程定位证据" in html_text
    assert "本地时钟审计" in html_text
    assert "不可执行" in html_text
    assert "走势代理资格" in html_text
    assert "首次可见延迟" in html_text
    assert "3分钟" in html_text
    assert "未全通过" in html_text
    assert "缺少已确认子级中枢" in html_text
    assert "1S?" in html_text
    assert "面积×2" in html_text
    assert Path(paths["macd_early_warning_state"]).is_file()
    assert Path(paths["macd_early_warning_journal"]).is_file()
    assert Path(paths["macd_early_warning_alerts"]).is_file()
    market_snapshot = json.loads(
        Path(paths["market_structure_snapshot"]).read_text(encoding="utf-8")
    )
    assert market_snapshot == state["market_structure_snapshot"]
    assert isinstance(market_snapshot, dict)
    assert json.loads(Path(paths["report"]).read_text(encoding="utf-8"))["status"] == "complete"


def test_causal_audit_rejects_future_time_root_and_unverified_as_of() -> None:
    from replay_bsp_online_prefixes import audit_causal_snapshot

    checks, violations = audit_causal_snapshot(
        {
            "as_of_root_l0_idx": 5,
            "events": [
                {
                    "event_id": "future",
                    "event_time": "2026-01-01 09:11:00",
                    "critical_leg": {"root_l0_segment_indices": [4, 6]},
                    "as_of": {"root_l0_idx": 6, "verified": False},
                }
            ],
        },
        as_of_bar_close_time="2026-01-01 09:10:00",
    )

    assert checks == 3
    assert {row["kind"] for row in violations} == {
        "event_time_after_cutoff",
        "root_provenance_after_cutoff",
        "event_as_of_contract_mismatch",
    }


def test_causal_audit_rejects_unbound_or_executable_market_snapshot() -> None:
    from replay_bsp_online_prefixes import (
        audit_causal_snapshot,
        audit_online_state_causality,
    )

    snapshot = {
        "schema_version": "chan_market_structure_snapshot_v1",
        "status": "ok",
        "as_of": {
            "bar_close_time": "2026-01-01 09:11:00",
            "root_l0_idx": 6,
            "source_structure_snapshot_revision": "sha256:old",
        },
        "decision": {
            "entry_authorized": True,
            "ea_export_allowed": True,
        },
        "snapshot_revision": "sha256:market",
    }
    checks, violations = audit_causal_snapshot(
        {
            "snapshot_revision": "sha256:current",
            "as_of_root_l0_idx": 5,
            "events": [],
            "market_structure_snapshot": snapshot,
        },
        as_of_bar_close_time="2026-01-01 09:10:00",
    )
    state_checks, state_violations = audit_online_state_causality(
        {
            "outbox": [],
            "market_structure_snapshot": snapshot,
        },
        as_of_bar_close_time="2026-01-01 09:10:00",
    )

    assert checks >= 4
    assert {
        row["kind"] for row in violations
    } == {
        "market_snapshot_clock_mismatch",
        "market_snapshot_root_cutoff_mismatch",
        "market_snapshot_source_revision_mismatch",
        "market_snapshot_execution_isolation_violation",
    }
    assert state_checks >= 2
    assert {
        row["kind"] for row in state_violations
    } == {
        "market_snapshot_clock_mismatch",
        "market_snapshot_execution_isolation_violation",
    }


def test_closed_bar_input_excludes_unproven_last_source_row() -> None:
    from replay_bsp_online_prefixes import select_proven_closed_rows

    rows = [
        {"time": "2026-01-01 09:00:00"},
        {"time": "2026-01-01 09:01:00"},
        {"time": "2026-01-01 09:02:00"},
    ]
    closed, metadata = select_proven_closed_rows(rows)

    assert closed == rows[:2]
    assert metadata == {
        "closure_proof": "strictly_later_source_row_exists",
        "excluded_unproven_tail_rows": 1,
    }


def test_streamed_l0_prefix_journal_validates_sequence_revision_and_clock(
    tmp_path: Path, monkeypatch,
) -> None:
    import replay_bsp_online_prefixes as replay

    rows = [
        {
            "time": f"2026-01-01 09:{minute:02d}:00",
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.5,
            "volume": 1.0,
        }
        for minute in range(12)
    ]
    journal_rows = []
    for prefix_count in (10, 11, 12):
        segments = [
            {
                "idx": 0,
                "dir": "UP",
                "t1": rows[0]["time"],
                "t2": rows[prefix_count - 1]["time"],
            }
        ]
        revision = "sha256:" + hashlib.sha256(
            json.dumps(
                segments,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        journal_rows.append(
            {
                "prefix_bar_count": prefix_count,
                "closed_bar_time": replay._closed_time(
                    rows[prefix_count - 1], "1M"
                ),
                "l0_revision": revision,
                "segment_count": len(segments),
                "segments": segments,
            }
        )

    commands: list[list[str]] = []

    class FakeProcess:
        def __init__(self, command, **kwargs):
            commands.append(list(command))
            self.stdout = io.StringIO(
                "".join(json.dumps(row) + "\n" for row in journal_rows)
            )
            self.stderr = io.StringIO("Done\n")
            self.returncode = None

        def wait(self):
            self.returncode = 0
            return 0

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = -15

        def kill(self):
            self.returncode = -9

    monkeypatch.setattr(replay.subprocess, "Popen", FakeProcess)
    result = list(
        replay.iter_l0_prefix_journal(
            runner=tmp_path / "seg_runner.exe",
            rows=rows,
            warmup_count=10,
            replay_bars=2,
            base_level="1M",
            input_path=tmp_path / "proven_closed_rows.json",
        )
    )

    assert [row["prefix_bar_count"] for row in result] == [10, 11, 12]
    assert "--rows-are-proven-closed" in commands[0]
    assert commands[0][commands[0].index("--output") + 1] == "-"
    assert json.loads(
        (tmp_path / "proven_closed_rows.json").read_text(encoding="utf-8")
    ) == rows


def test_replay_cutoff_selects_historical_prefix_without_losing_closure_proof() -> None:
    from replay_bsp_online_prefixes import select_replay_cutoff_rows

    closed_rows = [
        {"time": "2026-01-01 09:00:00"},
        {"time": "2026-01-01 09:01:00"},
        {"time": "2026-01-01 09:02:00"},
        {"time": "2026-01-01 09:03:00"},
    ]

    selected, metadata = select_replay_cutoff_rows(
        closed_rows,
        end_time="2026-01-01 09:02:00",
    )

    assert selected == closed_rows[:3]
    assert metadata == {
        "requested_end_time": "2026-01-01 09:02:00",
        "selected_end_time": "2026-01-01 09:02:00",
        "selected_closed_row_count": 3,
        "historical_cutoff_applied": True,
    }


def test_replay_closed_time_uses_configured_hour_and_day_periods() -> None:
    import pytest

    from replay_bsp_online_prefixes import _closed_time

    row = {"time": "2026-01-01 09:00:00"}
    assert _closed_time(row, "1M") == "2026-01-01 09:01:00"
    assert _closed_time(row, "1H") == "2026-01-01 10:00:00"
    assert _closed_time(row, "4H") == "2026-01-01 13:00:00"
    assert _closed_time(row, "1D") == "2026-01-02 09:00:00"
    with pytest.raises(ValueError, match="unsupported base level"):
        _closed_time(row, "2H")


def test_official_structure_cache_tracks_invalid_revision_and_recovers_to_prior_hash() -> None:
    from replay_bsp_online_prefixes import resolve_official_structure_prefix

    build_calls: list[str] = []

    def build(
        segments: Sequence[Mapping[str, Any]],
    ) -> Mapping[str, Any]:
        revision = str(segments[0]["revision"])
        build_calls.append(revision)
        return {"manifest": {"revision": revision}}

    def validate(bundle: Mapping[str, Any]) -> Mapping[str, Any]:
        revision = str(dict(bundle["manifest"])["revision"])
        return {
            "passed": revision == "A",
            "errors": [] if revision == "A" else ["quality gate contains severe anomalies"],
        }

    cached_revision: str | None = None
    official: Mapping[str, Any] = {}
    validation: Mapping[str, Any] = {}
    observed: list[tuple[str, bool, bool]] = []
    for revision in ("A", "B", "B", "A"):
        official, validation, cached_revision, recomputed = (
            resolve_official_structure_prefix(
                l0_segments=[{"revision": revision}],
                l0_revision=revision,
                cached_l0_revision=cached_revision,
                cached_official=official,
                cached_validation=validation,
                build_bundle=build,
                validate_bundle=validate,
            )
        )
        observed.append(
            (
                str(dict(official["manifest"])["revision"]),
                bool(validation["passed"]),
                recomputed,
            )
        )

    assert build_calls == ["A", "B", "A"]
    assert observed == [
        ("A", True, True),
        ("B", False, True),
        ("B", False, False),
        ("A", True, True),
    ]


def test_downstream_bundle_failure_details_fail_closed_and_preserve_diagnostics() -> None:
    from replay_bsp_online_prefixes import downstream_bundle_failure_details

    assert (
        downstream_bundle_failure_details(
            {
                "status": "ok",
                "input_validation": {"passed": True},
            },
            lane="formal",
        )
        is None
    )

    details = downstream_bundle_failure_details(
        {
            "status": "warning",
            "reason": "macd_metrics_unavailable",
            "input_validation": {"passed": True},
            "macd_diagnostics": {
                "status": "unavailable",
                "errors": ["missing current-prefix MACD row"],
            },
        },
        lane="formal",
    )
    assert details == {
        "lane": "formal",
        "status": "warning",
        "reason": "macd_metrics_unavailable",
        "input_validation": {"passed": True},
        "macd_diagnostics": {
            "status": "unavailable",
            "errors": ["missing current-prefix MACD row"],
        },
    }

    invalid_contract = downstream_bundle_failure_details(
        {
            "status": "ok",
            "input_validation": {
                "passed": False,
                "errors": ["quality gate contains severe anomalies"],
            },
        },
        lane="formal",
    )
    assert invalid_contract is not None
    assert invalid_contract["reason"] == "input_validation_not_passed"
    assert invalid_contract["input_validation"]["passed"] is False


def test_runtime_checkpoint_cadence_keeps_first_periodic_and_forced_snapshots() -> None:
    from replay_bsp_online_prefixes import runtime_checkpoint_due

    assert runtime_checkpoint_due(generation_seq=1, cadence=250) is True
    assert runtime_checkpoint_due(generation_seq=249, cadence=250) is False
    assert runtime_checkpoint_due(generation_seq=250, cadence=250) is True
    assert runtime_checkpoint_due(generation_seq=251, cadence=250) is False
    assert (
        runtime_checkpoint_due(
            generation_seq=251,
            cadence=250,
            force=True,
        )
        is True
    )
    import pytest

    with pytest.raises(ValueError, match="cadence"):
        runtime_checkpoint_due(generation_seq=1, cadence=0)


def test_replay_report_exposes_additive_evaluation_path_counts() -> None:
    from replay_bsp_online_prefixes import build_replay_report

    report = build_replay_report(
        {
            "signal_journal": [],
            "outbox": [],
            "historical_annotations": [],
            "realtime_first_class_anchor_ledger": [],
            "blocked_observations": [],
            "market_structure_snapshot": {},
        },
        metadata={
            "replay_mode": "causal-hybrid",
            "full_evaluation_count": 1,
            "light_evaluation_count": 1,
            "non_causal_evaluation_count": 0,
        },
        observations=[
            {
                "evaluation_path": "FULL",
                "evaluation_reason": "warmup",
                "bundle_build_elapsed_ms": 10.0,
            },
            {
                "evaluation_path": "LIGHT",
                "evaluation_reason": "safe_idle_prefix",
                "bundle_build_elapsed_ms": 1.0,
            },
        ],
    )

    assert report["replay_mode"] == "causal-hybrid"
    assert report["causal_status"] == "CAUSAL"
    assert report["evaluation_path_counts"] == {"FULL": 1, "LIGHT": 1}
    assert report["full_evaluation_count"] == 1
    assert report["light_evaluation_count"] == 1
    assert report["evaluation_reason_counts"] == {
        "warmup": 1,
        "safe_idle_prefix": 1,
    }


def test_replay_report_rejects_metadata_path_count_mismatch() -> None:
    from replay_bsp_online_prefixes import build_replay_report
    import pytest

    with pytest.raises(ValueError, match="full_evaluation_count"):
        build_replay_report(
            {
                "signal_journal": [],
                "outbox": [],
                "historical_annotations": [],
                "realtime_first_class_anchor_ledger": [],
                "blocked_observations": [],
                "market_structure_snapshot": {},
            },
            metadata={
                "replay_mode": "causal-hybrid",
                "full_evaluation_count": 2,
                "light_evaluation_count": 0,
                "non_causal_evaluation_count": 0,
            },
            observations=[{"evaluation_path": "FULL"}],
        )


def test_final_segment_artifact_contract_is_non_causal_and_online_isolated() -> None:
    from chan_bsp.online.replay_scheduler import (
        EvaluationPath,
        ReplayMode,
        ReplayScheduler,
    )

    decision = ReplayScheduler(mode=ReplayMode.FINAL_SEGMENT).decide(
        prefix_count=20,
        warmup_count=10,
        l0_revision="sha256:final",
        previous_l0_revision="sha256:prior",
    )
    assert decision.path is EvaluationPath.NON_CAUSAL
    assert decision.causal_status == "NON_CAUSAL"
    assert decision.requires_bundle is False


def test_strict_and_hybrid_replays_have_same_prefix_semantics(tmp_path: Path) -> None:
    """The optimisation may change only evaluation metadata, never decisions."""

    import argparse
    import csv
    import json

    from replay_bsp_online_prefixes import replay

    runner = ROOT / "rust_core" / "target" / "release" / "seg_runner.exe"
    if not runner.is_file():
        import pytest

        pytest.skip("seg_runner.exe is not available")
    fixture = (
        ROOT
        / "rust_core"
        / "chan-core-2026-final"
        / "test_data"
        / "sync_test"
        / "EURUSD_1M_klines.csv"
    )
    with fixture.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))[-220:]
    input_path = tmp_path / "rows.json"
    input_path.write_text(json.dumps(rows), encoding="utf-8")

    def run(mode: str, output_dir: Path) -> dict:
        return replay(
            argparse.Namespace(
                mode=mode,
                klines=input_path,
                output_dir=output_dir,
                symbol="EURUSD",
                base_level="1M",
                warmup_bars=100,
                replay_bars=10,
                end_time="",
                restart_at=5,
                state_checkpoint_every=1,
                seg_runner=runner,
            )
        )

    strict = run("strict-bar", tmp_path / "strict")
    hybrid = run("causal-hybrid", tmp_path / "hybrid")
    assert strict["report"]["observation_count"] == hybrid["report"]["observation_count"]
    assert strict["report"]["future_function_violations"] == 0
    assert hybrid["report"]["future_function_violations"] == 0
    assert strict["report"]["outbox_count"] == hybrid["report"]["outbox_count"]
    assert strict["report"]["counts"] == hybrid["report"]["counts"]
    assert hybrid["report"]["light_evaluation_count"] >= 0
    strict_obs = [
        json.loads(line)
        for line in (tmp_path / "strict" / "prefix_observations.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    hybrid_obs = [
        json.loads(line)
        for line in (tmp_path / "hybrid" / "prefix_observations.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert [row["semantic_state_fingerprint"] for row in strict_obs] == [
        row["semantic_state_fingerprint"] for row in hybrid_obs
    ]
    ignored = {
        "replay_mode",
        "evaluation_path",
        "evaluation_reason",
        "causal_status",
        "scheduler_elapsed_ms",
        "bundle_build_elapsed_ms",
        "full_evaluation_count",
        "light_evaluation_count",
        "non_causal_evaluation_count",
        "official_structure_recomputed",
    }
    assert [
        {key: value for key, value in row.items() if key not in ignored}
        for row in strict_obs
    ] == [
        {key: value for key, value in row.items() if key not in ignored}
        for row in hybrid_obs
    ]


def test_real_xauusd_hybrid_forces_full_through_active_prewatch_and_matches_strict(
    tmp_path: Path,
) -> None:
    """Frozen XAUUSD evidence guards the pending-diagnostic scheduling edge."""

    import argparse
    import json

    from replay_bsp_online_prefixes import replay

    runner = ROOT / "rust_core" / "target" / "release" / "seg_runner.exe"
    fixture = (
        ROOT
        / "output"
        / "xauusd_online_prefix_replay_20260728"
        / "XAUUSD_1M_real_frozen_last_60002_klines.json"
    )
    if not runner.is_file() or not fixture.is_file():
        pytest.skip("real XAUUSD frozen fixture or seg_runner.exe is not available")

    def run(mode: str, output_dir: Path) -> dict:
        return replay(
            argparse.Namespace(
                mode=mode,
                klines=fixture,
                output_dir=output_dir,
                symbol="XAUUSD",
                base_level="1M",
                warmup_bars=12000,
                replay_bars=20,
                end_time="2026-07-17 13:55:00",
                restart_at=10,
                state_checkpoint_every=1,
                seg_runner=runner,
            )
        )

    strict = run("strict-bar", tmp_path / "strict-real")
    hybrid = run("causal-hybrid", tmp_path / "hybrid-real")
    assert strict["report"]["observation_count"] == 21
    assert hybrid["report"]["observation_count"] == 21
    assert strict["report"]["evaluation_path_counts"] == {"FULL": 21}
    assert hybrid["report"]["light_evaluation_count"] > 0
    assert hybrid["report"]["future_function_violations"] == 0
    assert strict["report"]["macd_prewatch"]["evaluated_status_counts"] == hybrid[
        "report"
    ]["macd_prewatch"]["evaluated_status_counts"]
    strict_obs = [
        json.loads(line)
        for line in (tmp_path / "strict-real" / "prefix_observations.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    hybrid_obs = [
        json.loads(line)
        for line in (tmp_path / "hybrid-real" / "prefix_observations.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert [row["semantic_state_fingerprint"] for row in strict_obs] == [
        row["semantic_state_fingerprint"] for row in hybrid_obs
    ]
    from replay_bsp_online_prefixes import _normalize_replay_semantics

    strict_state = json.loads(
        (tmp_path / "strict-real" / "online_state.json")
        .read_text(encoding="utf-8")
    )
    hybrid_state = json.loads(
        (tmp_path / "hybrid-real" / "online_state.json")
        .read_text(encoding="utf-8")
    )
    assert _normalize_replay_semantics(strict_state) == _normalize_replay_semantics(
        hybrid_state
    )
    for state_name in (
        "macd_early_warning_state.json",
        "macd_prewatch_state.json",
    ):
        strict_lane = json.loads(
            (tmp_path / "strict-real" / state_name)
            .read_text(encoding="utf-8")
        )
        hybrid_lane = json.loads(
            (tmp_path / "hybrid-real" / state_name)
            .read_text(encoding="utf-8")
        )
        assert _normalize_replay_semantics(strict_lane) == _normalize_replay_semantics(
            hybrid_lane
        )
    # Once a PREWATCH setup exists at 13:53, both the current and next
    # prefixes must be FULL until the diagnostics are empty again.
    by_time = {
        row["as_of_bar_close_time"]: row["evaluation_path"]
        for row in hybrid_obs
    }
    assert by_time["2026-07-17 13:53:00"] == "FULL"
    assert by_time["2026-07-17 13:54:00"] == "FULL"


def _fingerprint_fixture() -> tuple[dict[str, Any], ...]:
    """Minimal semantic state with every revision family in the fingerprint."""

    return (
        {
            "snapshot_revision": "snapshot-A",
            "center_revision": "center-A",
            "rules_revision": "rules-A",
            "event_revision": "event-A",
        },
        {
            "formal_setup": {"event_revision": "setup-A"},
            "revision_history": [{"event_revision": "history-A"}],
            "signal_journal": [{"event_revision": "signal-A"}],
            "realtime_first_class_anchor_ledger": [
                {"event_revision": "ledger-A"}
            ],
            "snapshot_revision": "formal-snapshot-A",
            "center_revision": "formal-center-A",
            "rules_revision": "formal-rules-A",
        },
        {
            "rules_revision": "macd-rules-A",
            "snapshot_revision": "macd-snapshot-A",
            "revision_history": [{"event_revision": "macd-history-A"}],
        },
        {
            "rules_revision": "prewatch-rules-A",
            "snapshot_revision": "prewatch-snapshot-A",
        },
        {
            "event_revision": "bundle-event-A",
            "snapshot_revision": "bundle-snapshot-A",
            "center_revision": "bundle-center-A",
            "rules_revision": "bundle-rules-A",
            "events": [{"event_revision": "event-row-A"}],
            "historical_morphology_events": [],
            "prospective_tail_setups": [],
            "prewatch_tail_setups": [],
            "prospective_tail_diagnostics": {"status": "ok"},
            "macd_early_warning_observations": [],
            "macd_early_warning_diagnostics": {"status": "ok"},
            "macd_prewatch_warning_observations": [],
            "macd_prewatch_warning_diagnostics": {"status": "ok"},
            "pending_diagnostics": [],
        },
    )


def _set_path(mapping: dict[str, Any], path: tuple[str, ...], value: Any) -> None:
    target: Any = mapping
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value


@pytest.mark.parametrize(
    "section,path",
    [
        (0, ("snapshot_revision",)),
        (0, ("center_revision",)),
        (0, ("rules_revision",)),
        (0, ("event_revision",)),
        (1, ("formal_setup", "event_revision")),
        (1, ("revision_history", 0, "event_revision")),
        (1, ("signal_journal", 0, "event_revision")),
        (1, ("realtime_first_class_anchor_ledger", 0, "event_revision")),
        (2, ("rules_revision",)),
        (2, ("snapshot_revision",)),
        (3, ("rules_revision",)),
        (4, ("event_revision",)),
        (4, ("snapshot_revision",)),
        (4, ("center_revision",)),
        (4, ("rules_revision",)),
    ],
)
def test_semantic_fingerprint_is_sensitive_to_all_revision_families(
    section: int, path: tuple[Any, ...]
) -> None:
    """Revision changes are semantic evidence, not scheduling metadata."""

    from replay_bsp_online_prefixes import _semantic_replay_fingerprint

    observation, formal, warning, prewatch, bundle = _fingerprint_fixture()
    baseline = _semantic_replay_fingerprint(
        observation=observation,
        formal_state=formal,
        warning_state=warning,
        prewatch_state=prewatch,
        event_bundle=bundle,
    )
    states = [deepcopy(value) for value in (observation, formal, warning, prewatch, bundle)]
    variant = states[section]
    if len(path) == 1:
        _set_path(variant, path, "rev-B")
    else:
        # The tuple contains one integer list index for the journal fixture.
        parent = variant[path[0]]
        for key in path[1:-1]:
            parent = parent[key]
        parent[path[-1]] = "rev-B"
    changed = _semantic_replay_fingerprint(
        observation=states[0],
        formal_state=states[1],
        warning_state=states[2],
        prewatch_state=states[3],
        event_bundle=states[4],
    )
    assert changed != baseline


def test_replay_ledger_lifecycle_forces_next_full_and_consumes_new_anchor() -> None:
    """The replay coordinator must observe the post-FULL ledger edge."""

    from chan_bsp.online.replay_scheduler import EvaluationPath, ReplayMode, ReplayScheduler
    from replay_bsp_online_prefixes import (
        _commit_full_bundle_scheduler_facts,
        _ledger_changed_since_full_bundle,
        _ledger_fingerprint,
    )

    idle_bundle = {
        "events": [],
        "prospective_tail_setups": [],
        "prewatch_tail_setups": [],
        "macd_early_warning_observations": [],
        "macd_prewatch_warning_observations": [],
        "pending_diagnostics": [],
        "prospective_tail_diagnostics": {
            "status": "ok",
            "reason": "",
            "raw_setup_count": 0,
            "watch_setup_count": 0,
            "prewatch_setup_count": 0,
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
    old_ledger = [{"signal_id": "1B-old", "event_revision": "rev-A"}]
    old_fp = _ledger_fingerprint(old_ledger)

    # The FULL builder consumes the old ledger.  The commit is deliberately
    # before the observer mutates its state on the same prefix.
    bundle_fp, activity = _commit_full_bundle_scheduler_facts(
        bundle=idle_bundle,
        consumed_ledger_fingerprint=old_fp,
        bundle_failure=None,
        prior_bundle_ledger_fingerprint=None,
        prior_activity=None,
    )
    assert bundle_fp == old_fp

    # Same-prefix observer effect: a realtime 1B/1S anchor is now visible.
    observed_ledger = [
        *old_ledger,
        {"signal_id": "1S-new", "event_revision": "rev-B"},
    ]
    current_fp = _ledger_fingerprint(observed_ledger)
    assert bundle_fp == old_fp  # the consumed input remains the old ledger
    ledger_changed = _ledger_changed_since_full_bundle(
        current_ledger_fingerprint=current_fp,
        bundle_ledger_fingerprint=bundle_fp,
    )
    decision = ReplayScheduler(mode=ReplayMode.CAUSAL_HYBRID).decide(
        prefix_count=13,
        warmup_count=10,
        l0_revision="sha256:unchanged",
        previous_l0_revision="sha256:unchanged",
        ledger_changed=ledger_changed,
        last_full_bundle_activity=activity,
    )
    assert decision.path is EvaluationPath.FULL
    assert decision.reason == "ledger_changed"

    # The forced FULL now consumes the new ledger; a following unchanged
    # prefix has no lifecycle change to report.
    new_fp, new_activity = _commit_full_bundle_scheduler_facts(
        bundle=idle_bundle,
        consumed_ledger_fingerprint=current_fp,
        bundle_failure=None,
        prior_bundle_ledger_fingerprint=bundle_fp,
        prior_activity=activity,
    )
    assert new_fp == current_fp
    assert new_fp != old_fp
    assert new_activity == activity
    assert not _ledger_changed_since_full_bundle(
        current_ledger_fingerprint=current_fp,
        bundle_ledger_fingerprint=new_fp,
    )

