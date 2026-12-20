"""Offline R4F round over the archived, confirmed L0 inputs. No MT5 client."""
import argparse
import hashlib
import json
import os
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from multiprocessing import get_context
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from _paths import ARTIFACTS_ROOT, DELIVERY_SRC, RUST_CORE_ROOT, VAR_ROOT

INPUTS = VAR_ROOT / "v71_r4f" / "inputs"
CONFIG = RUST_CORE_ROOT / "config" / "mt5_sync.18.json"
SCHEMA = "v71_r4f_offline_round_v1"
MODE = "guarded"


def _write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _read_input(filename, expected):
    content = (INPUTS / filename).read_bytes()
    if hashlib.sha256(content).hexdigest() != expected:
        raise ValueError(f"R4F input SHA256 mismatch: {filename}")
    return json.loads(content)


def _inventory():
    hashes = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="ascii").splitlines():
        digest, filename = line.split()
        hashes[filename] = digest
    manifest = _read_input("manifest.json", hashes["manifest.json"])
    config = json.loads(CONFIG.read_bytes())
    symbols = config["symbols"]
    if (config["base_levels"] != ["1M"] or len(symbols) != 18 or len(set(symbols)) != 18
            or len(manifest) != 18 or len({m["id"] for m in manifest}) != 18):
        raise ValueError("Expected exactly 18 unique symbols and one 1M source set")
    by_name = {}
    for entry in manifest:
        sym = entry["id"]
        if not sym.isascii() or not sym.isalnum():
            raise ValueError("Invalid offline input ID")
        filename = sym + ".json"
        data = _read_input(filename, hashes[filename])
        meta = data["meta"]
        if (data["id"] != sym or {"id": sym, "stub": entry["stub"], **meta} != entry
                or meta["issues"] or meta["required_file_hash_issues"]
                or meta["receipt_bindings_valid"] is not True
                or len(data["rows"]) != entry["row_count"]
                or sum(r["is_sure"] is True for r in data["rows"]) != entry["confirmed_count"]):
            raise ValueError(f"Inconsistent R4F input metadata: {sym}")
        by_name[data["name"]] = dict(id=sym, name=data["name"], sha256=hashes[filename],
                                     count=entry["confirmed_count"], input=entry["market_input_revision"])
    if set(by_name) != set(symbols):
        raise ValueError("Offline inputs do not match the configured 18 symbols")
    return [by_name[name] for name in symbols], hashes["manifest.json"]


def _source_hashes():
    paths = [HERE / name for name in ("v71.py", "layers71.py", "solve71.py", "evidence.py", "run_round.py")]
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    engine = DELIVERY_SRC / "chan_recursive_engine"
    tree = hashlib.sha256()
    for p in sorted(engine.rglob("*.py"), key=lambda f: f.relative_to(engine).as_posix()):
        tree.update(p.relative_to(engine).as_posix().encode() + b"\0" + hashlib.sha256(p.read_bytes()).digest())
    hashes["chan_recursive_engine"] = tree.hexdigest()
    return hashes


def _clocks(sure, out):
    by_idx = {r["idx"]: r for r in sure}
    clocks = []
    for u in out["units"]:
        left, right = by_idx[u["lo"] + 1], by_idx[u["hi"]]
        event, read = by_idx[u["event"]], by_idx[u["at"]]
        clocks.append(dict(
            lo=u["lo"], hi=u["hi"], event=u["event"], at=u["at"],
            physical_lo=left["source_root_l0_segment_indices"][0] - 1,
            physical_hi=right["source_root_l0_segment_indices"][-1],
            physical_event=event.get("seen_root", event["idx"]),
            physical_read=read.get("seen_root", read["idx"]),
        ))
    periods = []
    for kind, start, end, source in out["gaps"]:
        if kind != "blocked":
            continue
        resume = next((u for u in out["units"] if u["at"] > end), None)
        locked = any(u["at"] < start for u in out["units"])
        if locked and resume and resume["lo"] != source - 1:
            raise ValueError("Recovery moved an already confirmed anchor")
        periods.append(dict(
            start=start, end=end, anchor=source - 1, locked=locked,
            physical_anchor=by_idx[source]["source_root_l0_segment_indices"][0] - 1,
            recovery=resume["at"] if resume else None,
            same_anchor=resume["lo"] == source - 1 if resume else None,
        ))
    out.update(confirmation_clocks=clocks, blocked_periods=periods)


def worker(entry, dest, identity):
    sym = entry["id"]
    start = time.perf_counter()
    stages = []
    result = dict(**identity, symbol=sym, input_identity=entry, stages=stages)
    level = None
    try:
        # This process uses the same pure Python path as the accepted offline package.
        os.environ.update(CHAN_L0_RULESET="ver9", CHAN_L0_ENDPOINT_POLICY="legacy_compatible",
                          CHAN_INCREMENTAL_SCOPE="off")
        if str(DELIVERY_SRC) not in sys.path:
            sys.path.insert(0, str(DELIVERY_SRC))
        sys.modules["chan_recursive_engine.pipeline._candidate_binding"] = None
        import v71
        import layers71

        if (Path(v71.base.__file__).resolve().parent != DELIVERY_SRC / "chan_recursive_engine" / "pipeline"
                or _source_hashes() != identity["source_hashes"]):
            raise RuntimeError("Local engine path or source identity changed")
        rows = _read_input(sym + ".json", entry["sha256"])["rows"]
        for level in range(4):
            sure = v71.normalize(rows)
            if level == 0 and (len(sure) != entry["count"] or any(
                r["source_level"] != "L0_input" or r["source_root_l0_segment_indices"] != [r["idx"]]
                for r in sure
            )):
                raise ValueError("L0 source identity changed")
            if len(sure) < 3:
                status = "insufficient_confirmed_input" if rows else "empty"
                stages.append(dict(level=level, status=status, sources=len(sure),
                                   physical_count=len(rows), tail_status=None, fully_read=False, units=[]))
                _write(dest / f"{sym}.checkpoint.json", result)
                break

            def progress(end, offset, count, seconds):
                _write(dest / f"{sym}.progress.json", dict(
                    symbol=sym, level=level, batch=end, source_count=len(sure),
                    frozen_source=sure[offset - 1]["idx"] if count else None,
                    units=count, seconds=seconds,
                ))

            engine = v71 if level == 0 else layers71
            stage_start = time.perf_counter()
            out = engine.play(rows, MODE, level=level, deadline=0, progress=progress)
            out["wall"] = round(time.perf_counter() - stage_start, 3)
            expected = sure[-1]["idx"]
            out.update(sources=len(sure), expected=expected, fully_read=out["until"] == expected,
                       short3=sum(u["hi"] - u["lo"] == 3 for u in out["units"]))
            _clocks(sure, out)
            stages.append(out)
            _write(dest / f"{sym}.checkpoint.json", result)
            if not out["fully_read"] or out["status"] != "complete":
                break
            if level < 3:
                rows = layers71.project(sure, out["units"], level)
    except Exception:
        result.update(error=traceback.format_exc(), error_level=level)
    result["total_seconds"] = round(time.perf_counter() - start, 3)
    result["ok"] = "error" not in result and len(stages) == 4 and all(
        stage["status"] == "complete" and stage["fully_read"]
        and stage["tail_status"] in {"commit", "forming", "waiting"} for stage in stages
    )
    _write(dest / f"{sym}.result.json", result)
    return dict(ok=result["ok"], error=result.get("error"), error_level=result.get("error_level"),
                stages=[{k: s.get(k) for k in ("level", "status", "fully_read", "tail_status", "frozen", "until")}
                        for s in stages])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parallel = parser.add_mutually_exclusive_group()
    parallel.add_argument("concurrency", nargs="?", type=int, choices=(1, 2, 3))
    parallel.add_argument("--workers", type=int, choices=(1, 2, 3))
    args = parser.parse_args()
    workers = args.workers or args.concurrency or 2
    if not __debug__:
        parser.error("R4F requires Python assertions")
    entries, manifest_hash = _inventory()
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex
    dest = ARTIFACTS_ROOT / "v71_r4f" / run_id
    dest.mkdir(parents=True, exist_ok=False)
    identity = dict(schema=SCHEMA, run_id=run_id, mode=MODE, rule="V71_R4F",
                    source_hashes=_source_hashes(), manifest_sha256=manifest_hash, resumed=False)
    _write(dest / "run_manifest.json", dict(
        **identity, input_kind="confirmed historical L0", symbols=entries,
        total=sum(entry["count"] for entry in entries), workers=workers,
    ))
    print(f"V71 R4F | confirmed historical L0 to L3 | {len(entries)} symbols | {dest}", flush=True)
    results = {}
    started = time.perf_counter()
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
        tasks = {pool.submit(worker, entry, dest, identity): entry["id"] for entry in entries}
        for task in as_completed(tasks):
            sym = tasks[task]
            try:
                results[sym] = task.result()
            except Exception:
                results[sym] = dict(ok=False, error=traceback.format_exc())
            print(sym, "OK" if results[sym]["ok"] else "INCOMPLETE", flush=True)
    ok = len(results) == len(entries) and all(r["ok"] for r in results.values())
    _write(dest / "batch_timing.json", dict(seconds=round(time.perf_counter() - started, 3), workers=workers))
    _write(dest / "round_summary.json", dict(**identity, ok=ok, results=results))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
