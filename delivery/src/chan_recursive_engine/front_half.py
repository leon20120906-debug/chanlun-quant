from __future__ import annotations

from typing import Any, Iterable, Mapping

from .chan_core.Bi.Bi import CBi
from .chan_core.Chan import CChan
from .chan_core.ChanConfig import CChanConfig
from .chan_core.Common.CEnum import BI_DIR, FX_TYPE, KLINE_DIR
from .chan_core.KLine.KLine import CKLine
from .chan_core.KLine.KLine_List import CKLine_List, cal_seg, update_zs_in_seg
from .io.models import KlineRecord, LevelResult
from .levels import extract_level0, klines_to_klu, parse_base_level


_KLINE_DIR_BY_NAME = {
    "Up": KLINE_DIR.UP,
    "Down": KLINE_DIR.DOWN,
    "Combine": KLINE_DIR.COMBINE,
    "Included": KLINE_DIR.INCLUDED,
}
_FX_TYPE_BY_NAME = {
    "Unknown": FX_TYPE.UNKNOWN,
    "Top": FX_TYPE.TOP,
    "Bottom": FX_TYPE.BOTTOM,
}
_BI_DIR_BY_NAME = {
    "UP": BI_DIR.UP,
    "DOWN": BI_DIR.DOWN,
}


def _require_rows(snapshot: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    rows = snapshot.get(key)
    if not isinstance(rows, list):
        raise ValueError(f"front-half snapshot missing list field: {key}")
    return rows


def _build_klc_from_snapshot(klu_chunk, row: Mapping[str, Any]) -> CKLine:
    direction_name = str(row["dir"])
    fx_name = str(row["fx"])
    if direction_name not in _KLINE_DIR_BY_NAME:
        raise ValueError(f"unsupported K-line direction in snapshot: {direction_name}")
    if fx_name not in _FX_TYPE_BY_NAME:
        raise ValueError(f"unsupported fx type in snapshot: {fx_name}")

    klc = CKLine(klu_chunk[0], idx=int(row["idx"]), _dir=_KLINE_DIR_BY_NAME[direction_name])
    klc._CKLine_Combiner__lst = list(klu_chunk)
    klc._CKLine_Combiner__time_begin = klu_chunk[0].time
    klc._CKLine_Combiner__time_end = klu_chunk[-1].time
    klc._CKLine_Combiner__high = max(item.high for item in klu_chunk)
    klc._CKLine_Combiner__low = min(item.low for item in klu_chunk)
    klc._CKLine_Combiner__fx = _FX_TYPE_BY_NAME[fx_name]
    for klu in klu_chunk:
        klu.set_klc(klc)
    return klc


def _hydrate_kl_list_from_front_half_snapshot(
    *,
    kl_type,
    klines: Iterable[KlineRecord | Mapping[str, Any]],
    config: CChanConfig,
    snapshot: Mapping[str, Any],
) -> CKLine_List:
    klc_rows = _require_rows(snapshot, "klcs")
    bi_rows = _require_rows(snapshot, "bis")
    segment_rows = _require_rows(snapshot, "segments")

    kl_list = CKLine_List(kl_type, config)
    klus = klines_to_klu(klines)
    for idx, klu in enumerate(klus):
        klu.set_idx(idx)
        klu.kl_type = kl_type
        if idx:
            klu.set_pre_klu(klus[idx - 1])
        klu.set_metric(kl_list.metric_model_lst)

    for row in klc_rows:
        start_idx = int(row["klu_start_idx"])
        end_idx = int(row["klu_end_idx"])
        if start_idx < 0 or end_idx < start_idx or end_idx >= len(klus):
            raise ValueError(f"invalid K-line unit range in snapshot: {start_idx}..{end_idx}")
        klc = _build_klc_from_snapshot(klus[start_idx : end_idx + 1], row)
        if kl_list.lst:
            kl_list.lst[-1].set_next(klc)
            klc.set_pre(kl_list.lst[-1])
        kl_list.lst.append(klc)

    for row in bi_rows:
        begin_klc_idx = int(row["begin_klc_idx"])
        end_klc_idx = int(row["end_klc_idx"])
        bi = CBi(
            kl_list.lst[begin_klc_idx],
            kl_list.lst[end_klc_idx],
            idx=int(row["idx"]),
            is_sure=bool(row["is_sure"]),
        )
        if kl_list.bi_list.bi_list:
            kl_list.bi_list.bi_list[-1].next = bi
            bi.pre = kl_list.bi_list.bi_list[-1]
        kl_list.bi_list.bi_list.append(bi)
    if kl_list.bi_list.bi_list:
        kl_list.bi_list.last_end = kl_list.bi_list.bi_list[-1].end_klc

    for row in segment_rows:
        direction_name = str(row["dir"])
        if direction_name not in _BI_DIR_BY_NAME:
            raise ValueError(f"unsupported segment direction in snapshot: {direction_name}")
        kl_list.seg_list.add_new_seg(
            kl_list.bi_list,
            int(row["end_bi_idx"]),
            is_sure=bool(row["is_sure"]),
            seg_dir=_BI_DIR_BY_NAME[direction_name],
            split_first_seg=False,
            reason="front_half_snapshot",
        )

    for seg in kl_list.seg_list:
        for bi_idx in range(seg.start_bi.idx, seg.end_bi.idx + 1):
            kl_list.bi_list[bi_idx].set_seg_idx(seg.idx)
    if len(kl_list.seg_list) > 0:
        next_seg_idx = kl_list.seg_list[-1].idx + 1
        for bi in kl_list.bi_list:
            if bi.seg_idx is None:
                bi.set_seg_idx(next_seg_idx)

    kl_list.zs_list.cal_bi_zs(kl_list.bi_list, kl_list.seg_list)
    update_zs_in_seg(kl_list.bi_list, kl_list.seg_list, kl_list.zs_list)

    kl_list.last_sure_segseg_start_bi_idx = cal_seg(
        kl_list.seg_list,
        kl_list.segseg_list,
        kl_list.last_sure_segseg_start_bi_idx,
    )
    kl_list.segzs_list.cal_bi_zs(kl_list.seg_list, kl_list.seg_list)
    update_zs_in_seg(kl_list.seg_list, kl_list.seg_list, kl_list.segzs_list)

    kl_list.seg_bs_point_lst.cal(kl_list.seg_list, kl_list.segseg_list)
    kl_list.bs_point_lst.cal(kl_list.bi_list, kl_list.seg_list)
    return kl_list


def compute_level0_from_front_half_snapshot(
    symbol: str,
    base_level: str,
    klines: Iterable[KlineRecord | Mapping[str, Any]],
    snapshot: Mapping[str, Any],
    config: Mapping[str, Any] | None = None,
) -> LevelResult:
    base_level_text, kl_type = parse_base_level(base_level)
    conf = {
        "print_warning": False,
        "print_err_time": False,
    }
    if config:
        conf.update(dict(config))
    chan = CChan(code=symbol, lv_list=[kl_type], config=CChanConfig(conf), auto_load=False)
    chan.kl_datas[kl_type] = _hydrate_kl_list_from_front_half_snapshot(
        kl_type=kl_type,
        klines=klines,
        config=chan.conf,
        snapshot=snapshot,
    )
    return extract_level0(chan, kl_type, base_level_text, symbol)
