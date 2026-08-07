from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


REQUIRED_SUFFIXES = (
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


def _missing_keys(payload: dict[str, Any], keys: tuple[str, ...]) -> list[str]:
    return [key for key in keys if key not in payload]


def _validate_segment_file(path: Path) -> list[str]:
    errors: list[str] = []
    payload = _load_json(path)
    segments = payload.get("segments")
    if not isinstance(segments, list):
        return [f"{path.name}: missing top-level segments[]"]
    for idx, item in enumerate(segments[:50]):
        if not isinstance(item, dict):
            errors.append(f"{path.name}: segments[{idx}] is not object")
            continue
        missing = _missing_keys(item, ("t1", "p1", "t2", "p2", "is_sure"))
        if missing:
            errors.append(f"{path.name}: segments[{idx}] missing {missing}")
    return errors


def _validate_center_file(path: Path, expected_level: str) -> list[str]:
    errors: list[str] = []
    payload = _load_json(path)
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
    errors: list[str] = []
    payload = _load_json(path)
    if payload.get("schema_version") != "mt5_l2_l1_l0_bsp_flow_v1":
        errors.append(f"{path.name}: schema_version != mt5_l2_l1_l0_bsp_flow_v1")
    if payload.get("status") not in {"ok", "error"}:
        errors.append(f"{path.name}: status must be ok/error")
    for key in ("recent_cases", "cases", "selected_case"):
        if key not in payload:
            errors.append(f"{path.name}: missing {key}")
    return errors


def _validate_ea_signal(path: Path) -> list[str]:
    errors: list[str] = []
    payload = _load_json(path)
    if payload.get("schema_version") != "mt5_ea_signal_v1":
        errors.append(f"{path.name}: schema_version != mt5_ea_signal_v1")
    if payload.get("status") not in {"ok", "no_signal", "source_error"}:
        errors.append(f"{path.name}: status must be ok/no_signal/source_error")
    signal = payload.get("signal")
    if not isinstance(signal, dict):
        errors.append(f"{path.name}: signal must be object")
        return errors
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


def _discover_stubs(files_dir: Path, symbols: list[str]) -> list[str]:
    if symbols:
        return [f"{symbol}_KL_TYPE_K_1M" if "_KL_TYPE_" not in symbol else symbol for symbol in symbols]
    return sorted(path.name[: -len("_L0.json")] for path in files_dir.glob("*_KL_TYPE_K_1M_L0.json"))


def validate(files_dir: Path, stubs: list[str]) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    summary: dict[str, Any] = {"stub_count": len(stubs), "complete_count": 0, "stubs": {}}
    for stub in stubs:
        stub_info: dict[str, Any] = {"missing": [], "statuses": {}}
        for suffix in REQUIRED_SUFFIXES:
            path = files_dir / f"{stub}_{suffix}.json"
            if not path.exists():
                stub_info["missing"].append(suffix)
                errors.append(f"{stub}: missing {suffix}")
        if not stub_info["missing"]:
            summary["complete_count"] += 1
            for suffix in ("L0", "L1", "L2"):
                errors.extend(_validate_segment_file(files_dir / f"{stub}_{suffix}.json"))
            errors.extend(_validate_center_file(files_dir / f"{stub}_L1_centers.json", "L1"))
            errors.extend(_validate_center_file(files_dir / f"{stub}_L2_centers.json", "L2"))
            errors.extend(_validate_bsp_flow(files_dir / f"{stub}_bsp_flow.json"))
            errors.extend(_validate_ea_signal(files_dir / f"{stub}_ea_signal.json"))
            bsp = _load_json(files_dir / f"{stub}_bsp_flow.json")
            ea = _load_json(files_dir / f"{stub}_ea_signal.json")
            stub_info["statuses"] = {"bsp_flow": bsp.get("status"), "ea_signal": ea.get("status")}
        summary["stubs"][stub] = stub_info
    return errors, summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate MT5 JSON files against MQ5 consumer contracts.")
    parser.add_argument("--files-dir", required=True, type=Path)
    parser.add_argument("--symbols", nargs="*", default=[])
    args = parser.parse_args()

    stubs = _discover_stubs(args.files_dir, list(args.symbols))
    errors, summary = validate(args.files_dir, stubs)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if errors:
        print("CONTRACT_ERRORS:")
        for error in errors:
            print(f"- {error}")
        return 1
    print("CONTRACT_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
