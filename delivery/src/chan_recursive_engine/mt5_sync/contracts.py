from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

from .paths import build_symbol_level_stub


REQUIRED_MT5_JSON_SUFFIXES = (
    "L0",
    "L1",
    "L2",
    "L1_centers",
    "L2_centers",
    "bsp_flow",
    "ea_signal",
)


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _missing_keys(payload: dict[str, Any], required: Sequence[str]) -> list[str]:
    return [key for key in required if key not in payload]


def _validate_segments(path: Path) -> list[str]:
    payload = _load_json(path)
    segments = payload.get("segments")
    if not isinstance(segments, list):
        return [f"{path.name}: missing top-level segments[]"]
    errors: list[str] = []
    for idx, item in enumerate(segments[:50]):
        if not isinstance(item, dict):
            errors.append(f"{path.name}: segments[{idx}] is not object")
            continue
        missing = _missing_keys(item, ("t1", "p1", "t2", "p2", "is_sure"))
        if missing:
            errors.append(f"{path.name}: segments[{idx}] missing {missing}")
    return errors


def _validate_centers(path: Path, expected_level: str) -> list[str]:
    payload = _load_json(path)
    errors: list[str] = []
    if payload.get("schema_version") != "mt5_centers_v1":
        errors.append(f"{path.name}: schema_version != mt5_centers_v1")
    if payload.get("level") != expected_level:
        errors.append(f"{path.name}: level != {expected_level}")
    if "layers" in payload:
        errors.append(f"{path.name}: must not use legacy layers")
    centers = payload.get("centers")
    if not isinstance(centers, list):
        return errors + [f"{path.name}: missing top-level centers[]"]
    for idx, item in enumerate(centers[:50]):
        if not isinstance(item, dict):
            errors.append(f"{path.name}: centers[{idx}] is not object")
            continue
        missing = _missing_keys(item, ("start_time", "end_time", "zd", "zg"))
        if missing:
            errors.append(f"{path.name}: centers[{idx}] missing {missing}")
    return errors


def _validate_bsp_flow(path: Path) -> list[str]:
    payload = _load_json(path)
    errors: list[str] = []
    if payload.get("schema_version") != "mt5_l2_l1_l0_bsp_flow_v1":
        errors.append(f"{path.name}: schema_version != mt5_l2_l1_l0_bsp_flow_v1")
    if payload.get("status") not in {"ok", "error"}:
        errors.append(f"{path.name}: status must be ok/error")
    for key in ("selected_case", "recent_cases", "cases"):
        if key not in payload:
            errors.append(f"{path.name}: missing {key}")
    return errors


def _validate_ea_signal(path: Path) -> list[str]:
    payload = _load_json(path)
    errors: list[str] = []
    if payload.get("schema_version") != "mt5_ea_signal_v1":
        errors.append(f"{path.name}: schema_version != mt5_ea_signal_v1")
    if payload.get("status") not in {"ok", "no_signal", "source_error"}:
        errors.append(f"{path.name}: status must be ok/no_signal/source_error")
    signal = payload.get("signal")
    if not isinstance(signal, dict):
        return errors + [f"{path.name}: signal must be object"]
    if payload.get("status") == "ok":
        missing = _missing_keys(
            signal,
            (
                "signal_id",
                "side",
                "action",
                "setup_type",
                "anchor_time",
                "anchor_price",
                "entry_price",
                "stop_loss",
                "take_profit_1",
                "take_profit_2",
                "risk_price",
                "quality_multiplier",
                "expire_minutes",
            ),
        )
        if missing:
            errors.append(f"{path.name}: signal missing {missing}")
    return errors


def validate_mt5_json_contracts(
    *,
    files_dir: str | Path,
    symbols: Sequence[str],
    base_levels: Sequence[str],
) -> dict[str, Any]:
    root = Path(files_dir)
    errors: list[str] = []
    stubs = [build_symbol_level_stub(symbol, base_level) for symbol in symbols for base_level in base_levels]
    summary: dict[str, Any] = {
        "schema_version": "mt5_json_contract_validation_v1",
        "files_dir": str(root),
        "stub_count": int(len(stubs)),
        "complete_count": 0,
        "errors": errors,
        "stubs": {},
    }
    for stub in stubs:
        stub_info: dict[str, Any] = {"missing": [], "statuses": {}}
        for suffix in REQUIRED_MT5_JSON_SUFFIXES:
            path = root / f"{stub}_{suffix}.json"
            if not path.exists():
                stub_info["missing"].append(suffix)
                errors.append(f"{stub}: missing {suffix}")
        if not stub_info["missing"]:
            summary["complete_count"] += 1
            for suffix in ("L0", "L1", "L2"):
                errors.extend(_validate_segments(root / f"{stub}_{suffix}.json"))
            errors.extend(_validate_centers(root / f"{stub}_L1_centers.json", "L1"))
            errors.extend(_validate_centers(root / f"{stub}_L2_centers.json", "L2"))
            errors.extend(_validate_bsp_flow(root / f"{stub}_bsp_flow.json"))
            errors.extend(_validate_ea_signal(root / f"{stub}_ea_signal.json"))
            bsp_payload = _load_json(root / f"{stub}_bsp_flow.json")
            ea_payload = _load_json(root / f"{stub}_ea_signal.json")
            stub_info["statuses"] = {
                "bsp_flow": str(bsp_payload.get("status") or ""),
                "ea_signal": str(ea_payload.get("status") or ""),
            }
        summary["stubs"][stub] = stub_info
    summary["ok"] = not errors
    summary["error_count"] = int(len(errors))
    return summary
