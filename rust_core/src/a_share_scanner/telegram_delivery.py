from __future__ import annotations

"""Durable, idempotent Telegram delivery state.

The supervisor uses this module after all report artifacts have passed
validation.  Message content and credentials are never logged; only hashes,
chunk indexes and state transitions are persisted.
"""

import hashlib
import hmac
from html.parser import HTMLParser
import json
import os
import re
import uuid
from enum import Enum
from pathlib import Path
from traceback import walk_tb
from typing import Any, Callable, Iterable, Mapping, Sequence
from urllib.error import HTTPError, URLError


# Receipt signatures deliberately use a key derived from the live Telegram
# bot token.  The token/key is never written to the delivery state file.  A
# fixed, domain-separated message prevents this HMAC from being reused for a
# different purpose.
TELEGRAM_RECEIPT_HMAC_DOMAIN = b"a-share.telegram.receipt.v1"
TELEGRAM_RECEIPT_SCHEMA = "telegram_receipt_v1"


def derive_receipt_hmac_key(bot_token: str) -> bytes:
    """Derive the in-memory receipt MAC key from the runtime bot token."""

    if not isinstance(bot_token, str) or not bot_token.strip():
        raise ValueError("Telegram bot token is required to derive receipt key")
    return hmac.new(
        bot_token.encode("utf-8"),
        TELEGRAM_RECEIPT_HMAC_DOMAIN,
        hashlib.sha256,
    ).digest()


def _coerce_receipt_hmac_key(key: Any) -> bytes:
    if not isinstance(key, (bytes, bytearray, memoryview)):
        raise DeliveryProviderError("receipt HMAC key is unavailable")
    value = bytes(key)
    if not value:
        raise DeliveryProviderError("receipt HMAC key is unavailable")
    return value


def receipt_hmac_key_id(key: Any) -> str:
    """Return a non-secret key identifier suitable for persistence."""

    value = _coerce_receipt_hmac_key(key)
    return "hmac-sha256:" + hashlib.sha256(value).hexdigest()[:24]


def canonical_receipt_envelope(
    *,
    trade_date: str,
    run_id: str,
    delivery_key: str,
    chunk_index: int,
    chunk_sha256: str,
    report_sha256: str,
    chat_hash: str,
    kind: str,
    canonical_reports_digest: str,
    message_id: int,
    provider_chat_hash: str,
    provider_text_sha256: str,
    expected_plaintext_sha256: str = "",
) -> dict[str, Any]:
    """Build the exact non-secret envelope covered by a provider receipt MAC."""

    return {
        "schema": TELEGRAM_RECEIPT_SCHEMA,
        "provider": "telegram",
        "message_id": int(message_id),
        "provider_chat_hash": str(provider_chat_hash),
        "provider_text_sha256": str(provider_text_sha256),
        # ``chunk_sha256`` is the exact raw HTML request hash.  Keep the
        # explicit alias in the signed envelope so a future consumer cannot
        # accidentally treat the provider's normalized plaintext as the
        # request identity.
        "request_html_sha256": str(chunk_sha256),
        "expected_plaintext_sha256": str(expected_plaintext_sha256),
        "trade_date": str(trade_date),
        "run_id": str(run_id),
        "delivery_key": str(delivery_key),
        "chunk_index": int(chunk_index),
        "chunk_sha256": str(chunk_sha256),
        "report_sha256": str(report_sha256),
        "chat_hash": str(chat_hash),
        "kind": str(kind),
        "canonical_reports_digest": str(canonical_reports_digest),
    }


class _TelegramHtmlPlaintextParser(HTMLParser):
    """Strict deterministic projection of Telegram HTML to response text.

    Telegram's ``sendMessage`` acknowledgement contains normalized plain
    text, not the submitted HTML markup.  A permissive tag stripper would
    make malformed/unsupported markup ambiguous, so this parser accepts only
    the documented formatting tags and requires balanced nesting/attributes.
    ``HTMLParser(convert_charrefs=True)`` performs the entity decoding used by
    Telegram (for example ``&amp;`` becomes ``&``).
    """

    _FORMATTING_TAGS = {
        "b", "strong", "i", "em", "u", "ins", "s", "strike", "del",
        "code", "pre", "a", "blockquote", "tg-spoiler", "span", "br",
    }
    _VOID_TAGS = {"br"}
    # Telegram Bot API documents these four named entities; numeric
    # references are checked separately below.
    _NAMED_ENTITIES = {"amp;", "lt;", "gt;", "quot;"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[str] = []
        self._parts: list[str] = []

    @staticmethod
    def _normalize_attrs(tag: str, attrs: list[tuple[str, str | None]]) -> None:
        seen: set[str] = set()
        for raw_name, value in attrs:
            name = str(raw_name).lower()
            if name in seen:
                raise DeliveryProviderError(f"duplicate Telegram HTML attribute: {name}")
            seen.add(name)
            if tag == "a":
                if name != "href" or value in (None, ""):
                    raise DeliveryProviderError("Telegram HTML <a> supports only a non-empty href")
            elif tag == "span":
                if name != "class" or str(value or "").strip().lower() != "tg-spoiler":
                    raise DeliveryProviderError("Telegram HTML <span> supports only class=tg-spoiler")
            elif attrs:
                raise DeliveryProviderError(f"Telegram HTML tag <{tag}> does not support attributes")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        normalized = str(tag).lower()
        if normalized not in self._FORMATTING_TAGS:
            raise DeliveryProviderError(f"unsupported Telegram HTML tag: <{normalized}>")
        self._normalize_attrs(normalized, attrs)
        if normalized in self._VOID_TAGS:
            self._parts.append("\n")
            return
        self._stack.append(normalized)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        normalized = str(tag).lower()
        self.handle_starttag(normalized, attrs)
        if normalized not in self._VOID_TAGS:
            self.handle_endtag(normalized)

    def handle_endtag(self, tag: str) -> None:
        normalized = str(tag).lower()
        if normalized in self._VOID_TAGS or not self._stack or self._stack[-1] != normalized:
            raise DeliveryProviderError(f"unbalanced Telegram HTML closing tag: </{normalized}>")
        self._stack.pop()

    def handle_data(self, data: str) -> None:
        self._parts.append(str(data))

    def handle_entityref(self, name: str) -> None:
        # With convert_charrefs=True known entities are delivered via
        # ``handle_data``.  An explicit callback indicates an unknown entity.
        raise DeliveryProviderError(f"unknown Telegram HTML entity: &{name};")

    def handle_charref(self, name: str) -> None:
        raise DeliveryProviderError(f"invalid Telegram HTML character reference: &#{name};")

    def handle_comment(self, data: str) -> None:
        raise DeliveryProviderError("Telegram HTML comments are not supported")

    def handle_decl(self, decl: str) -> None:
        raise DeliveryProviderError("Telegram HTML declarations are not supported")

    def handle_pi(self, data: str) -> None:
        raise DeliveryProviderError("Telegram HTML processing instructions are not supported")

    def close(self) -> None:
        super().close()
        if self._stack:
            raise DeliveryProviderError("Telegram HTML contains an unclosed tag")

    def text(self) -> str:
        return "".join(self._parts)


def telegram_html_to_plaintext(source: str) -> str:
    """Return the exact deterministic plaintext projection of Telegram HTML."""

    if not isinstance(source, str):
        raise DeliveryProviderError("Telegram message must be text")
    # ``HTMLParser`` intentionally treats stray ``<`` characters as text;
    # Telegram parse mode does not provide that ambiguity.  Escaped literal
    # angle brackets arrive as ``&lt;``/``&gt;`` and are therefore unaffected.
    for position, character in enumerate(source):
        if character == "<" and (
            position + 1 >= len(source)
            or source[position + 1] not in "/abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
        ):
            raise DeliveryProviderError("malformed Telegram HTML angle bracket")
    for entity in re.finditer(r"&(?:#\d+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9]+);", source):
        token = entity.group(0)
        if token.startswith("&#"):
            raw = token[2:-1]
            try:
                value = int(raw[1:] if raw[:1].lower() == "x" else raw, 16 if raw[:1].lower() == "x" else 10)
            except ValueError as exc:
                raise DeliveryProviderError("invalid Telegram HTML character reference") from exc
            if value > 0x10FFFF or 0xD800 <= value <= 0xDFFF:
                raise DeliveryProviderError("invalid Telegram HTML character reference")
        elif token[1:] not in _TelegramHtmlPlaintextParser._NAMED_ENTITIES:
            raise DeliveryProviderError(f"unknown Telegram HTML entity: {token}")
    parser = _TelegramHtmlPlaintextParser()
    try:
        parser.feed(source)
        parser.close()
    except DeliveryProviderError:
        raise
    except Exception as exc:
        raise DeliveryProviderError("Telegram HTML cannot be parsed safely") from exc
    return parser.text()


def sign_receipt_envelope(envelope: Mapping[str, Any], key: Any) -> str:
    """Sign a canonical receipt envelope with the runtime-derived HMAC key."""

    value = _coerce_receipt_hmac_key(key)
    return hmac.new(value, _canonical(dict(envelope)), hashlib.sha256).hexdigest()


def verify_receipt_signature(envelope: Mapping[str, Any], signature: Any, key: Any) -> bool:
    try:
        expected = sign_receipt_envelope(envelope, key)
    except (DeliveryProviderError, TypeError, ValueError):
        return False
    return isinstance(signature, str) and hmac.compare_digest(signature, expected)


class DeliveryState(str, Enum):
    PREPARED = "PREPARED"
    IN_FLIGHT = "IN_FLIGHT"
    SENT = "SENT"
    UNCERTAIN = "UNCERTAIN"


class DeliveryUncertain(RuntimeError):
    pass


class DeliveryProviderError(DeliveryUncertain):
    """The provider did not return a verifiable success acknowledgement."""


def _delivery_error_context(exc: BaseException, *, stage: str) -> dict[str, Any]:
    """Return non-secret failure metadata for one ambiguous provider call."""

    cause = exc.__cause__
    context: dict[str, Any] = {
        "schema_version": "telegram_delivery_error_v1",
        "stage": str(stage),
        "exception_type": type(exc).__name__,
        "cause_type": type(cause).__name__ if cause is not None else None,
    }
    if isinstance(cause, HTTPError):
        status = cause.code
        if isinstance(status, int) and not isinstance(status, bool):
            context["http_status"] = int(status)
    elif isinstance(cause, URLError):
        reason = cause.reason
        context["url_error_reason_type"] = type(reason).__name__
        for attribute, field in (
            ("errno", "url_error_reason_errno"),
            ("winerror", "url_error_reason_winerror"),
        ):
            value = getattr(reason, attribute, None)
            if isinstance(value, int) and not isinstance(value, bool):
                context[field] = int(value)
        frames = [
            {
                "file_basename": os.path.basename(frame.f_code.co_filename),
                "function": frame.f_code.co_name,
                "line": int(line),
            }
            for frame, line in walk_tb(getattr(reason, "__traceback__", None))
        ]
        if frames:
            context["url_error_reason_traceback"] = frames[-12:]
    return context


def _provider_ack_identity(
    response: Any,
    *,
    trade_date: str,
    run_id: str,
    delivery_key: str,
    chunk_index: int,
    chunk_sha256: str,
    report_sha256: str,
    chat_hash: str,
    kind: str,
    canonical_reports_digest: str,
    target_chat_id: str | int | None,
    expected_plaintext_sha256: str,
    expected_text_sha256: str | None = None,
) -> dict[str, Any]:
    """Normalize one real provider acknowledgement into bound identity.

    Only a complete Telegram response is accepted.  In particular, ``ok``
    must be exactly ``True``, ``message_id`` must be a positive integer (not a
    boolean), and the returned ``chat.id`` and ``text`` must be present and
    match the request target/expected plaintext hash.  This prevents a caller from turning a
    fabricated ``{"message_id": 1}`` mapping into durable SENT evidence.
    """

    if not isinstance(response, Mapping):
        raise DeliveryProviderError("provider success acknowledgement must be an object")
    if response.get("ok") is not True:
        raise DeliveryProviderError("provider acknowledgement is not successful")
    result = response.get("result")
    if not isinstance(result, Mapping):
        raise DeliveryProviderError("provider acknowledgement result is malformed")
    message_id = result.get("message_id")
    if isinstance(message_id, bool) or not isinstance(message_id, int) or message_id <= 0:
        raise DeliveryProviderError("provider acknowledgement message_id must be a positive integer")
    if target_chat_id in (None, ""):
        raise DeliveryProviderError("provider acknowledgement target chat identity is missing")
    chat = result.get("chat")
    if not isinstance(chat, Mapping) or chat.get("id") in (None, ""):
        raise DeliveryProviderError("provider acknowledgement chat identity is missing")
    provider_chat = chat.get("id")
    if str(provider_chat) != str(target_chat_id):
        raise DeliveryProviderError("provider acknowledgement chat identity mismatch")
    provider_chat_hash = hashlib.sha256(str(provider_chat).encode("utf-8")).hexdigest()
    if provider_chat_hash != str(chat_hash):
        raise DeliveryProviderError("provider acknowledgement chat hash mismatch")
    text = result.get("text")
    if not isinstance(text, str):
        raise DeliveryProviderError("provider acknowledgement returned text is missing")
    provider_text_sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
    expected_hash = str(expected_plaintext_sha256 or expected_text_sha256 or "")
    if not expected_hash or provider_text_sha256 != expected_hash:
        raise DeliveryProviderError("provider acknowledgement returned text hash mismatch")
    return canonical_receipt_envelope(
        trade_date=trade_date,
        run_id=run_id,
        delivery_key=delivery_key,
        chunk_index=chunk_index,
        chunk_sha256=chunk_sha256,
        report_sha256=report_sha256,
        chat_hash=chat_hash,
        kind=kind,
        canonical_reports_digest=canonical_reports_digest,
        message_id=message_id,
        provider_chat_hash=provider_chat_hash,
        provider_text_sha256=provider_text_sha256,
        expected_plaintext_sha256=expected_hash,
    )


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def stable_delivery_key(*, trade_date: str, run_id: str, chunk_index: int, chunk_text: str, report_sha256: str = "", chat_hash: str = "", kind: str = "a_share_daily_report", canonical_reports_digest: str = "") -> str:
    """Build a deterministic key without retaining Telegram secrets/content."""
    payload = {
        "trade_date": str(trade_date),
        # run_id is intentionally not part of the idempotency identity: a
        # supervisor restart must reconcile the same report instead of
        # sending a duplicate message under a new process run id.
        "chunk_index": int(chunk_index),
        "chat_hash": str(chat_hash),
        "kind": str(kind),
        "canonical_reports_digest": str(canonical_reports_digest),
    }
    return hashlib.sha256(_canonical(payload)).hexdigest()


_HTML_ENTITY_RE = re.compile(r"&(?:#\d+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9]+);")
_HTML_VOID_TAGS = {"br", "hr", "img", "input", "meta", "link"}


def _entity_safe_cut(text: str, cut: int) -> int:
    """Move a chunk boundary before an HTML entity, never through it."""
    for match in _HTML_ENTITY_RE.finditer(text):
        if match.start() < cut < match.end():
            # An entity at the beginning cannot be split by moving backward;
            # consume the complete token even if it makes this chunk a few
            # characters over the nominal limit.
            return match.end() if match.start() == 0 else match.start()
    return cut


def _html_tag_parts(token: str) -> tuple[str, bool, bool] | None:
    """Return ``(name, closing, self_closing)`` for a complete HTML tag."""
    match = re.match(
        r"<\s*(?P<closing>/)?\s*(?P<name>[A-Za-z][A-Za-z0-9-]*)"
        r"(?:\s[^<>]*?)?(?P<self>/\s*)?>\s*$",
        token,
    )
    if not match:
        return None
    name = match.group("name").lower()
    closing = bool(match.group("closing"))
    self_closing = bool(match.group("self")) or name in _HTML_VOID_TAGS
    return name, closing, self_closing


def _html_tokens(source: str) -> list[tuple[str, str]]:
    """Split HTML into atomic tags, entities, and text units.

    Tags and entities are never split.  Text is kept in larger runs so the
    chunker can prefer whitespace, but entities are pulled out as individual
    tokens before any length-based split.
    """
    tokens: list[tuple[str, str]] = []
    position = 0
    for match in re.finditer(r"<\s*/?\s*[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*?)?/\s*>|<\s*/?\s*[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*?)?>", source):
        if match.start() > position:
            tokens.extend(_text_tokens(source[position:match.start()]))
        token = match.group(0)
        tokens.append(("tag", token))
        position = match.end()
    if position < len(source):
        tokens.extend(_text_tokens(source[position:]))
    return tokens


def _text_tokens(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    position = 0
    for match in _HTML_ENTITY_RE.finditer(text):
        if match.start() > position:
            tokens.append(("text", text[position:match.start()]))
        tokens.append(("entity", match.group(0)))
        position = match.end()
    if position < len(text):
        tokens.append(("text", text[position:]))
    return tokens


def _chunk_closers(stack: Sequence[str]) -> str:
    names: list[str] = []
    for token in stack:
        parsed = _html_tag_parts(token)
        names.append(parsed[0] if parsed is not None else str(token).strip("<>/ "))
    return "".join(f"</{name}>" for name in reversed(names))


def _chunk_openers(stack: Sequence[str]) -> str:
    return "".join(str(token) for token in stack)


def _complete_line_chunks(source: str, limit: int) -> list[str] | None:
    """Pack independent report lines without splitting a stock or its target."""
    lines = source.splitlines()
    if not lines:
        return None
    for line in lines:
        if not line.strip():
            continue
        if len(line) > limit:
            return None
        try:
            plain = telegram_html_to_plaintext(line)
        except DeliveryProviderError:
            return None  # Cross-line markup keeps the existing general path.
        if not plain or plain != plain.strip():
            return None
    chunks: list[str] = []
    current: list[str] = []
    for line in lines:
        if not current and not line.strip():
            continue
        if current and len("\n".join([*current, line])) > limit:
            while current and not current[-1].strip():
                current.pop()
            if current:
                chunks.append("\n".join(current))
            current = []
        if current or line.strip():
            current.append(line)
    while current and not current[-1].strip():
        current.pop()
    if current:
        chunks.append("\n".join(current))
    return chunks or None


def chunk_message(text: str, *, max_chars: int = 3900) -> list[str]:
    """Chunk Telegram HTML without splitting tags or entities.

    At content boundaries active tags are closed in the current chunk and
    reopened in the next one.  This keeps each emitted chunk valid Telegram
    HTML instead of cutting through ``<tag>`` or ``&entity;``.  A tag wrapper
    may make a chunk slightly longer than ``max_chars``; splitting markup is
    never a safe alternative.
    """
    limit = max(1, int(max_chars))
    source = str(text)
    if not source:
        return [""]
    complete_lines = _complete_line_chunks(source, limit)
    if complete_lines is not None:
        return complete_lines

    chunks: list[str] = []
    current = ""
    stack: list[str] = []
    current_has_payload = False

    def flush() -> None:
        nonlocal current, current_has_payload
        if not current:
            return
        chunks.append(current + _chunk_closers(stack))
        current = _chunk_openers(stack)
        current_has_payload = False

    for kind, token in _html_tokens(source):
        if kind == "tag":
            # Keep tags with surrounding content whenever possible.  If a
            # close tag barely exceeds the limit, allowing the small overrun
            # avoids producing an empty ``<b></b>`` chunk.
            current += token
            parsed = _html_tag_parts(token)
            if parsed is None:
                continue
            name, closing, self_closing = parsed
            if self_closing:
                continue
            if closing:
                stack_names = [
                    _html_tag_parts(item)[0]
                    if _html_tag_parts(item) is not None
                    else str(item).strip("<>/ ")
                    for item in stack
                ]
                if name in stack_names:
                    del stack[stack_names.index(name):]
            else:
                # Preserve attributes (notably ``<a href=...>``) when an
                # active wrapper is reopened in the next chunk.
                stack.append(token)
            continue

        if kind == "entity":
            if current and len(current) + len(token) + len(_chunk_closers(stack)) > limit:
                flush()
            current += token
            continue

        remaining = token
        while remaining:
            available = limit - len(current) - len(_chunk_closers(stack))
            if available <= 0 and current and current_has_payload:
                flush()
                continue
            if available <= 0:
                # A deep/long tag stack can exceed the nominal limit.  Do not
                # repeatedly flush a wrapper-only ``current`` value: consume
                # at least one text character and allow a small overrun.
                available = limit
            if len(remaining) <= available:
                current += remaining
                current_has_payload = True
                break
            cut = max(1, available)
            # Prefer a whitespace boundary for prose, but never backtrack to
            # an empty segment (which would prevent progress).
            space = remaining.rfind(" ", 0, cut + 1)
            if space > max(0, cut // 2):
                cut = space + 1
            current += remaining[:cut]
            current_has_payload = True
            remaining = remaining[cut:]
            flush()

    if current:
        chunks.append(current + _chunk_closers(stack))
    return chunks or [""]


def _provider_ack_diagnostic(response: Any, expected_hash: str) -> dict[str, Any]:
    """Keep recoverable provider identity without message text or credentials."""
    result = response.get("result") if isinstance(response, Mapping) else None
    if not isinstance(result, Mapping):
        return {"reason": "ACK_RESULT_MALFORMED"}
    diagnostic: dict[str, Any] = {"reason": "ACK_IDENTITY_REJECTED"}
    message_id = result.get("message_id")
    if isinstance(message_id, int) and not isinstance(message_id, bool) and message_id > 0:
        diagnostic["message_id"] = message_id
    chat = result.get("chat")
    if isinstance(chat, Mapping) and isinstance(chat.get("id"), (str, int)):
        diagnostic["chat_hash"] = hashlib.sha256(str(chat["id"]).encode()).hexdigest()
    text = result.get("text")
    if isinstance(text, str):
        text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        diagnostic.update(text_sha256=text_hash, text_characters=len(text))
        if text_hash != expected_hash:
            diagnostic["reason"] = "RETURNED_TEXT_HASH_MISMATCH"
    return diagnostic


def _atomic(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(dict(payload), handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


class TelegramDeliveryStore:
    """JSONL-like map persisted as one atomic JSON object."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def _read(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"schema_version": "telegram_delivery_state_v1", "deliveries": {}}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DeliveryUncertain("delivery state cannot be read safely") from exc
        if not isinstance(payload, dict):
            raise DeliveryUncertain("delivery state must be an object")
        payload.setdefault("schema_version", "telegram_delivery_state_v1")
        payload.setdefault("deliveries", {})
        if not isinstance(payload["deliveries"], dict):
            raise DeliveryUncertain("delivery records are invalid")
        return payload

    def _write(self, payload: Mapping[str, Any]) -> None:
        _atomic(self.path, payload)

    def get(self, delivery_key: str) -> dict[str, Any] | None:
        record = self._read()["deliveries"].get(str(delivery_key))
        return dict(record) if isinstance(record, Mapping) else None

    def prepare(
        self,
        delivery_key: str,
        *,
        trade_date: str,
        run_id: str,
        chunk_index: int,
        chunk_sha256: str,
        expected_plaintext_sha256: str = "",
        report_sha256: str = "",
        chat_hash: str = "",
        kind: str = "a_share_daily_report",
        canonical_reports_digest: str = "",
    ) -> dict[str, Any]:
        payload = self._read()
        key = str(delivery_key)
        existing = payload["deliveries"].get(key)
        if isinstance(existing, Mapping):
            record = dict(existing)
            expected = {
                "delivery_key": key,
                "trade_date": str(trade_date),
                "chunk_index": int(chunk_index),
                "chunk_sha256": str(chunk_sha256),
                "expected_plaintext_sha256": str(expected_plaintext_sha256),
                "report_sha256": str(report_sha256),
                "chat_hash": str(chat_hash),
                "kind": str(kind),
                "canonical_reports_digest": str(canonical_reports_digest),
            }
            # Existing records are durable identity evidence.  Missing or
            # contradictory fields are not repairable after an ambiguous API
            # call, so fail closed instead of sending a duplicate.
            for field in (
                "delivery_key", "trade_date", "run_id", "chunk_index", "chunk_sha256",
                "expected_plaintext_sha256",
                "report_sha256", "chat_hash", "kind", "canonical_reports_digest",
            ):
                value = record.get(field)
                if field == "chunk_index":
                    missing = value in (None, "")
                else:
                    missing = str(value or "").strip() == ""
                if missing:
                    raise DeliveryUncertain(f"existing delivery record missing identity: {field}")
            if str(record.get("state") or "").upper() == DeliveryState.SENT.value:
                if not str(record.get("provider_signature") or "").strip():
                    raise DeliveryUncertain("existing SENT delivery record has no provider signature")
                if not str(record.get("provider_key_id") or "").strip():
                    raise DeliveryUncertain("existing SENT delivery record has no provider key id")
            # ``run_id`` is deliberately not part of the stable delivery
            # identity.  A process restart can therefore adopt an already
            # acknowledged SENT receipt for the same report, but only after
            # every report/chat/chunk identity field has matched exactly.
            # IN_FLIGHT and UNCERTAIN records remain fail-closed: changing
            # their owner could hide an ambiguous provider request.
            for field, value in expected.items():
                actual = record.get(field)
                if field == "chunk_index":
                    try:
                        actual = int(actual)
                    except (TypeError, ValueError) as exc:
                        raise DeliveryUncertain("existing delivery chunk_index is invalid") from exc
                if str(actual) != str(value):
                    raise DeliveryUncertain(f"existing delivery identity mismatch: {field}")
            existing_run_id = str(record.get("run_id") or "")
            expected_run_id = str(run_id)
            if existing_run_id != expected_run_id:
                if str(record.get("state") or "").upper() != DeliveryState.SENT.value:
                    raise DeliveryUncertain("existing delivery run_id mismatch while outcome is unresolved")
                # The existing signature is bound to the previous run id.
                # Return it unchanged; TelegramDelivery will re-sign it with
                # the current runtime key before exposing the adopted SENT
                # record.  Never mutate a signed envelope without re-signing.
            return record
        record = {
            "delivery_key": key,
            "trade_date": str(trade_date),
            "run_id": str(run_id),
            "chunk_index": int(chunk_index),
            "chunk_sha256": str(chunk_sha256),
            "expected_plaintext_sha256": str(expected_plaintext_sha256),
            "report_sha256": str(report_sha256),
            "chat_hash": str(chat_hash),
            "kind": str(kind),
            "canonical_reports_digest": str(canonical_reports_digest),
            "state": DeliveryState.PREPARED.value,
            "prepared_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        }
        payload["deliveries"][key] = record
        self._write(payload)
        return dict(record)

    def unresolved_for_identity(
        self,
        *,
        trade_date: str,
        chat_hash: str,
        kind: str,
        run_id: str,
    ) -> list[dict[str, Any]]:
        """Return ambiguous records belonging to another run.

        A new supervisor run must never send while any prior request for the
        same chat/date/kind is IN_FLIGHT or UNCERTAIN.  The current run may
        reconcile its own record idempotently.
        """
        matches: list[dict[str, Any]] = []
        for record in self.all():
            state = str(record.get("state") or "").upper()
            if state not in {DeliveryState.IN_FLIGHT.value, DeliveryState.UNCERTAIN.value}:
                continue
            same_scope = (
                str(record.get("trade_date") or "") == str(trade_date)
                and str(record.get("kind") or "") == str(kind)
                and str(record.get("run_id") or "") != str(run_id)
            )
            # A malformed unresolved record cannot be safely scoped to a
            # different chat; fail closed rather than send around it.
            chat_matches = (
                not str(record.get("chat_hash") or "").strip()
                or str(record.get("chat_hash") or "") == str(chat_hash)
            )
            if (
                same_scope and chat_matches
            ):
                matches.append(record)
        return matches

    def transition(self, delivery_key: str, state: DeliveryState | str, **fields: Any) -> dict[str, Any]:
        target = state if isinstance(state, DeliveryState) else DeliveryState(str(state).upper())
        if target is DeliveryState.SENT:
            # SENT is a provider fact, not a generic state transition.  The
            # dedicated API below validates and persists the acknowledgement
            # identity atomically; allowing this generic path would let a
            # caller revive a run with a fabricated state flag.
            raise DeliveryProviderError(
                "SENT requires record_provider_success with a provider acknowledgement"
            )
        payload = self._read()
        key = str(delivery_key)
        existing = payload["deliveries"].get(key)
        if not isinstance(existing, Mapping):
            raise DeliveryUncertain("delivery must be PREPARED before transition")
        current = str(existing.get("state") or "")
        allowed = {
            DeliveryState.PREPARED.value: {DeliveryState.IN_FLIGHT.value},
            DeliveryState.IN_FLIGHT.value: {DeliveryState.UNCERTAIN.value},
            DeliveryState.SENT.value: set(),
            DeliveryState.UNCERTAIN.value: set(),
        }
        if target.value != current and target.value not in allowed.get(current, set()):
            raise DeliveryUncertain(f"unsafe delivery transition {current}->{target.value}")
        record = dict(existing)
        record.update(fields)
        record["state"] = target.value
        record["updated_at"] = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
        payload["deliveries"][key] = record
        self._write(payload)
        return record


    def _signed_record_envelope(
        self,
        record: Mapping[str, Any],
        *,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            message_id = record["provider_message_id"]
            if isinstance(message_id, bool):
                raise ValueError
            message_id = int(message_id)
            chunk_index = int(record["chunk_index"])
        except (KeyError, TypeError, ValueError) as exc:
            raise DeliveryProviderError("signed provider receipt identity is malformed") from exc
        if message_id <= 0:
            raise DeliveryProviderError("signed provider receipt message_id is invalid")
        return canonical_receipt_envelope(
            trade_date=str(record.get("trade_date") or ""),
            run_id=str(run_id if run_id is not None else record.get("run_id") or ""),
            delivery_key=str(record.get("delivery_key") or ""),
            chunk_index=chunk_index,
            chunk_sha256=str(record.get("chunk_sha256") or ""),
            report_sha256=str(record.get("report_sha256") or ""),
            chat_hash=str(record.get("chat_hash") or ""),
            kind=str(record.get("kind") or ""),
            canonical_reports_digest=str(record.get("canonical_reports_digest") or ""),
            message_id=message_id,
            provider_chat_hash=str(record.get("provider_chat_hash") or ""),
            provider_text_sha256=str(record.get("provider_text_sha256") or ""),
            expected_plaintext_sha256=str(record.get("expected_plaintext_sha256") or ""),
        )

    def verify_provider_success(
        self,
        delivery_key: str,
        *,
        provider_hmac_key: Any,
        provider_key_id: str | None = None,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        """Re-check a persisted SENT receipt against the current HMAC key."""

        key = str(delivery_key)
        record = self.get(key)
        if not isinstance(record, Mapping):
            raise DeliveryUncertain("delivery receipt is missing")
        if str(record.get("state") or "").upper() != DeliveryState.SENT.value:
            raise DeliveryUncertain("delivery receipt is not SENT")
        expected_key_id = receipt_hmac_key_id(provider_hmac_key)
        stored_key_id = str(record.get("provider_key_id") or "")
        if stored_key_id != expected_key_id or (
            provider_key_id not in (None, "") and str(provider_key_id) != stored_key_id
        ):
            raise DeliveryProviderError("provider receipt key id mismatch")
        if not str(record.get("expected_plaintext_sha256") or "").strip():
            raise DeliveryProviderError("provider receipt expected plaintext hash is missing")
        signature = str(record.get("provider_signature") or "")
        envelope = self._signed_record_envelope(record, run_id=run_id)
        if not verify_receipt_signature(envelope, signature, provider_hmac_key):
            raise DeliveryProviderError("provider receipt signature mismatch")
        return dict(record)

    def record_provider_success(
        self,
        delivery_key: str,
        provider_ack: Any,
        *,
        trade_date: str | None = None,
        run_id: str | None = None,
        chunk_index: int | None = None,
        chunk_sha256: str | None = None,
        report_sha256: str | None = None,
        chat_hash: str | None = None,
        kind: str | None = None,
        canonical_reports_digest: str | None = None,
        target_chat_id: str | int | None = None,
        expected_plaintext_sha256: str | None = None,
        # Compatibility alias for callers from the pre-normalization API.  It
        # is interpreted as the expected Telegram plaintext hash, never as the
        # raw HTML request hash.
        expected_text_sha256: str | None = None,
        provider_hmac_key: Any = None,
        provider_key_id: str | None = None,
    ) -> dict[str, Any]:
        """Validate a real Telegram response, sign it, and persist SENT.

        The persisted record contains only non-secret provider identity plus
        the HMAC signature/key id; the response, bot token, and HMAC key are
        never written.
        """

        key = str(delivery_key)
        expected_plaintext_hash = str(expected_plaintext_sha256 or expected_text_sha256 or "")
        payload = self._read()
        existing = payload["deliveries"].get(key)
        if not isinstance(existing, Mapping):
            raise DeliveryUncertain("delivery must be PREPARED before provider success")
        current = str(existing.get("state") or "").upper()
        if current == DeliveryState.SENT.value:
            # A replay cannot replace a durable SENT fact.  It must prove the
            # existing envelope using the current runtime key and, when a
            # response is supplied, match the same provider message.
            existing_record = self.verify_provider_success(
                key,
                provider_hmac_key=provider_hmac_key,
                provider_key_id=provider_key_id,
                run_id=str(run_id) if run_id is not None else None,
            )
            if provider_ack is not None:
                identity = _provider_ack_identity(
                    provider_ack,
                    trade_date=str(trade_date or existing_record.get("trade_date") or ""),
                    run_id=str(run_id or existing_record.get("run_id") or ""),
                    delivery_key=key,
                    chunk_index=int(chunk_index if chunk_index is not None else existing_record.get("chunk_index") or 0),
                    chunk_sha256=str(chunk_sha256 or existing_record.get("chunk_sha256") or ""),
                    report_sha256=str(report_sha256 or existing_record.get("report_sha256") or ""),
                    chat_hash=str(chat_hash or existing_record.get("chat_hash") or ""),
                    kind=str(kind or existing_record.get("kind") or ""),
                    canonical_reports_digest=str(canonical_reports_digest or existing_record.get("canonical_reports_digest") or ""),
                    target_chat_id=target_chat_id,
                    expected_plaintext_sha256=str(
                        expected_plaintext_hash
                        or existing_record.get("expected_plaintext_sha256")
                        or ""
                    ),
                )
                if int(identity["message_id"]) != int(existing_record.get("provider_message_id") or 0):
                    raise DeliveryProviderError("provider acknowledgement conflicts with existing SENT record")
            return existing_record
        if current != DeliveryState.IN_FLIGHT.value:
            raise DeliveryUncertain(f"provider success requires IN_FLIGHT delivery, got {current or '<missing>'}")
        required = {
            "trade_date": trade_date,
            "run_id": run_id,
            "chunk_index": chunk_index,
            "chunk_sha256": chunk_sha256,
            "report_sha256": report_sha256,
            "chat_hash": chat_hash,
            "kind": kind,
            "canonical_reports_digest": canonical_reports_digest,
            "target_chat_id": target_chat_id,
            "expected_plaintext_sha256": expected_plaintext_hash,
            "provider_hmac_key": provider_hmac_key,
        }
        if any(value in (None, "") for value in required.values()):
            raise DeliveryProviderError("provider success requires complete immutable delivery identity and HMAC key")
        expected = {
            "delivery_key": key,
            "trade_date": str(trade_date),
            "run_id": str(run_id),
            "chunk_index": int(chunk_index),
            "chunk_sha256": str(chunk_sha256),
            "expected_plaintext_sha256": expected_plaintext_hash,
            "report_sha256": str(report_sha256),
            "chat_hash": str(chat_hash),
            "kind": str(kind),
            "canonical_reports_digest": str(canonical_reports_digest),
        }
        for field, value in expected.items():
            actual = existing.get(field)
            if field == "chunk_index":
                try:
                    actual = int(actual)
                except (TypeError, ValueError) as exc:
                    raise DeliveryUncertain("existing delivery chunk_index is invalid") from exc
            if str(actual) != str(value):
                raise DeliveryProviderError(f"provider success identity mismatch: {field}")
        envelope = _provider_ack_identity(
            provider_ack,
            trade_date=str(trade_date),
            run_id=str(run_id),
            delivery_key=key,
            chunk_index=int(chunk_index),
            chunk_sha256=str(chunk_sha256),
            report_sha256=str(report_sha256),
            chat_hash=str(chat_hash),
            kind=str(kind),
            canonical_reports_digest=str(canonical_reports_digest),
            target_chat_id=target_chat_id,
            expected_plaintext_sha256=expected_plaintext_hash,
        )
        key_id = receipt_hmac_key_id(provider_hmac_key)
        if provider_key_id not in (None, "") and str(provider_key_id) != key_id:
            raise DeliveryProviderError("provider receipt key id does not match runtime key")
        record = dict(existing)
        record.pop("provider_ack", None)
        record.pop("provider_ack_digest", None)
        record.update(
            {
                "provider": "telegram",
                "provider_message_id": int(envelope["message_id"]),
                "provider_chat_hash": str(envelope["provider_chat_hash"]),
                "provider_text_sha256": str(envelope["provider_text_sha256"]),
                "provider_signature": sign_receipt_envelope(envelope, provider_hmac_key),
                "provider_key_id": key_id,
                "state": DeliveryState.SENT.value,
                "updated_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
            }
        )
        payload["deliveries"][key] = record
        self._write(payload)
        return record

    def rebind_provider_success(
        self,
        delivery_key: str,
        *,
        run_id: str,
        provider_hmac_key: Any,
        provider_key_id: str | None = None,
    ) -> dict[str, Any]:
        """Re-sign an adopted SENT receipt for a new supervisor run id."""

        key = str(delivery_key)
        payload = self._read()
        existing = payload["deliveries"].get(key)
        if not isinstance(existing, Mapping):
            raise DeliveryUncertain("delivery receipt is missing")
        if str(existing.get("state") or "").upper() != DeliveryState.SENT.value:
            raise DeliveryUncertain("only SENT receipts can be adopted")
        old_run_id = str(existing.get("run_id") or "")
        if old_run_id == str(run_id):
            return self.verify_provider_success(
                key,
                provider_hmac_key=provider_hmac_key,
                provider_key_id=provider_key_id,
            )
        # Verify the old envelope first when the same runtime token is still
        # available.  Adoption must not bless a corrupted JSON record.
        self.verify_provider_success(
            key,
            provider_hmac_key=provider_hmac_key,
            provider_key_id=provider_key_id,
        )
        record = dict(existing)
        record["run_id"] = str(run_id)
        record["adopted_from_run_id"] = old_run_id
        record["adoption_reference"] = key
        record["adopted_at"] = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
        envelope = self._signed_record_envelope(record)
        key_id = receipt_hmac_key_id(provider_hmac_key)
        record["provider_signature"] = sign_receipt_envelope(envelope, provider_hmac_key)
        record["provider_key_id"] = key_id
        record["updated_at"] = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
        payload["deliveries"][key] = record
        self._write(payload)
        return record

    # Explicit provider-success spelling for integrations that use verbs.
    provider_success = record_provider_success

    def all(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for key, value in self._read()["deliveries"].items():
            if not isinstance(value, Mapping):
                raise DeliveryUncertain(f"delivery record is malformed: {key}")
            records.append(dict(value))
        return records


class TelegramDelivery:
    """At-most-once delivery coordinator.

    ``send`` should return normally only after the API acknowledged the
    request.  Exceptions are recorded as UNCERTAIN and are intentionally not
    retried automatically, because repeating an ambiguous request can
    duplicate a production alert.
    """

    def __init__(self, store: TelegramDeliveryStore | str | Path) -> None:
        self.store = store if isinstance(store, TelegramDeliveryStore) else TelegramDeliveryStore(store)

    def deliver(
        self,
        *,
        trade_date: str,
        run_id: str,
        message: str,
        send: Callable[[str], Any],
        report_sha256: str = "",
        chat_hash: str = "",
        kind: str = "a_share_daily_report",
        canonical_reports_digest: str = "",
        target_chat_id: str | int | None = None,
        provider_hmac_key: Any = None,
        provider_key_id: str | None = None,
        max_chars: int = 3900,
    ) -> list[dict[str, Any]]:
        chunks = chunk_message(message, max_chars=max_chars)
        # Validate and normalize every chunk before making the first network
        # request.  This prevents a later malformed chunk from leaving a
        # partially sent report with no deterministic response identity.
        plaintext_chunks = [telegram_html_to_plaintext(chunk) for chunk in chunks]
        plaintext_hashes = [
            hashlib.sha256(text.encode("utf-8")).hexdigest()
            for text in plaintext_chunks
        ]
        results: list[dict[str, Any]] = []
        if not report_sha256:
            report_sha256 = hashlib.sha256(str(message).encode("utf-8")).hexdigest()
        if not chat_hash:
            if target_chat_id not in (None, ""):
                chat_hash = hashlib.sha256(str(target_chat_id).encode("utf-8")).hexdigest()
            else:
                chat_hash = "legacy_chat"
        if not canonical_reports_digest:
            canonical_reports_digest = hashlib.sha256(str(message).encode("utf-8")).hexdigest()
        unresolved = self.store.unresolved_for_identity(
            trade_date=trade_date,
            chat_hash=chat_hash,
            kind=kind,
            run_id=run_id,
        )
        if unresolved:
            raise DeliveryUncertain(
                "unresolved Telegram delivery exists for chat/date/kind; operator reconciliation required"
            )
        for index, chunk in enumerate(chunks):
            key = stable_delivery_key(
                trade_date=trade_date,
                run_id=run_id,
                chunk_index=index,
                chunk_text=chunk,
                report_sha256=report_sha256,
                chat_hash=chat_hash,
                kind=kind,
                canonical_reports_digest=canonical_reports_digest,
            )
            chunk_hash = hashlib.sha256(chunk.encode("utf-8")).hexdigest()
            record = self.store.prepare(
                key,
                trade_date=trade_date,
                run_id=run_id,
                chunk_index=index,
                chunk_sha256=chunk_hash,
                expected_plaintext_sha256=plaintext_hashes[index],
                report_sha256=report_sha256,
                chat_hash=chat_hash,
                kind=kind,
                canonical_reports_digest=canonical_reports_digest,
            )
            state = str(record.get("state") or "")
            if state == DeliveryState.SENT.value:
                try:
                    if str(record.get("run_id") or "") != str(run_id):
                        record = self.store.rebind_provider_success(
                            key,
                            run_id=str(run_id),
                            provider_hmac_key=provider_hmac_key,
                            provider_key_id=provider_key_id,
                        )
                    else:
                        record = self.store.verify_provider_success(
                            key,
                            provider_hmac_key=provider_hmac_key,
                            provider_key_id=provider_key_id,
                        )
                except DeliveryUncertain:
                    # A persisted SENT row whose signature cannot be proven is
                    # not safe to reinterpret or resend.
                    raise
                results.append(record)
                continue
            if state in {DeliveryState.IN_FLIGHT.value, DeliveryState.UNCERTAIN.value}:
                # At-most-once default: operator reconciliation is required.
                results.append(record)
                break
            self.store.transition(key, DeliveryState.IN_FLIGHT)
            try:
                response = send(chunk)
            except Exception as exc:
                # Persist only a typed, non-secret failure context.  Exception
                # text, URLs, response bodies and message content are omitted.
                record = self.store.transition(
                    key,
                    DeliveryState.UNCERTAIN,
                    error_type=type(exc).__name__,
                    error_context=_delivery_error_context(
                        exc,
                        stage="send_request",
                    ),
                )
                results.append(record)
                break
            try:
                record = self.store.record_provider_success(
                    key,
                    response,
                    trade_date=trade_date,
                    run_id=run_id,
                    chunk_index=index,
                    chunk_sha256=chunk_hash,
                    report_sha256=report_sha256,
                    chat_hash=chat_hash,
                    kind=kind,
                    canonical_reports_digest=canonical_reports_digest,
                    target_chat_id=target_chat_id,
                    expected_plaintext_sha256=plaintext_hashes[index],
                    provider_hmac_key=provider_hmac_key,
                    provider_key_id=provider_key_id,
                )
            except DeliveryUncertain as exc:
                # The provider may have accepted a request even when its
                # acknowledgement is malformed.  Preserve the durable
                # IN_FLIGHT/UNCERTAIN barrier and never synthesize SENT.
                record = self.store.transition(
                    key,
                    DeliveryState.UNCERTAIN,
                    error_type=type(exc).__name__,
                    error_context=_delivery_error_context(
                        exc,
                        stage="provider_ack",
                    ),
                    provider_ack_diagnostic=_provider_ack_diagnostic(response, plaintext_hashes[index]),
                )
                results.append(record)
                break
            results.append(record)
        return results


def deliver_chunks(
    *,
    store_path: str | Path,
    trade_date: str,
    run_id: str,
    message: str,
    send: Callable[[str], Any],
    report_sha256: str = "",
    chat_hash: str = "",
    kind: str = "a_share_daily_report",
    canonical_reports_digest: str = "",
    target_chat_id: str | int | None = None,
    provider_hmac_key: Any = None,
    provider_key_id: str | None = None,
    max_chars: int = 3900,
) -> list[dict[str, Any]]:
    return TelegramDelivery(store_path).deliver(
        trade_date=trade_date,
        run_id=run_id,
        message=message,
        send=send,
        report_sha256=report_sha256,
        chat_hash=chat_hash,
        kind=kind,
        canonical_reports_digest=canonical_reports_digest,
        target_chat_id=target_chat_id,
        provider_hmac_key=provider_hmac_key,
        provider_key_id=provider_key_id,
        max_chars=max_chars,
    )


__all__ = [
    "DeliveryState",
    "DeliveryUncertain",
    "DeliveryProviderError",
    "TELEGRAM_RECEIPT_HMAC_DOMAIN",
    "TELEGRAM_RECEIPT_SCHEMA",
    "TelegramDelivery",
    "TelegramDeliveryStore",
    "canonical_receipt_envelope",
    "chunk_message",
    "derive_receipt_hmac_key",
    "deliver_chunks",
    "receipt_hmac_key_id",
    "sign_receipt_envelope",
    "stable_delivery_key",
    "telegram_html_to_plaintext",
    "verify_receipt_signature",
]
