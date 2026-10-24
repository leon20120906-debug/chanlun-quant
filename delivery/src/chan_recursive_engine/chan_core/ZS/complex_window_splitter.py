from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence


def _get_field(item: Any, *names: str, default: Any = None) -> Any:
    if isinstance(item, Mapping):
        for name in names:
            if name in item and item[name] is not None:
                return item[name]
    for name in names:
        if hasattr(item, name):
            value = getattr(item, name)
            if value is not None:
                return value
    return default


def _normalize_direction(value: Any) -> str:
    raw = getattr(value, "name", value)
    text = str(raw or "").strip().lower().split(".")[-1]
    if text in {"up", "down"}:
        return text
    raise ValueError(f"unsupported segment direction: {value!r}")


@dataclass(frozen=True)
class SplitterSegment:
    idx: int
    direction: str
    low: float
    high: float

    @property
    def mid(self) -> float:
        return (float(self.low) + float(self.high)) / 2.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "idx": int(self.idx),
            "dir": self.direction,
            "low": float(self.low),
            "high": float(self.high),
        }


@dataclass(frozen=True)
class CenterCandidate:
    start_pos: int
    end_pos: int
    start_seg: int
    end_seg: int
    zone_low: float
    zone_high: float
    score: float

    @property
    def length(self) -> int:
        return int(self.end_pos - self.start_pos + 1)

    @property
    def zone_mid(self) -> float:
        return (float(self.zone_low) + float(self.zone_high)) / 2.0

    @property
    def zone_width(self) -> float:
        return float(self.zone_high - self.zone_low)

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_pos": int(self.start_pos),
            "end_pos": int(self.end_pos),
            "start_seg": int(self.start_seg),
            "end_seg": int(self.end_seg),
            "zone_low": float(self.zone_low),
            "zone_high": float(self.zone_high),
            "score": float(round(self.score, 6)),
        }


@dataclass(frozen=True)
class CoarseCenter:
    start_pos: int
    end_pos: int
    start_seg: int
    end_seg: int
    center_low: float
    center_high: float
    segment_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_pos": int(self.start_pos),
            "end_pos": int(self.end_pos),
            "start_seg": int(self.start_seg),
            "end_seg": int(self.end_seg),
            "center_low": float(self.center_low),
            "center_high": float(self.center_high),
            "segment_count": int(self.segment_count),
        }


@dataclass(frozen=True)
class SplitBlock:
    kind: str
    start_seg: int
    end_seg: int
    score: float
    direction: str | None = None
    zone_low: float | None = None
    zone_high: float | None = None
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "kind": self.kind,
            "start_seg": int(self.start_seg),
            "end_seg": int(self.end_seg),
            "score": float(round(self.score, 6)),
            "source": self.source,
        }
        if self.direction is not None:
            payload["direction"] = self.direction
        if self.zone_low is not None:
            payload["zone_low"] = float(self.zone_low)
        if self.zone_high is not None:
            payload["zone_high"] = float(self.zone_high)
        return payload


@dataclass(frozen=True)
class WindowSplitResult:
    group_label: str
    start_seg: int
    end_seg: int
    segment_count: int
    eligible: bool
    coarse_centers: list[CoarseCenter]
    atomic_centers: list[CenterCandidate]
    blocks: list[SplitBlock]
    notes: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_label": self.group_label,
            "start_seg": int(self.start_seg),
            "end_seg": int(self.end_seg),
            "segment_count": int(self.segment_count),
            "eligible": bool(self.eligible),
            "coarse_centers": [item.to_dict() for item in self.coarse_centers],
            "atomic_centers": [item.to_dict() for item in self.atomic_centers],
            "blocks": [item.to_dict() for item in self.blocks],
            "notes": list(self.notes),
        }


def normalize_segments(segments: Sequence[Any]) -> list[SplitterSegment]:
    normalized: list[SplitterSegment] = []
    for item in segments:
        low = float(_get_field(item, "low"))
        high = float(_get_field(item, "high"))
        if high < low:
            low, high = high, low
        normalized.append(
            SplitterSegment(
                idx=int(_get_field(item, "idx", "index")),
                direction=_normalize_direction(_get_field(item, "dir", "direction")),
                low=float(low),
                high=float(high),
            )
        )
    return sorted(normalized, key=lambda seg: int(seg.idx))


def build_center_candidates(
    segments: Sequence[Any],
    *,
    center_min_len: int = 3,
    center_max_len: int = 5,
) -> list[CenterCandidate]:
    ordered = normalize_segments(segments)
    if not ordered:
        return []
    total_range = max(float(max(seg.high for seg in ordered) - min(seg.low for seg in ordered)), 1e-9)
    length_bonus = {3: 4.5, 4: 4.0, 5: 3.5}
    candidates: list[CenterCandidate] = []
    for start in range(len(ordered)):
        for end in range(start + center_min_len - 1, min(start + center_max_len, len(ordered))):
            window = ordered[start : end + 1]
            zone_low = max(float(seg.low) for seg in window)
            zone_high = min(float(seg.high) for seg in window)
            if zone_high <= zone_low:
                continue
            overlap_width = float(zone_high - zone_low)
            score = float(length_bonus.get(len(window), 3.0) + overlap_width / total_range * 6.0)
            candidates.append(
                CenterCandidate(
                    start_pos=int(start),
                    end_pos=int(end),
                    start_seg=int(window[0].idx),
                    end_seg=int(window[-1].idx),
                    zone_low=float(zone_low),
                    zone_high=float(zone_high),
                    score=float(score),
                )
            )
    return candidates


def _detect_overlap_centers(segments: Sequence[SplitterSegment]) -> list[CoarseCenter]:
    centers: list[CoarseCenter] = []
    offset = 0
    while offset <= len(segments) - 3:
        window = segments[offset : offset + 3]
        overlap_low = max(float(seg.low) for seg in window)
        overlap_high = min(float(seg.high) for seg in window)
        if overlap_high <= overlap_low:
            offset += 1
            continue
        start_pos = int(offset)
        end_pos = int(offset + 2)
        center_low = float(overlap_low)
        center_high = float(overlap_high)
        next_pos = offset + 3
        while next_pos < len(segments):
            next_seg = segments[next_pos]
            merge_low = max(float(center_low), float(next_seg.low))
            merge_high = min(float(center_high), float(next_seg.high))
            if merge_high <= merge_low:
                break
            end_pos = int(next_pos)
            center_low = float(merge_low)
            center_high = float(merge_high)
            next_pos += 1
        span = segments[start_pos : end_pos + 1]
        centers.append(
            CoarseCenter(
                start_pos=int(start_pos),
                end_pos=int(end_pos),
                start_seg=int(span[0].idx),
                end_seg=int(span[-1].idx),
                center_low=float(center_low),
                center_high=float(center_high),
                segment_count=int(len(span)),
            )
        )
        offset = max(next_pos - 2, offset + 1)
    return centers


def _select_non_overlapping_coarse_centers(
    centers: Sequence[CoarseCenter],
    *,
    min_segment_count: int,
) -> list[CoarseCenter]:
    qualified = [item for item in centers if int(item.segment_count) >= int(min_segment_count)]
    if not qualified:
        return []
    chosen: list[CoarseCenter] = []
    for candidate in sorted(
        qualified,
        key=lambda item: (
            -int(item.segment_count),
            int(item.start_pos),
            int(item.end_pos),
        ),
    ):
        if any(not (candidate.end_pos < item.start_pos or candidate.start_pos > item.end_pos) for item in chosen):
            continue
        chosen.append(candidate)
    return sorted(chosen, key=lambda item: int(item.start_pos))


def _density_from_candidates(
    ordered: Sequence[SplitterSegment],
    candidates: Sequence[CenterCandidate],
    start_pos: int,
    end_pos: int,
) -> dict[int, float]:
    density = {int(pos): 0.0 for pos in range(int(start_pos), int(end_pos) + 1)}
    for candidate in candidates:
        if candidate.end_pos < start_pos or candidate.start_pos > end_pos:
            continue
        for pos in range(max(candidate.start_pos, start_pos), min(candidate.end_pos, end_pos) + 1):
            density[int(pos)] += float(candidate.score)
    return density


def _select_core_span(
    ordered: Sequence[SplitterSegment],
    coarse_center: CoarseCenter,
    atomic_candidates: Sequence[CenterCandidate],
) -> tuple[int, int, float]:
    density = _density_from_candidates(ordered, atomic_candidates, coarse_center.start_pos, coarse_center.end_pos)
    values = list(density.values())
    if not values:
        return int(coarse_center.start_pos), int(min(coarse_center.end_pos, coarse_center.start_pos + 2)), 0.0
    mean_density = float(sum(values) / len(values))
    peak_density = float(max(values))
    dense_threshold = float(mean_density + (peak_density - mean_density) * 0.60)
    above = [int(pos) for pos, value in density.items() if float(value) >= dense_threshold]
    if above:
        return int(min(above)), int(max(above)), float(peak_density)

    best: tuple[float, int, int] | None = None
    max_len = min(6, coarse_center.end_pos - coarse_center.start_pos + 1)
    for length in range(3, max_len + 1):
        for start in range(coarse_center.start_pos, coarse_center.end_pos - length + 2):
            end = start + length - 1
            avg_density = sum(float(density[pos]) for pos in range(start, end + 1)) / float(length)
            edge_penalty = 0.0
            if start == coarse_center.start_pos:
                edge_penalty += 0.8
            if end == coarse_center.end_pos:
                edge_penalty += 0.8
            score = float(avg_density - edge_penalty)
            if best is None or score > best[0]:
                best = (score, int(start), int(end))
    if best is None:
        return int(coarse_center.start_pos), int(min(coarse_center.end_pos, coarse_center.start_pos + 2)), float(peak_density)
    return int(best[1]), int(best[2]), float(best[0])


def _segment_window(ordered: Sequence[SplitterSegment], start_seg: int, end_seg: int) -> list[SplitterSegment]:
    return [seg for seg in ordered if int(start_seg) <= int(seg.idx) <= int(end_seg)]


def _infer_trend_direction(window: Sequence[SplitterSegment]) -> str:
    if not window:
        return "up"
    min_low = min(float(seg.low) for seg in window)
    max_high = max(float(seg.high) for seg in window)
    min_pos = min(pos for pos, seg in enumerate(window) if float(seg.low) == min_low)
    max_pos = max(pos for pos, seg in enumerate(window) if float(seg.high) == max_high)
    if min_pos < max_pos:
        return "up"
    if max_pos < min_pos:
        return "down"
    first = window[0]
    last = window[-1]
    return "up" if float(last.high) - float(first.low) >= float(first.high) - float(last.low) else "down"


def _snap_first_trend(ordered: Sequence[SplitterSegment], group_start: int, provisional_end: int) -> tuple[int, int, str]:
    window = _segment_window(ordered, group_start, provisional_end + 1)
    direction = _infer_trend_direction(window)
    if direction == "up":
        end_seg = max(window, key=lambda seg: (float(seg.high), int(seg.idx))).idx
        return int(group_start), int(end_seg), direction
    end_seg = max(window, key=lambda seg: (float(seg.low), int(seg.idx))).idx
    return int(group_start), int(end_seg), direction


def _snap_middle_trend(ordered: Sequence[SplitterSegment], provisional_start: int, provisional_end: int) -> tuple[int, int, str]:
    window = _segment_window(ordered, provisional_start, provisional_end)
    direction = _infer_trend_direction(window)
    if direction == "up":
        min_low = min(float(seg.low) for seg in window)
        max_high = max(float(seg.high) for seg in window)
        start_seg = min(seg.idx for seg in window if float(seg.low) == min_low)
        end_seg = max(seg.idx for seg in window if float(seg.high) == max_high)
    else:
        max_high = max(float(seg.high) for seg in window)
        min_low = min(float(seg.low) for seg in window)
        start_seg = min(seg.idx for seg in window if float(seg.high) == max_high)
        end_seg = max(seg.idx for seg in window if float(seg.low) == min_low)
    if int(end_seg) < int(start_seg):
        start_seg, end_seg = provisional_start, provisional_end
    return int(start_seg), int(end_seg), direction


def _snap_last_trend(ordered: Sequence[SplitterSegment], provisional_start: int, group_end: int) -> tuple[int, int, str]:
    window = _segment_window(ordered, max(provisional_start - 2, ordered[0].idx), group_end)
    direction = _infer_trend_direction(window)
    if direction == "up":
        min_low = min(float(seg.low) for seg in window)
        start_seg = min(seg.idx for seg in window if float(seg.low) == min_low)
        return int(start_seg), int(group_end), direction
    max_high = max(float(seg.high) for seg in window)
    start_seg = min(seg.idx for seg in window if float(seg.high) == max_high)
    return int(start_seg), int(group_end), direction


def _align_center_boundaries(
    blocks: list[SplitBlock],
    seg_by_idx: Mapping[int, SplitterSegment],
    *,
    preferred_direction: str,
) -> list[SplitBlock]:
    if preferred_direction not in {"up", "down"}:
        return blocks
    adjusted = [SplitBlock(**item.__dict__) for item in blocks]
    for pos, block in enumerate(adjusted):
        if block.kind != "center":
            continue
        start_seg = int(block.start_seg)
        end_seg = int(block.end_seg)
        if start_seg in seg_by_idx and seg_by_idx[start_seg].direction != preferred_direction:
            if pos > 0 and adjusted[pos - 1].kind == "trend" and start_seg + 1 <= end_seg:
                next_seg = seg_by_idx.get(start_seg + 1)
                if next_seg is not None and next_seg.direction == preferred_direction:
                    prev = adjusted[pos - 1]
                    adjusted[pos - 1] = SplitBlock(
                        kind=prev.kind,
                        start_seg=prev.start_seg,
                        end_seg=start_seg,
                        score=prev.score,
                        direction=prev.direction,
                        zone_low=prev.zone_low,
                        zone_high=prev.zone_high,
                        source=prev.source,
                    )
                    start_seg += 1
        center_window = [seg_by_idx[idx] for idx in range(start_seg, end_seg + 1) if idx in seg_by_idx]
        if center_window:
            zone_low = max(float(seg.low) for seg in center_window)
            zone_high = min(float(seg.high) for seg in center_window)
            if zone_high <= zone_low:
                zone_low = min(float(seg.low) for seg in center_window)
                zone_high = max(float(seg.high) for seg in center_window)
            adjusted[pos] = SplitBlock(
                kind=block.kind,
                start_seg=start_seg,
                end_seg=end_seg,
                score=block.score,
                direction=block.direction,
                zone_low=zone_low,
                zone_high=zone_high,
                source=block.source,
            )
    return [item for item in adjusted if int(item.end_seg) >= int(item.start_seg)]


def split_complex_window(
    segments: Sequence[Any],
    *,
    group_label: str = "",
    coarse_center_min_segment_count: int = 11,
    preferred_direction: str | None = None,
) -> WindowSplitResult:
    ordered = normalize_segments(segments)
    if not ordered:
        raise ValueError("split_complex_window requires at least one segment")

    atomic_candidates = build_center_candidates(ordered)
    coarse_centers = _detect_overlap_centers(ordered)
    selected_coarse_centers = _select_non_overlapping_coarse_centers(
        coarse_centers,
        min_segment_count=max(int(coarse_center_min_segment_count), 1),
    )

    if not selected_coarse_centers:
        return WindowSplitResult(
            group_label=str(group_label),
            start_seg=int(ordered[0].idx),
            end_seg=int(ordered[-1].idx),
            segment_count=int(len(ordered)),
            eligible=False,
            coarse_centers=[],
            atomic_centers=atomic_candidates,
            blocks=[
                SplitBlock(
                    kind="trend",
                    start_seg=int(ordered[0].idx),
                    end_seg=int(ordered[-1].idx),
                    score=0.0,
                    direction=_infer_trend_direction(ordered),
                    source="fallback_full_window",
                )
            ],
            notes=[f"no coarse center >= {int(coarse_center_min_segment_count)} segments"],
        )

    core_spans: list[tuple[int, int, float]] = []
    for center in selected_coarse_centers:
        start_pos, end_pos, core_score = _select_core_span(ordered, center, atomic_candidates)
        core_spans.append((int(start_pos), int(end_pos), float(core_score)))

    trend_specs: list[tuple[int, int, str, float]] = []
    group_start = int(ordered[0].idx)
    group_end = int(ordered[-1].idx)

    first_core_start_seg = int(ordered[core_spans[0][0]].idx)
    if group_start <= first_core_start_seg - 1:
        start_seg, end_seg, direction = _snap_first_trend(ordered, group_start, first_core_start_seg - 1)
        trend_specs.append((int(start_seg), int(end_seg), direction, 2.0))

    for left, right in zip(core_spans, core_spans[1:]):
        provisional_start = int(ordered[left[1] + 1].idx)
        provisional_end = int(ordered[right[0] - 1].idx)
        if provisional_start > provisional_end:
            continue
        start_seg, end_seg, direction = _snap_middle_trend(ordered, provisional_start, provisional_end)
        trend_specs.append((int(start_seg), int(end_seg), direction, 3.0))

    last_core_end_seg = int(ordered[core_spans[-1][1]].idx)
    if last_core_end_seg + 1 <= group_end:
        start_seg, end_seg, direction = _snap_last_trend(ordered, last_core_end_seg + 1, group_end)
        trend_specs.append((int(start_seg), int(end_seg), direction, 2.0))

    trend_specs = sorted(trend_specs, key=lambda item: (int(item[0]), int(item[1])))
    cleaned_trends: list[tuple[int, int, str, float]] = []
    cursor = group_start
    for start_seg, end_seg, direction, score in trend_specs:
        start_seg = max(int(start_seg), int(cursor))
        if cleaned_trends and start_seg <= cleaned_trends[-1][1]:
            start_seg = int(cleaned_trends[-1][1]) + 1
        if end_seg < start_seg:
            continue
        cleaned_trends.append((int(start_seg), int(end_seg), direction, float(score)))
        cursor = int(end_seg) + 1

    blocks: list[SplitBlock] = []
    cursor = group_start
    trend_iter = iter(cleaned_trends)
    next_trend = next(trend_iter, None)
    center_idx = 0
    while cursor <= group_end:
        if next_trend is not None and cursor == next_trend[0]:
            blocks.append(
                SplitBlock(
                    kind="trend",
                    start_seg=int(next_trend[0]),
                    end_seg=int(next_trend[1]),
                    score=float(next_trend[3]),
                    direction=str(next_trend[2]),
                    source="phase_trend",
                )
            )
            cursor = int(next_trend[1]) + 1
            next_trend = next(trend_iter, None)
            continue

        next_stop = next_trend[0] - 1 if next_trend is not None else group_end
        if cursor <= next_stop:
            center_window = _segment_window(ordered, cursor, next_stop)
            zone_low = max(float(seg.low) for seg in center_window)
            zone_high = min(float(seg.high) for seg in center_window)
            if zone_high <= zone_low:
                zone_low = min(float(seg.low) for seg in center_window)
                zone_high = max(float(seg.high) for seg in center_window)
            source = "phase_center"
            if center_idx < len(selected_coarse_centers):
                source = f"phase_center_from_coarse_{selected_coarse_centers[center_idx].start_seg}-{selected_coarse_centers[center_idx].end_seg}"
            blocks.append(
                SplitBlock(
                    kind="center",
                    start_seg=int(cursor),
                    end_seg=int(next_stop),
                    score=4.0,
                    zone_low=float(zone_low),
                    zone_high=float(zone_high),
                    source=source,
                )
            )
            cursor = int(next_stop) + 1
            center_idx += 1
            continue
        break

    seg_index_map = {int(seg.idx): seg for seg in ordered}
    blocks = _align_center_boundaries(
        blocks,
        seg_index_map,
        preferred_direction=str(preferred_direction or _infer_trend_direction(ordered)),
    )

    return WindowSplitResult(
        group_label=str(group_label),
        start_seg=int(group_start),
        end_seg=int(group_end),
        segment_count=int(len(ordered)),
        eligible=True,
        coarse_centers=selected_coarse_centers,
        atomic_centers=atomic_candidates,
        blocks=blocks,
        notes=[
            f"qualified by coarse center >= {int(coarse_center_min_segment_count)} segments",
            "atomic centers (3-5 seg) are only internal evidence; final blocks are phase blocks",
        ],
    )


def split_selected_groups(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    target_labels: Sequence[str],
    coarse_center_min_segment_count: int = 11,
) -> dict[str, Any]:
    requested_labels = [str(label) for label in target_labels]
    group_by_label = {str(group.get("label")): group for group in groups}
    selected_results: list[dict[str, Any]] = []
    missing_labels: list[str] = []
    skipped_labels: list[str] = []

    for label in requested_labels:
        group = group_by_label.get(label)
        if group is None:
            missing_labels.append(label)
            continue
        indices = [int(value) for value in group.get("segment_indices") or [] if int(value) in seg_by_idx]
        segments = [seg_by_idx[int(idx)] for idx in sorted(indices)]
        result = split_complex_window(
            segments,
            group_label=label,
            coarse_center_min_segment_count=int(coarse_center_min_segment_count),
            preferred_direction=str(group.get("direction") or ""),
        )
        if not result.eligible:
            skipped_labels.append(label)
            continue
        payload = result.to_dict()
        payload["source_group_direction"] = str(group.get("direction") or "")
        ordered_segments = normalize_segments(segments)
        payload["segments"] = [item.to_dict() for item in ordered_segments]
        selected_results.append(payload)

    return {
        "requested_labels": requested_labels,
        "missing_labels": missing_labels,
        "skipped_labels": skipped_labels,
        "group_count": len(selected_results),
        "groups": selected_results,
    }

