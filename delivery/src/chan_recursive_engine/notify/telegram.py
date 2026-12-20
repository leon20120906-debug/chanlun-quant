from __future__ import annotations

import json
import http.client
import linecache
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from traceback import walk_tb
from typing import Any, Mapping


class TelegramNotifyError(RuntimeError):
    pass


class _NoTelegramRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _pre_request_tls_failure(error: BaseException) -> bool:
    """Prove the failed connection had not written its HTTP request headers."""
    if not isinstance(error, urllib.error.URLError):
        return False
    reason = error.reason
    if not isinstance(reason, FileNotFoundError) or reason.errno != 2:
        return False
    frames = list(walk_tb(reason.__traceback__))
    expected = [
        ("client.py", "_send_output"), ("client.py", "send"),
        ("client.py", "connect"), ("ssl.py", "wrap_socket"),
        ("ssl.py", "_create"), ("ssl.py", "do_handshake"),
    ]
    if len(frames) < len(expected):
        return False
    tail = frames[-len(expected):]
    if [(Path(frame.f_code.co_filename).name, frame.f_code.co_name) for frame, _ in tail] != expected:
        return False
    if any(Path(frame.f_code.co_filename).resolve() != Path(
        http.client.__file__ if index < 3 else ssl.__file__
    ).resolve() for index, (frame, _) in enumerate(tail)):
        return False
    frame, lineno = tail[0]
    # _send_output also sends body chunks later: only its first header write
    # is eligible. A response-read/redirect failure must never enter this path.
    return (
        Path(frame.f_code.co_filename).resolve() == Path(http.client.__file__).resolve()
        and linecache.getline(frame.f_code.co_filename, lineno).strip() == "self.send(msg)"
    )


def _load_json(path: str | Path) -> dict[str, Any]:
    file_path = Path(path)
    if not file_path.exists():
        return {}
    return dict(json.loads(file_path.read_text(encoding="utf-8")))


def load_telegram_config(path: str | Path | None = None) -> dict[str, str]:
    payload = _load_json(path) if path else {}
    token = str(os.environ.get("TG_BOT_TOKEN") or payload.get("bot_token") or "").strip()
    chat_id = str(os.environ.get("TG_CHAT_ID") or payload.get("chat_id") or "").strip()
    return {"bot_token": token, "chat_id": chat_id}


class TelegramClient:
    def __init__(self, *, bot_token: str, chat_id: str, timeout: int = 30,
                 pre_request_connect_attempts: int = 1) -> None:
        self.bot_token = str(bot_token or "").strip()
        self.chat_id = str(chat_id or "").strip()
        self.timeout = int(timeout)
        self.pre_request_connect_attempts = min(3, max(1, int(pre_request_connect_attempts)))
        self.last_pre_request_connect_attempts = 0
        if not self.bot_token or not self.chat_id:
            raise TelegramNotifyError("Telegram bot_token/chat_id is required")

    @property
    def api_root(self) -> str:
        return f"https://api.telegram.org/bot{self.bot_token}"

    def _request_json(self, method: str, data: Mapping[str, Any], *, files: Mapping[str, Path] | None = None) -> dict[str, Any]:
        if files:
            body, content_type = _encode_multipart({key: str(value) for key, value in data.items()}, files)
            request = urllib.request.Request(
                f"{self.api_root}/{method}",
                data=body,
                headers={"Content-Type": content_type},
                method="POST",
            )
        else:
            encoded = urllib.parse.urlencode({key: str(value) for key, value in data.items()}).encode("utf-8")
            request = urllib.request.Request(f"{self.api_root}/{method}", data=encoded, method="POST")
        try:
            # Opt-in callers forbid redirects: otherwise a later TLS failure
            # could follow an earlier submitted POST and would be ambiguous.
            opener = urllib.request.build_opener(_NoTelegramRedirect()) if self.pre_request_connect_attempts > 1 else None
            for attempt in range(1, self.pre_request_connect_attempts + 1):
                self.last_pre_request_connect_attempts = attempt
                try:
                    response = (opener.open(request, timeout=self.timeout) if opener else
                                urllib.request.urlopen(request, timeout=self.timeout))
                    break
                except urllib.error.HTTPError:
                    raise
                except Exception as exc:
                    if attempt < self.pre_request_connect_attempts and _pre_request_tls_failure(exc):
                        time.sleep(0.25 * attempt)
                        continue
                    raise
            # Response reading and parsing are deliberately outside retries.
            with response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise TelegramNotifyError(f"Telegram HTTP {exc.code}: {detail}") from exc
        except Exception as exc:
            raise TelegramNotifyError(f"Telegram request failed: {exc}") from exc
        if not bool(payload.get("ok")):
            raise TelegramNotifyError(f"Telegram API error: {payload}")
        return dict(payload)

    def send_message(self, text: str, *, parse_mode: str = "HTML") -> dict[str, Any]:
        chunks = _split_text(str(text), limit=3900)
        last: dict[str, Any] = {}
        for chunk in chunks:
            last = self._request_json(
                "sendMessage",
                {
                    "chat_id": self.chat_id,
                    "text": chunk,
                    "parse_mode": parse_mode,
                    "disable_web_page_preview": "true",
                },
            )
            time.sleep(0.2)
        return last

    def send_document(self, path: str | Path, *, caption: str = "") -> dict[str, Any]:
        file_path = Path(path)
        if not file_path.exists():
            raise TelegramNotifyError(f"document not found: {file_path}")
        return self._request_json(
            "sendDocument",
            {"chat_id": self.chat_id, "caption": str(caption or "")[:900]},
            files={"document": file_path},
        )


def _split_text(text: str, *, limit: int) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in text.splitlines():
        extra = len(line) + 1
        if current and current_len + extra > limit:
            chunks.append("\n".join(current))
            current = []
            current_len = 0
        current.append(line)
        current_len += extra
    if current:
        chunks.append("\n".join(current))
    return chunks or [text[:limit]]


def _encode_multipart(fields: Mapping[str, str], files: Mapping[str, Path]) -> tuple[bytes, str]:
    boundary = f"----chanRecursiveEngine{int(time.time() * 1000)}"
    body = bytearray()
    for key, value in fields.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode())
        body.extend(str(value).encode("utf-8"))
        body.extend(b"\r\n")
    for key, file_path in files.items():
        path = Path(file_path)
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(
            f'Content-Disposition: form-data; name="{key}"; filename="{path.name}"\r\n'.encode("utf-8")
        )
        body.extend(b"Content-Type: application/octet-stream\r\n\r\n")
        body.extend(path.read_bytes())
        body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    return bytes(body), f"multipart/form-data; boundary={boundary}"
