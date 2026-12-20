"""Causal closed-prefix recovery for missing first-class BSP anchors.

The current authoritative geometry only identifies a bounded replay window.
Every recovered anchor is independently recomputed from the market data that
was closed at that prefix; final-snapshot structure is never promoted into
historical proof.
"""
from __future__ import annotations

import math
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import nullcontext
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Sequence

from chan_recursive_engine.a_share.kline_cache import parse_datetime
from chan_recursive_engine.production_api import canonical_revision

from . import fractal_history


SCHEMA = "first_class_anchor_causal_prefix_replay_v1"
POLICY_REVISION = "causal_first_anchor_before_second_return_v1"
_DEFAULT_MAX_PREFIXES = 8
_DEFAULT_BUDGET_SECONDS = 10.0
_MAX_PREFIXES_LIMIT = 64
_BUDGET_SECONDS_LIMIT = 300.0


class _PrefixAuditRejected(RuntimeError):
    """A computed closed prefix failed the official structure contract."""


def anchor_replay_runtime_options(
    *,
    max_prefixes: int | None = None,
    budget_seconds: float | None = None,
    retry_errors: bool | None = None,
) -> dict[str, Any]:
    """Resolve bounded per-process replay controls without changing defaults."""
    retry_raw = os.environ.get("CHAN_BSP_ANCHOR_RETRY_ERRORS", "").strip()
    if retry_errors is None:
        if retry_raw not in {"", "0", "1"}:
            raise ValueError("CHAN_BSP_ANCHOR_RETRY_ERRORS must be 0 or 1")
        retry_errors = retry_raw == "1"

    prefixes_raw = os.environ.get("CHAN_BSP_ANCHOR_REPLAY_MAX_PREFIXES", "").strip()
    if max_prefixes is None:
        try:
            max_prefixes = int(prefixes_raw) if prefixes_raw else _DEFAULT_MAX_PREFIXES
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "CHAN_BSP_ANCHOR_REPLAY_MAX_PREFIXES must be an integer between 0 and 64"
            ) from exc
    try:
        bounded_prefixes = int(max_prefixes)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(
            "CHAN_BSP_ANCHOR_REPLAY_MAX_PREFIXES must be an integer between 0 and 64"
        ) from exc
    if isinstance(max_prefixes, bool) or not 0 <= bounded_prefixes <= _MAX_PREFIXES_LIMIT:
        raise ValueError("CHAN_BSP_ANCHOR_REPLAY_MAX_PREFIXES must be between 0 and 64")

    budget_raw = os.environ.get("CHAN_BSP_ANCHOR_REPLAY_BUDGET_SECONDS", "").strip()
    if budget_seconds is None:
        try:
            budget_seconds = float(budget_raw) if budget_raw else _DEFAULT_BUDGET_SECONDS
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "CHAN_BSP_ANCHOR_REPLAY_BUDGET_SECONDS must be a number between 0 and 300"
            ) from exc
    try:
        bounded_seconds = float(budget_seconds)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(
            "CHAN_BSP_ANCHOR_REPLAY_BUDGET_SECONDS must be a number between 0 and 300"
        ) from exc
    if not math.isfinite(bounded_seconds) or not 0 <= bounded_seconds <= _BUDGET_SECONDS_LIMIT:
        raise ValueError("CHAN_BSP_ANCHOR_REPLAY_BUDGET_SECONDS must be between 0 and 300")
    if retry_errors and not budget_raw and budget_seconds == _DEFAULT_BUDGET_SECONDS:
        raise ValueError(
            "CHAN_BSP_ANCHOR_RETRY_ERRORS=1 requires an explicit "
            "CHAN_BSP_ANCHOR_REPLAY_BUDGET_SECONDS greater than 10"
        )
    if retry_errors and bounded_seconds <= _DEFAULT_BUDGET_SECONDS:
        raise ValueError(
            "CHAN_BSP_ANCHOR_RETRY_ERRORS=1 requires "
            "CHAN_BSP_ANCHOR_REPLAY_BUDGET_SECONDS greater than 10"
        )

    return {
        "retry_errors": bool(retry_errors),
        "max_prefixes": bounded_prefixes,
        "budget_seconds": bounded_seconds,
    }


def _report_payload(bundle: Mapping[str, Any]) -> Mapping[str, Any]:
    return next(
        (
            row.get("payload") or {}
            for row in (bundle.get("analysis_report") or {}).get("levels") or []
            if row.get("level") == "L0"
        ),
        {},
    )


def _same_price(left: Any, right: Any) -> bool:
    try:
        first, second = float(left), float(right)
        return math.isfinite(first) and math.isfinite(second) and math.isclose(
            first, second, rel_tol=1e-9, abs_tol=1e-9
        )
    except (TypeError, ValueError, OverflowError):
        return False


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or "").strip().lower()
    if value in {"up", "down"}:
        return value
    try:
        return "up" if float(row["p2"]) > float(row["p1"]) else "down"
    except (KeyError, TypeError, ValueError, OverflowError):
        return ""


def _roots(row: Mapping[str, Any]) -> list[int]:
    try:
        roots = [
            int(value)
            for value in (
                row.get("source_root_l0_segment_indices")
                or row.get("root_l0_segment_indices")
                or []
            )
        ]
    except (TypeError, ValueError, OverflowError):
        return []
    return roots if roots == sorted(set(roots)) else []


def _continuous(rows: Sequence[Mapping[str, Any]]) -> bool:
    return all(
        parse_datetime(left.get("t2"))
        == parse_datetime(right.get("t1"))
        is not None
        and _same_price(left.get("p2"), right.get("p1"))
        and _direction(left) != _direction(right)
        for left, right in zip(rows, rows[1:])
    )


def _candidate_identity(candidate: Mapping[str, Any]) -> str:
    returning = candidate.get("return") or {}
    return canonical_revision(
        {
            "policy_revision": POLICY_REVISION,
            "symbol": candidate.get("symbol"),
            "base_level": candidate.get("base_level"),
            "side": candidate.get("side"),
            "anchor": candidate.get("anchor"),
            "departure": candidate.get("departure"),
            # The return is still active and may extend on every append.  Its
            # fixed origin identifies the replay target; t2/p2/low/high do not.
            "return_origin": {
                key: returning.get(key)
                for key in (
                    "segment_idx", "root_l0_segment_indices", "direction", "t1", "p1"
                )
            },
            "return_cutoff": candidate.get("return_cutoff"),
        }
    )


def _leg(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "segment_idx": int(row["idx"]),
        "root_l0_segment_indices": _roots(row),
        "direction": _direction(row),
        "t1": str(row.get("t1") or ""),
        "t2": str(row.get("t2") or ""),
        "p1": float(row["p1"]),
        "p2": float(row["p2"]),
        "low": float(row.get("low", min(float(row["p1"]), float(row["p2"])))),
        "high": float(row.get("high", max(float(row["p1"]), float(row["p2"])))),
    }


def _candidate_windows(
    report: Mapping[str, Any], *, symbol: str, base_level: str, cutoff: Any
) -> list[dict[str, Any]]:
    """Return only hard-clean terminal second-class windows missing an anchor."""
    try:
        atoms = [row for row in report.get("segments") or [] if isinstance(row, Mapping)]
        if len(atoms) < 3:
            return []
        indexed = {int(row["idx"]): row for row in atoms}
        if len(indexed) != len(atoms):
            return []
        ordered = sorted(indexed)
        positions = {idx: position for position, idx in enumerate(ordered)}
        candidates: list[dict[str, Any]] = []
        from .fractal_bsp import _v40_current_structure_proof

        for return_idx in ordered[-2:]:
            missing = _v40_current_structure_proof(
                family="second",
                report=report,
                symbol=symbol,
                base_level=base_level,
                first_class_anchors=[],
                cutoff=cutoff,
                terminal_atom_idx=return_idx,
            )
            if list(missing.get("reasons") or []) != ["prior_formal_first_anchor_missing"]:
                continue
            position = positions[return_idx]
            if position < 2:
                continue
            anchor, departure, returning = (
                indexed[ordered[position - 2]],
                indexed[ordered[position - 1]],
                indexed[return_idx],
            )
            directions = [_direction(row) for row in (anchor, departure, returning)]
            if (
                directions not in (["down", "up", "down"], ["up", "down", "up"])
                or anchor.get("is_sure") is not True
                or departure.get("is_sure") is not True
                or not _continuous([anchor, departure, returning])
            ):
                continue
            legs = [_leg(row) for row in (anchor, departure, returning)]
            if (
                any(not leg["root_l0_segment_indices"] for leg in legs)
                or len({leg["segment_idx"] for leg in legs}) != 3
                or len({tuple(leg["root_l0_segment_indices"]) for leg in legs}) != 3
                or len(legs[0]["root_l0_segment_indices"]) != 1
            ):
                continue
            side = "buy" if directions[0] == "down" else "sell"
            first_extreme = float(anchor["p2"])
            return_extreme = (
                float(returning.get("low", min(float(returning["p1"]), float(returning["p2"]))))
                if side == "buy"
                else float(returning.get("high", max(float(returning["p1"]), float(returning["p2"]))))
            )
            if (
                (side == "buy" and return_extreme < first_extreme)
                or (side == "sell" and return_extreme > first_extreme)
            ):
                continue
            candidate = {
                "symbol": str(symbol),
                "base_level": str(base_level).upper(),
                "side": side,
                "bsp_code": "1B" if side == "buy" else "1S",
                "anchor": legs[0],
                "departure": legs[1],
                "return": legs[2],
                "return_cutoff": legs[2]["t1"],
            }
            candidate["target_id"] = _candidate_identity(candidate)
            candidates.append(candidate)
        identities = [row["target_id"] for row in candidates]
        return candidates if len(identities) == len(set(identities)) else []
    except (KeyError, TypeError, ValueError, OverflowError):
        return []


def _epoch_revision(
    *, bundle: Mapping[str, Any], report: Mapping[str, Any], symbol: str, base_level: str
) -> str:
    manifest = bundle.get("manifest") or {}
    return canonical_revision(
        {
            "schema": SCHEMA,
            "policy_revision": POLICY_REVISION,
            "symbol": str(symbol).strip().upper(),
            "base_level": str(base_level).strip().upper(),
            "rule_version": report.get("rule_version"),
            "endpoint_policy": report.get("endpoint_policy"),
            "algorithm_revision": manifest.get("algorithm_revision")
            or manifest.get("sidepath_algorithm_revision"),
            "rule_source_revision": manifest.get("rule_source_revision"),
        }
    )


def _preserved_history(
    previous: Mapping[str, Any] | None,
    *,
    rows: Sequence[Mapping[str, Any]],
    prefix_verified: bool,
) -> dict[str, Any]:
    if not prefix_verified:
        return {}
    return {
        str(key): deepcopy(dict(record))
        for key, record in (previous or {}).items()
        if isinstance(record, Mapping) and fractal_history._intact(record, rows)
    }


def _native_origin(event: Mapping[str, Any]) -> Mapping[str, Any]:
    evidence = event.get("signal_evidence") or {}
    direct = (evidence.get("internal") or {}).get("native_origin")
    if isinstance(direct, Mapping):
        return direct
    screening = (event.get("stock_screening") or {}).get("internal_divergence") or {}
    nested = (screening.get("internal_trend_proof") or {}).get("native_origin")
    return nested if isinstance(nested, Mapping) else {}


def _event_matches_candidate(
    event: Mapping[str, Any],
    candidate: Mapping[str, Any],
    *,
    prefix: Sequence[Mapping[str, Any]],
) -> bool:
    from .fractal_bsp import fractal_signal_verified

    anchor = candidate["anchor"]
    critical = event.get("critical_leg") or {}
    confirmation = parse_datetime(event.get("confirmation_time"))
    prefix_cutoff = parse_datetime(
        prefix[-1].get("closed_at") or prefix[-1].get("time")
    ) if prefix else None
    return bool(
        event.get("bsp_family") == "first"
        and event.get("bsp_code") == candidate["bsp_code"]
        and event.get("side") == candidate["side"]
        and event.get("formal_bsp") is True
        and str(event.get("symbol") or "").strip().upper()
        == str(candidate["symbol"]).strip().upper()
        and str(event.get("base_level") or "").strip().upper()
        == str(candidate["base_level"]).strip().upper()
        and int(critical.get("segment_idx", -1)) == int(anchor["segment_idx"])
        and [int(value) for value in critical.get("root_l0_segment_indices") or []]
        == list(anchor["root_l0_segment_indices"])
        and parse_datetime(event.get("event_time")) == parse_datetime(anchor["t2"])
        and _same_price(event.get("event_price"), anchor["p2"])
        and parse_datetime(_native_origin(event).get("t1")) == parse_datetime(anchor["t1"])
        and _same_price(_native_origin(event).get("p1"), anchor["p1"])
        and confirmation is not None
        and confirmation == prefix_cutoff
        and confirmation < parse_datetime(candidate["return_cutoff"])
        and fractal_signal_verified(event)
    )


def _usable_existing_anchor(
    history: Mapping[str, Any],
    candidate: Mapping[str, Any],
    *,
    rows: Sequence[Mapping[str, Any]],
) -> bool:
    for event in fractal_history.verified_first_class_anchors(
        history, rows=rows, prefix_verified=True
    ):
        count = int(event.get("first_signal_prefix_rows") or 0)
        if not 0 < count <= len(rows):
            continue
        if (
            parse_datetime(event.get("first_signal_time"))
            >= parse_datetime(candidate["return_cutoff"])
        ):
            continue
        if _event_matches_candidate(event, candidate, prefix=rows[:count]):
            return True
    return False


def _eligible_prefix_counts(
    rows: Sequence[Mapping[str, Any]], candidate: Mapping[str, Any]
) -> list[int]:
    anchor_end = parse_datetime(candidate["anchor"]["t2"])
    return_start = parse_datetime(candidate["return_cutoff"])
    if anchor_end is None or return_start is None or anchor_end >= return_start:
        return []
    counts = []
    for count, row in enumerate(rows, 1):
        cutoff = parse_datetime(row.get("closed_at") or row.get("time"))
        if cutoff is not None and anchor_end < cutoff < return_start:
            counts.append(count)
    return counts


def _stock_prefix_plan(
    rows: Sequence[Mapping[str, Any]], counts: list[int], candidate: Mapping[str, Any],
    observations: Mapping[str, Any],
) -> str:
    from .l0_signal_state import _prefix_digest

    # The full input up to the last eligible cutoff is what the workers use.
    # Changes after that cutoff do not invalidate progress on this target.
    source_digest = _prefix_digest(rows, counts[-1] if counts else 0)
    key = fractal_history.first_class_geometry_key(
        candidate["symbol"], candidate["base_level"], candidate["bsp_code"], candidate["anchor"],
    )
    observed = parse_datetime((observations.get(key) or {}).get("first_observed_market_time"))
    for position, count in enumerate(counts):
        if observed is not None and observed == parse_datetime(_prefix_cutoff(rows, count)):
            counts.insert(0, counts.pop(position))
            break
    return canonical_revision({"source_prefix_digest": source_digest, "prefix_counts": counts})


def _prefix_cutoff(rows: Sequence[Mapping[str, Any]], count: int | None) -> str | None:
    if count is None:
        return None
    return str(rows[count - 1].get("closed_at") or rows[count - 1].get("time"))


def _default_rust_bin() -> Path:
    return Path(__file__).resolve().parents[2] / "target" / "release" / "seg_runner.exe"


@lru_cache(maxsize=8)
def _rust_sha256(path: Path, file_version: tuple[int, ...]) -> str:
    from .production_runtime import sha256_file

    return sha256_file(path)


def stock_rust_revision(rust_bin: str | Path | None) -> str | None:
    path = (Path(rust_bin) if rust_bin is not None else _default_rust_bin()).resolve()
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return _rust_sha256(path, (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))


def _run_replay_pipeline(
    *,
    rows: Sequence[Mapping[str, Any]],
    symbol: str,
    base_level: str,
    rust_bin: str | Path | None,
    timeout_seconds: int,
    cold_full_initialization: bool = False,
) -> list[dict[str, Any]]:
    """Child-only implementation of one complete historical prefix replay."""
    from chan_recursive_engine.production_api import (
        build_official_sidepath_snapshot,
        prepare_official_same_level_bundle,
        prepare_validated_official_sidepath_bundle,
        validate_l0_to_l4_sidepath_bundle,
    )
    from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization
    from mt5_sync_support.runtime import run_rust_l0
    from .fractal_bsp import derive_fractal_bsp_events, fractal_signal_verified

    binary = Path(rust_bin) if rust_bin is not None else _default_rust_bin()
    if not binary.is_file():
        raise RuntimeError(f"historical_anchor_rust_binary_missing: {binary}")
    safe = "".join(ch if ch.isalnum() else "_" for ch in str(symbol)).strip("_") or "symbol"
    prefix = [dict(row) for row in rows]
    with tempfile.TemporaryDirectory(prefix=f"chan_anchor_{safe}_") as temporary:
        rust_payload = run_rust_l0(
            prefix,
            Path(temporary) / f"{safe}_{str(base_level).upper()}.csv",
            str(binary),
            base_level=str(base_level).upper(),
            timeout_seconds=max(1, int(timeout_seconds)),
            reconcile_stale_segments=cold_full_initialization,
        )
    segments = rust_payload.get("segments") or []
    if not isinstance(segments, list) or not segments:
        raise RuntimeError("historical_anchor_rust_l0_returned_no_segments")
    build_context = (
        use_cold_full_initialization(enabled=True) if cold_full_initialization else nullcontext()
    )
    try:
        with build_context:
            raw_bundle = build_official_sidepath_snapshot(
                segments, symbol=str(symbol), base_level=str(base_level).upper()
            )
    except RuntimeError as exc:
        if cold_full_initialization and str(exc).startswith("single_chain_formal_source_internal_gap:"):
            raise _PrefixAuditRejected(str(exc)) from exc
        raise
    if cold_full_initialization:
        bundle = prepare_official_same_level_bundle(raw_bundle)
        validation = validate_l0_to_l4_sidepath_bundle(bundle)
        if validation.get("passed") is not True:
            errors = "; ".join(str(value) for value in (validation.get("errors") or [])[:3])
            raise _PrefixAuditRejected(f"historical_anchor_sidepath_contract_failed: {errors}")
    else:
        bundle = prepare_validated_official_sidepath_bundle(raw_bundle)["bundle"]
    payload = derive_fractal_bsp_events(
        bundle=bundle,
        rust_payload=rust_payload,
        klines=prefix,
        symbol=str(symbol),
        base_level=str(base_level).upper(),
        first_class_anchors=[],
    )
    return [
        deepcopy(dict(event))
        for event in payload.get("events") or []
        if isinstance(event, Mapping)
        and event.get("bsp_code") in {"1B", "1S"}
        and fractal_signal_verified(event)
    ]


def _worker_main(input_path: Path, output_path: Path) -> int:
    try:
        payload = json.loads(input_path.read_text(encoding="utf-8"))
        events = _run_replay_pipeline(
            rows=payload["rows"],
            symbol=str(payload["symbol"]),
            base_level=str(payload["base_level"]),
            rust_bin=payload.get("rust_bin"),
            timeout_seconds=max(1, int(payload["timeout_seconds"])),
            cold_full_initialization=payload.get("cold_full_initialization") is True,
        )
        result = {"ok": True, "events": events}
    except Exception as exc:
        result = {
            "ok": False,
            "error_type": type(exc).__name__,
            "message": str(exc),
        }
    output_path.write_text(
        json.dumps(result, ensure_ascii=False, default=str), encoding="utf-8"
    )
    return 0


def _terminate_worker_tree(process: subprocess.Popen[Any]) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                check=False,
                capture_output=True,
                timeout=5,
                creationflags=flags,
            )
        except (OSError, subprocess.SubprocessError):
            process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            process.kill()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _replay_first_events(
    *,
    rows: Sequence[Mapping[str, Any]],
    symbol: str,
    base_level: str,
    rust_bin: str | Path | None,
    timeout_seconds: int,
    cold_full_initialization: bool = False,
) -> list[dict[str, Any]]:
    """Run one full prefix in a killable private Python process tree."""
    timeout = max(1, int(timeout_seconds))
    with tempfile.TemporaryDirectory(prefix="chan_anchor_worker_") as temporary:
        work = Path(temporary)
        input_path, output_path = work / "input.json", work / "output.json"
        input_path.write_text(
            json.dumps(
                {
                    "rows": [dict(row) for row in rows],
                    "symbol": str(symbol),
                    "base_level": str(base_level).upper(),
                    "rust_bin": str(rust_bin) if rust_bin is not None else None,
                    "timeout_seconds": timeout,
                    "cold_full_initialization": cold_full_initialization,
                },
                ensure_ascii=False,
                default=str,
            ),
            encoding="utf-8",
        )
        environment = dict(os.environ)
        environment["PYTHONPATH"] = os.pathsep.join(
            str(value) for value in sys.path if str(value)
        )
        command = [
            sys.executable,
            "-m",
            "a_share_scanner.fractal_anchor_replay",
            "--causal-anchor-worker",
            str(input_path),
            str(output_path),
        ]
        options: dict[str, Any] = {
            "cwd": str(Path(__file__).resolve().parents[3]),
            "env": environment,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            options["creationflags"] = int(getattr(subprocess, "CREATE_NO_WINDOW", 0)) | int(
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        else:
            options["start_new_session"] = True
        process = subprocess.Popen(command, **options)
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            _terminate_worker_tree(process)
            raise TimeoutError(
                f"historical_anchor_prefix_replay_timed_out_after_{timeout}s"
            ) from exc
        if process.returncode != 0 or not output_path.is_file():
            raise RuntimeError(
                f"historical_anchor_worker_failed: exit={process.returncode}"
            )
        result = json.loads(output_path.read_text(encoding="utf-8"))
        if result.get("ok") is not True:
            if cold_full_initialization and result.get("error_type") == "_PrefixAuditRejected":
                raise _PrefixAuditRejected(str(result.get("message")))
            raise RuntimeError(
                "historical_anchor_worker_error: "
                f"{result.get('error_type')}: {result.get('message')}"
            )
        return [
            deepcopy(dict(event))
            for event in result.get("events") or []
            if isinstance(event, Mapping)
        ]


def _recovered_record(
    event: Mapping[str, Any],
    *,
    prefix: Sequence[Mapping[str, Any]],
    rows: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
) -> tuple[str, dict[str, Any]] | None:
    recovered = fractal_history.reconcile_first_class_history(
        {}, [event], rows=prefix, prefix_verified=False
    )
    if len(recovered) != 1:
        return None
    event_id, raw_record = next(iter(recovered.items()))
    record = deepcopy(dict(raw_record))
    record_event = deepcopy(dict(record["event"]))
    record_event.update(
        anchor_origin="causal_prefix_replay",
        historical_first_discovery_claimed=False,
        replay_observation=True,
    )
    record.update(
        event=record_event,
        provenance="causal_prefix_replay",
        anchor_origin="causal_prefix_replay",
        historical_first_discovery_claimed=False,
        replay_observation=True,
        replay_target_id=candidate["target_id"],
    )
    record["anchor_revision"] = fractal_history._revision(record)
    if not fractal_history._intact(record, rows):
        return None
    return str(event_id), record


def recover_first_class_history(
    *,
    bundle: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    symbol: str,
    base_level: str,
    previous_history: Mapping[str, Any] | None,
    previous_replay: Mapping[str, Any] | None,
    prefix_verified: bool,
    rust_bin: str | Path | None = None,
    max_prefixes: int | None = None,
    budget_seconds: float | None = None,
    cold_full_initialization: bool = False,
    strategy_revision: str = "",
    previous_observations: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Recover causally proven historical 1B/1S anchors for current 2B/2S.

    Progress is resumable per exact candidate identity.  ``complete`` means
    every eligible prefix was actually evaluated; budget exhaustion remains
    ``pending`` and is never reported as proof that no first point existed.
    """
    runtime_options = anchor_replay_runtime_options(
        max_prefixes=max_prefixes,
        budget_seconds=budget_seconds,
    )
    market_rows = [dict(row) for row in rows if isinstance(row, Mapping)]
    report = _report_payload(bundle)
    epoch_revision = _epoch_revision(
        bundle=bundle,
        report=report,
        symbol=symbol,
        base_level=base_level,
    )
    if cold_full_initialization:
        epoch_revision = canonical_revision({
            "base": epoch_revision,
            "stock_cold_snapshot": True,
            "strategy_revision": strategy_revision,
        })
    prior_replay = previous_replay if isinstance(previous_replay, Mapping) else {}
    same_epoch = bool(
        (prefix_verified or cold_full_initialization)
        and prior_replay.get("schema_version") == SCHEMA
        and prior_replay.get("epoch_revision") == epoch_revision
    )
    history = _preserved_history(
        previous_history, rows=market_rows, prefix_verified=prefix_verified
    )
    prior_targets = dict(prior_replay.get("targets") or {}) if same_epoch else {}
    candidates = _candidate_windows(
        report,
        symbol=str(symbol),
        base_level=str(base_level).upper(),
        cutoff=(market_rows[-1].get("closed_at") or market_rows[-1].get("time"))
        if market_rows
        else None,
    )
    replay = {
        "schema_version": SCHEMA,
        "policy_revision": POLICY_REVISION,
        "epoch_revision": epoch_revision,
        "symbol": str(symbol),
        "base_level": str(base_level).upper(),
        "targets": {},
    }
    diagnostics: dict[str, Any] = {
        "schema_version": "first_class_anchor_recovery_diagnostics_v1",
        "status": "not_needed" if not candidates else "complete",
        "candidate_count": len(candidates),
        "attempted_prefixes": 0,
        "recovered": 0,
        "existing": 0,
        "errors": [],
        "targets": [],
        "epoch_reset": bool(previous_replay) and not same_epoch,
    }
    allowed_attempts = runtime_options["max_prefixes"]
    allowed_seconds = runtime_options["budget_seconds"]
    retry_errors = runtime_options["retry_errors"]
    started = time.monotonic()

    for candidate_index, candidate in enumerate(candidates):
        target_id = candidate["target_id"]
        remaining_attempts = max(
            0, allowed_attempts - int(diagnostics["attempted_prefixes"])
        )
        remaining_targets = max(1, len(candidates) - candidate_index)
        target_attempt_quota = (
            int(math.ceil(remaining_attempts / remaining_targets))
            if remaining_attempts
            else 0
        )
        target_diag = {
            "target_id": target_id,
            "bsp_code": candidate["bsp_code"],
            "attempted_prefixes": 0,
            "status": "pending",
            "errors": [],
        }
        prior = (
            prior_targets.get(target_id)
            if isinstance(prior_targets.get(target_id), Mapping)
            else {}
        )
        if _usable_existing_anchor(history, candidate, rows=market_rows):
            target = {
                "identity": deepcopy(candidate),
                "status": "existing",
                "next_prefix_count": None,
                "attempted_prefixes": int(prior.get("attempted_prefixes") or 0),
            }
            for evidence_key in (
                "errors",
                "prior_errors",
                "last_error",
                "error_retry_count",
            ):
                if evidence_key in prior:
                    target[evidence_key] = deepcopy(prior[evidence_key])
            diagnostics["existing"] += 1
            target_diag["status"] = "existing"
            replay["targets"][target_id] = target
            diagnostics["targets"].append(target_diag)
            continue

        counts = _eligible_prefix_counts(market_rows, candidate)
        if cold_full_initialization:
            plan_revision = _stock_prefix_plan(market_rows, counts, candidate, previous_observations or {})
            next_count = prior.get("next_prefix_count")
            valid_cursor = (
                prior.get("status") == "complete" and next_count is None
                and prior.get("next_prefix_cutoff") is None
            ) or (
                prior.get("status") in {"pending", "error"}
                and type(next_count) is int and next_count in counts
                and prior.get("next_prefix_cutoff") == _prefix_cutoff(market_rows, next_count)
            )
            if prior.get("prefix_plan_revision") != plan_revision or not valid_cursor:
                if prior.get("status") in {"pending", "error", "complete"}:
                    target_diag["cursor_reset"] = True
                prior = {}
        if prior.get("status") == "complete":
            target = deepcopy(dict(prior))
            target["identity"] = deepcopy(candidate)
            target_diag["status"] = "complete"
            replay["targets"][target_id] = target
            diagnostics["targets"].append(target_diag)
            continue
        prior_error_retry_count = int(prior.get("error_retry_count") or 0)
        retrying_error = bool(
            prior.get("status") == "error"
            and retry_errors
            and prior_error_retry_count < 1
        )
        retained_errors = [
            deepcopy(dict(error))
            for error in prior.get("errors") or []
            if isinstance(error, Mapping)
        ]
        if prior.get("status") == "error" and not retrying_error:
            target = deepcopy(dict(prior))
            target["identity"] = deepcopy(candidate)
            target["errors"] = retained_errors
            target["error_retry_count"] = prior_error_retry_count
            target_diag["status"] = "error"
            target_diag["errors"] = retained_errors
            diagnostics["errors"].extend(retained_errors)
            replay["targets"][target_id] = target
            diagnostics["targets"].append(target_diag)
            continue
        next_count = prior.get("next_prefix_count")
        try:
            next_count = int(next_count) if next_count is not None else (counts[0] if counts else None)
        except (TypeError, ValueError, OverflowError):
            next_count = counts[0] if counts else None
        position = len(counts)
        if next_count is not None:
            if cold_full_initialization:
                position = counts.index(next_count)
            else:
                position = next((i for i, count in enumerate(counts) if count >= next_count), len(counts))
        target = {
            "identity": deepcopy(candidate),
            "status": "pending",
            "next_prefix_count": counts[position] if position < len(counts) else None,
            "attempted_prefixes": int(prior.get("attempted_prefixes") or 0),
            "error_retry_count": prior_error_retry_count,
        }
        if cold_full_initialization:
            target.update(
                prefix_plan_revision=plan_revision,
                no_match_prefixes=int(prior.get("no_match_prefixes") or 0),
                audit_rejected_prefixes=int(prior.get("audit_rejected_prefixes") or 0),
                last_prefix_rejection=deepcopy(prior.get("last_prefix_rejection")),
            )
        if retained_errors:
            target["errors"] = deepcopy(retained_errors)
            target["prior_errors"] = deepcopy(retained_errors)
            target["last_error"] = deepcopy(retained_errors[-1])
        recovered = False
        retry_started = False
        while position < len(counts):
            remaining_seconds = allowed_seconds - (time.monotonic() - started)
            if (
                diagnostics["attempted_prefixes"] >= allowed_attempts
                or target_diag["attempted_prefixes"] >= target_attempt_quota
                or remaining_seconds <= 0
                or (cold_full_initialization and remaining_seconds <= 1
                    and diagnostics["attempted_prefixes"] > 0)
            ):
                break
            count = counts[position]
            prefix = market_rows[:count]
            diagnostics["attempted_prefixes"] += 1
            target_diag["attempted_prefixes"] += 1
            target["attempted_prefixes"] += 1
            if retrying_error and not retry_started:
                target["error_retry_count"] = prior_error_retry_count + 1
                retry_started = True
            remaining = max(1, int(math.ceil(remaining_seconds)))
            try:
                events = _replay_first_events(
                    rows=prefix,
                    symbol=str(symbol),
                    base_level=str(base_level).upper(),
                    rust_bin=rust_bin,
                    timeout_seconds=remaining,
                    cold_full_initialization=cold_full_initialization,
                )
            except _PrefixAuditRejected as exc:
                target["audit_rejected_prefixes"] += 1
                target["last_prefix_rejection"] = {
                    "prefix_count": count, "prefix_cutoff": _prefix_cutoff(market_rows, count),
                    "message": str(exc),
                }
            except Exception as exc:  # operational evidence is retained for caller diagnostics
                if (cold_full_initialization and isinstance(exc, TimeoutError)
                        and diagnostics["attempted_prefixes"] > 1
                        and remaining < math.ceil(allowed_seconds)):
                    target_diag["deferred_reason"] = "insufficient_remaining_worker_budget"
                    if retrying_error and count == next_count:
                        target["error_retry_count"] = prior_error_retry_count
                        retry_started = False
                    break
                error = {
                    "target_id": target_id,
                    "prefix_count": count,
                    "error_type": type(exc).__name__,
                    "message": str(exc),
                }
                diagnostics["errors"].append(error)
                target_diag["errors"].append(error)
                target["status"] = "error"
                target["next_prefix_count"] = count
                all_errors = [*retained_errors, error]
                target["errors"] = all_errors
                target["prior_errors"] = deepcopy(retained_errors)
                target["last_error"] = deepcopy(error)
                break
            else:
                matching = [event for event in events
                            if _event_matches_candidate(event, candidate, prefix=prefix)]
                if len(matching) == 1:
                    rebuilt = _recovered_record(
                        matching[0], prefix=prefix, rows=market_rows, candidate=candidate
                    )
                    if rebuilt is not None:
                        event_id, record = rebuilt
                        history[event_id] = record
                        target.update(
                            status="recovered",
                            next_prefix_count=None,
                            recovered_event_id=event_id,
                            recovered_prefix_count=count,
                        )
                        target_diag["status"] = "recovered"
                        diagnostics["recovered"] += 1
                        recovered = True
                        break
                if cold_full_initialization:
                    target["no_match_prefixes"] += 1
            position += 1
            target["next_prefix_count"] = counts[position] if position < len(counts) else None
        if retrying_error and not retry_started:
            target["status"] = "error"
            target["errors"] = deepcopy(retained_errors)
            target_diag["status"] = "error"
            target_diag["errors"] = deepcopy(retained_errors)
            diagnostics["errors"].extend(deepcopy(retained_errors))
        elif not recovered and target["status"] != "error":
            if position >= len(counts):
                target["status"] = "complete"
                target["next_prefix_count"] = None
                target_diag["status"] = "complete"
            else:
                target["status"] = "pending"
                target_diag["status"] = "pending"
        elif target["status"] == "error":
            target_diag["status"] = "error"
        if cold_full_initialization:
            target["next_prefix_cutoff"] = _prefix_cutoff(market_rows, target["next_prefix_count"])
        replay["targets"][target_id] = target
        diagnostics["targets"].append(target_diag)

    if cold_full_initialization:
        for target_diag in diagnostics["targets"]:
            target = replay["targets"][target_diag["target_id"]]
            for key in ("next_prefix_cutoff", "no_match_prefixes", "audit_rejected_prefixes",
                        "last_prefix_rejection"):
                if key in target:
                    target_diag[key] = target[key]
    statuses = {str(row.get("status")) for row in replay["targets"].values()}
    if "error" in statuses:
        diagnostics["status"] = "error"
    elif "pending" in statuses:
        diagnostics["status"] = "pending"
    elif "recovered" in statuses:
        diagnostics["status"] = "recovered"
    elif statuses:
        diagnostics["status"] = "complete"
    replay["status"] = diagnostics["status"]
    replay["attempted_prefixes"] = sum(
        int(row.get("attempted_prefixes") or 0) for row in replay["targets"].values()
    )
    return {"history": history, "replay": replay, "diagnostics": diagnostics}


__all__ = ["anchor_replay_runtime_options", "recover_first_class_history"]


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "--causal-anchor-worker":
        raise SystemExit(2)
    raise SystemExit(_worker_main(Path(sys.argv[2]), Path(sys.argv[3])))

