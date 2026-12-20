from __future__ import annotations

if __name__ == "__main__":
    raise SystemExit("历史买卖点和旧版分析入口已停用。当前分析请使用 V70。")

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Replay official BSP analysis once per closed base bar; never publish to MT5."""

import argparse
import hashlib
import html
import json
import subprocess
import sys
import tempfile
import time
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[1]
from _paths import RUST_CORE_ROOT as CORE, REPO_ROOT as ROOT, add_project_paths  # noqa: E402
add_project_paths()
SRC = CORE / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _load_klines(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, Mapping):
        payload = payload.get("rows") or payload.get("klines") or payload.get("data") or []
    if not isinstance(payload, Sequence) or isinstance(payload, (str, bytes, bytearray)):
        raise ValueError("kline input must contain an array under rows/klines/data")
    rows = [dict(row) for row in payload if isinstance(row, Mapping)]
    if not rows:
        raise ValueError("kline input is empty")
    return rows


def select_proven_closed_rows(
    rows: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Exclude the unproven source tail and require strictly increasing bars.

    In a live-updated source file the last row may still be forming.  A row is
    accepted only when the frozen input also contains a strictly later row,
    which proves the accepted row's interval has ended without using wall-clock
    or timezone assumptions.
    """
    normalized = [dict(row) for row in rows if isinstance(row, Mapping)]
    if len(normalized) < 2:
        raise ValueError("at least two source rows are required to prove a closed bar")
    parsed = [
        _parse_market_time(
            str(row.get("time") or row.get("datetime") or row.get("timestamp") or "")
        )
        for row in normalized
    ]
    if any(value is None for value in parsed):
        raise ValueError("source rows contain an invalid market timestamp")
    if any(left >= right for left, right in zip(parsed, parsed[1:])):
        raise ValueError("source kline timestamps must be strictly increasing")
    return normalized[:-1], {
        "closure_proof": "strictly_later_source_row_exists",
        "excluded_unproven_tail_rows": 1,
    }


def _closed_time(row: Mapping[str, Any], base_level: str) -> str:
    from mt5_sync_support.closed_bars import kline_close_time

    return kline_close_time(row, base_level=base_level).strftime(
        "%Y-%m-%d %H:%M:%S"
    )


def _l0_segments_revision(segments: Sequence[Mapping[str, Any]]) -> str:
    return "sha256:" + hashlib.sha256(
        json.dumps(
            list(segments),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def resolve_official_structure_prefix(
    *,
    l0_segments: Sequence[Mapping[str, Any]],
    l0_revision: str,
    cached_l0_revision: str | None,
    cached_official: Mapping[str, Any],
    cached_validation: Mapping[str, Any],
    build_bundle: Callable[[Sequence[Mapping[str, Any]]], Mapping[str, Any]],
    validate_bundle: Callable[[Mapping[str, Any]], Mapping[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any], str, bool]:
    """Bind the cached official bundle to the exact observed L0 revision.

    Invalid official structures are cacheable observations too.  Recording their
    revision is essential: otherwise an invalid ``B`` revision overwrites the
    in-memory bundle while the cache key remains at an earlier valid ``A``.
    When the stream returns to ``A``, the stale key would then suppress a rebuild
    and leak the invalid ``B`` bundle into the online observer.
    """

    normalized_revision = str(l0_revision or "")
    if not normalized_revision:
        raise ValueError("official structure prefix requires a non-empty L0 revision")
    if cached_l0_revision == normalized_revision:
        if not cached_official or not cached_validation:
            raise RuntimeError("official structure cache key exists without its payload")
        return (
            dict(cached_official),
            dict(cached_validation),
            normalized_revision,
            False,
        )
    official = dict(build_bundle(l0_segments))
    validation = dict(validate_bundle(official))
    return official, validation, normalized_revision, True


def downstream_bundle_failure_details(
    bundle: Mapping[str, Any],
    *,
    lane: str,
) -> dict[str, Any] | None:
    """Return a fail-closed diagnostic when a downstream bundle is unusable."""

    status = str(bundle.get("status") or "").strip().lower()
    input_validation = (
        dict(bundle.get("input_validation") or {})
        if isinstance(bundle.get("input_validation"), Mapping)
        else {}
    )
    if status == "ok" and input_validation.get("passed") is True:
        return None
    reason = str(bundle.get("reason") or "").strip()
    if not reason:
        reason = (
            "input_validation_not_passed"
            if status == "ok"
            else "bundle_status_not_ok"
        )
    details: dict[str, Any] = {
        "lane": str(lane),
        "status": status or "missing",
        "reason": reason,
    }
    for key in (
        "input_validation",
        "macd_diagnostics",
        "prospective_tail_diagnostics",
    ):
        value = bundle.get(key)
        if isinstance(value, Mapping):
            details[key] = dict(value)
    return details


def _bundle_clock_revision(
    bundle: Mapping[str, Any],
    *,
    lane: str,
    l0_revision: str,
    close_time: str,
) -> str:
    revision = str(bundle.get("snapshot_revision") or "")
    if revision:
        return revision
    return "sha256:" + hashlib.sha256(
        json.dumps(
            {
                "kind": "blocked_downstream_bundle",
                "lane": str(lane),
                "l0_revision": str(l0_revision),
                "close_time": str(close_time),
                "status": str(bundle.get("status") or ""),
                "reason": str(bundle.get("reason") or ""),
                "input_validation": dict(bundle.get("input_validation") or {}),
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def runtime_checkpoint_due(
    *,
    generation_seq: int,
    cadence: int,
    force: bool = False,
) -> bool:
    """Select durability checkpoints without changing per-prefix observation."""

    normalized_cadence = int(cadence)
    if normalized_cadence < 1:
        raise ValueError("runtime checkpoint cadence must be at least one")
    generation = int(generation_seq)
    return bool(
        force
        or normalized_cadence == 1
        or generation == 1
        or generation % normalized_cadence == 0
    )


def iter_l0_prefix_journal(
    *,
    runner: Path,
    rows: Sequence[Mapping[str, Any]],
    warmup_count: int,
    replay_bars: int,
    base_level: str,
    input_path: Path,
) -> Iterator[dict[str, Any]]:
    """Stream one independently validated Rust L0 snapshot per closed prefix.

    ``rows`` must already have passed :func:`select_proven_closed_rows`.
    Rust is explicitly told that every supplied row is closed; Python then
    revalidates sequence, revision, segment count, and close clock before any
    snapshot reaches the BSP state machine.
    """
    normalized_rows = [
        dict(row) for row in rows if isinstance(row, Mapping)
    ]
    if len(normalized_rows) != len(rows) or not normalized_rows:
        raise ValueError("prefix journal requires non-empty normalized K-line rows")
    if warmup_count < 1 or warmup_count > len(normalized_rows):
        raise ValueError("prefix journal warmup_count is outside the proven rows")
    if replay_bars < 0:
        raise ValueError("prefix journal replay_bars cannot be negative")
    replay_end = min(len(normalized_rows), warmup_count + replay_bars)
    input_path.parent.mkdir(parents=True, exist_ok=True)
    input_path.write_text(
        json.dumps(normalized_rows, ensure_ascii=False),
        encoding="utf-8",
    )
    command = [
        str(runner),
        "--freq",
        str(base_level).strip().lower(),
        "--output",
        "-",
        "json-prefix-journal",
        "--file",
        str(input_path),
        "--warmup-bars",
        str(warmup_count),
        "--replay-bars",
        str(replay_bars),
        "--rows-are-proven-closed",
    ]
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    if process.stdout is None or process.stderr is None:
        process.terminate()
        raise RuntimeError("seg_runner prefix journal pipes are unavailable")
    expected_prefix_count = warmup_count
    completed = False
    try:
        for raw_line in process.stdout:
            line = raw_line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                raise RuntimeError(
                    f"seg_runner emitted non-JSON prefix output: {line[:200]}"
                ) from exc
            if not isinstance(payload, Mapping):
                raise RuntimeError("seg_runner prefix row is not a JSON object")
            row = dict(payload)
            try:
                prefix_count = int(row.get("prefix_bar_count"))
            except (TypeError, ValueError) as exc:
                raise RuntimeError("seg_runner prefix row has invalid prefix count") from exc
            if prefix_count != expected_prefix_count:
                raise RuntimeError(
                    "seg_runner prefix sequence mismatch: "
                    f"expected {expected_prefix_count}, got {prefix_count}"
                )
            if prefix_count > replay_end:
                raise RuntimeError("seg_runner emitted a prefix beyond the replay cutoff")
            segments = row.get("segments")
            if not isinstance(segments, list) or any(
                not isinstance(segment, Mapping) for segment in segments
            ):
                raise RuntimeError("seg_runner prefix row has invalid segments")
            if int(row.get("segment_count", -1)) != len(segments):
                raise RuntimeError("seg_runner prefix segment_count mismatch")
            expected_revision = _l0_segments_revision(segments)
            if str(row.get("l0_revision") or "") != expected_revision:
                raise RuntimeError("seg_runner prefix L0 revision mismatch")
            expected_close_time = _closed_time(
                normalized_rows[prefix_count - 1],
                base_level,
            )
            if str(row.get("closed_bar_time") or "") != expected_close_time:
                raise RuntimeError(
                    "seg_runner prefix close clock mismatch: "
                    f"expected {expected_close_time}, "
                    f"got {row.get('closed_bar_time')}"
                )
            yield row
            expected_prefix_count += 1
        stderr = process.stderr.read()
        return_code = process.wait()
        if return_code != 0:
            raise RuntimeError(
                f"seg_runner prefix journal failed ({return_code}): {stderr.strip()}"
            )
        if expected_prefix_count != replay_end + 1:
            raise RuntimeError(
                "seg_runner prefix journal ended early: "
                f"expected through {replay_end}, got through "
                f"{expected_prefix_count - 1}"
            )
        completed = True
    finally:
        if not completed and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except (subprocess.TimeoutExpired, TypeError):
                process.kill()
                process.wait()


def _jsonl(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    path.write_text(
        "".join(json.dumps(dict(row), ensure_ascii=False, sort_keys=True) + "\n" for row in rows),
        encoding="utf-8",
    )


def _latency_minutes(start: str, end: str) -> float | None:
    if not start or not end:
        return None
    try:
        left = datetime.strptime(start[:19].replace(".", "-"), "%Y-%m-%d %H:%M:%S")
        right = datetime.strptime(end[:19].replace(".", "-"), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return round((right - left).total_seconds() / 60.0, 6)


def _historical_discovery_latency_rows(
    rows: Sequence[Mapping[str, Any]], *, layer: str
) -> tuple[list[dict[str, Any]], int]:
    latencies: list[dict[str, Any]] = []
    censored = 0
    for raw in rows:
        if not isinstance(raw, Mapping):
            continue
        try:
            generation = int(raw.get("first_seen_generation") or 0)
        except (TypeError, ValueError):
            generation = 0
        if generation <= 1:
            censored += 1
            continue
        event = raw.get("event") if isinstance(raw.get("event"), Mapping) else {}
        structure_time = str(
            raw.get("anchor_time") or event.get("event_time") or ""
        )
        first_seen_time = str(raw.get("first_seen_time") or "")
        delay = _latency_minutes(structure_time, first_seen_time)
        if delay is None or delay < 0:
            continue
        latencies.append(
            {
                "layer": layer,
                "event_id": str(
                    raw.get("event_id")
                    or ""
                ),
                "code": str(
                    raw.get("bsp_code")
                    or raw.get("display_code")
                    or ""
                ),
                "structure_time": structure_time,
                "first_seen_time": first_seen_time,
                "first_seen_generation": generation,
                "structure_to_first_seen_minutes": delay,
                "observation_start_censored": False,
            }
        )
    return latencies, censored


def _stable_mapping_fingerprint(value: Any) -> str:
    """Hash a state fragment for scheduler change detection only."""

    return "sha256:" + hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()


_REPLAY_SEMANTIC_SCHEDULE_KEYS = frozenset(
    {
        "replay_mode",
        "evaluation_path",
        "evaluation_reason",
        "causal_status",
        "scheduler_elapsed_ms",
        "bundle_build_elapsed_ms",
        "full_evaluation_count",
        "light_evaluation_count",
        "non_causal_evaluation_count",
        "official_structure_recomputed",
        "evaluation_elapsed_ms_by_path",
    }
)
def _normalize_replay_semantics(value: Any, *, parent_key: str = "") -> Any:
    """Normalize semantic replay state for strict/hybrid equivalence checks.

    Scheduling and performance annotations are intentionally excluded.  All
    structure, event, snapshot, MACD, center, and rules revisions remain in
    the fingerprint: a revision is semantic evidence, not a cache hint.
    """

    if isinstance(value, Mapping):
        normalized: dict[str, Any] = {}
        for raw_key, raw_value in value.items():
            key = str(raw_key)
            if key in _REPLAY_SEMANTIC_SCHEDULE_KEYS:
                continue
            normalized[key] = _normalize_replay_semantics(
                raw_value,
                parent_key=key,
            )
        return normalized
    if isinstance(value, (list, tuple)):
        return [
            _normalize_replay_semantics(item, parent_key=parent_key)
            for item in value
        ]
    if isinstance(value, set):
        normalized_items = [
            _normalize_replay_semantics(item, parent_key=parent_key)
            for item in value
        ]
        return sorted(
            normalized_items,
            key=lambda item: json.dumps(
                item,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            ),
        )
    return value


def _semantic_replay_fingerprint(
    *,
    observation: Mapping[str, Any],
    formal_state: Mapping[str, Any],
    warning_state: Mapping[str, Any],
    prewatch_state: Mapping[str, Any],
    event_bundle: Mapping[str, Any],
) -> str:
    """Hash complete per-prefix observer semantics, excluding path metadata."""

    payload = {
        "observation": dict(observation),
        "formal_state": dict(formal_state),
        "macd_early_warning_state": dict(warning_state),
        "macd_prewatch_state": dict(prewatch_state),
        "event_bundle": {
            key: event_bundle.get(key)
            for key in (
                # Revisions are part of the official event contract and must
                # invalidate equivalence when they change.
                "event_revision",
                "snapshot_revision",
                "structure_manifest_revision",
                "manifest_revision",
                "bundle_revision",
                "current_bundle_revision",
                "generation_revision",
                "center_revision",
                "rules_revision",
                "events",
                "historical_morphology_events",
                "opportunity_evidence_updates",
                "prospective_tail_setups",
                "prewatch_tail_setups",
                "prospective_tail_diagnostics",
                "macd_early_warning_observations",
                "macd_early_warning_diagnostics",
                "macd_prewatch_warning_observations",
                "macd_prewatch_warning_diagnostics",
                "pending_diagnostics",
            )
        },
    }
    return _stable_mapping_fingerprint(_normalize_replay_semantics(payload))


def _full_bundle_activity_snapshot(bundle: Mapping[str, Any]) -> dict[str, Any]:
    """Retain only FULL-builder activity needed to guard later LIGHT reuse."""

    sequence_keys = (
        "prospective_tail_setups",
        "prewatch_tail_setups",
        "macd_early_warning_observations",
        "macd_prewatch_warning_observations",
        "pending_diagnostics",
    )
    diagnostic_keys = (
        "prospective_tail_diagnostics",
        "macd_early_warning_diagnostics",
        "macd_prewatch_warning_diagnostics",
    )
    return {
        **{
            key: deepcopy(bundle.get(key) or [])
            for key in sequence_keys
        },
        **{
            key: deepcopy(bundle.get(key) or {})
            for key in diagnostic_keys
        },
        "events": deepcopy([
            *list(bundle.get("events") or []),
            *list(bundle.get("opportunity_evidence_updates") or []),
        ]),
    }


def _ledger_fingerprint(ledger: Any) -> str:
    """Return the causal identity of the ledger visible at a prefix."""

    return _stable_mapping_fingerprint(ledger)


def _ledger_changed_since_full_bundle(
    *,
    current_ledger_fingerprint: str,
    bundle_ledger_fingerprint: str | None,
) -> bool:
    """Compare the observer ledger with the ledger consumed by the last FULL."""

    return bool(
        bundle_ledger_fingerprint is not None
        and current_ledger_fingerprint != bundle_ledger_fingerprint
    )


def _commit_full_bundle_scheduler_facts(
    *,
    bundle: Mapping[str, Any],
    consumed_ledger_fingerprint: str,
    bundle_failure: Mapping[str, Any] | None,
    prior_bundle_ledger_fingerprint: str | None,
    prior_activity: Mapping[str, Any] | None,
) -> tuple[str | None, dict[str, Any] | None]:
    """Commit only a successful FULL builder's input facts.

    The caller must pass the ledger fingerprint captured *before* the
    observer consumes the bundle.  This ordering preserves the one-prefix
    edge where a newly emitted realtime anchor forces the next prefix FULL.
    """

    if bundle_failure is not None:
        return prior_bundle_ledger_fingerprint, (
            dict(prior_activity) if isinstance(prior_activity, Mapping) else None
        )
    return consumed_ledger_fingerprint, _full_bundle_activity_snapshot(bundle)


def _prefix_root_l0_idx(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    previous_bundle: Mapping[str, Any],
) -> int:
    roots = [
        int(root)
        for row in l0_segments
        if isinstance(row, Mapping)
        for root in (row.get("source_root_l0_segment_indices") or [])
    ]
    if roots:
        return max(roots)
    # Some seg-runner revisions omit root provenance on an unchanged tail.
    # The prior successful FULL bundle is the only causal fallback; a missing
    # cutoff remains fail-closed at -1 and will make LIGHT construction fail.
    try:
        prior_cutoff = int(previous_bundle.get("as_of_root_l0_idx"))
    except (TypeError, ValueError):
        prior_cutoff = -1
    return prior_cutoff


def _build_light_bsp_event_bundle(
    *,
    previous_bundle: Mapping[str, Any],
    official: Mapping[str, Any],
    validation: Mapping[str, Any],
    symbol: str,
    base_level: str,
    prefix_rows: Sequence[Mapping[str, Any]],
    as_of_root_l0_idx: int,
    snapshot_revision: str,
    close_time: str,
) -> dict[str, Any]:
    """Build an observer-consumable idle bundle without BSP recomputation.

    The cached official structure and revision remain untouched.  Only the
    current closed-bar market snapshot/clock-dependent fields are refreshed;
    all activity arrays are empty so the three online observers can advance
    their clocks and revoke stale candidates without inventing new evidence.
    """

    from chan_bsp.execution_policy import current_execution_policy
    from chan_bsp.market_structure_snapshot import (
        build_current_l1_structure_snapshot,
    )

    if str(previous_bundle.get("status") or "") != "ok":
        raise ValueError("light bundle requires a previously valid full bundle")
    if dict(validation).get("passed") is not True:
        raise ValueError("light bundle requires a valid official contract")
    levels = dict(official.get("levels") or {})
    centers_by_level = dict(official.get("centers_by_level") or {})
    manifest = dict(official.get("manifest") or {})
    generation = dict(official.get("mt5_generation") or {})
    cached_historical_morphology_events = [
        deepcopy(dict(event))
        for event in (previous_bundle.get("historical_morphology_events") or [])
        if isinstance(event, Mapping)
    ]
    market_snapshot = build_current_l1_structure_snapshot(
        symbol=symbol,
        base_level=base_level,
        levels=levels,
        centers_by_level=centers_by_level,
        proven_closed_klines=prefix_rows,
        as_of_root_l0_idx=int(as_of_root_l0_idx),
        snapshot_revision=str(snapshot_revision),
        manifest_revision=str(manifest.get("revision") or ""),
        generation_revision=str(generation.get("revision") or ""),
        formal_events=(),
        historical_morphology_events=cached_historical_morphology_events,
        prospective_tail_setups=(),
        execution_policy=current_execution_policy(),
    )
    # Keep the same top-level contract as a full official bundle.  The
    # diagnostics are explicitly successful-but-idle, not unavailable; this
    # lets all observers consume the current close and revoke safely.
    empty_diagnostics = {
        "status": "ok",
        # Keep diagnostics semantically identical to a FULL idle bundle.  The
        # evaluation path is already recorded on the observation; embedding a
        # LIGHT-only reason here would make equivalence fingerprints differ.
        "reason": "",
        "evaluated_prospective_setup_count": 0,
        "status_counts": {},
        "reason_counts": {},
        "evaluations": [],
    }
    empty_prewatch_diagnostics = {
        "status": "ok",
        "reason": "",
        "evaluated_prewatch_setup_count": 0,
        "status_counts": {},
        "reason_counts": {},
        "evaluations": [],
    }
    return {
        "schema_version": "chan_bsp_events_v1",
        "execution_policy": current_execution_policy(),
        "status": "ok",
        "reason": "light_idle_prefix",
        "official_engine": "sidepath_same_level",
        "trade_system": deepcopy(dict(previous_bundle.get("trade_system") or {})),
        "input_validation": deepcopy(dict(validation)),
        "macd_diagnostics": {
            "status": "ok",
            "reason": "light_idle_prefix",
            "errors": [],
            "levels": [],
        },
        "symbol": str(symbol).strip().upper(),
        "base_level": str(base_level).strip().upper(),
        "as_of_root_l0_idx": int(as_of_root_l0_idx),
        "snapshot_revision": str(snapshot_revision),
        "manifest_revision": str(
            manifest.get("revision")
            or previous_bundle.get("manifest_revision")
            or ""
        ),
        "generation_revision": str(
            generation.get("revision")
            or previous_bundle.get("generation_revision")
            or ""
        ),
        "event_count": 0,
        "historical_morphology_event_count": len(
            cached_historical_morphology_events
        ),
        "total_analysis_event_count": len(cached_historical_morphology_events),
        "triggered_count": 0,
        "actionable_triggered_count": 0,
        "latest_market_time": str(close_time),
        "expire_minutes": int(previous_bundle.get("expire_minutes") or 30),
        "first_class_anchor_ledger": [],
        "realtime_l0_trend_turn_anchor_candidates": [],
        "second_class_diagnostics": {
            "historical_morphology_anchor_allowed": True,
            "current_growth_requires_realtime_first_anchor": True,
            "raw_structural_count": 0,
            "accepted_structural_count": 0,
            "blocked_current_without_realtime_anchor_count": 0,
        },
        "events": [],
        "opportunity_evidence_updates": [],
        "historical_morphology_events": cached_historical_morphology_events,
        "prospective_tail_setup_count": 0,
        "prospective_tail_setups": [],
        "prewatch_tail_setup_count": 0,
        "prewatch_tail_setups": [],
        "prospective_tail_diagnostics": {
            "status": "ok",
            "families": ["first", "second", "third"],
            "reason": "",
            "raw_setup_count": 0,
            "watch_setup_count": 0,
            "prewatch_setup_count": 0,
            "prewatch_reason_counts": {},
        },
        "macd_early_warning_count": 0,
        "macd_early_warning_observations": [],
        "macd_early_warning_diagnostics": deepcopy(empty_diagnostics),
        "macd_prewatch_warning_count": 0,
        "macd_prewatch_warning_observations": [],
        "macd_prewatch_warning_diagnostics": deepcopy(
            empty_prewatch_diagnostics
        ),
        "market_structure_snapshot": market_snapshot,
    }


def _replay_final_segment_audit(
    *,
    args: argparse.Namespace,
    rows: Sequence[Mapping[str, Any]],
    source_rows: Sequence[Mapping[str, Any]],
    runner: Path,
    output_dir: Path,
    replay_started_perf: float | None = None,
    replay_entry_wall_time: str | None = None,
) -> dict[str, Any]:
    """Run the explicitly non-causal final-snapshot historical audit.

    This path never constructs an online observer, journal, outbox, or anchor
    ledger.  It writes a separate schema so consumers cannot mistake a final
    snapshot event for a realtime observation.
    """

    from chan_bsp.bundle import build_official_bsp_event_bundle
    from mt5_sync_support.higher_level import (
        build_l0_to_l4_delivery,
        validate_l0_to_l4_sidepath_bundle,
    )

    started = time.perf_counter()
    replay_started = (
        float(replay_started_perf)
        if replay_started_perf is not None
        else started
    )
    normalized_rows = [dict(row) for row in rows]
    if not normalized_rows:
        raise ValueError("final-segment audit requires at least one proven row")
    with tempfile.TemporaryDirectory(prefix="chan-bsp-final-segment-") as temporary:
        prefix_input = Path(temporary) / "final_window.json"
        final_prefix = next(
            iter_l0_prefix_journal(
                runner=runner,
                rows=normalized_rows,
                warmup_count=len(normalized_rows),
                replay_bars=0,
                base_level=args.base_level,
                input_path=prefix_input,
            )
        )
    segments = list(final_prefix.get("segments") or [])
    official = build_l0_to_l4_delivery(
        segments,
        symbol=args.symbol,
        base_level=args.base_level,
    )
    validation = validate_l0_to_l4_sidepath_bundle(official)
    bsp = build_official_bsp_event_bundle(
        bundle=official,
        symbol=args.symbol,
        base_level=args.base_level,
        klines=normalized_rows,
        contract_validation=validation,
        first_class_anchor_ledger=(),
    )
    close_time = _closed_time(normalized_rows[-1], args.base_level)
    artifact_boundary_perf = time.perf_counter()
    artifact_boundary_wall_time = datetime.now().astimezone().isoformat(
        timespec="milliseconds"
    )
    report = {
        "schema_version": "chan_bsp_final_segment_audit_report_v1",
        "status": "complete",
        "mode": "final-segment",
        "causal_status": "NON_CAUSAL",
        "execution_boundary": "local_historical_audit_only_no_online_artifacts",
        "online_observers_constructed": False,
        "online_outbox_generated": False,
        "realtime_first_class_anchor_ledger_generated": False,
        "first_seen_semantics": "NOT_APPLICABLE",
        "decision_cutoff_semantics": "FINAL_SNAPSHOT_ONLY",
        "source_kline_count": len(source_rows),
        "selected_window_count": len(normalized_rows),
        "final_closed_bar_time": close_time,
        "l0_revision": str(final_prefix.get("l0_revision") or ""),
        "l0_segment_count": len(segments),
        "official_validation": dict(validation),
        "bsp_status": str(bsp.get("status") or ""),
        "historical_event_count": len(bsp.get("historical_morphology_events") or []),
        "current_snapshot_event_count": len(bsp.get("events") or []),
        "events": [dict(row) for row in (bsp.get("events") or []) if isinstance(row, Mapping)],
        "historical_morphology_events": [
            dict(row)
            for row in (bsp.get("historical_morphology_events") or [])
            if isinstance(row, Mapping)
        ],
        "timing_ms": round((time.perf_counter() - started) * 1000.0, 6),
        "replay_entry_wall_time": replay_entry_wall_time or "",
        "artifact_boundary": "before_final_segment_artifact_write",
        "artifact_boundary_wall_time": artifact_boundary_wall_time,
        "e2e_to_artifact_boundary_ms": round(
            (artifact_boundary_perf - replay_started) * 1000.0,
            6,
        ),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    online_artifact_names = {
        "online_state.json",
        "online_state.runtime.json",
        "outbox.jsonl",
        "realtime_first_class_anchor_ledger.json",
        "signal_journal.jsonl",
        "prefix_observations.jsonl",
    }
    if any((output_dir / name).exists() for name in online_artifact_names):
        raise ValueError(
            "final-segment output directory already contains online artifacts; "
            "use a separate directory"
        )
    report_path = output_dir / "final_segment_audit_report.json"
    bundle_path = output_dir / "final_segment_official_bundle.json"
    l0_path = output_dir / "final_segment_l0.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    bundle_path.write_text(
        json.dumps(dict(bsp), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    l0_path.write_text(
        json.dumps(
            {
                "schema_version": "chan_bsp_final_segment_l0_v1",
                "causal_status": "NON_CAUSAL",
                "l0_revision": str(final_prefix.get("l0_revision") or ""),
                "segments": segments,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return {
        "report": report,
        "paths": {
            "report": str(report_path),
            "bundle": str(bundle_path),
            "l0": str(l0_path),
        },
    }


def build_replay_report(
    state: Mapping[str, Any],
    *,
    metadata: Mapping[str, Any],
    observations: Sequence[Mapping[str, Any]],
    macd_early_warning_state: Mapping[str, Any] | None = None,
    macd_prewatch_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    from chan_bsp.online.macd_early_warning import (
        MACD_EARLY_WARNING_RULES_REVISION,
        MACD_PREWATCH_WARNING_RULES_REVISION,
        MACD_WARNING_BSP_CONTRACT,
    )

    journal = list(state.get("signal_journal") or [])
    outbox = list(state.get("outbox") or [])
    historical = list(state.get("historical_annotations") or [])
    latencies = [
        {
            "signal_id": signal.get("signal_id"),
            "bsp_code": signal.get("bsp_code"),
            **{
                key: signal[key] for key in ("opportunity_id", "bsp_codes", "merged_bsp_code")
                if signal.get(key)
            },
            "anchor_to_first_seen_minutes": _latency_minutes(
                str(signal.get("anchor_time") or ""),
                str(signal.get("first_seen_time") or ""),
            ),
            "first_seen_to_evidence_minutes": _latency_minutes(
                str(signal.get("first_seen_time") or ""),
                str(signal.get("evidence_complete_time") or ""),
            ),
            "evidence_to_signal_minutes": _latency_minutes(
                str(signal.get("evidence_complete_time") or ""),
                str(signal.get("signal_time") or ""),
            ),
        }
        for signal in outbox
    ]
    counts = {
        name: sum(1 for row in journal if str(row.get("to_state") or "") == name)
        for name in (
            "WATCH_L1",
            "WAIT_L0_CONFIRM",
            "READY_NOW",
            "TRIGGERED",
            "EMITTED",
            "CANCELLED",
            "SUPERSEDED",
        )
    }
    counts["BACKFILLED_HISTORICAL_ANCHOR"] = len(historical)
    discovery_latencies, warmup_censored = _historical_discovery_latency_rows(
        historical,
        layer="formal",
    )
    causal_checks_run = int(metadata.get("causal_checks_run") or 0)
    future_function_violations = int(
        metadata.get("future_function_violations")
        if metadata.get("future_function_violations") is not None
        else -1
    )
    def warning_summary(
        lane_state: Mapping[str, Any] | None,
        *,
        prefix: str,
        rules_revision: str,
        restart_metadata_key: str,
    ) -> dict[str, Any]:
        normalized_state = dict(lane_state or {})
        lane_journal = [
            dict(row)
            for row in (normalized_state.get("journal") or [])
            if isinstance(row, Mapping)
        ]
        lane_alerts = [
            dict(row)
            for row in (normalized_state.get("alerts") or [])
            if isinstance(row, Mapping)
        ]
        lane_open_predictions = [
            dict(row)
            for row in (normalized_state.get("open_predictions") or [])
            if isinstance(row, Mapping)
        ]
        supported_bsp_codes = list(MACD_WARNING_BSP_CONTRACT)

        def warning_code(row: Mapping[str, Any]) -> str:
            nested = row.get("observation")
            observation = dict(nested) if isinstance(nested, Mapping) else {}
            return str(row.get("bsp_code") or observation.get("bsp_code") or "")

        alert_counts_by_bsp_code = {
            code: sum(1 for row in lane_alerts if warning_code(row) == code)
            for code in supported_bsp_codes
        }
        current_visible_counts_by_bsp_code = {
            code: sum(
                1
                for row in lane_open_predictions
                if warning_code(row) == code
            )
            for code in supported_bsp_codes
        }
        evaluated_reason_counts: dict[str, int] = {}
        evaluated_status_counts: dict[str, int] = {}
        observation_status_counts: dict[str, int] = {}
        observation_reason_counts: dict[str, int] = {}
        observation_count = 0
        for observation in observations:
            status_key = f"{prefix}_observation_status"
            reason_key = f"{prefix}_observation_reason"
            if status_key in observation or reason_key in observation:
                observation_count += 1
                status = str(observation.get(status_key) or "unknown")
                reason = str(observation.get(reason_key) or "")
                observation_status_counts[status] = (
                    observation_status_counts.get(status, 0) + 1
                )
                if reason:
                    observation_reason_counts[reason] = (
                        observation_reason_counts.get(reason, 0) + 1
                    )
            for name, target in (
                (f"{prefix}_reason_counts", evaluated_reason_counts),
                (f"{prefix}_status_counts", evaluated_status_counts),
            ):
                raw_counts = observation.get(name)
                if not isinstance(raw_counts, Mapping):
                    continue
                for key, value in raw_counts.items():
                    try:
                        target[str(key)] = (
                            target.get(str(key), 0) + int(value)
                        )
                    except (TypeError, ValueError):
                        continue
        return {
            "rules_revision": rules_revision,
            "formal_state_machine_isolated": True,
            "formal_outbox_write_allowed": False,
            "first_class_anchor_ledger_write_allowed": False,
            "observation_count": observation_count,
            "observation_status_counts": observation_status_counts,
            "observation_reason_counts": observation_reason_counts,
            "restart_idempotency_verified": (
                metadata.get(restart_metadata_key) is True
            ),
            "supported_bsp_codes": supported_bsp_codes,
            "alert_count": len(lane_alerts),
            "alert_counts_by_bsp_code": alert_counts_by_bsp_code,
            "visible_count": sum(
                1
                for row in lane_journal
                if str(row.get("to_state") or "") == "PREDICTION_VISIBLE"
            ),
            "revoked_count": sum(
                1
                for row in lane_journal
                if str(row.get("to_state") or "") == "PREDICTION_REVOKED"
            ),
            "current_visible_count": len(lane_open_predictions),
            "current_visible_counts_by_bsp_code": (
                current_visible_counts_by_bsp_code
            ),
            "blocked_observation_count": len(
                normalized_state.get("blocked_observations") or []
            ),
            "evaluated_status_counts": evaluated_status_counts,
            "pending_reason_counts": evaluated_reason_counts,
        }

    warning_summary_payload = warning_summary(
        macd_early_warning_state,
        prefix="macd_early_warning",
        rules_revision=MACD_EARLY_WARNING_RULES_REVISION,
        restart_metadata_key=(
            "macd_early_warning_restart_idempotency_verified"
        ),
    )
    prewatch_summary_payload = warning_summary(
        macd_prewatch_state,
        prefix="macd_prewatch",
        rules_revision=MACD_PREWATCH_WARNING_RULES_REVISION,
        restart_metadata_key="prewatch_restart_idempotency_verified",
    )
    market_snapshot = dict(
        state.get("market_structure_snapshot") or {}
    )
    market_as_of = dict(market_snapshot.get("as_of") or {})
    market_center = dict(
        market_snapshot.get("reference_center") or {}
    )
    market_position = dict(
        market_snapshot.get("price_position") or {}
    )
    market_chan_state = dict(market_snapshot.get("chan_state") or {})
    market_decision = dict(market_snapshot.get("decision") or {})
    market_summary = {
        "schema_version": str(
            market_snapshot.get("schema_version") or ""
        ),
        "status": str(market_snapshot.get("status") or "unavailable"),
        "bar_close_time": str(
            market_as_of.get("bar_close_time") or ""
        ),
        "close": market_as_of.get("close"),
        "reference_center_id": market_center.get("center_id"),
        "price_position": str(market_position.get("code") or ""),
        "chan_state": str(market_chan_state.get("code") or ""),
        "entry_authorized": (
            market_decision.get("entry_authorized") is True
        ),
        "ea_export_allowed": (
            market_decision.get("ea_export_allowed") is True
        ),
    }
    path_counts: dict[str, int] = {}
    path_reason_counts: dict[str, int] = {}
    elapsed_by_path: dict[str, float] = {}
    for observation in observations:
        path = str(observation.get("evaluation_path") or "FULL")
        path_counts[path] = path_counts.get(path, 0) + 1
        reason = str(observation.get("evaluation_reason") or "")
        if reason:
            path_reason_counts[reason] = path_reason_counts.get(reason, 0) + 1
        try:
            elapsed = float(observation.get("bundle_build_elapsed_ms") or 0.0)
        except (TypeError, ValueError):
            elapsed = 0.0
        elapsed_by_path[path] = round(elapsed_by_path.get(path, 0.0) + elapsed, 6)
    expected_path_counts = {
        "full_evaluation_count": path_counts.get("FULL", 0),
        "light_evaluation_count": path_counts.get("LIGHT", 0),
        "non_causal_evaluation_count": path_counts.get("NON_CAUSAL", 0),
    }
    for metadata_key, expected_count in expected_path_counts.items():
        if metadata_key not in metadata or metadata.get(metadata_key) is None:
            continue
        try:
            actual_count = int(metadata.get(metadata_key))
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"{metadata_key} must be an integer when supplied"
            ) from exc
        if actual_count != expected_count:
            raise ValueError(
                f"{metadata_key} disagrees with observations: "
                f"metadata={actual_count}, observations={expected_count}"
            )
    return {
        "schema_version": "chan_bsp_online_prefix_replay_report_v1",
        "status": "complete",
        "execution_boundary": "local_audit_only_no_mt5_no_ea",
        "replay_granularity": "one_observation_per_closed_base_bar",
        "replay_mode": str(metadata.get("replay_mode") or "strict-bar"),
        "causal_status": (
            "NON_CAUSAL"
            if str(metadata.get("replay_mode") or "") == "final-segment"
            else "CAUSAL"
        ),
        "metadata": dict(metadata),
        "replay_entry_wall_time": str(
            metadata.get("replay_entry_wall_time") or ""
        ),
        "prefix_replay_end_wall_time": str(
            metadata.get("prefix_replay_end_wall_time") or ""
        ),
        "artifact_boundary_wall_time": str(
            metadata.get("artifact_boundary_wall_time") or ""
        ),
        "prefix_replay_elapsed_ms": metadata.get("prefix_replay_elapsed_ms"),
        "e2e_to_artifact_boundary_ms": metadata.get(
            "e2e_to_artifact_boundary_ms"
        ),
        "observation_count": len(observations),
        "first_observation": dict(observations[0]) if observations else {},
        "last_observation": dict(observations[-1]) if observations else {},
        "counts": counts,
        "outbox_count": len(outbox),
        "realtime_first_class_anchor_count": len(
            state.get("realtime_first_class_anchor_ledger") or []
        ),
        "realtime_l0_trend_turn_anchor_count": len(
            state.get("realtime_l0_trend_turn_anchor_ledger") or []
        ),
        "historical_annotation_count": len(historical),
        "blocked_observation_count": len(state.get("blocked_observations") or []),
        "causal_checks_run": causal_checks_run,
        "future_function_violations": future_function_violations,
        "restart_idempotency_verified": metadata.get("restart_idempotency_verified") is True,
        "latencies": latencies,
        "historical_discovery_latencies": discovery_latencies,
        "warmup_censored_historical_count": warmup_censored,
        "macd_early_warning": warning_summary_payload,
        "macd_prewatch": prewatch_summary_payload,
        "market_structure_snapshot": market_summary,
        "evaluation_path_counts": path_counts,
        "evaluation_reason_counts": path_reason_counts,
        "evaluation_elapsed_ms_by_path": elapsed_by_path,
        "full_evaluation_count": expected_path_counts["full_evaluation_count"],
        "light_evaluation_count": expected_path_counts["light_evaluation_count"],
        "non_causal_evaluation_count": expected_path_counts[
            "non_causal_evaluation_count"
        ],
        "semantic_mapping": {
            "status": "engineering_only",
            "claims_original_text_equivalence": False,
            "reason": "official L0/L1 segments are not yet proven equivalent to complete original-text movements",
        },
    }


def audit_causal_snapshot(
    event_bundle: Mapping[str, Any],
    *,
    as_of_bar_close_time: str,
) -> tuple[int, list[dict[str, Any]]]:
    """Check that current-prefix BSP evidence does not cross its decision cutoff."""
    checks = 0
    violations: list[dict[str, Any]] = []
    cutoff_root = int(event_bundle.get("as_of_root_l0_idx") or -1)
    cutoff_time = _parse_market_time(as_of_bar_close_time)
    all_events = [
        *list(event_bundle.get("events") or []),
        *list(event_bundle.get("opportunity_evidence_updates") or []),
        *list(event_bundle.get("prospective_tail_setups") or []),
        *list(event_bundle.get("prospective_setups") or []),
        *list(
            event_bundle.get("realtime_l0_trend_turn_anchor_candidates") or []
        ),
    ]
    for event in all_events:
        if not isinstance(event, Mapping):
            continue
        event_id = str(event.get("event_id") or "")
        for field in ("event_time", "structure_time"):
            value = str(event.get(field) or "")
            if not value:
                continue
            checks += 1
            parsed = _parse_market_time(value)
            if parsed is None or cutoff_time is None or parsed > cutoff_time:
                violations.append(
                    {
                        "event_id": event_id,
                        "kind": "event_time_after_cutoff",
                        "field": field,
                        "value": value,
                        "cutoff": as_of_bar_close_time,
                    }
                )
        roots: list[int] = []

        def collect_roots(value: Any, path: str = "event") -> None:
            if isinstance(value, Mapping):
                for key, child in value.items():
                    child_path = f"{path}.{key}"
                    if (
                        "root_l0" in str(key)
                        and isinstance(child, Sequence)
                        and not isinstance(child, (str, bytes, bytearray))
                    ):
                        for root in child:
                            try:
                                roots.append(int(root))
                            except (TypeError, ValueError):
                                violations.append(
                                    {
                                        "event_id": event_id,
                                        "kind": "invalid_root_provenance",
                                        "field": child_path,
                                        "value": root,
                                    }
                                )
                    else:
                        collect_roots(child, child_path)
            elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
                for index, child in enumerate(value):
                    collect_roots(child, f"{path}[{index}]")

        collect_roots(event)
        if roots:
            checks += 1
            if max(roots) > cutoff_root:
                violations.append(
                    {
                        "event_id": event_id,
                        "kind": "root_provenance_after_cutoff",
                        "max_root": max(roots),
                        "cutoff_root": cutoff_root,
                    }
                )
        event_as_of = dict(event.get("as_of") or {})
        if event_as_of:
            checks += 1
            try:
                event_cutoff = int(
                    event_as_of.get("root_l0_idx")
                    if event_as_of.get("root_l0_idx") is not None
                    else event.get("as_of_root_l0_idx")
                )
            except (TypeError, ValueError):
                event_cutoff = -1
            if event_as_of.get("verified") is not True or event_cutoff != cutoff_root:
                violations.append(
                    {
                        "event_id": event_id,
                        "kind": "event_as_of_contract_mismatch",
                        "event_cutoff_root": event_cutoff,
                        "bundle_cutoff_root": cutoff_root,
                        "verified": event_as_of.get("verified"),
                    }
                )
    raw_market_snapshot = event_bundle.get("market_structure_snapshot")
    if isinstance(raw_market_snapshot, Mapping):
        market_snapshot = dict(raw_market_snapshot)
        market_as_of = dict(market_snapshot.get("as_of") or {})
        market_decision = dict(market_snapshot.get("decision") or {})
        checks += 4
        if (
            str(market_as_of.get("bar_close_time") or "")
            != str(as_of_bar_close_time)
        ):
            violations.append(
                {
                    "kind": "market_snapshot_clock_mismatch",
                    "snapshot_cutoff": market_as_of.get(
                        "bar_close_time"
                    ),
                    "current_cutoff": as_of_bar_close_time,
                }
            )
        try:
            market_root = int(market_as_of.get("root_l0_idx"))
        except (TypeError, ValueError):
            market_root = -1
        if market_root != cutoff_root:
            violations.append(
                {
                    "kind": "market_snapshot_root_cutoff_mismatch",
                    "snapshot_root": market_root,
                    "bundle_root": cutoff_root,
                }
            )
        if str(
            market_as_of.get("source_structure_snapshot_revision") or ""
        ) != str(event_bundle.get("snapshot_revision") or ""):
            violations.append(
                {
                    "kind": "market_snapshot_source_revision_mismatch",
                    "snapshot_source_revision": market_as_of.get(
                        "source_structure_snapshot_revision"
                    ),
                    "bundle_snapshot_revision": event_bundle.get(
                        "snapshot_revision"
                    ),
                }
            )
        if (
            market_decision.get("entry_authorized") is not False
            or market_decision.get("ea_export_allowed") is not False
        ):
            violations.append(
                {
                    "kind": (
                        "market_snapshot_execution_isolation_violation"
                    ),
                }
            )
    return checks, violations


def audit_macd_early_warning_snapshot(
    event_bundle: Mapping[str, Any],
    *,
    as_of_bar_close_time: str,
    observation_key: str = "macd_early_warning_observations",
) -> tuple[int, list[dict[str, Any]]]:
    """Audit each warning against the exact official prefix that produced it."""

    checks = 0
    violations: list[dict[str, Any]] = []
    cutoff_time = _parse_market_time(as_of_bar_close_time)
    try:
        cutoff_root = int(event_bundle.get("as_of_root_l0_idx"))
    except (TypeError, ValueError):
        cutoff_root = -1
    for raw_warning in (
        event_bundle.get(observation_key) or []
    ):
        if not isinstance(raw_warning, Mapping):
            continue
        warning = dict(raw_warning)
        prediction_id = str(warning.get("prediction_id") or "")

        checks += 1
        warning_time = _parse_market_time(
            str(
                warning.get("event_time")
                or warning.get("structure_terminal_time")
                or ""
            )
        )
        if (
            warning_time is None
            or cutoff_time is None
            or warning_time > cutoff_time
        ):
            violations.append(
                {
                    "prediction_id": prediction_id,
                    "kind": "warning_time_after_cutoff",
                    "value": warning.get("event_time"),
                    "cutoff": as_of_bar_close_time,
                }
            )

        checks += 1
        try:
            marker_root = int(warning.get("marker_root_l0_idx"))
        except (TypeError, ValueError):
            marker_root = cutoff_root + 1
        if marker_root > cutoff_root:
            violations.append(
                {
                    "prediction_id": prediction_id,
                    "kind": "warning_marker_root_after_cutoff",
                    "marker_root": marker_root,
                    "cutoff_root": cutoff_root,
                }
            )

        checks += 1
        try:
            evidence_root = int(
                dict(warning.get("evidence") or {}).get(
                    "evidence_complete_at_root_l0_idx"
                )
            )
        except (TypeError, ValueError):
            evidence_root = cutoff_root + 1
        if evidence_root > cutoff_root:
            violations.append(
                {
                    "prediction_id": prediction_id,
                    "kind": "warning_evidence_root_after_cutoff",
                    "evidence_root": evidence_root,
                    "cutoff_root": cutoff_root,
                }
            )

        checks += 1
        as_of = dict(warning.get("as_of") or {})
        try:
            warning_cutoff_root = int(as_of.get("root_l0_idx"))
        except (TypeError, ValueError):
            warning_cutoff_root = -1
        if (
            as_of.get("verified") is not True
            or warning_cutoff_root != cutoff_root
            or str(as_of.get("snapshot_revision") or "")
            != str(event_bundle.get("snapshot_revision") or "")
        ):
            violations.append(
                {
                    "prediction_id": prediction_id,
                    "kind": "warning_as_of_contract_mismatch",
                    "warning_root": warning_cutoff_root,
                    "cutoff_root": cutoff_root,
                    "warning_snapshot_revision": as_of.get(
                        "snapshot_revision"
                    ),
                    "bundle_snapshot_revision": event_bundle.get(
                        "snapshot_revision"
                    ),
                    "verified": as_of.get("verified"),
                }
            )
    return checks, violations


def _compact_segment(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: row.get(key)
        for key in (
            "idx",
            "direction",
            "dir",
            "t1",
            "t2",
            "p1",
            "p2",
            "low",
            "high",
            "is_sure",
            "source_root_l0_segment_indices",
        )
    }


def _record_identity_values(record: Mapping[str, Any]) -> tuple[set[str], set[str]]:
    nested = dict(record.get("event") or {})
    signal = dict(record.get("signal") or {})
    event_ids = {
        str(value)
        for value in (
            record.get("event_id"),
            record.get("source_event_id"),
            nested.get("event_id"),
            signal.get("event_id"),
            signal.get("source_event_id"),
        )
        if str(value or "")
    }
    hypothesis_ids = {
        str(value)
        for value in (
            record.get("hypothesis_id"),
            nested.get("hypothesis_id"),
            signal.get("hypothesis_id"),
        )
        if str(value or "")
    }
    return event_ids, hypothesis_ids


def _review_opportunity_fields(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: record[key]
        for key in ("opportunity_id", "bsp_codes", "merged_bsp_code", "source_events", "second_third_merge")
        if record.get(key)
    }


def _review_disposition(
    record: Mapping[str, Any],
    *,
    disposition: str,
    causal_realtime: bool = False,
) -> dict[str, Any]:
    return {
        "online_disposition": disposition,
        "online_is_causal_realtime": bool(causal_realtime),
        # The acceptance artifact is never an execution interface, including
        # for a causally observed record.
        "online_is_actionable": False,
        "online_is_backfilled": bool(record.get("is_backfilled")),
        "online_first_seen_time": str(record.get("first_seen_time") or ""),
        "online_evidence_complete_time": str(
            record.get("evidence_complete_time") or ""
        ),
        "online_signal_time": str(
            record.get("signal_time") or record.get("ready_time") or ""
        ),
        "online_decision_cutoff_time": str(
            record.get("decision_cutoff_time") or ""
        ),
        **{f"online_{key}": value for key, value in _review_opportunity_fields(record).items()},
    }


def _index_review_dispositions(
    *,
    state: Mapping[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    by_event: dict[str, dict[str, Any]] = {}
    by_hypothesis: dict[str, dict[str, Any]] = {}

    def assign(record: Mapping[str, Any], disposition: dict[str, Any]) -> None:
        event_ids, hypothesis_ids = _record_identity_values(record)
        for event_id in event_ids:
            by_event[event_id] = disposition
        for hypothesis_id in hypothesis_ids:
            by_hypothesis[hypothesis_id] = disposition

    def bind(
        record: Mapping[str, Any],
        *,
        disposition: str,
        causal_realtime: bool = False,
    ) -> None:
        evidence = _review_disposition(
            record,
            disposition=disposition,
            causal_realtime=causal_realtime,
        )
        assign(record, evidence)
        for source in record.get("source_events") or []:
            if isinstance(source, Mapping):
                assign(source, {
                    **evidence,
                    "online_first_seen_time": str(source.get("first_seen_time") or evidence["online_first_seen_time"]),
                    "online_evidence_complete_time": str(source.get("confirmed_at") or evidence["online_evidence_complete_time"]),
                })

    for setup in state.get("open_setups") or []:
        if isinstance(setup, Mapping):
            bind(setup, disposition=str(setup.get("state") or "WATCH_ONLY"))
    for annotation in state.get("historical_annotations") or []:
        if isinstance(annotation, Mapping):
            bind(
                annotation,
                disposition=str(
                    annotation.get("state") or "BACKFILLED_HISTORICAL_ANCHOR"
                ),
            )
    realtime_records = list(state.get("outbox") or [])
    realtime_records.extend(state.get("current_signals") or [])
    if "current_signals" not in state:
        decision_signal = dict(
            dict(state.get("current_decision") or {}).get("signal") or {}
        )
        if decision_signal:
            realtime_records.append(decision_signal)
    for signal in realtime_records:
        if isinstance(signal, Mapping):
            bind(signal, disposition="EMITTED_REALTIME", causal_realtime=True)
    return by_event, by_hypothesis


def _annotate_review_event(
    event: Mapping[str, Any],
    *,
    by_event: Mapping[str, Mapping[str, Any]],
    by_hypothesis: Mapping[str, Mapping[str, Any]],
    default_disposition: str,
    default_observation_time: str = "",
) -> dict[str, Any]:
    annotated = dict(event)
    event_ids, hypothesis_ids = _record_identity_values(event)
    evidence = next(
        (dict(by_event[event_id]) for event_id in sorted(event_ids) if event_id in by_event),
        None,
    )
    if evidence is None:
        evidence = next(
            (
                dict(by_hypothesis[hypothesis_id])
                for hypothesis_id in sorted(hypothesis_ids)
                if hypothesis_id in by_hypothesis
            ),
            None,
        )
    annotated.update(
        evidence
        or _review_disposition(
            {
                "first_seen_time": default_observation_time,
                "decision_cutoff_time": default_observation_time,
                "is_backfilled": default_disposition
                in {
                    "FINAL_SNAPSHOT_ONLY",
                },
            },
            disposition=default_disposition,
        )
    )
    return annotated


def _is_default_visible_formal_event(event: Mapping[str, Any]) -> bool:
    if event.get("is_prospective") is True:
        return False
    if str(event.get("online_disposition") or "") == "EMITTED_REALTIME":
        return True
    return str(event.get("analysis_state") or event.get("state") or "") in {
        "NESTING_CONFIRMED",
        "TRIGGERED",
        "EMITTED",
    }


def _warning_review_records(
    lane_state: Mapping[str, Any] | None,
    *,
    display_suffix: str,
) -> list[dict[str, Any]]:
    normalized_state = dict(lane_state or {})
    transitions: dict[tuple[str, int], dict[str, Any]] = {}
    for raw_transition in normalized_state.get("journal") or []:
        if not isinstance(raw_transition, Mapping):
            continue
        prediction_id = str(raw_transition.get("prediction_id") or "")
        if prediction_id:
            transitions[
                (
                    prediction_id,
                    int(raw_transition.get("episode_seq") or 1),
                )
            ] = dict(raw_transition)
    open_predictions = {
        (
            str(row.get("prediction_id") or ""),
            int(row.get("episode_seq") or 1),
        ): dict(row)
        for row in (normalized_state.get("open_predictions") or [])
        if isinstance(row, Mapping) and str(row.get("prediction_id") or "")
    }
    records: list[dict[str, Any]] = []
    for raw_alert in normalized_state.get("alerts") or []:
        if not isinstance(raw_alert, Mapping):
            continue
        alert = dict(raw_alert)
        prediction_id = str(alert.get("prediction_id") or "")
        episode_seq = int(alert.get("episode_seq") or 1)
        episode_key = (prediction_id, episode_seq)
        transition = transitions.get(episode_key, {})
        prediction = open_predictions.get(episode_key, {})
        observation = dict(alert.get("observation") or {})
        state_name = str(
            transition.get("to_state")
            or prediction.get("state")
            or "PREDICTION_VISIBLE"
        )
        records.append(
            {
                **observation,
                "alert_id": str(
                    alert.get("alert_id")
                    or f"{prediction_id}:episode:{episode_seq}"
                ),
                "prediction_id": prediction_id,
                "episode_seq": episode_seq,
                "prediction_revision": str(
                    alert.get("prediction_revision")
                    or observation.get("prediction_revision")
                    or ""
                ),
                "display_code": str(
                    alert.get("display_code")
                    or observation.get("display_code")
                    or (
                        f"{alert.get('bsp_code')}{display_suffix}"
                        if alert.get("bsp_code")
                        else display_suffix
                    )
                ),
                "bsp_code": str(
                    alert.get("bsp_code")
                    or observation.get("bsp_code")
                    or ""
                ),
                "side": str(
                    alert.get("side") or observation.get("side") or ""
                ),
                "event_time": str(
                    alert.get("event_time")
                    or observation.get("event_time")
                    or ""
                ),
                "event_price": (
                    alert.get("event_price")
                    if alert.get("event_price") is not None
                    else observation.get("event_price")
                ),
                "marker_root_l0_idx": (
                    alert.get("marker_root_l0_idx")
                    if alert.get("marker_root_l0_idx") is not None
                    else observation.get("marker_root_l0_idx")
                ),
                "prediction_state": state_name,
                "first_seen_time": str(alert.get("first_seen_time") or ""),
                "warning_time": str(alert.get("warning_time") or ""),
                "decision_cutoff_time": str(
                    alert.get("decision_cutoff_time") or ""
                ),
                "revoked_at": (
                    str(transition.get("decision_cutoff_time") or "")
                    if state_name
                    in {"PREDICTION_REVOKED", "PREDICTION_EXPIRED"}
                    else ""
                ),
                "revocation_reason": (
                    str(transition.get("reason") or "")
                    if state_name
                    in {"PREDICTION_REVOKED", "PREDICTION_EXPIRED"}
                    else ""
                ),
                "formal_bsp": False,
                "local_audit_only": True,
                "execution_allowed": False,
            }
        )
    return records


def build_review_snapshot(
    *,
    clock: Mapping[str, Any],
    official: Mapping[str, Any],
    bsp: Mapping[str, Any],
    state: Mapping[str, Any],
    macd_early_warning_state: Mapping[str, Any] | None = None,
    macd_prewatch_state: Mapping[str, Any] | None = None,
    max_l0_segments: int = 500,
) -> dict[str, Any]:
    levels = dict(official.get("levels") or {})
    l0 = list(dict(levels.get("L0") or {}).get("segments") or [])
    visible_l0 = l0[-max(1, int(max_l0_segments)) :]
    visible_roots = {
        int(root)
        for row in visible_l0
        if isinstance(row, Mapping)
        for root in (row.get("source_root_l0_segment_indices") or [])
    }
    l1 = [
        row
        for row in (dict(levels.get("L1") or {}).get("segments") or [])
        if isinstance(row, Mapping)
        and visible_roots.intersection(
            int(root) for root in (row.get("source_root_l0_segment_indices") or [])
        )
    ]
    centers = official.get("centers_by_level") or {}
    l1_centers = (
        dict(centers.get("L1") or {}).get("centers") or []
        if isinstance(centers, Mapping) and isinstance(centers.get("L1"), Mapping)
        else centers.get("L1") or []
        if isinstance(centers, Mapping)
        else []
    )
    by_event, by_hypothesis = _index_review_dispositions(state=state)
    observation_time = str(clock.get("as_of_bar_close_time") or "")
    opportunity_updates = [
        row for row in (bsp.get("opportunity_evidence_updates") or [])
        if isinstance(row, Mapping) and str(row.get("event_id") or "") in by_event
    ]
    formal_events = [
        _annotate_review_event(
            row,
            by_event=by_event,
            by_hypothesis=by_hypothesis,
            default_disposition="FINAL_SNAPSHOT_ONLY",
            default_observation_time=observation_time,
        )
        for row in [*list(bsp.get("events") or []), *opportunity_updates]
        if isinstance(row, Mapping)
    ]
    formal_candidates = [
        *[row for row in formal_events if not _is_default_visible_formal_event(row)],
        *[
            _annotate_review_event(
                row,
                by_event=by_event,
                by_hypothesis=by_hypothesis,
                default_disposition=str(row.get("analysis_state") or "WATCH_ONLY"),
                default_observation_time=observation_time,
            )
            for row in (bsp.get("prospective_tail_setups") or [])
            if isinstance(row, Mapping)
        ],
    ]
    warning_state = dict(macd_early_warning_state or {})
    warning_transitions: dict[tuple[str, int], dict[str, Any]] = {}
    for raw_transition in warning_state.get("journal") or []:
        if not isinstance(raw_transition, Mapping):
            continue
        prediction_id = str(raw_transition.get("prediction_id") or "")
        if prediction_id:
            warning_transitions[
                (
                    prediction_id,
                    int(raw_transition.get("episode_seq") or 1),
                )
            ] = dict(raw_transition)
    open_predictions = {
        (
            str(row.get("prediction_id") or ""),
            int(row.get("episode_seq") or 1),
        ): dict(row)
        for row in (warning_state.get("open_predictions") or [])
        if isinstance(row, Mapping) and str(row.get("prediction_id") or "")
    }
    visible_warning_records: list[dict[str, Any]] = []
    for raw_alert in warning_state.get("alerts") or []:
        if not isinstance(raw_alert, Mapping):
            continue
        alert = dict(raw_alert)
        prediction_id = str(alert.get("prediction_id") or "")
        episode_seq = int(alert.get("episode_seq") or 1)
        episode_key = (prediction_id, episode_seq)
        transition = warning_transitions.get(episode_key, {})
        prediction = open_predictions.get(episode_key, {})
        observation = dict(alert.get("observation") or {})
        state_name = str(
            transition.get("to_state")
            or prediction.get("state")
            or "PREDICTION_VISIBLE"
        )
        visible_warning_records.append(
            {
                **observation,
                "alert_id": str(
                    alert.get("alert_id")
                    or f"{prediction_id}:episode:{episode_seq}"
                ),
                "prediction_id": prediction_id,
                "episode_seq": episode_seq,
                "prediction_revision": str(
                    alert.get("prediction_revision")
                    or observation.get("prediction_revision")
                    or ""
                ),
                "display_code": str(
                    alert.get("display_code")
                    or observation.get("display_code")
                    or (
                        f"{alert.get('bsp_code')}?"
                        if alert.get("bsp_code")
                        else "?"
                    )
                ),
                "bsp_code": str(
                    alert.get("bsp_code")
                    or observation.get("bsp_code")
                    or ""
                ),
                "side": str(
                    alert.get("side") or observation.get("side") or ""
                ),
                "event_time": str(
                    alert.get("event_time")
                    or observation.get("event_time")
                    or ""
                ),
                "event_price": (
                    alert.get("event_price")
                    if alert.get("event_price") is not None
                    else observation.get("event_price")
                ),
                "marker_root_l0_idx": (
                    alert.get("marker_root_l0_idx")
                    if alert.get("marker_root_l0_idx") is not None
                    else observation.get("marker_root_l0_idx")
                ),
                "prediction_state": state_name,
                "first_seen_time": str(alert.get("first_seen_time") or ""),
                "warning_time": str(alert.get("warning_time") or ""),
                "decision_cutoff_time": str(
                    alert.get("decision_cutoff_time") or ""
                ),
                "revoked_at": (
                    str(transition.get("decision_cutoff_time") or "")
                    if state_name
                    in {"PREDICTION_REVOKED", "PREDICTION_EXPIRED"}
                    else ""
                ),
                "revocation_reason": (
                    str(transition.get("reason") or "")
                    if state_name
                    in {"PREDICTION_REVOKED", "PREDICTION_EXPIRED"}
                    else ""
                ),
                "formal_bsp": False,
                "local_audit_only": True,
                "execution_allowed": False,
            }
        )
    visible_prewatch_records = _warning_review_records(
        macd_prewatch_state,
        display_suffix="~",
    )
    return {
        "schema_version": "chan_bsp_prefix_review_snapshot_v1",
        "clock": dict(clock),
        "l0_segments": [
            _compact_segment(row) for row in visible_l0 if isinstance(row, Mapping)
        ],
        "l1_segments": [_compact_segment(row) for row in l1],
        "l1_centers": [dict(row) for row in l1_centers if isinstance(row, Mapping)],
        "events": [
            row for row in formal_events if _is_default_visible_formal_event(row)
        ],
        "formal_candidate_events": formal_candidates,
        "macd_early_warnings": visible_warning_records,
        "macd_prewatch_warnings": visible_prewatch_records,
        "open_setups": [
            dict(row)
            for row in (state.get("open_setups") or [])
            if isinstance(row, Mapping)
        ],
        "current_decision": dict(state.get("current_decision") or {}),
        "current_signals": list(state.get("current_signals") or []),
        "opportunity_evidence_updates": opportunity_updates,
        "market_structure_snapshot": dict(
            state.get("market_structure_snapshot") or {}
        ),
    }


def retain_terminal_review_snapshot(
    snapshots: Sequence[Mapping[str, Any]],
    terminal_snapshot: Mapping[str, Any],
    *,
    max_snapshots: int = 50,
) -> list[dict[str, Any]]:
    """Keep the real last-prefix geometry even when event captures hit the cap.

    Event-driven captures are useful for timing review, but the user also needs
    the final latest-L0 window.  The terminal snapshot therefore owns the last
    slot.  The function returns copies and does not mutate the caller's list.
    """

    limit = max(1, int(max_snapshots))
    retained = [dict(row) for row in snapshots]
    terminal = dict(terminal_snapshot)
    terminal_clock = dict(terminal.get("clock") or {})
    terminal_identity = (
        str(terminal_clock.get("as_of_bar_close_time") or ""),
        int(terminal_clock.get("generation_seq") or 0),
    )
    if retained:
        last_clock = dict(retained[-1].get("clock") or {})
        last_identity = (
            str(last_clock.get("as_of_bar_close_time") or ""),
            int(last_clock.get("generation_seq") or 0),
        )
        if last_identity == terminal_identity:
            retained[-1] = terminal
            return retained[:limit]
    if len(retained) >= limit:
        return [*retained[: limit - 1], terminal]
    retained.append(terminal)
    return retained


def retain_priority_review_snapshot(
    snapshots: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    *,
    max_snapshots: int = 49,
) -> list[dict[str, Any]]:
    """Reserve causal chart capacity for warning lifecycle snapshots.

    Ordinary formal/WATCH captures stop at the event cap.  A warning snapshot
    may evict the oldest non-warning capture, but never another warning while a
    non-warning capture remains.  The separate terminal-retention step owns the
    final (50th by default) chart slot.
    """

    limit = max(1, int(max_snapshots))
    retained = [dict(row) for row in snapshots]
    incoming = dict(candidate)
    if len(retained) < limit:
        retained.append(incoming)
        return retained
    if not incoming.get("macd_early_warnings"):
        return retained[:limit]
    victim = next(
        (
            index
            for index, row in enumerate(retained)
            if not row.get("macd_early_warnings")
        ),
        0,
    )
    retained.pop(victim)
    retained.append(incoming)
    return retained[-limit:]


def _parse_market_time(value: str) -> datetime | None:
    text = str(value or "").strip().replace("T", " ").replace("Z", "").replace(".", "-")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def select_replay_cutoff_rows(
    closed_rows: Sequence[Mapping[str, Any]],
    *,
    end_time: str = "",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Select an inclusive historical cutoff from already-proven closed rows.

    The caller must first run :func:`select_proven_closed_rows` against the
    complete frozen source.  This helper only shortens that proven prefix; it
    never manufactures closure from wall-clock time.
    """
    normalized = [dict(row) for row in closed_rows if isinstance(row, Mapping)]
    if not normalized:
        raise ValueError("closed replay input is empty")
    requested_text = str(end_time or "").strip()
    if not requested_text:
        selected_text = str(
            normalized[-1].get("time")
            or normalized[-1].get("datetime")
            or normalized[-1].get("timestamp")
            or ""
        )
        return normalized, {
            "requested_end_time": "",
            "selected_end_time": selected_text,
            "selected_closed_row_count": len(normalized),
            "historical_cutoff_applied": False,
        }
    requested = _parse_market_time(requested_text)
    if requested is None:
        raise ValueError(f"invalid replay end-time: {requested_text}")
    selected = []
    for row in normalized:
        row_text = str(
            row.get("time") or row.get("datetime") or row.get("timestamp") or ""
        )
        parsed = _parse_market_time(row_text)
        if parsed is None:
            raise ValueError(f"invalid market timestamp in closed rows: {row_text}")
        if parsed <= requested:
            selected.append(row)
    if not selected:
        raise ValueError("replay end-time precedes every proven closed source row")
    selected_text = str(
        selected[-1].get("time")
        or selected[-1].get("datetime")
        or selected[-1].get("timestamp")
        or ""
    )
    return selected, {
        "requested_end_time": requested_text,
        "selected_end_time": selected_text,
        "selected_closed_row_count": len(selected),
        "historical_cutoff_applied": len(selected) != len(normalized),
    }


def audit_online_state_causality(
    state: Mapping[str, Any],
    *,
    as_of_bar_close_time: str,
) -> tuple[int, list[dict[str, Any]]]:
    """Check emitted online signals against the current decision clock."""
    checks = 0
    violations: list[dict[str, Any]] = []
    cutoff = _parse_market_time(as_of_bar_close_time)
    for signal in state.get("outbox") or []:
        if not isinstance(signal, Mapping):
            continue
        checks += 2
        signal_time = _parse_market_time(str(signal.get("signal_time") or ""))
        decision_time = _parse_market_time(str(signal.get("decision_cutoff_time") or ""))
        if signal.get("is_backfilled") is True:
            violations.append(
                {
                    "signal_id": signal.get("signal_id"),
                    "kind": "backfilled_signal_emitted",
                }
            )
        if (
            signal_time is None
            or decision_time is None
            or cutoff is None
            or signal_time != decision_time
            or signal_time > cutoff
        ):
            violations.append(
                {
                    "signal_id": signal.get("signal_id"),
                    "kind": "signal_clock_mismatch",
                    "signal_time": signal.get("signal_time"),
                    "decision_cutoff_time": signal.get("decision_cutoff_time"),
                    "current_cutoff": as_of_bar_close_time,
                }
            )
    raw_market_snapshot = state.get("market_structure_snapshot")
    if isinstance(raw_market_snapshot, Mapping) and raw_market_snapshot:
        market_snapshot = dict(raw_market_snapshot)
        market_as_of = dict(market_snapshot.get("as_of") or {})
        market_decision = dict(market_snapshot.get("decision") or {})
        checks += 2
        if (
            str(market_as_of.get("bar_close_time") or "")
            != str(as_of_bar_close_time)
        ):
            violations.append(
                {
                    "kind": "market_snapshot_clock_mismatch",
                    "snapshot_cutoff": market_as_of.get(
                        "bar_close_time"
                    ),
                    "current_cutoff": as_of_bar_close_time,
                }
            )
        if (
            market_decision.get("entry_authorized") is not False
            or market_decision.get("ea_export_allowed") is not False
        ):
            violations.append(
                {
                    "kind": (
                        "market_snapshot_execution_isolation_violation"
                    ),
                }
            )
    return checks, violations


def audit_macd_early_warning_state_causality(
    state: Mapping[str, Any],
    *,
    as_of_bar_close_time: str,
) -> tuple[int, list[dict[str, Any]]]:
    """Fail closed when the advisory lane crosses time/root or isolation bounds."""

    checks = 2
    violations: list[dict[str, Any]] = []
    cutoff = _parse_market_time(as_of_bar_close_time)
    for forbidden_key in ("outbox", "realtime_first_class_anchor_ledger"):
        if forbidden_key in state:
            violations.append(
                {
                    "kind": "macd_warning_formal_state_leak",
                    "field": forbidden_key,
                }
            )

    for raw_alert in state.get("alerts") or []:
        if not isinstance(raw_alert, Mapping):
            continue
        alert = dict(raw_alert)
        observation = dict(alert.get("observation") or {})
        evidence = dict(observation.get("evidence") or {})
        prediction_id = str(alert.get("prediction_id") or "")
        checks += 6
        warning_time = _parse_market_time(str(alert.get("warning_time") or ""))
        decision_time = _parse_market_time(
            str(alert.get("decision_cutoff_time") or "")
        )
        event_time = _parse_market_time(str(alert.get("event_time") or ""))
        latest_histogram_time = _parse_market_time(
            str(evidence.get("latest_histogram_time") or "")
        )
        if (
            cutoff is None
            or warning_time is None
            or decision_time is None
            or warning_time != decision_time
            or warning_time > cutoff
        ):
            violations.append(
                {
                    "prediction_id": prediction_id,
                    "kind": "macd_warning_clock_mismatch",
                    "warning_time": alert.get("warning_time"),
                    "decision_cutoff_time": alert.get(
                        "decision_cutoff_time"
                    ),
                    "current_cutoff": as_of_bar_close_time,
                }
            )
        if event_time is None or warning_time is None or event_time > warning_time:
            violations.append(
                {
                    "prediction_id": prediction_id,
                    "kind": "macd_warning_event_time_after_warning",
                    "event_time": alert.get("event_time"),
                    "warning_time": alert.get("warning_time"),
                }
            )
        if (
            latest_histogram_time is None
            or warning_time is None
            or latest_histogram_time > warning_time
        ):
            violations.append(
                {
                    "prediction_id": prediction_id,
                    "kind": "macd_warning_histogram_time_after_warning",
                    "latest_histogram_time": evidence.get(
                        "latest_histogram_time"
                    ),
                    "warning_time": alert.get("warning_time"),
                }
            )
        if (
            alert.get("is_backfilled") is True
            or alert.get("local_audit_only") is not True
            or alert.get("execution_allowed") is not False
        ):
            violations.append(
                {
                    "prediction_id": prediction_id,
                    "kind": "macd_warning_alert_isolation_violation",
                }
            )
        if (
            observation.get("formal_bsp") is not False
            or observation.get("can_enter_formal_state_machine") is not False
            or observation.get(
                "can_seed_realtime_first_class_anchor_ledger"
            )
            is not False
            or str(dict(observation.get("trigger") or {}).get("status") or "")
            != "BLOCKED"
            or str(dict(observation.get("delivery") or {}).get("status") or "")
            != "BLOCKED"
            or str(
                dict(observation.get("execution_authorization") or {}).get(
                    "status"
                )
                or ""
            )
            != "BLOCKED"
            or dict(observation.get("execution_authorization") or {}).get(
                "ea_export_allowed"
            )
            is not False
        ):
            violations.append(
                {
                    "prediction_id": prediction_id,
                    "kind": "macd_warning_observation_isolation_violation",
                }
            )
        as_of = dict(observation.get("as_of") or {})
        try:
            as_of_root = int(as_of.get("root_l0_idx"))
            marker_root = int(alert.get("marker_root_l0_idx"))
            evidence_root = int(
                evidence.get("evidence_complete_at_root_l0_idx")
            )
        except (TypeError, ValueError):
            violations.append(
                {
                    "prediction_id": prediction_id,
                    "kind": "macd_warning_root_binding_missing",
                }
            )
        else:
            if (
                as_of.get("verified") is not True
                or marker_root > as_of_root
                or evidence_root > as_of_root
            ):
                violations.append(
                    {
                        "prediction_id": prediction_id,
                        "kind": "macd_warning_root_after_cutoff",
                        "marker_root": marker_root,
                        "evidence_root": evidence_root,
                        "as_of_root": as_of_root,
                    }
                )

    for raw_transition in state.get("journal") or []:
        if not isinstance(raw_transition, Mapping):
            continue
        checks += 1
        transition_time = _parse_market_time(
            str(raw_transition.get("decision_cutoff_time") or "")
        )
        if (
            transition_time is None
            or cutoff is None
            or transition_time > cutoff
        ):
            violations.append(
                {
                    "prediction_id": raw_transition.get("prediction_id"),
                    "kind": "macd_warning_transition_after_cutoff",
                    "decision_cutoff_time": raw_transition.get(
                        "decision_cutoff_time"
                    ),
                    "current_cutoff": as_of_bar_close_time,
                }
            )
    return checks, violations


_MOVEMENT_PROXY_REASON_LABELS = {
    "confirmed_child_center_missing": "缺少已确认子级中枢",
    "parent_direction_or_endpoint_extreme_mismatch": "父腿方向或端点极值不闭合",
    "boundary_pending_is_not_complete": "活动尾部尚未完成",
    "target_leg_unconfirmed": "目标腿尚未确认",
    "single_segment_turn_engineering_exception": "单段转折工程例外",
    "direct_child_roots_do_not_exactly_cover_parent": "子级provenance未完整覆盖父腿",
    "direct_child_unconfirmed_or_pending": "子级腿未全部确认",
    "root_after_decision_cutoff": "证据超过决策截止",
}


def _movement_proxy_summary(row: Mapping[str, Any]) -> str:
    event = row.get("event") if isinstance(row.get("event"), Mapping) else row
    semantic = (
        event.get("semantic_mapping")
        if isinstance(event, Mapping)
        and isinstance(event.get("semantic_mapping"), Mapping)
        else {}
    )
    legs = [
        dict(leg)
        for leg in (semantic.get("legs") or [])
        if isinstance(leg, Mapping)
        and isinstance(leg.get("movement_proxy_qualification"), Mapping)
    ]
    if not legs:
        return "未评估"
    role_labels = {
        "comparison_leg": "比较腿",
        "terminal_leg": "末端腿",
        "departure_leg": "离开腿",
        "first_return_leg": "首次回试",
        "surrogate_anchor": "替代锚腿",
        "return_leg": "回试腿",
    }
    details: list[str] = []
    all_qualified = True
    for leg in legs:
        role = role_labels.get(str(leg.get("role") or ""), str(leg.get("role") or "腿"))
        qualification = dict(leg["movement_proxy_qualification"])
        if qualification.get("status") == "QUALIFIED_PROXY":
            proxy = (
                "趋势代理"
                if qualification.get("proxy_type") == "trend"
                else "盘整代理"
            )
            details.append(f"{role}={proxy}")
            continue
        all_qualified = False
        reasons = [
            _MOVEMENT_PROXY_REASON_LABELS.get(str(reason), str(reason))
            for reason in (qualification.get("reasons") or [])
        ]
        details.append(f"{role}=不合格[{','.join(reasons[:2]) or '证据不足'}]")
    return f"{'全腿通过' if all_qualified else '未全通过'}；" + "；".join(details)


def _discovery_delay_label(row: Mapping[str, Any]) -> str:
    if row.get("is_backfilled") is not True:
        return "实时观察"
    try:
        generation = int(row.get("first_seen_generation") or 0)
    except (TypeError, ValueError):
        generation = 0
    if generation <= 1:
        return "观察起点截断"
    delay = _latency_minutes(
        str(row.get("anchor_time") or ""),
        str(row.get("first_seen_time") or ""),
    )
    if delay is None or delay < 0:
        return "不可计算"
    whole_minutes = int(round(delay))
    hours, minutes = divmod(whole_minutes, 60)
    if hours:
        return f"{hours}小时{minutes}分钟"
    return f"{whole_minutes}分钟"


def _review_event_label(event: Mapping[str, Any]) -> str:
    code = str(event.get("online_merged_bsp_code") or event.get("bsp_code") or "WATCH")
    disposition = str(event.get("online_disposition") or "")
    disposition_labels = {
        "EMITTED_REALTIME": "当时实时记录",
        "BACKFILLED_HISTORICAL_ANCHOR": "历史回填",
        "FINAL_SNAPSHOT_ONLY": "最终快照",
    }
    if disposition in disposition_labels:
        return f"{code}({disposition_labels[disposition]})"
    if event.get("is_prospective"):
        state = str(disposition or event.get("analysis_state") or "WATCH")
        if state == "STRUCTURAL_CANDIDATE":
            state = "WATCH"
        return f"{code}({state})"
    return code


def _plotted_snapshot_events(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in (snapshot.get("events") or [])
        if isinstance(row, Mapping)
        and row.get("is_prospective") is not True
        and _is_default_visible_formal_event(row)
    ]


def _snapshot_event_review_row(
    event: Mapping[str, Any],
    *,
    snapshot_clock: Mapping[str, Any],
) -> dict[str, Any]:
    nested = dict(event)
    disposition = str(
        nested.get("online_disposition")
        or nested.get("analysis_state")
        or "SNAPSHOT_REVIEW_ONLY"
    )
    return {
        "schema_version": "chan_bsp_snapshot_manual_review_row_v1",
        "event_id": str(nested.get("event_id") or ""),
        "hypothesis_id": str(nested.get("hypothesis_id") or ""),
        "bsp_code": str(nested.get("bsp_code") or ""),
        **_review_opportunity_fields({
            key.removeprefix("online_"): value for key, value in nested.items()
            if key.startswith("online_")
        }),
        "display_code": str(nested.get("display_code") or ""),
        "state": disposition,
        "current_structure_state": str(
            nested.get("analysis_state") or disposition
        ),
        "readiness_basis": str(nested.get("readiness_basis") or ""),
        "anchor_time": str(
            nested.get("event_time")
            or nested.get("structure_terminal_time")
            or ""
        ),
        "first_seen_time": str(
            nested.get("online_first_seen_time")
            or snapshot_clock.get("as_of_bar_close_time")
            or ""
        ),
        "evidence_complete_time": str(
            nested.get("online_evidence_complete_time") or ""
        ),
        "signal_time": str(nested.get("online_signal_time") or ""),
        "decision_cutoff_time": str(
            nested.get("online_decision_cutoff_time")
            or snapshot_clock.get("as_of_bar_close_time")
            or ""
        ),
        "is_backfilled": bool(nested.get("online_is_backfilled")),
        "event": nested,
    }


def _review_row_identity(row: Mapping[str, Any]) -> tuple[str, str]:
    nested = dict(row.get("event") or {})
    event_id = str(
        row.get("event_id")
        or row.get("source_event_id")
        or nested.get("event_id")
        or ""
    )
    if event_id:
        return ("formal", event_id)
    roots = (
        dict(nested.get("critical_leg") or {}).get("root_l0_segment_indices")
        or dict(nested.get("return_leg") or {}).get("root_l0_segment_indices")
        or []
    )
    fallback = json.dumps(
        {
            "code": row.get("bsp_code")
            or row.get("display_code")
            or nested.get("bsp_code")
            or nested.get("display_code"),
            "event_time": nested.get("event_time") or row.get("anchor_time"),
            "roots": roots,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return ("fallback", hashlib.sha256(fallback.encode("utf-8")).hexdigest())


def collect_snapshot_review_rows(
    review_snapshots: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for snapshot in review_snapshots:
        if not isinstance(snapshot, Mapping):
            continue
        clock = dict(snapshot.get("clock") or {})
        for event in _plotted_snapshot_events(snapshot):
            row = _snapshot_event_review_row(event, snapshot_clock=clock)
            identity = _review_row_identity(row)
            if identity in seen:
                continue
            seen.add(identity)
            rows.append(row)
    return rows


def render_online_review_html(
    state: Mapping[str, Any],
    report: Mapping[str, Any],
    *,
    title: str,
    review_snapshots: Sequence[Mapping[str, Any]] = (),
    macd_early_warning_state: Mapping[str, Any] | None = None,
    macd_prewatch_state: Mapping[str, Any] | None = None,
) -> str:
    warning_state = dict(macd_early_warning_state or {})
    warning_terminal_by_episode = {
        (
            str(row.get("prediction_id") or ""),
            int(row.get("episode_seq") or 1),
        ): dict(row)
        for row in (warning_state.get("journal") or [])
        if isinstance(row, Mapping)
    }
    warning_rows: list[dict[str, Any]] = []
    for raw_alert in warning_state.get("alerts") or []:
        if not isinstance(raw_alert, Mapping):
            continue
        alert = dict(raw_alert)
        observation = dict(alert.get("observation") or {})
        evidence = dict(observation.get("evidence") or {})
        prediction_id = str(alert.get("prediction_id") or "")
        episode_seq = int(alert.get("episode_seq") or 1)
        terminal = warning_terminal_by_episode.get(
            (prediction_id, episode_seq)
        )
        ratio = evidence.get("estimated_area_ratio")
        basis = (
            "MACD面积×2估算"
            + (
                f"；估算面积/A={float(ratio):.3f}"
                if ratio not in (None, "")
                else ""
            )
            + (
                "；柱峰已回落"
                if evidence.get("histogram_peak_rolled_over") is True
                else ""
            )
        )
        warning_rows.append(
            {
                "event_id": str(
                    alert.get("alert_id")
                    or f"{prediction_id}:episode:{episode_seq}"
                ),
                "prediction_id": prediction_id,
                "episode_seq": episode_seq,
                "bsp_code": str(
                    alert.get("display_code")
                    or observation.get("display_code")
                    or f"{alert.get('bsp_code') or ''}?"
                ),
                "state": (
                    str(terminal.get("to_state") or "")
                    if terminal
                    else "PREDICTION_VISIBLE"
                ),
                "current_structure_state": "实时预判（非正式点）",
                "readiness_basis": basis,
                "anchor_time": str(alert.get("event_time") or ""),
                "first_seen_time": str(alert.get("first_seen_time") or ""),
                "evidence_complete_time": str(
                    alert.get("warning_time") or ""
                ),
                "signal_time": "",
                "decision_cutoff_time": str(
                    alert.get("decision_cutoff_time") or ""
                ),
                "is_backfilled": bool(alert.get("is_backfilled")),
                "reason": (
                    str(terminal.get("reason") or "")
                    if terminal
                    else "revocable_macd_area_estimate"
                ),
                "event": observation,
            }
        )
    prewatch_rows: list[dict[str, Any]] = []
    for warning in _warning_review_records(
        macd_prewatch_state,
        display_suffix="~",
    ):
        evidence = dict(warning.get("evidence") or {})
        ratio = evidence.get("estimated_area_ratio")
        prewatch_rows.append(
            {
                "event_id": str(
                    warning.get("alert_id")
                    or warning.get("prediction_id")
                    or ""
                ),
                "prediction_id": str(
                    warning.get("prediction_id") or ""
                ),
                "episode_seq": int(warning.get("episode_seq") or 1),
                "bsp_code": str(warning.get("display_code") or "~"),
                "state": str(
                    warning.get("prediction_state")
                    or "PREDICTION_VISIBLE"
                ),
                "current_structure_state": (
                    "PREWATCH弱预判（尚缺正式L0走势）"
                ),
                "readiness_basis": (
                    "MACD面积×2估算"
                    + (
                        f"；估算面积比A={float(ratio):.3f}"
                        if ratio not in (None, "")
                        else ""
                    )
                    + (
                        "；柱峰已回落"
                        if evidence.get("histogram_peak_rolled_over") is True
                        else ""
                    )
                ),
                "anchor_time": str(warning.get("event_time") or ""),
                "first_seen_time": str(
                    warning.get("first_seen_time") or ""
                ),
                "evidence_complete_time": str(
                    warning.get("warning_time") or ""
                ),
                "signal_time": "",
                "decision_cutoff_time": str(
                    warning.get("decision_cutoff_time") or ""
                ),
                "is_backfilled": False,
                "reason": str(
                    warning.get("revocation_reason")
                    or "revocable_macd_prewatch_estimate"
                ),
                "event": dict(warning),
            }
        )
    raw_rows = [
        *warning_rows,
        *prewatch_rows,
        *list(state.get("outbox") or []),
        *list(state.get("historical_annotations") or []),
        *collect_snapshot_review_rows(review_snapshots),
    ]
    rows: list[dict[str, Any]] = []
    seen_review_rows: set[tuple[str, str]] = set()
    for raw_row in raw_rows:
        if not isinstance(raw_row, Mapping):
            continue
        row = dict(raw_row)
        identity = _review_row_identity(row)
        if identity in seen_review_rows:
            continue
        seen_review_rows.add(identity)
        rows.append(row)
    table_rows = []
    for index, row in enumerate(rows):
        movement_proxy_summary = _movement_proxy_summary(row)
        discovery_delay = _discovery_delay_label(row)
        bsp_code = str(row.get("bsp_code") or "")
        merged_code = row.get("merged_bsp_code")
        if merged_code:
            bsp_code = f"{merged_code}（结构 {bsp_code}）"
        table_rows.append(
            "<tr>"
            f"<td>{index + 1}</td>"
            f"<td>{html.escape(bsp_code)}</td>"
            f"<td>{html.escape(str(row.get('state') or ('EMITTED' if row.get('signal_id') else '')))}</td>"
            f"<td>{html.escape(str(row.get('current_structure_state') or ''))}</td>"
            f"<td>{html.escape(str(row.get('readiness_basis') or row.get('reason') or ''))}</td>"
            f"<td class='proxy-evidence'>{html.escape(movement_proxy_summary)}</td>"
            f"<td>{html.escape(discovery_delay)}</td>"
            f"<td>{html.escape(str(row.get('anchor_time') or ''))}</td>"
            f"<td>{html.escape(str(row.get('first_seen_time') or ''))}</td>"
            f"<td>{html.escape(str(row.get('evidence_complete_time') or ''))}</td>"
            f"<td>{html.escape(str(row.get('signal_time') or row.get('ready_time') or ''))}</td>"
            f"<td>{html.escape(str(row.get('decision_cutoff_time') or ''))}</td>"
            f"<td>{'是' if row.get('is_backfilled') else '否'}</td>"
            f"<td><select data-verdict='{index}'><option value=''>未审核</option>"
            "<option value='match'>符合</option><option value='false_positive'>误报</option>"
            "<option value='future_function'>未来函数</option><option value='wrong_time'>时点错误</option>"
            "</select></td>"
            f"<td><input data-note='{index}' placeholder='人工说明'></td>"
            "</tr>"
        )
    embedded = json.dumps(rows, ensure_ascii=False).replace("</", "<\\/")
    snapshot_cards: list[str] = []
    for snapshot_index, snapshot in enumerate(review_snapshots):
        l0 = [
            dict(row)
            for row in (snapshot.get("l0_segments") or [])
            if isinstance(row, Mapping)
        ]
        l1 = [
            dict(row)
            for row in (snapshot.get("l1_segments") or [])
            if isinstance(row, Mapping)
        ]
        events = _plotted_snapshot_events(snapshot)
        macd_warnings = [
            dict(row)
            for row in (snapshot.get("macd_early_warnings") or [])
            if isinstance(row, Mapping)
        ]
        macd_prewatch_warnings = [
            dict(row)
            for row in (snapshot.get("macd_prewatch_warnings") or [])
            if isinstance(row, Mapping)
        ]
        plotted_macd_warnings = [
            *((row, "watch") for row in macd_warnings),
            *((row, "prewatch") for row in macd_prewatch_warnings),
        ]
        centers = [
            dict(row)
            for row in (snapshot.get("l1_centers") or [])
            if isinstance(row, Mapping)
        ]
        if not l0:
            continue
        roots = [
            int(root)
            for row in l0
            for root in (row.get("source_root_l0_segment_indices") or [])
        ]
        root_min, root_max = min(roots), max(roots)
        x_min = root_min - 1
        prices = [
            float(value)
            for row in [*l0, *l1]
            for value in (row.get("p1"), row.get("p2"), row.get("low"), row.get("high"))
            if value is not None
        ]
        for event in events:
            if event.get("event_price") is not None:
                prices.append(float(event["event_price"]))
        for warning, _lane in plotted_macd_warnings:
            if warning.get("event_price") is not None:
                prices.append(float(warning["event_price"]))
        price_min, price_max = min(prices), max(prices)
        if price_max <= price_min:
            price_max = price_min + 1.0
        width, height = 1600, 620
        ml, mr, mt, mb = 58, 24, 28, 42

        def sx(root: float) -> float:
            return ml + (root - x_min) / max(1, root_max - x_min) * (width - ml - mr)

        def sy(price: float) -> float:
            return mt + (price_max - price) / (price_max - price_min) * (height - mt - mb)

        svg: list[str] = [
            f"<svg viewBox='0 0 {width} {height}' width='{width}' height='{height}' "
            "xmlns='http://www.w3.org/2000/svg'>",
            f"<rect width='{width}' height='{height}' fill='#08111f'/>",
        ]
        for grid in range(6):
            price = price_min + (price_max - price_min) * grid / 5
            y = sy(price)
            svg.append(
                f"<line x1='{ml}' y1='{y:.2f}' x2='{width-mr}' y2='{y:.2f}' "
                "stroke='#1e293b' stroke-width='1'/>"
                f"<text x='4' y='{y+4:.2f}' fill='#94a3b8' font-size='11'>{price:.2f}</text>"
            )
        for row in l0:
            row_roots = [int(value) for value in (row.get("source_root_l0_segment_indices") or [])]
            if not row_roots:
                continue
            direction = str(row.get("direction") or row.get("dir") or "").lower()
            color = "#64748b" if direction not in {"up", "down"} else "#34d399" if direction == "up" else "#fb7185"
            svg.append(
                f"<line x1='{sx(min(row_roots)-1):.2f}' y1='{sy(float(row.get('p1') or 0)):.2f}' "
                f"x2='{sx(max(row_roots)):.2f}' y2='{sy(float(row.get('p2') or 0)):.2f}' "
                f"stroke='{color}' stroke-width='1.2' opacity='.72'/>"
            )
        l1_by_idx = {
            int(row.get("idx")): row
            for row in l1
            if row.get("idx") is not None
        }
        for center in centers:
            try:
                start = l1_by_idx[int(center.get("start_seg_idx"))]
                end = l1_by_idx[int(center.get("end_seg_idx"))]
                center_roots = [
                    int(value)
                    for row in (start, end)
                    for value in (row.get("source_root_l0_segment_indices") or [])
                ]
                zd = float(center.get("zd"))
                zg = float(center.get("zg"))
            except (KeyError, TypeError, ValueError):
                continue
            x1, x2 = sx(min(center_roots) - 1), sx(max(center_roots))
            y1, y2 = sy(zg), sy(zd)
            lifecycle = html.escape(str(center.get("lifecycle_state") or ""))
            svg.append(
                f"<rect x='{x1:.2f}' y='{min(y1,y2):.2f}' width='{max(1,x2-x1):.2f}' "
                f"height='{max(1,abs(y2-y1)):.2f}' fill='#a855f7' fill-opacity='.10' "
                "stroke='#c084fc' stroke-width='1' stroke-dasharray='6 4'/>"
                f"<text x='{x1+3:.2f}' y='{min(y1,y2)-3:.2f}' fill='#c084fc' "
                f"font-size='10'>中枢 {lifecycle}</text>"
            )
        for row in l1:
            row_roots = [int(value) for value in (row.get("source_root_l0_segment_indices") or [])]
            if not row_roots:
                continue
            direction = str(row.get("direction") or row.get("dir") or "").lower()
            color = "#22d3ee" if direction == "up" else "#f59e0b"
            svg.append(
                f"<line x1='{sx(min(row_roots)-1):.2f}' y1='{sy(float(row.get('p1') or 0)):.2f}' "
                f"x2='{sx(max(row_roots)):.2f}' y2='{sy(float(row.get('p2') or 0)):.2f}' "
                f"stroke='{color}' stroke-width='4.2' opacity='.92'/>"
            )
        plotted_opportunities: set[str] = set()
        for event in events:
            critical = dict(event.get("critical_leg") or {})
            prospective_tail = dict(event.get("prospective_tail") or {})
            return_leg = dict(event.get("return_leg") or {})
            event_roots = [
                int(value)
                for value in (
                    critical.get("root_l0_segment_indices")
                    or critical.get("source_root_l0_segment_indices")
                    or prospective_tail.get("root_l0_segment_indices")
                    or return_leg.get("root_l0_segment_indices")
                    or []
                )
            ]
            if not event_roots or event.get("event_price") is None:
                continue
            opportunity_id = str(event.get("online_opportunity_id") or "")
            if opportunity_id and event.get("online_merged_bsp_code"):
                if opportunity_id in plotted_opportunities:
                    continue
                plotted_opportunities.add(opportunity_id)
            x = sx(max(event_roots))
            y = sy(float(event["event_price"]))
            side = str(event.get("side") or "")
            color = "#22c55e" if side == "buy" else "#ef4444"
            code = html.escape(_review_event_label(event))
            causal_realtime = event.get("online_is_causal_realtime") is True
            disposition_raw = str(
                event.get("online_disposition") or "UNCLASSIFIED"
            )
            disposition = html.escape(disposition_raw)
            structure_time = html.escape(str(event.get("event_time") or ""))
            first_seen = html.escape(
                str(event.get("online_first_seen_time") or "")
            )
            evidence_complete = html.escape(
                str(event.get("online_evidence_complete_time") or "")
            )
            signal_time = html.escape(
                str(event.get("online_signal_time") or "")
            )
            cutoff_time = html.escape(
                str(event.get("online_decision_cutoff_time") or "")
            )
            source_proofs = ", ".join(
                f"{source.get('bsp_code') or ''}@{source.get('confirmed_at') or ''}"
                for source in event.get("online_source_events") or []
                if isinstance(source, Mapping)
            )
            tooltip = (
                f"{disposition}; structure={structure_time}; "
                f"first_seen={first_seen}; evidence_complete={evidence_complete}; "
                f"signal={signal_time}; cutoff={cutoff_time}; "
                f"opportunity={html.escape(opportunity_id)}; "
                f"source_proofs={html.escape(source_proofs)}; "
                "review-only, not an execution signal"
            )
            if causal_realtime:
                marker = (
                    f"<circle class='formal-marker realtime-marker' "
                    f"cx='{x:.2f}' cy='{y:.2f}' r='7' fill='{color}' "
                    f"stroke='#fff' stroke-width='1.5'>"
                    f"<title>{tooltip}</title></circle>"
                )
            elif disposition_raw == "BACKFILLED_HISTORICAL_ANCHOR":
                marker = (
                    f"<circle class='formal-marker backfill-marker' "
                    f"cx='{x:.2f}' cy='{y:.2f}' r='7' fill='none' "
                    f"stroke='{color}' stroke-width='2.2'>"
                    f"<title>{tooltip}</title></circle>"
                )
            else:
                marker = (
                    f"<rect class='formal-marker final-snapshot-marker' "
                    f"x='{x-7:.2f}' y='{y-7:.2f}' width='14' height='14' "
                    f"fill='none' stroke='{color}' stroke-width='2.2' "
                    "stroke-dasharray='3 2'>"
                    f"<title>{tooltip}</title></rect>"
                )
            svg.append(
                marker
                + f"<text x='{x+9:.2f}' y='{y-8:.2f}' fill='{color}' "
                f"font-size='13' font-weight='700'>{code}</text>"
            )
        for warning, warning_lane in plotted_macd_warnings:
            try:
                marker_root = int(warning.get("marker_root_l0_idx"))
                warning_price = float(warning.get("event_price"))
            except (TypeError, ValueError):
                continue
            if marker_root < root_min or marker_root > root_max:
                continue
            x = sx(marker_root)
            y = sy(warning_price)
            side = str(warning.get("side") or "")
            state_name = str(
                warning.get("prediction_state") or "PREDICTION_VISIBLE"
            )
            is_revoked = state_name in {
                "PREDICTION_REVOKED",
                "PREDICTION_EXPIRED",
            }
            color = "#94a3b8" if is_revoked else (
                "#fbbf24"
                if warning_lane == "prewatch"
                else "#22c55e"
                if side == "buy"
                else "#ef4444"
            )
            code = html.escape(
                str(
                    warning.get("display_code")
                    or (
                        f"{warning.get('bsp_code')}"
                        f"{'~' if warning_lane == 'prewatch' else '?'}"
                        if warning.get("bsp_code")
                        else (
                            "~" if warning_lane == "prewatch" else "?"
                        )
                    )
                )
            )
            evidence = dict(warning.get("evidence") or {})
            ratio = evidence.get("estimated_area_ratio")
            ratio_text = (
                f"{float(ratio):.3f}"
                if isinstance(ratio, (int, float))
                else str(ratio or "")
            )
            tooltip = html.escape(
                (
                    f"lane={warning_lane}; {state_name}; "
                    f"formula=2*C_area/A_area={ratio_text}; "
                    f"episode={warning.get('episode_seq') or 1}; "
                    f"first_warning={warning.get('warning_time') or ''}; "
                    f"cutoff={warning.get('decision_cutoff_time') or ''}; "
                    f"revoked_at={warning.get('revoked_at') or ''}; "
                    f"reason={warning.get('revocation_reason') or ''}; "
                    "formal_bsp=false; execution_allowed=false"
                ),
                quote=True,
            )
            points = " ".join(
                (
                    f"{x:.2f},{y-9:.2f}",
                    f"{x+9:.2f},{y:.2f}",
                    f"{x:.2f},{y+9:.2f}",
                    f"{x-9:.2f},{y:.2f}",
                )
            )
            marker_class = (
                "prewatch-marker"
                if warning_lane == "prewatch"
                else "warning-marker"
            )
            state_marker_class = (
                f"{marker_class.removesuffix('-marker')}-revoked-marker"
                if is_revoked
                else f"{marker_class.removesuffix('-marker')}-visible-marker"
            )
            svg.append(
                f"<polygon class='{marker_class} {state_marker_class}' "
                f"points='{points}' fill='none' stroke='{color}' "
                f"stroke-width='2.4'><title>{tooltip}</title></polygon>"
            )
            if is_revoked:
                svg.append(
                    f"<line class='macd-warning-revoked-x' "
                    f"x1='{x-6:.2f}' y1='{y-6:.2f}' "
                    f"x2='{x+6:.2f}' y2='{y+6:.2f}' "
                    f"stroke='{color}' stroke-width='2'/>"
                    f"<line class='macd-warning-revoked-x' "
                    f"x1='{x+6:.2f}' y1='{y-6:.2f}' "
                    f"x2='{x-6:.2f}' y2='{y+6:.2f}' "
                    f"stroke='{color}' stroke-width='2'/>"
                )
            svg.append(
                f"<text x='{x+11:.2f}' y='{y-10:.2f}' fill='{color}' "
                f"font-size='13' font-weight='700'>{code}</text>"
            )
        svg.append(
            f"<text x='{ml}' y='{height-10}' fill='#94a3b8' font-size='11'>"
            f"root L0 {root_min}–{root_max}；细线=L0，粗青/橙线=L1</text></svg>"
        )
        clock = dict(snapshot.get("clock") or {})
        event_labels = "、".join(
            html.escape(_review_event_label(event))
            for event in events
        ) or "无正式买卖点"
        warning_labels = "、".join(
            html.escape(
                f"{warning.get('display_code') or '?'}"
                f"({warning.get('prediction_state') or 'PREDICTION_VISIBLE'})"
            )
            for warning, _lane in plotted_macd_warnings
        )
        snapshot_cards.append(
            "<section class='snapshot'>"
            f"<h3>前缀快照 {snapshot_index + 1}｜截止 "
            f"{html.escape(str(clock.get('as_of_bar_close_time') or ''))}｜{event_labels}"
            f"{'｜MACD预判 ' + warning_labels if warning_labels else ''}</h3>"
            "<p class='legend'>当时因果记录=实心圆；正式历史回填=空心圆；"
            "最终快照正式点=空心方块；MACD面积×2预判标记=空心菱形；"
            "已撤销预判=灰色菱形加叉。候选/WATCH默认不绘制；"
            "所有图形均只供审核，不是可执行信号。</p>"
            "<div class='chart-scroll'>"
            + "".join(svg)
            + "</div></section>"
        )
    counts = dict(report.get("counts") or {})
    warning_summary = dict(report.get("macd_early_warning") or {})
    prewatch_summary = dict(report.get("macd_prewatch") or {})
    supported_codes = list(
        warning_summary.get("supported_bsp_codes")
        or prewatch_summary.get("supported_bsp_codes")
        or ["1B", "1S", "2B", "2S", "3B", "3S"]
    )
    warning_code_counts = dict(
        warning_summary.get("alert_counts_by_bsp_code") or {}
    )
    prewatch_code_counts = dict(
        prewatch_summary.get("alert_counts_by_bsp_code") or {}
    )
    warning_code_text = "　".join(
        f"{code}:{int(warning_code_counts.get(code) or 0)}"
        for code in supported_codes
    )
    prewatch_code_text = "　".join(
        f"{code}:{int(prewatch_code_counts.get(code) or 0)}"
        for code in supported_codes
    )
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><link rel="icon" href="data:,"><title>{html.escape(title)}</title>
<style>
body{{font-family:"Times New Roman",KaiTi,"楷体",serif;margin:24px;background:#0f172a;color:#e2e8f0}}
h1{{margin:0 0 8px}} .warn{{color:#fbbf24}} .cards{{display:flex;gap:12px;flex-wrap:wrap;margin:18px 0}}
.card{{background:#1e293b;padding:12px 16px;border-radius:8px}} .table-wrap{{overflow-x:auto;width:100%}}
table{{width:100%;min-width:1880px;border-collapse:collapse;background:#111827}}
th,td{{border:1px solid #334155;padding:8px;font-size:13px}} th{{background:#1e293b;position:sticky;top:0}}
.proxy-evidence{{min-width:300px;white-space:normal;line-height:1.5}}
select,input,button,textarea{{background:#0f172a;color:#e2e8f0;border:1px solid #475569;padding:6px}} button{{margin:12px 6px 12px 0}}
textarea{{width:100%;min-height:72px;box-sizing:border-box}}
.snapshot{{margin:20px 0;background:#111827;border:1px solid #334155;border-radius:8px;padding:12px}}
.snapshot h3{{margin:0 0 10px;font-size:15px}} .chart-scroll{{overflow-x:auto;border:1px solid #1e293b}}
</style></head><body>
<h1>{html.escape(title)}</h1>
<p class="warn">工程定位证据：尚未证明 official segment 等价于原文完整次级别走势。TRIGGERED/EMITTED 仅表示本地时钟审计，当前不可执行、不可导出 EA；历史回填永不进入实时发布。</p>
<p class="warn">MACD面积×2实时预判以 <b>1B?/1S?/2B?/2S?/3B?/3S?</b> 显示；只使用当时已收盘K线，柱峰回落且两倍当前方向柱面积严格小于对应完整腿时出现。它可撤销，不是正式买卖点，不写正式outbox和一类点账本。</p>
<p class="warn">PREWATCH弱预判用 <b>1B~/1S~/2B~/2S~/3B~/3S~</b> 显示：MACD条件已满足，但正式L0走势尚未形成。它比“?”更早也更弱，只供本地人工审核，不进入正式状态机、outbox、账本、EA或MT5。</p>
<div class="cards">
<div class="card">闭合K线观察：{int(report.get("observation_count") or 0)}</div>
<div class="card">本地时钟审计记录：{int(report.get("outbox_count") or 0)}</div>
<div class="card">历史回填：{int(report.get("historical_annotation_count") or 0)}</div>
<div class="card">未来函数违规：{int(report.get("future_function_violations") or 0)}</div>
<div class="card">取消/替代：{int(counts.get("CANCELLED") or 0)}/{int(counts.get("SUPERSEDED") or 0)}</div>
<div class="card">MACD面积×2预判：{int(warning_summary.get("alert_count") or 0)}</div>
<div class="card">预判撤销：{int(warning_summary.get("revoked_count") or 0)}</div>
<div class="card">PREWATCH弱预判：{int(prewatch_summary.get("alert_count") or 0)}</div>
<div class="card">弱预判撤销：{int(prewatch_summary.get("revoked_count") or 0)}</div>
<div class="card">WATCH六类：{html.escape(warning_code_text)}</div>
<div class="card">PREWATCH六类：{html.escape(prewatch_code_text)}</div>
</div>
<h2>当时前缀线段图</h2>
{''.join(snapshot_cards) or '<p>本窗口没有可审核的前缀结构快照。</p>'}
<h2>人工审核表</h2>
<label>人工漏报点（每行：类型,结构时间,说明）</label>
<textarea id="missed" placeholder="2B,2026-07-23 10:15:00,程序未识别"></textarea>
<button id="export">导出人工审核JSON</button>
<div class="table-wrap"><table><thead><tr><th>#</th><th>类型</th><th>在线状态</th><th>后续结构状态</th><th>确认依据</th><th>走势代理资格</th><th>首次可见延迟</th><th>结构时间</th><th>首次观察</th>
<th>证据完成</th><th>信号时间</th><th>决策截止</th><th>历史回填</th><th>人工结论</th><th>说明</th></tr></thead>
<tbody>{''.join(table_rows) or '<tr><td colspan="15">本窗口没有实时信号或历史回填点</td></tr>'}</tbody></table></div>
<script>
const machine={embedded}; const key='chan-bsp-online-review-v1';
const savedPayload=JSON.parse(localStorage.getItem(key)||'{{}}');
const saved=savedPayload.annotations||savedPayload;
document.getElementById('missed').value=savedPayload.missedText||'';
document.querySelectorAll('[data-verdict]').forEach((el)=>{{el.value=saved[el.dataset.verdict]?.verdict||'';
 el.onchange=save;}});
document.querySelectorAll('[data-note]').forEach((el)=>{{el.value=saved[el.dataset.note]?.note||'';el.oninput=save;}});
function save(){{const a={{}};machine.forEach((_,i)=>{{a[i]={{verdict:document.querySelector(`[data-verdict="${{i}}"]`)?.value||'',
note:document.querySelector(`[data-note="${{i}}"]`)?.value||''}}}});localStorage.setItem(key,JSON.stringify({{annotations:a,missedText:document.getElementById('missed').value}}));}}
document.getElementById('missed').oninput=save;
document.getElementById('export').onclick=()=>{{save();const stored=JSON.parse(localStorage.getItem(key)||'{{}}');
const missed=(stored.missedText||'').split(/\\r?\\n/).filter(Boolean).map(line=>{{const [bsp_code,structure_time,...note]=line.split(',');
return {{bsp_code:(bsp_code||'').trim(),structure_time:(structure_time||'').trim(),note:note.join(',').trim()}}}});
const payload={{schema_version:'chan_bsp_online_manual_review_v1',
machine_events:machine,annotations:stored.annotations||{{}},missed_events:missed}};const blob=new Blob([JSON.stringify(payload,null,2)],{{type:'application/json'}});
const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='XAUUSD-online-BSP-manual-review.json';a.click();URL.revokeObjectURL(a.href);}};
</script></body></html>"""


def write_online_artifacts(
    *,
    output_dir: Path,
    state: Mapping[str, Any],
    report: Mapping[str, Any],
    observations: Sequence[Mapping[str, Any]],
    title: str,
    review_snapshots: Sequence[Mapping[str, Any]] = (),
    macd_early_warning_state: Mapping[str, Any] | None = None,
    macd_prewatch_state: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    warning_state = dict(macd_early_warning_state or {})
    prewatch_state = dict(macd_prewatch_state or {})
    paths = {
        "state": output_dir / "online_state.json",
        "current_decision": output_dir / "current_decision.json",
        "market_structure_snapshot": (
            output_dir / "market_structure_snapshot.json"
        ),
        "open_setups": output_dir / "open_setups.json",
        "signal_journal": output_dir / "signal_journal.jsonl",
        "outbox": output_dir / "outbox.jsonl",
        "historical_annotations": output_dir / "historical_annotations.json",
        "realtime_first_class_anchor_ledger": output_dir / "realtime_first_class_anchor_ledger.json",
        "realtime_l0_trend_turn_anchor_ledger": output_dir / "realtime_l0_trend_turn_anchor_ledger.json",
        "observations": output_dir / "prefix_observations.jsonl",
        "review_snapshots": output_dir / "prefix_review_snapshots.json",
        "report": output_dir / "prefix_replay_report.json",
        "review_html": output_dir / "online_manual_review.html",
        "macd_early_warning_state": (
            output_dir / "macd_early_warning_state.json"
        ),
        "macd_early_warning_journal": (
            output_dir / "macd_early_warning_journal.jsonl"
        ),
        "macd_early_warning_alerts": (
            output_dir / "macd_early_warning_alerts.jsonl"
        ),
        "macd_prewatch_state": output_dir / "macd_prewatch_state.json",
        "macd_prewatch_journal": (
            output_dir / "macd_prewatch_journal.jsonl"
        ),
        "macd_prewatch_alerts": (
            output_dir / "macd_prewatch_alerts.jsonl"
        ),
    }
    paths["state"].write_text(
        json.dumps(dict(state), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    for key in (
        "current_decision",
        "market_structure_snapshot",
        "open_setups",
        "historical_annotations",
        "realtime_first_class_anchor_ledger",
        "realtime_l0_trend_turn_anchor_ledger",
    ):
        paths[key].write_text(
            json.dumps(
                state.get(key)
                or (
                    {}
                    if key
                    in {
                        "current_decision",
                        "market_structure_snapshot",
                    }
                    else []
                ),
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    _jsonl(paths["signal_journal"], list(state.get("signal_journal") or []))
    _jsonl(paths["outbox"], list(state.get("outbox") or []))
    _jsonl(paths["observations"], observations)
    paths["macd_early_warning_state"].write_text(
        json.dumps(warning_state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    _jsonl(
        paths["macd_early_warning_journal"],
        list(warning_state.get("journal") or []),
    )
    _jsonl(
        paths["macd_early_warning_alerts"],
        list(warning_state.get("alerts") or []),
    )
    paths["macd_prewatch_state"].write_text(
        json.dumps(prewatch_state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    _jsonl(
        paths["macd_prewatch_journal"],
        list(prewatch_state.get("journal") or []),
    )
    _jsonl(
        paths["macd_prewatch_alerts"],
        list(prewatch_state.get("alerts") or []),
    )
    paths["review_snapshots"].write_text(
        json.dumps(list(review_snapshots), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    paths["report"].write_text(
        json.dumps(dict(report), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    paths["review_html"].write_text(
        render_online_review_html(
            state,
            report,
            title=title,
            review_snapshots=review_snapshots,
            macd_early_warning_state=warning_state,
            macd_prewatch_state=prewatch_state,
        ),
        encoding="utf-8",
    )
    return {key: str(path) for key, path in paths.items()}


def replay(args: argparse.Namespace) -> dict[str, Any]:
    replay_started_perf = time.perf_counter()
    replay_entry_wall_time = datetime.now().astimezone().isoformat(
        timespec="milliseconds"
    )
    from chan_bsp.bundle import build_official_bsp_event_bundle
    from chan_bsp.events import BSP_RULES_REVISION
    from chan_bsp.macd_input import (
        advance_prefix_macd_rows,
        resolve_prefix_macd_rows,
        slice_prefix_macd_rows,
    )
    from chan_bsp.online.identity import stable_hypothesis_id
    from chan_bsp.online.macd_early_warning import (
        MACD_EARLY_WARNING_RULES_REVISION,
        MACD_PREWATCH_WARNING_RULES_REVISION,
    )
    from chan_bsp.online.macd_early_warning_observer import (
        MacdEarlyWarningObserver,
        MacdPrewatchWarningObserver,
    )
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator
    from chan_bsp.online.replay_scheduler import (
        EvaluationPath,
        ReplayMode,
        ReplayScheduler,
    )
    from chan_bsp.trade_opportunities import paired_opportunity_id
    from mt5_sync_support.higher_level import (
        build_l0_to_l4_delivery,
        validate_l0_to_l4_sidepath_bundle,
    )

    source_rows = _load_klines(args.klines)
    replay_mode = ReplayMode(getattr(args, "mode", ReplayMode.STRICT_BAR))
    all_rows, closure_metadata = select_proven_closed_rows(source_rows)
    proven_closed_total = len(all_rows)
    all_rows, cutoff_metadata = select_replay_cutoff_rows(
        all_rows,
        end_time=str(getattr(args, "end_time", "") or ""),
    )
    window = min(len(all_rows), max(args.replay_bars + args.warmup_bars, args.replay_bars))
    rows = all_rows[-window:]
    full_macd_rows = resolve_prefix_macd_rows(rows)
    warmup_count = max(10, min(args.warmup_bars, len(rows) - 1))
    replay_end = min(len(rows), warmup_count + args.replay_bars)
    prefix_macd_rows = slice_prefix_macd_rows(
        full_macd_rows,
        rows[: warmup_count - 1],
    )
    runner = args.seg_runner.resolve()
    if not runner.is_file():
        raise FileNotFoundError(runner)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    if replay_mode is ReplayMode.FINAL_SEGMENT:
        return _replay_final_segment_audit(
            args=args,
            rows=rows,
            source_rows=source_rows,
            runner=runner,
            output_dir=args.output_dir,
            replay_started_perf=replay_started_perf,
            replay_entry_wall_time=replay_entry_wall_time,
        )
    state_path = args.output_dir / "online_state.runtime.json"
    warning_state_path = (
        args.output_dir / "macd_early_warning_state.runtime.json"
    )
    prewatch_state_path = (
        args.output_dir / "runtime_bsp_prewatch_state.json"
    )
    for runtime_path in (
        state_path,
        warning_state_path,
        prewatch_state_path,
    ):
        if runtime_path.exists():
            runtime_path.unlink()
    checkpoint_cadence = int(getattr(args, "state_checkpoint_every", 1))
    if checkpoint_cadence < 1:
        raise ValueError("--state-checkpoint-every must be at least one")
    persist_every_prefix = checkpoint_cadence == 1
    observer = OnlineBspOrchestrator(
        symbol=args.symbol,
        base_level=args.base_level,
        state_path=state_path if persist_every_prefix else None,
    )
    warning_observer = MacdEarlyWarningObserver(
        symbol=args.symbol,
        base_level=args.base_level,
        state_path=(
            warning_state_path if persist_every_prefix else None
        ),
    )
    warning_state = warning_observer.snapshot()
    prewatch_observer = MacdPrewatchWarningObserver(
        symbol=args.symbol,
        base_level=args.base_level,
        state_path=(
            prewatch_state_path if persist_every_prefix else None
        ),
    )
    prewatch_state = prewatch_observer.snapshot()
    scheduler = ReplayScheduler(mode=replay_mode)
    observations: list[dict[str, Any]] = []
    review_snapshots: list[dict[str, Any]] = []
    captured_hypotheses: set[str] = set()
    previous_journal_count = 0
    previous_warning_journal_count = 0
    previous_prewatch_journal_count = 0
    previous_l0_revision: str | None = None
    previous_l0_count: int | None = None
    # Fingerprint of the ledger actually consumed by the most recent
    # successful FULL bundle builder.  It must not be replaced by the ledger
    # emitted by the observer on the same prefix: that edge is what forces a
    # FULL rebuild on the following prefix.
    bundle_ledger_fingerprint: str | None = None
    last_full_bundle_activity: dict[str, Any] | None = None
    force_full_after_restart = False
    full_evaluation_count = 0
    light_evaluation_count = 0
    non_causal_evaluation_count = 0
    evaluation_reason_counts: dict[str, int] = {}
    evaluation_elapsed_ms_by_path: dict[str, float] = {}
    official: dict[str, Any] = {}
    bsp: dict[str, Any] = {}
    formal_bundle_failure: dict[str, Any] | None = {
        "lane": "formal",
        "status": "unavailable",
        "reason": "no_observable_prefix_yet",
    }
    validation: dict[str, Any] = {}
    causal_checks_run = 0
    causal_violations: list[dict[str, Any]] = []
    restart_at = max(
        1,
        int(args.restart_at)
        if int(args.restart_at) > 0
        else max(1, int(args.replay_bars) // 2),
    )
    restart_idempotency_verified = False
    macd_warning_restart_idempotency_verified = False
    prewatch_restart_idempotency_verified = False

    def persist_runtime_observer(
        runtime_observer: Any,
        path: Path,
    ) -> None:
        previous_path = runtime_observer.state_path
        try:
            runtime_observer.state_path = path
            runtime_observer._persist()
        finally:
            runtime_observer.state_path = previous_path

    def checkpoint_runtime_states(
        prefix_count: int,
        *,
        force: bool = False,
    ) -> None:
        if persist_every_prefix:
            return
        generation_seq = prefix_count - warmup_count + 1
        if not runtime_checkpoint_due(
            generation_seq=generation_seq,
            cadence=checkpoint_cadence,
            force=force,
        ):
            return
        persist_runtime_observer(observer, state_path)
        persist_runtime_observer(warning_observer, warning_state_path)
        persist_runtime_observer(prewatch_observer, prewatch_state_path)

    def maybe_restart_observers(prefix_count: int) -> None:
        nonlocal observer
        nonlocal warning_observer
        nonlocal prewatch_observer
        nonlocal restart_idempotency_verified
        nonlocal macd_warning_restart_idempotency_verified
        nonlocal prewatch_restart_idempotency_verified
        nonlocal force_full_after_restart

        if prefix_count - warmup_count != restart_at:
            return
        before_restart = observer.snapshot()
        before_warning_restart = warning_observer.snapshot()
        before_prewatch_restart = prewatch_observer.snapshot()
        if not persist_every_prefix:
            persist_runtime_observer(observer, state_path)
            persist_runtime_observer(
                warning_observer,
                warning_state_path,
            )
            persist_runtime_observer(
                prewatch_observer,
                prewatch_state_path,
            )
        observer = OnlineBspOrchestrator(
            symbol=args.symbol,
            base_level=args.base_level,
            state_path=state_path,
        )
        warning_observer = MacdEarlyWarningObserver(
            symbol=args.symbol,
            base_level=args.base_level,
            state_path=warning_state_path,
        )
        prewatch_observer = MacdPrewatchWarningObserver(
            symbol=args.symbol,
            base_level=args.base_level,
            state_path=prewatch_state_path,
        )
        after_restart = observer.snapshot()
        after_warning_restart = warning_observer.snapshot()
        after_prewatch_restart = prewatch_observer.snapshot()
        before_ids = [
            str(row.get("signal_id") or "")
            for row in before_restart.get("outbox") or []
        ]
        after_ids = [
            str(row.get("signal_id") or "")
            for row in after_restart.get("outbox") or []
        ]
        if (
            before_ids != after_ids
            or len(before_restart.get("signal_journal") or [])
            != len(after_restart.get("signal_journal") or [])
            or before_restart.get("realtime_first_class_anchor_ledger")
            != after_restart.get("realtime_first_class_anchor_ledger")
            or before_restart.get("realtime_l0_trend_turn_anchor_ledger")
            != after_restart.get("realtime_l0_trend_turn_anchor_ledger")
            or before_restart.get("market_structure_snapshot")
            != after_restart.get("market_structure_snapshot")
        ):
            raise RuntimeError("online observer restart changed persisted state")
        if (
            before_warning_restart.get("alerts")
            != after_warning_restart.get("alerts")
            or before_warning_restart.get("journal")
            != after_warning_restart.get("journal")
            or before_warning_restart.get("open_predictions")
            != after_warning_restart.get("open_predictions")
            or before_warning_restart.get("emitted_alert_ids")
            != after_warning_restart.get("emitted_alert_ids")
        ):
            raise RuntimeError(
                "MACD early-warning observer restart changed persisted state"
            )
        if (
            before_prewatch_restart.get("alerts")
            != after_prewatch_restart.get("alerts")
            or before_prewatch_restart.get("journal")
            != after_prewatch_restart.get("journal")
            or before_prewatch_restart.get("open_predictions")
            != after_prewatch_restart.get("open_predictions")
            or before_prewatch_restart.get("emitted_alert_ids")
            != after_prewatch_restart.get("emitted_alert_ids")
        ):
            raise RuntimeError(
                "MACD prewatch observer restart changed persisted state"
            )
        if not persist_every_prefix:
            observer.state_path = None
            warning_observer.state_path = None
            prewatch_observer.state_path = None
        restart_idempotency_verified = True
        macd_warning_restart_idempotency_verified = True
        prewatch_restart_idempotency_verified = True
        force_full_after_restart = True

    def observe_warning_lane_prefix(
        *,
        lane_name: str,
        lane_observer: Any,
        lane_rules_revision: str,
        diagnostics_key: str,
        observations_key: str,
        event_bundle: Mapping[str, Any],
        formal_clock: Mapping[str, Any],
        close_time: str,
        warmup: bool,
    ) -> tuple[
        dict[str, Any],
        str,
        str,
        dict[str, Any] | None,
        int,
        list[dict[str, Any]],
    ]:
        lane_clock = {
            **dict(formal_clock),
            "rules_revision": lane_rules_revision,
        }
        diagnostics = dict(event_bundle.get(diagnostics_key) or {})
        upstream_diagnostics = dict(
            event_bundle.get("prospective_tail_diagnostics") or {}
        )
        failure = downstream_bundle_failure_details(
            event_bundle,
            lane=lane_name,
        )
        if (
            failure is None
            and (
                str(diagnostics.get("status") or "") != "ok"
                or str(upstream_diagnostics.get("status") or "") != "ok"
            )
        ):
            failure = {
                "lane": lane_name,
                "status": str(
                    diagnostics.get("status") or "unavailable"
                ),
                "reason": str(
                    diagnostics.get("reason")
                    or f"{lane_name}_diagnostics_not_ok"
                ),
                "diagnostics": diagnostics,
                "prospective_tail_diagnostics": upstream_diagnostics,
            }
        if failure is not None:
            reason = str(
                failure.get("reason") or f"{lane_name}_bundle_not_ok"
            )
            lane_state = lane_observer.record_blocked_observation(
                clock=lane_clock,
                reason=reason,
                details=failure,
            )
            return lane_state, "blocked", reason, failure, 0, []

        checks, violations = audit_macd_early_warning_snapshot(
            event_bundle,
            as_of_bar_close_time=close_time,
            observation_key=observations_key,
        )
        try:
            lane_state = lane_observer.observe(
                event_bundle=event_bundle,
                clock=lane_clock,
                warmup=warmup,
            )
            return (
                lane_state,
                "observed",
                f"{lane_name}_prefix_observed",
                None,
                checks,
                violations,
            )
        except ValueError as exc:
            failure = {
                "lane": lane_name,
                "status": str(diagnostics.get("status") or ""),
                "reason": f"{lane_name}_observation_contract_failed",
                "error": str(exc),
            }
            lane_state = lane_observer.record_blocked_observation(
                clock=lane_clock,
                reason=str(failure["reason"]),
                details=failure,
            )
            return (
                lane_state,
                "blocked",
                str(failure["reason"]),
                failure,
                checks,
                violations,
            )

    prefix_loop_started_perf = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="chan-bsp-prefix-") as temporary:
        temporary_dir = Path(temporary)
        journal_input_path = temporary_dir / "proven_closed_window.json"
        prefix_rows = list(rows[: warmup_count - 1])
        prefix_journal = iter_l0_prefix_journal(
            runner=runner,
            rows=rows,
            warmup_count=warmup_count,
            replay_bars=args.replay_bars,
            base_level=args.base_level,
            input_path=journal_input_path,
        )
        for l0_prefix in prefix_journal:
            prefix_count = int(l0_prefix["prefix_bar_count"])
            prefix_rows.extend(rows[len(prefix_rows) : prefix_count])
            prefix_macd_rows = advance_prefix_macd_rows(
                full_rows=full_macd_rows,
                prefix_rows=prefix_macd_rows,
                prefix_klines=prefix_rows,
            )
            l0_segments = list(l0_prefix.get("segments") or [])
            l0_revision = str(l0_prefix.get("l0_revision") or "")
            bar_seq = len(all_rows) - window + prefix_count
            close_time = _closed_time(prefix_rows[-1], args.base_level)
            prior_l0_revision = previous_l0_revision
            prior_l0_count = previous_l0_count
            (
                official,
                validation,
                previous_l0_revision,
                structure_recomputed,
            ) = resolve_official_structure_prefix(
                l0_segments=l0_segments,
                l0_revision=l0_revision,
                cached_l0_revision=previous_l0_revision,
                cached_official=official,
                cached_validation=validation,
                build_bundle=lambda segments: build_l0_to_l4_delivery(
                    segments,
                    symbol=args.symbol,
                    base_level=args.base_level,
                ),
                validate_bundle=validate_l0_to_l4_sidepath_bundle,
            )
            current_state_for_schedule = observer.snapshot()
            current_warning_for_schedule = warning_observer.snapshot()
            current_prewatch_for_schedule = prewatch_observer.snapshot()
            current_ledger = {
                "realtime_first_class_anchor_ledger": (
                    current_state_for_schedule.get(
                        "realtime_first_class_anchor_ledger"
                    )
                    or []
                ),
                "realtime_l0_trend_turn_anchor_ledger": (
                    current_state_for_schedule.get(
                        "realtime_l0_trend_turn_anchor_ledger"
                    )
                    or []
                ),
                "prior_trade_opportunities": current_state_for_schedule.get("outbox") or [],
            }
            current_ledger_fingerprint = _ledger_fingerprint(current_ledger)
            competing_return_pending = any(
                len(signal.get("bsp_codes") or []) == 1
                and any(paired_opportunity_id(source["event"]) for source in signal.get("source_events") or [])
                for signal in current_ledger["prior_trade_opportunities"]
            )
            ledger_changed_for_schedule = _ledger_changed_since_full_bundle(
                current_ledger_fingerprint=current_ledger_fingerprint,
                bundle_ledger_fingerprint=bundle_ledger_fingerprint,
            )
            scheduler_started = time.perf_counter()
            scheduler_decision = scheduler.decide(
                prefix_count=prefix_count,
                warmup_count=warmup_count,
                l0_revision=l0_revision,
                previous_l0_revision=prior_l0_revision,
                candidate_active=bool(
                    competing_return_pending
                    or current_state_for_schedule.get("open_setups")
                    or current_warning_for_schedule.get("open_predictions")
                    or current_prewatch_for_schedule.get("open_predictions")
                ),
                ledger_changed=ledger_changed_for_schedule,
                restart_pending=force_full_after_restart,
                blocked_recovery=bool(
                    current_state_for_schedule.get("pending_blocked_gap_recovery")
                    or current_warning_for_schedule.get(
                        "pending_blocked_gap_recovery"
                    )
                    or current_prewatch_for_schedule.get(
                        "pending_blocked_gap_recovery"
                    )
                ),
                terminal=prefix_count >= replay_end,
                tail_changed=(
                    prior_l0_count is not None
                    and len(l0_segments) != prior_l0_count
                ),
                structure_changed=bool(structure_recomputed),
                context_valid=validation.get("passed") is True,
                last_full_bundle_activity=last_full_bundle_activity,
            )
            force_full_after_restart = False
            scheduler_elapsed_ms = round(
                (time.perf_counter() - scheduler_started) * 1000.0,
                6,
            )
            evaluation_path = scheduler_decision.path
            evaluation_reason = scheduler_decision.reason
            evaluation_started = time.perf_counter()
            previous_l0_count = len(l0_segments)
            if validation.get("passed") is not True:
                blocked_revision = "sha256:" + hashlib.sha256(
                    json.dumps(
                        {
                            "kind": "blocked_official_prefix",
                            "l0_revision": l0_revision,
                            "validation": validation,
                            "close_time": close_time,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("utf-8")
                ).hexdigest()
                clock = {
                    "as_of_bar_seq": bar_seq,
                    "as_of_bar_close_time": close_time,
                    "generation_seq": prefix_count - warmup_count + 1,
                    "snapshot_revision": blocked_revision,
                    "rules_revision": BSP_RULES_REVISION,
                }
                formal_bundle_failure = {
                    "lane": "formal",
                    "status": "unavailable",
                    "reason": "official_prefix_contract_failed",
                    "input_validation": dict(validation),
                }
                bsp = {
                    "schema_version": "chan_bsp_events_v1",
                    "status": "unavailable",
                    "reason": "official_prefix_contract_failed",
                    "snapshot_revision": blocked_revision,
                    "input_validation": dict(validation),
                    "events": [],
                    "prospective_tail_setups": [],
                }
                state = observer.record_blocked_observation(
                    clock=clock,
                    reason="official_prefix_contract_failed",
                    details={
                        "errors": list(validation.get("errors") or []),
                        "warnings": list(validation.get("warnings") or []),
                        "l0_revision": l0_revision,
                    },
                )
                warning_clock = {
                    **clock,
                    "rules_revision": (
                        MACD_EARLY_WARNING_RULES_REVISION
                    ),
                }
                warning_state = (
                    warning_observer.record_blocked_observation(
                        clock=warning_clock,
                        reason="official_prefix_contract_failed",
                        details={
                            "errors": list(
                                validation.get("errors") or []
                            ),
                            "warnings": list(
                                validation.get("warnings") or []
                            ),
                            "l0_revision": l0_revision,
                        },
                    )
                )
                prewatch_clock = {
                    **clock,
                    "rules_revision": (
                        MACD_PREWATCH_WARNING_RULES_REVISION
                    ),
                }
                prewatch_state = (
                    prewatch_observer.record_blocked_observation(
                        clock=prewatch_clock,
                        reason="official_prefix_contract_failed",
                        details={
                            "errors": list(
                                validation.get("errors") or []
                            ),
                            "warnings": list(
                                validation.get("warnings") or []
                            ),
                            "l0_revision": l0_revision,
                        },
                    )
                )
                state_checks, state_violations = audit_online_state_causality(
                    state,
                    as_of_bar_close_time=close_time,
                )
                causal_checks_run += state_checks
                causal_violations.extend(state_violations)
                (
                    warning_checks,
                    warning_violations,
                ) = audit_macd_early_warning_state_causality(
                    warning_state,
                    as_of_bar_close_time=close_time,
                )
                causal_checks_run += warning_checks
                causal_violations.extend(warning_violations)
                (
                    prewatch_checks,
                    prewatch_violations,
                ) = audit_macd_early_warning_state_causality(
                    prewatch_state,
                    as_of_bar_close_time=close_time,
                )
                causal_checks_run += prewatch_checks
                causal_violations.extend(prewatch_violations)
                observations.append(
                    {
                        **clock,
                        "replay_mode": replay_mode.value,
                        "evaluation_path": evaluation_path.value,
                        "evaluation_reason": evaluation_reason,
                        "causal_status": scheduler_decision.causal_status,
                        "scheduler_elapsed_ms": scheduler_elapsed_ms,
                        "bundle_build_elapsed_ms": round(
                            (time.perf_counter() - evaluation_started) * 1000.0,
                            6,
                        ),
                        "kline_time": str(prefix_rows[-1].get("time") or ""),
                        "l0_count": len(l0_segments),
                        "l0_revision": l0_revision,
                        "current_ledger_fingerprint": current_ledger_fingerprint,
                        "bundle_ledger_fingerprint": bundle_ledger_fingerprint or "",
                        "official_structure_recomputed": structure_recomputed,
                        "observation_status": "blocked",
                        "observation_reason": "official_prefix_contract_failed",
                        "official_contract_errors": list(
                            validation.get("errors") or []
                        ),
                        "level_counts": {
                            level: len(dict(payload).get("segments") or [])
                            for level, payload in dict(
                                official.get("levels") or {}
                            ).items()
                        },
                        "machine_event_count": 0,
                        "prospective_tail_setup_count": 0,
                        "macd_early_warning_observation_status": "blocked",
                        "macd_early_warning_observation_reason": (
                            "official_prefix_contract_failed"
                        ),
                        "macd_early_warning_count": 0,
                        "macd_early_warning_status_counts": {},
                        "macd_early_warning_reason_counts": {},
                        "macd_early_warning_alerted": False,
                        "prewatch_tail_setup_count": 0,
                        "macd_prewatch_observation_status": "blocked",
                        "macd_prewatch_observation_reason": (
                            "official_prefix_contract_failed"
                        ),
                        "macd_prewatch_count": 0,
                        "macd_prewatch_status_counts": {},
                        "macd_prewatch_reason_counts": {},
                        "macd_prewatch_alerted": False,
                        "current_emitted": False,
                    }
                )
                full_evaluation_count += 1
                observations[-1].update(
                    {
                        "full_evaluation_count": full_evaluation_count,
                        "light_evaluation_count": light_evaluation_count,
                        "non_causal_evaluation_count": non_causal_evaluation_count,
                    }
                )
                observations[-1]["semantic_state_fingerprint"] = (
                    _semantic_replay_fingerprint(
                        observation=observations[-1],
                        formal_state=state,
                        warning_state=warning_state,
                        prewatch_state=prewatch_state,
                        event_bundle=bsp,
                    )
                )
                evaluation_reason_counts[evaluation_reason] = (
                    evaluation_reason_counts.get(evaluation_reason, 0) + 1
                )
                evaluation_elapsed_ms_by_path[EvaluationPath.FULL.value] = (
                    evaluation_elapsed_ms_by_path.get(EvaluationPath.FULL.value, 0.0)
                    + float(observations[-1]["bundle_build_elapsed_ms"])
                )
                blocked_journal_count = len(
                    state.get("signal_journal") or []
                )
                blocked_warning_journal_count = len(
                    warning_state.get("journal") or []
                )
                blocked_prewatch_journal_count = len(
                    prewatch_state.get("journal") or []
                )
                if (
                    (
                        blocked_journal_count != previous_journal_count
                        or blocked_warning_journal_count
                        != previous_warning_journal_count
                        or blocked_prewatch_journal_count
                        != previous_prewatch_journal_count
                    )
                    and isinstance(official.get("levels"), Mapping)
                ):
                    review_snapshots = retain_priority_review_snapshot(
                        review_snapshots,
                        build_review_snapshot(
                            clock=clock,
                            official=official,
                            bsp=bsp,
                            state=state,
                            macd_early_warning_state=warning_state,
                            macd_prewatch_state=prewatch_state,
                            max_l0_segments=500,
                        ),
                        max_snapshots=49,
                    )
                previous_journal_count = blocked_journal_count
                previous_warning_journal_count = (
                    blocked_warning_journal_count
                )
                previous_prewatch_journal_count = (
                    blocked_prewatch_journal_count
                )
                maybe_restart_observers(prefix_count)
                checkpoint_runtime_states(prefix_count)
                continue
            # Strict-bar is the golden baseline.  Hybrid may reuse the exact
            # prior official result only for a safe idle prefix; observers still
            # receive a current-close light bundle below.
            if evaluation_path is EvaluationPath.LIGHT:
                try:
                    bsp = _build_light_bsp_event_bundle(
                        previous_bundle=bsp,
                        official=official,
                        validation=validation,
                        symbol=args.symbol,
                        base_level=args.base_level,
                        prefix_rows=prefix_rows,
                        as_of_root_l0_idx=_prefix_root_l0_idx(
                            l0_segments,
                            previous_bundle=bsp,
                        ),
                        snapshot_revision=str(bsp.get("snapshot_revision") or ""),
                        close_time=close_time,
                    )
                except Exception:
                    # A light bundle is an optimisation, never a fallback to
                    # stale data.  If anything is uncertain, rebuild fully.
                    evaluation_path = EvaluationPath.FULL
                    evaluation_reason = "light_bundle_build_failed"
            if evaluation_path is EvaluationPath.FULL:
                online_anchors = [
                    dict(row)
                    for row in observer.snapshot().get(
                        "realtime_first_class_anchor_ledger"
                    )
                    or []
                    if isinstance(row, Mapping)
                ]
                online_l0_turn_anchors = [
                    dict(row)
                    for row in observer.snapshot().get(
                        "realtime_l0_trend_turn_anchor_ledger"
                    )
                    or []
                    if isinstance(row, Mapping)
                ]
                bsp = build_official_bsp_event_bundle(
                    bundle=official,
                    symbol=args.symbol,
                    base_level=args.base_level,
                    klines=prefix_rows,
                    contract_validation=validation,
                    first_class_anchor_ledger=online_anchors,
                    l0_trend_turn_anchor_ledger=online_l0_turn_anchors,
                    prior_trade_opportunities=current_ledger["prior_trade_opportunities"],
                    macd_rows=prefix_macd_rows,
                )
                full_evaluation_count += 1
            elif evaluation_path is EvaluationPath.LIGHT:
                light_evaluation_count += 1
            else:
                non_causal_evaluation_count += 1
            evaluation_reason_counts[evaluation_reason] = (
                evaluation_reason_counts.get(evaluation_reason, 0) + 1
            )
            bundle_build_elapsed_ms = round(
                (time.perf_counter() - evaluation_started) * 1000.0,
                6,
            )
            evaluation_elapsed_ms_by_path[evaluation_path.value] = (
                evaluation_elapsed_ms_by_path.get(evaluation_path.value, 0.0)
                + bundle_build_elapsed_ms
            )
            formal_bundle_failure = downstream_bundle_failure_details(
                bsp,
                lane="formal",
            )
            if evaluation_path is EvaluationPath.FULL and formal_bundle_failure is None:
                # Commit scheduler facts only after the FULL builder returned
                # a valid bundle.  The ledger fingerprint is the exact input
                # consumed by that builder, not the observer's post-prefix
                # ledger (which may have gained a newly confirmed anchor).
                (
                    bundle_ledger_fingerprint,
                    last_full_bundle_activity,
                ) = _commit_full_bundle_scheduler_facts(
                    bundle=bsp,
                    consumed_ledger_fingerprint=current_ledger_fingerprint,
                    bundle_failure=formal_bundle_failure,
                    prior_bundle_ledger_fingerprint=bundle_ledger_fingerprint,
                    prior_activity=last_full_bundle_activity,
                )
            clock = {
                "as_of_bar_seq": bar_seq,
                "as_of_bar_close_time": close_time,
                "generation_seq": prefix_count - warmup_count + 1,
                "snapshot_revision": _bundle_clock_revision(
                    bsp,
                    lane="formal",
                    l0_revision=l0_revision,
                    close_time=close_time,
                ),
                "rules_revision": BSP_RULES_REVISION,
            }
            if formal_bundle_failure is not None:
                state = observer.record_blocked_observation(
                    clock=clock,
                    reason="official_bsp_bundle_not_ok",
                    details=formal_bundle_failure,
                )
                formal_observation_status = "blocked"
                formal_observation_reason = "official_bsp_bundle_not_ok"
            else:
                bundle_checks, bundle_violations = audit_causal_snapshot(
                    bsp,
                    as_of_bar_close_time=close_time,
                )
                causal_checks_run += bundle_checks
                causal_violations.extend(bundle_violations)
                try:
                    state = observer.observe(
                        event_bundle=bsp,
                        clock=clock,
                        warmup=prefix_count == warmup_count,
                    )
                    formal_observation_status = "observed"
                    formal_observation_reason = "official_bsp_bundle_observed"
                except ValueError as exc:
                    formal_bundle_failure = {
                        "lane": "formal",
                        "status": str(bsp.get("status") or ""),
                        "reason": "official_bsp_observation_contract_failed",
                        "error": str(exc),
                    }
                    state = observer.record_blocked_observation(
                        clock=clock,
                        reason="official_bsp_observation_contract_failed",
                        details=formal_bundle_failure,
                    )
                    formal_observation_status = "blocked"
                    formal_observation_reason = (
                        "official_bsp_observation_contract_failed"
                    )
            warning_clock = {
                **clock,
                "rules_revision": MACD_EARLY_WARNING_RULES_REVISION,
            }
            warning_diagnostics = dict(
                bsp.get("macd_early_warning_diagnostics") or {}
            )
            warning_upstream_diagnostics = dict(
                bsp.get("prospective_tail_diagnostics") or {}
            )
            warning_bundle_failure = downstream_bundle_failure_details(
                bsp,
                lane="macd_early_warning",
            )
            if (
                warning_bundle_failure is None
                and (
                    str(warning_diagnostics.get("status") or "") != "ok"
                    or str(
                        warning_upstream_diagnostics.get("status") or ""
                    )
                    != "ok"
                )
            ):
                warning_bundle_failure = {
                    "lane": "macd_early_warning",
                    "status": str(
                        warning_diagnostics.get("status") or "unavailable"
                    ),
                    "reason": str(
                        warning_diagnostics.get("reason")
                        or "macd_early_warning_diagnostics_not_ok"
                    ),
                    "diagnostics": warning_diagnostics,
                    "prospective_tail_diagnostics": (
                        warning_upstream_diagnostics
                    ),
                }
            if warning_bundle_failure is not None:
                warning_state = (
                    warning_observer.record_blocked_observation(
                        clock=warning_clock,
                        reason=str(
                            warning_bundle_failure.get("reason")
                            or "macd_early_warning_bundle_not_ok"
                        ),
                        details=warning_bundle_failure,
                    )
                )
                warning_observation_status = "blocked"
                warning_observation_reason = str(
                    warning_bundle_failure.get("reason")
                    or "macd_early_warning_bundle_not_ok"
                )
            else:
                (
                    warning_bundle_checks,
                    warning_bundle_violations,
                ) = audit_macd_early_warning_snapshot(
                    bsp,
                    as_of_bar_close_time=close_time,
                )
                causal_checks_run += warning_bundle_checks
                causal_violations.extend(warning_bundle_violations)
                try:
                    warning_state = warning_observer.observe(
                        event_bundle=bsp,
                        clock=warning_clock,
                        warmup=prefix_count == warmup_count,
                    )
                    warning_observation_status = "observed"
                    warning_observation_reason = (
                        "macd_early_warning_prefix_observed"
                    )
                except ValueError as exc:
                    warning_bundle_failure = {
                        "lane": "macd_early_warning",
                        "status": str(
                            warning_diagnostics.get("status") or ""
                        ),
                        "reason": (
                            "macd_early_warning_observation_contract_failed"
                        ),
                        "error": str(exc),
                    }
                    warning_state = (
                        warning_observer.record_blocked_observation(
                            clock=warning_clock,
                            reason=(
                                "macd_early_warning_observation_contract_failed"
                            ),
                            details=warning_bundle_failure,
                        )
                    )
                    warning_observation_status = "blocked"
                    warning_observation_reason = (
                        "macd_early_warning_observation_contract_failed"
                    )
            (
                prewatch_state,
                prewatch_observation_status,
                prewatch_observation_reason,
                prewatch_bundle_failure,
                prewatch_bundle_checks,
                prewatch_bundle_violations,
            ) = observe_warning_lane_prefix(
                lane_name="macd_prewatch",
                lane_observer=prewatch_observer,
                lane_rules_revision=(
                    MACD_PREWATCH_WARNING_RULES_REVISION
                ),
                diagnostics_key="macd_prewatch_warning_diagnostics",
                observations_key="macd_prewatch_warning_observations",
                event_bundle=bsp,
                formal_clock=clock,
                close_time=close_time,
                warmup=prefix_count == warmup_count,
            )
            causal_checks_run += prewatch_bundle_checks
            causal_violations.extend(prewatch_bundle_violations)
            state_checks, state_violations = audit_online_state_causality(
                state,
                as_of_bar_close_time=close_time,
            )
            causal_checks_run += state_checks
            causal_violations.extend(state_violations)
            (
                warning_state_checks,
                warning_state_violations,
            ) = audit_macd_early_warning_state_causality(
                warning_state,
                as_of_bar_close_time=close_time,
            )
            causal_checks_run += warning_state_checks
            causal_violations.extend(warning_state_violations)
            (
                prewatch_state_checks,
                prewatch_state_violations,
            ) = audit_macd_early_warning_state_causality(
                prewatch_state,
                as_of_bar_close_time=close_time,
            )
            causal_checks_run += prewatch_state_checks
            causal_violations.extend(prewatch_state_violations)
            observations.append(
                {
                    **clock,
                    "replay_mode": replay_mode.value,
                    "evaluation_path": evaluation_path.value,
                    "evaluation_reason": evaluation_reason,
                    "causal_status": scheduler_decision.causal_status,
                    "scheduler_elapsed_ms": scheduler_elapsed_ms,
                    "bundle_build_elapsed_ms": bundle_build_elapsed_ms,
                    "full_evaluation_count": full_evaluation_count,
                    "light_evaluation_count": light_evaluation_count,
                    "non_causal_evaluation_count": non_causal_evaluation_count,
                    "kline_time": str(prefix_rows[-1].get("time") or ""),
                    "l0_count": len(l0_segments),
                    "l0_revision": l0_revision,
                    "current_ledger_fingerprint": current_ledger_fingerprint,
                    "bundle_ledger_fingerprint": bundle_ledger_fingerprint or "",
                    "official_structure_recomputed": structure_recomputed,
                    "observation_status": formal_observation_status,
                    "observation_reason": formal_observation_reason,
                    "formal_observation_status": formal_observation_status,
                    "formal_observation_reason": formal_observation_reason,
                    "downstream_bundle_failures": [
                        dict(failure)
                        for failure in (
                            formal_bundle_failure,
                            warning_bundle_failure,
                            prewatch_bundle_failure,
                        )
                        if isinstance(failure, Mapping)
                    ],
                    "level_counts": {
                        level: len(dict(payload).get("segments") or [])
                        for level, payload in dict(official.get("levels") or {}).items()
                    },
                    "machine_event_count": (
                        int(bsp.get("event_count") or 0)
                        if formal_bundle_failure is None
                        else 0
                    ),
                    "prospective_tail_setup_count": int(
                        bsp.get("prospective_tail_setup_count") or 0
                    )
                    if formal_bundle_failure is None
                    else 0,
                    "macd_early_warning_observation_status": (
                        warning_observation_status
                    ),
                    "macd_early_warning_observation_reason": (
                        warning_observation_reason
                    ),
                    "macd_early_warning_count": (
                        int(bsp.get("macd_early_warning_count") or 0)
                        if warning_bundle_failure is None
                        else 0
                    ),
                    "macd_early_warning_status_counts": (
                        dict(
                            warning_diagnostics.get("status_counts") or {}
                        )
                        if warning_bundle_failure is None
                        else {}
                    ),
                    "macd_early_warning_reason_counts": (
                        dict(
                            warning_diagnostics.get("reason_counts") or {}
                        )
                        if warning_bundle_failure is None
                        else {}
                    ),
                    "macd_early_warning_alerted": bool(
                        dict(
                            warning_state.get("current_advisory") or {}
                        ).get("alerted")
                    ),
                    "prewatch_tail_setup_count": int(
                        bsp.get("prewatch_tail_setup_count") or 0
                    )
                    if formal_bundle_failure is None
                    else 0,
                    "macd_prewatch_observation_status": (
                        prewatch_observation_status
                    ),
                    "macd_prewatch_observation_reason": (
                        prewatch_observation_reason
                    ),
                    "macd_prewatch_count": (
                        int(bsp.get("macd_prewatch_warning_count") or 0)
                        if prewatch_bundle_failure is None
                        else 0
                    ),
                    "macd_prewatch_status_counts": (
                        dict(
                            dict(
                                bsp.get(
                                    "macd_prewatch_warning_diagnostics"
                                )
                                or {}
                            ).get("status_counts")
                            or {}
                        )
                        if prewatch_bundle_failure is None
                        else {}
                    ),
                    "macd_prewatch_reason_counts": (
                        dict(
                            dict(
                                bsp.get(
                                    "macd_prewatch_warning_diagnostics"
                                )
                                or {}
                            ).get("reason_counts")
                            or {}
                        )
                        if prewatch_bundle_failure is None
                        else {}
                    ),
                    "macd_prewatch_alerted": bool(
                        dict(
                            prewatch_state.get("current_advisory") or {}
                        ).get("alerted")
                    ),
                    "current_emitted": bool(dict(state.get("current_decision") or {}).get("emitted")),
                }
            )
            observations[-1]["semantic_state_fingerprint"] = (
                _semantic_replay_fingerprint(
                    observation=observations[-1],
                    formal_state=state,
                    warning_state=warning_state,
                    prewatch_state=prewatch_state,
                    event_bundle=bsp,
                )
            )
            visible_events = [
                dict(row)
                for row in (
                    [
                        *list(bsp.get("events") or []),
                        *list(bsp.get("prospective_tail_setups") or []),
                    ]
                    if formal_bundle_failure is None
                    else []
                )
                if isinstance(row, Mapping)
            ]
            current_hypotheses = {
                stable_hypothesis_id(event, rules_revision=BSP_RULES_REVISION)
                for event in visible_events
            }
            journal_count = len(state.get("signal_journal") or [])
            warning_journal_count = len(
                warning_state.get("journal") or []
            )
            prewatch_journal_count = len(
                prewatch_state.get("journal") or []
            )
            should_capture = bool(
                prefix_count == warmup_count
                or current_hypotheses.difference(captured_hypotheses)
                or journal_count != previous_journal_count
                or warning_journal_count
                != previous_warning_journal_count
                or prewatch_journal_count
                != previous_prewatch_journal_count
                or dict(
                    warning_state.get("current_advisory") or {}
                ).get("alerted")
                is True
                or dict(
                    prewatch_state.get("current_advisory") or {}
                ).get("alerted")
                is True
                or dict(state.get("current_decision") or {}).get("emitted") is True
                or any(signal.get("evidence_updated_at") == close_time for signal in state.get("outbox") or [])
            )
            if should_capture:
                review_snapshots = retain_priority_review_snapshot(
                    review_snapshots,
                    build_review_snapshot(
                        clock=clock,
                        official=official,
                        bsp=bsp,
                        state=state,
                        macd_early_warning_state=warning_state,
                        macd_prewatch_state=prewatch_state,
                        max_l0_segments=500,
                    ),
                    max_snapshots=49,
                )
            captured_hypotheses.update(current_hypotheses)
            previous_journal_count = journal_count
            previous_warning_journal_count = warning_journal_count
            previous_prewatch_journal_count = prewatch_journal_count
            maybe_restart_observers(prefix_count)
            checkpoint_runtime_states(prefix_count)
        review_snapshots = retain_terminal_review_snapshot(
            review_snapshots,
            build_review_snapshot(
                clock=clock,
                official=official,
                bsp=bsp,
                state=state,
                macd_early_warning_state=warning_state,
                macd_prewatch_state=prewatch_state,
                max_l0_segments=500,
            ),
            max_snapshots=50,
        )
        if causal_violations:
            raise RuntimeError(
                "causal prefix audit failed: "
                + json.dumps(causal_violations[:10], ensure_ascii=False)
            )
        if formal_bundle_failure is None:
            final_clock = {
                **clock,
                "as_of_bar_seq": int(clock["as_of_bar_seq"]) + 1,
                "as_of_bar_close_time": (
                    datetime.strptime(
                        str(clock["as_of_bar_close_time"]),
                        "%Y-%m-%d %H:%M:%S",
                    )
                    + timedelta(seconds=1)
                ).strftime("%Y-%m-%d %H:%M:%S"),
                "generation_seq": int(clock["generation_seq"]) + 1,
            }
            state = observer.reconcile_final(
                event_bundle=bsp,
                clock=final_clock,
            )
        else:
            # A blocked terminal prefix is already a continuity barrier.  Never
            # reconcile a stale earlier bundle across it or manufacture a
            # historical event at a synthetic post-gap clock.
            final_clock = dict(clock)
        final_observation_cutoff = str(
            dict(state.get("last_clock") or {}).get(
                "as_of_bar_close_time"
            )
            or clock["as_of_bar_close_time"]
        )
        final_checks, final_violations = audit_online_state_causality(
            state,
            as_of_bar_close_time=final_observation_cutoff,
        )
        causal_checks_run += final_checks
        causal_violations.extend(final_violations)
        (
            final_warning_checks,
            final_warning_violations,
        ) = audit_macd_early_warning_state_causality(
            warning_state,
            as_of_bar_close_time=str(clock["as_of_bar_close_time"]),
        )
        causal_checks_run += final_warning_checks
        causal_violations.extend(final_warning_violations)
        (
            final_prewatch_checks,
            final_prewatch_violations,
        ) = audit_macd_early_warning_state_causality(
            prewatch_state,
            as_of_bar_close_time=str(clock["as_of_bar_close_time"]),
        )
        causal_checks_run += final_prewatch_checks
        causal_violations.extend(final_prewatch_violations)
        if causal_violations:
            raise RuntimeError(
                "final causal audit failed: "
                + json.dumps(causal_violations[:10], ensure_ascii=False)
            )
        checkpoint_runtime_states(prefix_count, force=True)
    prefix_replay_elapsed_ms = round(
        (time.perf_counter() - prefix_loop_started_perf) * 1000.0,
        6,
    )
    prefix_replay_end_wall_time = datetime.now().astimezone().isoformat(
        timespec="milliseconds"
    )
    metadata = {
        "replay_entry_wall_time": replay_entry_wall_time,
        "prefix_replay_end_wall_time": prefix_replay_end_wall_time,
        "prefix_replay_elapsed_ms": prefix_replay_elapsed_ms,
        "symbol": args.symbol.upper(),
        "base_level": args.base_level.upper(),
        "replay_mode": replay_mode.value,
        "causal_status": (
            "NON_CAUSAL"
            if replay_mode is ReplayMode.FINAL_SEGMENT
            else "CAUSAL"
        ),
        "source_klines": str(args.klines.resolve()),
        "source_sha256": hashlib.sha256(args.klines.read_bytes()).hexdigest(),
        "source_kline_total": len(source_rows),
        "proven_closed_kline_total": proven_closed_total,
        **closure_metadata,
        **cutoff_metadata,
        "selected_window_bars": len(rows),
        "warmup_bars": warmup_count,
        "warmup_observation_count": 1 if observations else 0,
        "incremental_replayed_closed_bars": max(0, len(observations) - 1),
        "observation_count": len(observations),
        "seg_runner": str(runner),
        "l0_prefix_transport": "rust_streaming_jsonl_stdout",
        "macd_prefix_transport": "validated_incremental_in_place",
        "causal_checks_run": causal_checks_run,
        "future_function_violations": len(causal_violations),
        "restart_at_incremental_bar": restart_at,
        "restart_idempotency_verified": bool(
            restart_idempotency_verified
            and macd_warning_restart_idempotency_verified
            and prewatch_restart_idempotency_verified
        ),
        "formal_restart_idempotency_verified": (
            restart_idempotency_verified
        ),
        "macd_early_warning_restart_idempotency_verified": (
            macd_warning_restart_idempotency_verified
        ),
        "prewatch_restart_idempotency_verified": (
            prewatch_restart_idempotency_verified
        ),
        "runtime_state_checkpoint_every_prefixes": checkpoint_cadence,
        "runtime_state_persistence_mode": (
            "every_prefix"
            if persist_every_prefix
            else "periodic_checkpoint_plus_restart_and_final"
        ),
        "review_snapshot_count": len(review_snapshots),
        "full_evaluation_count": full_evaluation_count,
        "light_evaluation_count": light_evaluation_count,
        "non_causal_evaluation_count": non_causal_evaluation_count,
        "evaluation_reason_counts": dict(evaluation_reason_counts),
        "evaluation_elapsed_ms_by_path": {
            key: round(value, 6)
            for key, value in evaluation_elapsed_ms_by_path.items()
        },
        "final_bundle_ledger_fingerprint": bundle_ledger_fingerprint or "",
    }
    artifact_boundary_perf = time.perf_counter()
    artifact_boundary_wall_time = datetime.now().astimezone().isoformat(
        timespec="milliseconds"
    )
    metadata.update(
        {
            "artifact_boundary": "before_build_replay_report_and_write_online_artifacts",
            "artifact_boundary_wall_time": artifact_boundary_wall_time,
            "e2e_to_artifact_boundary_ms": round(
                (artifact_boundary_perf - replay_started_perf) * 1000.0,
                6,
            ),
        }
    )
    report = build_replay_report(
        state,
        metadata=metadata,
        observations=observations,
        macd_early_warning_state=warning_state,
        macd_prewatch_state=prewatch_state,
    )
    paths = write_online_artifacts(
        output_dir=args.output_dir,
        state=state,
        report=report,
        observations=observations,
        review_snapshots=review_snapshots,
        macd_early_warning_state=warning_state,
        macd_prewatch_state=prewatch_state,
        title=f"{args.symbol.upper()} {args.base_level.upper()} BSP 在线前缀人工审核",
    )
    return {"report": report, "paths": paths}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode",
        choices=("strict-bar", "causal-hybrid", "final-segment"),
        default="strict-bar",
        help=(
            "strict-bar is the golden per-closed-bar baseline; causal-hybrid "
            "skips only safe idle bundle builds; final-segment is a separate "
            "NON_CAUSAL historical audit"
        ),
    )
    parser.add_argument("--klines", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--symbol", default="XAUUSD")
    parser.add_argument("--base-level", default="1M")
    parser.add_argument("--warmup-bars", type=int, default=5000)
    parser.add_argument("--replay-bars", type=int, default=120)
    parser.add_argument(
        "--end-time",
        default="",
        help=(
            "inclusive market timestamp of the last proven closed source row; "
            "empty means the latest proven row"
        ),
    )
    parser.add_argument(
        "--restart-at",
        type=int,
        default=0,
        help="incremental replay bar at which the persisted observer is reconstructed; 0 uses halfway",
    )
    parser.add_argument(
        "--state-checkpoint-every",
        type=int,
        default=1,
        help=(
            "persist runtime state every N observed prefixes; 1 mirrors live "
            "per-prefix durability, larger values retain identical in-memory "
            "decisions and still force restart/final checkpoints"
        ),
    )
    parser.add_argument(
        "--seg-runner",
        type=Path,
        default=CORE / "target" / "release" / "seg_runner.exe",
    )
    return parser
