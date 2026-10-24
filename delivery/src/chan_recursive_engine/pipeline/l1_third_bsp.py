"""L1 third-class point facts derived from paired-member center roles.

This module deliberately consumes the centers selected by the L1 parent
rescan.  It does not reuse the root-L0 V2 role parser: L1 has a different
successor-core and paired-member lifecycle.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .l0_movement_classifier import _seg_high, _seg_low, _segment_direction_label


L1_THIRD_BSP_REQUIRED_CUT = "l1_third_bsp_required_cut_unsatisfied"
L1_THIRD_BSP_RETURN_TO_CENTER = (
    "l1_third_bsp_return_to_center_after_confirmation"
)


def _confirmed(row: Mapping[str, Any]) -> bool:
    """Explicitly pending/false rows cannot prove a hard L1 boundary.

    Raw legacy fixtures without lifecycle fields retain their historical
    confirmed-by-presence behavior.
    """
    if row.get("is_sure") is False:
        return False
    status = str(row.get("confirmation_status") or "").lower()
    if status in {"pending", "unconfirmed", "rejected"}:
        return False
    state = str(row.get("confirmation_state") or "").lower()
    return state not in {"pending", "unconfirmed", "rejected"}


class L1ThirdBspContext:
    """Cache L1 third-class point evidence over the full confirmed source."""

    def __init__(self, rows: Sequence[Mapping[str, Any]]) -> None:
        self.rows = sorted((dict(row) for row in rows), key=lambda row: int(row["idx"]))
        self.position_by_idx = {int(row["idx"]): pos for pos, row in enumerate(self.rows)}
        self._event_cache: dict[tuple[Any, ...], dict[str, Any] | None] = {}
        self._return_cache: dict[tuple[Any, ...], dict[str, Any] | None] = {}

    def _successor_stop(
        self,
        *,
        member_end_pos: int,
        zd: float,
        zg: float,
        walk_direction: str,
        explicit_successor_idx: int | None,
    ) -> int:
        """Return the exclusive source limit where a later L1 core retires this one.

        A successor is established when its three overlapping core rows are
        confirmed.  Until then, an earlier third-class point remains a fact.
        """
        if explicit_successor_idx is not None:
            start = self.position_by_idx.get(int(explicit_successor_idx))
            if start is not None:
                return min(len(self.rows), int(start) + 3)
        reverse = "down" if walk_direction == "up" else "up"
        search = int(member_end_pos) + 1
        while search + 2 < len(self.rows):
            window = self.rows[search : search + 3]
            if any(not _confirmed(row) for row in window):
                break
            if _segment_direction_label(window[0]) != reverse:
                search += 1
                continue
            next_zd = max(_seg_low(row) for row in window)
            next_zg = min(_seg_high(row) for row in window)
            if next_zd <= next_zg:
                return int(search + 3)
            search += 1
        return len(self.rows)

    def _first_event(
        self,
        *,
        core_indices: Sequence[int],
        member_indices: Sequence[int],
        zd: float,
        zg: float,
        walk_direction: str,
        successor_core_idx: int | None,
    ) -> dict[str, Any] | None:
        if not core_indices or not member_indices:
            return None
        member_end_pos = self.position_by_idx.get(int(member_indices[-1]))
        member_positions = [self.position_by_idx.get(int(value)) for value in member_indices]
        if (
            member_end_pos is None
            or any(position is None for position in member_positions)
            or any(not _confirmed(self.rows[int(position)]) for position in member_positions)
        ):
            return None
        key = (
            tuple(int(value) for value in core_indices),
            tuple(int(value) for value in member_indices),
            float(zd),
            float(zg),
            str(walk_direction),
            None if successor_core_idx is None else int(successor_core_idx),
        )
        if key in self._event_cache:
            cached = self._event_cache[key]
            return None if cached is None else dict(cached)

        limit = self._successor_stop(
            member_end_pos=int(member_end_pos),
            zd=float(zd),
            zg=float(zg),
            walk_direction=str(walk_direction),
            explicit_successor_idx=successor_core_idx,
        )
        pending_side: str | None = None
        pending_leave_pos: int | None = None
        event: dict[str, Any] | None = None
        # The terminal core/member row can also be the price leaving segment.
        for pos in range(int(member_end_pos), int(limit)):
            row = self.rows[pos]
            if not _confirmed(row):
                break
            direction = _segment_direction_label(row)
            if pending_side == "up":
                if direction == "down" and _seg_low(row) > float(zg):
                    event = {
                        "event_type": "third_buy",
                        "direction": "up",
                        "leave_pos": int(pending_leave_pos),
                        "confirm_pos": int(pos),
                        "confirmation_price": float(_seg_low(row)),
                    }
                    break
                pending_side = None
                pending_leave_pos = None
            elif pending_side == "down":
                if direction == "up" and _seg_high(row) < float(zd):
                    event = {
                        "event_type": "third_sell",
                        "direction": "down",
                        "leave_pos": int(pending_leave_pos),
                        "confirm_pos": int(pos),
                        "confirmation_price": float(_seg_high(row)),
                    }
                    break
                pending_side = None
                pending_leave_pos = None
            endpoint = float(row.get("p2", 0.0))
            if direction == "up" and endpoint > float(zg):
                pending_side, pending_leave_pos = "up", int(pos)
            elif direction == "down" and endpoint < float(zd):
                pending_side, pending_leave_pos = "down", int(pos)

        self._event_cache[key] = None if event is None else dict(event)
        return None if event is None else dict(event)

    def _first_return(
        self, *, event: Mapping[str, Any], zd: float, zg: float
    ) -> dict[str, Any] | None:
        key = (
            str(event["event_type"]),
            int(event["confirm_pos"]),
            float(zd),
            float(zg),
        )
        if key in self._return_cache:
            cached = self._return_cache[key]
            return None if cached is None else dict(cached)
        result: dict[str, Any] | None = None
        for pos in range(int(event["confirm_pos"]) + 1, len(self.rows)):
            row = self.rows[pos]
            if not _confirmed(row):
                break
            direction = _segment_direction_label(row)
            if (
                event["event_type"] == "third_buy"
                and direction == "down"
                and _seg_low(row) <= float(zg)
            ):
                result = {"return_pos": int(pos), "return_price": float(_seg_low(row))}
                break
            if (
                event["event_type"] == "third_sell"
                and direction == "up"
                and _seg_high(row) >= float(zd)
            ):
                result = {"return_pos": int(pos), "return_price": float(_seg_high(row))}
                break
        self._return_cache[key] = None if result is None else dict(result)
        return None if result is None else dict(result)

    def evaluate(
        self,
        *,
        candidate_rows: Sequence[Mapping[str, Any]],
        centers: Sequence[Mapping[str, Any]],
        walk_direction: str,
    ) -> dict[str, Any]:
        """Recompute candidate violations from source price and confirmation facts."""
        ordered = sorted((dict(row) for row in candidate_rows), key=lambda row: int(row["idx"]))
        if not ordered or walk_direction not in {"up", "down"}:
            return {"events": [], "return_events": [], "violations": []}
        candidate_end = int(ordered[-1]["idx"])
        normalized = [dict(center) for center in centers]
        events: list[dict[str, Any]] = []
        returns: list[dict[str, Any]] = []
        violations: list[str] = []
        for center_pos, center in enumerate(normalized):
            core = [
                int(value)
                for value in (
                    center.get("core_segment_indices")
                    or center.get("core_indices")
                    or []
                )
            ]
            members = [
                int(value)
                for value in (
                    center.get("segment_indices")
                    or center.get("member_segment_indices")
                    or []
                )
            ]
            if not core or not members:
                continue
            successor_core: int | None = None
            if center_pos + 1 < len(normalized):
                successor = normalized[center_pos + 1]
                values = successor.get("core_segment_indices") or successor.get("core_indices") or []
                if values:
                    successor_core = int(list(values)[0])
            raw = self._first_event(
                core_indices=core,
                member_indices=members,
                zd=float(center["zd"]),
                zg=float(center["zg"]),
                walk_direction=str(walk_direction),
                successor_core_idx=successor_core,
            )
            if raw is None:
                continue
            leave = self.rows[int(raw["leave_pos"])]
            confirm = self.rows[int(raw["confirm_pos"])]
            relation = "same_direction" if raw["direction"] == walk_direction else "reverse"
            event = {
                "event_type": str(raw["event_type"]),
                "direction": str(raw["direction"]),
                "relation_to_walk": relation,
                "requires_split": relation == "reverse",
                "center_core_global_indices": core,
                "center_member_global_indices": members,
                "center_zd": float(center["zd"]),
                "center_zg": float(center["zg"]),
                "leave_global_idx": int(leave["idx"]),
                "confirm_global_idx": int(confirm["idx"]),
                "confirmation_price": float(raw["confirmation_price"]),
                "confirmation_outside_candidate": int(confirm["idx"]) > candidate_end,
            }
            events.append(event)
            if relation == "reverse" and candidate_end >= int(leave["idx"]):
                if L1_THIRD_BSP_REQUIRED_CUT not in violations:
                    violations.append(L1_THIRD_BSP_REQUIRED_CUT)
                continue
            if relation != "same_direction":
                continue
            returned = self._first_return(
                event=raw, zd=float(center["zd"]), zg=float(center["zg"])
            )
            if returned is None:
                continue
            return_row = self.rows[int(returned["return_pos"])]
            return_event = {
                **event,
                "return_global_idx": int(return_row["idx"]),
                "return_price": float(returned["return_price"]),
                "touch_counts_as_return": True,
            }
            returns.append(return_event)
            if candidate_end >= int(return_row["idx"]):
                if L1_THIRD_BSP_RETURN_TO_CENTER not in violations:
                    violations.append(L1_THIRD_BSP_RETURN_TO_CENTER)
        return {"events": events, "return_events": returns, "violations": violations}


__all__ = [
    "L1ThirdBspContext",
    "L1_THIRD_BSP_REQUIRED_CUT",
    "L1_THIRD_BSP_RETURN_TO_CENTER",
]
