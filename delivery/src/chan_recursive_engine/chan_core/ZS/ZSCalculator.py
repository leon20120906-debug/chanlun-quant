from __future__ import annotations

from typing import TYPE_CHECKING

from ..Common.ChanException import CChanException, ErrCode
from ..Common.func_util import has_overlap

if TYPE_CHECKING:
    from ..BuySellPoint.BSPointConfig import CPointConfig
    from .ZS import CZS


class ZSCalculator:
    """Pure calculation functions extracted from CZS.

    All methods are static and take a CZS instance as the first parameter.
    They read public properties and write private attributes (via setattr)
    to perform center-zone computations.
    """

    @staticmethod
    def combine(zs: CZS, zs2: CZS, combine_mode) -> bool:
        """Try to combine zs2 into zs.

        Args:
            zs: The target CZS instance to combine into.
            zs2: The CZS instance to combine from.
            combine_mode: 'zs' (overlap-based) or 'peak' (peak-based).

        Returns:
            True if combination succeeded, False otherwise.
        """
        if zs2.is_one_bi_zs():
            return False
        if zs.begin_bi.seg_idx != zs2.begin_bi.seg_idx:
            return False
        if combine_mode == 'zs':
            if not has_overlap(zs.low, zs.high, zs2.low, zs2.high, equal=True):
                return False
            ZSCalculator.do_combine(zs, zs2)
            return True
        elif combine_mode == 'peak':
            if has_overlap(zs.peak_low, zs.peak_high, zs2.peak_low, zs2.peak_high):
                ZSCalculator.do_combine(zs, zs2)
                return True
            else:
                return False
        else:
            raise CChanException(f"{combine_mode} is unsupport zs conbine mode", ErrCode.PARA_ERROR)

    @staticmethod
    def do_combine(zs: CZS, zs2: CZS):
        """Merge zs2's data into zs, expanding zs's range to encompass both."""
        sub_zs_lst = getattr(zs, '_CZS__sub_zs_lst')
        if len(sub_zs_lst) == 0:
            sub_zs_lst.append(zs.make_copy())
        sub_zs_lst.append(zs2)

        setattr(zs, '_CZS__low', min([zs.low, zs2.low]))
        setattr(zs, '_CZS__high', max([zs.high, zs2.high]))
        setattr(zs, '_CZS__peak_low', min([zs.peak_low, zs2.peak_low]))
        setattr(zs, '_CZS__peak_high', max([zs.peak_high, zs2.peak_high]))
        setattr(zs, '_CZS__end', zs2.end)
        setattr(zs, '_CZS__bi_out', zs2.bi_out)
        setattr(zs, '_CZS__end_bi', zs2.end_bi)
        zs.clean_cache()

    @staticmethod
    def try_add_to_end(zs: CZS, item) -> bool:
        """Try to extend the zs with a new item.

        Args:
            zs: The CZS instance to potentially extend.
            item: The K-line/bi item to try adding.

        Returns:
            True if the item was added (in range), False otherwise.
        """
        if not ZSCalculator.in_range(zs, item):
            return False
        if zs.is_one_bi_zs():
            zs.update_zs_range([zs.begin_bi, item])
        zs.update_zs_end(item)
        return True

    @staticmethod
    def in_range(zs: CZS, item) -> bool:
        """Check whether item's price range overlaps with the zs.

        Args:
            zs: The CZS instance.
            item: The item (has _low() and _high()).

        Returns:
            True if the item is within or overlaps the zs range.
        """
        return has_overlap(zs.low, zs.high, item._low(), item._high())

    @staticmethod
    def is_divergence(zs: CZS, config: CPointConfig, out_bi=None):
        """Check if zs exhibits divergence.

        Args:
            zs: The CZS instance.
            config: Point configuration with divergence_rate and macd_algo.
            out_bi: Optional override for the outgoing bi.

        Returns:
            Tuple of (is_divergent: bool, metric_ratio: float or None).
        """
        if not ZSCalculator.end_bi_break(zs, out_bi):
            return False, None
        in_metric = zs.get_bi_in().cal_macd_metric(config.macd_algo, is_reverse=False)
        if out_bi is None:
            out_metric = zs.get_bi_out().cal_macd_metric(config.macd_algo, is_reverse=True)
        else:
            out_metric = out_bi.cal_macd_metric(config.macd_algo, is_reverse=True)

        if config.divergence_rate > 100:
            return True, out_metric / in_metric
        else:
            return out_metric <= config.divergence_rate * in_metric, out_metric / in_metric

    @staticmethod
    def end_bi_break(zs: CZS, end_bi=None) -> bool:
        """Check if the ending bi breaks through the zs boundary.

        Args:
            zs: The CZS instance.
            end_bi: Optional override for the ending bi.

        Returns:
            True if the end bi breaks out of the zs range.
        """
        if end_bi is None:
            end_bi = zs.get_bi_out()
        assert end_bi is not None
        return (end_bi.is_down() and end_bi._low() < zs.low) or \
            (end_bi.is_up() and end_bi._high() > zs.high)

    @staticmethod
    def out_bi_is_peak(zs: CZS, end_bi_idx: int):
        """Check if bi_out is the extreme peak among bi_lst up to end_bi_idx.

        Args:
            zs: The CZS instance.
            end_bi_idx: The index to check up to in bi_lst.

        Returns:
            Tuple of (is_peak: bool, peak_rate: float or None).
        """
        assert len(zs.bi_lst) > 0
        if zs.bi_out is None:
            return False, None
        peak_rate = float("inf")
        for bi in zs.bi_lst:
            if bi.idx > end_bi_idx:
                break
            if (zs.bi_out.is_down() and bi._low() < zs.bi_out._low()) or \
                    (zs.bi_out.is_up() and bi._high() > zs.bi_out._high()):
                return False, None
            r = abs(bi.get_end_val() - zs.bi_out.get_end_val()) / zs.bi_out.get_end_val()
            if r < peak_rate:
                peak_rate = r
        return True, peak_rate
