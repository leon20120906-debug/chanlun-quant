"""Explicit first-use enrollment for a fresh Windows installation only."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import tempfile
from ctypes import wintypes
from pathlib import Path


BINDING = Path("var/a_share/state/current_l0/recipient.dpapi")
LEGACY = Path("var/a_share/state/daily_once/last_run.json")
SCHEMA = "chan9.explicit-recipient.v1"


class _Blob(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("pointer", ctypes.c_void_p)]


def _protect(data: bytes, *, decrypt: bool) -> bytes:
    # DPAPI, current user only. Never save credentials or pass them on a command line.
    lib = ctypes.WinDLL("crypt32", use_last_error=True)
    fn = lib.CryptUnprotectData if decrypt else lib.CryptProtectData
    fn.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    fn.restype = wintypes.BOOL
    buf = ctypes.create_string_buffer(data)
    inp, out = _Blob(len(data), ctypes.addressof(buf)), _Blob()
    if not fn(ctypes.byref(inp), None, None, None, None, 1, ctypes.byref(out)):
        raise RuntimeError("local_recipient_protection_failed")
    try:
        return ctypes.string_at(out.pointer, out.length)
    finally:
        ctypes.WinDLL("kernel32").LocalFree(ctypes.c_void_p(out.pointer))


def _scope(root: Path) -> str:
    return hashlib.sha256(str(root.resolve()).casefold().encode("utf8")).hexdigest()


def load_enrollment(root: Path) -> dict[str, str] | None:
    path = root / BINDING
    if not os.path.lexists(path):
        return None
    try:
        if path.resolve() != path or path.is_symlink() or path.stat().st_size > 16384:
            raise ValueError
        data = json.loads(_protect(path.read_bytes(), decrypt=True))
        if (data["schema"] != SCHEMA or data["scope"] != _scope(root)
                or not re.fullmatch(r"-?[1-9]\d*", data["chat_id"])
                or not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", data["bot_token"])):
            raise ValueError
        return data
    except Exception:
        raise RuntimeError("local_recipient_unavailable") from None


def save_enrollment(root: Path, token: str, chat_id: str) -> None:
    """Called by the interactive installer only after getMe, getChat and confirmation."""
    if os.path.lexists(root / LEGACY):
        raise RuntimeError("existing_delivery_policy")
    path = root / BINDING
    if path.resolve() != path:
        raise RuntimeError("redirected_recipient_path")
    record = dict(schema=SCHEMA, scope=_scope(root), bot_token=token, chat_id=chat_id)
    protected = _protect(json.dumps(record).encode(), decrypt=False)
    if json.loads(_protect(protected, decrypt=True)) != record:
        raise RuntimeError("local_recipient_check_failed")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(protected)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)
