from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from mt5_sync_support import higher_level
from mt5_sync_support.runtime_lock import SidepathRuntimeGuard
from chan_bsp.events import BSP_RULES_REVISION


def test_publish_official_same_level_bundle_delegates_to_production_sidepath(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[object, dict[str, object]]] = []
    sentinel = {"status": "delegated"}

    def delegate(bundle, **kwargs):  # type: ignore[no-untyped-def]
        calls.append((bundle, kwargs))
        return sentinel

    monkeypatch.setattr(higher_level, "_publish_official_sidepath_bundle", delegate)
    bundle = {"schema_version": "test"}
    output_dir = tmp_path / "output"
    mt5_dir = tmp_path / "mt5"
    signal_payloads = {"bsp": {"status": "ok"}}

    result = higher_level.publish_official_same_level_bundle(
        bundle,
        output_dir=output_dir,
        stub="EURUSD_KL_TYPE_K_1M",
        mt5_dir=mt5_dir,
        write_full=False,
        defer_cleanup=True,
        signal_payloads=signal_payloads,
    )

    assert result is sentinel
    assert calls == [
        (
            bundle,
            {
                "output_dir": output_dir,
                "stub": "EURUSD_KL_TYPE_K_1M",
                "mt5_dir": mt5_dir,
                "write_full": False,
                "defer_cleanup": True,
                "signal_payloads": signal_payloads,
                "contract_proof": None,
            },
        )
    ]


def test_sidepath_recovery_runs_before_state_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mt5_sync_support.sidepath_transaction as transaction_module

    events: list[str] = []

    def recover(*args, **kwargs):
        events.append("recovery")
        return {"scanned": 0}

    def load_state(*args, **kwargs):
        events.append("state")
        return None

    def stop_outcome(*args, **kwargs):
        events.append("outcome")
        raise RuntimeError("stop after ordering probe")

    monkeypatch.setattr(transaction_module, "recover_incomplete_sidepath_transactions", recover)
    monkeypatch.setattr(higher_level, "_load_sidepath_state", load_state)
    monkeypatch.setattr(higher_level, "_authoritative_same_level_outcome", stop_outcome)
    with pytest.raises(RuntimeError, match="ordering probe"):
        higher_level.run_sidepath_high_level(
            [],
            symbol="XAUUSD",
            base_level="1M",
            stub="XAUUSD_KL_TYPE_K_1M",
            symbol_dir=tmp_path / "symbol",
            mt5_dir=tmp_path / "mt5",
            mode="sidepath",
        )
    assert events[:2] == ["recovery", "state"]


def test_high_level_release_failure_preserves_business_base_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        higher_level,
        "_run_sidepath_high_level_unlocked",
        lambda *args, **kwargs: (_ for _ in ()).throw(KeyboardInterrupt("business interrupt")),
    )
    original_release = SidepathRuntimeGuard.release

    def release_then_fail(self: SidepathRuntimeGuard) -> None:
        original_release(self)
        raise OSError("high-level unlock failed")

    monkeypatch.setattr(SidepathRuntimeGuard, "release", release_then_fail)
    with pytest.raises(KeyboardInterrupt) as caught:
        higher_level.run_sidepath_high_level(
            [],
            symbol="XAUUSD",
            base_level="1M",
            stub="XAUUSD_KL_TYPE_K_1M",
            symbol_dir=tmp_path / "symbol",
            mt5_dir=tmp_path / "mt5",
            mode="sidepath",
        )
    assert any("high-level unlock failed" in note for note in getattr(caught.value, "__notes__", []))


def test_high_level_release_failure_on_normal_return_is_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        higher_level,
        "_run_sidepath_high_level_unlocked",
        lambda *args, **kwargs: {"status": "complete"},
    )
    original_release = SidepathRuntimeGuard.release

    def release_then_fail(self: SidepathRuntimeGuard) -> None:
        original_release(self)
        raise OSError("high-level unlock failed")

    monkeypatch.setattr(SidepathRuntimeGuard, "release", release_then_fail)
    with pytest.raises(OSError, match="high-level unlock failed"):
        higher_level.run_sidepath_high_level(
            [],
            symbol="XAUUSD",
            base_level="1M",
            stub="XAUUSD_KL_TYPE_K_1M",
            symbol_dir=tmp_path / "symbol",
            mt5_dir=tmp_path / "mt5",
            mode="sidepath",
        )


def test_market_input_revision_excludes_unproven_open_tail() -> None:
    rows = [
        {"time": "2026-01-01 09:00:00", "close": 100.0},
        {"time": "2026-01-01 09:01:00", "close": 101.0},
    ]
    changed_open_tail = [dict(rows[0]), {**rows[1], "close": 999.0}]
    changed_closed = [{**rows[0], "close": 100.5}, dict(rows[1])]
    assert higher_level.canonical_market_input_revision(
        rows,
        base_level="1M",
    ) == higher_level.canonical_market_input_revision(
        changed_open_tail,
        base_level="1M",
    )
    assert higher_level.canonical_market_input_revision(
        rows,
        base_level="1M",
    ) != higher_level.canonical_market_input_revision(
        changed_closed,
        base_level="1M",
    )


def test_cache_proof_detects_missing_mt5_required_output(tmp_path: Path) -> None:
    stub = "XAUUSD_KL_TYPE_K_1M"
    symbol_dir = tmp_path / "symbol"
    mt5_dir = tmp_path / "mt5"
    audit_dir = symbol_dir / higher_level.SIDEPATH_AUDIT_DIRNAME
    symbol_dir.mkdir(parents=True)
    mt5_dir.mkdir(parents=True)
    audit_dir.mkdir(parents=True)
    for name in higher_level._official_local_names(stub):
        (symbol_dir / name).write_text("{}", encoding="utf-8")
    for name in higher_level._official_mt5_names(stub):
        (mt5_dir / name).write_text("{}", encoding="utf-8")
    manifest = {
        "revision": "sha256:manifest",
        "input_revision": "sha256:input",
    }
    state = {
        "revision": "sha256:state",
        "current_manifest_revision": "sha256:manifest",
        "market_input_revision": "sha256:market",
    }
    (symbol_dir / f"{stub}_L0_to_L4_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    (symbol_dir / f"{stub}_L0_to_L4_sidepath_state.json").write_text(
        json.dumps(state), encoding="utf-8"
    )
    for name in (
        f"{stub}_bsp_online_state.json",
        f"{stub}_bsp_macd_early_warning_state.json",
        f"{stub}_bsp_prewatch_state.json",
        f"{stub}_market_structure_snapshot.json",
    ):
        (symbol_dir / name).write_text("{}", encoding="utf-8")
    (audit_dir / f"{stub}_L0_to_L4_sidepath_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    receipt = higher_level._build_publication_receipt(
        symbol_dir=symbol_dir,
        mt5_dir=mt5_dir,
        audit_dir=audit_dir,
        stub=stub,
        manifest=manifest,
        state=state,
        market_input_revision="sha256:market",
        audit_names=[f"{stub}_L0_to_L4_sidepath_manifest.json"],
    )
    assert receipt is not None
    higher_level._atomic_write_json_file(
        higher_level._publication_receipt_path(symbol_dir, stub), receipt
    )
    valid, *_ = higher_level._cache_proof_is_valid(
        symbol_dir=symbol_dir,
        mt5_dir=mt5_dir,
        audit_dir=audit_dir,
        stub=stub,
        current_input_revision="sha256:input",
        current_market_input_revision="sha256:market",
    )
    assert valid is True
    (mt5_dir / higher_level._official_mt5_names(stub)[0]).unlink()
    invalid, *_ = higher_level._cache_proof_is_valid(
        symbol_dir=symbol_dir,
        mt5_dir=mt5_dir,
        audit_dir=audit_dir,
        stub=stub,
        current_input_revision="sha256:input",
        current_market_input_revision="sha256:market",
    )
    assert invalid is False


def test_load_bundle_prefers_current_sidepath_generation_over_retained_full(
    tmp_path: Path,
) -> None:
    """Repairs must not resurrect a retained baseline after a missing MT5 file."""
    stub = "XAUUSD_KL_TYPE_K_1M"
    symbol_dir = tmp_path / "symbol"
    audit_dir = symbol_dir / higher_level.SIDEPATH_AUDIT_DIRNAME
    audit_dir.mkdir(parents=True)
    manifest = {
        "schema_version": "same_level_l0_to_l4_sidepath_manifest_v1",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "status": "complete",
        "input_revision": "sha256:current",
        "revision": "sha256:current-manifest",
    }
    (audit_dir / f"{stub}_L0_to_L4_sidepath_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    for level in ("L0", "L1", "L2", "L3", "L4"):
        payload = {
            "schema_version": "same_level_sidepath_segments_v1",
            "level": level,
            "segment_count": 1,
            "segments": [{"idx": f"current-{level}"}],
        }
        centers = {"centers": [{"center_id": f"current-{level}"}]}
        (audit_dir / f"{stub}_{level}_sidepath.json").write_text(
            json.dumps(payload), encoding="utf-8"
        )
        (audit_dir / f"{stub}_{level}_centers_sidepath.json").write_text(
            json.dumps(centers), encoding="utf-8"
        )
        mt5_payload = {"level": level, "segments": [{"idx": f"mt5-current-{level}"}]}
        mt5_centers = {"level": level, "centers": [{"center_id": f"mt5-current-{level}"}]}
        (audit_dir / f"{stub}_{level}.json").write_text(
            json.dumps(mt5_payload), encoding="utf-8"
        )
        (audit_dir / f"{stub}_{level}_centers.json").write_text(
            json.dumps(mt5_centers), encoding="utf-8"
        )
    (audit_dir / f"{stub}_mt5_display.json").write_text(
        json.dumps({"generation": "current"}), encoding="utf-8"
    )
    (audit_dir / f"{stub}_generation.json").write_text(
        json.dumps({"revision": "sha256:current-generation"}), encoding="utf-8"
    )
    (audit_dir / f"{stub}_L0_to_L4_sidepath_provenance.json").write_text(
        json.dumps({"rows": [{"source": "current"}]}), encoding="utf-8"
    )
    (audit_dir / f"{stub}_L0_to_L4_sidepath_anomalies.json").write_text(
        json.dumps({"rows": []}), encoding="utf-8"
    )
    # This file deliberately advertises an older input revision.  It must not
    # be selected even though it uses the historical official filename.
    (symbol_dir / f"{stub}_L0_to_L4_full.json").write_text(
        json.dumps(
            {
                "manifest": {"input_revision": "sha256:retained-baseline"},
                "levels": {"L0": {"segments": [{"idx": "stale-full"}]}},
            }
        ),
        encoding="utf-8",
    )

    loaded = higher_level._load_bundle(symbol_dir, stub)

    assert loaded is not None
    assert loaded["manifest"]["input_revision"] == "sha256:current"
    assert loaded["levels"]["L0"]["segments"][0]["idx"] == "current-L0"
    assert loaded["mt5_segments_by_level"]["L4"]["segments"][0]["idx"] == "mt5-current-L4"


def _fake_bundle(*, quality_gate: dict | None = None) -> dict:
    counts = {"L0": 5, "L1": 3, "L2": 2, "L3": 1, "L4": 1}
    levels = {
        level: {
            "schema_version": "same_level_sidepath_segments_v1",
            "level": level,
            "segment_count": count,
            "segments": [{"idx": index + 1} for index in range(count)],
        }
        for level, count in counts.items()
    }
    return {
        "levels": levels,
        "manifest": {
            "input_segment_count": counts["L0"],
            "level_runs": [
                {"level": "L0", "next_level": "L1", "output_segment_count": counts["L1"]},
                {"level": "L1", "next_level": "L2", "output_segment_count": counts["L2"]},
                {"level": "L2", "next_level": "L3", "output_segment_count": counts["L3"]},
                {"level": "L3", "next_level": "L4", "output_segment_count": counts["L4"]},
            ],
            "quality_gate": dict(quality_gate or {"sidepath_core_stable": True, "severe_anomaly_count": 0}),
        },
    }


def _online_first_event_bundle(*, snapshot_revision: str, ready: bool) -> dict:
    from chan_bsp.events import bsp_event_revision

    event = {
        "schema_version": "chan_bsp_event_v1",
        "event_id": "bsp-first-prefix-proof",
        "event_revision": "sha256:ready" if ready else "sha256:watch",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "target_level": "L1",
        "locator_level": "L0",
        "bsp_family": "first",
        "bsp_type": "first_buy",
        "bsp_code": "1B",
        "side": "buy",
        "analysis_state": "TRIGGERED" if ready else "STRUCTURAL_CANDIDATE",
        "state": "TRIGGERED" if ready else "STRUCTURAL_CANDIDATE",
        "structure_time": "2026-01-01 09:00:30",
        "event_time": "2026-01-01 09:00:30",
        "event_price": 100.0,
        "critical_leg": {
            "source_fingerprint": "sha256:critical",
            "root_l0_segment_indices": [1, 2, 3],
        },
        "structural_candidate": {
            "reference_center_source_fingerprint": "sha256:center-context",
        },
        "readiness": {
            "status": "NESTING_CONFIRMED" if ready else "NESTING_SCOPE_READY",
            "blocker": "",
        },
        "locator_confirmation": {
            "status": "CONFIRMED" if ready else "PENDING",
            "confirmed_at": "2026-01-01 09:01:30" if ready else "",
            "is_current_snapshot_tail": True,
            "confirmation_revision": "sha256:macd",
            "evidence_complete_at_root_l0_idx": 5 if ready else None,
        },
        "evidence_complete_at_root_l0_idx": 5 if ready else None,
        "semantic_mapping": {
            "status": "engineering_only",
            "claims_original_text_equivalence": False,
        },
        "execution_authorization": (
            {
                "status": "BLOCKED",
                "local_audit_allowed": True,
                "ea_export_allowed": False,
                "reasons": [
                    "human_acceptance_not_recorded",
                    "original_text_entity_equivalence_unproven",
                ],
            }
            if ready
            else {}
        ),
        "actionability": {
            "status": "LOCAL_AUDIT_ONLY" if ready else "ANALYSIS_ONLY",
        },
        "trigger": {
            "status": "TRIGGERED" if ready else "PENDING",
        },
        "delivery": {
            "status": "LOCAL_AUDIT_PENDING" if ready else "PENDING"
        },
        "revisions": {
            "bsp_rules_revision": BSP_RULES_REVISION,
            "structure_manifest_revision": "sha256:structure",
            "center_revision": "sha256:center",
            "snapshot_revision": snapshot_revision,
            "macd_revision": "sha256:macd",
        },
        "as_of": {
            "root_l0_idx": 5,
            "snapshot_mode": "current_live_snapshot",
            "verified": True,
            "snapshot_revision": snapshot_revision,
        },
    }
    event["event_revision"] = bsp_event_revision(event)
    return {
        "schema_version": "chan_bsp_events_v1",
        "status": "ok",
        "official_engine": "sidepath_same_level",
        "input_validation": {"passed": True},
        "symbol": "XAUUSD",
        "base_level": "1M",
        "snapshot_revision": snapshot_revision,
        "as_of_root_l0_idx": 5,
        "events": [event],
    }


def _market_snapshot(
    *,
    source_revision: str,
    close_time: str,
    close: float = 100.0,
) -> dict:
    return {
        "schema_version": "chan_market_structure_snapshot_v1",
        "rules_revision": "chan-l1-market-structure-lesson20-21-49-v1",
        "status": "ok",
        "scope": {
            "symbol": "XAUUSD",
            "base_level": "1M",
            "target_level": "L1",
        },
        "as_of": {
            "bar_close_time": close_time,
            "close": close,
            "root_l0_idx": 5,
            "source_structure_snapshot_revision": source_revision,
        },
        "decision": {
            "entry_authorized": False,
            "ea_export_allowed": False,
        },
        "snapshot_revision": (
            f"sha256:market-{source_revision}-{close_time}-{close}"
        ),
    }


def test_module_auto_adds_local_ver5_src_to_sys_path() -> None:
    assert higher_level.VER5_SRC.is_dir()
    assert str(higher_level.VER5_SRC) in sys.path


@pytest.mark.parametrize(
    "value",
    [None, "", "SidePath"],
)
def test_resolve_higher_level_engine(value: object) -> None:
    assert higher_level.resolve_higher_level_engine(value) == "sidepath"


@pytest.mark.parametrize("value", ["legacy", "shadow", "broken"])
def test_resolve_higher_level_engine_rejects_retired_or_invalid_value(value: str) -> None:
    with pytest.raises(ValueError, match="must be sidepath"):
        higher_level.resolve_higher_level_engine(value)


@pytest.mark.parametrize("mode", ["legacy", "shadow"])
def test_run_sidepath_high_level_rejects_retired_modes(tmp_path: Path, mode: str) -> None:
    with pytest.raises(ValueError, match="must be sidepath"):
        higher_level.run_sidepath_high_level(
            [],
            symbol="XAUUSD",
            base_level="1M",
            stub="XAUUSD_KL_TYPE_K_1M",
            symbol_dir=tmp_path / "symbol",
            mt5_dir=tmp_path / "mt5",
            mode=mode,
        )
    assert not (tmp_path / "symbol").exists()
    assert not (tmp_path / "mt5").exists()


def test_run_sidepath_high_level_sidepath_publishes_and_keeps_audit_bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    symbol_dir = tmp_path / "symbol"
    mt5_dir = tmp_path / "mt5"
    stub = "XAUUSD_KL_TYPE_K_1M"
    bundle = _fake_bundle()
    prepared_bundle: dict = {}
    written_manifest = symbol_dir / higher_level.SIDEPATH_AUDIT_DIRNAME / f"{stub}_L0_to_L4_sidepath_manifest.json"

    def fake_build(segments, *, symbol, base_level):  # type: ignore[no-untyped-def]
        assert segments == [{"idx": 1}, {"idx": 2}]
        assert symbol == "XAUUSD"
        assert base_level == "1M"
        return bundle

    def fake_validate(payload):  # type: ignore[no-untyped-def]
        prepared_bundle.update(payload)
        assert payload["manifest"]["official_engine"] == "sidepath_same_level"
        assert payload["manifest"]["revision"].startswith("sha256:")
        return {"passed": True, "errors": [], "warnings": []}

    def fake_write(payload, *, output_dir, stub):  # type: ignore[no-untyped-def]
        assert payload["manifest"] == prepared_bundle["manifest"]
        assert output_dir.name == higher_level.SIDEPATH_AUDIT_DIRNAME
        output_dir.mkdir(parents=True, exist_ok=True)
        written_manifest.parent.mkdir(parents=True, exist_ok=True)
        written_manifest.write_text("{}", encoding="utf-8")
        return {"manifest": str(written_manifest)}

    def fake_publish(payload, *, output_dir, stub, mt5_dir, signal_payloads=None):  # type: ignore[no-untyped-def]
        assert payload["manifest"] == prepared_bundle["manifest"]
        assert output_dir == symbol_dir
        assert stub == "XAUUSD_KL_TYPE_K_1M"
        assert mt5_dir == tmp_path / "mt5"
        assert isinstance(signal_payloads, dict)
        assert set(signal_payloads) == {"bsp_events"}
        assert signal_payloads["bsp_events"]["schema_version"] == "chan_bsp_events_v1"
        mt5_dir.mkdir(parents=True, exist_ok=True)
        files = [mt5_dir / f"{stub}_L3.json", mt5_dir / f"{stub}_generation.json"]
        for path in files:
            path.write_text("{}", encoding="utf-8")
        return {
            "published_paths": {"L1": str(symbol_dir / f"{stub}_L1.json"), "bsp_events": str(symbol_dir / f"{stub}_bsp_events.json")},
            "mt5_published_paths": {path.stem: str(path) for path in files},
            "signal_payloads": signal_payloads,
        }

    def fake_signals(payload, **kwargs):  # type: ignore[no-untyped-def]
        assert payload["manifest"] == prepared_bundle["manifest"]
        return {
            "signal_status": "ok",
            "signal_failures": {},
            "bsp_events": {
                "schema_version": "chan_bsp_events_v1",
                "status": "ok",
                "manifest_revision": payload["manifest"]["revision"],
                "events": [],
                "triggered_events": [],
            },
        }

    monkeypatch.setattr(higher_level, "build_l0_to_l4_delivery", fake_build)
    monkeypatch.setattr(higher_level, "validate_l0_to_l4_sidepath_bundle", fake_validate)
    monkeypatch.setattr(higher_level, "write_l0_to_l4_delivery", fake_write)
    monkeypatch.setattr(higher_level, "build_sidepath_signal_payloads", fake_signals)
    monkeypatch.setattr(higher_level, "publish_official_same_level_bundle", fake_publish)

    result = higher_level.run_sidepath_high_level(
        [{"idx": 1}, {"idx": 2}],
        symbol="XAUUSD",
        base_level="1M",
        stub=stub,
        symbol_dir=symbol_dir,
        mt5_dir=mt5_dir,
        mode="sidepath",
        klines=[{"time": "2026-01-01 00:00:00", "open": 1, "high": 2, "low": 1, "close": 2, "volume": 1}],
    )

    assert result["engine"] == "sidepath"
    assert result["status"] == "published"
    assert result["authoritative"] == "sidepath_same_level"
    assert result["counts"] == {"L0": 5, "L1": 3, "L2": 2, "L3": 1, "L4": 1}
    assert result["manifest_path"] == str(written_manifest)
    assert result["quality_gate"]["sidepath_core_stable"] is True
    assert result["signal_status"] in {"ok", "warning", "error", "disabled"}
    assert set(result["signal_payloads"]) == {"bsp_events"}
    assert result["published_paths"] == {
        "local:L1": str(symbol_dir / f"{stub}_L1.json"),
        "local:bsp_events": str(symbol_dir / f"{stub}_bsp_events.json"),
        "local:market_structure_snapshot": str(
            symbol_dir / f"{stub}_market_structure_snapshot.json"
        ),
        f"mt5:{stub}_L3": str(mt5_dir / f"{stub}_L3.json"),
        f"mt5:{stub}_generation": str(mt5_dir / f"{stub}_generation.json"),
    }
    assert written_manifest.is_file()
    assert result["signal_payloads"]["bsp_events"]["manifest_revision"] == prepared_bundle["manifest"]["revision"]
    market_path = Path(result["market_structure_snapshot_path"])
    assert market_path == (
        symbol_dir / f"{stub}_market_structure_snapshot.json"
    )
    assert json.loads(market_path.read_text(encoding="utf-8")) == result[
        "online_state"
    ]["market_structure_snapshot"]
    assert set(result["signal_payloads"]) == {"bsp_events"}









def test_official_bsp_failure_never_falls_back_to_legacy_live_or_ea(monkeypatch: pytest.MonkeyPatch) -> None:
    import types
    fake_official = types.SimpleNamespace(
        build_official_bsp_event_bundle=lambda **kwargs: {"schema_version": "chan_bsp_events_v1", "status": "unavailable", "reason": "bad_provenance", "events": [], "triggered_events": []},
    )
    monkeypatch.setitem(sys.modules, "chan_bsp", types.SimpleNamespace(bundle=fake_official))
    monkeypatch.setitem(sys.modules, "chan_bsp.bundle", fake_official)
    result = higher_level.build_sidepath_signal_payloads(_fake_bundle(), symbol="XAUUSD", base_level="1M", klines=[])
    assert result["bsp_events"]["status"] == "unavailable"
    assert result["signal_failures"]["bsp_events"] == "bad_provenance"














def test_market_snapshot_export_never_prefers_stale_online_revision() -> None:
    bundle = {
        "snapshot_revision": "sha256:current",
        "market_structure_snapshot": _market_snapshot(
            source_revision="sha256:current",
            close_time="2026-01-01 09:02:00",
        ),
    }
    stale_online = {
        "last_clock": {
            "as_of_bar_close_time": "2026-01-01 09:01:00",
            "snapshot_revision": "sha256:old",
        },
        "market_structure_snapshot": _market_snapshot(
            source_revision="sha256:old",
            close_time="2026-01-01 09:01:00",
        ),
    }

    selected = higher_level._select_market_structure_snapshot_for_export(
        online_state=stale_online,
        event_bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
    )

    assert selected == bundle["market_structure_snapshot"]
    assert selected["as_of"][
        "source_structure_snapshot_revision"
    ] == "sha256:current"


def test_market_snapshot_export_prefers_current_price_at_same_structure_revision() -> None:
    current = _market_snapshot(
        source_revision="sha256:structure-same",
        close_time="2026-01-01 09:02:00",
        close=101.0,
    )
    stale = _market_snapshot(
        source_revision="sha256:structure-same",
        close_time="2026-01-01 09:01:00",
        close=100.0,
    )

    selected = higher_level._select_market_structure_snapshot_for_export(
        online_state={
            "last_clock": {
                "as_of_bar_close_time": "2026-01-01 09:01:00",
                "snapshot_revision": "sha256:structure-same",
            },
            "market_structure_snapshot": stale,
        },
        event_bundle={
            "snapshot_revision": "sha256:structure-same",
            "market_structure_snapshot": current,
        },
        symbol="XAUUSD",
        base_level="1M",
    )

    assert selected == current
    assert selected["as_of"]["close"] == 101.0
    assert selected["as_of"]["bar_close_time"] == "2026-01-01 09:02:00"


def test_market_snapshot_export_preserves_blocked_observation_boundary() -> None:
    current = _market_snapshot(
        source_revision="sha256:current",
        close_time="2026-01-01 09:02:00",
    )
    selected = higher_level._select_market_structure_snapshot_for_export(
        online_state={
            "observation_status": "blocked",
            "observation_reason": "nonadvancing_official_snapshot_changed",
            "last_clock": {
                "as_of_bar_close_time": "2026-01-01 09:01:00",
                "snapshot_revision": "sha256:old",
            },
            "market_structure_snapshot": {
                "status": "blocked",
                "as_of": {
                    "source_structure_snapshot_revision": "sha256:old"
                },
            },
        },
        event_bundle={
            "snapshot_revision": "sha256:current",
            "market_structure_snapshot": current,
        },
        symbol="XAUUSD",
        base_level="1M",
    )

    assert selected["status"] == "blocked"
    assert selected["as_of"][
        "source_structure_snapshot_revision"
    ] == "sha256:current"
    assert selected["decision"]["entry_authorized"] is False



def test_run_sidepath_high_level_sidepath_validation_failure_does_not_publish(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle = _fake_bundle()
    publish_called = False
    write_called = False

    def fake_publish(*args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal publish_called
        publish_called = True
        return {}

    def fake_write(*args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal write_called
        write_called = True
        return {"manifest": "unused"}

    monkeypatch.setattr(higher_level, "build_l0_to_l4_delivery", lambda *args, **kwargs: bundle)
    monkeypatch.setattr(
        higher_level,
        "validate_l0_to_l4_sidepath_bundle",
        lambda payload: {"passed": False, "errors": ["bad bundle"], "warnings": []},
    )
    monkeypatch.setattr(higher_level, "write_l0_to_l4_delivery", fake_write)
    monkeypatch.setattr(higher_level, "publish_official_same_level_bundle", fake_publish)

    with pytest.raises(RuntimeError, match="bad bundle"):
        higher_level.run_sidepath_high_level(
            [{"idx": 1}],
            symbol="XAUUSD",
            base_level="1M",
            stub="XAUUSD_KL_TYPE_K_1M",
            symbol_dir=tmp_path / "symbol",
            mt5_dir=tmp_path / "mt5",
            mode="sidepath",
        )

    assert write_called is False
    assert publish_called is False





def test_run_sidepath_validation_failure_consumes_closed_prefix_as_blocked_gap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle = _fake_bundle()
    symbol_dir = tmp_path / "symbol"
    stub = "XAUUSD_KL_TYPE_K_1M"

    monkeypatch.setattr(
        higher_level,
        "build_l0_to_l4_delivery",
        lambda *args, **kwargs: bundle,
    )
    monkeypatch.setattr(
        higher_level,
        "validate_l0_to_l4_sidepath_bundle",
        lambda payload: {
            "passed": False,
            "errors": ["transient invalid official prefix"],
            "warnings": [],
        },
    )

    with pytest.raises(RuntimeError, match="transient invalid official prefix"):
        higher_level.run_sidepath_high_level(
            [{"idx": 1}],
            symbol="XAUUSD",
            base_level="1M",
            stub=stub,
            symbol_dir=symbol_dir,
            mt5_dir=tmp_path / "mt5",
            mode="sidepath",
            klines=[{"time": "2026-01-01 09:01:00"}],
        )

    # Validation failure is not a publication, but the closed-prefix causal
    # barrier is persisted atomically so the next valid prefix must warm up.
    state_path = symbol_dir / f"{stub}_bsp_online_state.json"
    assert state_path.exists()
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["pending_blocked_gap_recovery"] is True
    assert state["observation_status"] == "blocked"
    assert (symbol_dir / f"{stub}_bsp_macd_early_warning_state.json").exists()
    assert not (symbol_dir / f"{stub}_L0_to_L4_publication_receipt.json").exists()
