from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_mt5_periodic_sync.py"
sys.path.insert(0, str(SCRIPT.parent))
spec = importlib.util.spec_from_file_location("run_mt5_periodic_sync_grid", SCRIPT)
periodic = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(periodic)


def test_periodic_runner_runs_immediately_then_sleeps_fixed_interval() -> None:
    events: list[tuple[str, int | float]] = []

    def run(cycle: int) -> None:
        events.append(("run", cycle))

    def sleeper(delay: float) -> None:
        events.append(("sleep", delay))

    periodic._run_periodically(
        run,
        sleeper=sleeper,
        rest_seconds=7,
        start_cycle=1,
        max_cycles=3,
    )

    assert events == [
        ("run", 1),
        ("sleep", 7),
        ("run", 2),
        ("sleep", 7),
        ("run", 3),
    ]


def test_rest_interval_must_be_a_positive_integer() -> None:
    assert periodic._normalize_rest_between_cycles_seconds("1800") == 1800
    for value in (0, -1, 1.5, True, None):
        try:
            periodic._normalize_rest_between_cycles_seconds(value)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected ValueError for {value!r}")


def test_periodic_runner_waits_and_continues_after_persisted_cycle_job_failure(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    events: list[tuple[str, int | float]] = []
    manifest_path = tmp_path / "cycle.json"

    def run(cycle: int) -> None:
        events.append(("run", cycle))
        if cycle == 1:
            raise periodic.CycleJobFailure(
                "sidepath failed",
                cycle_index=cycle,
                manifest_path=manifest_path,
                failed_count=2,
                failure_class="transient_broker_or_io",
            )

    periodic._run_periodically(
        run,
        sleeper=lambda delay: events.append(("sleep", delay)),
        rest_seconds=7,
        start_cycle=1,
        max_cycles=2,
    )

    assert events == [("run", 1), ("sleep", 7), ("run", 2)]
    output = capsys.readouterr().out
    assert "第 1 轮失败" in output
    assert "本轮失败已记录" in output
    assert "事务恢复流程处理" in output


@pytest.mark.parametrize(
    "failure_class",
    ["unknown", "deterministic_contract", "transient_broker_or_io", "market_frontier_blocked"],
)
def test_periodic_runner_dispatches_all_after_a_symbol_fails(
    tmp_path: Path, failure_class: str,
) -> None:
    calls: list[tuple[int, list[str]]] = []

    def run(cycle: int, selected: list[str]) -> None:
        calls.append((cycle, list(selected)))
        if cycle == 1:
            raise periodic.CycleJobFailure(
                "one symbol failed",
                cycle_index=cycle,
                manifest_path=tmp_path / "cycle.json",
                failed_count=1,
                failure_class=failure_class,
                failed_jobs=[{
                    "symbol": "EURUSD", "status": "failed",
                    "failure_class": failure_class,
                }],
                results=[{"symbol": "NZDUSD", "status": "ok"}],
            )

    sleeps: list[float] = []
    periodic._run_periodically(
        run,
        symbols=["EURUSD", "NZDUSD"],
        sleeper=sleeps.append,
        rest_seconds=2,
        max_cycles=3,
    )

    assert calls == [
        (1, ["EURUSD", "NZDUSD"]),
        (2, ["EURUSD", "NZDUSD"]),
        (3, ["EURUSD", "NZDUSD"]),
    ]
    assert sleeps == [2, 2]


def test_periodic_runner_dispatches_all_with_a_stalled_checkpoint(tmp_path: Path) -> None:
    calls: list[tuple[int, list[str]]] = []
    failed = {
        "symbol": "EURUSD",
        "status": "failed",
        "failure_class": "timeout_or_budget",
        "resumable": True,
        "checkpoint_progress": {
            "checkpoint_identity": "same-input",
            "completed_work_count": 4,
            "work_key": "same-work",
        },
    }

    def run(cycle: int, selected: list[str]) -> None:
        calls.append((cycle, list(selected)))
        if "EURUSD" in selected:
            raise periodic.CycleJobFailure(
                "budget slice incomplete",
                cycle_index=cycle,
                manifest_path=tmp_path / f"cycle-{cycle}.json",
                failed_count=1,
                failure_class="timeout_or_budget",
                failed_jobs=[failed],
                results=[
                    {"symbol": symbol, "status": "ok"}
                    for symbol in selected if symbol != "EURUSD"
                ],
            )

    periodic._run_periodically(
        run,
        symbols=["EURUSD", "NZDUSD"],
        sleeper=lambda _: None,
        rest_seconds=1,
        max_cycles=5,
    )

    assert calls == [(cycle, ["EURUSD", "NZDUSD"]) for cycle in range(1, 6)]


def test_periodic_runner_does_not_swallow_fatal_exceptions() -> None:
    def run(cycle: int) -> None:
        raise ValueError(f"fatal cycle {cycle}")

    with pytest.raises(ValueError, match="fatal cycle 1"):
        periodic._run_periodically(
            run,
            sleeper=lambda delay: None,
            rest_seconds=7,
            max_cycles=2,
        )


def test_contract_failure_stops_without_sleep_or_retry(tmp_path: Path) -> None:
    events = []

    def run(cycle: int) -> None:
        events.append(("run", cycle))
        raise periodic.CycleJobFailure(
            "contract failed", cycle_index=cycle, manifest_path=tmp_path / "cycle.json",
            failed_count=1, failure_class="deterministic_contract",
        )

    with pytest.raises(periodic.CycleJobFailure):
        periodic._run_periodically(
            run, sleeper=lambda delay: events.append(("sleep", delay)), max_cycles=2,
        )
    assert events == [("run", 1)]
    assert periodic._cycle_failure_class({"failed_jobs": [{"failure_class": "deterministic_contract"}]}) == "deterministic_contract"
    assert periodic._cycle_failure_class({"results": [{"error": "WinError 32"}]}) == "transient_broker_or_io"


def test_scheduler_result_binds_current_process_and_launch(tmp_path: Path, monkeypatch) -> None:
    import json
    import os

    result_path = tmp_path / "scheduler.json"
    monkeypatch.setenv("MT5_SYNC_CYCLE_RESULT_FILE", str(result_path))
    monkeypatch.setenv("MT5_SYNC_LAUNCH_TOKEN", "current-token")
    monkeypatch.setenv("MT5_SYNC_SCHEDULER_CYCLE", "7")
    manifest = {"failed": 1, "cycle_failure_class": "deterministic_contract"}
    periodic._prepare_cycle_manifest_paths(manifest, tmp_path, 1)
    periodic._persist_cycle_manifest(manifest)
    proof = json.loads(result_path.read_text(encoding="utf-8"))
    assert proof["scheduler_launch_token"] == "current-token"
    assert proof["scheduler_cycle_index"] == 7
    assert proof["runner_pid"] == os.getpid()
    assert proof["periodic_cycle_index"] == 1


def test_cycle_manifest_is_saved_to_latest_and_unique_snapshot(tmp_path: Path) -> None:
    manifest = {"ok": 1, "failed": 0}
    latest_path, cycle_path = periodic._prepare_cycle_manifest_paths(manifest, tmp_path, 3)
    periodic._persist_cycle_manifest(manifest)

    assert latest_path == tmp_path / "manifest.json"
    assert latest_path.exists()
    assert cycle_path.exists()
    assert cycle_path.parent == tmp_path / "logs" / "cycles"
    assert "cycle0003" in cycle_path.name
    assert latest_path.read_text(encoding="utf-8") == cycle_path.read_text(encoding="utf-8")



def test_broker_fatal_manifest_is_not_recoverable_cycle_failure() -> None:
    manifest = {
        "failed": 2,
        "broker_fatal_error": "broker exited before request completion",
        "broker_fatal_errors": ["broker exited before request completion"],
        "failed_jobs": [
            {
                "symbol": "EURUSD",
                "base_level": "1M",
                "status": "failed",
                "broker_fatal": True,
                "broker_fatal_error": "broker exited before request completion",
            }
        ],
    }

    with pytest.raises(RuntimeError, match="MT5 broker fatal error") as captured:
        periodic._raise_if_broker_fatal(manifest)

    assert type(captured.value) is RuntimeError
    assert not isinstance(captured.value, periodic.CycleJobFailure)


def test_log_mirror_failure_disables_only_file_logging() -> None:
    import io

    class FailingLog:
        def write(self, text: str) -> int:
            raise OSError("disk full")

        def flush(self) -> None:
            raise OSError("disk full")

        def close(self) -> None:
            pass

    console = io.StringIO()
    original_stderr = io.StringIO()
    state = periodic._TeeLogState(FailingLog(), original_stderr)
    tee = periodic._TeeTextIO(console, state)

    assert tee.write("first\n") == len("first\n")
    assert tee.write("second\n") == len("second\n")
    assert console.getvalue() == "first\nsecond\n"
    assert original_stderr.getvalue().count("log I/O failure") == 1
