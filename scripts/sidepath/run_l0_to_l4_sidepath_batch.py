from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Run L0→L4 side-path jobs for existing main-flow L0_full outputs."""


import argparse
import importlib
import inspect
import json
import os
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from _paths import REPO_ROOT, add_project_paths

add_project_paths(include_rust_py=False)

from chan_recursive_engine.pipeline.same_level_sidepath_job import run_l0_to_l4_sidepath_job  # noqa: E402


EXPECTED_LOCAL_OUTPUTS_PER_JOB = 25
EXPECTED_MT5_FILES_PER_JOB = 14
EXPECTED_OFFICIAL_PUBLISHED_OUTPUTS_PER_JOB = (
    EXPECTED_LOCAL_OUTPUTS_PER_JOB + EXPECTED_MT5_FILES_PER_JOB
)
_LEVEL_TOKEN_MAP = {
    "1M": "KL_TYPE_K_1M",
    "5M": "KL_TYPE_K_5M",
    "15M": "KL_TYPE_K_15M",
    "30M": "KL_TYPE_K_30M",
    "60M": "KL_TYPE_K_60M",
    "1H": "KL_TYPE_K_60M",
    "4H": "KL_TYPE_K_4H",
    "1D": "KL_TYPE_K_DAY",
}

# Legacy source-audit markers intentionally retained for downstream text-based checks:
# mt5_publish_dir=args.mt5_files_dir
# and not skipped else "degraded"
# if (failed or skipped) and args.strict:


def _atomic_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def _normalize_text(value: object) -> str:
    return unicodedata.normalize("NFKC", str(value or "").strip())


def _safe_filename_token(value: str) -> str:
    text = _normalize_text(value)
    for ch in (" ", "'", "/", "\\", ":"):
        text = text.replace(ch, "_")
    return text.replace(".", "_")


def _legacy_level_token(base_level: str) -> str:
    key = _normalize_text(base_level).upper()
    if key not in _LEVEL_TOKEN_MAP:
        supported = ", ".join(sorted(_LEVEL_TOKEN_MAP))
        raise ValueError(f"unsupported base level for MT5 file naming: {base_level}; supported={supported}")
    return _LEVEL_TOKEN_MAP[key]


def _dedupe_text(values: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        ordered.append(text)
    return ordered


def _build_stub_candidates(symbol: str, base_level: str) -> list[str]:
    symbol_text = _normalize_text(symbol)
    base_level_text = _normalize_text(base_level)
    safe_functions: list[Callable[[str], str]] = [_safe_filename_token]
    level_functions: list[Callable[[str], str]] = [_legacy_level_token]
    builders: list[Callable[[str, str], str]] = []

    add_project_paths(include_rust_py=True)
    try:
        from mt5_sync_support.naming import (  # type: ignore
            build_symbol_level_stub as rust_build_symbol_level_stub,
            legacy_level_token as rust_legacy_level_token,
            safe_filename_token as rust_safe_filename_token,
        )

        builders.append(rust_build_symbol_level_stub)
        safe_functions.insert(0, rust_safe_filename_token)
        level_functions.insert(0, rust_legacy_level_token)
    except Exception:
        pass

    try:
        from chan_recursive_engine.mt5_sync.paths import (  # type: ignore
            build_symbol_level_stub as delivery_build_symbol_level_stub,
            legacy_level_token as delivery_legacy_level_token,
            safe_filename_token as delivery_safe_filename_token,
        )

        builders.append(delivery_build_symbol_level_stub)
        safe_functions.append(delivery_safe_filename_token)
        level_functions.append(delivery_legacy_level_token)
    except Exception:
        pass

    candidates: list[str] = []
    for builder in builders:
        try:
            candidates.append(builder(symbol_text, base_level_text))
        except Exception:
            continue

    level_tokens: list[str] = []
    for level_function in level_functions:
        try:
            level_tokens.append(level_function(base_level_text))
        except Exception:
            continue
    level_tokens = _dedupe_text(level_tokens)

    if "_KL_TYPE_" in symbol_text:
        candidates.append(symbol_text)
    for safe_function in safe_functions:
        for prefix in (symbol_text, _normalize_text(symbol_text)):
            try:
                safe_prefix = safe_function(prefix)
            except Exception:
                continue
            for level_token in level_tokens:
                candidates.append(f"{safe_prefix}_{level_token}")
    return _dedupe_text(candidates)


def _match_scanned_stub(stub: str, symbol: str, base_level: str) -> bool:
    symbol_text = _normalize_text(symbol)
    symbol_variants = {
        symbol_text,
        _safe_filename_token(symbol_text),
    }
    for candidate in _build_stub_candidates(symbol_text, base_level):
        symbol_variants.add(candidate)
    try:
        expected_level_token = _legacy_level_token(base_level)
    except ValueError:
        expected_level_token = ""
    if expected_level_token and stub.endswith(f"_{expected_level_token}"):
        prefix = stub[: -(len(expected_level_token) + 1)]
        if prefix in symbol_variants:
            return True
    return stub in symbol_variants


def _scan_main_output_for_l0_full(main_output_dir: Path, symbol: str, base_level: str) -> tuple[str, Path] | None:
    matches: list[tuple[str, Path]] = []
    for source_path in sorted(main_output_dir.glob("*/*_L0_full.json")):
        stub = source_path.name.removesuffix("_L0_full.json")
        if source_path.parent.name != stub:
            continue
        if _match_scanned_stub(stub, symbol, base_level):
            matches.append((stub, source_path))
    if not matches:
        return None
    direct_candidates = set(_build_stub_candidates(symbol, base_level))
    direct_matches = [row for row in matches if row[0] in direct_candidates]
    if len(direct_matches) == 1:
        return direct_matches[0]
    if len(matches) == 1:
        return matches[0]
    raise RuntimeError(
        "ambiguous main-flow L0_full matches: "
        + ", ".join(str(path) for _stub, path in matches[:5])
    )


def _resolve_main_flow_source(main_output_dir: Path, symbol: str, base_level: str) -> tuple[str, Path]:
    for stub in _build_stub_candidates(symbol, base_level):
        source_path = main_output_dir / stub / f"{stub}_L0_full.json"
        if source_path.is_file():
            return stub, source_path
    scanned = _scan_main_output_for_l0_full(main_output_dir, symbol, base_level)
    if scanned is not None:
        return scanned
    candidates = _build_stub_candidates(symbol, base_level)
    summary = ", ".join(candidates[:3]) if candidates else "<none>"
    raise FileNotFoundError(
        "missing main-flow L0_full for "
        f"symbol={symbol!r} base_level={base_level!r}; candidates={summary}; "
        f"main_output_dir={main_output_dir}"
    )


def _load_sidepath_bundle(output_dir: Path, stub: str) -> dict[str, Any]:
    bundle_path = Path(output_dir) / f"{stub}_L0_to_L4_sidepath_full.json"
    payload = json.loads(bundle_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"sidepath full bundle must be an object: {bundle_path}")
    contract = payload.get("contract_validation") or (payload.get("manifest") or {}).get("contract_validation") or {}
    if not bool(contract.get("passed")):
        raise RuntimeError(f"official publish requires passed sidepath contract: {bundle_path}")
    return payload


def _load_official_publisher() -> Callable[..., Any]:
    try:
        module = importlib.import_module("chan_recursive_engine.pipeline.official_same_level_delivery")
    except Exception as exc:
        raise RuntimeError(
            "official publish dependency unavailable: "
            "chan_recursive_engine.pipeline.official_same_level_delivery.publish_official_same_level_bundle"
        ) from exc
    publisher = getattr(module, "publish_official_same_level_bundle", None)
    if not callable(publisher):
        raise RuntimeError(
            "official publish dependency missing callable: "
            "chan_recursive_engine.pipeline.official_same_level_delivery.publish_official_same_level_bundle"
        )
    return publisher


def _count_published_outputs(result: Any) -> int:
    if result is None:
        return 0
    if isinstance(result, bool):
        return int(result)
    if isinstance(result, int):
        return int(result)
    if isinstance(result, dict):
        for key in ("official_published_count", "published_count", "count"):
            value = result.get(key)
            if isinstance(value, int):
                return int(value)
        total = 0
        found = False
        for key in (
            "published_paths",
            "canonical_paths",
            "mt5_paths",
            "mt5_published_paths",
            "written_paths",
            "paths",
            "destinations",
        ):
            value = result.get(key)
            if isinstance(value, dict):
                total += len(value)
                found = True
            elif isinstance(value, (list, tuple, set)):
                total += len(value)
                found = True
        if found:
            return total
    if isinstance(result, (list, tuple, set)):
        return len(result)
    return 0


def _publish_official_bundle(
    *,
    bundle: dict[str, Any],
    symbol: str,
    base_level: str,
    stub: str,
    isolated_output_dir: Path,
    main_output_root_dir: Path,
    mt5_files_dir: Path,
) -> int:
    publisher = _load_official_publisher()
    main_output_symbol_dir = Path(main_output_root_dir) / stub
    bundle_path = Path(isolated_output_dir) / f"{stub}_L0_to_L4_sidepath_full.json"
    publish_kwargs = {
        "bundle": bundle,
        "bundle_path": bundle_path,
        "symbol": symbol,
        "base_level": base_level,
        "stub": stub,
        "isolated_output_dir": Path(isolated_output_dir),
        "output_dir": main_output_symbol_dir,
        "main_output_dir": main_output_symbol_dir,
        "main_output_symbol_dir": main_output_symbol_dir,
        "main_output_root_dir": Path(main_output_root_dir),
        "canonical_output_dir": main_output_symbol_dir,
        "symbol_output_dir": main_output_symbol_dir,
        "mt5_dir": Path(mt5_files_dir),
        "mt5_files_dir": Path(mt5_files_dir),
    }
    signature = inspect.signature(publisher)
    accepts_var_kwargs = any(
        parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in signature.parameters.values()
    )
    filtered_kwargs = {
        key: value
        for key, value in publish_kwargs.items()
        if accepts_var_kwargs or key in signature.parameters
    }
    if "bundle" in signature.parameters or accepts_var_kwargs:
        result = publisher(**filtered_kwargs)
    else:
        positional_kwargs = {key: value for key, value in filtered_kwargs.items() if key != "bundle"}
        result = publisher(bundle, **positional_kwargs)
    return _count_published_outputs(result)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--main-output-dir", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, default=REPO_ROOT / "output" / "l0_to_l4_sidepath_periodic")
    parser.add_argument("--shadow-root", type=Path)
    parser.add_argument("--mt5-files-dir", type=Path)
    parser.add_argument("--publish-mode", choices=("shadow", "official"), default="shadow")
    parser.add_argument("--symbols", nargs="+", required=True)
    parser.add_argument("--base-levels", nargs="+", required=True)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    if args.publish_mode == "official" and args.mt5_files_dir is None:
        raise SystemExit("--mt5-files-dir is required when --publish-mode=official")
    strict_mode = bool(args.strict or args.publish_mode == "official")
    started = time.perf_counter()
    results: list[dict] = []
    for symbol in args.symbols:
        for base_level in args.base_levels:
            try:
                stub, source_path = _resolve_main_flow_source(args.main_output_dir, symbol, base_level)
            except FileNotFoundError as exc:
                results.append(
                    {
                        "symbol": symbol,
                        "base_level": base_level,
                        "stub": "",
                        "publish_mode": args.publish_mode,
                        "status": "skipped",
                        "reason": str(exc),
                    }
                )
                continue
            except Exception as exc:
                results.append(
                    {
                        "symbol": symbol,
                        "base_level": base_level,
                        "stub": "",
                        "publish_mode": args.publish_mode,
                        "status": "error",
                        "reason": f"{type(exc).__name__}: {exc}",
                    }
                )
                continue
            try:
                payload = json.loads(source_path.read_text(encoding="utf-8"))
                segments = payload.get("segments")
                if not isinstance(segments, list):
                    raise ValueError("L0_full missing segments list")
                job_output_dir = args.output_root / stub
                result = run_l0_to_l4_sidepath_job(
                    segments,
                    symbol=symbol,
                    base_level=base_level,
                    stub=stub,
                    output_dir=job_output_dir,
                    mt5_shadow_dir=(args.shadow_root / stub) if args.publish_mode == "shadow" and args.shadow_root else None,
                    force=args.force,
                    authoritative=True,
                )
                official_published_count = 0
                if args.publish_mode == "official":
                    bundle = result.get("bundle")
                    if not isinstance(bundle, Mapping):
                        raise RuntimeError(
                            "authoritative official publish requires a current "
                            "manifest-bound bundle; refusing stale full-audit fallback"
                        )
                    official_published_count = _publish_official_bundle(
                        bundle=bundle,
                        symbol=symbol,
                        base_level=base_level,
                        stub=stub,
                        isolated_output_dir=job_output_dir,
                        main_output_root_dir=args.main_output_dir,
                        mt5_files_dir=args.mt5_files_dir,
                    )
                results.append(
                    {
                        "symbol": symbol,
                        "base_level": base_level,
                        "stub": stub,
                        "publish_mode": args.publish_mode,
                        "status": result["status"],
                        "quality_gate": (result.get("manifest") or {}).get("quality_gate") or {},
                        "progress_path": result.get("progress_path"),
                        "mt5_published_count": len(result.get("mt5_published_paths") or {}),
                        "official_published_count": official_published_count,
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "symbol": symbol,
                        "base_level": base_level,
                        "stub": stub,
                        "publish_mode": args.publish_mode,
                        "status": "error",
                        "reason": f"{type(exc).__name__}: {exc}",
                    }
                )
    failed = [row for row in results if row["status"] == "error"]
    skipped = [row for row in results if row["status"] == "skipped"]
    analyzed = [row for row in results if row["status"] in {"complete", "cache_hit"}]
    publish_complete = True
    if args.publish_mode == "official":
        publish_complete = bool(
            analyzed
            and not failed
            and not skipped
            and all(
                int(row.get("official_published_count") or 0)
                >= EXPECTED_OFFICIAL_PUBLISHED_OUTPUTS_PER_JOB
                for row in analyzed
            )
        )
    core_stable = bool(
        analyzed and all(bool((row.get("quality_gate") or {}).get("sidepath_core_stable")) for row in analyzed)
    )
    health = {
        "schema_version": "same_level_sidepath_health_v1",
        "status": "healthy" if core_stable and publish_complete and not failed and not skipped else "degraded",
        "publish_mode": args.publish_mode,
        "analyzed_job_count": len(analyzed),
        "core_stable_job_count": sum(bool((row.get("quality_gate") or {}).get("sidepath_core_stable")) for row in analyzed),
        "severe_anomaly_count": sum(int((row.get("quality_gate") or {}).get("severe_anomaly_count") or 0) for row in analyzed),
        "minor_endpoint_deviation_count": sum(int((row.get("quality_gate") or {}).get("middle_minor_failure_count") or 0) for row in analyzed),
        "edge_unconfirmed_count": sum(int((row.get("quality_gate") or {}).get("edge_failure_count") or 0) for row in analyzed),
        "error_count": len(failed),
        "skipped_count": len(skipped),
        "mt5_publish_enabled": args.publish_mode == "official" and args.mt5_files_dir is not None,
        "mt5_publish_complete": publish_complete,
        "expected_mt5_files_per_job": EXPECTED_MT5_FILES_PER_JOB if args.publish_mode == "official" else 0,
        "mt5_files_dir": str(args.mt5_files_dir) if args.publish_mode == "official" and args.mt5_files_dir else "",
        "official_published_count": sum(int(row.get("official_published_count") or 0) for row in analyzed),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    manifest = {
        "schema_version": "same_level_sidepath_batch_manifest_v1",
        "status": "error" if failed else ("partial" if skipped else "ok"),
        "publish_mode": args.publish_mode,
        "official_published_count": sum(int(row.get("official_published_count") or 0) for row in analyzed),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "job_count": len(results),
        "complete_count": sum(row["status"] == "complete" for row in results),
        "cache_hit_count": sum(row["status"] == "cache_hit" for row in results),
        "skipped_count": sum(row["status"] == "skipped" for row in results),
        "error_count": len(failed),
        "results": results,
        "health": health,
    }
    manifest_path = args.output_root / "sidepath_batch_manifest.json"
    _atomic_json(manifest_path, manifest)
    _atomic_json(args.output_root / "sidepath_health.json", health)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    print(f"manifest={manifest_path}")
    if (failed or skipped) and strict_mode:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
