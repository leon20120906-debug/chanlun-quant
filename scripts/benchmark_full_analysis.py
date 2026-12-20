"""Measure the authoritative cold source-segment -> L4 pipeline offline.

This does not fetch quotes, place orders, or include the preceding OHLC -> source
segment stage. Each invocation must use a fresh process and output directory.
No input rows or confirmation flags are changed. Profiling is optional and its
overhead makes profiled wall times unsuitable for a speed acceptance claim.
"""
from __future__ import annotations

import argparse
from collections import Counter
import cProfile
from datetime import datetime, timezone
import gc
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import pstats
import subprocess
import sys
import threading
import time
import traceback


SCHEMA = "cold_source_to_l4_benchmark_v1"
HASH_METHOD = "json-typed-tree-v2; object keys sorted; array order retained; scalar types retained"


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value):
    return "sha256:" + hashlib.sha256(json_bytes(value)).hexdigest()


def file_sha(path):
    with Path(path).open("rb") as handle:
        return "sha256:" + hashlib.file_digest(handle, "sha256").hexdigest()


def write_json(path, value):
    path = Path(path)
    temp = path.with_name(path.name + ".next")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2,
                               allow_nan=False), encoding="utf-8")
    temp.replace(path)


def write_gzip(path, value):
    path = Path(path)
    temp = path.with_name(path.name + ".next")
    with gzip.open(temp, "wt", encoding="utf-8", compresslevel=2) as handle:
        json.dump(value, handle, ensure_ascii=False, separators=(",", ":"),
                  allow_nan=False)
    temp.replace(path)


def source_manifest(root):
    package = root / "delivery/src/chan_recursive_engine"
    return {p.relative_to(root).as_posix(): file_sha(p)
            for p in sorted(package.rglob("*.py"))}


def rss_bytes():
    """Return current/peak RSS in bytes without a required third-party module."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE,
                                               ctypes.POINTER(Counters), wintypes.DWORD]
        if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(),
                                         ctypes.byref(counters), counters.cb):
            return {"current": None, "peak": None}
        return {"current": int(counters.WorkingSetSize),
                "peak": int(counters.PeakWorkingSetSize)}
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak = int(peak if sys.platform == "darwin" else peak * 1024)
    current = None
    if sys.platform.startswith("linux"):
        try:
            current = int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
        except (OSError, ValueError, IndexError):
            pass
    return {"current": current, "peak": peak}


class GCObserver:
    def __init__(self):
        self.started = {}
        self.seconds = [0.0, 0.0, 0.0]
        self.collections = [0, 0, 0]
        self.observed_thresholds = set()

    def __call__(self, phase, info):
        generation = info.get("generation", 0)
        if phase == "start":
            self.observed_thresholds.add(gc.get_threshold())
            self.started[generation] = time.perf_counter()
        elif phase == "stop":
            tick = self.started.pop(generation, None)
            if tick is not None:
                self.seconds[generation] += time.perf_counter() - tick
                self.collections[generation] += 1

    def snapshot(self):
        return {"seconds": sum(self.seconds), "seconds_by_generation": list(self.seconds),
                "collections_by_generation": list(self.collections),
                "threshold": list(gc.get_threshold()), "enabled": gc.isenabled(),
                "observed_thresholds": [list(values) for values in sorted(self.observed_thresholds)]}


# Exact paths only. A wildcard matches ONE path component. No catch-all
# 'revision' exclusion is permitted: geometric and evidence hashes stay bound.
_BASE_EXCLUSIONS = (
    ("algorithm_revision",),
    ("next_state", "algorithm_revision"),
    ("next_state", "revision"),
    ("bundle", "manifest", "algorithm_revision"),
    ("bundle", "manifest", "revision"),
    ("bundle", "manifest", "analysis_chain_evidence_revisions"),
    ("bundle", "mt5_generation", "manifest_revision"),
    ("bundle", "mt5_generation", "revision"),
    ("bundle", "levels", "*", "authoritative_chain_evidence", "revision"),
    ("bundle", "levels", "*", "authoritative_chain_evidence", "entry", "timings_ms"),
    ("bundle", "levels", "*", "authoritative_chain_evidence", "entry", "payload", "whole_priority_diagnostics", "elapsed_ms"),
    ("bundle", "manifest", "level_runs", "*", "timings_ms"),
    ("report", "levels", "*", "timings_ms"),
    ("bundle", "analysis_report", "levels", "*", "timings_ms"),
)


def _exclusion_policy():
    paths = list(_BASE_EXCLUSIONS)
    for report in (("report",), ("bundle", "analysis_report")):
        paths.append((*report, "levels", "*", "payload", "whole_priority_diagnostics", "elapsed_ms"))
        # The diagnostic hashes its input report, including timing metadata.
        # Its before==after invariant is verified independently below.
        for key in ("classification_input_revision", "classification_input_revision_after"):
            paths.append((*report, "endpoint_quality_diagnostic_after", key))
        for owner in ((), ("local_endpoint_selection", "problem_driven_execution"),
                      ("quality_selection", "problem_driven_execution")):
            prefix = (*report, *owner)
            for key in ("elapsed_seconds", "wall_seconds"):
                paths.append((*prefix, "staged_finalization", "lifecycle", "*", key))
            paths.append((*prefix, "candidate_rebuild_runtime", "exact_input_reuse", "seconds"))
            for key in ("serialized_bytes", "serialized_bytes_by_level"):
                paths.append((*prefix, "candidate_rebuild_runtime", "exact_input_reuse", key))
            for kind in ("formal", "window"):
                audit = (*prefix, "candidate_rebuild_runtime", "independent_audit_work", kind)
                paths.append((*audit, "seconds"))
                # Packed byte size depends on internal sharing/serialization,
                # not the graph's business content (compared elsewhere intact).
                for key in ("completion_graph_bytes", "preparation_graph_bytes"):
                    paths.append((*audit, key))
                for key in ("max_packed_bytes", "max_unpacked_bytes"):
                    paths.append((*audit, "completion_graph_work", key))
    return tuple(paths)


EXCLUSIONS = _exclusion_policy()


def _matches(path, pattern):
    return len(path) == len(pattern) and all(
        expected == "*" or str(actual) == expected for actual, expected in zip(path, pattern)
    )


def typed_tree_digest(value, *, exclusions=(), root=(), receipt=None):
    """Hash the persisted JSON types, keys, array order and exact scalar values.

    Like json.dump, Python tuples become JSON arrays and numeric object keys
    become strings. The digest therefore agrees before/after gzip write/read.
    Boolean/int/float/string/null values remain distinct.
    """
    h = hashlib.sha256()
    receipt = receipt if receipt is not None else Counter()
    trie = {}
    for pattern in exclusions:
        node = trie
        for part in pattern:
            node = node.setdefault(part, {})
        node["$rule"] = pattern

    def validate_excluded(obj, pattern):
        key = pattern[-1]
        if key in {"timings_ms", "seconds", "serialized_bytes_by_level"}:
            valid = isinstance(obj, dict) and all(type(v) in (int, float) and v >= 0 for v in obj.values())
        elif key in {"elapsed_ms", "elapsed_seconds", "wall_seconds", "serialized_bytes",
                     "completion_graph_bytes", "preparation_graph_bytes", "max_packed_bytes", "max_unpacked_bytes"}:
            valid = type(obj) in (int, float) and obj >= 0
        elif key == "analysis_chain_evidence_revisions":
            valid = isinstance(obj, dict) and all(isinstance(v, str) and v.startswith("sha256:") and len(v) == 71 for v in obj.values())
        else:
            valid = isinstance(obj, str) and obj.startswith("sha256:") and len(obj) == 71
        if not valid:
            raise ValueError("Unexpected value in excluded metadata: /" + "/".join(pattern))

    def visit(obj, path, states):
        if isinstance(obj, dict):
            h.update(b"{")
            encoded_keys = [(key if isinstance(key, str) else json_bytes(key).decode("utf-8"), key)
                            for key in obj]
            if len({key for key, _ in encoded_keys}) != len(encoded_keys):
                raise ValueError("Object keys collide after JSON serialization")
            for key, original_key in sorted(encoded_keys):
                child_path = (*path, key)
                following = tuple(child for node in states for child in
                                  (node.get(key), node.get("*")) if child is not None)
                excluded = next((node["$rule"] for node in following if "$rule" in node), None)
                if excluded is not None:
                    validate_excluded(obj[original_key], excluded)
                    receipt["/" + "/".join(excluded)] += 1
                    continue
                h.update(json_bytes(key)); h.update(b":")
                visit(obj[original_key], child_path, following); h.update(b",")
            h.update(b"}")
        elif isinstance(obj, (list, tuple)):
            h.update(b"[")
            for index, item in enumerate(obj):
                following = tuple(child for node in states for child in
                                  (node.get(str(index)), node.get("*")) if child is not None)
                visit(item, (*path, index), following); h.update(b",")
            h.update(b"]")
        else:
            h.update(type(obj).__name__.encode("ascii")); h.update(b":")
            h.update(json_bytes(obj))
    states = (trie,)
    for part in root:
        states = tuple(child for node in states for child in
                       (node.get(str(part)), node.get("*")) if child is not None)
    visit(value, root, states)
    return "sha256:" + h.hexdigest()


def semantic_summary(outcome):
    """Preserve complete raw output; summarize exact comparable business objects."""
    report, bundle = outcome["report"], outcome["bundle"]
    diagnostic_integrity = []
    for current in (report, bundle.get("analysis_report") or {}):
        diagnostic = current.get("endpoint_quality_diagnostic_after") or {}
        if "classification_input_revision" in diagnostic:
            before = diagnostic["classification_input_revision"]
            after = diagnostic.get("classification_input_revision_after")
            if before != after:
                raise ValueError("Read-only endpoint diagnostic changed its input")
            diagnostic_integrity.append(True)
    levels = []
    for entry in report.get("levels", []):
        payload = entry.get("payload") or {}
        units = payload.get("final_units") or []
        supplied = [r["idx"] for r in payload.get("segments", [])]
        consumed = [idx for unit in units for idx in unit.get("segment_indices", [])]
        audit = (payload.get("fallback_repair") or {}).get("after_audit") or {}
        levels.append({
            "level": entry.get("level"), "source_count": len(supplied),
            "unit_counts": dict(Counter(unit.get("unit_type") for unit in units)),
            "formal_next_count": len(entry.get("formal_next_segments") or []),
            "source_exact_once": supplied == consumed and len(set(consumed)) == len(consumed),
            "audit_fail_count": audit.get("fail_count"),
            "source_sha256": typed_tree_digest(payload.get("segments")),
            "final_units_sha256": typed_tree_digest(units),
            "formal_next_sha256": typed_tree_digest(entry.get("formal_next_segments")),
            "validation_sha256": typed_tree_digest(entry.get("validation")),
        })
    exclusions = Counter()
    full_hash = typed_tree_digest(outcome, exclusions=EXCLUSIONS, receipt=exclusions)
    return {
        "schema_version": SCHEMA, "hash_method": HASH_METHOD,
        "exclusion_policy_sha256": digest(EXCLUSIONS),
        "normalized_complete_outcome_sha256": full_hash,
        "exclusion_policy": ["/" + "/".join(p) for p in EXCLUSIONS],
        "matched_exclusions": dict(exclusions),
        "diagnostic_input_unchanged": diagnostic_integrity,
        "report_status": report.get("status"), "report_blocked": report.get("blocked"),
        "levels": levels,
        "formal_level_counts": {k: len(v.get("segments") or []) for k, v in bundle.get("levels", {}).items()},
        "formal_levels_sha256": typed_tree_digest({k: v.get("segments") for k, v in bundle.get("levels", {}).items()}),
        "watch_levels_sha256": typed_tree_digest(bundle.get("watch_segments_by_level")),
        "center_levels_sha256": typed_tree_digest(bundle.get("centers_by_level")),
        "bundle_top_level_fields": sorted(bundle),
        "quality_gate_sha256": typed_tree_digest(bundle.get("manifest", {}).get("quality_gate")),
    }


def summarize_saved_main(argv):
    parser = argparse.ArgumentParser(description="Rehash a saved outcome without invoking the analysis engine")
    parser.add_argument("run", type=Path)
    args = parser.parse_args(argv)
    directory = args.run.resolve()
    with gzip.open(directory / "outcome.json.gz", "rt", encoding="utf-8") as handle:
        outcome = json.load(handle)
    result = semantic_summary(outcome)
    result["outcome_file_sha256"] = file_sha(directory / "outcome.json.gz")
    write_json(directory / "semantic_comparison.json", result)
    print(json.dumps({"run": str(directory), "semantic_sha256": result["normalized_complete_outcome_sha256"]}))
    return 0


def compare_main(argv):
    parser = argparse.ArgumentParser(description="Compare two completed benchmark runs; no engine invocation")
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    directories = (args.before.resolve(), args.after.resolve())
    summaries, manifests, semantics = [], [], []
    # Separate, sequential workers avoid retaining two large decoded outcomes.
    for directory in directories:
        cached_path = directory / "semantic_comparison.json"
        cached = json.loads(cached_path.read_text(encoding="utf-8")) if cached_path.exists() else {}
        if not (cached.get("hash_method") == HASH_METHOD
                and cached.get("exclusion_policy_sha256") == digest(EXCLUSIONS)
                and cached.get("outcome_file_sha256") == file_sha(directory / "outcome.json.gz")):
            subprocess.run([sys.executable, str(Path(__file__).resolve()), "summarize", str(directory)], check=True)
        summaries.append(json.loads((directory / "summary.json").read_text(encoding="utf-8")))
        manifests.append(json.loads((directory / "run_manifest.json").read_text(encoding="utf-8")))
        semantics.append(json.loads((directory / "semantic_comparison.json").read_text(encoding="utf-8")))
    identity_fields = ("input_file_sha256", "input_segments_sha256", "symbol", "base_level",
                       "input_count", "rule_version", "scope", "scope_label")
    config_recorded = all("rule_configuration" in manifest for manifest in manifests)
    if config_recorded:
        identity_fields += ("rule_configuration",)
    identity_mismatches = [key for key in identity_fields if manifests[0].get(key) != manifests[1].get(key)]
    equal = semantics[0]["normalized_complete_outcome_sha256"] == semantics[1]["normalized_complete_outcome_sha256"]
    comparable_timing = all(not manifest["profiled"] for manifest in manifests) and all(
        manifests[0].get(key) == manifests[1].get(key) for key in ("python", "platform", "cpu_count"))
    accepted = not identity_mismatches and equal and all(item["passed"] for item in summaries)
    result = {
        "schema_version": "cold_source_to_l4_comparison_v1",
        "accepted": accepted, "semantic_equal": equal, "identity_mismatches": identity_mismatches,
        "rule_configuration_recorded_in_both_runs": config_recorded,
        "scope": "source_to_L4_only", "before": str(directories[0]), "after": str(directories[1]),
        "before_passed": summaries[0]["passed"], "after_passed": summaries[1]["passed"],
        "before_source_revision": manifests[0]["source_revision"],
        "after_source_revision": manifests[1]["source_revision"],
        "before_semantic_sha256": semantics[0]["normalized_complete_outcome_sha256"],
        "after_semantic_sha256": semantics[1]["normalized_complete_outcome_sha256"],
        "exclusion_policy_sha256": semantics[0]["exclusion_policy_sha256"],
        "before_outcome_sha256": semantics[0]["outcome_file_sha256"],
        "after_outcome_sha256": semantics[1]["outcome_file_sha256"],
        "timing_comparable": comparable_timing,
        "before_build_seconds": summaries[0]["build_seconds"],
        "after_build_seconds": summaries[1]["build_seconds"],
        "speedup": (summaries[0]["build_seconds"] / summaries[1]["build_seconds"]
                    if accepted and comparable_timing else None),
        "business_component_differences": [key for key in (
            "levels", "formal_levels_sha256", "watch_levels_sha256", "center_levels_sha256",
            "quality_gate_sha256", "report_status", "report_blocked")
            if semantics[0].get(key) != semantics[1].get(key)],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, result)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if accepted else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True, help="Repository containing delivery/src")
    parser.add_argument("--input", type=Path, required=True, help="JSON with the complete segments list to analyze")
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base-level", default="1M")
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--scope-label", default="full_supplied_source", help="Use partial_diagnostic for deliberately truncated input files")
    args = parser.parse_args()
    root, source, out = args.source_root.resolve(), args.input.resolve(), args.output.resolve()
    if not (root / "delivery/src/chan_recursive_engine/production_api.py").is_file():
        parser.error("source-root is not a complete repository")
    if out.exists() and any(out.iterdir()):
        parser.error("output directory must be new or empty")
    out.mkdir(parents=True, exist_ok=True)
    sys.dont_write_bytecode = True
    os.environ.update(CHAN_L0_RULESET="ver9", CHAN_L0_ENDPOINT_POLICY="legacy_compatible",
                      CHAN_INCREMENTAL_SCOPE="off", CHAN_SIDE_PATH_CLASSIFIER="")
    os.environ.pop("CHAN_EXPECTED_ALGORITHM_REVISION", None)
    sys.path.insert(0, str(root / "delivery/src"))
    from chan_recursive_engine import production_api
    from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION, rule_configuration
    from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision
    from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization

    raw = source.read_bytes()
    document = json.loads(raw.decode("utf-8-sig"))
    rows = document["segments"]
    if not isinstance(rows, list) or not rows or any(type(r.get("is_sure")) is not bool for r in rows):
        raise ValueError("Input requires nonempty rows with explicit boolean is_sure")
    if [r["idx"] for r in rows] != list(range(1, len(rows) + 1)):
        raise ValueError("Input indices must be 1..N; runner never silently renumbers")
    input_digest, input_file_digest = digest(rows), "sha256:" + hashlib.sha256(raw).hexdigest()
    files = source_manifest(root)
    revision = sidepath_algorithm_revision()
    write_json(out / "source_manifest.json", {"source_revision": revision, "files": files})
    write_json(out / "run_manifest.json", {
        "schema_version": SCHEMA, "started_utc": datetime.now(timezone.utc).isoformat(),
        "source_root": str(root), "input": str(source), "input_file_sha256": input_file_digest,
        "input_segments_sha256": input_digest, "source_revision": revision, "rule_version": RULE_VERSION,
        "rule_configuration": rule_configuration(),
        "source_manifest_sha256": file_sha(out / "source_manifest.json"),
        "symbol": args.symbol, "base_level": args.base_level, "input_count": len(rows),
        "unconfirmed_indices": [r["idx"] for r in rows if not r["is_sure"]],
        "scope": "source segments -> authoritative L0..L4, cold full; OHLC conversion excluded",
        "scope_label": args.scope_label, "profiled": args.profile, "force_full": True,
        "previous_state": None, "input_rows_changed": False, "search_budget_changed": False,
        "python": sys.version, "platform": platform.platform(), "pid": os.getpid(),
        "cpu_count": os.cpu_count(), "gc_threshold_before": list(gc.get_threshold()),
    })

    started, cpu_started = time.perf_counter(), time.process_time()
    observer, stop = GCObserver(), threading.Event()
    lock = threading.Lock()

    def emit(kind, **values):
        item = {"kind": kind, "elapsed_seconds": time.perf_counter() - started, **values}
        line = json.dumps(item, ensure_ascii=False, allow_nan=False)
        with lock:
            with (out / "events.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
            print(line, flush=True)

    def heartbeat():
        while not stop.wait(15):
            frame = sys._current_frames().get(threading.main_thread().ident)
            frames = []
            while frame is not None and len(frames) < 5:
                frames.append({"file": Path(frame.f_code.co_filename).name,
                               "function": frame.f_code.co_name, "line": frame.f_lineno})
                frame = frame.f_back
            emit("heartbeat", cpu_seconds=time.process_time() - cpu_started,
                 rss_bytes=rss_bytes(), gc=observer.snapshot(), stack=frames)

    gc.callbacks.append(observer)
    threading.Thread(target=heartbeat, daemon=True).start()
    profiler = cProfile.Profile() if args.profile else None
    try:
        emit("run_start", input_count=len(rows), rule_version=RULE_VERSION)
        if profiler:
            profiler.enable()
        with use_cold_full_initialization(enabled=True):
            outcome = production_api.build_authoritative_sidepath_outcome(
                rows, symbol=args.symbol, base_level=args.base_level,
                previous_state=None, force_full=True)
        if profiler:
            profiler.disable()
        build_seconds, build_cpu = time.perf_counter() - started, time.process_time() - cpu_started
        build_gc, build_rss = observer.snapshot(), rss_bytes()
        emit("build_returned", build_seconds=build_seconds, build_cpu_seconds=build_cpu,
             gc=build_gc, rss_bytes=build_rss)
        tick = time.perf_counter()
        write_gzip(out / "outcome.json.gz", outcome)
        write_seconds = time.perf_counter() - tick
        tick = time.perf_counter()
        contract = production_api.validate_l0_to_l4_sidepath_bundle(outcome["bundle"])
        contract_seconds = time.perf_counter() - tick
        write_json(out / "contract_validation.json", contract)
        tick = time.perf_counter()
        semantic = semantic_summary(outcome)
        write_json(out / "semantic_summary.json", semantic)
        semantic_seconds = time.perf_counter() - tick
        integrity = {
            "input_memory_unchanged": digest(rows) == input_digest,
            "input_file_unchanged": file_sha(source) == input_file_digest,
            "source_files_unchanged": source_manifest(root) == files,
            "source_revision_unchanged": sidepath_algorithm_revision() == revision,
        }
        passed = bool(contract.get("passed") and all(integrity.values()) and
                      not semantic["report_blocked"] and all(
                          v["source_exact_once"] and v["audit_fail_count"] == 0
                          for v in semantic["levels"]))
        summary = {
            "schema_version": SCHEMA, "status": "completed", "passed": passed,
            "scope": "source_to_L4_only", "scope_label": args.scope_label, "profiled": args.profile,
            "input_count": len(rows), "symbol": args.symbol,
            "build_seconds": build_seconds, "build_cpu_seconds": build_cpu,
            "build_gc": build_gc, "build_rss_bytes": build_rss,
            "write_seconds": write_seconds, "contract_seconds": contract_seconds,
            "semantic_digest_seconds": semantic_seconds, "total_seconds": time.perf_counter() - started,
            "total_cpu_seconds": time.process_time() - cpu_started, "peak_rss_bytes": rss_bytes()["peak"],
            "source_integrity": integrity, "contract_passed": contract.get("passed"),
            "contract_error_count": len(contract.get("errors") or []),
            "formal_level_counts": semantic["formal_level_counts"],
            "normalized_complete_outcome_sha256": semantic["normalized_complete_outcome_sha256"],
        }
        write_json(out / "summary.json", summary)
        emit("run_end", **summary)
        return 0 if passed else 2
    except BaseException as exc:
        if profiler:
            profiler.disable()
        failure = {"status": "failed", "exception": repr(exc), "traceback": traceback.format_exc(),
                   "elapsed_seconds": time.perf_counter() - started,
                   "cpu_seconds": time.process_time() - cpu_started,
                   "gc": observer.snapshot(), "rss_bytes": rss_bytes()}
        write_json(out / "failure.json", failure)
        emit("run_failed", **failure)
        return 1
    finally:
        stop.set()
        gc.callbacks.remove(observer)
        if profiler:
            profiler.dump_stats(str(out / "profile.pstats"))
            stats = pstats.Stats(profiler)
            top = [{"file": k[0], "line": k[1], "function": k[2],
                    "primitive_calls": v[0], "calls": v[1], "self_seconds": v[2],
                    "cumulative_seconds": v[3]} for k, v in sorted(
                        stats.stats.items(), key=lambda item: item[1][3], reverse=True)[:100]]
            write_json(out / "profile_top.json", top)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "compare":
        raise SystemExit(compare_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "summarize":
        raise SystemExit(summarize_saved_main(sys.argv[2:]))
    raise SystemExit(main())
