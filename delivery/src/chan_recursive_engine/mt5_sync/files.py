from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import (
    DEFAULT_MT5_COPY_REPLACE_RETRIES,
    DEFAULT_MT5_COPY_REPLACE_RETRY_SECONDS,
    DEFAULT_MT5_FILE_REPLACE_RETRIES,
    DEFAULT_MT5_FILE_REPLACE_RETRY_SECONDS,
)

MT5_COPY_WARNINGS: list[dict[str, Any]] = []


def discover_mt5_terminal_roots() -> list[Path]:
    roots: list[Path] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        terminal_root = Path(appdata) / "MetaQuotes" / "Terminal"
        if terminal_root.exists():
            roots.extend([item for item in terminal_root.iterdir() if item.is_dir()])
    return roots


def resolve_mt5_files_dir(configured_value: str | Path | None) -> Path:
    text = str(configured_value or "AUTO").strip()
    if text and text.upper() != "AUTO":
        return Path(text)
    for root in discover_mt5_terminal_roots():
        candidate = root / "MQL5" / "Files"
        if candidate.exists():
            return candidate
    raise RuntimeError("unable to resolve MT5 MQL5\\Files directory; set mt5_files_dir explicitly")


def replace_path_with_retry(src: Path, dst: Path, *, retries: int = DEFAULT_MT5_FILE_REPLACE_RETRIES, retry_seconds: float = DEFAULT_MT5_FILE_REPLACE_RETRY_SECONDS) -> None:
    last_error: Exception | None = None
    for _ in range(max(1, int(retries))):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            last_error = exc
            time.sleep(max(0.0, float(retry_seconds)))
    if last_error is not None:
        raise last_error


def atomic_tmp_path(path: Path) -> Path:
    return path.with_name(f".{path.name}.{os.getpid()}.{int(time.time() * 1000)}.tmp")


def write_json_atomic(path: Path, payload: Any, *, ensure_ascii: bool = False, indent: int = 2) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = atomic_tmp_path(path)
    tmp_path.write_text(json.dumps(payload, ensure_ascii=ensure_ascii, indent=indent), encoding="utf-8")
    replace_path_with_retry(tmp_path, path)
    return path


def record_mt5_copy_warning(*, src: Path, dst: Path, pending_path: Path | None, error: Exception) -> None:
    MT5_COPY_WARNINGS.append({"src": str(src), "dst": str(dst), "pending_path": str(pending_path or ""), "error": str(error), "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})


def preserve_pending_mt5_copy(tmp_path: Path, dst: Path) -> Path | None:
    if not tmp_path.exists():
        return None
    pending_path = dst.with_name(f"{dst.name}.pending_{int(time.time())}")
    shutil.copy2(tmp_path, pending_path)
    return pending_path


def copy_file_atomic(src: Path, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = atomic_tmp_path(dst)
    shutil.copy2(src, tmp_path)
    try:
        replace_path_with_retry(tmp_path, dst, retries=DEFAULT_MT5_COPY_REPLACE_RETRIES, retry_seconds=DEFAULT_MT5_COPY_REPLACE_RETRY_SECONDS)
    except OSError as exc:
        pending_path = preserve_pending_mt5_copy(tmp_path, dst)
        record_mt5_copy_warning(src=src, dst=dst, pending_path=pending_path, error=exc)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
    return dst


def load_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"expected JSON object payload: {path}")
    return payload


def load_payload_segments(path: Path) -> list[dict[str, Any]]:
    payload = load_json_if_exists(path)
    if payload is None:
        return []
    segments = payload.get("segments")
    if not isinstance(segments, list):
        data = payload.get("data")
        if isinstance(data, dict):
            segments = data.get("segments")
        elif isinstance(payload.get("layers"), list) and payload["layers"]:
            first_layer = payload["layers"][0]
            if isinstance(first_layer, dict):
                data = first_layer.get("data")
                segments = data.get("segments") if isinstance(data, dict) else None
            else:
                segments = None
        else:
            segments = None
    if not isinstance(segments, list):
        return []
    return [dict(item) for item in segments if isinstance(item, dict)]


def cleanup_existing_chunk_files(chunks_dir: Path, stub: str) -> None:
    if not chunks_dir.exists():
        return
    for path in chunks_dir.glob(f"{stub}_chunk_*.json"):
        try:
            path.unlink()
        except FileNotFoundError:
            continue
