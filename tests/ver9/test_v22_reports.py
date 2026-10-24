"""Focused regression checks for V22 reporting and stable input entrypoints."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools import run_v22_full_18 as runner
from tools import finalize_v22_full_18 as finalizer
from tools.v22_batch_support import formal_audit_failures, save_json, write_batch_reports
from tools.v22_report_rendering import render_index_html


def test_audit_reads_formal_evidence_and_rejects_missing():
    bundle = {"manifest": {"level_runs": [
        {"level": level, "audit": {"fail_count": 99}, "fallback_after": {"fail_count": i}}
        for i, level in enumerate(("L0", "L1", "L2", "L3"))]}}
    assert formal_audit_failures(bundle) == dict(L0=0, L1=1, L2=2, L3=3)
    del bundle["manifest"]["level_runs"][0]["fallback_after"]
    with pytest.raises(ValueError, match="Missing or invalid"):
        formal_audit_failures(bundle)


def test_index_uses_real_counts_and_missing_is_not_zero():
    page = render_index_html({"selected_root_segments": "全量", "results": [
        {"symbol": "EURUSD", "status": "ready", "input_count": 16502,
         "level_counts": dict(L0=16500,L1=2224,L2=298,L3=46,L4=7),
         "center_counts": dict(L0=1773,L1=255,L2=35,L3=5,L4=0)},
        {"symbol": "FAILED", "status": "failed", "error": "example <error>"}]})
    assert "16500 / 2224 / 298 / 46 / 7" in page
    assert "1773 / 255 / 35 / 5 / 0" in page
    assert "16502 段" in page
    assert "— / — / — / — / —" in page
    assert "example &lt;error&gt;" in page
    assert "V21" not in page and "500" not in page.replace("16500", "")


def test_real_run_one_then_saved_refresh(tmp_path, monkeypatch):
    points = [105, 115, 100, 120, 110, 130]
    rows = [{"idx": i+1, "p1": a, "p2": b, "high": max(a,b), "low": min(a,b),
             "direction": "up" if b>a else "down", "is_sure": True,
             "t1": f"2026-01-01 00:0{i}:00", "t2": f"2026-01-01 00:0{i+1}:00"}
            for i,(a,b) in enumerate(zip(points,points[1:]))]
    source = tmp_path/"inputs"/"SMOKE_KL_TYPE_K_1M"/"input.json"
    save_json(source, {"symbol":"SMOKE", "base_level":"1M", "segments":rows})
    output = tmp_path/"out"
    monkeypatch.setattr(runner,"OUTPUT_ROOT",output)
    revision = runner.sidepath_algorithm_revision()
    result = runner.run_one(source, revision)
    folder = output/"evidence"/source.parent.name
    assert result["status"] == "ready"
    assert result["audit_failures"] == dict(L0=0,L1=0)
    assert (folder/"combined.html").is_file() and (folder/"partition.html").is_file()
    chart_before = finalizer.load(folder/"chart_data.json")
    bundle_before = (folder/"bundle.json").read_bytes()
    result["audit_failures"] = dict.fromkeys(("L0","L1","L2","L3"))
    save_json(folder/"result.json",result)
    refreshed, chart = finalizer.refresh_saved_result(folder/"result.json",revision,source.parents[1])
    assert refreshed["audit_failures"] == dict(L0=0,L1=0)
    for key in ("segments","walks","higher","centers","pending"):
        assert chart[key] == chart_before[key]
    assert (folder/"bundle.json").read_bytes() == bundle_before
    assert chart["source_time_start"] == rows[0]["t1"]
    batch = write_batch_reports([refreshed],revision,runner.RULE_VERSION,output,source.parents[1])
    assert batch["ready_count"] == 1 and batch["failed_count"] == 0
    assert finalizer.load(output/"summary.json")["symbols"][0]["audit_failures"]["L0"] == 0


def test_full_entry_final_reporting_handles_18_results(tmp_path,monkeypatch):
    source,output = tmp_path/"inputs",tmp_path/"output"
    for i in range(18):
        save_json(source/f"SYM{i:02}"/"input.json", {"segments": []})
    revision=runner.sidepath_algorithm_revision()
    def saved_result(path, actual_revision):
        assert actual_revision == revision
        if path.parent.name == "SYM17":
            raise ValueError("intentional reporting failure row")
        return {"symbol":path.parent.name,"stub":path.parent.name,"status":"ready",
                "algorithm_revision":revision,"contract_passed":True,"contract_error_count":0,
                "audit_failures":dict(L0=0,L1=0,L2=0,L3=0), "input_count":12345,
                "level_counts":dict(L0=12343,L1=999,L2=99,L3=9,L4=1),"center_counts":{}}
    monkeypatch.setattr(runner,"run_one",saved_result)
    monkeypatch.setattr(sys,"argv",["run", "--input-root",str(source),"--output-root",str(output)])
    runner.main()
    report=finalizer.load(output/"report.json")
    assert (report["symbol_count"],report["ready_count"],report["failed_count"]) == (18,17,1)
    assert report["status"] == "partial"
    assert "12343 / 999 / 99 / 9 / 1" in (output/"report.html").read_text(encoding="utf-8")
