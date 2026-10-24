"""Current L1 market-structure snapshot from verified project data only.

The snapshot is an analysis/audit product.  It classifies the latest proven
closed-bar price against the last confirmed official L1 center and records
project-detected third-point evidence bound to that exact center.  It never
turns engineering mappings into an original-text equivalence claim or an
execution authorization.
"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import datetime
from typing import Any, Mapping, Sequence

from mt5_sync_support.closed_bars import (
    kline_close_time,
    parse_kline_open_time,
    period_delta,
)

from .events import business_revision_payload, source_fingerprint


SCHEMA_VERSION = "chan_market_structure_snapshot_v1"
RULES_REVISION = "chan-l1-market-structure-lesson20-21-49-v1"
TARGET_LEVEL = "L1"
_CONFIRMED_CENTER_STATES = {
    "LEFT_INSIDE_PARENT",
    "PARENT_BOUNDARY_NO_LEAVE",
}
_FORMAL_THIRD_STATES = {
    "MORPHOLOGY_CONFIRMED",
    "NESTING_CONFIRMED",
    "READY_NOW",
    "TRIGGERED",
}


def _canonical_revision(value: Any) -> str:
    raw = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _rows(payload: Any, key: str) -> list[dict[str, Any]]:
    if isinstance(payload, Mapping):
        payload = payload.get(key) or []
    if not isinstance(payload, Sequence) or isinstance(
        payload, (str, bytes, bytearray)
    ):
        return []
    return [dict(row) for row in payload if isinstance(row, Mapping)]


def _int(value: Any, default: int = -1) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result != result or result in {float("inf"), float("-inf")}:
        return None
    return result


def _roots(row: Mapping[str, Any]) -> list[int]:
    values = row.get("source_root_l0_segment_indices") or []
    if not isinstance(values, Sequence) or isinstance(
        values, (str, bytes, bytearray)
    ):
        return []
    result: list[int] = []
    for value in values:
        parsed = _int(value)
        if parsed >= 0:
            result.append(parsed)
    return result


def _row_time(row: Mapping[str, Any], key: str) -> datetime | None:
    try:
        return parse_kline_open_time(row.get(key))
    except ValueError:
        return None


def _latest_closed_bar(
    rows: Sequence[Mapping[str, Any]],
    *,
    base_level: str,
) -> tuple[dict[str, Any] | None, str]:
    if not rows:
        return None, "no_proven_closed_kline"
    # The caller supplies a sorted, proven-closed prefix; only its endpoint is
    # needed for the market snapshot.  Do not duplicate every historical bar
    # merely to select the latest one.
    latest_raw = rows[-1]
    if not isinstance(latest_raw, Mapping):
        return None, "invalid_latest_proven_closed_kline"
    latest = dict(latest_raw)
    try:
        opened = parse_kline_open_time(
            latest.get("time")
            or latest.get("datetime")
            or latest.get("timestamp")
        )
        semantics = str(latest.get("bar_time_semantics") or "open").lower()
        if semantics == "end":
            closed = opened
            if latest.get("closed_at") and parse_kline_open_time(latest["closed_at"]) != closed:
                raise ValueError("end-stamped bar closed_at differs from time")
            opened = closed - period_delta(base_level)
        elif semantics == "open":
            closed = kline_close_time(latest, base_level=base_level)
        else:
            raise ValueError(f"unsupported bar_time_semantics: {semantics}")
    except ValueError as exc:
        return None, f"invalid_latest_proven_closed_kline_time: {exc}"
    close = _float(latest.get("close"))
    if close is None:
        return None, "invalid_latest_proven_closed_kline_close"
    return {
        "bar_open_time": opened.strftime("%Y-%m-%d %H:%M:%S"),
        "bar_close_time": closed.strftime("%Y-%m-%d %H:%M:%S"),
        "bar_close_dt": closed,
        "close": round(close, 8),
    }, ""


def _center_identity(
    *,
    center: Mapping[str, Any],
    levels: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[str, str, list[int], str]:
    # Import lazily: chan_bsp.online.__init__ exports the orchestrator, which
    # itself validates this snapshot schema.
    from .online.identity import (
        stable_center_content_fingerprint,
        stable_third_center_hypothesis_fingerprint,
    )

    l0_by_root = {
        root: row
        for row in _rows(levels.get("L0"), "segments")
        for root in _roots(row)
    }
    core_indices = [
        _int(value)
        for value in (
            center.get("core_segment_indices")
            or center.get("segment_indices")
            or []
        )
    ]
    core_roots = sorted(
        {
            root
            for idx in core_indices
            for root in _roots(segment_by_idx.get(idx, {}))
        }
    )
    parent_level = str(center.get("parent_level") or "").upper()
    parent_idx = _int(center.get("parent_segment_idx"))
    parent_segment = next(
        (
            row
            for row in _rows(levels.get(parent_level), "segments")
            if _int(row.get("idx")) == parent_idx
        ),
        None,
    )
    parent_roots = _roots(parent_segment or {})
    parent_atoms = [l0_by_root[root] for root in parent_roots if root in l0_by_root]
    core_atoms = [l0_by_root[root] for root in core_roots if root in l0_by_root]
    if (
        not parent_roots
        or len(parent_atoms) != len(set(parent_roots))
        or not core_roots
        or len(core_atoms) != len(set(core_roots))
    ):
        return "", "", core_roots, ""
    zd = _float(center.get("zd"))
    zg = _float(center.get("zg"))
    if zd is None or zg is None:
        return "", "", core_roots, ""
    parent_fingerprint = source_fingerprint(parent_atoms)
    content_fingerprint = stable_center_content_fingerprint(
        level=TARGET_LEVEL,
        parent_fingerprint=parent_fingerprint,
        core_root_l0_segment_indices=core_roots,
        zd=zd,
        zg=zg,
    )
    hypothesis_fingerprint = stable_third_center_hypothesis_fingerprint(
        level=TARGET_LEVEL,
        parent_level=parent_level,
        parent_anchor_fingerprint=source_fingerprint([parent_atoms[0]]),
        core_source_fingerprint=source_fingerprint(core_atoms),
        zd=zd,
        zg=zg,
    )
    return (
        content_fingerprint,
        hypothesis_fingerprint,
        core_roots,
        parent_fingerprint,
    )


def _select_reference_center(
    *,
    levels: Mapping[str, Any],
    centers_by_level: Mapping[str, Any],
    as_of_root_l0_idx: int,
    bar_close_dt: datetime,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    segments = _rows(levels.get(TARGET_LEVEL), "segments")
    segment_by_idx = {_int(row.get("idx")): row for row in segments}
    rejected: list[dict[str, Any]] = []
    eligible: list[dict[str, Any]] = []
    for raw in _rows(centers_by_level.get(TARGET_LEVEL), "centers"):
        center = dict(raw)
        center_id = center.get("center_id")
        reason = ""
        lifecycle = str(center.get("lifecycle_state") or "")
        zd = _float(center.get("zd"))
        zg = _float(center.get("zg"))
        member_indices = [
            _int(value)
            for value in (
                center.get("segment_indices")
                or center.get("core_segment_indices")
                or []
            )
        ]
        member_rows = [
            segment_by_idx[idx]
            for idx in member_indices
            if idx in segment_by_idx
        ]
        member_roots = [
            root
            for row in member_rows
            for root in _roots(row)
        ]
        end_row = segment_by_idx.get(_int(center.get("end_seg_idx")))
        end_time = _row_time(end_row or {}, "t2")
        if lifecycle not in _CONFIRMED_CENTER_STATES:
            reason = "lifecycle_not_confirmed"
        elif center.get("is_sure") is not True:
            reason = "center_not_sure"
        elif center.get("is_live_tail") is True:
            reason = "live_tail_center"
        elif center.get("parent_pending") is True:
            reason = "parent_pending"
        elif zd is None or zg is None or zd > zg:
            reason = "invalid_center_bounds"
        elif len(member_indices) < 3:
            reason = "center_has_fewer_than_three_members"
        elif len(member_rows) != len(member_indices):
            reason = "center_member_segment_missing"
        elif any(row.get("is_sure") is not True for row in member_rows):
            reason = "center_member_segment_not_sure"
        elif not member_roots:
            reason = "center_member_roots_missing"
        elif max(member_roots) > int(as_of_root_l0_idx):
            reason = "center_member_after_prefix_cutoff"
        elif end_time is None:
            reason = "center_end_time_missing"
        elif end_time > bar_close_dt:
            reason = "center_ends_after_closed_bar"
        if reason:
            rejected.append(
                {
                    "center_id": center_id,
                    "reason": reason,
                }
            )
            continue
        eligible.append(center)
    if not eligible:
        return None, rejected
    selected = max(
        eligible,
        key=lambda row: (
            _int(row.get("end_seg_idx")),
            _int(row.get("start_seg_idx")),
            _int(row.get("center_id")),
        ),
    )
    return selected, rejected


def _event_time_not_after(
    event: Mapping[str, Any],
    *,
    bar_close_dt: datetime,
) -> bool:
    text = event.get("event_time") or event.get("structure_time")
    if not text:
        return False
    try:
        return parse_kline_open_time(text) <= bar_close_dt
    except ValueError:
        return False


def _event_bound_to_snapshot(
    event: Mapping[str, Any],
    *,
    symbol: str,
    base_level: str,
    as_of_root_l0_idx: int,
    snapshot_revision: str,
) -> bool:
    """Require an event proven by this exact official structure snapshot."""
    raw_as_of = event.get("as_of")
    if not isinstance(raw_as_of, Mapping):
        return False
    as_of = dict(raw_as_of)
    if (
        str(event.get("symbol") or "").strip().upper()
        != str(symbol).strip().upper()
        or str(event.get("base_level") or "").strip().upper()
        != str(base_level).strip().upper()
        or as_of.get("verified") is not True
        or _int(
            as_of.get("root_l0_idx"),
            default=as_of_root_l0_idx + 1,
        )
        != int(as_of_root_l0_idx)
        or str(as_of.get("snapshot_revision") or "")
        != str(snapshot_revision)
    ):
        return False
    top_root = event.get("as_of_root_l0_idx")
    if (
        top_root not in (None, "")
        and _int(top_root, default=as_of_root_l0_idx + 1)
        != int(as_of_root_l0_idx)
    ):
        return False
    revisions = event.get("revisions")
    if isinstance(revisions, Mapping):
        revision_value = revisions.get("snapshot_revision")
        if (
            revision_value not in (None, "")
            and str(revision_value) != str(snapshot_revision)
        ):
            return False
    return True


def _event_matches_center(
    event: Mapping[str, Any],
    *,
    content_fingerprint: str,
    hypothesis_fingerprint: str,
) -> bool:
    center = dict(event.get("center") or {})
    event_content = str(center.get("content_fingerprint") or "")
    event_hypothesis = str(center.get("hypothesis_fingerprint") or "")
    return bool(
        (content_fingerprint and event_content == content_fingerprint)
        or (
            hypothesis_fingerprint
            and event_hypothesis == hypothesis_fingerprint
        )
    )


def _third_point_status(
    *,
    bsp_code: str,
    symbol: str,
    base_level: str,
    content_fingerprint: str,
    hypothesis_fingerprint: str,
    formal_events: Sequence[Mapping[str, Any]],
    historical_morphology_events: Sequence[Mapping[str, Any]],
    prospective_tail_setups: Sequence[Mapping[str, Any]],
    as_of_root_l0_idx: int,
    snapshot_revision: str,
    bar_close_dt: datetime,
) -> dict[str, Any]:
    formal_matches: list[dict[str, Any]] = []
    for raw in [*formal_events, *historical_morphology_events]:
        if not isinstance(raw, Mapping):
            continue
        event = dict(raw)
        evidence = dict(event.get("structure_evidence") or {})
        analysis_state = str(
            event.get("analysis_state") or event.get("state") or ""
        )
        structurally_confirmed = (
            str(evidence.get("status") or "") == "MORPHOLOGY_CONFIRMED"
            or analysis_state in _FORMAL_THIRD_STATES
        )
        if (
            str(event.get("schema_version") or "") != "chan_bsp_event_v1"
            or str(event.get("target_level") or "").upper() != TARGET_LEVEL
            or str(event.get("bsp_family") or "").lower() != "third"
            or str(event.get("bsp_code") or "").upper() != bsp_code
            or not structurally_confirmed
            or not _event_matches_center(
                event,
                content_fingerprint=content_fingerprint,
                hypothesis_fingerprint=hypothesis_fingerprint,
            )
            or not _event_bound_to_snapshot(
                event,
                symbol=symbol,
                base_level=base_level,
                as_of_root_l0_idx=as_of_root_l0_idx,
                snapshot_revision=snapshot_revision,
            )
            or not _event_time_not_after(event, bar_close_dt=bar_close_dt)
        ):
            continue
        formal_matches.append(event)
    formal_matches.sort(
        key=lambda row: (
            str(row.get("event_time") or row.get("structure_time") or ""),
            str(row.get("event_id") or ""),
        )
    )
    watch_matches: list[dict[str, Any]] = []
    for raw in prospective_tail_setups:
        if not isinstance(raw, Mapping):
            continue
        event = dict(raw)
        if (
            str(event.get("target_level") or "").upper() == TARGET_LEVEL
            and str(event.get("bsp_family") or "").lower() == "third"
            and str(event.get("bsp_code") or "").upper() == bsp_code
            and _event_matches_center(
                event,
                content_fingerprint=content_fingerprint,
                hypothesis_fingerprint=hypothesis_fingerprint,
            )
            and _event_bound_to_snapshot(
                event,
                symbol=symbol,
                base_level=base_level,
                as_of_root_l0_idx=as_of_root_l0_idx,
                snapshot_revision=snapshot_revision,
            )
            and _event_time_not_after(event, bar_close_dt=bar_close_dt)
        ):
            watch_matches.append(event)
    latest = formal_matches[-1] if formal_matches else None
    semantic = dict((latest or {}).get("semantic_mapping") or {})
    proven_original = bool(
        latest
        and semantic.get("claims_original_text_equivalence") is True
        and str(semantic.get("status") or "") == "original_text_equivalent"
    )
    project_state = (
        "PROJECT_STRUCTURAL_CONFIRMED"
        if formal_matches
        else "WATCH"
        if watch_matches
        else "ABSENT"
    )
    return {
        "bsp_code": bsp_code,
        "project_state": project_state,
        "original_text_qualification": (
            "QUALIFIED"
            if proven_original
            else "UNPROVEN_ENGINEERING_MAPPING"
            if formal_matches
            else "NOT_CLAIMED"
        ),
        "reference_center_binding": "STABLE_CONTENT_FINGERPRINT",
        "matching_formal_event_count": len(formal_matches),
        "matching_watch_count": len(watch_matches),
        "latest_formal_event": (
            {
                "event_id": str(latest.get("event_id") or ""),
                "event_time": str(
                    latest.get("event_time")
                    or latest.get("structure_time")
                    or ""
                ),
                "analysis_lane": str(latest.get("analysis_lane") or ""),
                "analysis_state": str(
                    latest.get("analysis_state")
                    or latest.get("state")
                    or ""
                ),
                "semantic_mapping": deepcopy(semantic),
            }
            if latest
            else None
        ),
        "watch_event_ids": [
            str(row.get("event_id") or "")
            for row in watch_matches
            if str(row.get("event_id") or "")
        ],
    }


def _position(close: float, *, zd: float, zg: float) -> dict[str, Any]:
    if close > zg:
        return {
            "code": "ABOVE_CENTER",
            "relation": "close > ZG",
            "touching_boundary": "",
        }
    if close < zd:
        return {
            "code": "BELOW_CENTER",
            "relation": "close < ZD",
            "touching_boundary": "",
        }
    return {
        "code": "INSIDE_CENTER",
        "relation": "ZD <= close <= ZG",
        "touching_boundary": (
            "ZG"
            if close == zg
            else "ZD"
            if close == zd
            else ""
        ),
    }


def _chan_state(
    position_code: str,
    *,
    third_buy_confirmed: bool,
    third_sell_confirmed: bool,
) -> dict[str, Any]:
    if position_code == "INSIDE_CENTER":
        code = "INSIDE_CENTER_EXTENSION"
        lesson_case = "CENTER_EXTENSION"
        interpretation = "价格仍在中枢区间内，按中枢延伸处理。"
        operation = "WAIT_CENTER_RESOLUTION"
    elif position_code == "BELOW_CENTER" and third_sell_confirmed:
        code = "BELOW_CENTER_AFTER_THIRD_SELL"
        lesson_case = "BELOW_WITH_THIRD_SELL"
        interpretation = "价格在中枢下方，项目结构事件已匹配三卖形态。"
        operation = "AVOID_TARGET_LEVEL_LONGS_AND_REASSESS"
    elif position_code == "BELOW_CENTER":
        code = "BELOW_CENTER_WITHOUT_THIRD_SELL"
        lesson_case = "BELOW_WITHOUT_THIRD_SELL"
        interpretation = "价格在中枢下方，但未匹配该中枢的三卖结构事件。"
        operation = "OBSERVE_DOWNSIDE_DEPARTURE_AND_DIVERGENCE"
    elif third_buy_confirmed:
        code = "ABOVE_CENTER_AFTER_THIRD_BUY"
        lesson_case = "ABOVE_WITH_THIRD_BUY"
        interpretation = "价格在中枢上方，项目结构事件已匹配三买形态。"
        operation = "HOLD_IF_ALREADY_POSITIONED_DO_NOT_CHASE"
    else:
        code = "ABOVE_CENTER_WITHOUT_THIRD_BUY"
        lesson_case = "ABOVE_WITHOUT_THIRD_BUY"
        interpretation = "价格在中枢上方，但未匹配该中枢的三买结构事件。"
        operation = "WAIT_FOR_THIRD_BUY"
    return {
        "code": code,
        "lesson_49_case": lesson_case,
        "interpretation": interpretation,
        "operation_guidance": operation,
        "classification_basis": (
            "latest_closed_price_position_plus_project_third_point_event_state"
        ),
        "semantic_status": "ENGINEERING_ONLY_UNLESS_EXPLICITLY_PROVEN",
        "original_text_references": [
            "第49课：固定操作级别后，按最后中枢的上、内、下及三买三卖分类",
            "第20课：三买回试低点不低于ZG；三卖回抽高点不高于ZD",
            "第21课：一买在中枢下，三买在中枢上；一卖在中枢上，三卖在中枢下",
        ],
    }


def _decision(*, status: str, reason: str) -> dict[str, Any]:
    return {
        "action": "REASSESS" if status != "ok" else "WAIT",
        "entry_authorized": False,
        "ea_export_allowed": False,
        "reason": reason,
    }


def _finalize(payload: dict[str, Any]) -> dict[str, Any]:
    revision_payload = deepcopy(
        {
            key: value
            for key, value in payload.items()
            if key != "snapshot_revision"
        }
    )
    # Delivery manifests contain generated-at metadata and therefore receive a
    # new revision on an otherwise identical rebuild.  Preserve those values
    # as provenance, but do not let them destabilize the semantic snapshot
    # identity used for same-bar idempotency.
    revision_as_of = revision_payload.get("as_of")
    if isinstance(revision_as_of, dict):
        revision_as_of.pop("manifest_revision", None)
        revision_as_of.pop("generation_revision", None)
    payload["snapshot_revision"] = _canonical_revision(
        business_revision_payload(revision_payload)
    )
    return payload


def build_blocked_structure_snapshot(
    *,
    symbol: str,
    base_level: str,
    clock: Mapping[str, Any],
    reason: str,
    details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Produce a non-stale fail-closed snapshot for a consumed bad prefix."""
    payload = {
        "schema_version": SCHEMA_VERSION,
        "rules_revision": RULES_REVISION,
        "status": "blocked",
        "reason": str(reason),
        "scope": {
            "symbol": str(symbol).strip().upper(),
            "base_level": str(base_level).strip().upper(),
            "target_level": TARGET_LEVEL,
        },
        "as_of": {
            "bar_close_time": str(clock.get("as_of_bar_close_time") or ""),
            "bar_seq": _int(clock.get("as_of_bar_seq")),
            "generation_seq": _int(clock.get("generation_seq")),
            "source_structure_snapshot_revision": str(
                clock.get("snapshot_revision") or ""
            ),
        },
        "reference_center": None,
        "price_position": None,
        "third_point_status": None,
        "chan_state": None,
        "decision": _decision(
            status="blocked",
            reason="official_prefix_unusable_structure_snapshot_invalidated",
        ),
        "diagnostics": deepcopy(dict(details or {})),
        "data_policy": {
            "project_data_only": True,
            "latest_proven_closed_bar_only": True,
            "legacy_or_external_signal_fallback": False,
        },
    }
    return _finalize(payload)


def build_current_l1_structure_snapshot(
    *,
    symbol: str,
    base_level: str,
    levels: Mapping[str, Any],
    centers_by_level: Mapping[str, Any],
    proven_closed_klines: Sequence[Mapping[str, Any]],
    as_of_root_l0_idx: int,
    snapshot_revision: str,
    manifest_revision: str = "",
    generation_revision: str = "",
    formal_events: Sequence[Mapping[str, Any]] = (),
    historical_morphology_events: Sequence[Mapping[str, Any]] = (),
    prospective_tail_setups: Sequence[Mapping[str, Any]] = (),
    execution_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one current L1 snapshot from a verified official closed prefix."""
    scope = {
        "symbol": str(symbol).strip().upper(),
        "base_level": str(base_level).strip().upper(),
        "target_level": TARGET_LEVEL,
    }
    bar, bar_error = _latest_closed_bar(
        proven_closed_klines,
        base_level=base_level,
    )
    common = {
        "schema_version": SCHEMA_VERSION,
        "rules_revision": RULES_REVISION,
        "scope": scope,
        "data_policy": {
            "project_data_only": True,
            "official_structure_source": "sidepath_same_level",
            "latest_proven_closed_bar_only": True,
            "legacy_or_external_signal_fallback": False,
            "prospective_setup_never_counts_as_confirmed": True,
        },
        "execution_policy": deepcopy(dict(execution_policy or {})),
    }
    if bar is None:
        return _finalize(
            {
                **common,
                "status": "unavailable",
                "reason": bar_error,
                "as_of": {
                    "root_l0_idx": int(as_of_root_l0_idx),
                    "source_structure_snapshot_revision": str(
                        snapshot_revision
                    ),
                    "manifest_revision": str(manifest_revision),
                    "generation_revision": str(generation_revision),
                },
                "reference_center": None,
                "price_position": None,
                "third_point_status": None,
                "chan_state": None,
                "decision": _decision(
                    status="unavailable",
                    reason=bar_error,
                ),
                "diagnostics": {},
            }
        )
    selected, rejected = _select_reference_center(
        levels=levels,
        centers_by_level=centers_by_level,
        as_of_root_l0_idx=as_of_root_l0_idx,
        bar_close_dt=bar["bar_close_dt"],
    )
    as_of = {
        "bar_open_time": bar["bar_open_time"],
        "bar_close_time": bar["bar_close_time"],
        "close": bar["close"],
        "root_l0_idx": int(as_of_root_l0_idx),
        "source_structure_snapshot_revision": str(snapshot_revision),
        "manifest_revision": str(manifest_revision),
        "generation_revision": str(generation_revision),
    }
    if selected is None:
        return _finalize(
            {
                **common,
                "status": "no_confirmed_center",
                "reason": "no_confirmed_formal_l1_center_at_closed_prefix",
                "as_of": as_of,
                "reference_center": None,
                "price_position": None,
                "third_point_status": None,
                "chan_state": None,
                "decision": _decision(
                    status="no_confirmed_center",
                    reason="reference_center_unavailable",
                ),
                "diagnostics": {
                    "candidate_center_count": len(
                        _rows(
                            centers_by_level.get(TARGET_LEVEL),
                            "centers",
                        )
                    ),
                    "rejected_center_count": len(rejected),
                    "rejected_centers": rejected,
                },
            }
        )
    l1_segment_by_idx = {
        _int(row.get("idx")): row
        for row in _rows(levels.get(TARGET_LEVEL), "segments")
    }
    (
        content_fingerprint,
        hypothesis_fingerprint,
        core_roots,
        parent_fingerprint,
    ) = _center_identity(
        center=selected,
        levels=levels,
        segment_by_idx=l1_segment_by_idx,
    )
    if not content_fingerprint:
        rejected.append(
            {
                "center_id": selected.get("center_id"),
                "reason": "stable_center_content_fingerprint_unavailable",
            }
        )
        return _finalize(
            {
                **common,
                "status": "unavailable",
                "reason": "stable_reference_center_identity_unavailable",
                "as_of": as_of,
                "reference_center": None,
                "price_position": None,
                "third_point_status": None,
                "chan_state": None,
                "decision": _decision(
                    status="unavailable",
                    reason="stable_reference_center_identity_unavailable",
                ),
                "diagnostics": {
                    "rejected_center_count": len(rejected),
                    "rejected_centers": rejected,
                },
            }
        )
    zd = float(selected["zd"])
    zg = float(selected["zg"])
    reference_center = {
        "level": TARGET_LEVEL,
        "center_id": selected.get("center_id"),
        "parent_level": str(selected.get("parent_level") or "").upper(),
        "parent_segment_idx": selected.get("parent_segment_idx"),
        "start_seg_idx": selected.get("start_seg_idx"),
        "end_seg_idx": selected.get("end_seg_idx"),
        "core_segment_indices": [
            _int(value)
            for value in (
                selected.get("core_segment_indices")
                or selected.get("segment_indices")
                or []
            )
        ],
        "core_root_l0_segment_indices": core_roots,
        "zd": round(zd, 8),
        "zg": round(zg, 8),
        "dd": _float(selected.get("dd")),
        "gg": _float(selected.get("gg")),
        "lifecycle_state": str(selected.get("lifecycle_state") or ""),
        "eligible_for_leave_based_bsp": (
            selected.get("eligible_for_leave_based_bsp") is True
        ),
        "third_class_reference_eligible": bool(
            str(selected.get("lifecycle_state") or "")
            == "LEFT_INSIDE_PARENT"
            and selected.get("eligible_for_leave_based_bsp") is True
        ),
        "is_sure": True,
        "is_live_tail": False,
        "parent_fingerprint": parent_fingerprint,
        "content_fingerprint": content_fingerprint,
        "third_hypothesis_fingerprint": hypothesis_fingerprint,
        "selection_rule": (
            "max_confirmed_formal_l1_center_by_end_start_center_id"
        ),
    }
    third_buy = _third_point_status(
        bsp_code="3B",
        symbol=symbol,
        base_level=base_level,
        content_fingerprint=content_fingerprint,
        hypothesis_fingerprint=hypothesis_fingerprint,
        formal_events=formal_events,
        historical_morphology_events=historical_morphology_events,
        prospective_tail_setups=prospective_tail_setups,
        as_of_root_l0_idx=as_of_root_l0_idx,
        snapshot_revision=snapshot_revision,
        bar_close_dt=bar["bar_close_dt"],
    )
    third_sell = _third_point_status(
        bsp_code="3S",
        symbol=symbol,
        base_level=base_level,
        content_fingerprint=content_fingerprint,
        hypothesis_fingerprint=hypothesis_fingerprint,
        formal_events=formal_events,
        historical_morphology_events=historical_morphology_events,
        prospective_tail_setups=prospective_tail_setups,
        as_of_root_l0_idx=as_of_root_l0_idx,
        snapshot_revision=snapshot_revision,
        bar_close_dt=bar["bar_close_dt"],
    )
    price_position = {
        **_position(bar["close"], zd=zd, zg=zg),
        "basis": (
            "latest_proven_closed_kline_close_vs_last_confirmed_formal_l1_center"
        ),
        "center_interval_inclusive": True,
    }
    chan_state = _chan_state(
        str(price_position["code"]),
        third_buy_confirmed=(
            third_buy["project_state"]
            == "PROJECT_STRUCTURAL_CONFIRMED"
        ),
        third_sell_confirmed=(
            third_sell["project_state"]
            == "PROJECT_STRUCTURAL_CONFIRMED"
        ),
    )
    return _finalize(
        {
            **common,
            "status": "ok",
            "reason": "",
            "as_of": as_of,
            "reference_center": reference_center,
            "price_position": price_position,
            "third_point_status": {
                "third_buy": third_buy,
                "third_sell": third_sell,
                "position_and_event_state_are_independent": True,
                "current_side_classification_uses_only_relevant_direction": (
                    True
                ),
            },
            "chan_state": chan_state,
            "decision": {
                **_decision(
                    status="ok",
                    reason=(
                        "analysis_only_semantic_equivalence_not_assumed"
                    ),
                ),
                "operation_guidance": chan_state[
                    "operation_guidance"
                ],
            },
            "diagnostics": {
                "candidate_center_count": len(
                    _rows(
                        centers_by_level.get(TARGET_LEVEL),
                        "centers",
                    )
                ),
                "rejected_center_count": len(rejected),
                "rejected_centers": rejected,
            },
        }
    )


__all__ = [
    "RULES_REVISION",
    "SCHEMA_VERSION",
    "build_blocked_structure_snapshot",
    "build_current_l1_structure_snapshot",
]
