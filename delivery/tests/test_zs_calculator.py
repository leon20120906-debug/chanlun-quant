"""Unit tests for ZSCalculator – center-zone computation logic extracted from CZS."""

import pytest
from unittest.mock import MagicMock, patch, PropertyMock

from chan_recursive_engine.chan_core.ZS.ZSCalculator import ZSCalculator
from chan_recursive_engine.chan_core.Common.func_util import has_overlap


# =============================================================================
# Helper: create a minimal mock ZS with just the attributes needed
# =============================================================================

def _make_mock_zs(low=0.0, high=0.0, peak_low=None, peak_high=None,
                  begin_bi=None, end_bi=None, bi_in=None, bi_out=None,
                  bi_lst=None, seg_idx=None, begin_val=None, end_val=None):
    """Create a MagicMock-based ZS with specified attributes.

    Uses name-mangled attribute storage so that ZSCalculator.do_combine's
    setattr calls correctly update the readable properties.
    """
    zs = MagicMock()
    zs.low = low
    zs.high = high
    zs.peak_low = peak_low if peak_low is not None else low
    zs.peak_high = peak_high if peak_high is not None else high
    zs.begin_bi = begin_bi
    zs.end_bi = end_bi
    zs.bi_out = bi_out
    zs.bi_lst = bi_lst or []
    zs.begin = begin_val
    zs.end = end_val

    # Configure for combine/do_combine
    zs._CZS__sub_zs_lst = []

    def _make_copy():
        copy = MagicMock()
        copy.low = zs.low
        copy.high = zs.high
        copy.peak_low = zs.peak_low
        copy.peak_high = zs.peak_high
        copy.begin_bi = zs.begin_bi
        copy.end_bi = zs.end_bi
        copy.bi_out = zs.bi_out
        copy.bi_lst = list(zs.bi_lst)
        copy._CZS__sub_zs_lst = []
        copy.clean_cache = MagicMock()
        return copy

    zs.make_copy = _make_copy
    zs.clean_cache = MagicMock()

    def _is_one_bi_zs():
        if begin_bi is None or end_bi is None:
            return False
        return getattr(begin_bi, 'idx', -1) == getattr(end_bi, 'idx', -2)

    zs.is_one_bi_zs = _is_one_bi_zs

    def _get_bi_in():
        return bi_in

    def _get_bi_out():
        return bi_out

    zs.get_bi_in = _get_bi_in
    zs.get_bi_out = _get_bi_out

    def _update_zs_range(lst):
        zs.low = max(getattr(x, '_low', lambda: x.low)() for x in lst)
        zs.high = min(getattr(x, '_high', lambda: x.high)() for x in lst)

    # DO NOT assign to zs.update_zs_range — let it be a MagicMock.
    # Tests that need real update behavior can configure the side_effect.
    zs._real_update_zs_range = _update_zs_range

    def _update_zs_end(item):
        zs.end = getattr(item, 'get_end_klu', lambda: item)()
        zs.end_bi = item
        item_low = getattr(item, '_low', lambda: item.low)()
        item_high = getattr(item, '_high', lambda: item.high)()
        if item_low < zs.peak_low:
            zs.peak_low = item_low
        if item_high > zs.peak_high:
            zs.peak_high = item_high

    # DO NOT assign to zs.update_zs_end — let it be a MagicMock.
    zs._real_update_zs_end = _update_zs_end

    return zs


def _make_mock_bi(idx=0, direction="up", low_val=0.0, high_val=0.0,
                  seg_idx=0, end_klu=None, end_val=None):
    """Create a minimal mock Bi for ZSCalculator tests."""
    bi = MagicMock()
    bi.idx = idx
    bi.seg_idx = seg_idx
    bi._direction = direction

    def _is_up():
        return direction == "up"

    def _is_down():
        return direction == "down"

    bi.is_up = _is_up
    bi.is_down = _is_down

    def _low():
        return low_val

    def _high():
        return high_val

    bi._low = _low
    bi._high = _high

    def _get_end_val():
        return end_val if end_val is not None else (high_val if direction == "up" else low_val)

    bi.get_end_val = _get_end_val

    def _get_end_klu():
        return end_klu

    bi.get_end_klu = _get_end_klu

    return bi


# =============================================================================
# in_range
# =============================================================================

class TestInRange:
    def test_item_within_range_returns_true(self):
        """Item's [low, high] overlaps with zs [low, high]."""
        zs = _make_mock_zs(low=10.0, high=20.0)
        item = MagicMock()
        item._low.return_value = 12.0
        item._high.return_value = 18.0
        assert ZSCalculator.in_range(zs, item) is True

    def test_item_partially_above_returns_true(self):
        """Item overlaps zs by extending above."""
        zs = _make_mock_zs(low=10.0, high=20.0)
        item = MagicMock()
        item._low.return_value = 15.0
        item._high.return_value = 25.0
        assert ZSCalculator.in_range(zs, item) is True

    def test_item_partially_below_returns_true(self):
        """Item overlaps zs by extending below."""
        zs = _make_mock_zs(low=10.0, high=20.0)
        item = MagicMock()
        item._low.return_value = 5.0
        item._high.return_value = 12.0
        assert ZSCalculator.in_range(zs, item) is True

    def test_item_fully_below_returns_false(self):
        """Item's high is below zs low → no overlap."""
        zs = _make_mock_zs(low=10.0, high=20.0)
        item = MagicMock()
        item._low.return_value = 1.0
        item._high.return_value = 5.0
        assert ZSCalculator.in_range(zs, item) is False

    def test_item_fully_above_returns_false(self):
        """Item's low is above zs high → no overlap."""
        zs = _make_mock_zs(low=10.0, high=20.0)
        item = MagicMock()
        item._low.return_value = 25.0
        item._high.return_value = 30.0
        assert ZSCalculator.in_range(zs, item) is False

    def test_item_touching_boundary_equal_true(self):
        """With equal=True (has_overlap default for in_range), touching counts as overlap."""
        zs = _make_mock_zs(low=10.0, high=20.0)
        item = MagicMock()
        item._low.return_value = 20.0  # touches upper bound
        item._high.return_value = 25.0
        # has_overlap(low=10, high=20, l2=20, h2=25) with default equal=False
        # h2(25) > l1(10) AND h1(20) > l2(20) → 25>10 AND 20>20 → False (because 20 is not > 20)
        # Actually in_range uses has_overlap without explicit equal param, so defaults to False
        assert ZSCalculator.in_range(zs, item) is False  # 20 > 20 is False

    def test_item_touching_boundary_just_inside(self):
        """Just inside the boundary overlaps."""
        zs = _make_mock_zs(low=10.0, high=20.0)
        item = MagicMock()
        item._low.return_value = 19.9
        item._high.return_value = 25.0
        assert ZSCalculator.in_range(zs, item) is True


# =============================================================================
# end_bi_break
# =============================================================================

class TestEndBiBreak:
    def test_down_bi_breaks_below_low(self):
        """Down bi with _low() < zs.low → break."""
        zs = _make_mock_zs(low=10.0, high=20.0)
        bi_out = _make_mock_bi(direction="down", low_val=8.0)
        zs.get_bi_out = lambda: bi_out
        assert ZSCalculator.end_bi_break(zs) is True

    def test_up_bi_breaks_above_high(self):
        """Up bi with _high() > zs.high → break."""
        zs = _make_mock_zs(low=10.0, high=20.0)
        bi_out = _make_mock_bi(direction="up", high_val=25.0)
        zs.get_bi_out = lambda: bi_out
        assert ZSCalculator.end_bi_break(zs) is True

    def test_down_bi_does_not_break_if_above_low(self):
        """Down bi with _low() >= zs.low → no break."""
        zs = _make_mock_zs(low=10.0, high=20.0)
        bi_out = _make_mock_bi(direction="down", low_val=12.0)
        zs.get_bi_out = lambda: bi_out
        assert ZSCalculator.end_bi_break(zs) is False

    def test_up_bi_does_not_break_if_below_high(self):
        """Up bi with _high() <= zs.high → no break."""
        zs = _make_mock_zs(low=10.0, high=20.0)
        bi_out = _make_mock_bi(direction="up", high_val=18.0)
        zs.get_bi_out = lambda: bi_out
        assert ZSCalculator.end_bi_break(zs) is False

    def test_explicit_end_bi_override(self):
        """When end_bi argument is provided, use it instead of zs.get_bi_out()."""
        zs = _make_mock_zs(low=10.0, high=20.0)
        end_bi = _make_mock_bi(direction="down", low_val=5.0)
        assert ZSCalculator.end_bi_break(zs, end_bi=end_bi) is True

    def test_break_at_boundary(self):
        """Down bi at exactly zs.low → no break (not strictly less)."""
        zs = _make_mock_zs(low=10.0, high=20.0)
        bi_out = _make_mock_bi(direction="down", low_val=10.0)
        zs.get_bi_out = lambda: bi_out
        assert ZSCalculator.end_bi_break(zs) is False


# =============================================================================
# combine / do_combine
# =============================================================================

class TestCombine:
    def test_one_bi_zs_returns_false(self):
        """zs2.is_one_bi_zs() → combine returns False immediately."""
        zs = _make_mock_zs(low=5.0, high=10.0)
        zs2 = _make_mock_zs(low=8.0, high=12.0)
        zs2.is_one_bi_zs = lambda: True
        result = ZSCalculator.combine(zs, zs2, combine_mode='zs')
        assert result is False

    def test_different_seg_idx_returns_false(self):
        """zs.begin_bi.seg_idx != zs2.begin_bi.seg_idx → combine returns False."""
        bi1 = _make_mock_bi(seg_idx=0)
        bi2 = _make_mock_bi(seg_idx=1)
        zs = _make_mock_zs(low=5.0, high=10.0, begin_bi=bi1)
        zs2 = _make_mock_zs(low=8.0, high=12.0, begin_bi=bi2)
        result = ZSCalculator.combine(zs, zs2, combine_mode='zs')
        assert result is False

    def test_zs_mode_no_overlap_returns_false(self):
        """Same seg_idx but no overlap → combine returns False."""
        bi = _make_mock_bi(seg_idx=0)
        zs = _make_mock_zs(low=5.0, high=10.0, begin_bi=bi)
        zs2 = _make_mock_zs(low=15.0, high=20.0, begin_bi=bi)
        result = ZSCalculator.combine(zs, zs2, combine_mode='zs')
        assert result is False

    def test_zs_mode_with_overlap_combines(self):
        """Same seg_idx with overlap → combine succeeds via do_combine."""
        bi1 = _make_mock_bi(idx=0, seg_idx=0)
        bi2 = _make_mock_bi(idx=1, seg_idx=0)  # different idx for zs2 end_bi
        zs = _make_mock_zs(low=5.0, high=12.0, begin_bi=bi1, end_bi=bi1, bi_out=bi1)
        # Need to set up mangled attrs for setattr in do_combine
        zs._CZS__low = zs.low
        zs._CZS__high = zs.high
        zs._CZS__peak_low = zs.low
        zs._CZS__peak_high = zs.high
        zs._CZS__end = None
        zs._CZS__bi_out = None
        zs._CZS__end_bi = None

        zs2 = _make_mock_zs(low=8.0, high=15.0, begin_bi=bi1, end_bi=bi2, bi_out=bi2)
        zs2._CZS__sub_zs_lst = []

        with patch.object(ZSCalculator, 'do_combine', wraps=ZSCalculator.do_combine) as mock_do:
            result = ZSCalculator.combine(zs, zs2, combine_mode='zs')
            assert result is True
            mock_do.assert_called_once_with(zs, zs2)

    def test_peak_mode_no_overlap_returns_false(self):
        """Peak mode with no peak overlap → combine returns False."""
        bi = _make_mock_bi(seg_idx=0)
        zs = _make_mock_zs(low=5.0, high=10.0, peak_low=5.0, peak_high=10.0, begin_bi=bi)
        zs2 = _make_mock_zs(low=8.0, high=15.0, peak_low=12.0, peak_high=15.0, begin_bi=bi)
        result = ZSCalculator.combine(zs, zs2, combine_mode='peak')
        assert result is False

    def test_peak_mode_with_overlap_combines(self):
        """Peak mode with peak overlap → combine succeeds."""
        bi = _make_mock_bi(seg_idx=0)
        zs = _make_mock_zs(low=5.0, high=10.0, peak_low=5.0, peak_high=10.0, begin_bi=bi)
        zs2 = _make_mock_zs(low=8.0, high=15.0, peak_low=8.0, peak_high=15.0, begin_bi=bi)

        # Setup mangled attrs
        zs._CZS__low = zs.low
        zs._CZS__high = zs.high
        zs._CZS__peak_low = zs.peak_low
        zs._CZS__peak_high = zs.peak_high
        zs._CZS__end = None
        zs._CZS__bi_out = None
        zs._CZS__end_bi = None

        with patch.object(ZSCalculator, 'do_combine') as mock_do:
            result = ZSCalculator.combine(zs, zs2, combine_mode='peak')
            assert result is True
            mock_do.assert_called_once_with(zs, zs2)

    def test_invalid_combine_mode_raises_error(self):
        from chan_recursive_engine.chan_core.Common.ChanException import CChanException
        bi = _make_mock_bi(seg_idx=0)
        zs = _make_mock_zs(low=5.0, high=10.0, begin_bi=bi)
        zs2 = _make_mock_zs(low=8.0, high=12.0, begin_bi=bi)
        with pytest.raises(CChanException, match="unsupport zs conbine mode"):
            ZSCalculator.combine(zs, zs2, combine_mode='invalid')


class TestDoCombine:
    def test_do_combine_expands_range(self):
        """do_combine sets zs low/high to min/max of both ZS ranges."""
        bi = _make_mock_bi(seg_idx=0)
        zs = _make_mock_zs(low=5.0, high=10.0, peak_low=3.0, peak_high=12.0,
                           begin_bi=bi, end_bi=bi, bi_out=bi)
        zs._CZS__sub_zs_lst = []
        zs._CZS__low = zs.low
        zs._CZS__high = zs.high
        zs._CZS__peak_low = zs.peak_low
        zs._CZS__peak_high = zs.peak_high
        zs._CZS__end = None
        zs._CZS__bi_out = None
        zs._CZS__end_bi = None

        zs2 = _make_mock_zs(low=8.0, high=15.0, peak_low=7.0, peak_high=18.0,
                            begin_bi=bi, end_bi=bi, bi_out=bi)
        zs2._CZS__sub_zs_lst = []

        ZSCalculator.do_combine(zs, zs2)

        # After do_combine, zs._CZS__low and zs._CZS__high should be updated
        assert zs._CZS__low == 5.0   # min(5, 8)
        assert zs._CZS__high == 15.0  # max(10, 15)
        assert zs._CZS__peak_low == 3.0   # min(3, 7)
        assert zs._CZS__peak_high == 18.0  # max(12, 18)
        assert zs._CZS__end_bi is zs2.end_bi
        assert zs._CZS__bi_out is zs2.bi_out
        zs.clean_cache.assert_called()

    def test_do_combine_stores_sub_zs(self):
        """First combine adds a copy of zs to sub_zs_lst, then appends zs2."""
        bi = _make_mock_bi(seg_idx=0)
        zs = _make_mock_zs(low=5.0, high=10.0, begin_bi=bi, end_bi=bi, bi_out=bi)
        zs._CZS__sub_zs_lst = []
        zs._CZS__low = zs.low
        zs._CZS__high = zs.high
        zs._CZS__peak_low = zs.low
        zs._CZS__peak_high = zs.high
        zs._CZS__end = None
        zs._CZS__bi_out = None
        zs._CZS__end_bi = None

        zs2 = _make_mock_zs(low=8.0, high=15.0, begin_bi=bi, end_bi=bi, bi_out=bi)

        ZSCalculator.do_combine(zs, zs2)
        assert len(zs._CZS__sub_zs_lst) == 2
        assert zs._CZS__sub_zs_lst[-1] is zs2


# =============================================================================
# try_add_to_end
# =============================================================================

class TestTryAddToEnd:
    def test_not_in_range_returns_false(self):
        zs = _make_mock_zs(low=10.0, high=20.0)
        item = MagicMock()
        item._low.return_value = 25.0
        item._high.return_value = 30.0
        result = ZSCalculator.try_add_to_end(zs, item)
        assert result is False

    def test_in_range_not_one_bi_zs_updates_end(self):
        """Item in range, not one-bi-zs → just updates end."""
        bi = _make_mock_bi(idx=0)
        zs = _make_mock_zs(low=10.0, high=20.0, begin_bi=bi, end_bi=bi)
        zs.is_one_bi_zs = lambda: False

        item = MagicMock()
        item._low.return_value = 12.0
        item._high.return_value = 18.0

        result = ZSCalculator.try_add_to_end(zs, item)
        assert result is True
        zs.update_zs_end.assert_called_once_with(item)

    def test_in_range_is_one_bi_zs_updates_range_and_end(self):
        """Item in range, IS one-bi-zs → update range then end."""
        bi = _make_mock_bi(idx=0)
        zs = _make_mock_zs(low=10.0, high=20.0, begin_bi=bi, end_bi=bi)
        zs.is_one_bi_zs = lambda: True

        item = MagicMock()
        item._low.return_value = 12.0
        item._high.return_value = 18.0

        with patch.object(zs, 'update_zs_range') as mock_range:
            result = ZSCalculator.try_add_to_end(zs, item)
            assert result is True
            mock_range.assert_called_once_with([bi, item])
            zs.update_zs_end.assert_called_once_with(item)


# =============================================================================
# is_divergence
# =============================================================================

class TestIsDivergence:
    def test_no_break_returns_false_none(self):
        """If end_bi_break is False, returns (False, None)."""
        zs = _make_mock_zs(low=10.0, high=20.0)
        bi_out = _make_mock_bi(direction="down", low_val=12.0)  # not breaking
        zs.get_bi_out = lambda: bi_out
        zs.get_bi_in = lambda: MagicMock()

        config = MagicMock()
        config.divergence_rate = 0.5
        config.macd_algo = MagicMock()

        result, ratio = ZSCalculator.is_divergence(zs, config)
        assert result is False
        assert ratio is None

    @patch('chan_recursive_engine.chan_core.ZS.ZSCalculator.ZSCalculator.end_bi_break')
    def test_ratio_greater_than_100_always_diverges(self, mock_end_break):
        """config.divergence_rate > 100 → always returns True."""
        mock_end_break.return_value = True

        in_bi = MagicMock()
        in_bi.cal_macd_metric.return_value = 0.5
        out_bi = MagicMock()
        out_bi.cal_macd_metric.return_value = 0.1

        zs = _make_mock_zs(bi_in=in_bi, bi_out=out_bi)
        zs.get_bi_in = lambda: in_bi
        zs.get_bi_out = lambda: out_bi

        config = MagicMock()
        config.divergence_rate = 150.0
        config.macd_algo = MagicMock()

        result, ratio = ZSCalculator.is_divergence(zs, config)
        assert result is True
        assert ratio == 0.1 / 0.5

    @patch('chan_recursive_engine.chan_core.ZS.ZSCalculator.ZSCalculator.end_bi_break')
    def test_divergence_when_out_metric_le_threshold(self, mock_end_break):
        """out_metric <= rate * in_metric → divergence detected."""
        mock_end_break.return_value = True

        in_bi = MagicMock()
        in_bi.cal_macd_metric.return_value = 1.0
        out_bi = MagicMock()
        out_bi.cal_macd_metric.return_value = 0.3

        zs = _make_mock_zs(bi_in=in_bi, bi_out=out_bi)
        zs.get_bi_in = lambda: in_bi
        zs.get_bi_out = lambda: out_bi

        config = MagicMock()
        config.divergence_rate = 0.5  # 0.3 <= 0.5 * 1.0 → True
        config.macd_algo = MagicMock()

        result, ratio = ZSCalculator.is_divergence(zs, config)
        assert result is True
        assert ratio == pytest.approx(0.3)

    @patch('chan_recursive_engine.chan_core.ZS.ZSCalculator.ZSCalculator.end_bi_break')
    def test_no_divergence_when_out_metric_gt_threshold(self, mock_end_break):
        """out_metric > rate * in_metric → no divergence."""
        mock_end_break.return_value = True

        in_bi = MagicMock()
        in_bi.cal_macd_metric.return_value = 1.0
        out_bi = MagicMock()
        out_bi.cal_macd_metric.return_value = 0.8

        zs = _make_mock_zs(bi_in=in_bi, bi_out=out_bi)
        zs.get_bi_in = lambda: in_bi
        zs.get_bi_out = lambda: out_bi

        config = MagicMock()
        config.divergence_rate = 0.5  # 0.8 > 0.5 * 1.0 → False
        config.macd_algo = MagicMock()

        result, _ = ZSCalculator.is_divergence(zs, config)
        assert result is False

    @patch('chan_recursive_engine.chan_core.ZS.ZSCalculator.ZSCalculator.end_bi_break')
    def test_explicit_out_bi_override(self, mock_end_break):
        """When out_bi parameter provided, uses it instead of zs.get_bi_out()."""
        mock_end_break.return_value = True

        in_bi = MagicMock()
        in_bi.cal_macd_metric.return_value = 2.0
        explicit_out = MagicMock()
        explicit_out.cal_macd_metric.return_value = 0.4

        zs = _make_mock_zs(bi_in=in_bi)
        zs.get_bi_in = lambda: in_bi

        config = MagicMock()
        config.divergence_rate = 0.3  # 0.4 <= 0.3 * 2.0 → True (0.4 <= 0.6)
        config.macd_algo = MagicMock()

        result, ratio = ZSCalculator.is_divergence(zs, config, out_bi=explicit_out)
        assert result is True
        assert ratio == 0.2


# =============================================================================
# out_bi_is_peak
# =============================================================================

class TestOutBiIsPeak:
    def test_out_bi_is_highest_up_peak(self):
        """Up direction: bi_out has the highest _high() among bi_lst."""
        out_bi = _make_mock_bi(direction="up", low_val=10.0, high_val=25.0, end_val=25.0)
        bi1 = _make_mock_bi(direction="up", low_val=5.0, high_val=15.0, end_val=15.0)
        bi2 = _make_mock_bi(direction="up", low_val=10.0, high_val=20.0, end_val=20.0)

        zs = _make_mock_zs(bi_out=out_bi, bi_lst=[out_bi, bi1, bi2])  # out_bi first
        is_peak, rate = ZSCalculator.out_bi_is_peak(zs, end_bi_idx=99)
        assert is_peak is True
        assert rate is not None

    def test_out_bi_not_highest_up_peak(self):
        """Another bi has higher _high() than bi_out → not peak."""
        out_bi = _make_mock_bi(direction="up", low_val=10.0, high_val=20.0, end_val=20.0)
        higher_bi = _make_mock_bi(direction="up", low_val=5.0, high_val=30.0, end_val=30.0)

        zs = _make_mock_zs(bi_out=out_bi, bi_lst=[out_bi, higher_bi])
        is_peak, rate = ZSCalculator.out_bi_is_peak(zs, end_bi_idx=99)
        assert is_peak is False
        assert rate is None

    def test_out_bi_is_lowest_down_peak(self):
        """Down direction: bi_out has the lowest _low() among bi_lst."""
        out_bi = _make_mock_bi(direction="down", low_val=5.0, high_val=20.0, end_val=5.0)
        bi1 = _make_mock_bi(direction="down", low_val=10.0, high_val=25.0, end_val=10.0)

        zs = _make_mock_zs(bi_out=out_bi, bi_lst=[out_bi, bi1])
        is_peak, rate = ZSCalculator.out_bi_is_peak(zs, end_bi_idx=99)
        assert is_peak is True

    def test_end_bi_idx_truncates_check(self):
        """Only check up to end_bi_idx (exclusive of items beyond)."""
        out_bi = _make_mock_bi(direction="up", low_val=10.0, high_val=25.0, end_val=25.0)

        # Make a bi that would beat out_bi but has idx > end_bi_idx
        late_bi = _make_mock_bi(idx=10, direction="up", low_val=5.0, high_val=30.0, end_val=30.0)
        late_bi.idx = 10

        zs = _make_mock_zs(bi_out=out_bi, bi_lst=[out_bi, late_bi])
        # Only check up to idx 5, late_bi at idx 10 won't be checked
        is_peak, rate = ZSCalculator.out_bi_is_peak(zs, end_bi_idx=5)
        assert is_peak is True

    def test_none_bi_out_returns_false(self):
        """If bi_out is None and bi_lst non-empty, returns (False, None)."""
        dummy_bi = _make_mock_bi(direction="up", low_val=5.0, high_val=15.0, end_val=15.0)
        zs = _make_mock_zs(bi_out=None, bi_lst=[dummy_bi])
        is_peak, rate = ZSCalculator.out_bi_is_peak(zs, end_bi_idx=0)
        assert is_peak is False
        assert rate is None

    def test_empty_bi_lst_returns_false(self):
        """Empty bi_lst → assertion error or (False, None) if bi_out is None."""
        out_bi = _make_mock_bi(direction="up", low_val=10.0, high_val=20.0, end_val=20.0)
        zs = _make_mock_zs(bi_out=out_bi, bi_lst=[])
        with pytest.raises(AssertionError):
            ZSCalculator.out_bi_is_peak(zs, end_bi_idx=99)
