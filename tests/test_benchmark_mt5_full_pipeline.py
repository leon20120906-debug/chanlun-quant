from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import benchmark_mt5_full_pipeline as benchmark
from mt5_sync_support import closed_bars, stitching
from mt5_sync_support.naming import build_symbol_level_stub


@pytest.fixture
def offline_setup(tmp_path, monkeypatch):
    rows = [
        {"time": f"2026-01-02 10:0{i}:00", "open": 10 + i,
         "high": 12 + i, "low": 9 + i, "close": 11 + i, "volume": i + 1}
        for i in range(5)
    ]
    source = tmp_path / "TEST_KL_TYPE_K_1M_combined_klines.json"
    source.write_text(json.dumps({"symbol": "TEST", "base_level": "1M", "kline_count": len(rows), "rows": rows}))
    executable = tmp_path / "seg_runner"
    executable.write_bytes(b"test-only executable placeholder; never executed")
    recorded = SimpleNamespace(rows=rows, rust_calls=[], high_level_calls=[], anchor_calls=[])

    def run_rust(klines, csv_path, rust_bin, **kwargs):
        recorded.rust_calls.append((klines, csv_path, rust_bin, kwargs))
        return {
            "bar_count": len(klines),
            "segments": [
                {"idx": 0, "t1": klines[0]["time"], "t2": klines[1]["time"],
                 "p1": 10.0, "p2": 12.0, "high": 12.0, "low": 10.0,
                 "begin_idx": 0, "end_idx": 1, "dir": "UP", "is_sure": True},
                {"idx": 1, "t1": klines[1]["time"], "t2": klines[-1]["time"],
                 "p1": 12.0, "p2": 11.0, "high": 12.0, "low": 11.0,
                 "begin_idx": 1, "end_idx": len(klines) - 1, "dir": "DOWN", "is_sure": False},
            ],
            "terminal_source": {"test_evidence": "stub, not real Rust"},
        }

    def recover_history(*args, **kwargs):
        recorded.anchor_calls.append(kwargs)
        return {}

    anchor_module = SimpleNamespace(recover_first_class_history=recover_history)

    def run_high_level(sources, **kwargs):
        recorded.high_level_calls.append((sources, kwargs))
        assert kwargs["force_full"] is True
        assert kwargs["update_mode"] == "full"
        assert kwargs["previous_state"] is None
        assert kwargs["mode"] == "sidepath"
        assert "_search_runtime_options" not in kwargs
        assert kwargs["symbol_dir"].name == "local"
        assert kwargs["mt5_dir"].name == "mt5_preview"
        kwargs["_progress_callback"]("sidepath_authoritative_outcome")
        anchor_module.recover_first_class_history(klines=kwargs["klines"])
        kwargs["_progress_callback"]("sidepath_signal_payloads")
        return {
            "status": "published", "requires_full_audit": True,
            "quality_gate": {"structural_validation_passed": True, "strict_zero_audit_failure": True,
                             "sidepath_production_ready": True},
            "signal_status": "ok", "signal_failures": {}, "update_mode": "full",
            "sidepath_stage_timing": {"authoritative_outcome": 0.001, "bsp_event_build": 0.0001},
            "counts": {"L0": len(sources)}, "published_paths": {},
        }

    services = SimpleNamespace(
        api=SimpleNamespace(
            sidepath_algorithm_revision=lambda: "test-only-algorithm",
            validate_mt5_output_contract=lambda folder, stubs: ([], {"profile": "sidepath", "complete_count": 1}),
        ),
        rule_revision=lambda: "test-only-rule",
        closed_bars=closed_bars, stitching=stitching, build_stub=build_symbol_level_stub,
        cache=SimpleNamespace(generation_path=lambda folder, stub: tmp_path / "missing-generation.json"),
        runtime=SimpleNamespace(run_rust_l0=run_rust),
        run_high_level=run_high_level, anchor_replay=anchor_module,
    )
    monkeypatch.setattr(benchmark, "_load_services", lambda root: services)
    for key in benchmark.ENVIRONMENT_KEYS:
        monkeypatch.setenv(key, "test-preserved" if key == "CHAN_ANALYSIS_GC_THRESHOLD0" else "")
    args = benchmark.parser().parse_args([
        str(source), "--rust-bin", str(executable), "--output", str(tmp_path / "result"),
    ])
    recorded.source, recorded.executable = source, executable
    recorded.services, recorded.args, recorded.original_recovery = services, args, recover_history
    return recorded


def test_full_offline_flow_preserves_all_closed_bars_and_full_parameters(offline_setup):
    setup = offline_setup
    original_bytes = setup.source.read_bytes()
    summary, code = benchmark.run(setup.args)
    assert code == 0
    assert summary["acceptance_passed"] is True
    assert summary["input_bar_count"] == 5
    assert summary["analysis_bar_count"] == 4
    assert summary["excluded_unproven_tail_rows"] == 1
    assert summary["closed_bar_policy"] == "production_later_row_proof"
    assert setup.rust_calls[0][0] == setup.rows[:-1]
    assert setup.rust_calls[0][3] == {"base_level": "1M", "timeout_seconds": 300}
    assert setup.high_level_calls[0][1]["klines"] == setup.rows[:-1]
    assert setup.anchor_calls[0]["rust_bin"] == str(setup.executable)
    assert setup.services.anchor_replay.recover_first_class_history is setup.original_recovery
    assert setup.source.read_bytes() == original_bytes
    assert summary["runtime_environment"]["CHAN_ANALYSIS_GC_THRESHOLD0"] == "test-preserved"
    assert summary["network_fetch_executed"] is False
    assert summary["real_mt5_publication_executed"] is False
    saved = json.loads((setup.args.output / "recursive_l0_input.json").read_text())
    assert [row["idx"] for row in saved["segments"]] == [1, 2]
    assert [row["is_sure"] for row in saved["segments"]] == [True, False]
    assert saved["segments"][-1]["end_idx"] == 3
    assert (setup.args.output / "contract_validation.json").is_file()
    assert (setup.args.output / "summary.json").is_file()
    assert summary["sidepath_stage_seconds"]["authoritative_outcome"] == 0.001


def test_explicit_analysis_csv_keeps_its_already_closed_last_bar(offline_setup):
    setup = offline_setup
    path = setup.source.with_suffix(".csv")
    path.write_text("time,open,high,low,close,volume\n" + "\n".join(
        ",".join(str(row[key]) for key in ("time", "open", "high", "low", "close", "volume"))
        for row in setup.rows
    ))
    setup.args.input, setup.args.symbol, setup.args.all_bars_closed = path, "TEST", True
    summary, code = benchmark.run(setup.args)
    assert code == 0
    assert summary["analysis_bar_count"] == 5
    assert summary["excluded_unproven_tail_rows"] == 0
    assert setup.rust_calls[0][0] == setup.rows


def test_timing_target_reports_slow_completion_without_stopping_analysis(offline_setup):
    setup = offline_setup
    setup.args.target_seconds = 0.000000001
    summary, code = benchmark.run(setup.args)
    assert code == 3
    assert summary["pipeline_validation_passed"] is True
    assert summary["timing_target_met"] is False
    assert summary["acceptance_passed"] is False
    assert len(setup.high_level_calls) == 1
    assert (setup.args.output / "contract_validation.json").is_file()


def test_incomplete_rust_input_is_rejected_before_recursive_analysis(offline_setup):
    setup = offline_setup
    original = setup.services.runtime.run_rust_l0

    def truncated(*args, **kwargs):
        result = original(*args, **kwargs)
        result["bar_count"] -= 1
        return result

    setup.services.runtime.run_rust_l0 = truncated
    summary, code = benchmark.run(setup.args)
    assert code == 2
    assert summary["pipeline_validation_passed"] is False
    assert summary["acceptance_passed"] is False
    assert "bar_count" in summary["error"]
    assert not setup.high_level_calls
    assert (setup.args.output / "summary.json").is_file()


def test_signal_or_export_failures_never_pass_acceptance(offline_setup):
    setup = offline_setup
    setup.services.api.validate_mt5_output_contract = lambda *args: (["generation mismatch"], {})
    summary, code = benchmark.run(setup.args)
    assert code == 2
    assert summary["status"] == "validation_failed"
    assert summary["pipeline_validation_passed"] is False
    assert summary["export_contract"]["errors"] == ["generation mismatch"]


def test_failure_restores_anchor_adapter_and_persists_diagnostic(offline_setup):
    setup = offline_setup

    def failed(*args, **kwargs):
        setup.services.anchor_replay.recover_first_class_history()
        raise RuntimeError("test recursive failure")

    setup.services.run_high_level = failed
    summary, code = benchmark.run(setup.args)
    assert code == 2
    assert summary["acceptance_passed"] is False
    assert setup.services.anchor_replay.recover_first_class_history is setup.original_recovery
    assert setup.anchor_calls[0]["rust_bin"] == str(setup.executable)
    assert "test recursive failure" in json.loads((setup.args.output / "summary.json").read_text())["error"]


def test_existing_nonempty_directory_is_not_reused_or_modified(offline_setup):
    setup = offline_setup
    setup.args.output.mkdir()
    sentinel = setup.args.output / "preserve.txt"
    sentinel.write_text("keep")
    with pytest.raises(FileExistsError, match="new or empty"):
        benchmark.run(setup.args)
    assert sentinel.read_text() == "keep"
    assert list(setup.args.output.iterdir()) == [sentinel]
    assert not setup.rust_calls


def test_generation_cache_loads_full_logical_rows_including_deltas(offline_setup, tmp_path):
    setup = offline_setup
    generation = tmp_path / "generation.json"
    generation.write_text("{}")
    complete_rows = setup.rows + [
        {"time": "2026-01-02 10:05:00", "open": 15.0, "high": 17.0,
         "low": 14.0, "close": 16.0, "volume": 6.0},
    ]
    setup.services.cache.generation_path = lambda *args: generation

    def load(combined, **kwargs):
        assert combined == setup.source
        assert kwargs["strict"] is True
        return SimpleNamespace(rows=complete_rows, generation_revision="verified-test-generation")

    setup.services.cache.load_logical_snapshot = load
    summary, code = benchmark.run(setup.args)
    assert code == 0
    assert summary["input_bar_count"] == 6
    assert summary["analysis_bar_count"] == 5
    assert summary["input_cache_generation_revision"] == "verified-test-generation"
    assert setup.rust_calls[0][0] == complete_rows[:-1]


def test_disordered_timestamps_are_not_silently_sorted_or_dropped(offline_setup):
    setup = offline_setup
    raw = json.loads(setup.source.read_text())
    raw["rows"][1], raw["rows"][2] = raw["rows"][2], raw["rows"][1]
    setup.source.write_text(json.dumps(raw))
    summary, code = benchmark.run(setup.args)
    assert code == 2
    assert "strictly increasing" in summary["error"]
    assert not setup.rust_calls
