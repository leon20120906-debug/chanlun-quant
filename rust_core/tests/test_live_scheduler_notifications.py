from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path


RUST = Path(__file__).resolve().parents[1]
SCRIPTS = RUST / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
SPEC = importlib.util.spec_from_file_location(
    "live_scheduler_notification_test", SCRIPTS / "run_mt5_periodic_sync.py"
)
periodic = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(periodic)


def _args(*, run_once: bool = True) -> argparse.Namespace:
    return argparse.Namespace(
        run_once=run_once,
        symbols=["XAUUSD", "EURUSD"],
        base_levels=None,
        skip_contract_validation=False,
    )


def _scheduler_environment(tmp_path: Path, *, cycle: int, parent_mode: str = ""):
    token = "a" * 32
    log_dir = periodic.ROOT.parent / "artifacts" / "mt5_sync" / "logs"
    environment = {
        "MT5_SYNC_READY_FILE": str(log_dir / f".ready_{token}.json"),
        "MT5_SYNC_CYCLE_RESULT_FILE": str(log_dir / f".cycle_{token}.json"),
        "MT5_SYNC_LAUNCH_TOKEN": token,
        "MT5_SYNC_SCHEDULER_CYCLE": str(cycle),
        "CHAN_EXPECTED_ALGORITHM_REVISION": "sha256:" + "b" * 64,
        "CHAN_EXPECTED_RULE_VERSION": "ver9_test_rule",
    }
    if parent_mode:
        environment["MT5_SYNC_PARENT_RUN_MODE"] = parent_mode
    delivery_source = log_dir / f".rule_src_{token}"
    return environment, delivery_source


def _context(tmp_path: Path, *, cycle: int, parent_mode: str = "", run_once=True):
    environment, delivery_source = _scheduler_environment(
        tmp_path, cycle=cycle, parent_mode=parent_mode
    )
    return periodic._local_marker_delivery_context(
        _args(run_once=run_once),
        config_path=periodic.ROOT / "config" / "mt5_sync.18.json",
        configured_symbols=["XAUUSD", "EURUSD"],
        selected_symbols=["XAUUSD", "EURUSD"],
        selected_base_levels=["1M"],
        delivery_source=delivery_source,
        environ=environment,
    )


def test_verified_periodic_parent_may_deliver_local_markers(tmp_path: Path) -> None:
    current = _context(tmp_path, cycle=1, parent_mode="periodic")
    assert current == {
        "allowed": True,
        "source": "verified_scheduler_periodic",
    }


def test_manual_or_incomplete_run_once_remains_silent(tmp_path: Path) -> None:
    assert _context(tmp_path, cycle=1, parent_mode="once") == {
        "allowed": False,
        "source": "manual_run_once",
    }
    assert _context(tmp_path, cycle=1) == {
        "allowed": False,
        "source": "unverified_run_once",
    }

    environment, delivery_source = _scheduler_environment(
        tmp_path, cycle=9, parent_mode="periodic"
    )
    environment["MT5_SYNC_CYCLE_RESULT_FILE"] = str(tmp_path / ".cycle_wrong.json")
    denied = periodic._local_marker_delivery_context(
        _args(),
        config_path=periodic.ROOT / "config" / "mt5_sync.18.json",
        configured_symbols=["XAUUSD", "EURUSD"],
        selected_symbols=["XAUUSD", "EURUSD"],
        selected_base_levels=["1M"],
        delivery_source=delivery_source,
        environ=environment,
    )
    assert denied == {"allowed": False, "source": "unverified_run_once"}


def test_direct_periodic_process_keeps_existing_delivery_behavior(tmp_path: Path) -> None:
    assert _context(tmp_path, cycle=1, run_once=False) == {
        "allowed": True,
        "source": "direct_periodic",
    }


def test_launcher_binds_parent_mode_into_ready_and_cycle_proofs() -> None:
    helper = (RUST / "scripts" / "start_mt5_runtime.ps1").read_text(
        encoding="utf-8-sig"
    )
    assert "$info.EnvironmentVariables['MT5_SYNC_PARENT_RUN_MODE']" in helper
    assert "$proof.parent_run_mode -ne $RunMode" in helper
    assert "$result.scheduler_parent_run_mode -ne $parentRunMode" in helper
