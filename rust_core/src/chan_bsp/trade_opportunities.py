"""Bind independently classified BSPs to a common trade only with shared evidence."""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .events import bsp_event_revision, source_fingerprint
from .online.identity import _digest, stable_third_center_hypothesis_fingerprint


def _rows(payload: Any, field: str) -> list[Mapping[str, Any]]:
    rows = payload.get(field) if isinstance(payload, Mapping) else payload
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes, bytearray)):
        return []
    return [row for row in rows if isinstance(row, Mapping)]


def _roots(row: Mapping[str, Any]) -> list[int]:
    return [int(root) for root in (row.get("source_root_l0_segment_indices") or [])]


def _range_fingerprint(atoms: Sequence[Mapping[str, Any]]) -> str:
    bounds = [(float(row["low"]), float(row["high"])) for row in atoms]
    if not all(math.isfinite(low) and math.isfinite(high) and low <= high for low, high in bounds):
        raise ValueError("invalid source bounds")
    return _digest("range", {"source": source_fingerprint(atoms), "bounds": bounds})


def _center_lineage(
    *,
    event: Mapping[str, Any],
    reference: Mapping[str, Any],
    departure_idx: int,
    levels: Mapping[str, Any],
    centers: Sequence[Mapping[str, Any]],
    target_rows: Mapping[int, Mapping[str, Any]],
    by_root: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    zd, zg = float(reference["zd"]), float(reference["zg"])
    if reference.get("center_id") is None or not (math.isfinite(zd) and math.isfinite(zg) and zd <= zg):
        return {}
    matches = [
        center for center in centers
        if center.get("center_id") == reference["center_id"]
        and int(center["end_seg_idx"]) + 1 == departure_idx
        and round(float(center["zd"]), 8) == zd
        and round(float(center["zg"]), 8) == zg
        and center.get("lifecycle_state") != "LIVE_TAIL_OPEN"
        and center.get("is_sure") is not False
    ]
    if len(matches) != 1:
        return {}
    center = matches[0]
    core_indices = [int(idx) for idx in center["core_segment_indices"]]
    member_indices = [int(idx) for idx in center["segment_indices"]]
    if (
        len(core_indices) != 3
        or not member_indices
        or member_indices != list(range(member_indices[0], departure_idx))
        or not set(core_indices).issubset(member_indices)
        or any(target_rows[idx].get("is_sure") is not True for idx in member_indices)
    ):
        return {}
    member_roots = [root for idx in member_indices for root in _roots(target_rows[idx])]
    core_roots = [root for idx in core_indices for root in _roots(target_rows[idx])]
    if not member_roots or member_roots != list(range(member_roots[0], member_roots[-1] + 1)):
        return {}
    if not core_roots or core_roots != list(range(core_roots[0], core_roots[-1] + 1)):
        return {}
    parent_level = str(center.get("parent_level") or "").upper()
    parent_idx = int(center["parent_segment_idx"])
    parents = [row for row in _rows(levels.get(parent_level) or {}, "segments") if int(row["idx"]) == parent_idx]
    if len(parents) != 1:
        return {}
    parent_roots = _roots(parents[0])
    if not parent_roots or not set(member_roots).issubset(parent_roots):
        return {}
    member_atoms = [by_root[root] for root in member_roots]
    core_atoms = [by_root[root] for root in core_roots]
    member_fp = source_fingerprint(member_atoms)
    center_fp = stable_third_center_hypothesis_fingerprint(
        level=str(event["target_level"]),
        parent_level=parent_level,
        parent_anchor_fingerprint=source_fingerprint([by_root[parent_roots[0]]]),
        core_source_fingerprint=source_fingerprint(core_atoms),
        zd=float(center["zd"]),
        zg=float(center["zg"]),
    )
    if event.get("bsp_family") == "third" and (
        reference.get("source_fingerprint") != member_fp
        or reference.get("hypothesis_fingerprint") != center_fp
    ):
        return {}
    return {
        "center_fingerprint": center_fp,
        "center_member_source_fingerprint": member_fp,
        "center_member_range_fingerprint": _range_fingerprint(member_atoms),
        "zd": zd,
        "zg": zg,
        "fixed_zd": float(center["zd"]),
        "fixed_zg": float(center["zg"]),
    }


def bind_trade_opportunity_evidence(
    events: Sequence[dict[str, Any]],
    *,
    levels: Mapping[str, Any],
    centers_by_level: Mapping[str, Any],
) -> None:
    """Bind pairable second/third events to authoritative source content, once per prefix."""
    eligible = [
        event for event in events
        if event.get("analysis_state") in {"NESTING_CONFIRMED", "TRIGGERED"}
        and event.get("bsp_family") in {"second", "third"}
        and event.get("target_level") == "L1"
    ]
    if not eligible:
        return
    l0 = _rows(levels.get("L0") or {}, "segments")
    by_root = {root: row for row in l0 for root in _roots(row)}
    by_idx = {int(row["idx"]): row for row in l0}
    target_rows = {int(row["idx"]): row for row in _rows(levels.get("L1") or {}, "segments")}
    centers = _rows(centers_by_level.get("L1") or {}, "centers")
    for event in eligible:
        second = event["bsp_family"] == "second"
        locator = event.get("locator_confirmation") or {}
        try:
            departure = event["departure_leg" if second else "leave_leg"]
            returned = event["critical_leg"]
            departure_idx = int(departure["segment_idx"])
            return_idx = int(returned["segment_idx"])
            if return_idx != departure_idx + 1:
                continue
            departure_roots, return_roots = _roots(target_rows[departure_idx]), _roots(target_rows[return_idx])
            if (
                departure_roots != departure["root_l0_segment_indices"]
                or return_roots != returned["root_l0_segment_indices"]
                or return_roots != locator.get("critical_parent_root_l0_indices")
                or locator.get("status") != "CONFIRMED"
                or locator.get("confirmation_scope") != "critical_l1_internal_l0_divergence"
            ):
                continue
            departure_atoms = [by_root[root] for root in departure_roots]
            return_atoms = [by_root[root] for root in return_roots]
            previous = by_idx[int(locator["previous_leg_segment_idx"])]
            terminal = by_idx[int(locator["terminal_leg_segment_idx"])]
            terminal_fp = source_fingerprint([terminal])
            if (
                source_fingerprint(departure_atoms) != departure["source_fingerprint"]
                or source_fingerprint(return_atoms) != returned["source_fingerprint"]
                or not set(_roots(previous) + _roots(terminal)).issubset(return_roots)
                or terminal_fp != locator["terminal_source_fingerprint"]
                or terminal.get("t2") != locator["confirmed_at"]
            ):
                continue
            evidence = {
                "departure_source_fingerprint": departure["source_fingerprint"],
                "departure_range_fingerprint": _range_fingerprint(departure_atoms),
                "return_source_fingerprint": returned["source_fingerprint"],
                "return_range_fingerprint": _range_fingerprint(return_atoms),
                "locator_terminal_source_fingerprint": terminal_fp,
                "locator_range_fingerprint": _range_fingerprint([previous, terminal]),
                "confirmed_at": locator["confirmed_at"],
            }
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        event["trade_return_evidence"] = evidence
        reference = event.get("second_third_merge" if second else "center")
        if reference:
            try:
                center = _center_lineage(
                    event=event, reference=reference, departure_idx=departure_idx,
                    levels=levels, centers=centers, target_rows=target_rows, by_root=by_root,
                )
                departure_end = float(target_rows[departure_idx]["p2"])
                outside = center and (
                    min(departure_end, float(target_rows[return_idx]["low"])) > center["fixed_zg"]
                    if event.get("side") == "buy" else
                    max(departure_end, float(target_rows[return_idx]["high"])) < center["fixed_zd"]
                )
                if outside:
                    event["trade_opportunity_evidence"] = {**center, **evidence}
                    event["trade_opportunity_id"] = paired_opportunity_id(event)
            except (KeyError, TypeError, ValueError, OverflowError):
                # The return can still be recorded as a standalone opportunity.
                pass
        event["event_revision"] = bsp_event_revision(event)


def same_trade_return(prior: Mapping[str, Any], current: Mapping[str, Any]) -> bool:
    evidence = prior.get("trade_return_evidence")
    return bool(
        evidence and evidence == current.get("trade_return_evidence")
        and prior.get("event_id") == current.get("event_id")
        and prior.get("bsp_code") == current.get("bsp_code")
    )


def paired_opportunity_id(event: Mapping[str, Any]) -> str:
    """A common ID is available only for a bound center, return and L0 confirmation."""
    proof = event.get("trade_opportunity_evidence")
    code = str(event.get("bsp_code") or "")
    side = str(event.get("side") or "").lower()
    if not isinstance(proof, Mapping) or (
        (code, event.get("bsp_family"), side)
        not in {("2B", "second", "buy"), ("3B", "third", "buy"), ("2S", "second", "sell"), ("3S", "third", "sell")}
    ):
        return ""
    locator = event.get("locator_confirmation") or {}
    leg = event.get("departure_leg" if code.startswith("2") else "leave_leg") or {}
    returned = event.get("critical_leg") or {}
    reference = event.get("second_third_merge" if code.startswith("2") else "center") or {}
    if (
        event.get("is_prospective") is True
        or event.get("analysis_state") not in {"NESTING_CONFIRMED", "TRIGGERED"}
        or not all(proof.get(key) for key in (
            "center_fingerprint", "center_member_source_fingerprint", "center_member_range_fingerprint",
            "departure_source_fingerprint", "departure_range_fingerprint",
            "return_source_fingerprint", "return_range_fingerprint",
            "locator_terminal_source_fingerprint", "locator_range_fingerprint", "confirmed_at",
        ))
        or proof["departure_source_fingerprint"] != leg.get("source_fingerprint")
        or proof["return_source_fingerprint"] != returned.get("source_fingerprint")
        or proof["locator_terminal_source_fingerprint"] != locator.get("terminal_source_fingerprint")
        or proof["confirmed_at"] != locator.get("confirmed_at")
        or not isinstance(event.get("trade_return_evidence"), Mapping)
        or any(proof.get(key) != value for key, value in event["trade_return_evidence"].items())
        or locator.get("status") != "CONFIRMED"
        or returned.get("root_l0_segment_indices") != locator.get("critical_parent_root_l0_indices")
        or proof.get("zd") != reference.get("zd")
        or proof.get("zg") != reference.get("zg")
        or (code.startswith("3") and proof["center_fingerprint"] != reference.get("hypothesis_fingerprint"))
        or (code.startswith("3") and proof["center_member_source_fingerprint"] != reference.get("source_fingerprint"))
    ):
        return ""
    return _digest("opportunity", {
        "symbol": str(event.get("symbol") or "").strip().upper(),
        "base_level": str(event.get("base_level") or "").strip().upper(),
        "target_level": str(event.get("target_level") or "").strip().upper(),
        "side": side,
        "evidence": dict(proof),
    })


def opportunity_source(event: Mapping[str, Any], *, first_seen_time: str = "") -> dict[str, Any]:
    return {
        "event_id": event.get("event_id"),
        "event_revision": event.get("event_revision"),
        "bsp_code": event.get("bsp_code"),
        "first_seen_time": first_seen_time,
        "confirmed_at": (event.get("locator_confirmation") or {}).get("confirmed_at") or "",
        "event": dict(event),
    }


def opportunity_metadata(
    identity: str, sources: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    source_events = sorted(sources, key=lambda row: (str(row["bsp_code"]), str(row["event_id"])))
    codes = sorted({str(row["bsp_code"]) for row in source_events})
    result = {"opportunity_id": identity, "bsp_codes": codes, "source_events": source_events}
    if codes in (["2B", "3B"], ["2S", "3S"]):
        label = "+".join(codes)
        proof = source_events[0]["event"]["trade_opportunity_evidence"]
        result.update({
            "merged_bsp_code": label,
            "second_third_merge": {"merged": True, "merged_bsp_code": label, **proof},
        })
    return result


def trade_opportunity_candidates(events: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        identity = paired_opportunity_id(event) or str(event["event_id"])
        grouped.setdefault(identity, []).append(opportunity_source(event))
    return [opportunity_metadata(identity, rows) for identity, rows in sorted(grouped.items())]
