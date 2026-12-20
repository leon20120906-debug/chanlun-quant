"""A-share wrapper for the shared revocable endpoint-warning detector."""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping, Sequence

from chan_bsp.endpoint_warning import detect_endpoint_warning
from chan_recursive_engine.a_share.kline_cache import parse_datetime


def detect_workbench_endpoint_warning(
    *,
    analysis: Mapping[str, Any],
    bars: Sequence[Mapping[str, Any]],
    symbol: str,
    base_level: str = "5M",
) -> tuple[dict[str, Any] | None, str]:
    """Bind raw structure/native evidence; never reconstruct missing geometry."""

    structure = analysis.get("structure_bundle")
    evidence = analysis.get("live_endpoint_evidence")
    if not isinstance(structure, Mapping) or not isinstance(evidence, Mapping):
        return None, "stock_live_endpoint_evidence_missing"
    if evidence.get("status") != "ready":
        return None, str(evidence.get("reason") or "stock_live_endpoint_evidence_unavailable")
    if str(evidence.get("bar_time_semantics") or "") != "end":
        return None, "stock_5m_bar_time_semantics_mismatch"
    if not bars:
        return None, "stock_closed_5m_prefix_missing"
    terminal = evidence.get("terminal_source")
    macd = evidence.get("macd_rows")
    if not isinstance(terminal, Mapping) or not isinstance(macd, Sequence):
        return None, "stock_native_or_macd_evidence_missing"
    frontier_time = parse_datetime(bars[-1].get("time"))
    frontier_close = parse_datetime(bars[-1].get("closed_at"))
    if (
        frontier_time is None
        or frontier_close is None
        or parse_datetime(evidence.get("as_of_bar_time")) != frontier_time
        or parse_datetime(evidence.get("as_of_close_time")) != frontier_close
        or parse_datetime(terminal.get("as_of_bar_time")) != frontier_time
        or parse_datetime(terminal.get("as_of_close_time")) != frontier_close
    ):
        return None, "stock_live_endpoint_frontier_mismatch"
    coordinate = dict(dict(structure.get("manifest") or {}).get("coordinate_context") or {})
    formal_l1 = dict(dict(coordinate.get("formal") or {}).get("levels") or {}).get("L1")
    roots = dict(structure.get("watch_segments_by_level") or {}).get("L0")
    if not isinstance(formal_l1, Mapping):
        return None, "formal_l1_coordinate_context_missing"
    if not isinstance(roots, Sequence) or isinstance(roots, (str, bytes, bytearray)):
        return None, "complete_l0_watch_roots_missing"
    candidate, reason = detect_endpoint_warning(
        bundle=structure,
        terminal=terminal,
        bars=bars,
        macd=macd,
        symbol=symbol,
        base_level=base_level,
    )
    if candidate is None:
        return None, reason
    token = str(candidate.get("alert_token") or "")
    if not token:
        return None, "endpoint_warning_token_missing"
    return {
        **deepcopy(dict(candidate)),
        "event_revision": token,
        "analysis_lane": "current_endpoint_warning",
        "signal_kind": "revocable_l1_endpoint_warning",
        "candidate_bucket": "watch",
        "candidate_bucket_label": "可撤回预警（非正式买卖点）",
        "revocable": True,
        "formal_bsp": False,
        "warning_reason": str(reason),
        "signal_confirmed": False,
        "formal_completion": False,
    }, reason


__all__ = ["detect_workbench_endpoint_warning"]
