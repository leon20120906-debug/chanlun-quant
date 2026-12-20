from __future__ import annotations

import ipaddress
import json
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "delivery/src", ROOT / "rust_core/src"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from a_share_scanner.workbench import load_workbench_config, run_workbench_scan
from chan_recursive_engine.a_share.universe import normalize_cn_symbol
from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION

CONFIG_PATH = ROOT / "config/a_share_workbench.json"
app = FastAPI(title="股票5分钟 · 当前正式规则", version="1.0.0")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
_scan_lock = threading.Lock()
_scan_state: dict[str, Any] = {"running": False, "complete": False, "error": ""}


@app.middleware("http")
async def local_only(request: Request, call_next):
    try:
        allowed = request.client is not None and ipaddress.ip_address(request.client.host).is_loopback
    except ValueError:
        allowed = False
    if not allowed:
        return JSONResponse({"detail": "此工作台仅允许本机访问"}, status_code=403)
    if request.url.hostname not in {"127.0.0.1", "localhost", "::1"}:
        return JSONResponse({"detail": "无效的本机Host"}, status_code=403)
    if request.method == "POST" and request.headers.get("sec-fetch-site") == "cross-site":
        return JSONResponse({"detail": "不允许跨站启动扫描"}, status_code=403)
    if load_workbench_config(CONFIG_PATH).get("analysis_enabled") is False:
        return JSONResponse({"detail": "A股工作台已停用"}, status_code=410)
    return await call_next(request)


def _read(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _stock_file(symbol: str, filename: str) -> Path:
    normalized = normalize_cn_symbol(symbol)
    if not normalized:
        raise HTTPException(400, "请输入沪深股票代码")
    output = Path(load_workbench_config(CONFIG_PATH)["output_root"]).resolve()
    path = (output / "stocks" / normalized.replace(".", "_") / filename).resolve()
    if not path.is_relative_to(output):
        raise HTTPException(400, "无效路径")
    if not path.is_file():
        raise HTTPException(404, "尚无该股票的分析结果，请先扫描")
    return path


@app.get("/health")
async def health():
    return {"status": "ok", "base_level": "5M", "rule": RULE_VERSION}


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    config = load_workbench_config(CONFIG_PATH)
    return templates.TemplateResponse(request=request, name="stock_workbench.html", context={
        "rule_version": config.get("rules_version", RULE_VERSION),
        "watchlist": ", ".join(config.get("watchlist", [])),
        "scan": _read(Path(config["output_root"]) / "latest_scan.json"),
    })


@app.get("/api/scan/status")
async def scan_status():
    with _scan_lock:
        return dict(_scan_state)


@app.get("/api/scan")
async def latest_scan():
    config = load_workbench_config(CONFIG_PATH)
    return _read(Path(config["output_root"]) / "latest_scan.json")


def _execute(symbols: list[str], config: dict[str, Any], refresh: bool, mode: str) -> None:
    try:
        result = run_workbench_scan(symbols, config, refresh=refresh, mode=mode)
        with _scan_lock:
            _scan_state.update(complete=True, result=result, success_count=result["success_count"],
                               failure_count=result["failure_count"])
    except Exception as exc:
        with _scan_lock:
            _scan_state.update(error=f"{type(exc).__name__}: {exc}", complete=False)
    finally:
        with _scan_lock:
            _scan_state.update(running=False, finished_at=datetime.now().isoformat(timespec="seconds"))


@app.post("/api/scan")
async def start_scan(request: Request):
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "请求须为JSON")
    if not isinstance(body, dict):
        raise HTTPException(400, "请求须为JSON对象")
    config = load_workbench_config(CONFIG_PATH)
    symbols = body.get("symbols") or config.get("watchlist", [])
    if isinstance(symbols, str):
        symbols = symbols.replace("，", ",").replace(" ", ",").split(",")
        symbols = [s.strip() for s in symbols if s.strip()]
    if not isinstance(symbols, list) or not symbols or len(symbols) > 100:
        raise HTTPException(400, "每次请输入1至100只沪深股票；全市场扫描不会自动启动")
    normalized = []
    for symbol in symbols:
        item = normalize_cn_symbol(symbol) if isinstance(symbol, str) else ""
        if not item:
            raise HTTPException(400, "包含无效沪深股票代码")
        if item not in normalized:
            normalized.append(item)
    mode = body.get("mode", "snapshot")
    refresh = body.get("refresh", True)
    if mode not in {"snapshot", "live"} or not isinstance(refresh, bool):
        raise HTTPException(400, "mode须为snapshot/live；refresh须为布尔值")
    with _scan_lock:
        if _scan_state["running"]:
            raise HTTPException(409, "扫描正在运行")
        _scan_state.clear()
        _scan_state.update(running=True, complete=False, error="", symbols=normalized, mode=mode,
                           started_at=datetime.now().isoformat(timespec="seconds"), finished_at="")
    thread = threading.Thread(target=_execute, args=(normalized, config, refresh, mode), daemon=True)
    try:
        thread.start()
    except Exception:
        with _scan_lock:
            _scan_state.update(running=False, error="无法启动扫描线程")
        raise
    return JSONResponse({"started": True, "symbols": normalized, "mode": mode}, status_code=202)


@app.get("/api/stock/{symbol}")
async def stock_json(symbol: str):
    return _read(_stock_file(symbol, "latest.json"))


@app.get("/stock/{symbol}", response_class=HTMLResponse)
async def stock_report(symbol: str):
    return HTMLResponse(_stock_file(symbol, "report.html").read_text(encoding="utf-8"))
