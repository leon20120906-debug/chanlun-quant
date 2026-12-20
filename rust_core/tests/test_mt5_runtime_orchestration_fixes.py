from __future__ import annotations

import importlib.util
import json
import gzip
import inspect
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]
RUST = REPO / "rust_core"
sys.path[:0] = [str(RUST / "src"), str(REPO / "delivery" / "src")]

from mt5_sync_support.failure_classification import (
    classify_failure,
    exception_failure_details,
    retry_policy,
)
from mt5_sync_support.io import load_config, resolve_mt5_terminal_executable
from mt5_sync_support import mt5_broker
from mt5_sync_support import higher_level
import mt5_sync_engine as engine


def _load_periodic():
    path = RUST / "scripts" / "run_mt5_periodic_sync.py"
    spec = importlib.util.spec_from_file_location("runtime_fixes_periodic", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_config_parser_accepts_bom_plain_utf8_and_chinese(tmp_path: Path) -> None:
    expected = {"symbols": ["欧元", "纳斯达克100"], "输出": "中文路径"}
    for name, encoding in (("plain.json", "utf-8"), ("bom.json", "utf-8-sig")):
        path = tmp_path / name
        path.write_text(json.dumps(expected, ensure_ascii=False), encoding=encoding)
        assert load_config(path) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("pending_common_window_requires_l2_anchor", "recoverable_initialization"),
        ("pending_only_latest_checkpoint_file_binding_invalid", "corrupt_formal_state"),
        ("rule_change_rebaseline_changed_verified_checkpoint_required", "corrupt_formal_state"),
        ("job timed out after 1800 seconds", "timeout_or_budget"),
        ("[WinError 32] file in use", "transient_broker_or_io"),
    ],
)
def test_failure_taxonomy_controls_retry(message: str, expected: str) -> None:
    assert classify_failure(message) == expected
    assert retry_policy(expected)["retry"] is (expected == "transient_broker_or_io")


def test_explicit_broker_timeout_precedes_generic_timeout_class() -> None:
    assert classify_failure(
        "broker fetch deadline exceeded",
        exception_type="Mt5BrokerTimeout",
        explicit_class="timeout_or_budget",
        timed_out=True,
    ) == "transient_broker_or_io"
    assert classify_failure(
        "broker request deadline exceeded",
        exception_type="TimeoutError",
        timed_out=True,
    ) == "transient_broker_or_io"
    assert classify_failure(
        "execution_budget_exhausted:r3",
        exception_type="RuntimeBudgetIncomplete",
        explicit_class="timeout_or_budget",
    ) == "timeout_or_budget"


def test_analysis_budget_clock_excludes_fetch_and_keeps_recursive_work() -> None:
    assert engine._analysis_elapsed_for_budget(
        carried_seconds=20,
        invocation_started=100,
        excluded_fetch_seconds=300,
        now=500,
    ) == 120
    source = inspect.getsource(engine._process_symbol_unlocked)
    assert '"analysis_elapsed_seconds"' in source
    assert '"job_started_monotonic"' not in source


def test_transient_retry_is_bounded_and_backed_off(tmp_path: Path) -> None:
    periodic = _load_periodic()
    events = []

    def fail(cycle: int) -> None:
        events.append(("run", cycle))
        raise periodic.CycleJobFailure(
            "busy", cycle_index=cycle, manifest_path=tmp_path / "m.json",
            failed_count=1, failure_class="transient_broker_or_io",
        )

    with pytest.raises(periodic.CycleJobFailure):
        periodic._run_periodically(
            fail, rest_seconds=2, sleeper=lambda value: events.append(("sleep", value)),
        )
    assert events == [
        ("run", 1), ("sleep", 2), ("run", 2), ("sleep", 4),
        ("run", 3), ("sleep", 8), ("run", 4),
    ]


def test_resumable_budget_failure_keeps_checkpoint_metadata() -> None:
    exc = RuntimeError("execution_budget_exhausted:joint_search")
    exc.failure_class = "timeout_or_budget"
    exc.search_status = "incomplete"
    exc.checkpoint_path = "D:/isolated/checkpoint"
    exc.checkpoint_identity = "identity-1"
    exc.checkpoint_completed_work_count = 7
    exc.resume_cursor = "identity-1:7:0"
    exc.stage = "joint_search"
    exc.resumable = True
    assert classify_failure(exc, explicit_class=exc.failure_class) == "timeout_or_budget"
    assert exception_failure_details(exc) == {
        "search_status": "incomplete",
        "checkpoint_path": "D:/isolated/checkpoint",
        "checkpoint_identity": "identity-1",
        "checkpoint_completed_work_count": 7,
        "resume_cursor": "identity-1:7:0",
        "stage": "joint_search",
        "resumable": True,
    }


def test_checkpoint_cursor_is_attached_for_bounded_continuation(tmp_path: Path) -> None:
    progress = tmp_path / "checkpoint" / "progress.json.gz"
    progress.parent.mkdir()
    with gzip.open(progress, "wt", encoding="utf-8") as stream:
        json.dump({
            "checkpoint_identity": "identity-1",
            "completed_work_count": 7,
            "cache_hits": 2,
            "work_key": "work-8",
            "stage": "r3",
        }, stream)
    failure = {"resumable": True, "checkpoint_path": str(progress.parent)}
    engine._attach_search_checkpoint_progress(failure)
    assert failure["checkpoint_progress"] == {
        "checkpoint_identity": "identity-1",
        "completed_work_count": 7,
        "cache_hits": 2,
        "work_key": "work-8",
        "resume_cursor": "",
        "stage": "r3",
    }
    fallback = {
        "resumable": True,
        "checkpoint_path": str(tmp_path / "not-readable"),
        "checkpoint_identity": "identity-2",
        "checkpoint_completed_work_count": 9,
        "resume_cursor": "identity-2:9:1",
        "stage": "r2",
    }
    engine._attach_search_checkpoint_progress(fallback)
    assert fallback["resumable"] is True
    assert fallback["checkpoint_progress"]["resume_cursor"] == "identity-2:9:1"


def test_outer_timeout_resumes_only_bound_completed_checkpoint(tmp_path: Path) -> None:
    from chan_recursive_engine.pipeline import search_runtime as runtime

    checkpoint_root = tmp_path / "cp"
    input_snapshot = {"rows": [{"time": "2026-01-01 00:00:00"}]}
    binding = {
        "schema": "v53_runtime_checkpoint_v1",
        "algorithm_revision": "sha256:test",
        "input_revision": runtime._digest(input_snapshot),
        "mode": "incremental",
        "scope": {"symbol": "EURUSD", "base_level": "1M"},
        "policy": "unchanged-v53-test",
    }
    identity = runtime._digest(binding)
    checkpoint = runtime.checkpoint_directory(checkpoint_root, identity)
    runtime._atomic(checkpoint / "binding.json.gz", runtime._encode(binding))
    runtime._atomic(
        checkpoint / "input_snapshot.json.gz", runtime._encode(input_snapshot)
    )
    runtime._atomic(checkpoint / "work" / "completed.json.gz", {"completed": True})
    cursor = f"{identity}:1:0"
    search_progress = {
        "checkpoint_identity": identity,
        "completed_work_count": 1,
        "cache_hits": 0,
        "resume_cursor": cursor,
        "stage": "r3_search",
    }
    runtime._atomic(checkpoint / "progress.json.gz", search_progress)

    output = tmp_path / "output"
    stub = engine.build_symbol_level_stub("EURUSD", "1M")
    progress_path = output / stub / f"{stub}_progress.json"
    progress_path.parent.mkdir(parents=True)
    progress_path.write_text(json.dumps({
        "worker_pid": 1234,
        "stage": "sidepath_search_runtime",
        "search_runtime": search_progress,
    }), encoding="utf-8")
    job = {
        "symbol": "EURUSD",
        "base_level": "1M",
        "output_dir": str(output),
        "sidepath_checkpoint_root": str(checkpoint_root),
    }

    result = engine._timeout_result(job, 60, 60, expected_pid=1234)
    assert result["timed_out"] is True
    assert result["failure_class"] == "timeout_or_budget"
    assert result["resumable"] is True
    assert result["checkpoint_identity"] == identity
    assert result["resume_cursor"] == cursor

    rejected = engine._timeout_result(job, 60, 60, expected_pid=9999)
    assert rejected["resumable"] is False
    assert "checkpoint_path" not in rejected


def test_checkpoint_scan_filters_metadata_before_reading_snapshot(
    monkeypatch, tmp_path: Path
) -> None:
    from chan_recursive_engine.pipeline import search_runtime as runtime

    checkpoint_root = tmp_path / "checkpoints"
    common_scope = {
        "symbol": "EURUSD",
        "base_level": "1M",
        "stub": "EURUSD_KL_TYPE_K_1M",
        "incremental_scope": "pending_only",
        "baseline_manifest_revision": "manifest-current",
        "rule_change_checkpoint_revision": "rule-change-current",
        "formal_previous_state_revision": "state-current",
    }

    def write_checkpoint(*, algorithm: str, symbol: str) -> tuple[Path, dict]:
        snapshot = {
            "l0_segments": [{"idx": 1}],
            "closed_klines": [],
            "market_clock": {},
        }
        binding = {
            "schema": "v53_runtime_checkpoint_v1",
            "algorithm_revision": algorithm,
            "input_revision": runtime._digest(snapshot),
            "mode": "rebaseline",
            "scope": {**common_scope, "symbol": symbol},
            "policy": "checkpoint-filter-test",
        }
        identity = runtime._digest(binding)
        directory = runtime.checkpoint_directory(checkpoint_root, identity)
        runtime._atomic(directory / "binding.json.gz", runtime._encode(binding))
        runtime._atomic(
            directory / "input_snapshot.json.gz", runtime._encode(snapshot)
        )
        runtime._atomic(
            directory / "progress.json.gz",
            {
                "checkpoint_identity": identity,
                "search_status": "incomplete",
            },
        )
        return directory, snapshot

    stale_directory, _ = write_checkpoint(
        algorithm="algorithm-stale", symbol="EURUSD"
    )
    relevant_directory, relevant_snapshot = write_checkpoint(
        algorithm="algorithm-current", symbol="EURUSD"
    )
    reads: list[Path] = []
    original_read = higher_level._read_gzip_json_object

    def tracked_read(path: Path):
        if Path(path).name == "input_snapshot.json.gz":
            reads.append(Path(path).parent)
        return original_read(path)

    monkeypatch.setattr(higher_level, "_read_gzip_json_object", tracked_read)
    monkeypatch.setattr(
        higher_level,
        "_runtime_snapshot_clock_is_append_safe",
        lambda *_args, **_kwargs: (True, ""),
    )
    candidate = higher_level._find_pending_runtime_checkpoint(
        checkpoint_root,
        current_algorithm_revision="algorithm-current",
        current_snapshot=relevant_snapshot,
        symbol="EURUSD",
        base_level="1M",
        stub="EURUSD_KL_TYPE_K_1M",
        formal_state_revision="state-current",
        baseline_manifest_revision="manifest-current",
        allowed_modes=("rebaseline",),
        rule_change_checkpoint_revision="rule-change-current",
    )

    assert candidate is not None
    assert candidate["directory"].name == relevant_directory.name
    assert stale_directory.name not in {path.name for path in reads}
    assert [path.name for path in reads] == [relevant_directory.name]


def test_checkpoint_directory_binding_rejects_root_escape(monkeypatch) -> None:
    root = Path("C:/checkpoint-root")
    directory = root / "identity-key"

    def escaped_resolution(path: Path) -> str:
        if Path(path) == root:
            return r"c:\checkpoint-root"
        return r"c:\outside-root\identity-key"

    monkeypatch.setattr(
        higher_level,
        "_comparable_checkpoint_path",
        escaped_resolution,
    )
    assert higher_level._checkpoint_directory_is_bound(directory, directory) is False


def test_comparable_checkpoint_path_normalizes_unc_forms(monkeypatch) -> None:
    ordinary = Path("ordinary-unc")
    extended = Path("extended-unc")

    def resolve_unc(path: Path) -> str:
        if path == ordinary:
            return r"\\Server\Share\checkpoint"
        if path == extended:
            return r"\\?\UNC\Server\Share\checkpoint"
        raise AssertionError(f"unexpected path: {path}")

    monkeypatch.setattr(Path, "resolve", resolve_unc)
    ordinary_result = higher_level._comparable_checkpoint_path(ordinary)
    extended_result = higher_level._comparable_checkpoint_path(extended)

    assert ordinary_result == extended_result
    assert ordinary_result.startswith("\\\\")
    assert Path(ordinary_result).is_absolute()


def test_checkpoint_matching_snapshot_tamper_is_rejected(tmp_path: Path) -> None:
    from chan_recursive_engine.pipeline import search_runtime as runtime

    root = tmp_path / "checkpoints"
    snapshot = {
        "l0_segments": [{"idx": 1}],
        "closed_klines": [],
        "market_clock": {},
    }
    scope = {
        "symbol": "EURUSD",
        "base_level": "1M",
        "stub": "EURUSD_KL_TYPE_K_1M",
        "incremental_scope": "pending_only",
        "baseline_manifest_revision": "manifest-current",
        "rule_change_checkpoint_revision": "rule-change-current",
        "formal_previous_state_revision": "state-current",
    }
    binding = {
        "schema": "v53_runtime_checkpoint_v1",
        "algorithm_revision": "algorithm-current",
        "input_revision": runtime._digest(snapshot),
        "mode": "rebaseline",
        "scope": scope,
        "policy": "checkpoint-tamper-test",
    }
    identity = runtime._digest(binding)
    directory = runtime.checkpoint_directory(root, identity)
    runtime._atomic(directory / "binding.json.gz", runtime._encode(binding))
    runtime._atomic(
        directory / "input_snapshot.json.gz",
        runtime._encode({**snapshot, "l0_segments": [{"idx": 2}]}),
    )
    runtime._atomic(
        directory / "progress.json.gz",
        {"checkpoint_identity": identity, "search_status": "incomplete"},
    )

    candidate = higher_level._load_runtime_checkpoint_candidate(
        directory,
        current_algorithm_revision="algorithm-current",
        current_snapshot=snapshot,
        symbol="EURUSD",
        base_level="1M",
        stub="EURUSD_KL_TYPE_K_1M",
        formal_state_revision="state-current",
        baseline_manifest_revision="manifest-current",
        allowed_modes=("rebaseline",),
        rule_change_checkpoint_revision="rule-change-current",
    )

    assert candidate is not None
    assert candidate["rejected"] is True
    assert candidate["reason"] == "runtime_snapshot_checkpoint_binding_invalid"


def test_run_cycle_records_and_passes_effective_sidepath_timeout(monkeypatch, tmp_path: Path) -> None:
    captured = {}

    class Broker:
        request_timeout_seconds = 120
        generation = 0
        restart_count = 0
        def __init__(self, **kwargs): captured["broker"] = kwargs
        def stop(self): pass
        def cleanup_stage_files(self, **kwargs): return {}

    def run_jobs(jobs, *args, **kwargs):
        captured["job"] = dict(jobs[0])
        return [{"status": "ok", "symbol": "EURUSD", "base_level": "1M", "bars": 0}]

    monkeypatch.setattr(mt5_broker, "Mt5BrokerSupervisor", Broker)
    monkeypatch.setattr(engine, "_run_jobs_supervised", run_jobs)
    terminal = tmp_path / "terminal64.exe"; terminal.write_bytes(b"MZ")
    result = engine.run_cycle(
        symbols=["EURUSD"], base_levels=["1M"], output_dir=tmp_path / "output",
        mt5_dir=tmp_path / "mt5", rust_bin="unused", window_days=40, overlap_days=5,
        fetch_chunk_days=14, max_depth=2, start_date="2025-01-01", end_date="",
        max_workers=1, broker_enabled=True, job_timeout_seconds=1800,
        sidepath_l0_to_l4_timeout_seconds=900,
        sidepath_cold_full_budget_seconds=800,
        sidepath_rebaseline_budget_seconds=700,
        sidepath_incremental_budget_seconds=600,
        sidepath_postprocess_reserve_seconds=120,
        broker_mt5_terminal_executable=terminal,
    )
    assert captured["job"]["sidepath_l0_to_l4_timeout_seconds"] == 900
    assert captured["job"]["sidepath_cold_full_budget_seconds"] == 800
    assert captured["job"]["sidepath_rebaseline_budget_seconds"] == 700
    assert captured["job"]["sidepath_incremental_budget_seconds"] == 600
    assert captured["job"]["sidepath_postprocess_reserve_seconds"] == 120
    assert captured["job"]["job_analysis_timeout_seconds"] == 1800
    assert captured["job"]["sidepath_checkpoint_root"] == str(
        tmp_path / "output" / "_sidepath_search_checkpoints"
    )
    assert captured["broker"]["mt5_terminal_executable"] == terminal
    assert result["sidepath_l0_to_l4_timeout_seconds"] == 900
    assert result["sidepath_mode_budgets_seconds"] == {
        "cold_full": 800.0,
        "rebaseline": 700.0,
        "incremental": 600.0,
        "postprocess_reserve": 120.0,
    }


def test_run_cycle_disables_analysis_and_sidepath_timeouts(monkeypatch, tmp_path: Path) -> None:
    captured = {}

    class Broker:
        request_timeout_seconds = 120
        generation = 0
        restart_count = 0
        def __init__(self, **kwargs): pass
        def stop(self): pass
        def cleanup_stage_files(self, **kwargs): return {}

    def run_jobs(jobs, *args, **kwargs):
        captured["job"] = dict(jobs[0])
        captured["timeout"] = args[2]
        return [{"status": "ok", "symbol": "EURUSD", "base_level": "1M", "bars": 0}]

    monkeypatch.setattr(mt5_broker, "Mt5BrokerSupervisor", Broker)
    monkeypatch.setattr(engine, "_run_jobs_supervised", run_jobs)
    terminal = tmp_path / "terminal64.exe"; terminal.write_bytes(b"MZ")
    result = engine.run_cycle(
        symbols=["EURUSD"], base_levels=["1M"], output_dir=tmp_path / "output",
        mt5_dir=tmp_path / "mt5", rust_bin="unused", window_days=40, overlap_days=5,
        fetch_chunk_days=14, max_depth=2, start_date="2025-01-01", end_date="",
        max_workers=1, broker_enabled=True, job_timeout_seconds=1800,
        final_job_wall_timeout_seconds=1800,
        sidepath_l0_to_l4_timeout_seconds=1800,
        sidepath_cold_full_budget_seconds=1800,
        sidepath_rebaseline_budget_seconds=1800,
        sidepath_incremental_budget_seconds=1800,
        sidepath_postprocess_reserve_seconds=120,
        broker_mt5_terminal_executable=terminal,
        analysis_timeouts_enabled=False,
    )
    assert captured["timeout"] == 0.0
    assert captured["job"]["analysis_timeouts_enabled"] is False
    assert captured["job"]["job_analysis_timeout_seconds"] == 0.0
    assert captured["job"]["final_job_wall_timeout_seconds"] == 0.0
    assert captured["job"]["sidepath_l0_to_l4_timeout_seconds"] == 0.0
    assert captured["job"]["sidepath_cold_full_budget_seconds"] == 0.0
    assert captured["job"]["sidepath_rebaseline_budget_seconds"] == 0.0
    assert captured["job"]["sidepath_incremental_budget_seconds"] == 0.0
    assert captured["job"]["sidepath_postprocess_reserve_seconds"] == 0.0
    assert result["analysis_timeouts_enabled"] is False
    assert result["analysis_timeout_seconds"] == 0.0
    assert result["final_job_wall_timeout_seconds"] == 0.0
    assert result["sidepath_l0_to_l4_timeout_seconds"] == 0.0
    assert result["sidepath_mode_budgets_seconds"] == {
        "cold_full": 0.0,
        "rebaseline": 0.0,
        "incremental": 0.0,
        "postprocess_reserve": 0.0,
    }


def test_broker_binds_explicit_terminal_and_keeps_files_identity_check(monkeypatch, tmp_path: Path) -> None:
    files = tmp_path / "data" / "MQL5" / "Files"; files.mkdir(parents=True)
    terminal = tmp_path / "terminal64.exe"; terminal.write_bytes(b"MZ")

    class FakeMt5:
        def __init__(self): self.initialize_args = (); self.initialize_kwargs = {}; self.shutdown_called = False
        def initialize(self, *args, **kwargs): self.initialize_args = args; self.initialize_kwargs = kwargs; return True
        def terminal_info(self): return SimpleNamespace(data_path=str(files.parents[1]))
        def shutdown(self): self.shutdown_called = True
    class Pipe:
        def __init__(self): self.sent=[]; self.requests=[{"op":"shutdown"}]
        def send(self, value): self.sent.append(value); return True
        def recv(self): return self.requests.pop(0)
        def close(self): pass
    fake=FakeMt5(); pipe=Pipe()
    monkeypatch.setattr(mt5_broker, "_load_mt5", lambda: fake)
    mt5_broker._broker_process_entry(pipe, str(tmp_path / "stage"), str(files), str(terminal), 0)
    assert fake.initialize_args[0] == str(terminal)
    assert fake.initialize_kwargs == {"timeout": 60000}
    assert [row["phase"] for row in pipe.sent if row["kind"] == "bootstrap_phase"] == [
        "import_mt5", "initialize", "terminal_identity",
    ]
    assert pipe.sent[-1] == {"kind": "ready", "generation": 0}
    assert fake.shutdown_called is True
    assert resolve_mt5_terminal_executable(terminal) == terminal.resolve()


def test_launcher_default_does_not_force_stop_active_instance() -> None:
    helper = (RUST / "scripts" / "start_mt5_runtime.ps1").read_text(encoding="utf-8-sig")
    assert "if ($targets.Count -gt 0)" in helper
    assert "Stop-Process" not in helper
    assert "this launch will not interrupt it" in helper
