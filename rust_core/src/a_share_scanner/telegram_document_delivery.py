from __future__ import annotations

"""Durable Telegram delivery for one daily A-share HTML chart book.

The upload is exact-once by construction: an intent is persisted before the
provider call, and an unresolved intent is never submitted again.  Provider
acknowledgements and successful download verification are covered by an HMAC
derived from the live bot token; credentials and provider URLs are never
persisted.
"""

import ctypes
import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request
import uuid
import zipfile
from ctypes import wintypes
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Mapping

from chan_recursive_engine.notify.telegram import TelegramClient

from .production_runtime import (
    LockHeldError,
    RunLock,
    atomic_write_json as _runtime_atomic_write_json,
    iso_now,
)
from .telegram_delivery import (
    derive_receipt_hmac_key,
    receipt_hmac_key_id,
    sign_receipt_envelope,
    verify_receipt_signature,
)


DOCUMENT_KIND = "a_share_daily_buy_charts_html"
DOCUMENT_RECEIPT_SCHEMA = "telegram_document_receipt_v1"
DOCUMENT_STATE_SCHEMA = "telegram_document_delivery_state_v1"
DIRECT_HTML_LIMIT = 19_000_000
TELEGRAM_UPLOAD_LIMIT = 50_000_000
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str,
                         headers: Any, newurl: str) -> None:
        return None


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _chat_hash(chat_id: Any) -> str:
    return _sha256(str(chat_id).encode("utf-8"))


def _delivery_key(*, trade_date: str, chat_hash: str,
                  original_sha256: str) -> str:
    identity = {
        "trade_date": trade_date,
        "chat_hash": chat_hash,
        "original_sha256": original_sha256,
        "kind": DOCUMENT_KIND,
    }
    encoded = json.dumps(
        identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return _sha256(encoded)


def _paths(state_root: Path, trade_date: str, delivery_key: str,
           chat_hash: str) -> dict[str, Path]:
    date_root = Path(state_root) / "telegram_documents" / trade_date
    payload_root = date_root / "payload" / delivery_key[:24]
    lock_name = _sha256(f"{chat_hash}:{DOCUMENT_KIND}".encode("utf-8"))[:24]
    return {
        "date_root": date_root,
        "state": date_root / f"{delivery_key}.json",
        "receipt": date_root / f"{delivery_key}.receipt.json",
        "payload_root": payload_root,
        "lock": date_root / f"{lock_name}.lock",
    }


def _io_path(path: Path) -> str:
    """Return an extended absolute Windows path without changing persistence."""

    absolute = str(path.resolve())
    if os.name != "nt" or absolute.startswith("\\\\?\\"):
        return absolute
    if absolute.startswith("\\\\"):
        return "\\\\?\\UNC\\" + absolute[2:]
    return "\\\\?\\" + absolute


def _shared_read_bytes(path: Path) -> bytes:
    """Read an atomically replaced file without denying replace/delete."""

    if os.name != "nt":
        return path.read_bytes()
    import msvcrt

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    handle = kernel32.CreateFileW(
        _io_path(path),
        0x80000000,
        0x00000001 | 0x00000002 | 0x00000004,
        None,
        3,
        0x80,
        None,
    )
    if handle in (None, ctypes.c_void_p(-1).value):
        error = int(ctypes.get_last_error())
        if error in (2, 3):
            raise FileNotFoundError(error, os.strerror(error), str(path))
        raise OSError(error, os.strerror(error), str(path))
    descriptor = msvcrt.open_osfhandle(int(handle), os.O_RDONLY)
    with os.fdopen(descriptor, "rb", closefd=True) as stream:
        return stream.read()


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(_shared_read_bytes(path).decode("utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError("JSON root is not an object")
    return dict(payload)


def _read_json_if_present(path: Path) -> dict[str, Any] | None:
    try:
        return _read_json(path)
    except FileNotFoundError:
        return None


def _atomic_write_bytes(path: Path, value: bytes) -> None:
    os.makedirs(_io_path(path.parent), exist_ok=True)
    temporary = path.parent / f".tmp.{uuid.uuid4().hex}"
    try:
        with open(_io_path(temporary), "wb") as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(_io_path(temporary), _io_path(path))
    finally:
        try:
            os.unlink(_io_path(temporary))
        except FileNotFoundError:
            pass


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    """Use the shared writer unless its derived temp name exceeds MAX_PATH."""

    runtime_temp_length = len(str(path.resolve())) + len(path.name) + 40
    if os.name != "nt" or runtime_temp_length < 248:
        _runtime_atomic_write_json(path, payload)
        return
    value = json.dumps(
        dict(payload), ensure_ascii=False, indent=2, sort_keys=True
    ).encode("utf-8")
    _atomic_write_bytes(path, value)


def _stable_html_bytes(path: Path, expected_sha256: str) -> bytes:
    before = path.stat()
    value = path.read_bytes()
    after = path.stat()
    if (
        before.st_size != after.st_size
        or before.st_mtime_ns != after.st_mtime_ns
        or len(value) != after.st_size
    ):
        raise ValueError("source_changed_during_read")
    if _sha256(value) != expected_sha256:
        raise ValueError("source_sha256_mismatch")
    return value


def _deterministic_zip(filename: str, value: bytes) -> bytes:
    output = BytesIO()
    info = zipfile.ZipInfo(filename=filename, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o600 << 16
    info.flag_bits |= 0x800
    with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=9) as archive:
        archive.writestr(info, value)
    return output.getvalue()


def _base_result(*, status: str, paths: Mapping[str, Path],
                 delivery_key: str, original_sha256: str,
                 state: Mapping[str, Any] | None = None,
                 reason: str = "", stage: str = "",
                 error_type: str = "") -> dict[str, Any]:
    current = dict(state or {})
    result: dict[str, Any] = {
        "status": status,
        "delivery_key": delivery_key,
        "receipt_path": str(paths["receipt"]),
        "state_path": str(paths["state"]),
        "message_id": current.get("message_id"),
        "filename": current.get("filename"),
        "size": current.get("size"),
        "original_sha256": original_sha256,
        "uploaded_sha256": current.get("uploaded_sha256"),
    }
    if reason:
        result["reason"] = reason
    if stage:
        result["stage"] = stage
    if error_type:
        result["error_type"] = error_type
    return result


def _caption(trade_date: str) -> str:
    return f"沪深A股买点HTML图册 {trade_date}｜预测与正式确认分列"


def _signed_receipt(envelope: Mapping[str, Any], key: bytes) -> dict[str, Any]:
    return {
        "schema": DOCUMENT_RECEIPT_SCHEMA,
        "envelope": dict(envelope),
        "hmac_key_id": receipt_hmac_key_id(key),
        "signature": sign_receipt_envelope(envelope, key),
    }


def _sent_receipt(receipt: Mapping[str, Any], *, key: bytes,
                  verification: Mapping[str, Any]) -> dict[str, Any]:
    envelope = dict(receipt["envelope"])
    envelope.update(
        delivery_status="SENT",
        downloaded_sha256=str(verification["downloaded_sha256"]),
        downloaded_size=int(verification["downloaded_size"]),
        verified_at=iso_now(),
    )
    return _signed_receipt(envelope, key)


def _validate_ack(response: Mapping[str, Any], *, client: TelegramClient,
                  filename: str, size: int, caption: str) -> dict[str, Any]:
    if response.get("ok") is not True or not isinstance(response.get("result"), Mapping):
        raise ValueError("invalid_provider_response")
    result = response["result"]
    document = result.get("document")
    chat = result.get("chat")
    if not isinstance(document, Mapping) or not isinstance(chat, Mapping):
        raise ValueError("missing_document_ack")
    message_id = result.get("message_id")
    if not isinstance(message_id, int) or isinstance(message_id, bool) or message_id <= 0:
        raise ValueError("invalid_message_id")
    if str(chat.get("id")) != str(client.chat_id):
        raise ValueError("provider_chat_mismatch")
    if str(document.get("file_name") or "") != filename:
        raise ValueError("provider_filename_mismatch")
    if document.get("file_size") != size:
        raise ValueError("provider_size_mismatch")
    if str(result.get("caption") or "") != caption:
        raise ValueError("provider_caption_mismatch")
    file_id = str(document.get("file_id") or "")
    file_unique_id = str(document.get("file_unique_id") or "")
    if not file_id or not file_unique_id:
        raise ValueError("provider_file_identity_missing")
    return {
        "message_id": message_id,
        "file_id": file_id,
        "file_unique_id": file_unique_id,
    }


def _safe_file_path(value: Any) -> str:
    raw = str(value or "")
    parsed = urllib.parse.urlsplit(raw)
    path = PurePosixPath(raw)
    if (
        not raw
        or "\\" in raw
        or parsed.scheme
        or parsed.netloc
        or path.is_absolute()
        or ".." in path.parts
        or "." in path.parts
    ):
        raise ValueError("unsafe_provider_file_path")
    return path.as_posix()


def _download_stream(client: TelegramClient, file_path: str) -> BinaryIO | bytes:
    custom = getattr(client, "download_file", None)
    if callable(custom):
        return custom(file_path)
    encoded_path = "/".join(
        urllib.parse.quote(part, safe="") for part in PurePosixPath(file_path).parts
    )
    request = urllib.request.Request(
        f"https://api.telegram.org/file/bot{client.bot_token}/{encoded_path}",
        method="GET",
    )
    opener = urllib.request.build_opener(_NoRedirect())
    return opener.open(request, timeout=int(client.timeout))


def _hash_download(client: TelegramClient, file_path: str) -> tuple[int, str]:
    source = _download_stream(client, file_path)
    if isinstance(source, (bytes, bytearray, memoryview)):
        value = bytes(source)
        return len(value), _sha256(value)
    digest = hashlib.sha256()
    size = 0
    with source:
        while True:
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > TELEGRAM_UPLOAD_LIMIT:
                raise ValueError("download_exceeds_hard_limit")
            digest.update(chunk)
    return size, digest.hexdigest()


def verify_document_receipt(
    receipt: Mapping[str, Any], *, client: TelegramClient, download: bool = True
) -> dict[str, Any]:
    """Verify one signed receipt and, optionally, Telegram's stored bytes."""

    try:
        if receipt.get("schema") != DOCUMENT_RECEIPT_SCHEMA:
            raise ValueError("receipt_schema_mismatch")
        envelope = receipt.get("envelope")
        if not isinstance(envelope, Mapping):
            raise ValueError("receipt_envelope_missing")
        key = derive_receipt_hmac_key(client.bot_token)
        if receipt.get("hmac_key_id") != receipt_hmac_key_id(key):
            raise ValueError("receipt_key_mismatch")
        if not verify_receipt_signature(envelope, receipt.get("signature"), key):
            raise ValueError("receipt_signature_mismatch")
        if envelope.get("schema") != DOCUMENT_RECEIPT_SCHEMA:
            raise ValueError("envelope_schema_mismatch")
        if envelope.get("kind") != DOCUMENT_KIND:
            raise ValueError("receipt_kind_mismatch")
        if envelope.get("chat_hash") != _chat_hash(client.chat_id):
            raise ValueError("receipt_chat_mismatch")
        receipt_status = str(envelope.get("delivery_status") or "")
        if receipt_status not in {"ACKNOWLEDGED", "SENT"}:
            raise ValueError("receipt_status_invalid")
        original_sha = str(envelope.get("original_sha256") or "")
        delivery_key = str(envelope.get("delivery_key") or "")
        message_id = envelope.get("message_id")
        if (
            not _SHA256_RE.fullmatch(original_sha)
            or not _SHA256_RE.fullmatch(delivery_key)
            or not isinstance(message_id, int)
            or isinstance(message_id, bool)
            or message_id <= 0
            or not str(envelope.get("file_id") or "")
            or not str(envelope.get("file_unique_id") or "")
        ):
            raise ValueError("receipt_identity_invalid")
        expected_size = envelope.get("uploaded_size")
        expected_sha = str(envelope.get("uploaded_sha256") or "")
        if (
            not isinstance(expected_size, int)
            or isinstance(expected_size, bool)
            or expected_size < 1
            or not _SHA256_RE.fullmatch(expected_sha)
        ):
            raise ValueError("receipt_artifact_identity_invalid")
        result = {
            "status": "VERIFIED",
            "receipt_status": receipt_status,
            "delivery_key": delivery_key,
            "message_id": message_id,
            "filename": envelope.get("uploaded_filename"),
            "size": expected_size,
            "original_sha256": original_sha,
            "uploaded_sha256": expected_sha,
            "download_verified": False,
        }
        if receipt_status == "SENT" and (
            envelope.get("downloaded_size") != expected_size
            or envelope.get("downloaded_sha256") != expected_sha
        ):
            raise ValueError("sent_receipt_download_identity_mismatch")
        if not download:
            return result

        last_error_type = "DocumentDownloadError"
        for attempt in range(3):
            try:
                response = client._request_json(
                    "getFile", {"file_id": str(envelope.get("file_id") or "")}
                )
                provider_file = response.get("result")
                if response.get("ok") is not True or not isinstance(provider_file, Mapping):
                    raise ValueError("get_file_response_invalid")
                if str(provider_file.get("file_id") or "") != str(envelope.get("file_id") or ""):
                    raise ValueError("download_file_id_mismatch")
                if str(provider_file.get("file_unique_id") or "") != str(
                    envelope.get("file_unique_id") or ""
                ):
                    raise ValueError("download_unique_id_mismatch")
                if provider_file.get("file_size") != expected_size:
                    raise ValueError("download_declared_size_mismatch")
                file_path = _safe_file_path(provider_file.get("file_path"))
                downloaded_size, downloaded_sha = _hash_download(client, file_path)
                if downloaded_size != expected_size:
                    raise ValueError("download_size_mismatch")
                if downloaded_sha != expected_sha:
                    raise ValueError("download_sha256_mismatch")
                result["download_verified"] = True
                result["downloaded_size"] = downloaded_size
                result["downloaded_sha256"] = downloaded_sha
                return result
            except Exception as exc:  # provider reads are safe to retry
                last_error_type = type(exc).__name__
                if attempt < 2:
                    time.sleep(0.05 * (attempt + 1))
        result.update(
            status="UNCERTAIN",
            stage="download_verification",
            reason="provider_document_not_verified",
            error_type=last_error_type,
        )
        return result
    except Exception as exc:
        return {
            "status": "UNCERTAIN",
            "stage": "receipt_verification",
            "reason": "signed_receipt_not_verified",
            "error_type": type(exc).__name__,
        }


def _find_barrier(paths: Mapping[str, Path], *, chat_hash: str,
                  current_key: str) -> dict[str, Any] | None:
    try:
        candidates = paths["date_root"].glob("*.json")
    except OSError:
        return {"status": "UNCERTAIN", "delivery_key": "", "reason": "state_scan_failed"}
    for path in candidates:
        if path.name.endswith(".receipt.json") or path == paths["state"]:
            continue
        try:
            state = _read_json(path)
        except (OSError, ValueError, json.JSONDecodeError, UnicodeDecodeError):
            return {"status": "UNCERTAIN", "delivery_key": "", "reason": "state_read_failed"}
        if (
            state.get("schema") == DOCUMENT_STATE_SCHEMA
            and state.get("chat_hash") == chat_hash
            and state.get("kind") == DOCUMENT_KIND
            and state.get("delivery_key") != current_key
            and state.get("status") in {"SENDING", "UNCERTAIN", "ACKNOWLEDGED"}
        ):
            return state
    return None


def deliver_html_document(
    *,
    html_path: Path,
    expected_sha256: str,
    trade_date: str,
    run_id: str,
    state_root: Path,
    client: TelegramClient,
    current_l0: bool = False,
) -> dict[str, Any]:
    """Upload and independently verify the daily HTML chart book once."""

    expected_sha = str(expected_sha256 or "").strip().lower()
    chat_hash = _chat_hash(client.chat_id)
    delivery_key = _delivery_key(
        trade_date=str(trade_date),
        chat_hash=chat_hash,
        original_sha256=expected_sha,
    )
    paths = _paths(Path(state_root), str(trade_date), delivery_key, chat_hash)
    if not _SHA256_RE.fullmatch(expected_sha):
        return _base_result(
            status="NOT_SENT", paths=paths, delivery_key=delivery_key,
            original_sha256=expected_sha, reason="invalid_expected_sha256",
            stage="preflight",
        )
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(trade_date)):
        return _base_result(
            status="NOT_SENT", paths=paths, delivery_key=delivery_key,
            original_sha256=expected_sha, reason="invalid_trade_date",
            stage="preflight",
        )
    source = Path(html_path)
    if source.suffix.lower() not in {".html", ".htm"}:
        return _base_result(
            status="NOT_SENT", paths=paths, delivery_key=delivery_key,
            original_sha256=expected_sha, reason="invalid_html_suffix",
            stage="preflight",
        )

    try:
        lock = RunLock(paths["lock"])
        lock.acquire()
    except LockHeldError as exc:
        return _base_result(
            status="LOCKED", paths=paths, delivery_key=delivery_key,
            original_sha256=expected_sha, reason="document_delivery_locked",
            stage="lock", error_type=type(exc).__name__,
        )
    try:
        try:
            state = _read_json_if_present(paths["state"])
        except Exception as exc:
            return _base_result(
                status="UNCERTAIN", paths=paths, delivery_key=delivery_key,
                original_sha256=expected_sha, reason="state_not_readable",
                stage="state_read", error_type=type(exc).__name__,
            )
        if state is not None:
            if (
                state.get("schema") != DOCUMENT_STATE_SCHEMA
                or state.get("delivery_key") != delivery_key
                or state.get("chat_hash") != chat_hash
                or state.get("original_sha256") != expected_sha
            ):
                return _base_result(
                    status="UNCERTAIN", paths=paths, delivery_key=delivery_key,
                    original_sha256=expected_sha, state=state,
                    reason="state_identity_mismatch", stage="state_read",
                )
            status = str(state.get("status") or "")
            if status == "UNCERTAIN":
                return _base_result(
                    status="UNCERTAIN", paths=paths, delivery_key=delivery_key,
                    original_sha256=expected_sha, state=state,
                    reason="unresolved_upload_barrier", stage="state_gate",
                )
            if status == "SENDING":
                try:
                    receipt = _read_json(paths["receipt"])
                except Exception:
                    return _base_result(
                        status="UNCERTAIN", paths=paths,
                        delivery_key=delivery_key,
                        original_sha256=expected_sha, state=state,
                        reason="unresolved_upload_barrier", stage="state_gate",
                    )
                verified = verify_document_receipt(
                    receipt, client=client, download=True
                )
                if (
                    verified.get("status") != "VERIFIED"
                    or verified.get("delivery_key") != delivery_key
                    or verified.get("original_sha256") != expected_sha
                    or verified.get("uploaded_sha256") != state.get("uploaded_sha256")
                    or verified.get("filename") != state.get("filename")
                    or verified.get("size") != state.get("size")
                ):
                    return _base_result(
                        status="UNCERTAIN", paths=paths,
                        delivery_key=delivery_key,
                        original_sha256=expected_sha, state=state,
                        reason="unresolved_upload_barrier", stage="state_gate",
                    )
                key = derive_receipt_hmac_key(client.bot_token)
                final_receipt = _sent_receipt(
                    receipt, key=key, verification=verified
                )
                completed = dict(state)
                completed.update(
                    status="SENT", message_id=verified["message_id"],
                    verified_at=iso_now(),
                    downloaded_sha256=verified["downloaded_sha256"],
                    downloaded_size=verified["downloaded_size"],
                )
                try:
                    _atomic_write_json(paths["receipt"], final_receipt)
                    _atomic_write_json(paths["state"], completed)
                except Exception as exc:
                    return _base_result(
                        status="UNCERTAIN", paths=paths,
                        delivery_key=delivery_key,
                        original_sha256=expected_sha, state=state,
                        reason="sending_recovery_not_persisted",
                        stage="state_persist", error_type=type(exc).__name__,
                    )
                return _base_result(
                    status="SENT", paths=paths, delivery_key=delivery_key,
                    original_sha256=expected_sha, state=completed,
                    reason="signed_ack_recovered_from_sending",
                    stage="complete",
                )
            if status in {"ACKNOWLEDGED", "SENT"}:
                try:
                    receipt = _read_json(paths["receipt"])
                except Exception as exc:
                    return _base_result(
                        status="UNCERTAIN", paths=paths,
                        delivery_key=delivery_key, original_sha256=expected_sha,
                        state=state, reason="receipt_not_readable",
                        stage="receipt_read", error_type=type(exc).__name__,
                    )
                verified = verify_document_receipt(
                    receipt, client=client, download=(status == "ACKNOWLEDGED")
                )
                if (
                    verified.get("status") != "VERIFIED"
                    or verified.get("delivery_key") != delivery_key
                    or verified.get("original_sha256") != expected_sha
                    or verified.get("uploaded_sha256") != state.get("uploaded_sha256")
                    or verified.get("filename") != state.get("filename")
                    or verified.get("size") != state.get("size")
                    or verified.get("message_id") != state.get("message_id")
                ):
                    return _base_result(
                        status="UNCERTAIN", paths=paths,
                        delivery_key=delivery_key, original_sha256=expected_sha,
                        state=state,
                        reason=str(verified.get("reason") or "receipt_not_verified"),
                        stage=str(verified.get("stage") or "receipt_verification"),
                        error_type=str(verified.get("error_type") or ""),
                    )
                if status == "SENT":
                    if verified.get("receipt_status") != "SENT":
                        return _base_result(
                            status="UNCERTAIN", paths=paths,
                            delivery_key=delivery_key,
                            original_sha256=expected_sha, state=state,
                            reason="sent_state_receipt_status_mismatch",
                            stage="receipt_verification",
                        )
                    return _base_result(
                        status="ALREADY_SENT", paths=paths,
                        delivery_key=delivery_key, original_sha256=expected_sha,
                        state=state, reason="signed_sent_receipt_verified",
                        stage="complete",
                    )
                key = derive_receipt_hmac_key(client.bot_token)
                final_receipt = _sent_receipt(
                    receipt, key=key, verification=verified
                )
                try:
                    _atomic_write_json(paths["receipt"], final_receipt)
                except Exception as exc:
                    return _base_result(
                        status="UNCERTAIN", paths=paths,
                        delivery_key=delivery_key,
                        original_sha256=expected_sha, state=state,
                        reason="sent_receipt_not_persisted",
                        stage="receipt_persist", error_type=type(exc).__name__,
                    )
                completed = dict(state)
                completed.update(
                    status="SENT", verified_at=iso_now(),
                    downloaded_sha256=verified["downloaded_sha256"],
                    downloaded_size=verified["downloaded_size"],
                )
                try:
                    _atomic_write_json(paths["state"], completed)
                except Exception as exc:
                    return _base_result(
                        status="UNCERTAIN", paths=paths,
                        delivery_key=delivery_key,
                        original_sha256=expected_sha, state=state,
                        reason="sent_state_not_persisted",
                        stage="state_persist", error_type=type(exc).__name__,
                    )
                return _base_result(
                    status="SENT", paths=paths, delivery_key=delivery_key,
                    original_sha256=expected_sha, state=completed,
                    reason="acknowledged_delivery_recovered", stage="complete",
                )
            return _base_result(
                status="UNCERTAIN", paths=paths, delivery_key=delivery_key,
                original_sha256=expected_sha, state=state,
                reason="unknown_persisted_state", stage="state_gate",
            )

        barrier = _find_barrier(paths, chat_hash=chat_hash, current_key=delivery_key)
        if barrier is not None:
            return _base_result(
                status="UNCERTAIN", paths=paths, delivery_key=delivery_key,
                original_sha256=expected_sha, reason="same_scope_delivery_barrier",
                stage="state_gate",
            )

        try:
            html = _stable_html_bytes(source, expected_sha)
        except Exception as exc:
            return _base_result(
                status="NOT_SENT", paths=paths, delivery_key=delivery_key,
                original_sha256=expected_sha, reason="html_preflight_failed",
                stage="preflight", error_type=type(exc).__name__,
            )
        source_name = source.name
        if len(html) > DIRECT_HTML_LIMIT:
            uploaded = _deterministic_zip(source_name, html)
            filename = f"{source.stem}.zip"
            if len(uploaded) > DIRECT_HTML_LIMIT:
                return _base_result(
                    status="NOT_SENT", paths=paths,
                    delivery_key=delivery_key,
                    original_sha256=expected_sha,
                    reason="compressed_document_exceeds_download_verification_limit",
                    stage="preflight",
                )
        else:
            uploaded = html
            filename = source_name
        if len(uploaded) >= TELEGRAM_UPLOAD_LIMIT:
            return _base_result(
                status="NOT_SENT", paths=paths, delivery_key=delivery_key,
                original_sha256=expected_sha,
                reason="compressed_document_exceeds_upload_limit",
                stage="preflight",
            )
        payload_path = paths["payload_root"] / filename
        try:
            _atomic_write_bytes(payload_path, uploaded)
        except Exception as exc:
            return _base_result(
                status="NOT_SENT", paths=paths, delivery_key=delivery_key,
                original_sha256=expected_sha, reason="payload_stage_failed",
                stage="payload_stage", error_type=type(exc).__name__,
            )
        uploaded_sha = _sha256(uploaded)
        caption = (f"沪深 A 股 5 分钟 L0 当下确认买点图册 · {trade_date}"
                   if current_l0 else _caption(str(trade_date)))
        sending = {
            "schema": DOCUMENT_STATE_SCHEMA,
            "status": "SENDING",
            "kind": DOCUMENT_KIND,
            "delivery_key": delivery_key,
            "trade_date": str(trade_date),
            "run_id": str(run_id),
            "chat_hash": chat_hash,
            "original_filename": source_name,
            "original_sha256": expected_sha,
            "original_size": len(html),
            "filename": filename,
            "size": len(uploaded),
            "uploaded_sha256": uploaded_sha,
            "payload_path": str(payload_path),
            "sending_at": iso_now(),
        }
        try:
            _atomic_write_json(paths["state"], sending)
        except Exception as exc:
            return _base_result(
                status="NOT_SENT", paths=paths, delivery_key=delivery_key,
                original_sha256=expected_sha, state=sending,
                reason="sending_intent_not_persisted", stage="state_persist",
                error_type=type(exc).__name__,
            )
        try:
            response = client.send_document(payload_path, caption=caption)
            ack = _validate_ack(
                response, client=client, filename=filename,
                size=len(uploaded), caption=caption,
            )
        except Exception as exc:
            uncertain = dict(sending)
            uncertain.update(
                status="UNCERTAIN", stage="upload_ack",
                reason="upload_outcome_not_verified",
                error_type=type(exc).__name__, uncertain_at=iso_now(),
            )
            try:
                _atomic_write_json(paths["state"], uncertain)
            except Exception:
                # The durable SENDING intent remains the retry barrier.
                uncertain = sending
            return _base_result(
                status="UNCERTAIN", paths=paths, delivery_key=delivery_key,
                original_sha256=expected_sha, state=uncertain,
                reason="upload_outcome_not_verified", stage="upload_ack",
                error_type=type(exc).__name__,
            )

        envelope = {
            "schema": DOCUMENT_RECEIPT_SCHEMA,
            "provider": "telegram",
            "kind": DOCUMENT_KIND,
            "delivery_key": delivery_key,
            "trade_date": str(trade_date),
            "run_id": str(run_id),
            "chat_hash": chat_hash,
            "message_id": ack["message_id"],
            "file_id": ack["file_id"],
            "file_unique_id": ack["file_unique_id"],
            "original_filename": source_name,
            "original_sha256": expected_sha,
            "original_size": len(html),
            "uploaded_filename": filename,
            "uploaded_sha256": uploaded_sha,
            "uploaded_size": len(uploaded),
            "caption_sha256": _sha256(caption.encode("utf-8")),
            "delivery_status": "ACKNOWLEDGED",
            "acknowledged_at": iso_now(),
        }
        key = derive_receipt_hmac_key(client.bot_token)
        receipt = _signed_receipt(envelope, key)
        acknowledged = dict(sending)
        acknowledged.update(
            status="ACKNOWLEDGED", message_id=ack["message_id"],
            file_id=ack["file_id"], file_unique_id=ack["file_unique_id"],
            receipt_path=str(paths["receipt"]), acknowledged_at=iso_now(),
        )
        try:
            _atomic_write_json(paths["receipt"], receipt)
            _atomic_write_json(paths["state"], acknowledged)
        except Exception as exc:
            return _base_result(
                status="UNCERTAIN", paths=paths, delivery_key=delivery_key,
                original_sha256=expected_sha, state=sending,
                reason="acknowledgement_not_persisted",
                stage="ack_persist", error_type=type(exc).__name__,
            )
        verified = verify_document_receipt(receipt, client=client, download=True)
        if verified.get("status") != "VERIFIED":
            return _base_result(
                status="UNCERTAIN", paths=paths, delivery_key=delivery_key,
                original_sha256=expected_sha, state=acknowledged,
                reason=str(verified.get("reason") or "provider_document_not_verified"),
                stage=str(verified.get("stage") or "download_verification"),
                error_type=str(verified.get("error_type") or ""),
            )
        final_receipt = _sent_receipt(receipt, key=key, verification=verified)
        try:
            _atomic_write_json(paths["receipt"], final_receipt)
        except Exception as exc:
            return _base_result(
                status="UNCERTAIN", paths=paths, delivery_key=delivery_key,
                original_sha256=expected_sha, state=acknowledged,
                reason="sent_receipt_not_persisted", stage="receipt_persist",
                error_type=type(exc).__name__,
            )
        completed = dict(acknowledged)
        completed.update(
            status="SENT", verified_at=iso_now(),
            downloaded_sha256=verified["downloaded_sha256"],
            downloaded_size=verified["downloaded_size"],
        )
        try:
            _atomic_write_json(paths["state"], completed)
        except Exception as exc:
            return _base_result(
                status="UNCERTAIN", paths=paths, delivery_key=delivery_key,
                original_sha256=expected_sha, state=acknowledged,
                reason="sent_state_not_persisted", stage="state_persist",
                error_type=type(exc).__name__,
            )
        return _base_result(
            status="SENT", paths=paths, delivery_key=delivery_key,
            original_sha256=expected_sha, state=completed,
            reason="telegram_download_sha256_verified", stage="complete",
        )
    finally:
        lock.release()


__all__ = ["deliver_html_document", "verify_document_receipt"]
