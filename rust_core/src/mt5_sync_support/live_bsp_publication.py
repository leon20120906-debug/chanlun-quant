"""Turn one proven closed MT5 prefix into a non-executable live display."""
from __future__ import annotations

import hashlib
import json
from bisect import bisect_left
from pathlib import Path
from functools import lru_cache
from typing import Any, Mapping, Sequence

from chan_bsp import live_generator
from chan_bsp.live_generator.common import RULES_REVISION, as_float, fixed_origin_observation, parse_dt
from chan_bsp.live_generator.expectations import _has_first_anchor
from chan_bsp.live_generator.journal import _tracking_stage
from chan_bsp.live_generator.second_structure import projection_window
from mt5_sync_support.closed_bars import kline_close_time, parse_kline_open_time, period_delta
from mt5_sync_support.fractal_publication import ANALYSIS_PATH, build_fractal_bsp_display


@lru_cache(maxsize=1)
def live_signal_revision() -> str:
    """Bind the producer, display contract and generator sources to receipts."""
    root = Path(live_generator.__file__).resolve().parent
    paths = sorted(root.glob("*.py")) + [Path(__file__), Path(__file__).with_name("fractal_publication.py")]
    digest = hashlib.sha256()
    from chan_recursive_engine._release import R4F_ENABLED
    if R4F_ENABLED:
        from chan_recursive_engine.production_api import mt5_sidepath_algorithm_revision
        digest.update(mt5_sidepath_algorithm_revision().encode("ascii"))
    for path in paths:
        digest.update(path.name.encode("utf-8") + b"\0")
        digest.update(path.read_bytes())
    return "sha256:" + digest.hexdigest()



def _detached_right_edge(
    bundle: Mapping[str, Any], *, first_anchors: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Detach the bounded view from the official publication proof object."""
    bounds = {"L0": (64, 8), "L1": (24, 10), "L2": (16, 8), "L3": (12, 6)}
    # The compact display cap must not truncate a current parent or the
    # evidence of a saved first. Locate only those source intervals by time.
    starts = {}
    for level, parent, field in (("L0", "L1", "leg_start"), ("L1", "L2", "parent_start")):
        dates = [parse_dt(a.get(field)) for a in (first_anchors or {}).values()
                 if isinstance(a, Mapping) and a.get("proof_sha256")]
        for channel in ("levels", "mt5_segments_by_level"):
            parent_data = (bundle.get(channel) or {}).get(parent) or {}
            preview = parent_data.get("preview_segments") or []
            if preview:
                dates.append(parse_dt(preview[0].get("t1")))
        starts[level] = min((v for v in dates if v is not None), default=None)

    def tail(rows, field, level, count):
        left = max(0, len(rows) - count)
        since = starts.get(level)
        if left and since and field in ("segments", "watch_segments"):
            left = bisect_left(rows, since, hi=left, key=lambda r: parse_dt(r.get("t1")))
        return rows[left:]
    view: dict[str, Any] = {}
    for key in ("levels", "mt5_segments_by_level", "centers_by_level",
                "watch_centers_by_level", "mt5_centers_by_level"):
        source = bundle.get(key)
        if not isinstance(source, Mapping):
            continue
        selected = {}
        for level, (seg_count, center_count) in bounds.items():
            value = source.get(level)
            if isinstance(value, (list, tuple)):
                selected[level] = value[-center_count:]
            elif isinstance(value, Mapping):
                selected[level] = {
                    field: tail(value[field], field, level, seg_count if "segments" in field else center_count)
                    for field in ("segments", "preview_segments", "watch_segments", "centers", "preview_centers")
                    if isinstance(value.get(field), (list, tuple))
                }
                if key == "levels" and level in ("L0", "L1") and fixed_origin_observation(value):
                    selected[level]["fixed_origin_observation"] = True
                if key == "levels" and level == "L1" and value.get("r4f_center_observation"):
                    selected[level]["r4f_center_observation"] = value["r4f_center_observation"]
                if first_anchors and key == "levels" and level == "L0":
                    view["_return_projection"] = projection_window(value)
        view[key] = selected
    return json.loads(json.dumps(view, ensure_ascii=False))

def _opened(bar: Mapping[str, Any]):
    return parse_kline_open_time(bar.get("time") or bar.get("datetime"))


def _prices(bar: Mapping[str, Any]) -> tuple[float, ...] | None:
    values = tuple(as_float(bar.get(k)) for k in ("open", "high", "low", "close"))
    if None in values:
        return None
    opened, high, low, close = values
    return values if low <= min(opened, close) <= max(opened, close) <= high else None


def _closed_interval(
    prior: Mapping[str, Any], bars: Sequence[Mapping[str, Any]], base_level: str,
) -> str:
    """Prove the actual closed bars between two polls, without replaying signals."""
    previous = prior.get("last_bar_open")
    if not previous:
        return "initial"
    start, end = parse_kline_open_time(previous), _opened(bars[-1])
    step = period_delta(base_level)
    if start > end:
        raise ValueError("closed_bar_clock_regressed")
    # Production supplies sorted, proven closed quotes. A compact adapter may
    # only supply the next bar, but can never establish a multi-bar bridge that way.
    first = bisect_left(bars, start, key=_opened)
    cursor = start
    if _opened(bars[first]) != start:
        if end - start != step or first != 0:
            return "gap"
        cursor = end
    elif prior.get("last_bar_prices") is not None:
        if tuple(prior["last_bar_prices"]) != _prices(bars[first]):
            return "revised"
    for i in range(first, len(bars)):
        row = bars[i]
        if _opened(row) != cursor or _prices(row) is None:
            return "gap"
        cursor += step
    if start == end:
        return "same_bar"
    return "adjacent" if end - start == step else "complete_interval"


def _first_context(
    prior: Mapping[str, Any], bars: Sequence[Mapping[str, Any]], base_level: str,
    interval: str, *, allow_alerts: bool, has_native: bool,
) -> tuple[Mapping[str, Any], Mapping[str, Any] | None]:
    """An unverified gap can pause an original proof, never authorize a return."""
    if not allow_alerts or interval in {"initial", "revised"}:
        return {}, None
    pending = prior.get("suspended_first")
    if pending:
        bridge = _closed_interval(pending, bars, base_level)
        if bridge == "revised":
            return {}, None
        if not has_native or bridge not in ("adjacent", "complete_interval") or interval == "gap":
            return {}, pending
        return pending, None
    if not prior.get("native_ready"):
        return {}, None
    if not has_native or interval == "gap":
        if any(a.get("proof_sha256") for a in (prior.get("first_anchors") or {}).values()):
            return {}, {k: prior.get(k) for k in (
                "first_anchors", "second_class_tracking", "last_bar_open", "last_bar_prices")}
        return {}, None
    return prior, None


_SECOND_BY_FIRST = {"1B": ("2B", "2B+3B"), "1S": ("2S", "2S+3S")}
_SECOND_PHASE = {
    "WAIT_STRUCTURE": "DEPARTURE",
    "WATCH_ZONE": "FIRST_RETURN",
    "DIVERGENCE_WARNING": "FIRST_RETURN",
    "TRIGGERED": "CONFIRMED",
    "INVALIDATED": "INVALIDATED",
}


def _anchor_identity(anchor: Mapping[str, Any]) -> str:
    # Repeated confirmation of the same pivot must not restart its first-return clock.
    values = [anchor.get(key) for key in (
        "source", "leg_start", "leg_end", "direction", "start_price", "price",
    )]
    raw = json.dumps(values, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _current_expectations(snapshot: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    dimension = snapshot.get("dimension_2_bsp_expectation") or {}
    rows = [dimension.get("primary"), *(dimension.get("secondary") or [])]
    return [row for row in rows if isinstance(row, Mapping)]


def _prune_finished_firsts(
    anchors: Mapping[str, Any], tracking: Mapping[str, Any], *, current_open: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Retire a completed first only when the next closed bar starts.

    Keeping it through same-bar re-evaluation makes the published formal second
    stable. It is removed before the following bar can start another attempt.
    """
    kept_anchors = dict(anchors)
    kept_tracking = {
        code: dict(value) for code, value in tracking.items()
        if code in _SECOND_BY_FIRST and isinstance(value, Mapping)
    }
    now = parse_kline_open_time(current_open)
    for code, value in list(kept_tracking.items()):
        retire_after = value.get("retire_after_bar")
        if retire_after and parse_kline_open_time(retire_after) < now:
            kept_tracking.pop(code, None)
            kept_anchors.pop(code, None)
    return kept_anchors, kept_tracking


def _advance_second_tracking(
    snapshot: Mapping[str, Any], *, prior_tracking: Mapping[str, Any],
    anchors: Mapping[str, Any], current_open: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Describe the one eligible return without creating any BSP permission."""
    tracked = {
        code: dict(value) for code, value in prior_tracking.items()
        if code in _SECOND_BY_FIRST and isinstance(value, Mapping)
    }
    managed = dict(anchors)
    expectations = _current_expectations(snapshot)
    as_of = str(snapshot.get("as_of_time") or "")
    scope = (snapshot.get("dimension_1_trend_state") or {}).get("l1") or {}
    recent = list(scope.get("recent_confirmed_segments") or [])[-2:]
    if scope.get("active_tail"):
        recent.append(scope["active_tail"])
    for first, second_codes in _SECOND_BY_FIRST.items():
        anchor = managed.get(first)
        if not isinstance(anchor, Mapping):
            tracked.pop(first, None)
            continue
        identity = _anchor_identity(anchor)
        previous = tracked.get(first) or {}
        if previous.get("anchor_identity") != identity:
            previous = {
                "first_code": first, "second_codes": list(second_codes),
                "anchor_identity": identity, "first_observed_at": anchor.get("observed_at"),
                "first_price": anchor.get("price"), "phase": "FIRST_CONFIRMED",
            }
        previous["updated_at"] = as_of
        candidates = [
            row for row in expectations
            if str(row.get("bsp_type") or "") in second_codes
        ]
        if candidates:
            # A merged second/third has precedence, then the most advanced stage.
            rank = {"TRIGGERED": 5, "DIVERGENCE_WARNING": 4, "WATCH_ZONE": 3,
                    "WAIT_STRUCTURE": 2, "INVALIDATED": 1}
            candidate = max(
                candidates,
                key=lambda row: (
                    "+" in str(row.get("bsp_type") or ""),
                    rank.get(str(row.get("stage") or ""), 0),
                ),
            )
            # A touch or small breach is only a double-bottom/top observation.
            # It ends the formal second even though its display stage is WAIT_STRUCTURE.
            stage = _tracking_stage(candidate)
            phase = _SECOND_PHASE.get(stage)
            evidence = candidate.get("anchor_evidence") or {}
            second = evidence.get("second") or evidence
            if second.get("return_unverified"):
                phase = "RETURN_UNVERIFIED"
            if second.get("first_return"):
                proof = second["first_return"]
                previous["return_origin"] = {
                    key: proof[key] for key in ("departure_end", "departure_price", "first_root")
                }
            if phase == "CONFIRMED" and candidate is not expectations[0]:
                phase = "FIRST_RETURN"
            if phase:
                previous.update(
                    phase=phase, second_code=str(candidate.get("bsp_type") or ""),
                    second_stage=stage, updated_at=as_of,
                )
                if phase == "INVALIDATED":
                    previous["retire_after_bar"] = current_open
        else:
            matching_first = any(
                row.get("bsp_type") == first and row.get("stage") == "TRIGGERED"
                for row in expectations
            )
            still_present = any(_has_first_anchor({first: anchor}, leg, first, as_of) for leg in recent)
            if anchor.get("proof_sha256") and not scope.get("active_tail"):
                # The preceding parent may have settled and the departure may
                # be confirmed one poll before its first return is visible.
                still_present = True
            expired = bool(recent and not still_present)
            if not matching_first and (expired or (
                    previous.get("phase") in {"DEPARTURE", "FIRST_RETURN", "CONFIRMED"}
                    and (not still_present or scope.get("active_tail")))):
                previous.update(
                    phase="EXPIRED", second_stage="INVALIDATED", updated_at=as_of,
                    retire_after_bar=current_open,
                )
        previous["active"] = not previous.get("retire_after_bar")
        tracked[first] = previous
    return managed, tracked


def build_live_publication(
    *, bundle: Mapping[str, Any], klines: Sequence[Mapping[str, Any]],
    native: Mapping[str, Any] | None, prior: Mapping[str, Any], symbol: str,
    base_level: str, allow_alerts: bool, closed_prefix_proven: bool,
) -> dict[str, Any]:
    """Build current lanes and next cursor without writing or notifying."""
    generation = str((bundle.get("mt5_generation") or {}).get("revision") or "")
    revision = live_signal_revision()
    if (
        prior.get("signal_revision") != revision or prior.get("symbol") != symbol
        or prior.get("base_level") != base_level
    ):
        prior = {}
    state = dict(prior)
    reason = ""
    lanes: dict[str, Any] = {}
    snapshot: dict[str, Any] = {}
    continuity: dict[str, Any] = {"schema_version": "chan_live_bsp_continuity_v1"}
    try:
        if not closed_prefix_proven or not klines:
            raise ValueError("closed_prefix_unavailable")
        current_open = str(klines[-1].get("time") or klines[-1].get("datetime") or "")
        interval = _closed_interval(prior, klines, base_level)
        continuous = interval in ("adjacent", "complete_interval")
        # Re-evaluating the same bar may display existing evidence, but a
        # discontinuity/rebaseline must not seed a historical 1B/1S anchor.
        ready = bool(allow_alerts and native and prior.get("native_ready"))
        context, suspended = _first_context(
            prior, klines, base_level, interval, allow_alerts=allow_alerts, has_native=bool(native))
        first_anchors = context.get("first_anchors") or {}
        prior_tracking = (context.get("second_class_tracking") or {}) if first_anchors else {}
        last_first_end = dict(prior.get("last_first_end") or {})
        first_anchors, prior_tracking = _prune_finished_firsts(
            first_anchors, prior_tracking, current_open=current_open,
        )
        snapshot = live_generator.generate_live_bsp_snapshot(
            bundle=_detached_right_edge(bundle, first_anchors=first_anchors),
            klines=klines, terminal_source=native,
            symbol=symbol, base_level=base_level,
            first_anchors=first_anchors, remember_first=ready and continuous,
            check_first_proof=True, last_first_end=last_first_end,
            second_tracking=prior_tracking,
            lower_turn=context.get("observed_lower_turn") if ready and continuous else None,
            observed_endpoint=context.get("observed_endpoint") if ready and interval != "gap" else None,
        )
        snapshot["analysis_path"] = ANALYSIS_PATH
        snapshot["closed_interval"] = interval
        snapshot["bar_open_time"] = current_open
        snapshot["as_of_time"] = kline_close_time(klines[-1], base_level=base_level).isoformat(sep=" ")
        first_anchors, second_tracking = _advance_second_tracking(
            snapshot, prior_tracking=prior_tracking,
            anchors=snapshot.get("expectation_first_anchors") or {},
            current_open=current_open,
        )
        snapshot["expectation_first_anchors"] = first_anchors
        snapshot["second_class_tracking"] = second_tracking
        for code, proof in first_anchors.items():
            last_first_end[code] = proof["leg_end"]
        if suspended and not first_anchors:
            snapshot["first_tracking_paused"] = True
        # Only this last close is evaluated, even when the interval spans many bars.
        can_alert = ready and continuous
        rec = live_generator.reconcile_live_bsp_state(snapshot, prior_state=prior, allow_alerts=can_alert)
        lanes = live_generator.project_live_snapshot_to_mt5_lanes(snapshot, reconciled=rec)
        if not native:
            lanes["markers"] = []
        display = build_fractal_bsp_display(
            **lanes, symbol=symbol, base_level=base_level, source_generation_revision=generation,
        )
        state = {
            **rec["state"], "last_bar_open": current_open, "signal_revision": revision,
            "native_ready": bool(native), "last_bar_prices": _prices(klines[-1]),
            "first_anchors": first_anchors,
            "observed_lower_turn": snapshot.get("observed_lower_turn"),
            "observed_endpoint": snapshot.get("observed_endpoint"),
            "second_class_tracking": second_tracking,
            "last_first_end": last_first_end,
        }
        if suspended and not first_anchors:
            state["suspended_first"] = suspended
        snapshot["journal_reconciliation"] = {
            key: rec[key] for key in ("transition", "emit_alert", "alert_stage", "alert_token", "setup_key")
        }
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"
        snapshot = {"status": "unavailable", "symbol": symbol, "base_level": base_level, "reason": reason}
        state["native_ready"] = False
        state["first_anchors"] = {}
        state["second_class_tracking"] = {}
        state.pop("suspended_first", None)
        lanes = {}
        display = build_fractal_bsp_display(
            status="unavailable", reason=reason, symbol=symbol,
            base_level=base_level, source_generation_revision=generation,
        )
    continuity.update(
        observation_status="blocked" if reason else "ok",
        observation_reason=reason,
        pending_blocked_gap_recovery=bool(reason),
        last_clock={"as_of_bar_close_time": snapshot.get("as_of_time")},
    )
    return {
        "display": display, "state": state, "snapshot": snapshot, "continuity": continuity,
        "signal_bundle": {
            "signal_status": "warning" if reason else "ok",
            "signal_failures": {"live_bsp": reason} if reason else {},
            # Legacy contract marker: deliberately no historical/event feed.
            # Older EA, scanners and push routes cannot trade this payload.
            "bsp_events": {
                "schema_version": "chan_bsp_events_v1", "status": "unavailable",
                "reason": "use_v70_live_bsp", "analysis_path": ANALYSIS_PATH,
                "rules_revision": RULES_REVISION, "events": [], "triggered_events": [],
            },
        },
    }
