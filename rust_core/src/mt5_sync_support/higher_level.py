from __future__ import annotations

import json
import sys
import calendar
import hashlib
from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping, Sequence

HIGHER_LEVEL_ENGINES = ("legacy", "shadow", "sidepath")
AUTHORITATIVE_ENGINE_BY_MODE = {
    "legacy": "legacy",
    "shadow": "legacy",
    "sidepath": "sidepath_same_level",
}
SUPPORTED_LEVELS = ("L0", "L1", "L2", "L3", "L4")
SHADOW_OUTPUT_DIRNAME = "sidepath_shadow"
SIDEPATH_AUDIT_DIRNAME = "sidepath_audit"


def _canonical_revision(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _find_repo_root(start: Path | None = None) -> Path:
    current = (start or Path(__file__)).resolve()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        # ver8: delivery/ + rust_core/
        if (candidate / "rust_core").is_dir() and (candidate / "delivery").is_dir():
            if (candidate / "delivery" / "src").is_dir():
                return candidate
        # legacy ver7 markers
        if (candidate / "rust_core").is_dir() and (candidate / "ver5_delivery_layer").is_dir():
            return candidate
    raise RuntimeError(
        f"unable to locate repo root containing rust_core and delivery from {current}"
    )


def _resolve_ver5_src(repo_root: Path) -> Path:
    # ver8 flat delivery package
    delivery_src = repo_root / "delivery" / "src"
    if delivery_src.is_dir():
        return delivery_src
    # legacy nested release under ver5_delivery_layer
    delivery_root = repo_root / "ver5_delivery_layer"
    release_roots = sorted(
        path for path in delivery_root.glob("chan.py_ver5_release_*") if path.is_dir()
    )
    for release_root in release_roots:
        src = release_root / "src"
        if src.is_dir():
            return src
    raise RuntimeError(f"unable to locate delivery src under {repo_root}")


REPO_ROOT = _find_repo_root()
VER5_SRC = _resolve_ver5_src(REPO_ROOT)


def _prioritize_local_ver5_imports() -> None:
    """Keep the repository delivery package ahead of any installed namesake."""
    source = str(VER5_SRC)
    while source in sys.path:
        sys.path.remove(source)
    sys.path.insert(0, source)
    package_paths = {
        "chan_recursive_engine": VER5_SRC / "chan_recursive_engine",
        "chan_recursive_engine.pipeline": VER5_SRC / "chan_recursive_engine" / "pipeline",
    }
    for package_name, local_path in package_paths.items():
        package = sys.modules.get(package_name)
        search_path = getattr(package, "__path__", None)
        if search_path is None:
            continue
        local = str(local_path)
        while local in search_path:
            search_path.remove(local)
        search_path.insert(0, local)


_prioritize_local_ver5_imports()

from chan_recursive_engine.pipeline.same_level_delivery import (  # noqa: E402
    build_l0_to_l4_delivery,
    write_l0_to_l4_delivery,
)
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (  # noqa: E402
    validate_l0_to_l4_sidepath_bundle,
)
from chan_recursive_engine.pipeline.same_level_delivery import (  # noqa: E402
    build_authoritative_l0_to_l4_outcome,
)
from chan_recursive_engine.pipeline.same_level_recursive import (  # noqa: E402
    validate_same_level_state,
)
from chan_recursive_engine.pipeline.same_level_sidepath_job import (  # noqa: E402
    run_l0_to_l4_sidepath_job,
)

from chan_recursive_engine.pipeline.official_same_level_delivery import (  # noqa: E402
    OFFICIAL_ENGINE as SIDEPATH_OFFICIAL_ENGINE,
    prepare_official_same_level_bundle,
    publish_official_same_level_bundle as _publish_official_same_level_bundle,
)


def publish_official_same_level_bundle(
    bundle: Mapping[str, Any],
    *,
    output_dir: Path,
    stub: str,
    mt5_dir: Path,
    signal_payloads: Mapping[str, Any] | None = None,
) -> Mapping[str, Any]:
    return _publish_official_same_level_bundle(
        bundle,
        output_dir=output_dir,
        stub=stub,
        mt5_dir=mt5_dir,
        signal_payloads=signal_payloads,
    )


def resolve_higher_level_engine(value: object) -> str:
    engine = str(value or "").strip().lower()
    if engine not in HIGHER_LEVEL_ENGINES:
        allowed = "|".join(HIGHER_LEVEL_ENGINES)
        raise ValueError(f"higher_level_engine must be one of {allowed}, got: {value!r}")
    return engine


def build_sidepath_signal_payloads(
    bundle: Mapping[str, Any],
    *,
    symbol: str,
    base_level: str,
    klines: Sequence[Mapping[str, Any]] | None = None,
    first_class_anchor_ledger: Sequence[Mapping[str, Any]] | None = None,
    expire_minutes: int = 30,
    macd_rows: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build new official BSP events for local audit only."""
    kline_rows = [dict(row) for row in (klines or []) if isinstance(row, Mapping)]
    failures: dict[str, str] = {}
    contract_validation: dict[str, Any] = {
        "passed": False,
        "errors": ["official sidepath contract validation did not run"],
    }
    shared_macd_rows: Sequence[Mapping[str, Any]] | None = None
    if kline_rows:
        try:
            from chan_bsp.macd_input import resolve_prefix_macd_rows

            shared_macd_rows = resolve_prefix_macd_rows(kline_rows, macd_rows)
        except Exception as exc:
            failures["macd_context"] = f"{type(exc).__name__}: {exc}"
            shared_macd_rows = []
    try:
        from chan_bsp.bundle import build_official_bsp_event_bundle
        contract_validation = validate_l0_to_l4_sidepath_bundle(bundle)
        bsp_events = build_official_bsp_event_bundle(
            bundle=bundle,
            symbol=symbol,
            base_level=base_level,
            klines=kline_rows,
            expire_minutes=max(1, int(expire_minutes or 30)),
            contract_validation=contract_validation,
            first_class_anchor_ledger=list(first_class_anchor_ledger or []),
            macd_rows=shared_macd_rows,
        )
    except Exception as exc:  # structure publishing remains available
        failures["bsp_events"] = str(exc)
        bsp_events = {
            "schema_version": "chan_bsp_events_v1",
            "status": "unavailable",
            "reason": f"official_bsp_events_failed: {exc}",
            "events": [],
            "triggered_events": [],
        }
    if str(bsp_events.get("status") or "") != "ok":
        failures.setdefault("bsp_events", str(bsp_events.get("reason") or "official_bsp_events_unavailable"))
    return {
        "bsp_events": bsp_events,
        "signal_status": "ok" if not failures else "warning",
        "signal_failures": failures,
    }


def _observe_official_bsp_prefix(
    *,
    event_bundle: Mapping[str, Any],
    symbol: str,
    base_level: str,
    state_path: Path,
    klines: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Persist one causal closed-bar observation; never publish to MT5."""
    from chan_bsp.events import BSP_RULES_REVISION
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator
    from mt5_sync_support.closed_bars import kline_close_time, parse_kline_open_time

    observer = OnlineBspOrchestrator(
        symbol=symbol,
        base_level=base_level,
        state_path=state_path,
    )
    previous = observer.snapshot()
    rows = [dict(row) for row in klines if isinstance(row, Mapping)]
    if not rows:
        result = observer.invalidate_nonadvancing_observation(
            reason="no_proven_closed_kline",
            details={
                "event_bundle_snapshot_revision": str(
                    event_bundle.get("snapshot_revision") or ""
                )
            },
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = "no_proven_closed_kline"
        return result
    last_row = rows[-1]
    opened = parse_kline_open_time(
        last_row.get("time") or last_row.get("datetime") or last_row.get("timestamp")
    )
    closed = kline_close_time(last_row, base_level=base_level)
    bar_seq = int(calendar.timegm(opened.utctimetuple()))
    previous_clock = dict(previous.get("last_clock") or {})
    if previous_clock and bar_seq <= int(previous_clock.get("as_of_bar_seq") or -1):
        current_revision = str(event_bundle.get("snapshot_revision") or "")
        previous_revision = str(
            previous_clock.get("snapshot_revision") or ""
        )
        current_market = event_bundle.get("market_structure_snapshot")
        previous_market = previous.get("market_structure_snapshot")
        same_market_identity = bool(
            isinstance(current_market, Mapping)
            and isinstance(previous_market, Mapping)
            and str(current_market.get("snapshot_revision") or "")
            and str(current_market.get("snapshot_revision") or "")
            == str(previous_market.get("snapshot_revision") or "")
            and str(
                dict(current_market.get("as_of") or {}).get(
                    "source_structure_snapshot_revision"
                )
                or ""
            )
            == current_revision
            and str(
                dict(previous_market.get("as_of") or {}).get(
                    "source_structure_snapshot_revision"
                )
                or ""
            )
            == previous_revision
        )
        exact_duplicate = bool(
            current_revision
            and current_revision == previous_revision
            and (
                same_market_identity
                or (
                    current_market is None
                    and not previous_market
                )
            )
        )
        if exact_duplicate:
            result = deepcopy(previous)
            result["observation_status"] = "no_new_closed_bar"
            result["observation_reason"] = (
                "latest_proven_closed_bar_already_observed"
            )
            result["current_decision"] = {"emitted": False, "signal": None}
            return result
        result = observer.invalidate_nonadvancing_observation(
            reason="nonadvancing_official_snapshot_changed",
            details={
                "incoming_bar_seq": bar_seq,
                "last_bar_seq": int(
                    previous_clock.get("as_of_bar_seq") or -1
                ),
                "incoming_snapshot_revision": current_revision,
                "last_snapshot_revision": previous_revision,
                "market_snapshot_identity_equal": same_market_identity,
            },
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = (
            "nonadvancing_official_snapshot_changed"
        )
        return result
    clock = {
        "as_of_bar_seq": bar_seq,
        "as_of_bar_close_time": closed.strftime("%Y-%m-%d %H:%M:%S"),
        "generation_seq": int(previous_clock.get("generation_seq") or 0) + 1,
        "snapshot_revision": str(
            event_bundle.get("snapshot_revision")
            or _canonical_revision(
                {
                    "blocked_official_bsp_event_bundle": dict(event_bundle),
                    "as_of_bar_seq": bar_seq,
                }
            )
        ),
        "rules_revision": BSP_RULES_REVISION,
    }
    if str(event_bundle.get("status") or "") != "ok":
        blocked_reason = str(
            event_bundle.get("reason") or "official_bsp_event_bundle_not_ok"
        )
        result = observer.record_blocked_observation(
            clock=clock,
            reason=blocked_reason,
            details={
                "status": str(event_bundle.get("status") or ""),
                "reason": str(event_bundle.get("reason") or ""),
            },
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = "official_bsp_event_bundle_not_ok"
        return result
    previous_rules_revision = str(previous_clock.get("rules_revision") or "")
    rules_revision_changed = bool(
        previous_rules_revision
        and previous_rules_revision != BSP_RULES_REVISION
    )
    blocked_gap_recovery = bool(previous.get("pending_blocked_gap_recovery"))
    try:
        result = observer.observe(
            event_bundle=event_bundle,
            clock=clock,
            warmup=not bool(previous_clock) or rules_revision_changed,
        )
    except ValueError as exc:
        result = observer.record_blocked_observation(
            clock=clock,
            reason="official_bsp_observation_contract_failed",
            details={"error": str(exc)},
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = (
            f"official_bsp_observation_contract_failed: {exc}"
        )
        return result
    if not previous_clock:
        result["observation_status"] = "warmup"
        result["observation_reason"] = "initial_snapshot_never_publishes_old_events"
    elif rules_revision_changed:
        result["observation_status"] = "rule_upgrade_warmup"
        result["observation_reason"] = (
            "rules_revision_changed_old_setups_cancelled_new_snapshot_never_publishes"
        )
    elif blocked_gap_recovery:
        result["observation_status"] = "blocked_gap_recovery_warmup"
        result["observation_reason"] = (
            "previous_closed_prefix_was_blocked_recovery_never_publishes_old_events"
        )
    else:
        result["observation_status"] = "observed"
        result["observation_reason"] = "new_proven_closed_bar_observed"
    return result


def _observe_macd_early_warning_prefix(
    *,
    event_bundle: Mapping[str, Any],
    symbol: str,
    base_level: str,
    state_path: Path,
    formal_online_state: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]] = (),
    warning_lane: str = "watch",
) -> dict[str, Any]:
    """Persist the advisory MACD warning lane with the same closed-bar clock.

    The observer owns an independent state file and cannot write the formal
    BSP outbox or realtime first-class anchor ledger.
    """

    from chan_bsp.online.macd_early_warning import (
        MACD_EARLY_WARNING_RULES_REVISION,
        MACD_PREWATCH_WARNING_RULES_REVISION,
    )
    from chan_bsp.online.macd_early_warning_observer import (
        MacdEarlyWarningObserver,
        MacdPrewatchWarningObserver,
    )

    normalized_lane = str(warning_lane).strip().lower()
    if normalized_lane == "watch":
        observer_type = MacdEarlyWarningObserver
        warning_rules_revision = MACD_EARLY_WARNING_RULES_REVISION
        warning_diagnostics_key = "macd_early_warning_diagnostics"
        observed_reason = "macd_early_warning_prefix_observed"
    elif normalized_lane == "prewatch":
        observer_type = MacdPrewatchWarningObserver
        warning_rules_revision = MACD_PREWATCH_WARNING_RULES_REVISION
        warning_diagnostics_key = "macd_prewatch_warning_diagnostics"
        observed_reason = "macd_prewatch_warning_prefix_observed"
    else:
        raise ValueError(f"unsupported MACD warning lane: {warning_lane}")

    observer = observer_type(
        symbol=symbol,
        base_level=base_level,
        state_path=state_path,
    )
    previous = observer.snapshot()
    formal_clock = dict(formal_online_state.get("last_clock") or {})
    reconstructed_blocked_clock = False
    if not formal_clock:
        rows = [
            dict(row) for row in klines if isinstance(row, Mapping)
        ]
        if not rows:
            result = deepcopy(previous)
            result["observation_status"] = "blocked"
            result["observation_reason"] = (
                "formal_closed_bar_clock_unavailable_state_preserved"
            )
            result["current_advisory"] = {
                **dict(result.get("current_advisory") or {}),
                "alerted": False,
                "alert": None,
            }
            return result
        from mt5_sync_support.closed_bars import (
            kline_close_time,
            parse_kline_open_time,
        )

        last_row = rows[-1]
        opened = parse_kline_open_time(
            last_row.get("time")
            or last_row.get("datetime")
            or last_row.get("timestamp")
        )
        closed = kline_close_time(last_row, base_level=base_level)
        previous_warning_clock = dict(previous.get("last_clock") or {})
        formal_clock = {
            "as_of_bar_seq": int(
                calendar.timegm(opened.utctimetuple())
            ),
            "as_of_bar_close_time": closed.strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "generation_seq": int(
                previous_warning_clock.get("generation_seq") or 0
            )
            + 1,
            "snapshot_revision": str(
                event_bundle.get("snapshot_revision")
                or _canonical_revision(
                    {
                        "blocked_warning_event_bundle": dict(
                            event_bundle
                        ),
                        "closed_bar_time": closed.strftime(
                            "%Y-%m-%d %H:%M:%S"
                        ),
                    }
                )
            ),
            "rules_revision": (
                warning_rules_revision
            ),
        }
        reconstructed_blocked_clock = True
    warning_clock = {
        **formal_clock,
        "rules_revision": warning_rules_revision,
    }
    previous_clock = dict(previous.get("last_clock") or {})
    if previous_clock and int(warning_clock["as_of_bar_seq"]) <= int(
        previous_clock.get("as_of_bar_seq") or -1
    ):
        result = deepcopy(previous)
        result["observation_status"] = "no_new_closed_bar"
        result["observation_reason"] = (
            "latest_proven_closed_bar_already_observed"
        )
        result["current_advisory"] = {
            **dict(result.get("current_advisory") or {}),
            "alerted": False,
            "alert": None,
        }
        return result
    formal_status = str(
        formal_online_state.get("observation_status") or ""
    )
    warning_diagnostics = dict(
        event_bundle.get(warning_diagnostics_key) or {}
    )
    prospective_diagnostics = dict(
        event_bundle.get("prospective_tail_diagnostics") or {}
    )
    upstream_warning_unavailable = bool(
        str(warning_diagnostics.get("status") or "") != "ok"
        or str(prospective_diagnostics.get("status") or "") != "ok"
    )
    if (
        str(event_bundle.get("status") or "") != "ok"
        or formal_status == "blocked"
        or upstream_warning_unavailable
        or reconstructed_blocked_clock
    ):
        blocked_reason = (
            str(event_bundle.get("reason") or "")
            or str(warning_diagnostics.get("reason") or "")
            or str(prospective_diagnostics.get("reason") or "")
            or str(formal_online_state.get("observation_reason") or "")
            or (
                "formal_closed_bar_clock_reconstructed_as_blocked_gap"
                if reconstructed_blocked_clock
                else "formal_or_warning_observation_blocked"
            )
        )
        result = observer.record_blocked_observation(
            clock=warning_clock,
            reason=blocked_reason,
            details={
                "formal_observation_status": formal_status,
                "formal_observation_reason": str(
                    formal_online_state.get("observation_reason") or ""
                ),
                "macd_early_warning_diagnostics": warning_diagnostics,
                "warning_lane": normalized_lane,
                "prospective_tail_diagnostics": prospective_diagnostics,
            },
        )
        result["observation_status"] = "blocked"
        result["observation_reason"] = blocked_reason
        return result
    warmup = bool(
        not previous_clock
        or previous.get("pending_blocked_gap_recovery") is True
        or formal_status
        in {
            "warmup",
            "rule_upgrade_warmup",
            "blocked_gap_recovery_warmup",
        }
    )
    result = observer.observe(
        event_bundle=event_bundle,
        clock=warning_clock,
        warmup=warmup,
    )
    if previous.get("pending_blocked_gap_recovery") is True:
        result["observation_status"] = "blocked_gap_recovery_warmup"
        result["observation_reason"] = (
            "warning_gap_recovery_never_alerts_existing_prediction"
        )
    else:
        result["observation_status"] = "warmup" if warmup else "observed"
        result["observation_reason"] = (
            "initial_or_formal_recovery_warning_warmup"
            if warmup
            else observed_reason
        )
    return result


def _observe_macd_prewatch_prefix(
    *,
    event_bundle: Mapping[str, Any],
    symbol: str,
    base_level: str,
    state_path: Path,
    formal_online_state: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    return _observe_macd_early_warning_prefix(
        event_bundle=event_bundle,
        symbol=symbol,
        base_level=base_level,
        state_path=state_path,
        formal_online_state=formal_online_state,
        klines=klines,
        warning_lane="prewatch",
    )


def _authoritative_engine(mode: str) -> str:
    return AUTHORITATIVE_ENGINE_BY_MODE[resolve_higher_level_engine(mode)]


def _empty_counts() -> dict[str, int]:
    return {level: 0 for level in SUPPORTED_LEVELS}


def _counts_from_bundle(bundle: Mapping[str, Any] | None) -> dict[str, int]:
    counts = _empty_counts()
    if not isinstance(bundle, Mapping):
        return counts
    levels = bundle.get("levels") or {}
    if not isinstance(levels, Mapping):
        return counts
    for level in SUPPORTED_LEVELS:
        payload = levels.get(level) or {}
        if not isinstance(payload, Mapping):
            continue
        segments = payload.get("segments")
        if isinstance(segments, list):
            counts[level] = len(segments)
        else:
            counts[level] = int(payload.get("segment_count") or 0)
    return counts


def _counts_from_manifest(manifest: Mapping[str, Any] | None, *, l0_count: int = 0) -> dict[str, int]:
    counts = _empty_counts()
    if not isinstance(manifest, Mapping):
        counts["L0"] = int(l0_count or 0)
        return counts
    counts["L0"] = int(manifest.get("input_segment_count") or l0_count or 0)
    for run in manifest.get("level_runs") or []:
        if not isinstance(run, Mapping):
            continue
        next_level = str(run.get("next_level") or "").upper()
        if next_level in counts:
            counts[next_level] = int(run.get("output_segment_count") or 0)
    return counts


def _load_bundle(output_dir: Path, stub: str) -> dict[str, Any] | None:
    path = output_dir / f"{stub}_L0_to_L4_sidepath_full.json"
    if not path.is_file():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, dict) else None


def _load_sidepath_state(output_dir: Path, stub: str) -> dict[str, Any] | None:
    path = output_dir / f"{stub}_L0_to_L4_sidepath_state.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _authoritative_same_level_outcome(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    base_level: str,
    previous_state: Mapping[str, Any] | None,
    force_full: bool,
) -> dict[str, Any]:
    """Production bridge to the shared ver5 authoritative recursive entry."""
    return build_authoritative_l0_to_l4_outcome(
        l0_segments,
        symbol=symbol,
        base_level=base_level,
        previous_state=previous_state,
        force_full=force_full,
        # Preserve higher_level's established monkeypatch/embedding seam.
        builder=build_l0_to_l4_delivery,
    )


def _normalize_published_paths(value: Any) -> dict[str, str]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return {str(key): str(path) for key, path in value.items()}
    if isinstance(value, (str, Path)):
        path = Path(value)
        return {path.name: str(path)}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        published: dict[str, str] = {}
        for item in value:
            path = Path(str(item))
            published[path.name] = str(path)
        return published
    raise TypeError(f"unsupported published_paths payload: {type(value).__name__}")


def _quality_gate(manifest: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(manifest, Mapping):
        return {}
    gate = manifest.get("quality_gate") or {}
    return dict(gate) if isinstance(gate, Mapping) else {}


def _select_market_structure_snapshot_for_export(
    *,
    online_state: Mapping[str, Any],
    event_bundle: Mapping[str, Any],
    symbol: str,
    base_level: str,
) -> dict[str, Any]:
    """Export only a snapshot bound to the current official event bundle."""
    from chan_bsp.market_structure_snapshot import (
        build_blocked_structure_snapshot,
    )

    bundle_revision = str(event_bundle.get("snapshot_revision") or "")
    online_raw = online_state.get("market_structure_snapshot")
    if (
        not bundle_revision
        and isinstance(online_raw, Mapping)
        and str(online_raw.get("status") or "") == "blocked"
    ):
        # A malformed legacy/mock bundle has no revision to bind against.
        # Preserve only the observer's already-blocked result; never an
        # apparently current analytical snapshot.
        return deepcopy(dict(online_raw))
    bundle_raw = event_bundle.get("market_structure_snapshot")

    def bound(raw: Any) -> dict[str, Any] | None:
        if not isinstance(raw, Mapping):
            return None
        candidate = dict(raw)
        as_of = candidate.get("as_of")
        if (
            not isinstance(as_of, Mapping)
            or not bundle_revision
            or str(
                as_of.get("source_structure_snapshot_revision") or ""
            )
            != bundle_revision
        ):
            return None
        return candidate

    online_candidate = bound(online_raw)
    bundle_candidate = bound(bundle_raw)
    online_is_blocked = bool(
        str(online_state.get("observation_status") or "") == "blocked"
        or (
            isinstance(online_raw, Mapping)
            and str(online_raw.get("status") or "") == "blocked"
        )
    )
    if not online_is_blocked and bundle_candidate is not None:
        if online_candidate is not None:
            online_as_of = dict(online_candidate.get("as_of") or {})
            bundle_as_of = dict(bundle_candidate.get("as_of") or {})
            if (
                str(online_candidate.get("snapshot_revision") or "")
                and str(online_candidate.get("snapshot_revision") or "")
                == str(bundle_candidate.get("snapshot_revision") or "")
                and str(online_as_of.get("bar_close_time") or "")
                == str(bundle_as_of.get("bar_close_time") or "")
            ):
                return deepcopy(online_candidate)
        # The current bundle is authoritative when its market snapshot has
        # advanced on price/time without changing levels+centers.
        return deepcopy(bundle_candidate)
    if not online_is_blocked and online_candidate is not None:
        return deepcopy(online_candidate)
    clock = deepcopy(dict(online_state.get("last_clock") or {}))
    clock["snapshot_revision"] = bundle_revision
    return build_blocked_structure_snapshot(
        symbol=symbol,
        base_level=base_level,
        clock=clock,
        reason="market_structure_snapshot_current_bundle_binding_missing",
        details={
            "observation_status": str(
                online_state.get("observation_status") or ""
            ),
            "observation_reason": str(
                online_state.get("observation_reason") or ""
            ),
            "event_bundle_snapshot_revision": bundle_revision,
        },
    )


def run_sidepath_high_level(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    base_level: str,
    stub: str,
    symbol_dir: Path | str,
    mt5_dir: Path | str,
    mode: object,
    klines: Sequence[Mapping[str, Any]] | None = None,
    bsp_expire_minutes: int = 30,
    update_mode: str | None = None,
    force_full: bool = False,
) -> dict[str, Any]:
    engine = resolve_higher_level_engine(mode)
    authoritative = _authoritative_engine(engine)
    symbol_dir = Path(symbol_dir)
    mt5_dir = Path(mt5_dir)

    if engine == "legacy":
        return {
            "engine": engine,
            "status": "disabled",
            "authoritative": authoritative,
            "counts": _empty_counts(),
            "manifest_path": "",
            "quality_gate": {},
            "published_paths": {},
            "signal_status": "disabled",
            "signal_failures": {},
        }

    if engine == "shadow":
        output_dir = symbol_dir / SHADOW_OUTPUT_DIRNAME
        result = run_l0_to_l4_sidepath_job(
            l0_segments,
            symbol=symbol,
            base_level=base_level,
            stub=stub,
            output_dir=output_dir,
            mt5_shadow_dir=None,
            mt5_publish_dir=None,
        )
        published_paths = _normalize_published_paths(result.get("mt5_published_paths"))
        if published_paths:
            raise RuntimeError("shadow mode must not publish official MT5 files")
        manifest = result.get("manifest") if isinstance(result, Mapping) else {}
        bundle = _load_bundle(output_dir, stub)
        counts = _counts_from_bundle(bundle) if bundle else _counts_from_manifest(manifest, l0_count=len(l0_segments))
        manifest_path = (
            Path((result.get("paths") or {}).get("manifest"))
            if isinstance(result, Mapping) and isinstance(result.get("paths"), Mapping) and (result.get("paths") or {}).get("manifest")
            else output_dir / f"{stub}_L0_to_L4_sidepath_manifest.json"
        )
        return {
            "engine": engine,
            "status": str(result.get("status") or "complete"),
            "authoritative": authoritative,
            "counts": counts,
            "manifest_path": str(manifest_path),
            "quality_gate": _quality_gate(manifest),
            "published_paths": {},
            "signal_status": "shadow_audit_only",
            "signal_failures": {},
        }

    state_path = symbol_dir / f"{stub}_L0_to_L4_sidepath_state.json"
    previous_state = _load_sidepath_state(symbol_dir, stub)
    outcome = _authoritative_same_level_outcome(
        l0_segments,
        symbol=symbol,
        base_level=base_level,
        previous_state=previous_state,
        force_full=bool(force_full or str(update_mode or "").lower() in {"full", "forced_full", "forced_full_recompute"}),
    )
    update_mode_value = str(outcome.get("update_mode") or update_mode or "full_recompute")
    requires_full_audit = bool(outcome.get("requires_full_audit"))
    bundle = prepare_official_same_level_bundle(outcome["bundle"])
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    if not bool(validation.get("passed")):
        errors = "; ".join(str(item) for item in (validation.get("errors") or [])[:10])
        if klines:
            blocked_bundle = {
                "schema_version": "chan_bsp_events_v1",
                "status": "unavailable",
                "reason": "official_sidepath_contract_validation_failed",
                "official_engine": "sidepath_same_level",
                "input_validation": deepcopy(dict(validation)),
                "symbol": str(symbol).strip().upper(),
                "base_level": str(base_level).strip().upper(),
                "snapshot_revision": _canonical_revision(
                    {
                        "official_bundle": bundle,
                        "contract_validation": validation,
                    }
                ),
                "events": [],
                "prospective_tail_setups": [],
            }
            blocked_online_state = _observe_official_bsp_prefix(
                event_bundle=blocked_bundle,
                symbol=symbol,
                base_level=base_level,
                state_path=symbol_dir / f"{stub}_bsp_online_state.json",
                klines=list(klines),
            )
            _observe_macd_early_warning_prefix(
                event_bundle=blocked_bundle,
                symbol=symbol,
                base_level=base_level,
                state_path=(
                    symbol_dir
                    / f"{stub}_bsp_macd_early_warning_state.json"
                ),
                formal_online_state=blocked_online_state,
                klines=list(klines),
            )
        raise RuntimeError(f"sidepath contract validation failed: {errors or 'unknown validation error'}")

    audit_dir = symbol_dir / SIDEPATH_AUDIT_DIRNAME
    if requires_full_audit:
        # Historical callable shape remains available to test/embedding
        # adapters; production writer supports the explicit no-full mode.
        written_paths = write_l0_to_l4_delivery(bundle, output_dir=audit_dir, stub=stub)
    else:
        written_paths = write_l0_to_l4_delivery(
            bundle,
            output_dir=audit_dir,
            stub=stub,
            write_full=False,
        )
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    online_state_path = symbol_dir / f"{stub}_bsp_online_state.json"
    observer = OnlineBspOrchestrator(
        symbol=symbol,
        base_level=base_level,
        state_path=online_state_path,
    )
    prior_anchor_ledger = [
        dict(row)
        for row in (
            observer.snapshot().get("realtime_first_class_anchor_ledger") or []
        )
        if isinstance(row, Mapping)
    ]
    signal_bundle = build_sidepath_signal_payloads(
        bundle,
        symbol=symbol,
        base_level=base_level,
        klines=klines,
        first_class_anchor_ledger=prior_anchor_ledger,
        expire_minutes=bsp_expire_minutes,
    )
    try:
        online_state = _observe_official_bsp_prefix(
            event_bundle=signal_bundle["bsp_events"],
            symbol=symbol,
            base_level=base_level,
            state_path=online_state_path,
            klines=list(klines or []),
        )
    except Exception as exc:
        signal_bundle.setdefault("signal_failures", {})["online_observer"] = str(exc)
        signal_bundle["signal_status"] = "warning"
        from chan_bsp.market_structure_snapshot import (
            build_blocked_structure_snapshot,
        )

        online_state = {
            "schema_version": "chan_bsp_online_state_v1",
            "scope": {"symbol": str(symbol).upper(), "base_level": str(base_level).upper()},
            "observation_status": "blocked",
            "observation_reason": f"online_observer_failed: {exc}",
            "current_decision": {"emitted": False, "signal": None},
            "market_structure_snapshot": (
                build_blocked_structure_snapshot(
                    symbol=symbol,
                    base_level=base_level,
                    clock={},
                    reason="online_observer_failed",
                    details={
                        "error": f"{type(exc).__name__}: {exc}",
                    },
                )
            ),
            "open_setups": [],
            "signal_journal": [],
            "outbox": [],
            "historical_annotations": [],
            "realtime_first_class_anchor_ledger": prior_anchor_ledger,
        }
    macd_early_warning_state_path = (
        symbol_dir / f"{stub}_bsp_macd_early_warning_state.json"
    )
    if "macd_early_warning_observations" in signal_bundle["bsp_events"]:
        try:
            macd_early_warning_state = _observe_macd_early_warning_prefix(
                event_bundle=signal_bundle["bsp_events"],
                symbol=symbol,
                base_level=base_level,
                state_path=macd_early_warning_state_path,
                formal_online_state=online_state,
                klines=list(klines or []),
            )
        except Exception as exc:
            signal_bundle.setdefault("signal_failures", {})[
                "macd_early_warning_observer"
            ] = str(exc)
            signal_bundle["signal_status"] = "warning"
            macd_early_warning_state = {
                "schema_version": (
                    "chan_bsp_macd_early_warning_state_v1"
                ),
                "scope": {
                    "symbol": str(symbol).upper(),
                    "base_level": str(base_level).upper(),
                },
                "observation_status": "blocked",
                "observation_reason": (
                    "macd_early_warning_observer_failed: "
                    f"{type(exc).__name__}: {exc}"
                ),
                "last_clock": {},
                "open_predictions": [],
                "journal": [],
                "alerts": [],
                "current_advisory": {
                    "alerted": False,
                    "alert": None,
                    "visible_prediction_ids": [],
                },
            }
    else:
        macd_early_warning_state = {
            "schema_version": "chan_bsp_macd_early_warning_state_v1",
            "scope": {
                "symbol": str(symbol).upper(),
                "base_level": str(base_level).upper(),
            },
            "observation_status": "not_requested",
            "observation_reason": (
                "event_bundle_has_no_macd_early_warning_lane"
            ),
            "last_clock": {},
            "open_predictions": [],
            "journal": [],
            "alerts": [],
            "current_advisory": {
                "alerted": False,
                "alert": None,
                "visible_prediction_ids": [],
            },
        }
    macd_prewatch_state_path = (
        symbol_dir / f"{stub}_bsp_prewatch_state.json"
    )
    macd_prewatch_state_needs_write = False
    if "macd_prewatch_warning_observations" in signal_bundle["bsp_events"]:
        try:
            macd_prewatch_state = _observe_macd_prewatch_prefix(
                event_bundle=signal_bundle["bsp_events"],
                symbol=symbol,
                base_level=base_level,
                state_path=macd_prewatch_state_path,
                formal_online_state=online_state,
                klines=list(klines or []),
            )
        except Exception as exc:
            signal_bundle.setdefault("signal_failures", {})[
                "macd_prewatch_observer"
            ] = str(exc)
            signal_bundle["signal_status"] = "warning"
            macd_prewatch_state = {
                "schema_version": (
                    "chan_bsp_macd_prewatch_warning_state_v1"
                ),
                "scope": {
                    "symbol": str(symbol).upper(),
                    "base_level": str(base_level).upper(),
                },
                "observation_status": "blocked",
                "observation_reason": (
                    "macd_prewatch_observer_failed: "
                    f"{type(exc).__name__}: {exc}"
                ),
                "last_clock": {},
                "open_predictions": [],
                "journal": [],
                "alerts": [],
                "current_advisory": {
                    "alerted": False,
                    "alert": None,
                    "visible_prediction_ids": [],
                },
            }
            macd_prewatch_state_needs_write = True
    else:
        macd_prewatch_state = {
            "schema_version": "chan_bsp_macd_prewatch_warning_state_v1",
            "scope": {
                "symbol": str(symbol).upper(),
                "base_level": str(base_level).upper(),
            },
            "observation_status": "not_requested",
            "observation_reason": (
                "event_bundle_has_no_macd_prewatch_warning_lane"
            ),
            "last_clock": {},
            "open_predictions": [],
            "journal": [],
            "alerts": [],
            "current_advisory": {
                "alerted": False,
                "alert": None,
                "visible_prediction_ids": [],
            },
        }
        macd_prewatch_state_needs_write = True
    signal_payloads = {"bsp_events": signal_bundle["bsp_events"]}
    publication = publish_official_same_level_bundle(
        bundle,
        output_dir=symbol_dir,
        stub=stub,
        mt5_dir=mt5_dir,
        signal_payloads=signal_payloads,
    )
    from chan_bsp.online.journal import atomic_write_state

    # The compact recursive state is the formal next-cycle commit record.  It
    # is intentionally written only after local and MT5 publication returned
    # successfully; a failed publisher therefore cannot advance the cursor.
    atomic_write_state(state_path, outcome["next_state"])

    if macd_prewatch_state_needs_write:
        atomic_write_state(macd_prewatch_state_path, macd_prewatch_state)

    market_structure_snapshot = (
        _select_market_structure_snapshot_for_export(
            online_state=online_state,
            event_bundle=signal_bundle["bsp_events"],
            symbol=symbol,
            base_level=base_level,
        )
    )
    market_structure_snapshot_path = (
        symbol_dir / f"{stub}_market_structure_snapshot.json"
    )
    atomic_write_state(
        market_structure_snapshot_path,
        market_structure_snapshot,
    )
    published_paths = {
        **{
            f"local:{key}": str(path)
            for key, path in dict(publication.get("published_paths") or {}).items()
        },
        **{
            f"mt5:{key}": str(path)
            for key, path in dict(publication.get("mt5_published_paths") or {}).items()
        },
        "local:market_structure_snapshot": str(
            market_structure_snapshot_path
        ),
    }
    manifest = bundle.get("manifest") if isinstance(bundle, Mapping) else {}
    return {
        "engine": engine,
        "status": "published",
        "authoritative": authoritative,
        "counts": _counts_from_bundle(bundle),
        "manifest_path": str(written_paths["manifest"]),
        "quality_gate": _quality_gate(manifest),
        "published_paths": published_paths,
        "signal_status": str(signal_bundle.get("signal_status") or "ok"),
        "signal_failures": dict(signal_bundle.get("signal_failures") or {}),
        "update_mode": update_mode_value,
        "requires_full_audit": requires_full_audit,
        "incremental_diagnostics": dict(outcome.get("diagnostics") or {}),
        "state_path": str(state_path),
        "state_revision": str((outcome.get("next_state") or {}).get("revision") or ""),
        "online_state_path": str(online_state_path),
        "online_state": online_state,
        "market_structure_snapshot_path": str(
            market_structure_snapshot_path
        ),
        "macd_early_warning_state_path": str(
            macd_early_warning_state_path
        ),
        "macd_early_warning_state": macd_early_warning_state,
        "macd_prewatch_state_path": str(macd_prewatch_state_path),
        "macd_prewatch_state": macd_prewatch_state,
        "signal_payloads": signal_payloads,
    }


__all__ = [
    "AUTHORITATIVE_ENGINE_BY_MODE",
    "HIGHER_LEVEL_ENGINES",
    "REPO_ROOT",
    "SIDEPATH_AUDIT_DIRNAME",
    "SHADOW_OUTPUT_DIRNAME",
    "SUPPORTED_LEVELS",
    "VER5_SRC",
    "build_sidepath_signal_payloads",
    "publish_official_same_level_bundle",
    "resolve_higher_level_engine",
    "run_sidepath_high_level",
]
