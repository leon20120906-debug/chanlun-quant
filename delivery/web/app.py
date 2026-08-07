from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

# ---------------------------------------------------------------------------
# Project root & path setup
# ---------------------------------------------------------------------------
_WEB_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _WEB_DIR.parent
_SRC_DIR = _PROJECT_ROOT / "src"

# Ensure src/ is on sys.path so we can import chan_recursive_engine
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

# ---------------------------------------------------------------------------
# Output directory (where batch_runner / CLI writes results)
# ---------------------------------------------------------------------------
OUTPUT_DIR = _PROJECT_ROOT / "output" / "a_share_daily"
CONFIG_PATH = _PROJECT_ROOT / "config" / "a_share_daily_recommendation.json"

# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------
app = FastAPI(title="Chan Trading Dashboard", version="0.3.0")

# Static files
app.mount("/static", StaticFiles(directory=str(_WEB_DIR / "static")), name="static")

# Jinja2 templates
templates = Jinja2Templates(directory=str(_WEB_DIR / "templates"))

# ---------------------------------------------------------------------------
# Scan state (simple in-memory, no DB)
# ---------------------------------------------------------------------------
_scan_state: dict[str, Any] = {
    "running": False,
    "started_at": "",
    "finished_at": "",
    "complete": False,
    "error": "",
    "candidate_count": 0,
}
_scan_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Helpers: read output files
# ---------------------------------------------------------------------------
def _find_scan_dates() -> list[str]:
    """Return sorted list of date subdirectories under output dir (newest first)."""
    if not OUTPUT_DIR.exists():
        return []
    dirs = sorted(
        [d.name for d in OUTPUT_DIR.iterdir() if d.is_dir()],
        reverse=True,
    )
    return dirs


def _latest_scan_dir() -> Path | None:
    """Return the latest date subdirectory, or None."""
    dates = _find_scan_dates()
    if not dates:
        return None
    return OUTPUT_DIR / dates[0]


def _scan_dir_for_date(date_str: str) -> Path | None:
    """Return the Path for a specific date, if it exists."""
    p = OUTPUT_DIR / date_str
    return p if p.is_dir() else None


def _load_json(path: Path) -> dict[str, Any]:
    """Load a JSON file, returning empty dict on any failure."""
    try:
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _load_scan_data(scan_dir: Path) -> dict[str, Any]:
    """Load scan summary + candidates from a scan output directory."""
    summary = _load_json(scan_dir / "scan_summary.json")
    candidates_json = _load_json(scan_dir / "daily_candidates.json")
    return {
        "summary": summary.get("summary", {}),
        "candidates": candidates_json.get("candidates", []),
        "results": candidates_json.get("results", []),
        "generated_at": candidates_json.get("generated_at", summary.get("generated_at", "")),
        "scan_date": scan_dir.name,
    }


def _collect_all_scan_dates_info() -> list[dict[str, Any]]:
    """Build a lightweight list of all scan dates with counts."""
    result: list[dict[str, Any]] = []
    for date in _find_scan_dates():
        scan_dir = OUTPUT_DIR / date
        summary = _load_json(scan_dir / "scan_summary.json")
        result.append({
            "date": date,
            "candidate_count": summary.get("selected_candidate_count", 0),
        })
    return result


def _compute_win_rate(data: dict[str, Any]) -> Optional[str]:
    """Placeholder — backtest win-rate would be computed from historical results."""
    # For now, return None to show "--"
    return None


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, date: Optional[str] = None):
    """Main dashboard page."""
    scan_dir: Optional[Path] = None

    if date:
        scan_dir = _scan_dir_for_date(date)

    if scan_dir is None:
        scan_dir = _latest_scan_dir()

    candidates: list[dict[str, Any]] = []
    summary: dict[str, Any] = {}
    scan_date: str = ""
    backtest: dict[str, Any] | None = None

    if scan_dir is not None:
        data = _load_scan_data(scan_dir)
        candidates = data["candidates"]
        summary = data["summary"]
        scan_date = data["scan_date"]
        # Backtest data placeholder - would come from a separate backtest output
        # For now we leave it None

    # Collect all scan dates for history
    scans_info = _collect_all_scan_dates_info()
    scan_dates = [s["date"] for s in scans_info]
    scan_counts = {s["date"]: s["candidate_count"] for s in scans_info}

    win_rate = _compute_win_rate(summary)

    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "candidates": candidates,
            "summary": summary,
            "scan_date": scan_date,
            "scan_dates": scan_dates,
            "scan_counts": scan_counts,
            "backtest": backtest,
            "win_rate": win_rate,
        },
    )


@app.get("/api/recommendations")
async def get_recommendations(date: Optional[str] = None):
    """Get daily buy recommendations as JSON."""
    scan_dir: Path | None = None

    if date:
        scan_dir = _scan_dir_for_date(date)

    if scan_dir is None:
        scan_dir = _latest_scan_dir()

    if scan_dir is None:
        return JSONResponse({
            "candidates": [],
            "summary": {},
            "scan_date": "",
            "message": "No scan data available. Run a scan first.",
        })

    data = _load_scan_data(scan_dir)
    return JSONResponse({
        "candidates": data["candidates"],
        "summary": data["summary"],
        "scan_date": data["scan_date"],
        "generated_at": data["generated_at"],
    })


@app.get("/api/backtest")
async def get_backtest_results():
    """Get backtest performance summary (placeholder)."""
    # Backtest data would come from a dedicated backtest output directory
    # For now, return empty
    return JSONResponse({
        "available": False,
        "message": "Backtest data not yet available. Run historical backtests to populate.",
        "trades": [],
        "win_rate": None,
        "total_return": None,
    })


@app.get("/api/stock/{symbol}")
async def get_stock_detail(symbol: str):
    """Get detailed analysis for a single stock from latest scan data."""
    scan_dir = _latest_scan_dir()
    if scan_dir is None:
        return JSONResponse({
            "symbol": symbol,
            "found": False,
            "message": "No scan data available.",
        })

    candidates_json = _load_json(scan_dir / "daily_candidates.json")

    # Search in candidates
    candidate: dict[str, Any] | None = None
    for c in candidates_json.get("candidates", []):
        if c.get("symbol", "").upper() == symbol.upper():
            candidate = c
            break

    if candidate is not None:
        return JSONResponse({
            "symbol": candidate["symbol"],
            "found": True,
            "candidate": candidate,
        })

    # Search in results for non-ok entries
    for r in candidates_json.get("results", []):
        if r.get("symbol", "").upper() == symbol.upper():
            return JSONResponse({
                "symbol": r["symbol"],
                "found": True,
                "scan_ok": r.get("ok", False),
                "reason": r.get("reason", ""),
                "diagnostics": r.get("diagnostics", {}),
            })

    return JSONResponse({
        "symbol": symbol,
        "found": False,
        "message": f"Symbol {symbol} not found in latest scan results.",
    })


@app.get("/api/scan/status")
async def scan_status():
    """Check if a scan is currently running."""
    global _scan_state
    with _scan_lock:
        return JSONResponse(dict(_scan_state))


@app.post("/api/scan")
async def trigger_scan(symbols: Optional[str] = None):
    """Trigger an async scan using the batch_runner."""
    global _scan_state

    with _scan_lock:
        if _scan_state["running"]:
            return JSONResponse({
                "status": "scan_already_running",
                "message": "A scan is already in progress.",
            })

        _scan_state = {
            "running": True,
            "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": "",
            "complete": False,
            "error": "",
            "candidate_count": 0,
        }

    def _run():
        """Background scan runner."""
        global _scan_state
        try:
            from chan_recursive_engine.a_share.batch_runner import run_daily_scan
            from chan_recursive_engine.a_share.models import StockMeta
            from chan_recursive_engine.a_share.report import write_daily_reports
            from chan_recursive_engine.a_share.universe import fetch_sh_sz_universe

            # Load config
            config = {}
            if CONFIG_PATH.exists():
                config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

            # Resolve stocks
            if symbols:
                stock_list = [StockMeta(symbol=s.strip()) for s in symbols.split(",") if s.strip()]
            else:
                try:
                    stock_list = fetch_sh_sz_universe()
                except Exception:
                    # Fallback: try loading from sample CSV
                    sample_csv = _PROJECT_ROOT / "config" / "a_share_sample_universe.csv"
                    if sample_csv.exists():
                        from chan_recursive_engine.a_share.universe import load_universe_csv
                        stock_list = load_universe_csv(sample_csv)
                    else:
                        raise RuntimeError("No universe available. Provide --symbols or ensure universe CSV exists.")

            output_dir = str(config.get("output_dir") or str(OUTPUT_DIR))
            trade_date = str(config.get("end_date") or datetime.now().strftime("%Y-%m-%d"))
            config_dir = str(OUTPUT_DIR).replace("output/a_share_daily", "")

            # Ensure cache_root is absolute
            cache_root = config.get("cache_root", "data/a_share/kline_cache")
            if not Path(cache_root).is_absolute():
                cache_root = str(_PROJECT_ROOT / cache_root)
            config["cache_root"] = cache_root
            config["output_dir"] = output_dir
            config["refresh"] = False  # Don't re-fetch in web context; use existing cache

            result = run_daily_scan(stocks=stock_list, config=config)
            write_daily_reports(
                candidates=list(result["candidates"]),
                results=list(result["results"]),
                output_dir=output_dir,
                trade_date=trade_date,
                meta={
                    "source": "web_dashboard",
                    "stock_count": int(result["stock_count"]),
                    "success_count": int(result["success_count"]),
                    "failure_count": int(result["failure_count"]),
                },
            )

            with _scan_lock:
                _scan_state = {
                    "running": False,
                    "started_at": _scan_state["started_at"],
                    "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "complete": True,
                    "error": "",
                    "candidate_count": int(result["candidate_count"]),
                }

        except Exception as exc:
            with _scan_lock:
                _scan_state = {
                    "running": False,
                    "started_at": _scan_state["started_at"],
                    "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "complete": True,
                    "error": str(exc),
                    "candidate_count": 0,
                }

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()

    return JSONResponse({
        "status": "scan_started",
        "message": "Scan started in background. Poll /api/scan/status for progress.",
    })


@app.get("/api/history")
async def get_scan_history():
    """Return list of all past scan dates with summary counts."""
    scans = _collect_all_scan_dates_info()
    return JSONResponse({"scans": scans})


@app.get("/health")
async def health():
    """Health check endpoint."""
    return JSONResponse({
        "status": "ok",
        "project_root": str(_PROJECT_ROOT),
        "output_dir": str(OUTPUT_DIR),
        "output_dir_exists": OUTPUT_DIR.exists(),
    })
