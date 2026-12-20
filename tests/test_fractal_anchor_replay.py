from __future__ import annotations

import sys
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths

add_project_paths()

from a_share_scanner import fractal_anchor_replay, fractal_bsp, fractal_history, l0_signal_state


def _stamp(index: int) -> str:
    start = datetime(2026, 10, 20, 9, 35)
    return (start + timedelta(minutes=5 * index)).strftime("%Y-%m-%d %H:%M:%S")


def _fixture(side: str = "buy", *, rule: str = "rule-a") -> tuple[dict, list[dict], dict]:
    rows = [
        {
            "time": _stamp(index),
            "closed_at": _stamp(index),
            "open": 10.0,
            "high": 12.0,
            "low": 8.0,
            "close": 10.0,
            "volume": 100,
        }
        for index in range(11)
    ]
    if side == "buy":
        prices = (12.0, 8.0, 11.0, 9.0)
        directions = ("down", "up", "down")
        code = "1B"
    else:
        prices = (8.0, 12.0, 9.0, 11.0)
        directions = ("up", "down", "up")
        code = "1S"
    atoms = [
        {
            "idx": 21,
            "direction": directions[0],
            "t1": _stamp(0),
            "t2": _stamp(2),
            "p1": prices[0],
            "p2": prices[1],
            "low": min(prices[0], prices[1]),
            "high": max(prices[0], prices[1]),
            "is_sure": True,
            "source_root_l0_segment_indices": [101],
        },
        {
            "idx": 22,
            "direction": directions[1],
            "t1": _stamp(2),
            "t2": _stamp(7),
            "p1": prices[1],
            "p2": prices[2],
            "low": min(prices[1], prices[2]),
            "high": max(prices[1], prices[2]),
            "is_sure": True,
            "source_root_l0_segment_indices": [102],
        },
        {
            "idx": 23,
            "direction": directions[2],
            "t1": _stamp(7),
            "t2": _stamp(10),
            "p1": prices[2],
            "p2": prices[3],
            "low": min(prices[2], prices[3]),
            "high": max(prices[2], prices[3]),
            "is_sure": False,
            "source_root_l0_segment_indices": [103],
        },
    ]
    owner = {
        "final_unit_id": 1,
        "completion_state": "forming",
        "unit_type": "boundary_pending",
        "is_sure": False,
        "boundary_pending_side": "suffix",
        "forming_kind": "raw_pending",
        "unresolved_reason": "rightmost_walk_still_forming",
        "direction": directions[2],
        "segment_indices": [21, 22, 23],
    }
    bundle = {
        "analysis_report": {
            "levels": [
                {
                    "level": "L0",
                    "payload": {
                        "rule_version": rule,
                        "segments": atoms,
                        "final_units": [owner],
                    },
                }
            ]
        }
    }
    event = {
        "event_id": f"historical-{code}",
        "symbol": "300001.SZ",
        "base_level": "5M",
        "bsp_code": code,
        "bsp_family": "first",
        "side": side,
        "signal_kind": "divergence_fractal",
        "formal_bsp": True,
        "event_time": _stamp(2),
        "event_price": prices[1],
        "confirmation_time": _stamp(3),
        "critical_leg": {"segment_idx": 21, "root_l0_segment_indices": [101]},
        "signal_evidence": {
            "verified": True,
            "internal": {"native_origin": {"t1": _stamp(0), "p1": prices[0]}},
        },
    }
    return bundle, rows, event


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_recovers_mirrored_anchor_only_from_closed_prefix_before_return(
    monkeypatch: pytest.MonkeyPatch, side: str
) -> None:
    bundle, rows, event = _fixture(side)
    seen: list[list[dict]] = []

    def replay(**kwargs):
        prefix = deepcopy(kwargs["rows"])
        seen.append(prefix)
        found = deepcopy(event)
        found["confirmation_time"] = prefix[-1]["closed_at"]
        return [found]

    monkeypatch.setattr(fractal_anchor_replay, "_replay_first_events", replay)
    monkeypatch.setattr(fractal_bsp, "fractal_signal_verified", lambda value: value.get("signal_evidence", {}).get("verified") is True)

    result = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle,
        rows=rows,
        symbol="300001.SZ",
        base_level="5M",
        previous_history={},
        previous_replay={},
        prefix_verified=True,
    )

    assert len(seen) == 1
    assert seen[0][-1]["closed_at"] == _stamp(3)
    assert seen[0][-1]["closed_at"] < _stamp(7)
    record = next(iter(result["history"].values()))
    assert record["event"]["bsp_code"] == ("1B" if side == "buy" else "1S")
    assert record["first_signal_prefix_rows"] == 4
    assert record["provenance"] == "causal_prefix_replay"
    assert record["historical_first_discovery_claimed"] is False
    assert result["diagnostics"]["recovered"] == 1


def test_budget_resumes_then_complete_target_does_zero_recompute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle, rows, _event = _fixture()
    calls: list[int] = []

    def replay(**kwargs):
        calls.append(len(kwargs["rows"]))
        return []

    monkeypatch.setattr(fractal_anchor_replay, "_replay_first_events", replay)

    first = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history={}, previous_replay={}, prefix_verified=True,
        max_prefixes=1,
    )
    assert calls == [4]
    assert first["diagnostics"]["status"] == "pending"

    second = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history=first["history"], previous_replay=first["replay"],
        prefix_verified=True, max_prefixes=8,
    )
    assert calls == [4, 5, 6, 7]
    assert second["diagnostics"]["status"] == "complete"

    third = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history=second["history"], previous_replay=second["replay"],
        prefix_verified=True,
    )
    assert calls == [4, 5, 6, 7]
    assert third["diagnostics"]["attempted_prefixes"] == 0
    assert third["diagnostics"]["status"] == "complete"


def test_stock_observation_survives_trim_and_rule_change_without_granting_anchor(monkeypatch):
    _bundle, rows, event = _fixture()
    monkeypatch.setattr(fractal_bsp, "fractal_signal_verified", lambda value: True)
    old_rows = [{**rows[0], "time": _stamp(-1), "closed_at": _stamp(-1)}, *rows[:4]]
    old, _ = l0_signal_state.reconcile_confirmed_signal_state(
        None, [event], rows=old_rows, signal_revision="old", strategy_revision="old",
        observed_at=_stamp(4),
    )
    observations = l0_signal_state.first_class_observations(old, rows=rows)
    assert len(observations) == 1
    assert not l0_signal_state.first_class_anchors_for_prefix(
        old, rows=rows, signal_revision="new", strategy_revision="new", replay=False,
    )
    shifted_event = {**event, "event_id": "reindexed", "confirmation_time": _stamp(10)}
    shifted_event["critical_leg"] = {"segment_idx": 20, "root_l0_segment_indices": [100]}
    proposal, annotations = l0_signal_state.reconcile_confirmed_signal_state(
        old, [shifted_event], rows=rows, signal_revision="new", strategy_revision="new",
        observed_at=_stamp(11), prior_first_class_observations=observations,
    )
    annotation = annotations["reindexed"]
    assert annotation["first_observed_market_time"] == _stamp(3)
    assert annotation["first_observed_at"] == _stamp(4)
    assert annotation["evidence_confirmation_time"] == _stamp(10)
    assert annotation["signal_price"] == old_rows[-1]["close"]
    assert annotation["signal_bar_index"] == 3
    assert proposal["first_class_observations"] == observations
    assert proposal["first_class_history"]["reindexed"]["first_signal_time"] == _stamp(10)
    changed = [*rows, {**rows[-1], "time": _stamp(11), "closed_at": _stamp(11), "low": 7.99}]
    assert not fractal_history.verified_first_class_anchors(
        proposal["first_class_history"], rows=changed, prefix_verified=True,
    )


def test_stock_cursor_binds_order_and_causal_input_and_skips_audit_rejection(monkeypatch):
    bundle, rows, event = _fixture()
    calls = []
    key = fractal_history.first_class_observation_key(event)

    def replay(**kwargs):
        assert kwargs["cold_full_initialization"] is True
        calls.append(kwargs["rows"][-1]["closed_at"])
        if calls[-1] == _stamp(5):
            raise fractal_anchor_replay._PrefixAuditRejected("known structure rejection")
        return []

    monkeypatch.setattr(fractal_anchor_replay, "_replay_first_events", replay)

    def recover(current, previous=None):
        return fractal_anchor_replay.recover_first_class_history(
            bundle=bundle, rows=current, symbol="300001.SZ", base_level="5M",
            previous_history={}, previous_replay=previous, prefix_verified=False,
            max_prefixes=1, cold_full_initialization=True, strategy_revision="stock-rule",
            previous_observations={key: {"first_observed_market_time": _stamp(5)}},
        )

    first = recover(rows)
    target = first["diagnostics"]["targets"][0]
    assert target["status"] == "pending"
    assert target["audit_rejected_prefixes"] == 1
    assert target["no_match_prefixes"] == 0
    assert target["next_prefix_cutoff"] == _stamp(3)
    assert not first["diagnostics"]["errors"]

    after_return = deepcopy(rows)
    after_return[-1]["volume"] += 1
    second = recover(after_return, first["replay"])
    assert second["diagnostics"]["targets"][0]["no_match_prefixes"] == 1
    assert second["diagnostics"]["targets"][0]["next_prefix_cutoff"] == _stamp(4)

    before_return = deepcopy(after_return)
    before_return[0]["volume"] += 1
    third = recover(before_return, second["replay"])
    assert third["diagnostics"]["targets"][0]["cursor_reset"] is True
    assert calls == [_stamp(5), _stamp(3), _stamp(5)]


@pytest.mark.parametrize("retry_prior_error", [False, True])
def test_stock_shortened_budget_defers_and_retries_same_prefix(monkeypatch, retry_prior_error):
    bundle, rows, _event = _fixture()
    now = [0.0]
    calls = []
    budget = 20 if retry_prior_error else 10

    def replay(**kwargs):
        calls.append((kwargs["rows"][-1]["closed_at"], kwargs["timeout_seconds"]))
        if retry_prior_error and len(calls) == 1:
            raise RuntimeError("operational failure on first run")
        now[0] += budget - 3
        if kwargs["timeout_seconds"] < budget:
            raise TimeoutError("partial budget")
        return []

    monkeypatch.setattr(fractal_anchor_replay.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(fractal_anchor_replay, "_replay_first_events", replay)
    args = dict(bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
                previous_history={}, prefix_verified=False, cold_full_initialization=True,
                strategy_revision="stock-rule", budget_seconds=budget, max_prefixes=8)
    previous = None
    if retry_prior_error:
        failed = fractal_anchor_replay.recover_first_class_history(**args, previous_replay=None)
        assert failed["diagnostics"]["status"] == "error"
        previous = failed["replay"]
        monkeypatch.setenv("CHAN_BSP_ANCHOR_RETRY_ERRORS", "1")
    first = fractal_anchor_replay.recover_first_class_history(**args, previous_replay=previous)
    monkeypatch.delenv("CHAN_BSP_ANCHOR_RETRY_ERRORS", raising=False)
    assert first["diagnostics"]["status"] == "pending"
    assert first["diagnostics"]["errors"] == []
    assert first["diagnostics"]["targets"][0]["next_prefix_cutoff"] == _stamp(4)
    second = fractal_anchor_replay.recover_first_class_history(**args, previous_replay=first["replay"])
    assert second["diagnostics"]["targets"][0]["next_prefix_cutoff"] == _stamp(5)
    start = int(retry_prior_error)
    assert calls[start:start + 3] == [(_stamp(3), budget), (_stamp(4), 3), (_stamp(4), budget)]


def test_strategy_epoch_change_discards_pending_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle, rows, _event = _fixture(rule="rule-a")
    calls: list[int] = []
    monkeypatch.setattr(
        fractal_anchor_replay,
        "_replay_first_events",
        lambda **kwargs: calls.append(len(kwargs["rows"])) or [],
    )
    first = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history={}, previous_replay={}, prefix_verified=True,
        max_prefixes=1,
    )
    changed, _rows, _event = _fixture(rule="rule-b")
    second = fractal_anchor_replay.recover_first_class_history(
        bundle=changed, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history=first["history"], previous_replay=first["replay"],
        prefix_verified=True, max_prefixes=1,
    )
    assert calls == [4, 4]
    assert first["replay"]["epoch_revision"] != second["replay"]["epoch_revision"]
    assert second["diagnostics"]["epoch_reset"] is True


def test_return_extension_reuses_same_pending_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle, rows, _event = _fixture()
    calls: list[int] = []
    monkeypatch.setattr(
        fractal_anchor_replay,
        "_replay_first_events",
        lambda **kwargs: calls.append(len(kwargs["rows"])) or [],
    )
    first = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history={}, previous_replay={}, prefix_verified=True,
        max_prefixes=1,
    )
    extended = deepcopy(bundle)
    returning = extended["analysis_report"]["levels"][0]["payload"]["segments"][-1]
    returning.update(t2=_stamp(11), p2=10.0, high=11.0, low=9.0)
    second = fractal_anchor_replay.recover_first_class_history(
        bundle=extended, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history=first["history"], previous_replay=first["replay"],
        prefix_verified=True, max_prefixes=1,
    )
    assert calls == [4, 5]
    assert set(first["replay"]["targets"]) == set(second["replay"]["targets"])


def test_replay_error_is_checkpointed_without_blind_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle, rows, _event = _fixture()
    calls: list[int] = []

    def fail(**kwargs):
        calls.append(len(kwargs["rows"]))
        raise RuntimeError("bounded replay failure")

    monkeypatch.setattr(fractal_anchor_replay, "_replay_first_events", fail)
    first = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history={}, previous_replay={}, prefix_verified=True,
    )
    second = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history=first["history"], previous_replay=first["replay"],
        prefix_verified=True,
    )
    assert calls == [4]
    assert first["diagnostics"]["status"] == "error"
    assert second["diagnostics"]["status"] == "error"
    target = next(iter(second["replay"]["targets"].values()))
    assert target["status"] == "error"
    assert target["errors"][0]["prefix_count"] == 4


def test_explicit_error_retry_uses_runtime_budget_once_and_can_recover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle, rows, event = _fixture()
    calls: list[tuple[int, int]] = []

    def replay(**kwargs):
        calls.append((len(kwargs["rows"]), kwargs["timeout_seconds"]))
        if len(calls) == 1:
            raise TimeoutError("historical_anchor_prefix_replay_timed_out_after_10s")
        found = deepcopy(event)
        found["confirmation_time"] = kwargs["rows"][-1]["closed_at"]
        return [found]

    monkeypatch.setattr(fractal_anchor_replay, "_replay_first_events", replay)
    monkeypatch.setattr(
        fractal_bsp,
        "fractal_signal_verified",
        lambda value: value.get("signal_evidence", {}).get("verified") is True,
    )
    first = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history={}, previous_replay={}, prefix_verified=True,
    )
    monkeypatch.setenv("CHAN_BSP_ANCHOR_RETRY_ERRORS", "1")
    monkeypatch.setenv("CHAN_BSP_ANCHOR_REPLAY_BUDGET_SECONDS", "180")
    monkeypatch.setenv("CHAN_BSP_ANCHOR_REPLAY_MAX_PREFIXES", "8")
    second = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history=first["history"], previous_replay=first["replay"],
        prefix_verified=True,
    )

    assert [count for count, _timeout in calls] == [4, 4]
    assert calls[0][1] <= 10
    assert calls[1][1] > 10
    target = next(iter(second["replay"]["targets"].values()))
    assert target["status"] == "recovered"
    assert target["error_retry_count"] == 1
    assert target["prior_errors"][0]["message"].endswith("after_10s")
    assert second["diagnostics"]["status"] == "recovered"

    third = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history=second["history"], previous_replay=second["replay"],
        prefix_verified=True,
    )
    existing = next(iter(third["replay"]["targets"].values()))
    assert [count for count, _timeout in calls] == [4, 4]
    assert existing["status"] == "existing"
    assert existing["attempted_prefixes"] == target["attempted_prefixes"]
    assert existing["error_retry_count"] == 1
    assert existing["errors"] == target["errors"]
    assert existing["prior_errors"] == target["prior_errors"]
    assert existing["last_error"] == target["last_error"]


def test_explicit_error_retry_stops_after_one_failed_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle, rows, _event = _fixture()
    calls: list[int] = []

    def fail(**kwargs):
        calls.append(len(kwargs["rows"]))
        raise TimeoutError(f"attempt-{len(calls)}")

    monkeypatch.setattr(fractal_anchor_replay, "_replay_first_events", fail)
    first = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history={}, previous_replay={}, prefix_verified=True,
    )
    monkeypatch.setenv("CHAN_BSP_ANCHOR_RETRY_ERRORS", "1")
    monkeypatch.setenv("CHAN_BSP_ANCHOR_REPLAY_BUDGET_SECONDS", "180")
    second = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history=first["history"], previous_replay=first["replay"],
        prefix_verified=True,
    )
    third = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history=second["history"], previous_replay=second["replay"],
        prefix_verified=True,
    )

    assert calls == [4, 4]
    target = next(iter(third["replay"]["targets"].values()))
    assert target["status"] == "error"
    assert target["error_retry_count"] == 1
    assert [error["message"] for error in target["errors"]] == ["attempt-1", "attempt-2"]


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("CHAN_BSP_ANCHOR_RETRY_ERRORS", "yes", "must be 0 or 1"),
        ("CHAN_BSP_ANCHOR_RETRY_ERRORS", "1", "requires an explicit"),
        ("CHAN_BSP_ANCHOR_REPLAY_BUDGET_SECONDS", "301", "must be between"),
        ("CHAN_BSP_ANCHOR_REPLAY_MAX_PREFIXES", "65", "must be between"),
    ],
)
def test_invalid_anchor_replay_runtime_option_fails_clearly(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str, message: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=message):
        fractal_anchor_replay.anchor_replay_runtime_options()


def test_two_terminal_candidates_share_prefix_budget_fairly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle, rows, _event = _fixture()
    payload = bundle["analysis_report"]["levels"][0]["payload"]
    payload["segments"][-1]["is_sure"] = True
    payload["segments"].append({
        "idx": 24, "direction": "up", "t1": _stamp(10), "t2": _stamp(11),
        "p1": 9.0, "p2": 10.0, "low": 9.0, "high": 10.0,
        "is_sure": False, "source_root_l0_segment_indices": [104],
    })
    payload["final_units"][0].update(
        direction="up", segment_indices=[21, 22, 23, 24]
    )
    calls: list[int] = []
    monkeypatch.setattr(
        fractal_anchor_replay,
        "_replay_first_events",
        lambda **kwargs: calls.append(len(kwargs["rows"])) or [],
    )
    result = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history={}, previous_replay={}, prefix_verified=True,
        max_prefixes=2,
    )
    assert result["diagnostics"]["candidate_count"] == 2
    assert calls == [4, 9]
    assert [row["attempted_prefixes"] for row in result["diagnostics"]["targets"]] == [1, 1]


def test_full_prefix_worker_timeout_kills_private_process_tree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class HungWorker:
        pid = 43210
        returncode = None

        def __init__(self):
            self.waits = 0
            self.killed = False

        def wait(self, timeout):
            self.waits += 1
            if self.waits == 1:
                raise fractal_anchor_replay.subprocess.TimeoutExpired("worker", timeout)
            self.returncode = -9
            return self.returncode

        def poll(self):
            return self.returncode

        def kill(self):
            self.killed = True
            self.returncode = -9

    worker = HungWorker()
    tree_kills: list[int] = []
    monkeypatch.setattr(fractal_anchor_replay.subprocess, "Popen", lambda *args, **kwargs: worker)
    if fractal_anchor_replay.os.name == "nt":
        monkeypatch.setattr(
            fractal_anchor_replay.subprocess,
            "run",
            lambda *args, **kwargs: tree_kills.append(worker.pid),
        )
    else:
        monkeypatch.setattr(
            fractal_anchor_replay.os,
            "killpg",
            lambda pid, sig: tree_kills.append(pid),
        )

    with pytest.raises(TimeoutError, match="prefix_replay_timed_out"):
        fractal_anchor_replay._replay_first_events(
            rows=[{"time": _stamp(0), "closed_at": _stamp(0)}],
            symbol="300001.SZ", base_level="5M", rust_bin=None,
            timeout_seconds=1,
        )
    assert tree_kills == [worker.pid]
    assert worker.waits == 2


@pytest.mark.parametrize("failure", ["wrong_proof", "late_confirmation"])
def test_rejects_nonmatching_or_late_first_event(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    bundle, rows, event = _fixture()

    def replay(**kwargs):
        found = deepcopy(event)
        if failure == "wrong_proof":
            found["critical_leg"]["root_l0_segment_indices"] = [999]
        else:
            found["confirmation_time"] = _stamp(7)
        return [found]

    monkeypatch.setattr(fractal_anchor_replay, "_replay_first_events", replay)
    monkeypatch.setattr(fractal_bsp, "fractal_signal_verified", lambda value: value.get("signal_evidence", {}).get("verified") is True)
    result = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=rows, symbol="300001.SZ", base_level="5M",
        previous_history={}, previous_replay={}, prefix_verified=True,
    )
    assert result["history"] == {}
    assert result["diagnostics"]["recovered"] == 0
    assert result["diagnostics"]["status"] == "complete"

