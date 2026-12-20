"""Formal MT5 display contract for divergence/fractal buy and sell points.

This module publishes markers only.  It does not expose an EA action, revive
the retired BSP live flow, or claim that the owning movement has completed.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from mt5_sync_support.sidepath_transaction import SidepathPublicationTransaction


FRACTAL_BSP_SCHEMA = "mt5_fractal_bsp_v1"
ANALYSIS_PATH = "v70_right_edge_live_bsp"
_REVISION_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_CODE_TO_SIDE = {
    "1B": "buy", "1S": "sell",
    "2B": "buy", "2S": "sell",
    "3B": "buy", "3S": "sell",
    "2B+3B": "buy", "2S+3S": "sell",
}
_WARNING_CODE_TO_SIDE = {
    **_CODE_TO_SIDE, "PZBC_B": "buy", "PZBC_S": "sell", "L0_PZBC_B": "buy", "L0_PZBC_S": "sell",
}


def _canonical_revision(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _parse_financial_time(value: Any) -> datetime | None:
    """Parse one timezone-free event clock into a directly comparable value."""

    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    for pattern in ("%Y.%m.%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, pattern)
        except ValueError:
            pass
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is None else None


def build_fractal_bsp_display(
    *,
    markers: Sequence[Mapping[str, Any]] = (),
    warning_markers: Sequence[Mapping[str, Any]] = (),
    near_markers: Sequence[Mapping[str, Any]] = (),
    live_bsp_panel: Mapping[str, Any] | None = None,
    status: str = "ok",
    reason: str = "",
    symbol: str,
    base_level: str,
    source_generation_revision: str,
) -> dict[str, Any]:
    """Build one canonical non-executable marker payload.

    ``status='unavailable'`` is the safe placeholder and requires no markers.
    The payload revision covers the complete display contract except itself.
    """

    payload: dict[str, Any] = {
        "schema_version": FRACTAL_BSP_SCHEMA,
        "status": str(status),
        "symbol": str(symbol),
        "base_level": str(base_level),
        "target_level": "L1",
        "analysis_path": ANALYSIS_PATH,
        "source_generation_revision": str(source_generation_revision),
        "execution_allowed": False,
        "formal_bsp": True,
        "formal_completion": False,
        "markers": [dict(row) for row in markers],
        "history_markers": [],  # wire-format field; never a live input
        "warning_markers": [dict(row) for row in warning_markers],
        "near_markers": [dict(row) for row in near_markers],
    }
    if isinstance(live_bsp_panel, Mapping) and live_bsp_panel:
        payload["live_bsp_panel"] = dict(live_bsp_panel)
    if reason:
        payload["reason"] = str(reason)
    payload["revision"] = _canonical_revision(payload)
    errors = validate_fractal_bsp_display(
        payload,
        source_generation_revision,
        expected_symbol=symbol,
        expected_base_level=base_level,
    )
    if errors:
        raise ValueError("invalid MT5 fractal BSP display: " + "; ".join(errors))
    return payload


def validate_fractal_bsp_display(
    payload: Mapping[str, Any] | Any,
    expected_generation: str,
    expected_symbol: str | None = None,
    expected_base_level: str | None = None,
) -> list[str]:
    """Return deterministic contract errors for one MT5 marker payload."""

    if not isinstance(payload, Mapping):
        return ["payload must be object"]
    errors: list[str] = []
    if payload.get("schema_version") != FRACTAL_BSP_SCHEMA:
        errors.append(f"schema_version must equal {FRACTAL_BSP_SCHEMA}")
    if payload.get("target_level") != "L1":
        errors.append("target_level must equal L1")
    if payload.get("analysis_path") != ANALYSIS_PATH:
        errors.append(f"analysis_path must equal {ANALYSIS_PATH}")

    status = payload.get("status")
    if status not in {"ok", "unavailable"}:
        errors.append("status must be ok or unavailable")

    symbol = payload.get("symbol")
    base_level = payload.get("base_level")
    if not isinstance(symbol, str) or not symbol.strip():
        errors.append("symbol must be non-empty string")
    elif expected_symbol is not None and symbol != str(expected_symbol):
        errors.append("symbol does not match publication symbol")
    if not isinstance(base_level, str) or not base_level.strip():
        errors.append("base_level must be non-empty string")
    elif expected_base_level is not None and base_level != str(expected_base_level):
        errors.append("base_level does not match publication base_level")

    expected_generation = str(expected_generation or "")
    source_generation = payload.get("source_generation_revision")
    if not _REVISION_RE.fullmatch(expected_generation):
        errors.append("expected generation revision must be sha256 hex")
    if not isinstance(source_generation, str) or not _REVISION_RE.fullmatch(
        source_generation
    ):
        errors.append("source_generation_revision must be sha256 hex")
    elif source_generation != expected_generation:
        errors.append("source_generation_revision does not match generation")

    if payload.get("execution_allowed") is not False:
        errors.append("execution_allowed must be false")
    if payload.get("formal_bsp") is not True:
        errors.append("formal_bsp must be true")
    if payload.get("formal_completion") is not False:
        errors.append("formal_completion must be false")
    if payload.get("replay_only") is True:
        errors.append("replay_only payload cannot be published as formal marker")

    markers = payload.get("markers")
    if not isinstance(markers, list):
        errors.append("markers must be array")
        markers = []
    if status == "unavailable" and markers:
        errors.append("unavailable payload must not contain markers")

    event_ids: set[str] = set()
    for index, marker in enumerate(markers):
        label = f"markers[{index}]"
        if not isinstance(marker, Mapping):
            errors.append(f"{label} must be object")
            continue
        event_id = marker.get("event_id")
        if not isinstance(event_id, str) or not event_id.strip():
            errors.append(f"{label}.event_id must be non-empty string")
        elif event_id in event_ids:
            errors.append(f"{label}.event_id must be unique")
        else:
            event_ids.add(event_id)

        bsp_code = marker.get("bsp_code")
        side = marker.get("side")
        if bsp_code not in _CODE_TO_SIDE:
            errors.append(
                f"{label}.bsp_code must be one of "
                + ", ".join(_CODE_TO_SIDE)
            )
        elif side != _CODE_TO_SIDE[bsp_code]:
            errors.append(f"{label}.side does not match bsp_code")
        parsed_times: dict[str, datetime] = {}
        if marker.get("target_level") != "L1":
            errors.append(f"{label}.target_level must equal L1")
        for field in (
            "signal_time",
            "event_time",
            "fractal_confirmation_time",
            "evidence_confirmation_time",
            "confirmation_time",
        ):
            value = marker.get(field)
            parsed = _parse_financial_time(value)
            if parsed is None:
                errors.append(
                    f"{label}.{field} must be parseable timezone-free financial time"
                )
            else:
                parsed_times[field] = parsed
        if marker.get("state") != "TRIGGERED":
            errors.append(f"{label}.state must be TRIGGERED")
        if len(parsed_times) == 5 and not (
            parsed_times["event_time"]
            <= parsed_times["fractal_confirmation_time"]
            <= parsed_times["evidence_confirmation_time"]
            <= parsed_times["confirmation_time"]
            <= parsed_times["signal_time"]
        ):
            errors.append(
                f"{label} times must satisfy event_time <= "
                "fractal_confirmation_time <= evidence_confirmation_time <= "
                "confirmation_time <= signal_time"
            )
        for field in ("signal_price", "event_price"):
            if not _is_finite_number(marker.get(field)):
                errors.append(f"{label}.{field} must be finite number")

        marker_execution = marker.get("execution_allowed")
        if marker_execution is not None and marker_execution is not False:
            errors.append(f"{label}.execution_allowed cannot authorize execution")
        marker_completion = marker.get("formal_completion")
        if marker_completion is not None and marker_completion is not False:
            errors.append(f"{label}.formal_completion cannot claim completion")
        if marker.get("replay_only") is True:
            errors.append(f"{label}.replay_only cannot be published as formal marker")
        if "formal_bsp" in marker and marker.get("formal_bsp") is not True:
            errors.append(f"{label}.formal_bsp must be true when present")

    if payload.get("history_markers", []) != []:
        errors.append("historical markers are not part of the live display")

    warning_markers = payload.get("warning_markers", [])
    if not isinstance(warning_markers, list):
        errors.append("warning_markers must be array")
        warning_markers = []
    if status == "unavailable" and warning_markers:
        errors.append("unavailable payload must not contain warning_markers")
    for index, marker in enumerate(warning_markers):
        label = f"warning_markers[{index}]"
        if not isinstance(marker, Mapping):
            errors.append(f"{label} must be object")
            continue
        event_id = marker.get("event_id")
        if not isinstance(event_id, str) or not event_id.strip():
            errors.append(f"{label}.event_id must be non-empty string")
        elif event_id in event_ids:
            errors.append(f"{label}.event_id must be unique across marker lanes")
        else:
            event_ids.add(event_id)
        code = marker.get("bsp_code")
        if code not in _WARNING_CODE_TO_SIDE or marker.get("side") != _WARNING_CODE_TO_SIDE.get(code):
            errors.append(f"{label}.side must match a supported bsp_code")
        expected_level = "L0" if code in ("L0_PZBC_B", "L0_PZBC_S") else "L1"
        if marker.get("target_level") != expected_level:
            errors.append(f"{label}.target_level must equal {expected_level}")
        if (
            marker.get("state") != "WARNING"
            or marker.get("formal_bsp") is not False
            or marker.get("revocable") is not True
            or marker.get("execution_allowed") is not False
        ):
            errors.append(f"{label} must be revocable non-formal WARNING")
        if marker.get("replay_only") is True:
            errors.append(f"{label}.replay_only cannot be shown as live warning")
        signal_time = _parse_financial_time(marker.get("signal_time"))
        event_time = _parse_financial_time(marker.get("event_time"))
        evidence_time = _parse_financial_time(marker.get("evidence_time"))
        if signal_time is None or event_time is None or evidence_time is None:
            errors.append(
                f"{label} times must be parseable timezone-free financial time"
            )
        elif not event_time <= evidence_time <= signal_time:
            errors.append(
                f"{label} times must satisfy event_time <= evidence_time <= signal_time"
            )
        for field in ("signal_price", "event_price"):
            if not _is_finite_number(marker.get(field)):
                errors.append(f"{label}.{field} must be finite number")
        if not isinstance(marker.get("warning_reason"), str) or not marker.get("warning_reason"):
            errors.append(f"{label}.warning_reason must be non-empty string")

    near_markers = payload.get("near_markers")
    if not isinstance(near_markers, list):
        errors.append("near_markers must be array")
        near_markers = []
    if status == "unavailable" and near_markers:
        errors.append("unavailable payload must not contain near_markers")
    for index, marker in enumerate(near_markers):
        label = f"near_markers[{index}]"
        if not isinstance(marker, Mapping):
            errors.append(f"{label} must be object")
            continue
        event_id = marker.get("event_id")
        if not isinstance(event_id, str) or not event_id.strip():
            errors.append(f"{label}.event_id must be non-empty string")
        elif event_id in event_ids:
            errors.append(f"{label}.event_id must be unique across both lanes")
        else:
            event_ids.add(event_id)
        code = marker.get("bsp_code")
        if code not in _CODE_TO_SIDE or marker.get("side") != _CODE_TO_SIDE.get(code):
            errors.append(f"{label}.side must match a supported bsp_code")
        if marker.get("target_level") != "L1":
            errors.append(f"{label}.target_level must equal L1")
        if marker.get("formal_bsp") is not False or marker.get("state") != "NEAR":
            errors.append(f"{label} must be a non-formal NEAR marker")
        if not isinstance(marker.get("missing_confirmation"), list) or not marker.get("missing_confirmation"):
            errors.append(f"{label}.missing_confirmation must be a non-empty array")
        if _parse_financial_time(marker.get("event_time")) is None:
            errors.append(f"{label}.event_time must be parseable timezone-free financial time")
        if not _is_finite_number(marker.get("event_price")):
            errors.append(f"{label}.event_price must be finite number")

    revision = payload.get("revision")
    if not isinstance(revision, str) or not _REVISION_RE.fullmatch(revision):
        errors.append("revision must be sha256 hex")
    else:
        expected_revision = _canonical_revision(
            {key: value for key, value in payload.items() if key != "revision"}
        )
        if revision != expected_revision:
            errors.append("revision does not match canonical payload")
    return errors


def stage_fractal_bsp_display(
    *,
    display: Mapping[str, Any],
    mt5_dir: Path | str,
    stub: str,
    publication_journal: dict[str, Any],
    source_generation_revision: str,
    symbol: str,
    base_level: str,
) -> Path:
    """Publish the display inside the active sidepath transaction group."""

    errors = validate_fractal_bsp_display(
        display,
        source_generation_revision,
        expected_symbol=symbol,
        expected_base_level=base_level,
    )
    if errors:
        raise ValueError("invalid MT5 fractal BSP display: " + "; ".join(errors))
    if not isinstance(publication_journal, dict):
        raise TypeError("fractal BSP display requires mutable publication journal")
    group = publication_journal.get("transaction_group")
    if not isinstance(group, Mapping):
        raise RuntimeError("fractal BSP display requires publication transaction group")

    transaction = SidepathPublicationTransaction(
        Path(mt5_dir), stub=str(stub), label="fractal_bsp_display"
    )
    transaction.bind_transaction_group(group)
    # Registration precedes the rename so group rollback can always find it.
    publication_journal["transactions"] = [
        *publication_journal.get("transactions", []),
        {"canonical_transaction": transaction},
    ]
    destination = Path(mt5_dir) / f"{stub}_fractal_bsp.json"
    staged = transaction.stage_json(destination, dict(display))
    legacy_destination = Path(mt5_dir) / f"{stub}_bsp_chart.json"
    # The verified publication receipt still binds this filename. Clear old
    # charts atomically without copying a live trigger into a historical lane.
    legacy_payload: dict[str, Any] = {
        "schema_version": "chan_mt5_bsp_chart_v1",
        "symbol": str(symbol),
        "base_level": str(base_level),
        "display_only": True,
        "status": "unavailable",
        "reason": "use_v70_live_bsp",
        "sample_kind": "snapshot",
        "source_generation_revision": str(source_generation_revision),
        "analysis_path": ANALYSIS_PATH,
        "history": [],
        "predictions": [],
    }
    legacy_payload["revision"] = _canonical_revision(legacy_payload)
    legacy_staged = transaction.stage_json(legacy_destination, legacy_payload)
    transaction.commit([(staged, destination), (legacy_staged, legacy_destination)])
    return destination


__all__ = [
    "FRACTAL_BSP_SCHEMA",
    "ANALYSIS_PATH",
    "build_fractal_bsp_display",
    "stage_fractal_bsp_display",
    "validate_fractal_bsp_display",
]
