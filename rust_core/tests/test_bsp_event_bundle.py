from __future__ import annotations

import sys
import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
TESTS = Path(__file__).resolve().parent
for path in (SRC, TESTS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from test_third_class_bsp_events import _third_buy_fixture
from test_second_class_bsp_events import _fixture as _second_fixture


def test_legacy_bsp_live_module_is_removed() -> None:
    assert importlib.util.find_spec("chan_bsp.live") is None


def test_business_revisions_ignore_only_source_display_labels() -> None:
    from chan_bsp.events import bsp_event_revision

    event = {
        "event_id": "event-1",
        "event_time": "2026-01-01 09:00:00",
        "structure_revision": "sha256:structure-a",
        "source_final_unit_label": "legacy-label",
        "source_final_unit_labels": ["legacy-label"],
    }
    relabeled = {
        **event,
        "source_final_unit_label": "new-display-label",
        "source_final_unit_labels": ["new-display-label"],
    }
    assert bsp_event_revision(event) == bsp_event_revision(relabeled)
    changed_structure = {**relabeled, "structure_revision": "sha256:structure-b"}
    assert bsp_event_revision(event) != bsp_event_revision(changed_structure)


def test_official_bundle_embeds_current_market_structure_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from chan_bsp import bundle as bsp_bundle

    captured: dict = {}

    def build_snapshot(**kwargs):  # type: ignore[no-untyped-def]
        captured.update(kwargs)
        return {
            "schema_version": "chan_market_structure_snapshot_v1",
            "status": "ok",
            "snapshot_revision": "sha256:market",
        }

    monkeypatch.setattr(
        bsp_bundle,
        "build_current_l1_structure_snapshot",
        build_snapshot,
    )
    monkeypatch.setattr(bsp_bundle, "detect_first_class_events", lambda **_: [])
    monkeypatch.setattr(bsp_bundle, "detect_second_class_events", lambda **_: [])
    monkeypatch.setattr(bsp_bundle, "detect_third_class_events", lambda **_: [])
    levels = {
        "L0": {
            "segments": [
                {
                    "idx": 1,
                    "source_root_l0_segment_indices": [1],
                }
            ]
        },
        "L1": {"segments": []},
    }
    source = {
        "levels": levels,
        "centers_by_level": {"L1": []},
        "manifest": {"revision": "sha256:manifest"},
        "mt5_generation": {"revision": "sha256:generation"},
    }

    payload = bsp_bundle.build_official_bsp_event_bundle(
        bundle=source,
        symbol="XAUUSD",
        base_level="1M",
        klines=[
            {
                "time": "2026-01-01 09:00:00",
                "close": 100.0,
            }
        ],
        contract_validation={
            "passed": True,
            "errors": [],
            "bundle_revision": bsp_bundle._canonical_revision(source),
        },
    )

    assert payload["market_structure_snapshot"]["status"] == "ok"
    assert captured["levels"] is levels
    assert captured["centers_by_level"] == {"L1": []}
    assert captured["proven_closed_klines"] == [
        {"time": "2026-01-01 09:00:00", "close": 100.0}
    ]
    assert captured["as_of_root_l0_idx"] == 1
    assert captured["formal_events"] == []
    assert captured["historical_morphology_events"] == []


def test_historical_first_class_anchor_requires_prior_current_tail_ledger_proof() -> None:
    from chan_bsp.bundle import _merge_confirmed_first_anchor_ledger
    from chan_bsp.events import BSP_RULES_REVISION, bsp_event_revision

    _levels, anchors = _second_fixture("buy")
    historical_inferred = anchors[0]
    historical_inferred["locator_confirmation"]["is_current_snapshot_tail"] = False
    historical_inferred["event_revision"] = bsp_event_revision(historical_inferred)
    assert _merge_confirmed_first_anchor_ledger([], [historical_inferred]) == []

    proven = dict(historical_inferred)
    proven["locator_confirmation"] = {
        **historical_inferred["locator_confirmation"],
        "is_current_snapshot_tail": True,
    }
    proven["revisions"] = {
        **dict(proven.get("revisions") or {}),
        "bsp_rules_revision": BSP_RULES_REVISION,
    }
    proven["schema_version"] = "chan_bsp_event_v1"
    proven["scope"] = {"symbol": "XAUUSD", "base_level": "1M"}
    proven["symbol"] = "XAUUSD"
    proven["base_level"] = "1M"
    proven["as_of"] = {
        **dict(proven.get("as_of") or {}),
        "root_l0_idx": 27,
        "verified": True,
    }
    proven["as_of_root_l0_idx"] = 27
    proven["event_revision"] = bsp_event_revision(proven)
    record = {
        "schema_version": "realtime_first_class_anchor_v1",
        "event_id": proven["event_id"],
        "event_revision": proven["event_revision"],
        "signal_id": "signal_proven",
        "signal_time": "2026-01-01 09:30:00",
        "decision_cutoff_time": "2026-01-01 09:30:00",
        "is_backfilled": False,
        "state": "ACTIVE",
        "status": "ACTIVE",
        "scope": {"symbol": "XAUUSD", "base_level": "1M"},
        "revisions": {"bsp_rules_revision": BSP_RULES_REVISION},
        "event": proven,
    }
    merged = _merge_confirmed_first_anchor_ledger([record], [historical_inferred])
    assert [event["event_id"] for event in merged] == [proven["event_id"]]
    assert merged[0]["event_revision"] == proven["event_revision"]
    # A current-prefix first-class event is not itself proof that the online
    # observer saw and emitted that anchor in real time.  Second class may
    # consume only the persisted realtime ledger.
    assert _merge_confirmed_first_anchor_ledger([], [proven]) == []
    assert _merge_confirmed_first_anchor_ledger([proven], []) == []
    forged_backfill = {**record, "is_backfilled": True}
    assert _merge_confirmed_first_anchor_ledger([forged_backfill], []) == []
    forged_clock = {**record, "decision_cutoff_time": "2026-01-01 09:31:00"}
    assert _merge_confirmed_first_anchor_ledger([forged_clock], []) == []

    stale_rules = dict(proven)
    stale_rules["revisions"] = {**proven["revisions"], "bsp_rules_revision": "old-rules"}
    stale_rules["event_revision"] = bsp_event_revision(stale_rules)
    stale_record = {
        **record,
        "event_revision": stale_rules["event_revision"],
        "event": stale_rules,
    }
    assert _merge_confirmed_first_anchor_ledger([stale_record], []) == []


def test_bundle_uses_first_class_morphology_to_discover_historical_second_class(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from chan_bsp import bundle as bsp_bundle

    first = {
        "schema_version": "chan_bsp_event_v1",
        "event_id": "first-history",
        "event_revision": "sha256:first",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "target_level": "L1",
        "bsp_family": "first",
        "bsp_code": "1B",
        "side": "buy",
        "analysis_state": "STRUCTURAL_CANDIDATE",
        "state": "STRUCTURAL_CANDIDATE",
        "event_time": "2026.01.01 09:01:00",
        "critical_leg": {"root_l0_segment_indices": [1]},
    }
    second = {
        "schema_version": "chan_bsp_event_v1",
        "event_id": "second-history",
        "event_revision": "sha256:second",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "target_level": "L1",
        "bsp_family": "second",
        "bsp_code": "2B",
        "side": "buy",
        "analysis_state": "STRUCTURAL_CANDIDATE",
        "state": "STRUCTURAL_CANDIDATE",
        "event_time": "2026.01.01 09:02:00",
        "critical_leg": {"root_l0_segment_indices": [2]},
        "structural_candidate": {"first_return_ordinal": 1},
        "anchor_first_event": {
            "event_id": "first-history",
            "analysis_state": "STRUCTURAL_CANDIDATE",
        },
    }
    captured: dict = {}

    monkeypatch.setattr(
        bsp_bundle,
        "detect_first_class_events",
        lambda **_: [first],
    )

    def detect_second(**kwargs):  # type: ignore[no-untyped-def]
        captured["anchors"] = kwargs["first_class_events"]
        return [second]

    monkeypatch.setattr(bsp_bundle, "detect_second_class_events", detect_second)
    monkeypatch.setattr(bsp_bundle, "detect_third_class_events", lambda **_: [])
    monkeypatch.setattr(
        bsp_bundle,
        "build_current_l1_structure_snapshot",
        lambda **_: {"status": "ok"},
    )
    levels = {
        "L0": {
            "segments": [
                {"idx": idx, "source_root_l0_segment_indices": [idx]}
                for idx in (1, 2, 3)
            ]
        },
        "L1": {
            "segments": [
                {
                    "idx": 1,
                    "direction": "down",
                    "source_root_l0_segment_indices": [1, 2],
                }
            ]
        },
    }
    source = {
        "levels": levels,
        "centers_by_level": {"L1": []},
        "manifest": {"revision": "sha256:manifest"},
        "mt5_generation": {"revision": "sha256:generation"},
    }

    payload = bsp_bundle.build_official_bsp_event_bundle(
        bundle=source,
        symbol="XAUUSD",
        base_level="1M",
        klines=[],
        first_class_anchor_ledger=[],
        contract_validation={
            "passed": True,
            "errors": [],
            "bundle_revision": bsp_bundle._canonical_revision(source),
        },
    )

    assert [event["event_id"] for event in captured["anchors"]] == [
        "first-history"
    ]
    assert payload["events"] == []
    assert payload["historical_morphology_counts_by_family"] == {
        "first": 1,
        "second": 1,
        "third": 0,
    }
    history = payload["historical_morphology_events"]
    assert [event["bsp_code"] for event in history] == ["1B", "2B"]
    assert all(
        event["interval_nesting"]["status"] == "NOT_REQUIRED"
        for event in history
    )
    assert history[1]["anchor_first_event"]["analysis_state"] == (
        "MORPHOLOGY_CONFIRMED"
    )
    assert history[1]["anchor_first_event"]["readiness"]["status"] == (
        "MORPHOLOGY_CONFIRMED"
    )

    second["critical_leg"] = {"root_l0_segment_indices": [3]}
    current_without_realtime_anchor = (
        bsp_bundle.build_official_bsp_event_bundle(
            bundle=source,
            symbol="XAUUSD",
            base_level="1M",
            klines=[],
            first_class_anchor_ledger=[],
            contract_validation={
                "passed": True,
                "errors": [],
                "bundle_revision": bsp_bundle._canonical_revision(source),
            },
        )
    )
    assert current_without_realtime_anchor["events"] == []
    assert [
        event["bsp_code"]
        for event in current_without_realtime_anchor[
            "historical_morphology_events"
        ]
    ] == ["1B"]
    assert current_without_realtime_anchor["second_class_diagnostics"][
        "blocked_current_without_realtime_anchor_count"
    ] == 1


def test_official_bundle_emits_historical_morphology_without_claiming_trigger():
    from chan_bsp.bundle import _canonical_revision, build_ea_signal_from_official_events, build_official_bsp_event_bundle
    source_levels, source_centers = _third_buy_fixture()
    source_levels['L0']['segments'].append({
        **source_levels['L0']['segments'][-1], 'idx': 16,
        'source_root_l0_segment_indices': [16],
        't1': '2026.01.01 09:50:00', 't2': '2026.01.01 09:51:00',
    })
    levels = {
        "L0": source_levels["L0"],
        "L1": source_levels["L2"],
        "L2": {
            "segments": [
                {
                    "idx": 0,
                    "name": "L2.0",
                    "direction": "up",
                    "dir": "UP",
                    "p1": 100,
                    "p2": 118,
                    "low": 100,
                    "high": 120,
                    "t1": "2026.01.01 09:00:00",
                    "t2": "2026.01.01 09:50:00",
                    "is_sure": True,
                    "source_level": "L1",
                    "source_level_local_indices": [1, 2, 3, 4, 5],
                    "source_root_l0_segment_indices": list(range(1, 16)),
                }
            ]
        },
    }
    levels["L1"]["segments"][4]["source_level"] = "L0"
    centers = {"L1": source_centers["L2"]}
    centers["L1"][0].update(
        {
            "parent_level": "L2",
            "parent_segment_idx": 0,
            "parent_segment_name": "L2.0",
        }
    )
    bundle = {
        "levels": levels, "centers_by_level": centers,
        "manifest": {"algorithm_revision": "same-level-v1", "revision": "sha256:manifest"},
        "mt5_generation": {"revision": "sha256:generation"},
    }
    payload = build_official_bsp_event_bundle(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        klines=[],
        contract_validation={"passed": True, "errors": [], "bundle_revision": _canonical_revision(bundle)},
    )
    assert payload["status"] == "ok"
    assert payload["event_count"] == 0
    assert payload["historical_morphology_event_count"] == 1
    assert payload["counts_by_family"] == {"first": 0, "second": 0, "third": 0}
    assert payload["historical_morphology_counts_by_family"] == {
        "first": 0,
        "second": 0,
        "third": 1,
    }
    history = payload["historical_morphology_events"][0]
    assert history["bsp_code"] == "3B"
    assert history["target_level"] == "L1"
    assert history["analysis_state"] == "MORPHOLOGY_CONFIRMED"
    assert payload["triggered_count"] == 0
    assert payload["execution_policy"]["status"] == "BLOCKED"
    assert payload["execution_policy"]["human_acceptance_status"] == "PENDING"
    assert payload["execution_policy"]["ea_export_allowed"] is False
    assert payload["latest_triggered_event"] is None
    assert build_ea_signal_from_official_events(payload)["status"] == "no_signal"


def test_official_bundle_separates_historical_morphology_from_current_growth():
    from chan_bsp.bundle import _canonical_revision, build_official_bsp_event_bundle

    source_levels, source_centers = _third_buy_fixture()
    source_levels['L0']['segments'].append({
        **source_levels['L0']['segments'][-1], 'idx': 16,
        'source_root_l0_segment_indices': [16],
        't1': '2026.01.01 09:50:00', 't2': '2026.01.01 09:51:00',
    })
    levels = {
        "L0": source_levels["L0"],
        "L1": source_levels["L2"],
        "L2": {
            "segments": [
                {
                    "idx": 0,
                    "name": "L2.0",
                    "direction": "up",
                    "dir": "UP",
                    "p1": 100,
                    "p2": 118,
                    "low": 100,
                    "high": 120,
                    "t1": "2026.01.01 09:00:00",
                    "t2": "2026.01.01 09:50:00",
                    "is_sure": True,
                    "source_level": "L1",
                    "source_level_local_indices": [1, 2, 3, 4, 5],
                    "source_root_l0_segment_indices": list(range(1, 16)),
                }
            ]
        },
    }
    levels["L1"]["segments"][4]["source_level"] = "L0"
    centers = {"L1": source_centers["L2"]}
    centers["L1"][0].update(
        {
            "parent_level": "L2",
            "parent_segment_idx": 0,
            "parent_segment_name": "L2.0",
        }
    )
    bundle = {
        "levels": levels,
        "centers_by_level": centers,
        "manifest": {
            "algorithm_revision": "same-level-v1",
            "revision": "sha256:manifest",
        },
        "mt5_generation": {"revision": "sha256:generation"},
    }

    payload = build_official_bsp_event_bundle(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        klines=[],
        contract_validation={
            "passed": True,
            "errors": [],
            "bundle_revision": _canonical_revision(bundle),
        },
    )

    assert payload["events"] == []
    assert payload["event_count"] == 0
    assert payload["historical_morphology_event_count"] == 1
    historical = payload["historical_morphology_events"][0]
    assert historical["bsp_code"] == "3B"
    assert historical["analysis_lane"] == "historical_morphology"
    assert historical["analysis_state"] == "MORPHOLOGY_CONFIRMED"
    assert historical["formal_bsp"] is True
    assert historical["readiness"]["status"] == "MORPHOLOGY_CONFIRMED"
    assert historical["interval_nesting"]["status"] == "NOT_REQUIRED"
    assert historical["structure_evidence"]["first_return_ordinal"] == 1


def test_official_bundle_fails_closed_without_a_passed_sidepath_contract():
    from chan_bsp.bundle import _canonical_revision, build_official_bsp_event_bundle

    levels, centers = _third_buy_fixture()
    bundle = {"levels": levels, "centers_by_level": centers}

    missing = build_official_bsp_event_bundle(
        bundle=bundle, symbol="XAUUSD", base_level="1M", klines=[]
    )
    rejected = build_official_bsp_event_bundle(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        klines=[],
        contract_validation={"passed": False, "errors": ["L2 child root union mismatch"], "bundle_revision": _canonical_revision(bundle)},
    )

    assert missing["status"] == "unavailable"
    assert missing["reason"] == "official_sidepath_contract_not_verified"
    assert rejected["status"] == "unavailable"
    assert rejected["input_validation"]["errors"] == ["L2 child root union mismatch"]

    stale_validation = {"passed": True, "errors": [], "bundle_revision": _canonical_revision(bundle)}
    bundle["levels"]["L2"]["segments"][0]["source_level"] = "L0"
    stale = build_official_bsp_event_bundle(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        klines=[],
        contract_validation=stale_validation,
    )
    assert stale["status"] == "unavailable"
    assert stale["reason"] == "official_sidepath_contract_not_verified"


def test_official_bundle_only_analyzes_l1_as_trade_target(monkeypatch: pytest.MonkeyPatch):
    from chan_bsp import bundle as bsp_bundle

    calls: dict[str, list[str]] = {"first": [], "second": [], "third": []}

    def record(family: str):
        def detector(**kwargs):  # type: ignore[no-untyped-def]
            calls[family].append(str(kwargs["target_level"]))
            return []
        return detector

    monkeypatch.setattr(bsp_bundle, "detect_first_class_events", record("first"))
    monkeypatch.setattr(bsp_bundle, "detect_second_class_events", record("second"))
    monkeypatch.setattr(bsp_bundle, "detect_third_class_events", record("third"))

    levels = {
        "L0": {"segments": [{"idx": 1, "source_root_l0_segment_indices": [1]}]},
        "L1": {"segments": [{"idx": 1, "source_root_l0_segment_indices": [1]}]},
        "L2": {"segments": [{"idx": 1, "source_root_l0_segment_indices": [1]}]},
        "L3": {"segments": [{"idx": 1, "source_root_l0_segment_indices": [1]}]},
    }
    bundle = {"levels": levels, "centers_by_level": {"L1": [], "L2": [], "L3": []}}
    payload = bsp_bundle.build_official_bsp_event_bundle(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        klines=[],
        contract_validation={
            "passed": True,
            "errors": [],
            "bundle_revision": bsp_bundle._canonical_revision(bundle),
        },
    )

    assert payload["status"] == "ok"
    assert calls == {"first": ["L1"], "second": ["L1"], "third": ["L1"]}
    assert payload["trade_system"] == {
        "target_level": "L1",
        "locator_level": "L0",
        "trend_context_level": "L2",
        "risk_context_levels": ["L3", "L4"],
    }
    assert payload["macd_early_warning_count"] == 0
    assert payload["macd_early_warning_observations"] == []
    assert payload["macd_early_warning_diagnostics"] == {
        "status": "unavailable",
        "reason": "current_prefix_macd_rows_unavailable",
        "evaluated_prospective_setup_count": 0,
    }


def test_ea_adapter_rejects_triggered_event_without_explicit_execution_authorization():
    from chan_bsp.bundle import build_ea_signal_from_official_events
    payload = {
        "latest_triggered_event": {
            "event_id": "bsp-1", "event_revision": "sha256:r", "symbol": "XAUUSD", "base_level": "1M",
            "target_level": "L1", "side": "buy", "bsp_code": "2B", "event_price": 123.4,
            "invalidation": {"price": 120, "operator": "<"},
            "trigger": {"triggered_at": "2026.01.01 10:00:00", "signal_grade": "B", "risk_multiplier": 0.5},
            "actionability": {"status": "ACTIVE"},
            "freshness": {"fresh": True, "age_minutes": 1, "expire_minutes": 30},
        }
    }
    ea = build_ea_signal_from_official_events(payload)
    assert ea["status"] == "no_signal"
    assert ea["reason"] == "execution_not_authorized"


def test_ea_adapter_requires_human_acceptance_and_proven_semantic_mapping():
    from chan_bsp.bundle import build_ea_signal_from_official_events

    event = {
        "event_id": "bsp-approved",
        "event_revision": "sha256:r",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "target_level": "L1",
        "side": "buy",
        "bsp_code": "2B",
        "event_price": 123.4,
        "invalidation": {"price": 120, "operator": "<"},
        "trigger": {
            "status": "TRIGGERED",
            "triggered_at": "2026.01.01 10:00:00",
            "signal_grade": "B",
            "risk_multiplier": 0.5,
        },
        "actionability": {"status": "ACTIVE"},
        "freshness": {"fresh": True, "age_minutes": 1, "expire_minutes": 30},
        "semantic_mapping": {
            "status": "original_text_equivalent",
            "claims_original_text_equivalence": True,
        },
        "execution_authorization": {
            "status": "APPROVED",
            "ea_export_allowed": True,
        },
    }
    payload = {
        "execution_policy": {
            "status": "APPROVED",
            "human_acceptance_status": "APPROVED",
            "semantic_equivalence_status": "PROVEN",
            "ea_export_allowed": True,
        },
        "latest_triggered_event": event,
    }

    ea = build_ea_signal_from_official_events(payload)

    assert ea["status"] == "ok"
    assert ea["signal"]["signal_id"] == "bsp-approved"

    # Existing Telegram push collector must consume the new official EA shape
    # and use the stable BSP event ID as its idempotency identity.
    repo_root = ROOT.parents[1]
    ver5_src = repo_root / "delivery" / "src"
    if str(ver5_src) not in sys.path:
        sys.path.insert(0, str(ver5_src))
    from chan_recursive_engine.notify.mt5_signal_push import _item_from_ea_signal
    item = _item_from_ea_signal(ea)
    assert item is not None
    assert item.signal_id == "bsp-approved"
    assert item.action == "enter"

    second = _item_from_ea_signal({**ea, "signal": {**ea["signal"], "signal_id": "bsp-2"}})
    assert second is not None
    assert item.structural_slot_key() != second.structural_slot_key()
    assert item.legacy_l0_slot_key() != second.legacy_l0_slot_key()


def test_ea_adapter_rejects_expired_triggered_event():
    from chan_bsp.bundle import build_ea_signal_from_official_events
    payload = {"latest_triggered_event": {
        "event_id": "old", "analysis_state": "TRIGGERED",
        "actionability": {"status": "EXPIRED"}, "freshness": {"fresh": False},
    }}
    assert build_ea_signal_from_official_events(payload)["status"] == "no_signal"


def test_ea_adapter_rejects_non_l1_event():
    from chan_bsp.bundle import build_ea_signal_from_official_events

    payload = {"latest_triggered_event": {
        "event_id": "wrong-level", "target_level": "L2",
        "actionability": {"status": "ACTIVE"}, "freshness": {"fresh": True},
    }}
    result = build_ea_signal_from_official_events(payload)
    assert result["status"] == "no_signal"
    assert result["reason"] == "official_bsp_target_level_not_l1"


@pytest.mark.parametrize(
    ("bsp_family", "bsp_code", "side"),
    [
        ("first", "1B", "buy"),
        ("first", "1S", "sell"),
        ("second", "2B", "buy"),
        ("second", "2S", "sell"),
        ("third", "3B", "buy"),
        ("third", "3S", "sell"),
    ],
)
def test_official_bundle_routes_all_six_prewatch_codes_into_dedicated_macd_lane(
    monkeypatch: pytest.MonkeyPatch,
    bsp_family: str,
    bsp_code: str,
    side: str,
) -> None:
    from chan_bsp import bundle as bsp_bundle
    from chan_bsp import macd_input
    from chan_bsp.online import first_class_observer
    from chan_bsp.online import macd_early_warning as macd_lane
    from chan_bsp.online import second_class_observer
    from chan_bsp.online import tail_projection
    from chan_bsp.online import third_class_observer
    from chan_recursive_engine.signals import macd_divergence

    captured: dict[str, object] = {}
    prewatch_setup = {
        "schema_version": "chan_bsp_prospective_setup_v1",
        "event_id": f"{bsp_family}-{bsp_code.lower()}-prewatch",
        "event_revision": f"sha256:{bsp_family}-{bsp_code.lower()}-prewatch",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "target_level": "L1",
        "locator_level": "L0",
        "bsp_family": bsp_family,
        "bsp_code": bsp_code,
        "side": side,
        "structure_time": "2026-01-01 09:06:00",
        "event_time": "2026-01-01 09:09:00",
        "event_price": 108.0,
        "prospective_tail": {
            "direction": "down",
            "t1": "2026-01-01 09:00:00",
            "t2": "2026-01-01 09:09:00",
            "root_l0_segment_indices": [1, 2, 3],
            "source_level_local_indices": [1, 2, 3],
        },
        "revisions": {"bsp_rules_revision": "rules-v1"},
    }
    synthetic_lane = [
        {
            "schema_version": "chan_bsp_macd_prewatch_warning_v1",
            "prediction_id": f"prewatch-{bsp_code.lower()}",
            "display_code": f"{bsp_code}~",
            "source_hypothesis_id": f"stable-{bsp_family}-hypothesis",
        }
    ]

    monkeypatch.setattr(bsp_bundle, "detect_first_class_events", lambda **_: [])
    monkeypatch.setattr(bsp_bundle, "detect_second_class_events", lambda **_: [])
    monkeypatch.setattr(bsp_bundle, "detect_third_class_events", lambda **_: [])
    observer_by_family = {
        "first": (
            first_class_observer,
            "observe_prospective_first_class_setups",
        ),
        "second": (
            second_class_observer,
            "observe_prospective_second_class_setups",
        ),
        "third": (
            third_class_observer,
            "observe_prospective_third_class_setups",
        ),
    }
    for observer_module, observer_name in observer_by_family.values():
        monkeypatch.setattr(observer_module, observer_name, lambda **_: [])
    target_module, target_name = observer_by_family[bsp_family]
    monkeypatch.setattr(target_module, target_name, lambda **_: [prewatch_setup])
    monkeypatch.setattr(
        tail_projection,
        "evaluate_tail_l0_movement_watch_eligibility",
        lambda **_: {
            "schema_version": "chan_bsp_watch_stage_eligibility_v1",
            "status": "PREWATCH",
            "reason": "official_l0_movement_not_formed",
            "tail_l0_segment_count": 3,
            "tail_l0_segment_indices": [1, 2, 3],
        },
    )
    monkeypatch.setattr(
        bsp_bundle,
        "build_current_l1_structure_snapshot",
        lambda **_: {"status": "ok"},
    )
    monkeypatch.setattr(
        macd_input,
        "resolve_prefix_macd_rows",
        lambda klines, macd_rows=None: [
            {
                "time": "2026-01-01 09:09:00",
                "macd": -1.0,
                "dif": -1.8,
                "dea": -1.3,
            }
        ],
    )
    monkeypatch.setattr(
        macd_divergence,
        "build_segment_macd_metrics_by_idx",
        lambda **_: {
            1: {
                "segment_idx": 1,
                "segment_t1": "2026-01-01 09:00:00",
                "segment_t2": "2026-01-01 09:03:00",
                "source_root_l0_segment_indices": [1],
                "macd_revision": "sha256:current-prefix-only",
            }
        },
    )
    monkeypatch.setattr(
        macd_lane,
        "build_macd_early_warning_observations",
        lambda **_: [],
    )

    def build_prewatch(**kwargs):  # type: ignore[no-untyped-def]
        captured["prewatch_tail_setups"] = kwargs["prewatch_tail_setups"]
        return synthetic_lane

    monkeypatch.setattr(
        macd_lane,
        "build_macd_prewatch_warning_observations",
        build_prewatch,
        raising=False,
    )

    bundle = {
        "levels": {
            "L0": {
                "segments": [
                    {
                        "idx": idx,
                        "direction": "down" if idx != 2 else "up",
                        "p1": float(120 - (idx - 1) * 4),
                        "p2": float(112 - (idx - 1) * 2),
                        "low": float(108 - (idx - 1) * 2),
                        "high": float(120 - (idx - 2) * 2),
                        "t1": f"2026-01-01 09:0{idx - 1}:00",
                        "t2": f"2026-01-01 09:0{idx + 2}:00",
                        "is_sure": idx < 3,
                        "source_root_l0_segment_indices": [idx],
                    }
                    for idx in (1, 2, 3)
                ]
            },
            "L1": {
                "segments": [
                    {
                        "idx": 1,
                        "direction": "down",
                        "p1": 120.0,
                        "p2": 110.0,
                        "low": 110.0,
                        "high": 120.0,
                        "t1": "2026-01-01 09:00:00",
                        "t2": "2026-01-01 09:06:00",
                        "is_sure": True,
                        "source_root_l0_segment_indices": [1, 2],
                    }
                ]
            },
        },
        "centers_by_level": {"L1": []},
        "manifest": {"revision": "sha256:manifest"},
        "mt5_generation": {"revision": "sha256:generation"},
    }
    payload = bsp_bundle.build_official_bsp_event_bundle(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        klines=[{"time": "2026-01-01 09:09:00", "close": 108.0}],
        contract_validation={
            "passed": True,
            "errors": [],
            "bundle_revision": bsp_bundle._canonical_revision(bundle),
        },
    )

    assert payload["prospective_tail_setup_count"] == 0
    assert payload["prewatch_tail_setup_count"] == 1
    assert payload["macd_early_warning_count"] == 0
    assert payload["macd_early_warning_observations"] == []
    assert payload.get("macd_prewatch_warning_count") == 1
    assert payload.get("macd_prewatch_warning_observations") == synthetic_lane
    prewatch_rows = captured.get("prewatch_tail_setups") or []
    assert len(prewatch_rows) == 1
    assert prewatch_rows[0]["bsp_family"] == bsp_family
    assert prewatch_rows[0]["bsp_code"] == bsp_code
    assert prewatch_rows[0]["side"] == side
    assert prewatch_rows[0]["watch_stage_eligibility"]["status"] == "PREWATCH"
    assert prewatch_rows[0]["watch_stage_eligibility"]["reason"] == (
        "official_l0_movement_not_formed"
    )

