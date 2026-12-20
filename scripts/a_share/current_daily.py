"""Daily launcher and worker for the confirmed, current 5M L0 buy list."""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, time as wall_time
from pathlib import Path
from zoneinfo import ZoneInfo

CODE = Path(__file__).resolve().parents[2]
for directory in ("scripts", "delivery/src", "rust_core/src"):
    if str(CODE / directory) not in sys.path:
        sys.path.insert(0, str(CODE / directory))

from a_share.current_diagnostics import prepare_diagnostics
from a_share.daily_code_bundle import build_bundle, verify_bundle
from a_share.worker_process import _launch_via_wmi
from a_share_scanner.current_l0 import REVISION
from a_share_scanner.current_scan import run_current_scan
from a_share_scanner.production_runtime import (
    RunLock, TradingCalendar, atomic_write_json, process_identity, sha256_file,
)
from chan_recursive_engine.a_share.universe import (
    dump_universe_csv, fetch_tdx_sh_sz_universe, load_universe_csv,
)

LOCAL = ZoneInfo("Asia/Shanghai")
DAILY = Path("var/output/a_share_current_l0/daily")
INTRADAY = DAILY.parent / "intraday"
CALENDAR = Path("rust_core/config/a_share_trading_calendar_2026.json")
SHARDS = 6


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _clock():
    return datetime.now(LOCAL).replace(tzinfo=None, microsecond=0)


def _status(status, path=None):
    print(json.dumps({"status": status, "directory": str(path) if path else None}))
    return 0 if status in ("SKIPPED", "LAUNCHED", "ALREADY_STARTED") else 2


def launch(root: Path, *, intraday: bool = False) -> int:
    """Reserve the date before starting exactly one detached, identity-bound worker."""
    now = _clock()
    day = str(now.date())
    calendar = TradingCalendar(root / CALENDAR)
    if calendar.status(day) == "CLOSED":
        return _status("SKIPPED")
    if not calendar.is_open(day):
        return _status("NOT_READY")
    if intraday:
        if not wall_time(9) <= now.time() < wall_time(15):
            return _status("SKIPPED")
    elif now.hour < 16:
        return _status("NOT_READY")
    run_dir = root / (INTRADAY if intraday else DAILY) / day
    try:
        run_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        return _status("ALREADY_STARTED", run_dir)
    request = dict(trade_date=day, run_id=f"{day}-{uuid.uuid4().hex}", created_at=str(now),
                   purpose="intraday" if intraday else "daily", stock_revision=REVISION)
    stage = "snapshot"
    try:
        bundle = build_bundle(
            source_root=root, bundle_base=root / "var/a_share/runtime/current_l0_bundles",
            config_path=root / "rust_core/config/a_share_daily_scanner.json", calendar_path=root / CALENDAR,
        )
        for key in ("bundle_id", "manifest_path", "bundle_root"):
            request[key] = bundle[key]
        atomic_write_json(run_dir / "request.json", request)
        stage = "launch"
        script = "current_intraday.py" if intraday else "current_daily.py"
        worker = Path(bundle["bundle_root"]) / "scripts/a_share" / script
        created = _launch_via_wmi(
            [sys.executable, "-B", "-E", "-X", "utf8", str(worker), str(run_dir)],
            cwd=run_dir,
        )
        identity = process_identity(created["process_id"])
        if not identity.get("identity_verified") or not identity.get("alive"):
            raise RuntimeError("worker identity unknown")
        atomic_write_json(run_dir / "creation.json", dict(
            run_id=request["run_id"], identity=identity,
            request_sha256=sha256_file(run_dir / "request.json"),
        ))
        return _status("LAUNCHED", run_dir)
    except Exception as exc:
        atomic_write_json(run_dir / "launch_failure.json", dict(
            run_id=request["run_id"], stage=stage, error_type=type(exc).__name__))
        return _status("FAILED", run_dir)


def _shard(job):
    root, run_dir, number, symbols, cutoff = job
    # A stable assignment keeps a symbol's first-class evidence across trading days.
    def progress(done, total):
        atomic_write_json(run_dir / f"progress-{number}.json", {
            "completed": done, "total": total, "updated_at": str(_clock()), "pid": os.getpid()})
    data = run_current_scan(
        repo_root=root, output_dir=root / DAILY / "parts" / str(number),
        now=cutoff, symbols=symbols, universe_path=run_dir / "universe.csv",
        calendar_path=CODE / CALENDAR, progress=progress, render_watch=False, scheduled_close=True)
    if (data["expected_bar_time"] != str(cutoff) or data["offline"] or data["earlier_bar_count"]
            or data["historical_bsp_scan"] or data["base_level"] != "5M" or data["target_level"] != "L0"
            or [r["symbol"] for r in data["results"]] != symbols):
        raise ValueError("invalid_current_scan_shard")
    return data["results"]


def _combine(rows, symbols, cutoff):
    by_symbol = {r["symbol"]: r for r in rows}
    if not symbols or len(by_symbol) != len(rows) or sorted(by_symbol) != sorted(symbols):
        raise ValueError("stock_universe_coverage_mismatch")
    picks = []
    failures = 0
    for symbol in symbols:
        item = by_symbol[symbol]
        if item.get("sell_enabled"):
            raise ValueError("unexpected_sell_analysis")
        if item["status"] == "FAILED":
            if item.get("recommendation"):
                raise ValueError("failed_symbol_with_signal")
            failures += 1
            continue
        if item.get("as_of_time") != str(cutoff):
            raise ValueError("non_current_stock_snapshot")
        pick = item.get("recommendation")
        if pick is None:
            continue
        if (item["status"] != "TRIGGERED" or pick.get("side") != "buy"
                or pick.get("target_level") != "L0" or pick.get("confirmation_time") != str(cutoff)
                or pick.get("bsp_code") not in {"1B", "2B", "3B", "2B+3B"}
                or (pick.get("internal_divergence") or {}).get("confirmed") is not True
                or (pick.get("internal_divergence") or {}).get("price_extended") is not True
                or not pick.get("chart")):
            raise ValueError("unverified_current_buy")
        picks.append(dict(pick, symbol=symbol, name=item["name"]))
    if failures == len(symbols):
        raise ValueError("no_successful_stocks")
    return dict(schema_version="a_share_current_l0_scan_v1", expected_bar_time=str(cutoff),
                generated_at=str(_clock()), base_level="5M", target_level="L0",
                offline=False, historical_bsp_scan=False, earlier_bar_count=0,
                symbol_count=len(symbols), success_count=len(symbols)-failures, failure_count=failures,
                no_signal_count=len(symbols)-failures-len(picks), recommendations=picks,
                results=[by_symbol[s] for s in symbols])


def _scan(root, run_dir, day):
    from a_share_scanner.current_watch import write_current_watch
    from a_share.current_intraday import write_priority
    path = dump_universe_csv(fetch_tdx_sh_sz_universe(), run_dir / "universe.csv")
    symbols = [s.symbol for s in load_universe_csv(path)]
    if not all(any(s.startswith(prefix) for s in symbols) for prefix in ("sh.", "sz.")):
        raise ValueError("missing_exchange")
    cutoff = datetime.fromisoformat(day + " 15:00:00")
    buckets = [[] for _ in range(SHARDS)]
    for symbol in symbols:
        buckets[int(symbol[-6:]) % SHARDS].append(symbol)
    jobs = [(root, run_dir, i, items, cutoff) for i, items in enumerate(buckets) if items]
    with ProcessPoolExecutor(max_workers=len(jobs)) as pool:
        rows = [item for part in pool.map(_shard, jobs) for item in part]
    payload = _combine(rows, symbols, cutoff)
    atomic_write_json(run_dir / "scan.json", payload)
    write_current_watch(payload, run_dir)
    write_priority(root, payload)
    # Make the verified stock list available for manual scans, without replacing
    # the older scanner's archived daily stock pool.
    current_pool = root / DAILY / "current_universe.csv"
    temporary = run_dir / "pool.tmp"
    temporary.write_bytes(path.read_bytes())
    os.replace(temporary, current_pool)
    return payload


def _authorize(run_dir, request):
    # Require the launcher's verified Windows process ID and creation marker.
    deadline = time.monotonic() + 90
    while not (run_dir / "creation.json").is_file():
        if time.monotonic() > deadline or (run_dir / "launch_failure.json").exists():
            raise RuntimeError("worker not authorized")
        time.sleep(0.25)
    origin = _read(run_dir / "creation.json")
    own = process_identity(os.getpid())
    if (origin["run_id"] != request["run_id"] or not own.get("identity_verified")
            or origin["request_sha256"] != sha256_file(run_dir / "request.json")
            or origin["identity"]["pid"] != os.getpid()
            or origin["identity"]["process_start_marker"] != own["process_start_marker"]):
        raise RuntimeError("worker identity mismatch")
    return own


def worker(run_dir: Path) -> int:
    request = _read(run_dir / "request.json")
    day, run_id = request["trade_date"], request["run_id"]
    identity = _authorize(run_dir, request)
    result = dict(status="RUNNING", trade_date=day, run_id=run_id, worker=identity, stock_revision=REVISION,
                  started_at=str(_clock()), bundle_id=request["bundle_id"])
    receipt = run_dir / "run_receipt.json"

    def record(stage):
        result.update(stage=stage, updated_at=str(_clock()))
        atomic_write_json(receipt, result)

    try:
        record("verify_bundle")
        bundle = verify_bundle(CODE, request["manifest_path"], expected_id=request["bundle_id"])
        root = Path(bundle["source_origin"]).resolve()
        if (request.get("stock_revision") != REVISION or request.get("purpose") != "daily"
                or run_dir != root / DAILY / day or str(CODE) != request["bundle_root"]
                or day != str(_clock().date()) or _clock().hour < 16):
            raise RuntimeError("invalid daily launch context")
        TradingCalendar(CODE / CALENDAR).require_open(day)
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        prepare_diagnostics(run_dir)
        from a_share_scanner.current_report import render_current
        from a_share_scanner.current_delivery import deliver_current, verify_current_receipts

        with RunLock(root / DAILY / ".scheduled.lock"):
            record("scan")
            payload = _scan(root, run_dir, day)
            result.update({k: payload[k] for k in ("symbol_count", "success_count", "failure_count")})
            result["buy_count"] = len(payload["recommendations"])
            result["scan_sha256"] = sha256_file(run_dir / "scan.json")
            result["universe_sha256"] = sha256_file(run_dir / "universe.csv")
            record("render")
            body, chart = render_current(payload=payload, run_dir=run_dir, trade_date=day)
            result["html_sha256"] = sha256_file(chart)
            verify_bundle(CODE, request["manifest_path"], expected_id=request["bundle_id"])
            if str(_clock().date()) != day:
                raise RuntimeError("report no longer current")
            record("delivery")
            result["delivery"] = deliver_current(
                root=root, run_dir=run_dir, trade_date=day, run_id=run_id, body=body, chart_path=chart)
            if not all(result["delivery"].get(k) in {"SENT", "ALREADY_SENT"}
                       for k in ("status", "body_status", "chart_status")):
                raise RuntimeError("unverified_delivery")
            result["verification"] = verify_current_receipts(root=root, run_dir=run_dir, run_id=run_id)
            result["status"] = "SUCCEEDED"
            record("complete")
        return 0
    except Exception as exc:
        # Transport exceptions can embed private URLs. Receipts expose the
        # affected phase and type only, and never authorize another attempt.
        result.update(status="DELIVERY_UNCERTAIN" if result["stage"] == "delivery" else "FAILED",
                      error_type=type(exc).__name__)
        record(result["stage"])
        return 2


def verify_only(run_dir: Path) -> dict:
    """Read-only follow-up after a detached job. This path cannot start a scan."""
    request = _read(run_dir / "request.json")
    receipt = _read(run_dir / "run_receipt.json")
    creation = _read(run_dir / "creation.json")
    bundle = verify_bundle(CODE, request["manifest_path"], expected_id=request["bundle_id"])
    root = Path(bundle["source_origin"]).resolve()
    if (request.get("stock_revision") != REVISION or receipt.get("stock_revision") != REVISION
            or run_dir != root / DAILY / request["trade_date"] or receipt["status"] != "SUCCEEDED"
            or receipt["bundle_id"] != request["bundle_id"] or receipt["run_id"] != request["run_id"]
            or creation["run_id"] != request["run_id"] or receipt["trade_date"] != request["trade_date"]
            or creation["request_sha256"] != sha256_file(run_dir / "request.json")
            or any(creation["identity"][k] != receipt["worker"][k] for k in ("pid", "process_start_marker"))
            or receipt["scan_sha256"] != sha256_file(run_dir / "scan.json")
            or receipt["universe_sha256"] != sha256_file(run_dir / "universe.csv")
            or receipt["html_sha256"] != sha256_file(run_dir / "daily_buy_charts.html")):
        raise RuntimeError("scheduled_receipt_mismatch")
    from a_share_scanner.current_delivery import verify_current_receipts
    checked = verify_current_receipts(root=root, run_dir=run_dir, run_id=request["run_id"])
    if checked != receipt["verification"]:
        raise RuntimeError("delivery_verification_mismatch")
    return checked


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--verify-only":
        print(json.dumps(verify_only(Path(sys.argv[2]).resolve()), ensure_ascii=False))
    elif len(sys.argv) == 2 and not sys.argv[1].startswith("-"):
        raise SystemExit(worker(Path(sys.argv[1]).resolve()))
    else:
        raise SystemExit(2)
