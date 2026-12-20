from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

DEFAULT_MT5_FILE_REPLACE_RETRIES = 30
DEFAULT_MT5_FILE_REPLACE_RETRY_SECONDS = 0.2

def _discover_mt5_terminal_roots() -> list[Path]:
    appdata = str(os.environ.get("APPDATA") or "").strip()
    if not appdata:
        return []
    terminal_root = Path(appdata) / "MetaQuotes" / "Terminal"
    if not terminal_root.exists():
        return []
    candidates: list[tuple[float, Path]] = []
    for child in terminal_root.iterdir():
        files_dir = child / "MQL5" / "Files"
        if not files_dir.exists():
            continue
        try:
            stamp = files_dir.stat().st_mtime
        except OSError:
            stamp = 0.0
        candidates.append((stamp, child))
    if not candidates:
        return []
    return [path for _, path in sorted(candidates, key=lambda item: item[0], reverse=True)]

def resolve_mt5_files_dir(configured_value: str | Path | None) -> Path:
    configured_text = str(configured_value or "").strip()
    env_override = str(os.environ.get("MT5_FILES_DIR") or "").strip()
    if env_override:
        env_path = Path(env_override).expanduser().resolve()
        if env_path.is_dir():
            return env_path
        raise FileNotFoundError(
            f"explicit MT5_FILES_DIR is not an existing directory: {env_path}"
        )

    if configured_text and configured_text.upper() != "AUTO":
        configured_path = Path(configured_text).expanduser().resolve()
        if configured_path.is_dir():
            return configured_path
        raise FileNotFoundError(
            "explicit config['mt5_files_dir'] is not an existing directory: "
            f"{configured_path}"
        )

    discovered = _discover_mt5_terminal_roots()
    if discovered:
        return (discovered[0] / "MQL5" / "Files").resolve()

    raise FileNotFoundError(
        "MT5 Files directory not found. Set config['mt5_files_dir'], "
        "set environment variable MT5_FILES_DIR, or install/login MT5 first."
    )


def resolve_mt5_terminal_executable(configured_value: str | Path | None) -> Path | None:
    """Resolve an explicitly configured terminal executable.

    AUTO/empty retains legacy discovery plus post-initialize data-path
    verification.  A configured value is fail-closed and is passed to
    ``MetaTrader5.initialize(path=...)`` by the broker.
    """
    raw = str(configured_value or "").strip()
    if not raw or raw.upper() == "AUTO":
        return None
    path = Path(raw).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"MT5 terminal executable does not exist: {path}")
    if path.suffix.lower() != ".exe":
        raise ValueError(f"MT5 terminal executable must be an .exe file: {path}")
    return path

def _atomic_tmp_path(path: Path) -> Path:
    return path.with_name(f"{path.name}.{os.getpid()}.{time.time_ns()}.tmp")

def _replace_path_with_retry(
    src: Path,
    dst: Path,
    *,
    retries: int = DEFAULT_MT5_FILE_REPLACE_RETRIES,
    retry_seconds: float = DEFAULT_MT5_FILE_REPLACE_RETRY_SECONDS,
) -> Path:
    last_error: PermissionError | None = None
    for attempt in range(max(1, int(retries))):
        try:
            src.replace(dst)
            return dst
        except PermissionError as exc:
            last_error = exc
            if attempt + 1 >= max(1, int(retries)):
                break
            time.sleep(max(0.0, float(retry_seconds)))
    raise last_error or PermissionError(f"failed to replace {dst}")

def _write_json_atomic(path: Path, payload: Any, *, ensure_ascii: bool = False, indent: int | None = 2) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=ensure_ascii, indent=indent)
    tmp_path = _atomic_tmp_path(path)
    tmp_path.write_text(text, encoding="utf-8")
    try:
        # If Windows keeps the destination open past the bounded retry window,
        # fail this cycle and retain the previous valid file.  A direct
        # overwrite would truncate that file and violate this API's atomic
        # contract.
        _replace_path_with_retry(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    return path

def load_config(path: Path) -> dict:
    """Load one JSON config consistently for preflight and runtime.

    ``utf-8-sig`` accepts both ordinary UTF-8 and a leading BOM.  Keeping the
    parser here prevents preflight/runtime disagreement for the same file.
    """
    resolved = Path(path).expanduser().resolve()
    with resolved.open(encoding="utf-8-sig") as f:
        value = json.load(f)
    if not isinstance(value, dict):
        raise ValueError(f"config root must be a JSON object: {resolved}")
    return value
