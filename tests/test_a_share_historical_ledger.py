from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths  # noqa: E402

add_project_paths()

from a_share_scanner.historical_ledger import (
    LEDGER_MODE,
    HistoricalLedger,
    LedgerBootstrapRequired,
    LedgerCollisionError,
    LedgerTerminalStateError,
    LedgerCoverageError,
    LedgerGenerationMismatch,
    LedgerIntegrityError,
    build_historical_ledger_payload,
    historical_rules_fingerprint,
    validate_ledger_proposal,
)
from chan_bsp.events import BSP_RULES_REVISION, bsp_event_revision
from a_share.run_daily_recommendation import _merge_historical_candidates
from a_share_scanner.report import write_daily_reports


TEST_RULES = historical_rules_fingerprint()


def _complete_bootstrap(
    ledger: HistoricalLedger,
    *,
    base_generation: str = "g1",
    rules_fingerprint: str = TEST_RULES,
) -> str:
    """Create the explicit baseline, then commit its empty retrospective snapshot."""
    ledger.bootstrap(
        base_generation=base_generation,
        rules_fingerprint=rules_fingerprint,
        explicit=True,
        no_send=True,
    )
    ledger.propose(
        run_id="bootstrap-baseline",
        trade_date="2026-08-02",
        base_generation=base_generation,
        rules_fingerprint=rules_fingerprint,
        events=[],
        coverage_passed=True,
        mode=LEDGER_MODE,
    )
    committed = ledger.commit(
        run_id="bootstrap-baseline",
        terminal_status="SUCCEEDED",
        delivery_state="SENT",
    )
    return str(committed["generation"])


def _generation(ledger: HistoricalLedger) -> str:
    return str(ledger.metadata()["generation"])


def _event(
    *,
    revision: str = "r1",
    lane: str = "historical_morphology",
    strict: bool = False,
) -> dict[str, object]:
    event: dict[str, object] = {
        "symbol": "sh.600000",
        "event_id": "event-1",
        "event_revision": revision,
        "analysis_lane": lane,
        "bsp_code": "2B",
        "bsp_family": "second",
        "side": "buy",
        "target_level": "L1",
        "event_time": "2026-08-03T14:55:00+08:00",
        "event_price": 10.0,
        "market_data_date": "2026-08-03",
        "market_data_time": "2026-08-03T15:00:00+08:00",
        "trade_date": "2026-08-03",
        "first_observed_trade_date": "2026-08-03",
        "first_observed_at": "2026-08-03T15:00:00+08:00",
        "first_observed_market_data_time": "2026-08-03T15:00:00+08:00",
    }
    if strict:
        event.update(
            {
                "analysis_state": "MORPHOLOGY_CONFIRMED",
                "state": "MORPHOLOGY_CONFIRMED",
                "formal_bsp": True,
                "historical_morphology": {"status": "CONFIRMED"},
                "interval_nesting": {"status": "NOT_REQUIRED"},
                "actionability": {"status": "HISTORICAL_ANALYSIS_ONLY"},
                "trigger": {"status": "NOT_APPLICABLE"},
                "revisions": {"bsp_rules_revision": BSP_RULES_REVISION},
                "anchor_first_event": {
                    "critical_source_fingerprint": "src-center-event-1"
                },
                "departure_leg": {"source_fingerprint": "src-leave-event-1"},
                "critical_leg": {
                    "root_l0_segment_indices": [1],
                    "source_fingerprint": "src-critical-event-1",
                },
                "as_of": {"root_l0_idx": 3},
            }
        )
        event["event_revision"] = bsp_event_revision(
            {
                key: value
                for key, value in event.items()
                if key
                not in {
                    "market_data_date",
                    "market_data_time",
                    "trade_date",
                    "first_observed_trade_date",
                    "first_observed_at",
                    "first_observed_market_data_time",
                }
            }
        )
    return event


def test_bootstrap_propose_commit_is_append_only_and_revision_idempotent(tmp_path: Path) -> None:
    ledger = HistoricalLedger(tmp_path / "historical.sqlite")
    with pytest.raises(LedgerBootstrapRequired):
        ledger.propose(
            run_id="not-bootstrapped",
            trade_date="2026-08-03",
            base_generation="g1",
            rules_fingerprint=TEST_RULES,
            events=[_event()],
            coverage_passed=True,
        )
    generation = _complete_bootstrap(ledger)
    ledger.propose(
        run_id="run-1",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[_event()],
        coverage_passed=True,
    )
    with pytest.raises(LedgerTerminalStateError):
        ledger.commit(run_id="run-1", terminal_status="DELIVERY_UNCERTAIN", delivery_state="UNCERTAIN")
    ledger.commit(run_id="run-1", terminal_status="SUCCEEDED", delivery_state="SENT")
    # A changed raw revision appends an observation but never rewrites the
    # frozen first observation.
    generation = _generation(ledger)
    ledger.propose(
        run_id="run-2",
        trade_date="2026-08-04",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[_event(revision="r2")],
        coverage_passed=True,
    )
    ledger.commit(run_id="run-2", terminal_status="SUCCEEDED", delivery_state="SENT")
    rows = ledger.read_events()
    assert len(rows) == 1
    assert rows[0]["event_revision"] == "r1"
    assert ledger.integrity_check()["ok"] is True


def test_history_rejects_current_lane_and_stable_claim_collision(tmp_path: Path) -> None:
    ledger = HistoricalLedger(tmp_path / "historical.sqlite")
    generation = _complete_bootstrap(ledger)
    with pytest.raises(Exception, match="current_growth"):
        ledger.propose(
            run_id="current",
            trade_date="2026-08-03",
            base_generation=generation,
            rules_fingerprint=TEST_RULES,
            events=[_event(lane="current_growth")],
            coverage_passed=True,
        )
    ledger.propose(
        run_id="run-1",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[_event()],
        coverage_passed=True,
    )
    ledger.commit(run_id="run-1", terminal_status="SUCCEEDED", delivery_state="SENT")
    generation = _generation(ledger)
    collision = dict(_event(), symbol="sz.000001")
    ledger.propose(
        run_id="run-2",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[collision],
        coverage_passed=True,
    )
    with pytest.raises(LedgerCollisionError):
        ledger.commit(run_id="run-2", terminal_status="SUCCEEDED", delivery_state="SENT")


def test_proposal_builder_separates_history_from_current() -> None:
    payload = build_historical_ledger_payload(
        {
            "publishable": True,
            "coverage_gate": {"passed": True},
            "coverage": {"causal_observer_capability": "disabled"},
            "results": [
                {
                    "ok": True,
                    "symbol": "sh.600000",
                    "market_data_date": "2026-08-03",
                    "market_data_time": "2026-08-03T15:00:00+08:00",
                    "historical_morphology_events": [_event(strict=True)],
                    "current_growth_events": [],
                }
            ],
        },
        trade_date="2026-08-03",
        run_id="run-1",
        base_generation="g1",
        rules_fingerprint=TEST_RULES,
    )
    assert payload["current_growth_isolated"] is True
    assert payload["event_count"] == 1
    assert json.loads(json.dumps(payload, ensure_ascii=False))["events"][0]["analysis_lane"] == "historical_morphology"


def test_proposal_claim_projection_is_bound_to_normalized_raw_event() -> None:
    proposal = build_historical_ledger_payload(
        {
            "publishable": True,
            "coverage_gate": {"passed": True},
            "coverage": {"causal_observer_capability": "disabled"},
            "results": [
                {
                    "ok": True,
                    "symbol": "sh.600000",
                    "market_data_date": "2026-08-03",
                    "market_data_time": "2026-08-03T15:00:00+08:00",
                    "historical_morphology_events": [_event(strict=True)],
                    "current_growth_events": [],
                }
            ],
        },
        trade_date="2026-08-03",
        run_id="claim-binding",
        base_generation="g1",
        rules_fingerprint=TEST_RULES,
    )
    tampered = json.loads(json.dumps(proposal, ensure_ascii=False))
    tampered["events"][0]["claim"]["bsp_code"] = "1S"
    with pytest.raises(LedgerIntegrityError, match="claim projection mismatch|digest mismatch"):
        validate_ledger_proposal(tampered, base_generation="g1", rules_fingerprint=TEST_RULES, mode="production")


def test_builder_binds_result_trade_date_and_raw_cutoff_fields() -> None:
    result = {
        "ok": True,
        "symbol": "sh.600000",
        "trade_date": "2026-08-04",
        "market_data_date": "2026-08-03",
        "market_data_time": "2026-08-03T15:00:00+08:00",
        "historical_morphology_events": [_event(strict=True)],
        "current_growth_events": [],
    }
    with pytest.raises(LedgerIntegrityError, match="trade_date"):
        build_historical_ledger_payload(
            {
                "publishable": True,
                "coverage_gate": {"passed": True},
                "coverage": {"causal_observer_capability": "disabled"},
                "results": [result],
            },
            trade_date="2026-08-03",
            run_id="bad-result-date",
            base_generation="g1",
            rules_fingerprint=TEST_RULES,
        )


def test_tmp210_to_211_removed_event_remains_and_update_delete_are_blocked(tmp_path: Path) -> None:
    ledger = HistoricalLedger(tmp_path / "historical.sqlite")
    generation = _complete_bootstrap(ledger)
    first = _event()
    second = dict(_event(), event_id="event-2")
    ledger.propose(
        run_id="tmp210",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[first, second],
        coverage_passed=True,
    )
    ledger.commit(run_id="tmp210", terminal_status="SUCCEEDED", delivery_state="SENT")
    # The next snapshot (tmp211) has only event-1.  No delete/reconciliation
    # is allowed to erase event-2 from a historical ledger.
    generation = _generation(ledger)
    ledger.propose(
        run_id="tmp211",
        # Same-date revision: publication must retain the frozen rows.
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[first],
        coverage_passed=True,
    )
    ledger.commit(run_id="tmp211", terminal_status="SUCCEEDED", delivery_state="SENT")
    assert {row["event_id"] for row in ledger.read_events()} == {"event-1", "event-2"}
    import sqlite3

    connection = sqlite3.connect(tmp_path / "historical.sqlite")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        connection.execute("UPDATE historical_events SET raw_json='{}'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        connection.execute("DELETE FROM historical_events")
    connection.close()


def test_tmp210_to_211_reports_keep_removed_event_and_first_observation_date(
    tmp_path: Path,
) -> None:
    """A later snapshot may omit an event, but published history remains visible."""
    ledger = HistoricalLedger(tmp_path / "historical.sqlite")
    generation = _complete_bootstrap(ledger)
    first = _event()
    second = dict(_event(), event_id="event-2")
    ledger.propose(
        run_id="tmp210",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[first, second],
        coverage_passed=True,
    )
    generation = ledger.commit(
        run_id="tmp210", terminal_status="SUCCEEDED", delivery_state="SENT"
    )["generation"]
    rows = ledger.read_events(rules_fingerprint=TEST_RULES)
    first_report = _merge_historical_candidates(
        {"candidates": []}, ledger_rows=rows, proposal=None
    )
    write_daily_reports(
        scan={"candidates": first_report, "results": [], "counts": {}, "analysis_lane_counts": {}},
        output_dir=tmp_path / "reports",
        trade_date="2026-08-03",
    )

    ledger.propose(
        run_id="tmp211",
        trade_date="2026-08-04",
        base_generation=str(generation),
        rules_fingerprint=TEST_RULES,
        events=[first],
        coverage_passed=True,
    )
    ledger.commit(run_id="tmp211", terminal_status="SUCCEEDED", delivery_state="SENT")
    second_report = _merge_historical_candidates(
        {"candidates": []},
        ledger_rows=ledger.read_events(rules_fingerprint=TEST_RULES),
        proposal=None,
        trade_date="2026-08-03",
    )
    write_daily_reports(
        scan={"candidates": second_report, "results": [], "counts": {}, "analysis_lane_counts": {}},
        output_dir=tmp_path / "reports",
        trade_date="2026-08-03",
    )
    payload = json.loads(
        (tmp_path / "reports" / "2026-08-03" / "daily_candidates.json").read_text(
            encoding="utf-8"
        )
    )
    by_id = {str(row["event_id"]): row for row in payload["candidates"]}
    assert set(by_id) == {"event-1", "event-2"}
    assert by_id["event-2"]["first_observed_trade_date"] == "2026-08-03"


def test_old_historical_identity_cannot_reenter_current_lane_next_day(tmp_path: Path) -> None:
    ledger = HistoricalLedger(tmp_path / "historical.sqlite")
    generation = _complete_bootstrap(ledger)
    ledger.propose(
        run_id="old-history",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[_event()],
        coverage_passed=True,
    )
    ledger.commit(run_id="old-history", terminal_status="SUCCEEDED", delivery_state="SENT")
    with pytest.raises(LedgerIntegrityError, match="overlap"):
        _merge_historical_candidates(
            {
                "candidates": [
                    {
                        "symbol": "SH.600000",
                        "event_id": "event-1",
                        "analysis_lane": "current_growth",
                    }
                ]
            },
            ledger_rows=ledger.read_events(rules_fingerprint=TEST_RULES),
            proposal=None,
            trade_date="2026-08-04",
        )


def test_cross_day_revision_updates_observation_but_today_report_lane_is_empty(
    tmp_path: Path,
) -> None:
    ledger = HistoricalLedger(tmp_path / "historical.sqlite")
    generation = _complete_bootstrap(ledger)
    first = _event(revision="r1")
    ledger.propose(
        run_id="cross-day-r1",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[first],
        coverage_passed=True,
    )
    generation = str(
        ledger.commit(
            run_id="cross-day-r1",
            terminal_status="SUCCEEDED",
            delivery_state="SENT",
        )["generation"]
    )
    revised = dict(
        first,
        event_revision="r2",
        name="revised",
        market_data_date="2026-08-04",
        market_data_time="2026-08-04T15:00:00+08:00",
        trade_date="2026-08-04",
    )
    ledger.propose(
        run_id="cross-day-r2",
        trade_date="2026-08-04",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[revised],
        coverage_passed=True,
    )
    ledger.commit(
        run_id="cross-day-r2",
        terminal_status="SUCCEEDED",
        delivery_state="SENT",
    )
    rows = _merge_historical_candidates(
        {"candidates": []},
        ledger_rows=ledger.read_events(rules_fingerprint=TEST_RULES),
        proposal=None,
        trade_date="2026-08-04",
    )
    assert rows == []
    assert len(ledger.read_events(rules_fingerprint=TEST_RULES)) == 1

    # The next generation remains usable; the observation append did not
    # contaminate the current-day report identity lane.
    assert ledger.metadata()["generation"]


def test_stale_generation_proposal_is_rejected_after_commit(tmp_path: Path) -> None:
    ledger = HistoricalLedger(tmp_path / "historical.sqlite")
    stale_generation = _complete_bootstrap(ledger)
    ledger.propose(
        run_id="advance-generation",
        trade_date="2026-08-03",
        base_generation=stale_generation,
        rules_fingerprint=TEST_RULES,
        events=[_event()],
        coverage_passed=True,
    )
    ledger.commit(run_id="advance-generation", terminal_status="SUCCEEDED", delivery_state="SENT")
    with pytest.raises(LedgerGenerationMismatch):
        ledger.propose(
            run_id="stale-proposal",
            trade_date="2026-08-04",
            base_generation=stale_generation,
            rules_fingerprint=TEST_RULES,
            events=[dict(_event(), event_id="stale-event")],
            coverage_passed=True,
        )


def test_generation_rules_and_failure_delivery_gates(tmp_path: Path) -> None:
    ledger = HistoricalLedger(tmp_path / "historical.sqlite")
    with pytest.raises(LedgerBootstrapRequired):
        ledger.bootstrap(base_generation="g1", rules_fingerprint=TEST_RULES, explicit=True, no_send=False)
    generation = _complete_bootstrap(ledger)
    with pytest.raises(LedgerGenerationMismatch):
        ledger.propose(
            run_id="wrong-generation",
            trade_date="2026-08-03",
            base_generation="g2",
            rules_fingerprint=TEST_RULES,
            events=[_event()],
            coverage_passed=True,
        )
    with pytest.raises(LedgerCoverageError):
        ledger.propose(
            run_id="coverage-fail",
            trade_date="2026-08-03",
            base_generation=generation,
            rules_fingerprint=TEST_RULES,
            events=[_event()],
            coverage_passed=False,
        )
    ledger.propose(
        run_id="failed-run",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[_event()],
        coverage_passed=True,
    )
    with pytest.raises(LedgerTerminalStateError):
        ledger.commit(run_id="failed-run", terminal_status="FAILED", delivery_state="NOT_SENT")
    with pytest.raises(LedgerTerminalStateError):
        ledger.commit(run_id="failed-run", terminal_status="SUCCEEDED", delivery_state="DELIVERY_UNCERTAIN")
    assert ledger.read_events() == []


def test_succeeded_commit_recovery_exactly_once(tmp_path: Path) -> None:
    ledger = HistoricalLedger(tmp_path / "historical.sqlite")
    generation = _complete_bootstrap(ledger)
    ledger.propose(
        run_id="crashed-after-success",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[_event()],
        coverage_passed=True,
    )
    assert ledger.recover_pending() == ["crashed-after-success"]
    recovered = ledger.recover_successful(["crashed-after-success"], delivery_state="SENT")
    assert recovered and recovered[0]["status"] == "SUCCEEDED"
    again = ledger.recover_successful(["crashed-after-success"], delivery_state="SENT")
    assert again and again[0]["idempotent"] is True
    assert len(ledger.read_events()) == 1


def test_same_raw_revision_collision_and_schema_mismatch_fail_closed(tmp_path: Path) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger = HistoricalLedger(ledger_path)
    generation = _complete_bootstrap(ledger)
    first = dict(_event(revision="r1"), name="A")
    ledger.propose(
        run_id="run-1",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[first],
        coverage_passed=True,
    )
    ledger.commit(run_id="run-1", terminal_status="SUCCEEDED", delivery_state="SENT")
    # A new raw revision may append an observation while the stable claim
    # remains unchanged.  The generation returned by the first commit is the
    # only valid CAS base for the next proposal.
    generation = _generation(ledger)
    revised = dict(first, event_revision="r2", name="A")
    ledger.propose(
        run_id="run-2",
        trade_date="2026-08-04",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[revised],
        coverage_passed=True,
    )
    ledger.commit(run_id="run-2", terminal_status="SUCCEEDED", delivery_state="SENT")
    generation = _generation(ledger)
    same_revision_changed_name = dict(revised, name="B")
    ledger.propose(
        run_id="run-3",
        trade_date="2026-08-05",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[same_revision_changed_name],
        coverage_passed=True,
    )
    with pytest.raises(LedgerCollisionError, match="raw revision collision"):
        ledger.commit(run_id="run-3", terminal_status="SUCCEEDED", delivery_state="SENT")
    import sqlite3

    connection = sqlite3.connect(ledger_path)
    connection.execute(
        "UPDATE ledger_meta SET value='tampered' WHERE key='schema_version'"
    )
    connection.commit()
    connection.close()
    with pytest.raises(LedgerIntegrityError, match="schema mismatch"):
        HistoricalLedger(ledger_path)


def test_abandoned_repair_requires_provider_proof(tmp_path: Path) -> None:
    ledger = HistoricalLedger(tmp_path / "historical.sqlite")
    generation = _complete_bootstrap(ledger)
    ledger.propose(
        run_id="abandoned-proof",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=TEST_RULES,
        events=[_event()],
        coverage_passed=True,
    )
    ledger.abandon("abandoned-proof", reason="test")
    with pytest.raises(LedgerIntegrityError, match="provider proof"):
        ledger.repair_abandoned_delivery("abandoned-proof", reason="operator says sent")
    assert ledger.run("abandoned-proof")["terminal_status"] == "ABANDONED"
