from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from base64 import b64encode
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from ..models import RealtimeSignal

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _load_json(path: str | Path) -> dict[str, Any]:
    file_path = Path(path)
    if not file_path.exists():
        return {}
    return dict(json.loads(file_path.read_text(encoding="utf-8")))


def _post_json(url: str, payload: Mapping[str, Any], *, timeout: int = 10) -> dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    except Exception as exc:
        raise RuntimeError(f"POST failed: {exc}") from exc


def _format_signal_markdown(signal: RealtimeSignal) -> str:
    """Build a compact markdown message for a single signal."""
    side_emoji = "🔴" if signal.side == "sell" else "🟢"
    confidence = f"{signal.confidence:.1%}" if signal.confidence else "—"
    return (
        f"{side_emoji} **{signal.side.upper()}** {signal.symbol}\n"
        f"> level: `{signal.level}` | type: `{signal.type}` | status: `{signal.status}`\n"
        f"> price: {signal.anchor_price:.4f} | confidence: {confidence}\n"
        f"> reason: {signal.reason or '—'}"
    )


# ---------------------------------------------------------------------------
# Console  (always available)
# ---------------------------------------------------------------------------


class ConsolePusher:
    """Print signals to stdout – ideal for local testing."""

    def __init__(self, *, prefix: str = "[SIGNAL]") -> None:
        self.prefix = str(prefix)

    def send_signal(self, signal: RealtimeSignal) -> None:
        now = datetime.now().strftime("%H:%M:%S")
        print(
            f"{self.prefix} [{now}] {signal.symbol} {signal.side.upper()} "
            f"@ {signal.anchor_price:.4f} ({signal.type}) — {signal.reason}"
        )

    def send_batch(self, signals: list[RealtimeSignal]) -> None:
        for s in signals:
            self.send_signal(s)


# ---------------------------------------------------------------------------
# WeChat Work (企业微信) bot
# ---------------------------------------------------------------------------


class WeChatWorkPusher:
    """Push markdown messages to a WeChat Work bot via webhook.

    Config keys (env or JSON file):
        ``WECHAT_WORK_WEBHOOK`` / ``webhook_url``
    """

    def __init__(
        self,
        webhook_url: str = "",
        *,
        config_path: str | Path | None = None,
    ) -> None:
        cfg = _load_json(config_path) if config_path else {}
        self.webhook_url = (
            str(webhook_url or "").strip()
            or str(os.environ.get("WECHAT_WORK_WEBHOOK") or "").strip()
            or str(cfg.get("webhook_url") or "").strip()
        )

    @property
    def available(self) -> bool:
        return bool(self.webhook_url)

    def send_markdown(self, content: str) -> None:
        if not self.available:
            _log.warning("WeChatWork webhook not configured – skipping push")
            return
        _post_json(
            self.webhook_url,
            {"msgtype": "markdown", "markdown": {"content": str(content)}},
        )

    def send_signal(self, signal: RealtimeSignal) -> None:
        self.send_markdown(_format_signal_markdown(signal))

    def send_batch(self, signals: list[RealtimeSignal]) -> None:
        if not signals:
            return
        if len(signals) == 1:
            self.send_signal(signals[0])
            return
        body = f"**{len(signals)} signals detected**\n\n"
        for s in signals:
            body += _format_signal_markdown(s) + "\n\n"
        self.send_markdown(body.strip())


# ---------------------------------------------------------------------------
# DingTalk (钉钉) bot
# ---------------------------------------------------------------------------


class DingTalkPusher:
    """Push markdown messages to a DingTalk bot via webhook.

    Config keys (env or JSON file):
        ``DINGTALK_WEBHOOK`` / ``webhook_url``
        ``DINGTALK_SECRET``  / ``secret``    (optional signing token)
    """

    def __init__(
        self,
        webhook_url: str = "",
        secret: str = "",
        *,
        config_path: str | Path | None = None,
    ) -> None:
        cfg = _load_json(config_path) if config_path else {}
        self.webhook_url = (
            str(webhook_url or "").strip()
            or str(os.environ.get("DINGTALK_WEBHOOK") or "").strip()
            or str(cfg.get("webhook_url") or "").strip()
        )
        self.secret = (
            str(secret or "").strip()
            or str(os.environ.get("DINGTALK_SECRET") or "").strip()
            or str(cfg.get("secret") or "").strip()
        )

    @property
    def available(self) -> bool:
        return bool(self.webhook_url)

    def _sign_url(self) -> str:
        """Append timestamp+sign query params per DingTalk bot docs."""
        if not self.secret:
            return self.webhook_url
        timestamp = str(round(time.time() * 1000))
        sign_str = f"{timestamp}\n{self.secret}"
        sign = b64encode(
            hmac.new(
                self.secret.encode("utf-8"),
                sign_str.encode("utf-8"),
                digestmod=hashlib.sha256,
            ).digest()
        ).decode("utf-8")
        sep = "&" if "?" in self.webhook_url else "?"
        return f"{self.webhook_url}{sep}timestamp={timestamp}&sign={urllib.parse.quote(sign)}"

    def send_markdown(self, title: str, text: str) -> None:
        if not self.available:
            _log.warning("DingTalk webhook not configured – skipping push")
            return
        _post_json(
            self._sign_url(),
            {
                "msgtype": "markdown",
                "markdown": {
                    "title": str(title),
                    "text": str(text),
                },
            },
        )

    def send_signal(self, signal: RealtimeSignal) -> None:
        title = f"{signal.side.upper()} {signal.symbol} @ {signal.anchor_price:.4f}"
        self.send_markdown(title, _format_signal_markdown(signal))

    def send_batch(self, signals: list[RealtimeSignal]) -> None:
        if not signals:
            return
        title = f"{len(signals)} signals detected"
        body = f"**{title}**\n\n"
        for s in signals:
            body += _format_signal_markdown(s) + "\n\n"
        self.send_markdown(title, body.strip())
