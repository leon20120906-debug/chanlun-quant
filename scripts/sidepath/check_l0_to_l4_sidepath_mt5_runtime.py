from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
_DELIVERY_SRC = _PathForBootstrap(__file__).resolve().parents[2] / "delivery" / "src"
if str(_DELIVERY_SRC) not in sys.path:
    sys.path.insert(0, str(_DELIVERY_SRC))

"""Audit the installed L0-L4 sidepath indicator and its live MT5 files."""


import argparse
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from chan_recursive_engine.production_api import expected_mt5_output_files


def _revision(value: Any) -> str:
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _read_revision_checked(path: Path) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, [f"{path.name}: unreadable JSON: {exc}"]
    if isinstance(payload.get("segments"), list):
        revision_source: Any = payload["segments"]
    elif isinstance(payload.get("centers"), list):
        revision_source = payload["centers"]
    else:
        revision_source = {key: value for key, value in payload.items() if key != "revision"}
    if payload.get("revision") != _revision(revision_source):
        errors.append(f"{path.name}: revision mismatch")
    return payload, errors


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--terminal-root", type=Path, required=True)
    parser.add_argument("--symbols", nargs="+", required=True)
    parser.add_argument("--base-level", default="1M")
    parser.add_argument("--max-age-seconds", type=int, default=0)
    parser.add_argument("--mql-log-dir", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()

    files_dir = args.terminal_root / "MQL5" / "Files"
    indicator_dir = args.terminal_root / "MQL5" / "Indicators" / "ChanSidepath"
    errors: list[str] = []
    warnings: list[str] = []
    indicator_files = {
        name: indicator_dir / name
        for name in (
            "DrawChanSidepathL0L4.mq5",
            "DrawChanSidepathL0L4.ex5",
            "DrawChanSidepathCentersL0L4.mq5",
            "DrawChanSidepathCentersL0L4.ex5",
        )
    }
    for name, path in indicator_files.items():
        if not path.is_file() or path.stat().st_size == 0:
            errors.append(f"missing installed indicator: {path}")

    symbols: list[dict[str, Any]] = []
    for symbol in args.symbols:
        stub = f"{symbol}_KL_TYPE_K_{args.base_level}"
        # Keep the checker on the same authoritative 12-file profile as the
        # producer, validator and MQL indicator.  Legacy/shadow compatibility
        # names are deliberately not accepted on this production path.
        mt5_names = expected_mt5_output_files("sidepath", stub=stub)
        level_rows: list[dict[str, Any]] = []
        segment_revisions: dict[str, str] = {}
        center_revisions: dict[str, str] = {}
        for level in range(5):
            segment_path = files_dir / mt5_names[level * 2]
            center_path = files_dir / mt5_names[level * 2 + 1]
            segment, segment_errors = _read_revision_checked(segment_path)
            center, center_errors = _read_revision_checked(center_path)
            errors.extend(segment_errors + center_errors)
            if args.max_age_seconds > 0:
                for live_path in (segment_path, center_path):
                    if live_path.is_file() and time.time() - live_path.stat().st_mtime > args.max_age_seconds:
                        warnings.append(f"{live_path.name}: older than {args.max_age_seconds}s")
            if segment and not isinstance(segment.get("segments"), list):
                errors.append(f"{segment_path.name}: missing segments list")
            if center and center.get("schema_version") != "mt5_centers_v1":
                errors.append(f"{center_path.name}: invalid center schema")
            segment_revisions[f"L{level}"] = str(segment.get("revision") or "")
            center_revisions[f"L{level}"] = str(center.get("revision") or "")
            level_rows.append(
                {
                    "level": f"L{level}",
                    "segment_count": int(segment.get("segment_count") or 0),
                    "center_count": int(center.get("center_count") or 0),
                    "segment_path": str(segment_path),
                    "center_path": str(center_path),
                }
            )
        combined_path = files_dir / mt5_names[-2]
        combined, combined_errors = _read_revision_checked(combined_path)
        errors.extend(combined_errors)
        if args.max_age_seconds > 0 and combined_path.is_file():
            if time.time() - combined_path.stat().st_mtime > args.max_age_seconds:
                warnings.append(f"{combined_path.name}: older than {args.max_age_seconds}s")
        if combined and combined.get("schema_version") != "mt5_sidepath_display_v1":
            errors.append(f"{combined_path.name}: invalid combined display schema")
        generation_path = files_dir / mt5_names[-1]
        generation, generation_errors = _read_revision_checked(generation_path)
        errors.extend(generation_errors)
        if args.max_age_seconds > 0 and generation_path.is_file():
            if time.time() - generation_path.stat().st_mtime > args.max_age_seconds:
                warnings.append(f"{generation_path.name}: older than {args.max_age_seconds}s")
        if generation.get("schema_version") != "sidepath_mt5_generation_v1":
            errors.append(f"{generation_path.name}: invalid generation schema")
        if generation.get("segment_level_revisions") != segment_revisions:
            errors.append(f"{generation_path.name}: segment generation mismatch")
        if generation.get("center_level_revisions") != center_revisions:
            errors.append(f"{generation_path.name}: center generation mismatch")
        if generation.get("combined_display_revision") != combined.get("revision"):
            errors.append(f"{generation_path.name}: combined generation mismatch")
        symbols.append(
            {
                "symbol": symbol,
                "stub": stub,
                "levels": level_rows,
                "combined_path": str(combined_path),
                "generation_path": str(generation_path),
                "generation_revision": str(generation.get("revision") or ""),
            }
        )

    temp_files = list(files_dir.glob(".*sidepath*.tmp")) if files_dir.is_dir() else []
    if temp_files:
        warnings.append(f"orphan temporary sidepath files: {len(temp_files)}")
    runtime_evidence: dict[str, Any] = {
        "attached": False,
        "draw_confirmed": False,
        "latest_log": "",
        "matching_line_count": 0,
    }
    if args.mql_log_dir and args.mql_log_dir.is_dir():
        logs = sorted(args.mql_log_dir.glob("*.log"), key=lambda path: path.stat().st_mtime, reverse=True)
        if logs:
            latest_log = logs[0]
            try:
                log_text = latest_log.read_text(encoding="utf-16", errors="replace")
            except OSError:
                log_text = ""
            matching = [line for line in log_text.splitlines() if "[SIDE_PATH_RUNTIME]" in line]
            latest_init = max((pos for pos, line in enumerate(matching) if " INIT " in line), default=-1)
            latest_deinit = max((pos for pos, line in enumerate(matching) if " DEINIT " in line), default=-1)
            latest_draw = max((pos for pos, line in enumerate(matching) if " DRAW_COMPLETE " in line), default=-1)
            lifecycle_active = latest_init > latest_deinit
            draw_confirmed = lifecycle_active and latest_draw > latest_init
            runtime_evidence = {
                "attached": bool(lifecycle_active),
                "draw_confirmed": bool(draw_confirmed),
                "latest_log": str(latest_log),
                "matching_line_count": len(matching),
                "latest_init_line": matching[latest_init] if latest_init >= 0 else "",
                "latest_deinit_line": matching[latest_deinit] if latest_deinit >= 0 else "",
                "latest_draw_line": matching[latest_draw] if latest_draw >= 0 else "",
                "latest_matching_lines": matching[-20:],
            }
    readiness = (
        "active"
        if runtime_evidence["attached"] and runtime_evidence["draw_confirmed"] and not errors
        else ("attached_not_drawn" if runtime_evidence["attached"] and not errors else ("ready_not_attached" if not errors else "error"))
    )
    report = {
        "schema_version": "sidepath_mt5_runtime_audit_v1",
        "status": readiness,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "terminal_root": str(args.terminal_root),
        "max_age_seconds": int(args.max_age_seconds),
        "indicator_files": {key: str(value) for key, value in indicator_files.items()},
        "runtime_evidence": runtime_evidence,
        "symbols": symbols,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }
    output_path = args.report or Path("output/l0_to_l4_sidepath/mt5_runtime_audit.json")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"report={output_path}")
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
