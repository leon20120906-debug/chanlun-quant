from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from chan_recursive_engine.chan_core.Chan import CChan
from chan_recursive_engine.chan_core.ChanConfig import CChanConfig
from chan_recursive_engine.chan_core.Common.CTime import CTime
from chan_recursive_engine.levels import klines_to_klu, parse_base_level


def load_rows(path: Path, limit: int) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    return rows[:limit] if limit > 0 else rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Export compact Version 5 step trace for one segment")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--segment-idx", required=True, type=int)
    parser.add_argument("--symbol", default="XAUUSD")
    parser.add_argument("--base-level", default="1M")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    _, kl_type = parse_base_level(args.base_level)
    chan = CChan(
        code=args.symbol,
        lv_list=[kl_type],
        config=CChanConfig(
            {
                "trigger_step": True,
                "print_warning": False,
                "print_err_time": False,
            }
        ),
        auto_load=False,
    )
    klus = klines_to_klu(load_rows(args.input, args.limit))
    for klu in klus:
        klu.kl_type = kl_type
    chan.add_lv_iter(kl_type, iter(klus))
    chan.klu_cache = [None]
    chan.klu_last_t = [CTime(1980, 1, 1, 0, 0)]

    trace_events: list[dict[str, object]] = []
    last_signature: tuple[int, tuple[int, ...], tuple[str, ...]] | None = None
    for snapshot in chan.load_iterator(lv_idx=0, parent_klu=None, step=True):
        kl_list = snapshot[kl_type]
        if len(kl_list.seg_list) <= args.segment_idx:
            continue
        seg = kl_list.seg_list[args.segment_idx]
        visible_bsps = []
        if point := kl_list.seg_bs_point_lst.bsp_store_flat_dict.get(args.segment_idx):
            visible_bsps.append(point.type2str())
        zs_begins = tuple(zs.begin_bi.idx for zs in seg.zs_lst)
        signature = (seg.end_bi.idx, zs_begins, tuple(visible_bsps))
        if signature == last_signature:
            continue
        trace_events.append(
            {
                "bar_idx": kl_list[-1][-1].idx,
                "segment_idx": args.segment_idx,
                "segment_end_element_idx": seg.end_bi.idx,
                "segment_is_sure": bool(seg.is_sure),
                "segment_bi_zs_begins": list(zs_begins),
                "visible_seg_bsps": visible_bsps,
            }
        )
        last_signature = signature

    args.output.write_text(
        json.dumps({"trace_events": trace_events}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
