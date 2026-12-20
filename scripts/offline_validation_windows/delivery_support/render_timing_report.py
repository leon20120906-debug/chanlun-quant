"""Render the Windows V66 timing table from bound per-attempt receipts."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
from html import escape
import json
from pathlib import Path
import sys


LEVELS = ("L0", "L1", "L2", "L3", "L4")
COMPARISON_LABELS = {
    "strict_equal": "严格一致",
    "diagnostic_equal": "旧检查误报，诊断一致",
    "candidate_only_missing_complete_baseline": "新版独立通过，缺旧完整结果",
    "strict_failed": "严格对照有差异",
    "diagnostic_different": "旧检查纠正后有差异",
    "candidate_saved_output_check_failed": "新版保存结果检查失败",
    "baseline_saved_output_check_failed": "旧版保存结果检查失败",
    "old_saved_contract_correction_failed": "旧检查纠正未通过",
    "comparison_error": "对照出错",
}
STATUS = {
    "pending": "待运行", "starting": "启动中", "running": "计算中",
    "calculation_completed": "计算完成", "internal_passed": "内置通过",
    "independent_passed": "独立核对通过", "independent_failed": "独立核对失败",
    "internal_failed": "内置检查失败", "failed": "运行失败", "cancelled": "已取消",
    "interrupted": "进程已退出，回执待恢复", "evidence_mismatch": "结果文件与回执不符",
    "exited_pending": "主计算已退出，待归档",
}
COLUMNS = (
    ("symbol", "品种"), ("input_count", "完整来源"), ("confirmed_count", "已确认"),
    ("state_zh", "当前状态"), ("build_seconds", "核心 秒"), ("total_seconds", "原 runner 总计 秒"),
    ("process_seconds", "完整进程 秒"), ("cpu_seconds", "CPU 秒"),
    ("peak_working_set_mib", "峰值工作集 MiB"), ("peak_commit_mib", "峰值提交 MiB"),
    *((level, level) for level in LEVELS),
    ("contract_passed", "交付检查"), ("check_count", "独立通过项"), ("verification_seconds", "独立核对 秒"),
    ("comparison_status", "前后对照"), ("comparison_seconds", "对照 秒"), ("under_20m", "20 分钟门槛"),
    ("exit_code", "退出码"),
)


def file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path, default=None):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else default


def load_comparisons(path, expected_dataset_sha):
    value = read(path, {})
    if "attempts" not in value:
        return value
    if value.get("plan_only") is not False or value.get("dataset_manifest_sha256") != expected_dataset_sha:
        raise ValueError("Comparison index is a plan or is bound to a different dataset")
    results = {}
    for member in value["attempts"]:
        receipt_path = Path(member["receipt"])
        if file_sha(receipt_path) != member["receipt_sha256"]:
            raise ValueError(f"Comparison receipt differs: {receipt_path}")
        doc = read(receipt_path)
        after = doc.get("after", {})
        if doc.get("symbol") != member["symbol"] or doc.get("state") != member["state"]:
            raise ValueError("Comparison batch index differs from its receipt")
        if "path" not in after:
            continue
        results[member["symbol"]] = {
            "after_attempt": str(Path(after["path"]).parent),
            "after_run_manifest_sha256": after.get("run_manifest_sha256"),
            "status": doc["state"],
            "wall_seconds": doc.get("wall_seconds"),
        }
    return results


def bound_attempt(path, profile, profile_sha):
    state = read(path / "attempt_state.json", {})
    if state.get("mode") != "full" or state.get("profile_sha256") != profile_sha \
            or state.get("source_revision") != profile["source_revision"]:
        return None
    return state


def select_attempt(directory, profile, profile_sha):
    found = []
    if directory.is_dir():
        for child in sorted(directory.iterdir(), reverse=True):
            if child.is_dir() and (state := bound_attempt(child, profile, profile_sha)):
                found.append((child, state))
    return next((item for item in found if item[1]["status"] == "independent_passed"),
                found[0] if found else (None, None))


def describe(entry, attempt, state, comparison, process_is_live):
    row = {"symbol": entry["symbol"], "input_count": entry["sources"]["count"],
           "confirmed_count": entry["sources"]["confirmed"], "state": "pending"}
    if attempt is None:
        return {**row, "state_zh": STATUS[row["state"]]}
    exit_receipt = read(attempt / "parent_exit.json", {})
    summary = read(attempt / "run/summary.json", {})
    contract = read(attempt / "run/contract_validation.json", {})
    progress = read(attempt / "run/progress.json", {})
    outcome = attempt / "run/outcome.json.gz"
    label = state["status"]
    evidence = state.get("evidence_sha256", {})
    if label == "independent_passed":
        required = ("parent_exit.json", "independent_verification.json", "run/summary.json",
                    "run/run_manifest.json", "run/contract_validation.json", "run/source_integrity.json",
                    "run/outcome.json.gz")
        if not all(rel in evidence and (attempt / rel).is_file() and file_sha(attempt / rel) == evidence[rel]
                   for rel in required):
            label = "evidence_mismatch"
    if label in ("starting", "running"):
        child = state.get("child")
        if exit_receipt:
            label = "exited_pending"
        elif child is not None and not process_is_live(child["pid"], child["creation_filetime"]):
            label = "interrupted"
    counts = summary.get("formal_level_counts", {})
    seconds = exit_receipt.get("wall_seconds")
    verification = read(attempt / "independent_verification.json", {})
    row.update({
        "attempt": str(attempt), "state": label, "state_zh": STATUS.get(label, label),
        "latest_progress_seconds": progress.get("elapsed_seconds"),
        "native_levels_returned": progress.get("native_levels_returned"),
        "build_seconds": summary.get("build_seconds"), "total_seconds": summary.get("total_seconds"),
        "process_seconds": seconds, "cpu_seconds": exit_receipt.get("cpu_seconds"),
        "exit_code": exit_receipt.get("exit_code"),
        "peak_working_set_mib": exit_receipt["peak_working_set_bytes"] / 1048576 if exit_receipt else None,
        "peak_commit_mib": exit_receipt["peak_commit_bytes"] / 1048576 if exit_receipt else None,
        "calculation_completed": outcome.is_file() and summary.get("status") == "completed",
        "contract_passed": contract.get("passed"), "internal_passed": summary.get("passed"),
        "check_count": verification.get("check_count") if label == "independent_passed" else None,
        "verification_seconds": state.get("verification_seconds"),
        "under_20m": (seconds <= 1200) if label == "independent_passed" else None,
        **{level: counts.get(level) for level in LEVELS},
    })
    if comparison and comparison.get("after_attempt") == str(attempt) and (
        comparison.get("after_run_manifest_sha256") is None
        or comparison["after_run_manifest_sha256"] == evidence.get("run/run_manifest.json")
    ):
        row["comparison_result"] = comparison["status"]
        row["comparison_status"] = COMPARISON_LABELS.get(comparison["status"], comparison["status"])
        row["comparison_seconds"] = comparison.get("wall_seconds")
    return row


def printable(value):
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        return f"{value:.3f}"
    return "" if value is None else str(value)


def format_html(report):
    header = "".join(f"<th scope='col'>{label}</th>" for _, label in COLUMNS)
    rows = "".join("<tr>" + "".join(f"<td>{escape(printable(row.get(key)))}</td>" for key, _ in COLUMNS)
                   + "</tr>" for row in report["symbols"])
    summary = f"独立核对通过 {report['independent_passed']}/{len(report['symbols'])}。"
    if report["independent_passed"]:
        summary += f"完整进程 20 分钟内 {report['under_20m_count']}/{report['independent_passed']}。"
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>V66 Windows 离线计时</title><style>
:root{{color-scheme:light;font-family:"Times New Roman",KaiTi,STKaiti,serif;color:#182432;background:#f5f7fa}}
body{{max-width:100rem;margin:2rem auto;padding:0 1.2rem}} h1{{margin:.1rem 0 1.2rem}} p{{line-height:1.4}}
code{{font:inherit;overflow-wrap:anywhere}} table{{border-collapse:collapse;background:#fff;width:100%;font-variant-numeric:tabular-nums}}
th,td{{padding:.55rem .65rem;text-align:right;border-bottom:1px solid #d9e1ea;white-space:nowrap}}
th:first-child,td:first-child,th:nth-child(4),td:nth-child(4){{text-align:left}}
th{{background:#e3ebf4}} tr:nth-child(even){{background:#f7f9fc}} .scroll{{overflow-x:auto;border:1px solid #d9e1ea}}
</style></head><body>
<h1>V66 Windows 离线计时</h1><p>{escape(summary)}</p>
<p>源码 <code>{escape(report['source_revision'])}</code><br>
配置 <code>{escape(report['profile_id'])}</code></p>
<div class="scroll"><table><thead><tr>{header}</tr></thead><tbody>{rows}</tbody></table></div>
<p>计时从完整规范化来源到 L4。完整进程时间包含子进程启动和退出。独立核对与逐字段对照另计。空计时单元表示尚无相应回执。L4 的 0 表示实际正式投影为空。</p>
</body></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("dataset-manifest", "runs", "profile", "out", "windows-tools"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--comparisons", type=Path, help="Optional completed comparison batch.json or per-market mapping")
    args = parser.parse_args()
    sys.path.insert(0, str(args.windows_tools.resolve()))
    from win_runtime import process_is_live
    profile = read(args.profile)
    profile_sha = file_sha(args.profile)
    data = read(args.dataset_manifest)
    if file_sha(args.dataset_manifest) != profile["dataset_manifest_sha256"]:
        raise ValueError("Dataset mismatch in timing report")
    comparisons = load_comparisons(args.comparisons, profile["dataset_manifest_sha256"]) if args.comparisons else {}
    symbols = []
    for entry in data["symbols"]:
        attempt, state = select_attempt(args.runs / entry["stub"], profile, profile_sha)
        symbols.append(describe(entry, attempt, state, comparisons.get(entry["symbol"]), process_is_live))
    report = {
        "schema_version": "v66_windows_timing_summary_v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_revision": profile["source_revision"], "profile_id": profile["profile_id"],
        "profile_sha256": profile_sha, "runs": str(args.runs.resolve()),
        "independent_passed": sum(row["state"] == "independent_passed" for row in symbols),
        "under_20m_count": sum(row.get("under_20m") is True for row in symbols),
        "symbols": symbols,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    for name, content in (("timing.json", json.dumps(report, ensure_ascii=False, indent=2) + "\n"),
                          ("timing.html", format_html(report))):
        path = args.out / name
        temporary = path.with_suffix(path.suffix + ".next")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(path)
    path = args.out / "timing.csv"
    temporary = path.with_suffix(".csv.next")
    with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([label for _, label in COLUMNS])
        writer.writerows([printable(row.get(key)) for key, _ in COLUMNS] for row in symbols)
    temporary.replace(path)
    print(args.out / "timing.html")


if __name__ == "__main__":
    main()
