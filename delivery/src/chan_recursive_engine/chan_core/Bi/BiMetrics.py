from typing import TYPE_CHECKING, List

from ..Common.CEnum import DATA_FIELD, MACD_ALGO
from ..Common.ChanException import CChanException, ErrCode

if TYPE_CHECKING:
    from .Bi import CBi


class BiMetrics:
    """Utility class containing MACD/RSI calculation logic extracted from CBi.
    
    All methods are static and take a CBi instance as the first parameter.
    They read properties from the CBi instance (klc_lst, is_up(), etc.)
    but do NOT handle caching -- caching is handled by the @make_cache
    decorators on the CBi wrapper methods that delegate here.
    """

    @staticmethod
    def cal_macd_metric(bi: "CBi", macd_algo: MACD_ALGO, is_reverse: bool) -> float:
        if macd_algo == MACD_ALGO.AREA:
            return BiMetrics.Cal_MACD_half(bi, is_reverse)
        elif macd_algo == MACD_ALGO.PEAK:
            return BiMetrics.Cal_MACD_peak(bi)
        elif macd_algo == MACD_ALGO.FULL_AREA:
            return BiMetrics.Cal_MACD_area(bi)
        elif macd_algo == MACD_ALGO.DIFF:
            return BiMetrics.Cal_MACD_diff(bi)
        elif macd_algo == MACD_ALGO.SLOPE:
            return BiMetrics.Cal_MACD_slope(bi)
        elif macd_algo == MACD_ALGO.AMP:
            return BiMetrics.Cal_MACD_amp(bi)
        elif macd_algo == MACD_ALGO.AMOUNT:
            return BiMetrics.Cal_MACD_trade_metric(bi, DATA_FIELD.FIELD_TURNOVER, cal_avg=False)
        elif macd_algo == MACD_ALGO.VOLUMN:
            return BiMetrics.Cal_MACD_trade_metric(bi, DATA_FIELD.FIELD_VOLUME, cal_avg=False)
        elif macd_algo == MACD_ALGO.VOLUMN_AVG:
            return BiMetrics.Cal_MACD_trade_metric(bi, DATA_FIELD.FIELD_VOLUME, cal_avg=True)
        elif macd_algo == MACD_ALGO.AMOUNT_AVG:
            return BiMetrics.Cal_MACD_trade_metric(bi, DATA_FIELD.FIELD_TURNOVER, cal_avg=True)
        elif macd_algo == MACD_ALGO.TURNRATE_AVG:
            return BiMetrics.Cal_MACD_trade_metric(bi, DATA_FIELD.FIELD_TURNRATE, cal_avg=True)
        elif macd_algo == MACD_ALGO.RSI:
            return BiMetrics.Cal_Rsi(bi)
        else:
            raise CChanException(
                f"unsupport macd_algo={macd_algo}, should be one of area/full_area/peak/diff/slope/amp",
                ErrCode.PARA_ERROR,
            )

    @staticmethod
    def Cal_Rsi(bi: "CBi") -> float:
        rsi_lst: List[float] = []
        for klc in bi.klc_lst:
            rsi_lst.extend(klu.rsi for klu in klc.lst)
        return 10000.0 / (min(rsi_lst) + 1e-7) if bi.is_down() else max(rsi_lst)

    @staticmethod
    def Cal_MACD_area(bi: "CBi") -> float:
        _s = 1e-7
        begin_klu = bi.get_begin_klu()
        end_klu = bi.get_end_klu()
        for klc in bi.klc_lst:
            for klu in klc.lst:
                if klu.idx < begin_klu.idx or klu.idx > end_klu.idx:
                    continue
                if (bi.is_down() and klu.macd.macd < 0) or (bi.is_up() and klu.macd.macd > 0):
                    _s += abs(klu.macd.macd)
        return _s

    @staticmethod
    def Cal_MACD_peak(bi: "CBi") -> float:
        peak = 1e-7
        for klc in bi.klc_lst:
            for klu in klc.lst:
                if abs(klu.macd.macd) > peak:
                    if bi.is_down() and klu.macd.macd < 0:
                        peak = abs(klu.macd.macd)
                    elif bi.is_up() and klu.macd.macd > 0:
                        peak = abs(klu.macd.macd)
        return peak

    @staticmethod
    def Cal_MACD_half(bi: "CBi", is_reverse: bool) -> float:
        if is_reverse:
            return BiMetrics.Cal_MACD_half_reverse(bi)
        else:
            return BiMetrics.Cal_MACD_half_obverse(bi)

    @staticmethod
    def Cal_MACD_half_obverse(bi: "CBi") -> float:
        _s = 1e-7
        begin_klu = bi.get_begin_klu()
        peak_macd = begin_klu.macd.macd
        for klc in bi.klc_lst:
            for klu in klc.lst:
                if klu.idx < begin_klu.idx:
                    continue
                if klu.macd.macd * peak_macd > 0:
                    _s += abs(klu.macd.macd)
                else:
                    break
            else:  # 没有被break，继续找下一个KLC
                continue
            break
        return _s

    @staticmethod
    def Cal_MACD_half_reverse(bi: "CBi") -> float:
        _s = 1e-7
        begin_klu = bi.get_end_klu()
        peak_macd = begin_klu.macd.macd
        for klc in bi.klc_lst_re:
            for klu in klc[::-1]:
                if klu.idx > begin_klu.idx:
                    continue
                if klu.macd.macd * peak_macd > 0:
                    _s += abs(klu.macd.macd)
                else:
                    break
            else:  # 没有被break，继续找下一个KLC
                continue
            break
        return _s

    @staticmethod
    def Cal_MACD_diff(bi: "CBi") -> float:
        """
        macd红绿柱最大值最小值之差
        """
        _max, _min = float("-inf"), float("inf")
        for klc in bi.klc_lst:
            for klu in klc.lst:
                macd = klu.macd.macd
                if macd > _max:
                    _max = macd
                if macd < _min:
                    _min = macd
        return _max - _min

    @staticmethod
    def Cal_MACD_slope(bi: "CBi") -> float:
        begin_klu = bi.get_begin_klu()
        end_klu = bi.get_end_klu()
        if bi.is_up():
            return (end_klu.high - begin_klu.low) / end_klu.high / (end_klu.idx - begin_klu.idx + 1)
        else:
            return (begin_klu.high - end_klu.low) / begin_klu.high / (end_klu.idx - begin_klu.idx + 1)

    @staticmethod
    def Cal_MACD_amp(bi: "CBi") -> float:
        begin_klu = bi.get_begin_klu()
        end_klu = bi.get_end_klu()
        if bi.is_down():
            return (begin_klu.high - end_klu.low) / begin_klu.high
        else:
            return (end_klu.high - begin_klu.low) / begin_klu.low

    @staticmethod
    def Cal_MACD_trade_metric(bi: "CBi", metric: str, cal_avg: bool = False) -> float:
        _s = 0
        for klc in bi.klc_lst:
            for klu in klc.lst:
                metric_res = klu.trade_info.metric[metric]
                if metric_res is None:
                    return 0.0
                _s += metric_res
        return _s / bi.get_klu_cnt() if cal_avg else _s
