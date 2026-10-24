"""Bounded, isolated BaoStock requests for the A-share daily fallback."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

_RESPONSE_ROOT = Path(__file__).resolve().parents[4] / "var/a_share/diagnostics/baostock_fallback"
FIELDS = "date,time,code,open,high,low,close,volume,amount,adjustflag"


def _write_response(path: Path, payload: Mapping[str, Any]) -> None:
    temporary = path.with_suffix(".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(dict(payload), handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _request_rows(request: Mapping[str, Any]) -> dict[str, Any]:
    import baostock as bs
    from baostock.common import contants
    from importlib.metadata import version

    result: dict[str, Any] = {"status": "FAILED", "request": dict(request),
        "endpoint": f"{contants.BAOSTOCK_SERVER_IP}:{contants.BAOSTOCK_SERVER_PORT}",
        "client_version": version("baostock"),
        "observed_at": datetime.now().astimezone().isoformat(), "raw_rows": []}
    try:
        if tuple(int(part) for part in result["client_version"].split(".")[:3]) < (0, 9, 4):
            raise RuntimeError("baostock_client_below_0.9.4: update the installed dependency")
        login = bs.login()
        if login.error_code != "0":
            raise RuntimeError(f"baostock_login:{login.error_code}:{login.error_msg}")
        query = bs.query_history_k_data_plus(code=request["symbol"], fields=FIELDS,
            start_date=request["start_date"], end_date=request["end_date"], frequency="5", adjustflag="3")
        result["fields"] = list(query.fields)
        while query.error_code == "0" and query.next():
            result["raw_rows"].append(list(query.get_row_data()))
        if query.error_code != "0":
            raise RuntimeError(f"baostock_query:{query.error_code}:{query.error_msg}")
        # ResultData has no batch adjustflag attribute.  The returned column,
        # checked on every row again by the adapter, is the response evidence.
        if "adjustflag" in result["fields"]:
            column = result["fields"].index("adjustflag")
            flags = {str(row[column]) for row in result["raw_rows"]}
            result["response_adjustflag"] = next(iter(flags)) if len(flags) == 1 else ""
        result["status"] = "SUCCEEDED"
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        try:
            bs.logout()
        except Exception:
            pass
    result["raw_sha256"] = hashlib.sha256(json.dumps(result["raw_rows"],
        ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
    return result


def fetch_baostock_response(*, symbol: str, start_dt: datetime,
                            end_dt_exclusive: datetime, timeout_seconds: int = 45) -> tuple[dict[str, Any], Path]:
    """One request, hard timeout including login/query/logout, with a receipt."""
    timeout = max(5, min(60, int(timeout_seconds)))
    clock = datetime.now()
    directory = _RESPONSE_ROOT / clock.strftime("%Y-%m-%d") / symbol.replace(".", "_")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{clock.strftime('%H%M%S_%f')}_{uuid.uuid4().hex}.json"
    request = {"symbol": symbol, "start_date": start_dt.strftime("%Y-%m-%d"),
        "end_date": (end_dt_exclusive - timedelta(days=1)).strftime("%Y-%m-%d"),
        "frequency": "5", "adjustflag": "3", "fields": FIELDS, "timeout_seconds": timeout}
    _write_response(path, {"status": "RUNNING", "request": request, "raw_rows": []})
    try:
        completed = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(path)],
            capture_output=True, timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        response = json.loads(path.read_text(encoding="utf-8"))
        if completed.returncode != 0 or response.get("status") == "RUNNING":
            response.update(status="FAILED", error=f"baostock_worker_exit:{completed.returncode}")
    except subprocess.TimeoutExpired:
        response = json.loads(path.read_text(encoding="utf-8"))
        response.update(status="FAILED", error=f"baostock_timeout_after_{timeout}s")
    except Exception as exc:
        response = json.loads(path.read_text(encoding="utf-8"))
        response.update(status="FAILED", error=f"{type(exc).__name__}: {exc}")
    _write_response(path, response)
    return response, path


if __name__ == "__main__":
    import socket
    response_path = Path(sys.argv[1])
    request_payload = json.loads(response_path.read_text(encoding="utf-8"))["request"]
    socket.setdefaulttimeout(min(15, request_payload["timeout_seconds"]))
    _write_response(response_path, _request_rows(request_payload))
