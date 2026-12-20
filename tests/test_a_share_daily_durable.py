from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from a_share import run_daily_durable as durable  # noqa: E402
from a_share_scanner.production_runtime import run_process_with_timeout  # noqa: E402


pytestmark = pytest.mark.skipif(os.name != "nt", reason="durable handoff is Windows-specific")


def test_default_and_explicit_trade_date_have_same_frozen_worker_argv() -> None:
    snapshot = "2026-11-06"
    implicit = ["--no-refresh"]
    explicit = ["--trade-date", snapshot, "--no-refresh"]
    implicit_args = durable.daily._parser().parse_args(implicit)
    explicit_args = durable.daily._parser().parse_args(explicit)
    implicit_frozen = durable._normalized_argv(implicit, implicit_args, snapshot)
    explicit_frozen = durable._normalized_argv(explicit, explicit_args, snapshot)
    assert implicit_frozen == explicit_frozen
    assert implicit_frozen[:3] == ["--no-refresh", "--trade-date", snapshot]
    assert durable._argv_digest(implicit_frozen) == durable._argv_digest(explicit_frozen)


def test_relative_path_arguments_are_frozen_before_wmi_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    raw = ["--runtime-root", "runtime", "--state-root=state"]
    parsed = durable.daily._parser().parse_args(raw)
    frozen = durable._normalized_argv(raw, parsed, "2026-11-06")
    runtime_index = frozen.index("--runtime-root")
    state_index = frozen.index("--state-root")
    assert frozen[runtime_index + 1] == str((tmp_path / "runtime").resolve())
    assert frozen[state_index + 1] == str((tmp_path / "state").resolve())


def _active_launch(tmp_path: Path, argv: list[str]) -> tuple[dict, dict[str, Path]]:
    launch_id = "active-launch"
    runtime = tmp_path / "runtime"
    state = tmp_path / "state"
    paths = durable._paths(runtime / "launches" / "2026-11-06" / launch_id)
    paths["dir"].mkdir(parents=True)
    identity = {
        "pid": 123,
        "identity_verified": True,
        "alive": True,
        "process_start_marker": "marker",
    }
    parsed = durable.daily._parser().parse_args(argv)
    normalized = durable._normalized_argv(argv, parsed, "2026-11-06")
    creation = {
        "schema_version": durable.SCHEMA,
        "launch_id": launch_id,
        "trade_date": "2026-11-06",
        "argv_digest": durable._argv_digest(normalized),
        "status": "CREATED",
        "worker_pid": 123,
        "worker_identity": identity,
    }
    durable.atomic_write_json(paths["creation"], creation)
    pointer = state / "daily_once" / "durable_latest_launch.json"
    durable.atomic_write_json(pointer, {**creation, "launch_dir": str(paths["dir"])})
    return creation, paths


def test_same_active_launch_is_resumed_without_second_wmi_create(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    argv = [
        "--trade-date", "2026-11-06",
        "--runtime-root", str(tmp_path / "runtime"),
        "--state-root", str(tmp_path / "state"),
    ]
    _active_launch(tmp_path, argv)
    monkeypatch.setattr(durable, "process_identity_state", lambda *_args, **_kwargs: durable.PROCESS_IDENTITY_ALIVE)
    monkeypatch.setattr(durable, "_wait", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(
        durable,
        "_launch_via_wmi",
        lambda *_args, **_kwargs: pytest.fail("active launch must not create a second worker"),
    )
    assert durable.launch_and_wait(argv) == 0


def test_unknown_active_identity_fails_closed_without_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    argv = [
        "--trade-date", "2026-11-06",
        "--runtime-root", str(tmp_path / "runtime"),
        "--state-root", str(tmp_path / "state"),
    ]
    _active_launch(tmp_path, argv)
    monkeypatch.setattr(durable, "process_identity_state", lambda *_args, **_kwargs: durable.PROCESS_IDENTITY_UNKNOWN)
    monkeypatch.setattr(
        durable,
        "_launch_via_wmi",
        lambda *_args, **_kwargs: pytest.fail("unknown identity must not retry process creation"),
    )
    assert durable.launch_and_wait(argv) == 7


def test_wmi_worker_survives_callers_kill_on_close_job(tmp_path: Path) -> None:
    marker = tmp_path / "survived.json"
    ready = tmp_path / "ready.json"
    release = tmp_path / "release"
    target = tmp_path / "target.py"
    caller = tmp_path / "caller.py"
    target.write_text(
        "import json,time\nfrom pathlib import Path\n"
        f"Path({str(ready)!r}).write_text(json.dumps({{'ready': True}}), encoding='utf-8')\n"
        f"release=Path({str(release)!r})\n"
        "deadline=time.monotonic()+15\n"
        "while time.monotonic()<deadline and not release.is_file(): time.sleep(0.1)\n"
        "if not release.is_file(): raise SystemExit(2)\n"
        f"Path({str(marker)!r}).write_text(json.dumps({{'survived': True}}), encoding='utf-8')\n",
        encoding="utf-8",
    )
    caller.write_text(
        "import sys\nfrom pathlib import Path\n"
        f"sys.path.insert(0, {str(ROOT / 'scripts')!r})\n"
        "from a_share import run_daily_durable as durable\n"
        f"durable._launch_via_wmi([sys.executable, {str(target)!r}], cwd=Path({str(tmp_path)!r}))\n",
        encoding="utf-8",
    )
    with (tmp_path / "caller.stdout.log").open("w", encoding="utf-8") as stdout, \
            (tmp_path / "caller.stderr.log").open("w", encoding="utf-8") as stderr:
        code, timed_out = run_process_with_timeout(
            [sys.executable, str(caller)],
            timeout_seconds=15,
            cwd=ROOT,
            stdout=stdout,
            stderr=stderr,
            poll_seconds=0.1,
        )
    assert (code, timed_out) == (0, False)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not ready.is_file():
        time.sleep(0.1)
    assert json.loads(ready.read_text(encoding="utf-8")) == {"ready": True}
    assert not marker.exists()
    release.write_text("continue", encoding="utf-8")
    while time.monotonic() < deadline and not marker.is_file():
        time.sleep(0.1)
    assert json.loads(marker.read_text(encoding="utf-8")) == {"survived": True}
