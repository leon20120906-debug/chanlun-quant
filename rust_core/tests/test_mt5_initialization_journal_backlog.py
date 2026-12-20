"""Keep journal replay ordered, resumable, and bounded in log scans."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mt5_sync_support import initialization_recovery as journal


def _close(root):
    journal.recover_initialization_failures(
        root,
        "T",
        stage="sidepath_publication_committed",
        initialization_state="valid_formal_baseline",
        details={"status": "published"},
    )


def test_backlog_is_closed_in_recorded_order_with_constant_journal_scans(
    tmp_path, monkeypatch
):
    rows = [{"event": "failed", "failure_id": f"f{i}"} for i in range(80)]
    rows += [
        {"event": "failed", "failure_id": "f4"},
        {"event": "recovered", "recovery_of_failure_id": "f2"},
        {"event": "recovery_started", "recovery_of_failure_id": "f1"},
        {"event": "failed", "failure_id": "f2"},
    ]
    path = tmp_path / "logs" / "T_initialization_attempts.jsonl"
    path.parent.mkdir()
    path.write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )
    read = journal.read_initialization_journal
    scans = []

    def count_reads(*args):
        scans.append(1)
        return read(*args)

    monkeypatch.setattr(journal, "read_initialization_journal", count_reads)
    _close(tmp_path)
    assert len(scans) == 2
    events = read(tmp_path, "T")[len(rows) :]
    assert [row["recovery_of_failure_id"] for row in events] == [
        f"f{i}" for i in range(80) if i != 2
    ] + ["f2"]
    assert all(row["details"] == {"status": "published"} for row in events)
    assert journal.open_initialization_failure_id(tmp_path, "T") == ""


def test_recovery_resumes_partial_write_and_observes_later_failure(
    tmp_path, monkeypatch
):
    def fail():
        return journal.append_initialization_event(
            tmp_path, "T", event="failed", stage="test", initialization_state="unknown"
        )["failure_id"]

    existing = [fail(), fail()]
    real_write = journal._write_initialization_event

    def stop_second(*args, **kwargs):
        if kwargs["open_failure"] == existing[1]:
            raise OSError("simulated temporary write failure")
        return real_write(*args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(journal, "_write_initialization_event", stop_second)
        with pytest.raises(OSError):
            _close(tmp_path)
    assert journal.open_initialization_failure_id(tmp_path, "T") == existing[1]

    def append_during_close(*args, **kwargs):
        row = real_write(*args, **kwargs)
        if kwargs["open_failure"] == existing[1]:
            existing.append(fail())
        return row

    with monkeypatch.context() as patched:
        patched.setattr(journal, "_write_initialization_event", append_during_close)
        _close(tmp_path)
    recovered = [
        row["recovery_of_failure_id"]
        for row in journal.read_initialization_journal(tmp_path, "T")
        if row["event"] == "recovered"
    ]
    assert len(existing) == 3 and recovered == existing


@pytest.mark.parametrize("last_bytes", [b'{"stage":', b'{"note":"\xe4', b'{"event":"note"}'])
def test_recovery_keeps_committed_order_after_a_missing_newline(tmp_path, last_bytes):
    path = tmp_path / "logs" / "T_initialization_attempts.jsonl"
    path.parent.mkdir()
    initial = [
        {"event": "failed", "failure_id": value} for value in ("f1", "f2", "f3")
    ]
    initial.append({"event": "recovered", "recovery_of_failure_id": "f1"})
    prefix = b"".join((json.dumps(row) + "\n").encode("utf-8") for row in initial)
    path.write_bytes(prefix + last_bytes)
    _close(tmp_path)
    rows = journal.read_initialization_journal(tmp_path, "T")
    assert [row["recovery_of_failure_id"] for row in rows if row["event"] == "recovered"] == ["f1", "f2", "f3"]
    assert path.read_bytes().startswith(prefix + last_bytes + b"\n")
    assert journal.open_initialization_failure_id(tmp_path, "T") == ""
