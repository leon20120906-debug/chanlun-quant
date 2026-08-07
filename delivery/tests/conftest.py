"""Shared fixtures and mock factories for chanlun core tests."""

import sys
from pathlib import Path
from typing import List, Optional
from unittest.mock import MagicMock

import pytest

# Make the src package importable from the tests directory
_src_dir = Path(__file__).resolve().parent.parent / "src"
if str(_src_dir) not in sys.path:
    sys.path.insert(0, str(_src_dir))


# =============================================================================
# Mock data-at-rest classes (imitate CKLine_Unit / CKLine / CBi internals)
# =============================================================================

class MACDItem:
    """Imitates CMACD_item: exposes .macd float used by BiMetrics."""
    __slots__ = ("macd",)

    def __init__(self, macd: float = 0.0):
        self.macd = macd


class TradeInfo:
    """Imitates CTradeInfo: exposes .metric dict."""
    __slots__ = ("metric",)

    def __init__(self, metric: Optional[dict] = None):
        self.metric = metric if metric is not None else {}


class MockKLU:
    """Minimal imitation of CKLine_Unit – provides fields consumed by BiMetrics."""

    __slots__ = ("idx", "high", "low", "macd", "rsi", "trade_info", "klc")

    klc: Optional["MockKLC"]  # back-reference set by MockKLC

    def __init__(
        self,
        idx: int,
        high: float,
        low: float,
        macd_val: float = 0.0,
        rsi_val: float = 50.0,
        trade_metric: Optional[dict] = None,
    ):
        self.idx = idx
        self.high = high
        self.low = low
        self.macd = MACDItem(macd_val)
        self.rsi = rsi_val
        self.trade_info = TradeInfo(trade_metric)
        self.klc = None

    def _low(self) -> float:
        return self.low

    def _high(self) -> float:
        return self.high


class MockKLC:
    """Minimal imitation of CKLine – a merged K-line container."""

    __slots__ = ("idx", "lst", "high", "low", "next", "pre", "fx", "dir")

    def __init__(self, idx: int, klus: List[MockKLU]):
        self.idx = idx
        self.lst = list(klus)
        self.high = max(k.high for k in self.lst) if self.lst else 0.0
        self.low = min(k.low for k in self.lst) if self.lst else 0.0
        self.next: Optional["MockKLC"] = None
        self.pre: Optional["MockKLC"] = None
        self.fx = None
        self.dir = None
        for klu in self.lst:
            klu.klc = self

    def __iter__(self):
        return iter(self.lst)

    def __getitem__(self, index):
        """Support slicing (e.g. klc[::-1]) – mimics CKLine_Combiner.__getitem__."""
        return self.lst[index]

    def get_peak_klu(self, is_high: bool) -> MockKLU:
        """Return the KLU whose high/low equals the KLC extreme."""
        target = self.high if is_high else self.low
        for klu in self.lst:
            if (is_high and klu.high == target) or (not is_high and klu.low == target):
                return klu
        return self.lst[-1]


class MockBi:
    """Minimal imitation of CBi – exposes interface consumed by BiMetrics."""

    def __init__(self, klc_list: List[MockKLC], direction: str = "up",
                 begin_klu: Optional[MockKLU] = None,
                 end_klu: Optional[MockKLU] = None):
        self._klc_list = klc_list
        self._direction = direction.lower()
        self._begin_klu = begin_klu if begin_klu is not None else \
            klc_list[0].get_peak_klu(is_high=(direction == "down"))
        self._end_klu = end_klu if end_klu is not None else \
            klc_list[-1].get_peak_klu(is_high=(direction == "up"))

        # Link KLCs in a chain for the klc_lst generator
        for i, klc in enumerate(klc_list):
            if i > 0:
                klc_list[i - 1].next = klc
                klc.pre = klc_list[i - 1]

    @property
    def klc_lst(self):
        """Generator walking from first to last KLC (mimics CBi.klc_lst)."""
        klu = self._klc_list[0]
        while True:
            yield klu
            klu = klu.next
            if klu is None or klu.idx > self._klc_list[-1].idx:
                break

    @property
    def klc_lst_re(self):
        """Generator walking from last to first KLC (mimics CBi.klc_lst_re)."""
        klu = self._klc_list[-1]
        while True:
            yield klu
            klu = klu.pre
            if klu is None or klu.idx < self._klc_list[0].idx:
                break

    def is_up(self) -> bool:
        return self._direction == "up"

    def is_down(self) -> bool:
        return self._direction == "down"

    def get_begin_klu(self) -> MockKLU:
        return self._begin_klu

    def get_end_klu(self) -> MockKLU:
        return self._end_klu

    def get_klu_cnt(self) -> int:
        """Count of unique KLUs in the bi."""
        seen = set()
        for klc in self._klc_list:
            for klu in klc.lst:
                seen.add(klu.idx)
        return len(seen)

    def _low(self) -> float:
        return min(klc.low for klc in self._klc_list)

    def _high(self) -> float:
        return max(klc.high for klc in self._klc_list)


# =============================================================================
# Shared fixtures
# =============================================================================

@pytest.fixture
def make_klu():
    """Factory fixture: returns a constructor for MockKLU."""

    def _make(idx, high, low, macd_val=0.0, rsi_val=50.0, trade_metric=None):
        return MockKLU(idx=idx, high=high, low=low,
                       macd_val=macd_val, rsi_val=rsi_val,
                       trade_metric=trade_metric)

    return _make


@pytest.fixture
def make_klc():
    """Factory fixture: returns a constructor for MockKLC."""

    def _make(idx, klus):
        return MockKLC(idx=idx, klus=klus)

    return _make


@pytest.fixture
def make_bi():
    """Factory fixture: returns a constructor for MockBi."""

    def _make(klc_list, direction="up", begin_klu=None, end_klu=None):
        return MockBi(klc_list, direction=direction,
                      begin_klu=begin_klu, end_klu=end_klu)

    return _make


@pytest.fixture
def sample_up_bi(make_klu, make_klc, make_bi):
    """An up-direction bi with 3 KLCs, each containing 1 KLU.

    MACD values: [0.5, -0.3, 0.8]  (mixed signs)
    RSI values:  [55,    45,   65]
    Prices: low→high trending upward.
    """
    klus = [
        make_klu(idx=0, high=10.0, low=9.0, macd_val=0.5, rsi_val=55),
        make_klu(idx=1, high=11.0, low=10.0, macd_val=-0.3, rsi_val=45),
        make_klu(idx=2, high=12.0, low=11.0, macd_val=0.8, rsi_val=65),
    ]
    klcs = [make_klc(i, [k]) for i, k in enumerate(klus)]
    return make_bi(klcs, direction="up")


@pytest.fixture
def sample_down_bi(make_klu, make_klc, make_bi):
    """A down-direction bi with 3 KLCs.

    MACD values: [0.5, -0.8, -0.3]  (mixed → negative)
    RSI values:  [60,    40,   50]
    """
    klus = [
        make_klu(idx=0, high=12.0, low=11.0, macd_val=0.5, rsi_val=60),
        make_klu(idx=1, high=11.0, low=10.0, macd_val=-0.8, rsi_val=40),
        make_klu(idx=2, high=10.0, low=9.0, macd_val=-0.3, rsi_val=50),
    ]
    klcs = [make_klc(i, [k]) for i, k in enumerate(klus)]
    return make_bi(klcs, direction="down")


@pytest.fixture
def flat_bi(make_klu, make_klc, make_bi):
    """A bi with flat prices (all same high/low) – edge case."""
    klus = [
        make_klu(idx=0, high=10.0, low=10.0, macd_val=0.0, rsi_val=50),
        make_klu(idx=1, high=10.0, low=10.0, macd_val=0.0, rsi_val=50),
        make_klu(idx=2, high=10.0, low=10.0, macd_val=0.0, rsi_val=50),
    ]
    klcs = [make_klc(i, [k]) for i, k in enumerate(klus)]
    return make_bi(klcs, direction="up")


@pytest.fixture
def single_bar_bi(make_klu, make_klc, make_bi):
    """A bi with a single KLC/KLU – edge case."""
    klu = make_klu(idx=0, high=10.0, low=9.0, macd_val=0.5, rsi_val=55)
    klc = make_klc(0, [klu])
    return make_bi([klc], direction="up")


@pytest.fixture
def all_positive_bi(make_klu, make_klc, make_bi):
    """Up bi where all MACD values are positive."""
    klus = [
        make_klu(idx=0, high=10.0, low=9.0, macd_val=0.5, rsi_val=50),
        make_klu(idx=1, high=11.0, low=10.0, macd_val=1.2, rsi_val=50),
        make_klu(idx=2, high=12.0, low=11.0, macd_val=0.3, rsi_val=50),
    ]
    klcs = [make_klc(i, [k]) for i, k in enumerate(klus)]
    return make_bi(klcs, direction="up")


@pytest.fixture
def multi_klu_bi(make_klu, make_klc, make_bi):
    """A bi with multiple KLUs per KLC (tests nested iteration)."""
    klc0_klus = [
        make_klu(idx=0, high=10.0, low=9.0, macd_val=0.2),
        make_klu(idx=1, high=10.5, low=9.5, macd_val=0.3),
    ]
    klc1_klus = [
        make_klu(idx=2, high=11.0, low=10.0, macd_val=-0.1),
        make_klu(idx=3, high=11.5, low=10.5, macd_val=0.6),
    ]
    klc2_klus = [
        make_klu(idx=4, high=12.0, low=11.0, macd_val=0.9),
    ]
    klcs = [
        make_klc(0, klc0_klus),
        make_klc(1, klc1_klus),
        make_klc(2, klc2_klus),
    ]
    return make_bi(klcs, direction="up")
