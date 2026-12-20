"""Generic Chanlun sub-level structure analyzer (reused for L0 walks & Rust strokes).

Given an ordered sequence of alternating directional units (either L0 segments
inside an active L1 leg, or Rust strokes inside the terminal L0 segment),
this module detects:
  - Non-overlapping 3-unit centers with paired extension (up to 9 members)
  - Exact sub-level regime:
      TWO_CENTER_TREND | SINGLE_CENTER_CONSOLIDATION | CENTER_EXPANSION
      | NO_CENTER_MULTI_UNIT | SINGLE_UNIT
  - Terminal unit role relative to the latest center:
      LEAVING_EXTREME_BREAK | LEAVING_NOT_BROKEN_EXTREME
      | INSIDE_CENTER_OSCILLATION | REVERSAL_TURNED | DIRECT_UNIT
  - Exact reference (entry/connecting) unit vs leaving unit for MACD divergence
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from .common import as_float, segment_direction, segment_high, segment_low


def _unit_bounds(unit: Mapping[str, Any]) -> tuple[float | None, float | None]:
    return segment_low(unit), segment_high(unit)


def _overlap(a_low: float, a_high: float, b_low: float, b_high: float) -> bool:
    return max(a_low, b_low) <= min(a_high, b_high)


def _detect_sublevel_centers(units: Sequence[Mapping[str, Any]], *, target_direction: str) -> list[dict[str, Any]]:
    """Detect fixed-core 3-unit centers with paired extension (max 9 members).

    Requires at least 1 entry unit before the first center core so an initial
    move exists. Respects fixed [zd, zg] core bounds during paired extension.
    """
    n = len(units)
    if n < 4:
        return []

    centers: list[dict[str, Any]] = []
    pos = 1  # position 0 is the entry unit
    while pos + 2 < n:
        c_units = units[pos : pos + 3]
        lows = [segment_low(u) for u in c_units]
        highs = [segment_high(u) for u in c_units]
        if any(v is None for v in lows) or any(v is None for v in highs):
            pos += 1
            continue
        zd = max(lows)  # type: ignore[type-var]
        zg = min(highs)  # type: ignore[type-var]
        if zd >= zg:
            pos += 1
            continue

        # Fixed core found at [pos, pos+2]; check paired extension (5, 7, 9)
        end_pos = pos + 2
        dd = min(lows)  # type: ignore[type-var]
        gg = max(highs)  # type: ignore[type-var]
        member_count = 3
        while end_pos + 2 < n and member_count < 9:
            u1, u2 = units[end_pos + 1], units[end_pos + 2]
            l1, h1 = _unit_bounds(u1)
            l2, h2 = _unit_bounds(u2)
            if None in (l1, h1, l2, h2):
                break
            if _overlap(l1, h1, zd, zg) and _overlap(l2, h2, zd, zg):  # type: ignore[arg-type]
                end_pos += 2
                dd = min(dd, l1, l2)  # type: ignore[arg-type]
                gg = max(gg, h1, h2)  # type: ignore[arg-type]
                member_count += 2
            else:
                break

        centers.append(
            {
                "center_no": len(centers) + 1,
                "start_pos": pos,
                "end_pos": end_pos,
                "entry_pos": pos - 1,
                "leave_pos": end_pos + 1 if end_pos + 1 < n else None,
                "member_count": member_count,
                "remaining_to_nine": max(0, 9 - member_count),
                "zd": round(zd, 8),
                "zg": round(zg, 8),
                "dd": round(dd, 8),
                "gg": round(gg, 8),
                "direction": target_direction,
            }
        )
        # Next center needs at least 1 leaving/connecting unit after end_pos
        pos = end_pos + 2
    return centers


def _centers_non_overlap_relation(prev_c: Mapping[str, Any], curr_c: Mapping[str, Any]) -> str:
    if float(curr_c["zd"]) > float(prev_c["zg"]):
        return "up"
    if float(curr_c["zg"]) < float(prev_c["zd"]):
        return "down"
    return "overlap"


def analyze_sublevel_structure(
    units: Sequence[Mapping[str, Any]],
    *,
    target_direction: str,
    unit_label: str = "L0",
) -> dict[str, Any]:
    """Classify the sub-level Chanlun structure of L0 segments or Rust strokes."""
    clean_units = [dict(u) for u in units if isinstance(u, Mapping)]
    count = len(clean_units)
    exp_dir = str(target_direction or "").strip().lower()
    if exp_dir not in {"up", "down"} and clean_units:
        exp_dir = segment_direction(clean_units[0])
    rev_dir = "up" if exp_dir == "down" else "down"

    if count == 0:
        return {
            "unit_label": unit_label,
            "unit_count": 0,
            "regime": "EMPTY",
            "regime_cn": f"暂无 {unit_label} 结构",
            "center_count": 0,
            "centers": [],
            "terminal_role": "EMPTY",
            "terminal_role_cn": f"尚无 {unit_label} 数据",
            "reference_unit": None,
            "leaving_unit": None,
            "broke_center_extreme": False,
            "last_unit_reversed": False,
        }

    last_unit = clean_units[-1]
    last_dir = segment_direction(last_unit)
    last_reversed = bool(exp_dir in {"up", "down"} and last_dir == rev_dir)

    # Exclude a lone unconfirmed opposite-direction terminal turn unit from
    # center formation/extension: that live rebound/pullback is the reversal off
    # the leaving leg's extreme, NOT a confirmed center member!
    center_candidates = list(clean_units)
    if (
        len(center_candidates) >= 2
        and last_reversed
        and center_candidates[-1].get("is_sure") is False
    ):
        center_candidates = center_candidates[:-1]

    centers = _detect_sublevel_centers(center_candidates, target_direction=exp_dir)

    # Identify the rightmost unit in target_direction (the leaving leg candidate)
    same_dir_indices = [i for i, u in enumerate(clean_units) if segment_direction(u) == exp_dir]

    if count <= 2:
        return {
            "unit_label": unit_label,
            "unit_count": count,
            "regime": "SINGLE_UNIT",
            "regime_cn": f"单段 {unit_label} 推进（共 {count} 段，未成 {unit_label} 中枢）",
            "center_count": 0,
            "centers": [],
            "terminal_role": "REVERSAL_TURNED" if last_reversed else "DIRECT_UNIT",
            "terminal_role_cn": f"单段 {unit_label} 后已出现反向转折" if last_reversed else f"单段 {unit_label} 延伸中",
            "reference_unit": None,
            "leaving_unit": clean_units[same_dir_indices[-1]] if same_dir_indices else last_unit,
            "broke_center_extreme": False,
            "last_unit_reversed": last_reversed,
        }

    if not centers:
        ref_u = clean_units[same_dir_indices[-2]] if len(same_dir_indices) >= 2 else None
        leave_u = clean_units[same_dir_indices[-1]] if same_dir_indices else None
        broke = False
        if ref_u is not None and leave_u is not None and exp_dir in {"up", "down"}:
            r_ext = segment_low(ref_u) if exp_dir == "down" else segment_high(ref_u)
            l_ext = segment_low(leave_u) if exp_dir == "down" else segment_high(leave_u)
            if r_ext is not None and l_ext is not None:
                broke = l_ext < r_ext if exp_dir == "down" else l_ext > r_ext
        return {
            "unit_label": unit_label,
            "unit_count": count,
            "regime": "NO_CENTER_MULTI_UNIT",
            "regime_cn": f"无中枢多段 {unit_label}（共 {count} 段）",
            "center_count": 0,
            "centers": [],
            "terminal_role": (
                "REVERSAL_TURNED"
                if last_reversed
                else ("LEAVING_EXTREME_BREAK" if broke else "LEAVING_NOT_BROKEN_EXTREME")
            ),
            "terminal_role_cn": (
                f"无中枢 {unit_label} 末段已出现反向转折"
                if last_reversed
                else (f"无中枢 {unit_label} 末段已创新极值" if broke else f"无中枢 {unit_label} 末段未创新极值")
            ),
            "reference_unit": ref_u,
            "leaving_unit": leave_u,
            "broke_center_extreme": broke,
            "last_unit_reversed": last_reversed,
        }

    # At least 1 center exists! Classify trend vs consolidation vs expansion.
    last_c = centers[-1]
    if len(centers) >= 2:
        rel = _centers_non_overlap_relation(centers[-2], last_c)
        if rel == exp_dir:
            regime = "TWO_CENTER_TREND"
            dir_cn = "下跌" if exp_dir == "down" else "上涨"
            regime_cn = f"{unit_label} 双中枢{dir_cn}趋势（{len(centers)} 个无重叠中枢）"
        else:
            regime = "CENTER_EXPANSION"
            regime_cn = f"{unit_label} 中枢扩展震荡（{len(centers)} 个重叠中枢）"
    else:
        mc = int(last_c["member_count"])
        regime = "SINGLE_CENTER_CONSOLIDATION"
        regime_cn = (
            f"{unit_label} 单中枢盘整（已 {mc} 段，临近 9 段升级）"
            if mc >= 7
            else f"{unit_label} 单中枢盘整（{mc} 段中枢）"
        )

    # Determine terminal role strictly relative to last_c
    end_pos = int(last_c["end_pos"])
    entry_pos = int(last_c["entry_pos"])
    zd, zg = float(last_c["zd"]), float(last_c["zg"])
    dd, gg = float(last_c["dd"]), float(last_c["gg"])

    ref_u = clean_units[entry_pos] if 0 <= entry_pos < count else None
    # Make sure reference unit matches exp_dir; if not, pick nearest preceding exp_dir unit
    if ref_u is None or segment_direction(ref_u) != exp_dir:
        prior_same = [i for i in same_dir_indices if i <= entry_pos]
        ref_u = clean_units[prior_same[-1]] if prior_same else None

    if count - 1 <= end_pos:
        # Terminal unit is STILL inside the center members!
        return {
            "unit_label": unit_label,
            "unit_count": count,
            "regime": regime,
            "regime_cn": regime_cn,
            "center_count": len(centers),
            "centers": centers,
            "terminal_role": "INSIDE_CENTER_OSCILLATION",
            "terminal_role_cn": f"末尾 {unit_label} 仍在 {unit_label} 中枢 [{zd:g}, {zg:g}] 内部震荡，尚未走出离开段",
            "reference_unit": ref_u,
            "leaving_unit": None,
            "broke_center_extreme": False,
            "last_unit_reversed": last_reversed,
        }

    # Units exist after end_pos: find the leaving leg in exp_dir after end_pos
    post_same = [i for i in same_dir_indices if i > end_pos]
    leave_u = clean_units[post_same[-1]] if post_same else None
    if leave_u is None:
        return {
            "unit_label": unit_label,
            "unit_count": count,
            "regime": regime,
            "regime_cn": regime_cn,
            "center_count": len(centers),
            "centers": centers,
            "terminal_role": "INSIDE_CENTER_OSCILLATION",
            "terminal_role_cn": f"末尾 {unit_label} 尚未形成沿主方向的离开段",
            "reference_unit": ref_u,
            "leaving_unit": None,
            "broke_center_extreme": False,
            "last_unit_reversed": last_reversed,
        }

    l_low, l_high = _unit_bounds(leave_u)
    broke_extreme = False
    outside_core = False
    if exp_dir == "down" and l_low is not None:
        broke_extreme = l_low < dd
        outside_core = l_low < zd
    elif exp_dir == "up" and l_high is not None:
        broke_extreme = l_high > gg
        outside_core = l_high > zg

    if not outside_core:
        terminal_role = "INSIDE_CENTER_OSCILLATION"
        terminal_role_cn = f"末尾 {unit_label} 仍未脱离 {unit_label} 中枢核心区间 [{zd:g}, {zg:g}]"
    elif last_reversed and broke_extreme:
        terminal_role = "REVERSAL_TURNED"
        terminal_role_cn = f"{unit_label} 离开段已创新极值并出现反向转折"
    elif broke_extreme:
        terminal_role = "LEAVING_EXTREME_BREAK"
        terminal_role_cn = f"{unit_label} 离开段已突破中枢波动极值（{'<' + format(dd, 'g') if exp_dir == 'down' else '>' + format(gg, 'g')}）"
    else:
        terminal_role = "LEAVING_NOT_BROKEN_EXTREME"
        terminal_role_cn = f"{unit_label} 虽离开核心但未创中枢极值（{'前低 ' + format(dd, 'g') if exp_dir == 'down' else '前高 ' + format(gg, 'g')}）"

    return {
        "unit_label": unit_label,
        "unit_count": count,
        "regime": regime,
        "regime_cn": regime_cn,
        "center_count": len(centers),
        "centers": centers,
        "terminal_role": terminal_role,
        "terminal_role_cn": terminal_role_cn,
        "reference_unit": ref_u,
        "leaving_unit": leave_u,
        "broke_center_extreme": broke_extreme,
        "last_unit_reversed": last_reversed,
    }
