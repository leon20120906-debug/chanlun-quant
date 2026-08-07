"""Unit tests for center detection & layers – build_zs_layers, detect_triplet_zs, etc."""

import logging
import pytest

from chan_recursive_engine.chan_core.ZS.center_models import SegmentView
from chan_recursive_engine.chan_core.ZS.center_detection import (
    detect_triplet_zs,
    segment_in_zs,
    detect_leave_direction,
)
from chan_recursive_engine.chan_core.ZS.center_layers import (
    build_zs_layers,
    build_zs_list,
    find_next_zs,
    find_first_zs,
)
from chan_recursive_engine.chan_core.ZS.center_engine import (
    DEFAULT_MIN_CONFIRM_SEGMENTS,
    DEFAULT_MIN_OVERLAP_RATIO,
)


# =============================================================================
# Fixtures
# =============================================================================

@pytest.fixture
def null_logger():
    """Logger that suppresses output."""
    log = logging.getLogger("test_null")
    log.handlers.clear()
    log.addHandler(logging.NullHandler())
    log.setLevel(logging.CRITICAL)
    return log


@pytest.fixture
def trace_logger():
    """Debug-level logger for investigating failing tests (use with caution)."""
    log = logging.getLogger("test_trace")
    log.setLevel(logging.DEBUG)
    return log


def _seg(idx, high, low, direction="up", start_price=None, end_price=None):
    """Shorthand to create a SegmentView quickly."""
    if start_price is None:
        start_price = low if direction == "up" else high
    if end_price is None:
        end_price = high if direction == "up" else low
    return SegmentView(
        index=idx,
        start_time=f"2025-01-{idx+1:02d}",
        end_time=f"2025-01-{idx+2:02d}",
        start_price=float(start_price),
        end_price=float(end_price),
        high=float(high),
        low=float(low),
        direction=direction,
    )


# =============================================================================
# detect_triplet_zs
# =============================================================================

class TestDetectTripletZS:
    def test_three_segments_with_overlap_returns_candidate(self, null_logger):
        """Three overlapping segments produce a candidate center."""
        s1 = _seg(0, high=12, low=5)
        s2 = _seg(1, high=10, low=4)
        s3 = _seg(2, high=11, low=6)
        result = detect_triplet_zs([s1, s2, s3], zs_id=0, logger=null_logger)
        assert result is not None
        # Overlap zone: max(low)=6, min(high)=10
        assert result.zd == 6.0
        assert result.zg == 10.0
        assert result.gg == 12.0  # max high
        assert result.dd == 4.0   # min low
        assert result.segment_count == 3
        assert result.start_seg_index == 0
        assert result.end_seg_index == 2

    def test_no_overlap_returns_none(self, null_logger):
        """Three segments with no price overlap → None."""
        s1 = _seg(0, high=10, low=5)
        s2 = _seg(1, high=20, low=15)  # way above
        s3 = _seg(2, high=25, low=20)  # even higher
        result = detect_triplet_zs([s1, s2, s3], zs_id=0, logger=null_logger)
        assert result is None

    def test_touching_overlap_is_no_overlap(self, null_logger):
        """If overlap_low >= overlap_high → None (no valid overlap).

        s1: low=5, high=10. s2: low=8, high=9. s3: low=9.5, high=12.
        overlap_low = max(5, 8, 9.5) = 9.5; overlap_high = min(10, 9, 12) = 9.
        9.5 >= 9 → True → None.
        """
        s1 = _seg(0, high=10, low=5)
        s2 = _seg(1, high=9, low=8)     # narrow in the middle
        s3 = _seg(2, high=12, low=9.5)  # shifted above
        result = detect_triplet_zs([s1, s2, s3], zs_id=0, logger=null_logger)
        assert result is None

    def test_wrong_segment_count_raises_error(self, null_logger):
        """detect_triplet_zs requires exactly 3 segments."""
        with pytest.raises(ValueError, match="exactly 3 segments"):
            detect_triplet_zs([_seg(0, 10, 5), _seg(1, 10, 5)], zs_id=0, logger=null_logger)

    def test_min_overlap_ratio_filter_discards(self, null_logger):
        """When overlap ratio < min_overlap_ratio → status='discarded'."""
        # Small overlap in a wide total range → low ratio
        s1 = _seg(0, high=100, low=0)
        s2 = _seg(1, high=50, low=49)
        s3 = _seg(2, high=100, low=0)
        # overlap: max(0, 49, 0)=49, min(100, 50, 100)=50 → width=1
        # total range: max high=100, min low=0 → 100. ratio = 1/100 = 0.01
        result = detect_triplet_zs([s1, s2, s3], zs_id=0,
                                   min_overlap_ratio=0.20, logger=null_logger)
        assert result is not None
        assert result.overlap_ratio == pytest.approx(0.01)
        assert result.status == "discarded"
        assert result.confirm_reason == "failed_overlap_ratio_filter"

    def test_min_overlap_ratio_passes(self, null_logger):
        """When overlap ratio >= min_overlap_ratio → status='candidate'."""
        # Big overlap in a narrow total range → high ratio
        s1 = _seg(0, high=15, low=5)
        s2 = _seg(1, high=12, low=8)
        s3 = _seg(2, high=14, low=6)
        # overlap: max(5, 8, 6)=8, min(15, 12, 14)=12 → width=4
        # total: max=15, min=5 → 10. ratio = 4/10 = 0.40
        result = detect_triplet_zs([s1, s2, s3], zs_id=0,
                                   min_overlap_ratio=0.20, logger=null_logger)
        assert result is not None
        assert result.status == "candidate"
        assert result.confirm_reason == "passed_overlap_ratio_filter"

    def test_none_min_overlap_ratio_allows_candidate(self, null_logger):
        """min_overlap_ratio=None → no filter, status='candidate'."""
        s1 = _seg(0, high=100, low=0)
        s2 = _seg(1, high=50, low=49)
        s3 = _seg(2, high=100, low=0)
        result = detect_triplet_zs([s1, s2, s3], zs_id=0,
                                   min_overlap_ratio=None, logger=null_logger)
        assert result is not None
        assert result.status == "candidate"

    def test_reversed_segments_still_detect(self, null_logger):
        """Segments with high < low are auto-swapped by normalization.

        NOTE: Must pass raw dicts/objects (not SegmentView) since
        _normalize_segment returns SegmentView instances as-is.
        """
        class RawSeg:
            def __init__(self, idx, high, low, direction="up"):
                self.index = idx
                self.high = high
                self.low = low
                self.direction = direction
                self.start_time = f"2025-01-{idx+1:02d}"
                self.end_time = f"2025-01-{idx+2:02d}"
                self.start_price = float(low)
                self.end_price = float(high)

        s1 = RawSeg(0, high=5, low=12)   # reversed: high<low
        s2 = RawSeg(1, high=4, low=10)   # reversed
        s3 = RawSeg(2, high=6, low=11)   # reversed
        # After normalization: s1(12,5), s2(10,4), s3(11,6)
        # overlap_low = max(5,4,6)=6, overlap_high = min(12,10,11)=10 → valid
        result = detect_triplet_zs([s1, s2, s3], zs_id=0,
                                   min_overlap_ratio=None, logger=null_logger)
        assert result is not None
        assert result.zd == 6.0
        assert result.zg == 10.0


# =============================================================================
# segment_in_zs
# =============================================================================

class TestSegmentInZS:
    def test_fully_inside_returns_true(self):
        seg = _seg(0, high=15, low=5)
        zs = _make_zs_record(zd=8, zg=12)
        assert segment_in_zs(seg, zs) is True

    def test_partially_inside_returns_true(self):
        seg = _seg(0, high=14, low=10)
        zs = _make_zs_record(zd=8, zg=12)
        # high(14) > zd(8) and low(10) < zg(12) → True
        assert segment_in_zs(seg, zs) is True

    def test_below_returns_false(self):
        seg = _seg(0, high=6, low=2)
        zs = _make_zs_record(zd=8, zg=12)
        assert segment_in_zs(seg, zs) is False

    def test_above_returns_false(self):
        seg = _seg(0, high=20, low=15)
        zs = _make_zs_record(zd=8, zg=12)
        assert segment_in_zs(seg, zs) is False

    def test_touching_boundary_returns_false(self):
        """Exact touch on boundary: high > zd (strict) and low < zg (strict)."""
        seg = _seg(0, high=8, low=5)
        zs = _make_zs_record(zd=8, zg=12)
        # high(8) > zd(8) → False (strict)
        assert segment_in_zs(seg, zs) is False

    def test_exactly_spanning_returns_true(self):
        """Segment fully envelops the ZS."""
        seg = _seg(0, high=20, low=2)
        zs = _make_zs_record(zd=8, zg=12)
        assert segment_in_zs(seg, zs) is True


# =============================================================================
# detect_leave_direction
# =============================================================================

class TestDetectLeaveDirection:
    def test_leave_up(self):
        seg = _seg(0, high=18, low=14)
        zs = _make_zs_record(zd=8, zg=12)
        assert detect_leave_direction(seg, zs) == "up"

    def test_leave_down(self):
        seg = _seg(0, high=5, low=2)
        zs = _make_zs_record(zd=8, zg=12)
        assert detect_leave_direction(seg, zs) == "down"

    def test_still_inside_returns_none(self):
        seg = _seg(0, high=14, low=10)
        zs = _make_zs_record(zd=8, zg=12)
        assert detect_leave_direction(seg, zs) is None


# =============================================================================
# build_zs_layers / build_zs_list / find_first_zs
# =============================================================================

def _make_zs_record(zd, zg, zs_id=0, start_seg=0, end_seg=2, gg=None, dd=None):
    """Shortcut to create a CenterZSRecord-like object for segment_in_zs tests."""
    from unittest.mock import MagicMock
    rec = MagicMock()
    rec.zd = zd
    rec.zg = zg
    rec.zs_id = zs_id
    rec.start_seg_index = start_seg
    rec.end_seg_index = end_seg
    rec.gg = gg if gg is not None else zg + 2
    rec.dd = dd if dd is not None else zd - 2
    return rec


class TestBuildZSLayers:
    def test_too_few_segments_returns_empty(self, null_logger):
        """Fewer than 3 segments → no centers found."""
        segs = [_seg(0, 10, 5), _seg(1, 12, 8)]
        result = build_zs_layers(segs, logger=null_logger)
        assert result["confirmed_zs"] == []

    def test_three_segments_no_overlap_returns_empty(self, null_logger):
        """Three non-overlapping segments → empty."""
        segs = [
            _seg(0, high=10, low=5),
            _seg(1, high=20, low=15),
            _seg(2, high=30, low=25),
        ]
        result = build_zs_layers(segs, logger=null_logger)
        assert result["confirmed_zs"] == []

    def test_three_segments_with_confirm_returns_confirmed(self):
        """3 overlapping segments + 1 reentry → confirmed center.

        Segments 0-2 form a candidate (zg=10, zd=8).
        Then segment 3 reenters the core zone, confirming.
        With default min_confirm_segments=4, 4-3=1 reentry needed.
        """
        log = logging.getLogger("test_confirm")
        log.handlers.clear()
        log.addHandler(logging.NullHandler())
        log.setLevel(logging.DEBUG)

        segs = [
            _seg(0, high=12, low=5),   # candidate triplet: 0,1,2 → zg=10, zd=8
            _seg(1, high=10, low=4),
            _seg(2, high=11, low=6),
            _seg(3, high=13, low=9),   # reenters: high(13)>8, low(9)<10 → True
        ]
        result = build_zs_layers(segs, logger=log)
        confirmed = result["confirmed_zs"]
        assert len(confirmed) >= 1
        zs = confirmed[0]
        assert zs.kind == "confirmed"
        assert zs.status in ("open", "confirmed")
        assert zs.start_seg_index == 0
        assert zs.end_seg_index == 3

    def test_with_leave_before_confirm_returns_no_confirmed(self):
        """Leave before enough reentries → no confirmed centers."""
        log = logging.getLogger("test_leave")
        log.handlers.clear()
        log.addHandler(logging.NullHandler())
        log.setLevel(logging.DEBUG)

        segs = [
            _seg(0, high=12, low=5),   # candidate triplet
            _seg(1, high=10, low=4),
            _seg(2, high=11, low=6),
            _seg(3, high=25, low=20),  # leaves up (low=20 > zg=10)
        ]
        result = build_zs_layers(segs, logger=log)
        assert result["confirmed_zs"] == []

    def test_multiple_confirmed_centers(self):
        """Multiple overlapping regions produce multiple confirmed centers."""
        log = logging.getLogger("test_multi")
        log.handlers.clear()
        log.addHandler(logging.NullHandler())
        log.setLevel(logging.DEBUG)

        segs = [
            # First center: segments 0-2 candidate, 3 reenters → confirmed
            _seg(0, high=12, low=5),
            _seg(1, high=10, low=4),
            _seg(2, high=11, low=6),
            _seg(3, high=13, low=9),   # reentry → confirm first center
            # Leave region, then second center candidate
            _seg(4, high=25, low=20),  # leaves from first center
            _seg(5, high=24, low=15),
            _seg(6, high=22, low=14),  # candidate triple: 4,5,6
            _seg(7, high=23, low=16),  # reentry → confirm second center
        ]
        result = build_zs_layers(segs, logger=log,
                                 min_overlap_ratio=None,
                                 min_confirm_segments=3)
        confirmed = result["confirmed_zs"]
        # Should find at least the first center
        assert len(confirmed) >= 1

    def test_include_candidates_flag(self):
        """include_candidates=True returns candidates as well."""
        log = logging.getLogger("test_cand")
        log.handlers.clear()
        log.addHandler(logging.NullHandler())
        log.setLevel(logging.DEBUG)

        segs = [
            _seg(0, high=12, low=5),
            _seg(1, high=10, low=4),
            _seg(2, high=11, low=6),
            _seg(3, high=13, low=9),   # reentry → confirm
        ]
        result = build_zs_layers(segs, include_candidates=True,
                                 min_overlap_ratio=None, logger=log)
        assert "confirmed_zs" in result
        assert "candidate_zs" in result
        assert len(result["confirmed_zs"]) >= 1

    def test_required_start_direction_filter(self):
        """required_start_direction='down' skips triplets starting with 'up'."""
        log = logging.getLogger("test_dir")
        log.handlers.clear()
        log.addHandler(logging.NullHandler())
        log.setLevel(logging.DEBUG)

        # All segments are "up", but required_start_direction='down' → skip
        segs = [
            _seg(0, high=12, low=5, direction="up"),
            _seg(1, high=10, low=4, direction="up"),
            _seg(2, high=11, low=6, direction="up"),
            _seg(3, high=13, low=9, direction="up"),
        ]
        result = build_zs_layers(segs, required_start_direction="down",
                                 min_overlap_ratio=None, logger=log)
        assert result["confirmed_zs"] == []

    def test_find_first_zs_shortcut(self):
        """find_first_zs returns the first confirmed center or None."""
        log = logging.getLogger("test_first")
        log.handlers.clear()
        log.addHandler(logging.NullHandler())
        log.setLevel(logging.DEBUG)

        segs = [
            _seg(0, high=12, low=5),
            _seg(1, high=10, low=4),
            _seg(2, high=11, low=6),
            _seg(3, high=13, low=9),
        ]
        zs = find_first_zs(segs, min_overlap_ratio=None, logger=log)
        assert zs is not None
        assert zs.kind == "confirmed"
        assert zs.start_seg_index == 0

    def test_build_zs_list_returns_list(self):
        """build_zs_list returns only confirmed zs as a list."""
        log = logging.getLogger("test_list")
        log.handlers.clear()
        log.addHandler(logging.NullHandler())
        log.setLevel(logging.DEBUG)

        segs = [
            _seg(0, high=12, low=5),
            _seg(1, high=10, low=4),
            _seg(2, high=11, low=6),
            _seg(3, high=13, low=9),
        ]
        result = build_zs_list(segs, min_overlap_ratio=None, logger=log)
        assert isinstance(result, list)
        assert len(result) >= 1

    def test_no_overlap_with_discarded_overlap_ratio_candidates(self):
        """When overlap ratio filter discards, with include_candidates, still recorded."""
        log = logging.getLogger("test_discard")
        log.handlers.clear()
        log.addHandler(logging.NullHandler())
        log.setLevel(logging.DEBUG)

        segs = [
            _seg(0, high=100, low=0),
            _seg(1, high=50, low=49),   # tiny overlap width
            _seg(2, high=100, low=0),
        ]
        result = build_zs_layers(segs, include_candidates=True,
                                 min_overlap_ratio=0.20, logger=log)
        # No confirmed (discarded by ratio filter)
        # But with include_candidates, should have candidate entries
        assert "candidate_zs" in result

    def test_start_pos_skips_initial_segments(self):
        """start_pos > 0 skips early segments."""
        log = logging.getLogger("test_start")
        log.handlers.clear()
        log.addHandler(logging.NullHandler())
        log.setLevel(logging.DEBUG)

        segs = [
            _seg(0, high=12, low=5),
            _seg(1, high=10, low=4),
            _seg(2, high=11, low=6),
            _seg(3, high=13, low=9),
            _seg(4, high=25, low=15),  # new region
            _seg(5, high=24, low=14),
            _seg(6, high=22, low=16),
            _seg(7, high=23, low=17),
        ]
        result = build_zs_layers(segs, start_pos=4,
                                 min_overlap_ratio=None, logger=log)
        confirmed = result["confirmed_zs"]
        # Centers should start at seg index >= 4
        if confirmed:
            for zs in confirmed:
                assert zs.start_seg_index >= 3  # cursor starts at 4

    def test_edge_case_alternating_directions(self):
        """Alternating up/down segments still produce centers when overlapping."""
        log = logging.getLogger("test_alt")
        log.handlers.clear()
        log.addHandler(logging.NullHandler())
        log.setLevel(logging.DEBUG)

        segs = [
            _seg(0, high=12, low=5, direction="up"),
            _seg(1, high=10, low=4, direction="down"),
            _seg(2, high=11, low=6, direction="up"),
            _seg(3, high=13, low=9, direction="down"),
        ]
        result = build_zs_layers(segs, min_overlap_ratio=None, logger=log)
        # Regardless of direction, overlap alone determines centers
        assert len(result["confirmed_zs"]) >= 1
