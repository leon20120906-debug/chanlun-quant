"""Local synthetic runs only. Never launch a worker or contact a quote server."""
import hashlib
import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from a_share import current_diagnostics as diag
from chan_recursive_engine.io import data_sources

NOW = datetime(2026, 12, 21, 15, 1)
SH = ZoneInfo("Asia/Shanghai")


def _run(tmp_path, monkeypatch, age=7):
    monkeypatch.setattr(diag, "process_identity_state", lambda *a, **kw: "verified_dead")
    day = str((NOW - timedelta(days=age)).date())
    run = tmp_path / "var/output/a_share_current_l0/intraday" / day
    run.mkdir(parents=True)
    common = dict(run_id=day + "-" + "b"*32, trade_date=day, bundle_id="a"*64, stock_revision="v")
    worker = dict(pid=1234, process_start_marker="12345", identity_verified=True, alive=True)
    request = json.dumps(dict(common, purpose="intraday")).encode()
    (run / "request.json").write_bytes(request)
    (run / "creation.json").write_text(json.dumps(dict(
        identity=worker, run_id=common["run_id"], request_sha256=hashlib.sha256(request).hexdigest())))
    (run / "run_receipt.json").write_text(json.dumps(dict(
        common, worker=worker, last_closed=day+" 15:00:00", status="COMPLETE")))
    folder = run / "diagnostics" / "tdx_rejected" / day / "sh_600001"
    folder.mkdir(parents=True)
    path = folder / ("130501_123456_" + "c"*32 + ".json")
    path.write_text(json.dumps(dict(
        schema_version="tdx_rejected_5m_end_response_v1", symbol="sh.600001",
        observed_at=day+"T13:05:01.123456", response_format="pytdx_decoded_pages",
        raw_sha256=data_sources._tdx_evidence_sha([{"datetime":day+" 13:00"}]),
        raw_pages=[{"rows": [{"datetime":day+" 13:00"}]}],
        normalized_rows=[{"time":day+" 13:00:00"}],
        failure_context=dict(code="invalid_5m_session", invalid_time=day+"T13:00:00"))))
    stamp = (NOW.replace(tzinfo=SH) - timedelta(days=age, minutes=10)).timestamp()
    os.utime(path, (stamp, stamp))
    return run, path


@pytest.mark.skipif(os.name != "nt", reason="NTFS retention")
def test_retire_only_closed_intraday_and_keep_summary(tmp_path, monkeypatch):
    run, path = _run(tmp_path, monkeypatch)
    _, recent = _run(tmp_path, monkeypatch, 6)
    daily = run.parents[1] / "daily" / run.name
    daily.mkdir(parents=True)
    other = daily / "evidence.json"
    other.write_bytes(path.read_bytes())
    keep = [run/"run_receipt.json", run/"request.json", run/"creation.json", recent, other]
    before = [p.read_bytes() for p in keep]
    diag.expire_intraday(tmp_path, NOW)
    assert not path.exists()
    summary = run/"diagnostics/tdx_retention.json"
    record = json.loads(summary.read_text())
    assert record["removed"] == 1 and record["retention_days"] == 7
    diag.expire_intraday(tmp_path, NOW)
    assert json.loads(summary.read_text()) == record
    assert [p.read_bytes() for p in keep] == before


@pytest.mark.parametrize("reason", ["open", "unknown", "edited", "hardlink", "unexpected",
                                    "busy", "pending", "summary_failure", "recent_file"])
def test_protected_evidence(tmp_path, monkeypatch, reason):
    run, path = _run(tmp_path, monkeypatch)
    if reason == "open":
        receipt = run/"run_receipt.json"
        receipt.write_text(receipt.read_text().replace("COMPLETE", "RUNNING"))
    elif reason == "unknown":
        monkeypatch.setattr(diag, "process_identity_state", lambda *a, **kw: "unknown")
    elif reason == "edited":
        (run/"request.json").write_bytes((run/"request.json").read_bytes() + b" ")
    elif reason == "hardlink":
        os.link(path, tmp_path/"other.json")
    elif reason == "unexpected":
        st = path.stat()
        path.write_text("{}")
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    elif reason == "pending":
        (run/"recovery_journal.json").write_text("{}")
    elif reason == "summary_failure":
        def fail(*a, **kw):
            raise OSError("read only")
        monkeypatch.setattr(diag, "atomic_write_json", fail)
    elif reason == "recent_file":
        stamp = NOW.replace(tzinfo=SH).timestamp() - 7*86400 + 1
        os.utime(path, (stamp, stamp))
    before = path.read_bytes()
    if reason == "busy":
        with path.open("rb"):
            diag.expire_intraday(tmp_path, NOW)
    else:
        diag.expire_intraday(tmp_path, NOW)
    assert path.read_bytes() == before


def test_original_tdx_writer_still_works_without_compression(tmp_path, monkeypatch):
    monkeypatch.setenv("A_SHARE_DIAGNOSTICS_ROOT", "")
    def unavailable(*args):
        raise OSError("compression not supported")
    monkeypatch.setattr(diag, "_compress_directory", unavailable)
    diag.prepare_diagnostics(tmp_path)
    data = {"raw_pages":[{"rows":[1, 2]}], "normalized_rows":[3]}
    path = data_sources._persist_tdx_rejected_response(symbol="sh.600001", payload=data)
    assert path.is_relative_to(tmp_path/"diagnostics/tdx_rejected")
    assert json.loads(path.read_bytes()) == data


def test_manual_destination_stays_owned_by_caller(tmp_path, monkeypatch):
    custom = str(tmp_path / "custom")
    monkeypatch.setenv("A_SHARE_DIAGNOSTICS_ROOT", custom)
    diag.prepare_diagnostics(tmp_path, manual=True)
    assert os.environ["A_SHARE_DIAGNOSTICS_ROOT"] == custom
    assert not list(tmp_path.iterdir())
