"""Local-only notification consumer for committed MT5 fractal displays."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from local_desktop_alert import submit_windows_notice as show_windows_balloon
from mt5_sync_support.fractal_publication import validate_fractal_bsp_display
from mt5_sync_support.minute_monitor import reserve_formal_notice


STATE_SCHEMA = "mt5_local_marker_notification_state_v2"
_REVISION_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    return dict(payload) if isinstance(payload, Mapping) else {}


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        temporary.write_text(
            json.dumps(dict(payload), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def _display_and_receipt_paths(result: Mapping[str, Any]) -> tuple[Path, Path] | None:
    published = dict(result.get("published_paths") or {})
    display_text = str(
        published.get("local:fractal_bsp")
        or published.get("local_fractal_bsp")
        or ""
    )
    receipt_text = str(
        published.get("local:publication_receipt")
        or published.get("local_publication_receipt")
        or ""
    )
    if display_text and receipt_text:
        return Path(display_text), Path(receipt_text)
    audit_text = str(result.get("high_level_engine_manifest_path") or "")
    if not audit_text:
        return None
    audit_path = Path(audit_text)
    if not audit_path.is_file() or audit_path.parent.name != "sidepath_audit":
        return None
    symbol_dir = audit_path.parent.parent
    stub = symbol_dir.name
    return (
        symbol_dir / f"{stub}_fractal_bsp.json",
        symbol_dir / f"{stub}_L0_to_L4_publication_receipt.json",
    )


def _validate_committed_display(
    *, result: Mapping[str, Any], display_path: Path, receipt_path: Path
) -> tuple[dict[str, Any] | None, str]:
    if not display_path.is_file() or not receipt_path.is_file():
        return None, "committed_display_or_receipt_missing"
    try:
        display = _load_json(display_path)
        receipt = _load_json(receipt_path)
    except (OSError, ValueError):
        return None, "committed_display_or_receipt_unreadable"
    generation = str(receipt.get("generation") or "")
    if (
        receipt.get("schema_version") != "sidepath_publication_receipt_v2"
        or not _REVISION_RE.fullmatch(generation)
    ):
        return None, "publication_receipt_generation_invalid"
    binding = next(
        (
            dict(row)
            for row in receipt.get("required_files") or []
            if isinstance(row, Mapping)
            and row.get("scope") == "local"
            and row.get("name") == display_path.name
        ),
        None,
    )
    if binding is None or str(binding.get("generation") or "") != generation:
        return None, "display_not_bound_to_receipt_generation"
    try:
        if (
            int(binding.get("size") or -1) != display_path.stat().st_size
            or str(binding.get("sha256") or "") != _sha256_file(display_path)
        ):
            return None, "display_bytes_do_not_match_receipt"
    except OSError:
        return None, "display_stat_failed"
    if str(display.get("source_generation_revision") or "") != generation:
        return None, "display_source_generation_mismatch"
    symbol = str(result.get("symbol") or "")
    base_level = str(result.get("base_level") or "")
    if display.get("symbol") != symbol or display.get("base_level") != base_level:
        return None, "display_scope_mismatch"
    errors = validate_fractal_bsp_display(
        display,
        generation,
        expected_symbol=symbol,
        expected_base_level=base_level,
    )
    if errors:
        return None, "display_contract_invalid:" + ";".join(errors[:3])
    return display, ""


def collect_committed_display_alerts(
    manifest: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, str]], set[str]]:
    alerts: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    successful_scopes: set[str] = set()
    for raw_result in manifest.get("results") or []:
        result = dict(raw_result or {})
        if result.get("ok") is not True or result.get("status") != "ok":
            continue
        symbol = str(result.get("symbol") or "")
        base_level = str(result.get("base_level") or "")
        scope = f"{symbol}|{base_level}"
        paths = _display_and_receipt_paths(result)
        if paths is None:
            failures.append({"scope": scope, "reason": "committed_display_paths_unavailable"})
            continue
        display, reason = _validate_committed_display(
            result=result, display_path=paths[0], receipt_path=paths[1]
        )
        if display is None:
            failures.append({"scope": scope, "reason": reason})
            continue
        successful_scopes.add(scope)
        generation = str(display.get("source_generation_revision") or "")
        for stage, lane in (("warning", "warning_markers"), ("formal", "markers")):
            for raw_marker in display.get(lane) or []:
                marker = dict(raw_marker or {})
                token = str(marker.get("alert_token") or "")
                stage_valid = (
                    stage == "warning"
                    and marker.get("state") == "WARNING"
                    and marker.get("formal_bsp") is False
                ) or (
                    stage == "formal"
                    and marker.get("state") == "TRIGGERED"
                    and marker.get("formal_bsp") is True
                )
                if not token or marker.get("alert_eligible") is not True or not stage_valid:
                    continue
                alerts.append(
                    {
                        "identity": f"{stage}|{token}",
                        "scope": scope,
                        "stage": stage,
                        "alert_token": token,
                        "generation": generation,
                        "display_revision": str(display.get("revision") or ""),
                        "symbol": symbol,
                        "base_level": base_level,
                        "side": str(marker.get("side") or ""),
                        "bsp_code": str(marker.get("display_code") or marker.get("bsp_code") or ""),
                        "time": str(marker.get("signal_time") or ""),
                        "price": marker.get("signal_price"),
                        "event_time": str(marker.get("event_time") or ""),
                        "event_price": marker.get("event_price"),
                        "fractal_confirmation_time": str(marker.get("fractal_confirmation_time") or ""),
                        "invalidation_price": marker.get("invalidation_price"),
                        "headline_cn": str(marker.get("headline_cn") or ""),
                    }
                )
    return list({str(item["identity"]): item for item in alerts}.values()), failures, successful_scopes


def _notification_text(items: Sequence[Mapping[str, Any]]) -> tuple[str, str]:
    title = f"MT5 当下买卖点：{len(items)} 个新提示"
    lines: list[str] = []
    for item in items[:8]:
        side = "买" if str(item.get("side") or "").lower() == "buy" else "卖"
        stage = "触发" if item.get("stage") == "formal" else "预警"
        inv = item.get("invalidation_price")
        inv_part = f" | 失效线 {float(inv):g}" if isinstance(inv, (int, float)) else ""
        lines.append(
            f"{item.get('symbol')} {stage}{side} {item.get('bsp_code')} "
            f"{item.get('time')} @ {float(item.get('price') or 0):g}{inv_part}"
        )
    if len(items) > 8:
        lines.append(f"另有 {len(items) - 8} 个")
    return title, "\n".join(lines)


def notify_committed_local_markers(
    *,
    manifest: Mapping[str, Any],
    state_path: Path,
    notifier: Callable[[str, str], bool] = show_windows_balloon,
) -> dict[str, Any]:
    items, scan_failures, successful_scopes = collect_committed_display_alerts(manifest)
    fast_root = Path(state_path).parent / "mt5_minute_signals" / "state"
    fast_notified: list[dict[str, Any]] = []
    if fast_root.is_dir():
        for path in fast_root.glob("*.json"):
            try:
                fast_notified.extend(
                    dict(item) for item in (_load_json(path).get("fast_notified") or [])
                    if isinstance(item, Mapping)
                )
            except (OSError, ValueError, json.JSONDecodeError):
                continue
    def duplicates_fast_warning(item: Mapping[str, Any]) -> bool:
        if item.get("stage") != "warning":
            return False
        deep_fractal = str(
            item.get("fractal_confirmation_time") or item.get("event_time") or ""
        )
        if not deep_fractal:
            return False
        return any(
            row.get("stage") in ("warning", "formal")
            and row.get("symbol") == item.get("symbol")
            and row.get("code") == item.get("bsp_code")
            and row.get("side") == item.get("side")
            and bool(row.get("fractal_time"))
            and row.get("fractal_time") == deep_fractal
            and isinstance(row.get("price"), (int, float))
            and isinstance(item.get("event_price"), (int, float))
            and abs(float(row["price"]) - float(item["event_price"])) <= 1e-8
            for row in fast_notified
        )
    suppressed_fast = [item for item in items if duplicates_fast_warning(item)]
    items = [item for item in items if not duplicates_fast_warning(item)]
    state = _load_json(state_path)
    if state.get("schema") != STATE_SCHEMA:
        state = {"schema": STATE_SCHEMA, "initialized_scopes": [], "records": {}, "scan_log": []}
    initialized = {str(value) for value in state.get("initialized_scopes") or []}
    records = {
        str(key): dict(value)
        for key, value in dict(state.get("records") or {}).items()
        if isinstance(value, Mapping)
    }
    current = {str(item["identity"]): item for item in items}
    scanned_at = datetime.now().isoformat(timespec="seconds")
    newly_initialized = successful_scopes - initialized
    for identity, item in current.items():
        if str(item["scope"]) in newly_initialized and identity not in records:
            records[identity] = {
                **item,
                "delivery_status": "PRIMED",
                "first_seen_at": scanned_at,
            }
    initialized.update(successful_scopes)
    pending = [
        item
        for identity, item in current.items()
        if identity not in records and str(item["scope"]) in initialized
    ]
    # Only actual send attempts participate. Priming a new scope must not
    # consume a fresh minute alert. The first writer wins in either order.
    reserved_elsewhere = []
    for item in pending:
        if item["stage"] != "formal" or item["base_level"] != "1M":
            continue
        if not reserve_formal_notice(
            fast_root.parent, symbol=item["symbol"], code=item["bsp_code"], side=item["side"],
            fractal_time=item["fractal_confirmation_time"], price=item["event_price"], source="committed",
        ):
            reserved_elsewhere.append(item["identity"])
            records[item["identity"]] = {
                **item, "delivery_status": "ALREADY_RESERVED", "first_seen_at": scanned_at,
            }
    pending = [item for item in pending if item["identity"] not in reserved_elsewhere]
    scan_log = list(state.get("scan_log") or [])
    scan_log.append(
        {
            "at": scanned_at,
            "candidate_count": len(items),
            "newly_initialized_scopes": sorted(newly_initialized),
            "suppressed_fast_warning_count": len(suppressed_fast),
            "suppressed_formal_count": len(reserved_elsewhere),
            "failures": scan_failures,
        }
    )
    state.update(
        initialized_scopes=sorted(initialized),
        records=records,
        scan_log=scan_log[-200:],
    )
    if not pending:
        _atomic_write_json(state_path, state)
        return {
            "enabled": True,
            "notified": False,
            "reason": "scope_primed" if newly_initialized else "no_new_signal",
            "candidate_count": len(items),
            "scan_failures": scan_failures,
            "newly_initialized_scopes": sorted(newly_initialized),
            "suppressed_fast_warning_count": len(suppressed_fast),
            "suppressed_formal_count": len(reserved_elsewhere),
        }

    for item in pending:
        records[str(item["identity"])] = {
            **item,
            "delivery_status": "RESERVED",
            "first_seen_at": scanned_at,
        }
    state["records"] = records
    _atomic_write_json(state_path, state)
    title, body = _notification_text(pending)
    try:
        displayed = bool(notifier(title, body))
        failure = "" if displayed else "local_notification_unavailable"
    except Exception as exc:
        displayed = False
        failure = f"{type(exc).__name__}: {exc}"
    completed_at = datetime.now().isoformat(timespec="seconds")
    for item in pending:
        record = records[str(item["identity"])]
        record["delivery_status"] = "ACCEPTED" if displayed else "FAILED"
        record["completed_at"] = completed_at
        if failure:
            record["failure"] = failure
    state["records"] = records
    _atomic_write_json(state_path, state)
    return {
        "enabled": True,
        "notified": displayed,
        "reason": "accepted" if displayed else "local_notification_unavailable",
        "candidate_count": len(items),
        "new_count": len(pending),
        "scan_failures": scan_failures,
        "suppressed_fast_warning_count": len(suppressed_fast),
        "suppressed_formal_count": len(reserved_elsewhere),
    }


def apply_local_marker_notifications_to_cycle_manifest(
    *,
    manifest: dict[str, Any],
    enabled: bool,
    state_path: Path,
    allow_delivery: bool,
    notifier: Callable[[str, str], bool] = show_windows_balloon,
) -> dict[str, Any]:
    if not enabled:
        result = {"enabled": False, "notified": False, "reason": "disabled"}
    elif not allow_delivery:
        result = {"enabled": True, "notified": False, "reason": "run_once_delivery_disabled"}
    else:
        try:
            result = notify_committed_local_markers(
                manifest=manifest, state_path=state_path, notifier=notifier
            )
        except Exception as exc:
            result = {
                "enabled": True,
                "notified": False,
                "reason": "consumer_failed",
                "failure": f"{type(exc).__name__}: {exc}",
            }
    manifest["local_marker_notifications"] = result
    return result


__all__ = [
    "apply_local_marker_notifications_to_cycle_manifest",
    "collect_committed_display_alerts",
    "notify_committed_local_markers",
    "show_windows_balloon",
]
