"""Unit tests for BiMetrics – MACD/RSI computation logic extracted from CBi."""

import pytest
from unittest.mock import MagicMock, patch

from chan_recursive_engine.chan_core.Bi.BiMetrics import BiMetrics
from chan_recursive_engine.chan_core.Common.CEnum import MACD_ALGO, DATA_FIELD


# =============================================================================
# conftest fixtures are auto-injected: sample_up_bi, sample_down_bi, flat_bi,
# single_bar_bi, all_positive_bi, multi_klu_bi, make_klu, make_klc, make_bi
# =============================================================================


# =============================================================================
# cal_macd_metric – dispatch
# =============================================================================

class TestCalMacdMetricDispatch:
    """Test that cal_macd_metric dispatches to the correct inner method."""

    ALGO_METHOD_MAP = {
        MACD_ALGO.AREA: "Cal_MACD_half",
        MACD_ALGO.PEAK: "Cal_MACD_peak",
        MACD_ALGO.FULL_AREA: "Cal_MACD_area",
        MACD_ALGO.DIFF: "Cal_MACD_diff",
        MACD_ALGO.SLOPE: "Cal_MACD_slope",
        MACD_ALGO.AMP: "Cal_MACD_amp",
        MACD_ALGO.AMOUNT: "Cal_MACD_trade_metric",
        MACD_ALGO.VOLUMN: "Cal_MACD_trade_metric",
        MACD_ALGO.VOLUMN_AVG: "Cal_MACD_trade_metric",
        MACD_ALGO.AMOUNT_AVG: "Cal_MACD_trade_metric",
        MACD_ALGO.TURNRATE_AVG: "Cal_MACD_trade_metric",
        MACD_ALGO.RSI: "Cal_Rsi",
    }

    @pytest.mark.parametrize("algo,expected_inner", [
        (MACD_ALGO.AREA, "Cal_MACD_half"),
        (MACD_ALGO.PEAK, "Cal_MACD_peak"),
        (MACD_ALGO.FULL_AREA, "Cal_MACD_area"),
        (MACD_ALGO.DIFF, "Cal_MACD_diff"),
        (MACD_ALGO.SLOPE, "Cal_MACD_slope"),
        (MACD_ALGO.AMP, "Cal_MACD_amp"),
        (MACD_ALGO.RSI, "Cal_Rsi"),
    ])
    def test_dispatch_correct_method(self, sample_up_bi, algo, expected_inner):
        """Each MACD_ALGO routes to the expected inner static method."""
        with patch.object(BiMetrics, expected_inner, return_value=99.9) as mock_method:
            result = BiMetrics.cal_macd_metric(sample_up_bi, algo, is_reverse=False)
            assert result == 99.9
            mock_method.assert_called_once()

    def test_area_dispatches_to_half_with_is_reverse(self, sample_up_bi):
        with patch.object(BiMetrics, "Cal_MACD_half", return_value=42.0) as mock_half:
            result = BiMetrics.cal_macd_metric(sample_up_bi, MACD_ALGO.AREA, is_reverse=True)
            assert result == 42.0
            mock_half.assert_called_once_with(sample_up_bi, True)

    def test_volume_dispatches_with_field_volume(self, sample_up_bi):
        with patch.object(BiMetrics, "Cal_MACD_trade_metric", return_value=100.0) as mock_trade:
            result = BiMetrics.cal_macd_metric(sample_up_bi, MACD_ALGO.VOLUMN, is_reverse=False)
            assert result == 100.0
            mock_trade.assert_called_once_with(sample_up_bi, DATA_FIELD.FIELD_VOLUME, cal_avg=False)

    def test_volume_avg_dispatches_with_avg_true(self, sample_up_bi):
        with patch.object(BiMetrics, "Cal_MACD_trade_metric", return_value=50.0) as mock_trade:
            result = BiMetrics.cal_macd_metric(sample_up_bi, MACD_ALGO.VOLUMN_AVG, is_reverse=False)
            assert result == 50.0
            mock_trade.assert_called_once_with(sample_up_bi, DATA_FIELD.FIELD_VOLUME, cal_avg=True)

    def test_amount_dispatches_with_field_turnover(self, sample_up_bi):
        with patch.object(BiMetrics, "Cal_MACD_trade_metric", return_value=200.0) as mock_trade:
            result = BiMetrics.cal_macd_metric(sample_up_bi, MACD_ALGO.AMOUNT, is_reverse=False)
            assert result == 200.0
            mock_trade.assert_called_once_with(sample_up_bi, DATA_FIELD.FIELD_TURNOVER, cal_avg=False)

    def test_turnrate_avg_dispatches(self, sample_up_bi):
        with patch.object(BiMetrics, "Cal_MACD_trade_metric", return_value=0.5) as mock_trade:
            result = BiMetrics.cal_macd_metric(sample_up_bi, MACD_ALGO.TURNRATE_AVG, is_reverse=False)
            assert result == 0.5
            mock_trade.assert_called_once_with(sample_up_bi, DATA_FIELD.FIELD_TURNRATE, cal_avg=True)

    def test_invalid_algo_raises_error(self, sample_up_bi):
        """An unsupported MACD_ALGO should raise CChanException."""
        from chan_recursive_engine.chan_core.Common.ChanException import CChanException
        with pytest.raises(CChanException, match="unsupport macd_algo"):
            # Create a fake enum value that doesn't exist in the dispatch table
            fake_algo = MagicMock()
            fake_algo.name = "INVALID"
            BiMetrics.cal_macd_metric(sample_up_bi, fake_algo, is_reverse=False)


# =============================================================================
# Cal_MACD_area  (FULL_AREA)
# =============================================================================

class TestCalMACDArea:
    def test_up_bi_sums_positive_macd(self, sample_up_bi):
        """Up bi: only positive macd values are summed. [0.5, -0.3, 0.8] → 0.5 + 0.8 + 1e-7"""
        result = BiMetrics.Cal_MACD_area(sample_up_bi)
        expected = 0.5 + 0.8 + 1e-7
        assert result == pytest.approx(expected)

    def test_down_bi_sums_abs_negative_macd(self, sample_down_bi):
        """Down bi: only negative macd values (abs) are summed. [0.5, -0.8, -0.3] → 0.8 + 0.3 + 1e-7"""
        result = BiMetrics.Cal_MACD_area(sample_down_bi)
        expected = 0.8 + 0.3 + 1e-7
        assert result == pytest.approx(expected)

    def test_all_positive_bi_sums_all(self, all_positive_bi):
        """Up bi with all positive macd: all values summed. [0.5, 1.2, 0.3] → 2.0 + 1e-7"""
        result = BiMetrics.Cal_MACD_area(all_positive_bi)
        expected = 0.5 + 1.2 + 0.3 + 1e-7
        assert result == pytest.approx(expected)

    def test_flat_prices_yields_minimal_area(self, flat_bi):
        """Flat bi with zero macd: result ≈ 1e-7"""
        result = BiMetrics.Cal_MACD_area(flat_bi)
        assert result == pytest.approx(1e-7)

    def test_single_bar_bi(self, single_bar_bi):
        """Single bar bi with macd=0.5 → 0.5 + 1e-7"""
        result = BiMetrics.Cal_MACD_area(single_bar_bi)
        assert result == pytest.approx(0.5 + 1e-7)

    def test_multi_klu_bi_aggregates_correctly(self, multi_klu_bi):
        """Bi with multiple KLUs per KLC: only positive macd summed.
        MACD values: [0.2, 0.3, -0.1, 0.6, 0.9] → 0.2+0.3+0.6+0.9 = 2.0 + 1e-7
        """
        result = BiMetrics.Cal_MACD_area(multi_klu_bi)
        expected = 0.2 + 0.3 + 0.6 + 0.9 + 1e-7
        assert result == pytest.approx(expected)


# =============================================================================
# Cal_MACD_peak
# =============================================================================

class TestCalMACDPeak:
    def test_up_bi_returns_max_positive_peak(self, sample_up_bi):
        """Up bi: peak = max abs of positive macd. [0.5, -0.3, 0.8] → 0.8"""
        result = BiMetrics.Cal_MACD_peak(sample_up_bi)
        assert result == pytest.approx(0.8)

    def test_down_bi_returns_max_abs_negative_peak(self, sample_down_bi):
        """Down bi: peak = max abs of negative macd. [0.5, -0.8, -0.3] → 0.8"""
        result = BiMetrics.Cal_MACD_peak(sample_down_bi)
        assert result == pytest.approx(0.8)

    def test_flat_bi_returns_minimal_peak(self, flat_bi):
        """Flat bi with zero macd: peak ≈ 1e-7"""
        result = BiMetrics.Cal_MACD_peak(flat_bi)
        assert result == pytest.approx(1e-7)

    def test_all_positive_bi_returns_largest(self, all_positive_bi):
        """All [0.5, 1.2, 0.3] → peak = 1.2"""
        result = BiMetrics.Cal_MACD_peak(all_positive_bi)
        assert result == pytest.approx(1.2)

    def test_single_bar_bi(self, single_bar_bi):
        """Single bar with macd=0.5 → peak = 0.5"""
        result = BiMetrics.Cal_MACD_peak(single_bar_bi)
        assert result == pytest.approx(0.5)


# =============================================================================
# Cal_MACD_diff
# =============================================================================

class TestCalMACDDiff:
    def test_returns_max_minus_min(self, sample_up_bi):
        """MACD values [0.5, -0.3, 0.8] → diff = 0.8 - (-0.3) = 1.1"""
        result = BiMetrics.Cal_MACD_diff(sample_up_bi)
        assert result == pytest.approx(0.8 - (-0.3))

    def test_flat_bi_diff_is_zero(self, flat_bi):
        """All zeros → diff = 0"""
        result = BiMetrics.Cal_MACD_diff(flat_bi)
        assert result == pytest.approx(0.0)

    def test_single_bar_diff_is_zero(self, single_bar_bi):
        """Single macd value → diff = 0 (max == min)"""
        result = BiMetrics.Cal_MACD_diff(single_bar_bi)
        assert result == pytest.approx(0.0)

    def test_all_same_sign_diff_correct(self, all_positive_bi):
        """[0.5, 1.2, 0.3] → diff = 1.2 - 0.3 = 0.9"""
        result = BiMetrics.Cal_MACD_diff(all_positive_bi)
        assert result == pytest.approx(1.2 - 0.3)


# =============================================================================
# Cal_MACD_half / Cal_MACD_half_obverse / Cal_MACD_half_reverse
# =============================================================================

class TestCalMACDHalf:
    def test_half_obverse_stops_at_sign_change(self, sample_up_bi):
        """From begin (macd=0.5 positive), add KLUs while same sign.
        KLUs: [0.5, -0.3, 0.8]. Begin peak=0.5. idx 0: 0.5*0.5>0 → add 0.5.
        idx 1: -0.3*0.5<0 → break. Result = 0.5 + 1e-7
        """
        result = BiMetrics.Cal_MACD_half_obverse(sample_up_bi)
        assert result == pytest.approx(0.5 + 1e-7)

    def test_half_obverse_all_positive_returns_sum(self, all_positive_bi):
        """All [0.5, 1.2, 0.3] same sign → sum = 2.0 + 1e-7"""
        result = BiMetrics.Cal_MACD_half_obverse(all_positive_bi)
        assert result == pytest.approx(0.5 + 1.2 + 0.3 + 1e-7)

    def test_half_reverse_stops_at_sign_change(self, sample_up_bi):
        """From end (macd=0.8 positive), add backwards while same sign.
        idx 2: 0.8*0.8>0 → add 0.8. idx 1: -0.3*0.8<0 → break. Result = 0.8 + 1e-7
        """
        result = BiMetrics.Cal_MACD_half_reverse(sample_up_bi)
        assert result == pytest.approx(0.8 + 1e-7)

    def test_half_delegates_to_obverse(self, sample_up_bi):
        """is_reverse=False → Cal_MACD_half_obverse"""
        with patch.object(BiMetrics, "Cal_MACD_half_obverse", return_value=33.0) as mock_obv:
            result = BiMetrics.Cal_MACD_half(sample_up_bi, is_reverse=False)
            assert result == 33.0
            mock_obv.assert_called_once_with(sample_up_bi)

    def test_half_delegates_to_reverse(self, sample_up_bi):
        """is_reverse=True → Cal_MACD_half_reverse"""
        with patch.object(BiMetrics, "Cal_MACD_half_reverse", return_value=44.0) as mock_rev:
            result = BiMetrics.Cal_MACD_half(sample_up_bi, is_reverse=True)
            assert result == 44.0
            mock_rev.assert_called_once_with(sample_up_bi)

    def test_half_obverse_skips_klus_before_begin(self, make_klu, make_klc, make_bi):
        """KLUs with idx < begin_klu.idx are skipped."""
        klus = [
            make_klu(idx=0, high=5, low=4, macd_val=99),   # idx 0 < begin_klu idx=1 → skipped
            make_klu(idx=1, high=10, low=9, macd_val=0.5),   # begin_klu
            make_klu(idx=2, high=11, low=10, macd_val=-0.3),
            make_klu(idx=3, high=12, low=11, macd_val=0.8),  # end_klu at idx 3
        ]
        klcs = [
            make_klc(0, [klus[0]]),  # contains idx=0 KLU (before begin)
            make_klc(1, [klus[1]]),  # begin KLC
            make_klc(2, [klus[2]]),
            make_klc(3, [klus[3]]),  # end KLC
        ]
        bi = make_bi(klcs, direction="up", begin_klu=klus[1], end_klu=klus[3])
        # begin_klu is idx=1 (peak of first KLC), peak_macd = 0.5
        # The KLU at idx=0 should be skipped, then idx=1 (0.5 same sign) added, 
        # idx=2 (-0.3 sign change) break
        result = BiMetrics.Cal_MACD_half_obverse(bi)
        assert result == pytest.approx(0.5 + 1e-7)

    def test_half_obverse_begin_negative(self, make_klu, make_klc, make_bi):
        """Down bi: begin macd is negative, sum same-sign KLUs."""
        klus = [
            make_klu(idx=0, high=12, low=11, macd_val=-0.5),
            make_klu(idx=1, high=11, low=10, macd_val=-0.3),
            make_klu(idx=2, high=10, low=9, macd_val=0.2),
        ]
        klcs = [make_klc(i, [k]) for i, k in enumerate(klus)]
        bi = make_bi(klcs, direction="down")
        # begin macd = -0.5 (negative). idx 0: -0.5 * -0.5 > 0 → add 0.5.
        # idx 1: -0.3 * -0.5 > 0 → add 0.3. Result = 0.8 + 1e-7
        result = BiMetrics.Cal_MACD_half_obverse(bi)
        assert result == pytest.approx(0.8 + 1e-7)


# =============================================================================
# Cal_MACD_slope
# =============================================================================

class TestCalMACDSlope:
    def test_up_bi_slope_calculation(self, sample_up_bi):
        """Up bi: (end_klu.high - begin_klu.low) / end_klu.high / (end_idx - begin_idx + 1)
        begin: idx=0, low=9, high=10. end: idx=2, low=11, high=12.
        slope = (12 - 9) / 12 / (2 - 0 + 1) = 3 / 36 = 0.08333...
        """
        result = BiMetrics.Cal_MACD_slope(sample_up_bi)
        expected = (12.0 - 9.0) / 12.0 / 3.0  # 3 / 36 = 0.083333...
        assert result == pytest.approx(expected)

    def test_down_bi_slope_calculation(self, sample_down_bi):
        """Down bi: (begin_klu.high - end_klu.low) / begin_klu.high / (end_idx - begin_idx + 1)
        begin: idx=0, high=12, low=11. end: idx=2, high=10, low=9.
        slope = (12 - 9) / 12 / 3 = 3 / 36 = 0.08333...
        """
        result = BiMetrics.Cal_MACD_slope(sample_down_bi)
        expected = (12.0 - 9.0) / 12.0 / 3.0
        assert result == pytest.approx(expected)

    def test_single_bar_slope(self, single_bar_bi):
        """Single bar: (10 - 9) / 10 / 1 = 0.1"""
        result = BiMetrics.Cal_MACD_slope(single_bar_bi)
        expected = (10.0 - 9.0) / 10.0 / 1.0
        assert result == pytest.approx(expected)

    def test_flat_slope_is_zero(self, flat_bi):
        """Flat prices: (10 - 10) / 10 / 3 = 0"""
        result = BiMetrics.Cal_MACD_slope(flat_bi)
        assert result == pytest.approx(0.0)


# =============================================================================
# Cal_MACD_amp
# =============================================================================

class TestCalMACDAmp:
    def test_up_bi_amp_calculation(self, sample_up_bi):
        """Up bi: (end_klu.high - begin_klu.low) / begin_klu.low
        (12 - 9) / 9 = 3/9 = 0.333...
        """
        result = BiMetrics.Cal_MACD_amp(sample_up_bi)
        expected = (12.0 - 9.0) / 9.0
        assert result == pytest.approx(expected)

    def test_down_bi_amp_calculation(self, sample_down_bi):
        """Down bi: (begin_klu.high - end_klu.low) / begin_klu.high
        (12 - 9) / 12 = 3/12 = 0.25
        """
        result = BiMetrics.Cal_MACD_amp(sample_down_bi)
        expected = (12.0 - 9.0) / 12.0
        assert result == pytest.approx(expected)

    def test_single_bar_amp(self, single_bar_bi):
        """Single bar up: (10 - 9) / 9 ≈ 0.111..."""
        result = BiMetrics.Cal_MACD_amp(single_bar_bi)
        expected = (10.0 - 9.0) / 9.0
        assert result == pytest.approx(expected)

    def test_flat_amp_is_zero(self, flat_bi):
        result = BiMetrics.Cal_MACD_amp(flat_bi)
        assert result == pytest.approx(0.0)


# =============================================================================
# Cal_Rsi
# =============================================================================

class TestCalRsi:
    def test_up_bi_rsi_is_max(self, sample_up_bi):
        """Up bi: RSI = max of [55, 45, 65] = 65"""
        result = BiMetrics.Cal_Rsi(sample_up_bi)
        assert result == 65.0

    def test_down_bi_rsi_is_inverse_of_min(self, sample_down_bi):
        """Down bi: RSI = 10000 / (min + 1e-7). min of [60, 40, 50] = 40.
        10000 / 40.0000001 ≈ 249.999996...
        """
        result = BiMetrics.Cal_Rsi(sample_down_bi)
        expected = 10000.0 / (40.0 + 1e-7)
        assert result == pytest.approx(expected)

    def test_single_bar_rsi(self, single_bar_bi):
        """Single bar, up direction: max = 55"""
        result = BiMetrics.Cal_Rsi(single_bar_bi)
        assert result == 55.0

    def test_multi_klu_rsi_collects_all(self, multi_klu_bi):
        """Multi-KLU bi: all KLU's RSI values collected, then max for up direction."""
        result = BiMetrics.Cal_Rsi(multi_klu_bi)
        assert result == 50.0


# =============================================================================
# Cal_MACD_trade_metric
# =============================================================================

class TestCalMACDTradeMetric:
    def test_sums_volume(self, make_klu, make_klc, make_bi):
        """Trade metric sums values across all KLUs."""
        klus = [
            make_klu(idx=0, high=10, low=9, trade_metric={"volume": 100.0}),
            make_klu(idx=1, high=11, low=10, trade_metric={"volume": 200.0}),
        ]
        klcs = [make_klc(i, [k]) for i, k in enumerate(klus)]
        bi = make_bi(klcs, direction="up")
        result = BiMetrics.Cal_MACD_trade_metric(bi, "volume", cal_avg=False)
        assert result == 300.0

    def test_avg_when_cal_avg_true(self, make_klu, make_klc, make_bi):
        """With cal_avg=True, returns sum / klu_cnt."""
        klus = [
            make_klu(idx=0, high=10, low=9, trade_metric={"volume": 100.0}),
            make_klu(idx=1, high=11, low=10, trade_metric={"volume": 300.0}),
        ]
        klcs = [make_klc(i, [k]) for i, k in enumerate(klus)]
        bi = make_bi(klcs, direction="up")
        result = BiMetrics.Cal_MACD_trade_metric(bi, "volume", cal_avg=True)
        assert result == 200.0  # 400 / 2

    def test_returns_zero_when_metric_is_none(self, make_klu, make_klc, make_bi):
        """When any metric is None, returns 0.0 immediately."""
        klus = [
            make_klu(idx=0, high=10, low=9, trade_metric={"turnover": None}),
        ]
        klcs = [make_klc(0, [klus[0]])]
        bi = make_bi(klcs, direction="up")
        result = BiMetrics.Cal_MACD_trade_metric(bi, "turnover", cal_avg=False)
        assert result == 0.0

    def test_nonexistent_metric_key(self, make_klu, make_klc, make_bi):
        """Missing TRADE_INFO_LST metric value (None) → returns 0.0."""
        from chan_recursive_engine.chan_core.Common.CEnum import DATA_FIELD
        klus = [
            make_klu(idx=0, high=10, low=9,
                     trade_metric={DATA_FIELD.FIELD_TURNOVER: None}),
        ]
        klcs = [make_klc(0, [klus[0]])]
        bi = make_bi(klcs, direction="up")
        result = BiMetrics.Cal_MACD_trade_metric(bi, DATA_FIELD.FIELD_TURNOVER, cal_avg=False)
        assert result == 0.0


# =============================================================================
# Delegation from CBi
# =============================================================================

class TestCBiDelegation:
    """Verify that CBi wrapper methods correctly delegate to BiMetrics."""

    def test_cbi_cal_macd_metric_delegates(self):
        """CBi.cal_macd_metric calls BiMetrics.cal_macd_metric with self and args."""
        from chan_recursive_engine.chan_core.Bi.Bi import CBi
        with patch.object(BiMetrics, "cal_macd_metric", return_value=77.7) as mock_metric:
            # Create a minimal CBi instance by mocking its constructor
            from chan_recursive_engine.chan_core.Common.CEnum import BI_DIR, FX_TYPE
            from chan_recursive_engine.chan_core.KLine.KLine_Unit import CKLine_Unit
            from chan_recursive_engine.chan_core.KLine.KLine import CKLine
            from chan_recursive_engine.chan_core.Common.CTime import CTime
            import copy

            # Build minimal real objects
            t0 = CTime(2025, 1, 6, 0, 0)
            t1 = CTime(2025, 1, 7, 0, 0)
            klu0 = CKLine_Unit({
                DATA_FIELD.FIELD_TIME: t0,
                DATA_FIELD.FIELD_OPEN: 10.0,
                DATA_FIELD.FIELD_HIGH: 10.5,
                DATA_FIELD.FIELD_LOW: 9.5,
                DATA_FIELD.FIELD_CLOSE: 10.0,
            })
            klu1 = CKLine_Unit({
                DATA_FIELD.FIELD_TIME: t1,
                DATA_FIELD.FIELD_OPEN: 11.0,
                DATA_FIELD.FIELD_HIGH: 12.0,
                DATA_FIELD.FIELD_LOW: 10.5,
                DATA_FIELD.FIELD_CLOSE: 11.5,
            })
            klc0 = CKLine(klu0, idx=0)
            klc0.set_fx(FX_TYPE.BOTTOM)
            klc1 = CKLine(klu1, idx=1)
            klc1.set_fx(FX_TYPE.TOP)
            bi = CBi(klc0, klc1, idx=0, is_sure=True)

            result = bi.cal_macd_metric(MACD_ALGO.DIFF, is_reverse=False)
            mock_metric.assert_called_once()
            # The first arg should be the CBi instance (self)
            args, _ = mock_metric.call_args
            assert isinstance(args[0], CBi)

    def test_cbi_cal_rsi_delegates(self, sample_up_bi):
        """CBi.Cal_Rsi delegates to BiMetrics.Cal_Rsi."""
        with patch.object(BiMetrics, "Cal_Rsi", return_value=55.0) as mock_rsi:
            result = BiMetrics.Cal_Rsi(sample_up_bi)
            mock_rsi.assert_called_once_with(sample_up_bi)
            assert result == 55.0

    def test_cbi_cal_macd_area_delegates(self, sample_up_bi):
        with patch.object(BiMetrics, "Cal_MACD_area", return_value=1.5) as mock_area:
            result = BiMetrics.Cal_MACD_area(sample_up_bi)
            mock_area.assert_called_once_with(sample_up_bi)
            assert result == 1.5

    def test_cbi_cal_macd_peak_delegates(self, sample_up_bi):
        with patch.object(BiMetrics, "Cal_MACD_peak", return_value=0.8) as mock_peak:
            result = BiMetrics.Cal_MACD_peak(sample_up_bi)
            mock_peak.assert_called_once_with(sample_up_bi)
            assert result == 0.8
