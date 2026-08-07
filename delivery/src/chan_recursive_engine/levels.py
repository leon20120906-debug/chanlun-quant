from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import datetime
from typing import Any, Iterable, Mapping

from .chan_core.Chan import CChan
from .chan_core.ChanConfig import CChanConfig
from .chan_core.Common.CEnum import KL_TYPE
from .chan_core.ZS.center_engine import build_zs_list
from .io.models import KlineRecord, LevelResult, SegmentRecord, make_level_result

_log = logging.getLogger(__name__)

try:
    import chan_py  # type: ignore[import-untyped]

    _CHAN_PY_AVAILABLE = True
except ImportError:
    _CHAN_PY_AVAILABLE = False


BASE_LEVEL_MAP = {
    "1M": KL_TYPE.K_1M,
    "5M": KL_TYPE.K_5M,
    "15M": KL_TYPE.K_15M,
    "30M": KL_TYPE.K_30M,
    "60M": KL_TYPE.K_60M,
    # 4H uses pre-aggregated 4-hour bars from data source; core channel type reuses minute-family branch.
    "4H": KL_TYPE.K_60M,
    "1D": KL_TYPE.K_DAY,
}

STRUCTURE_CENTER = "CENTER"
STRUCTURE_EXPANSION = "EXPANSION"
STRUCTURE_CONNECTOR = "CONNECTOR"
STRICT_CENTER_L1_UPGRADE_SEGMENT_COUNT = 9


from .levels_time import klines_to_klu, parse_base_level  # noqa: E402
from .levels_transform import (  # noqa: E402
    _center_zs_to_record,
    _seg_bsp_to_record,
    _segment_record_from_mapping,
    _segment_to_record,
    _zs_to_record,
)
from .levels_structure import (  # noqa: E402
    _annotate_segment_structure,
    _annotate_strict_segment_structure,
)


def extract_level0(chan: CChan, kl_type: KL_TYPE, base_level: str, symbol: str):
    kl_list = chan[kl_type]
    segment_records = [_segment_to_record(seg) for seg in kl_list.seg_list]
    zs_records = [_zs_to_record(idx, zs) for idx, zs in enumerate(kl_list.segzs_list)]
    segment_records = _annotate_segment_structure(segment_records, zs_records)
    segment_records, strict_center_module = _annotate_strict_segment_structure(segment_records)
    confirmed_segments = [item for item in segment_records if item.is_sure]
    preview_segments = [item for item in segment_records if not item.is_sure]
    confirmed_zs = [item for item in zs_records if item.is_sure]
    preview_zs = [item for item in zs_records if not item.is_sure]

    raw_seg_bsps = sorted(list(kl_list.seg_bs_point_lst.bsp_iter()), key=lambda item: (item.bi.idx, item.klu.idx))
    seg_bsp_records = [_seg_bsp_to_record(idx, bsp) for idx, bsp in enumerate(raw_seg_bsps)]
    confirmed_bsps = [item for item in seg_bsp_records if item.is_sure]
    preview_bsps = [item for item in seg_bsp_records if not item.is_sure]

    meta = {
        "kind": "level0",
        "symbol": symbol,
        "base_level": base_level,
        "bar_count": len(list(kl_list.klu_iter())),
        "seg_bsp_rule": "chan_core_segbsp",
        "structure_rule": "center_expansion_connector_v1",
        "structure_counts": {
            STRUCTURE_CENTER: sum(1 for item in segment_records if item.structure_type == STRUCTURE_CENTER),
            STRUCTURE_EXPANSION: sum(1 for item in segment_records if item.structure_type == STRUCTURE_EXPANSION),
            STRUCTURE_CONNECTOR: sum(1 for item in segment_records if item.structure_type == STRUCTURE_CONNECTOR),
        },
        "strict_structure_rule": str(strict_center_module["structure_rule"]),
        "strict_structure_counts": dict(strict_center_module["structure_counts"]),
        "strict_center_module": strict_center_module,
    }
    return make_level_result(
        base_level=base_level,
        depth=0,
        source_level_id=None,
        confirmed_segments=confirmed_segments,
        preview_segments=preview_segments,
        confirmed_zs=confirmed_zs,
        preview_zs=preview_zs,
        confirmed_bsps=confirmed_bsps,
        preview_bsps=preview_bsps,
        meta=meta,
    )


def _format_time_for_rust(time_str: str) -> str:
    """Normalize a time string to the format expected by the Rust engine: ``YYYY-MM-DD HH:MM:SS``."""
    text = str(time_str or "").strip().replace(".0", "")
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) >= 14:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]} {digits[8:10]}:{digits[10:12]}:{digits[12:14]}"
    if len(digits) >= 12:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]} {digits[8:10]}:{digits[10:12]}:00"
    if len(digits) >= 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]} 00:00:00"
    raise ValueError(f"cannot format time for Rust engine: {time_str!r}")


def _klines_to_json_for_rust(
    klines: Iterable[KlineRecord | Mapping[str, Any]],
) -> str:
    """Convert klines to JSON string for chan_py.compute_level0.

    The Rust engine expects time strings in ``YYYY-MM-DD HH:MM:SS`` format.
    """
    records: list[dict[str, Any]] = []
    for row in klines:
        if isinstance(row, KlineRecord):
            rec = row
        else:
            rec = KlineRecord.from_mapping(row)
        records.append(
            {
                "time": _format_time_for_rust(rec.time),
                "open": float(rec.open),
                "high": float(rec.high),
                "low": float(rec.low),
                "close": float(rec.close),
                "volume": float(rec.volume),
            }
        )
    return json.dumps(records)


def _ms_timestamp_to_iso(ts_ms: int | float) -> str:
    """Convert Unix milliseconds timestamp to ISO-format time string."""
    return datetime.fromtimestamp(float(ts_ms) / 1000.0).strftime("%Y-%m-%d %H:%M:%S")


def _build_segment_records_from_rust(
    rust_output: dict[str, Any],
) -> list[SegmentRecord]:
    """Convert Rust chan_py.compute_level0 output to SegmentRecord list.

    Rust output format:
      klus: [{idx, time(ms), open, high, low, close}, ...]
      klcs: [{idx, klu_start_idx, klu_end_idx, high, low, ...}, ...]
      bis:  [{idx, begin_klc_idx, end_klc_idx, direction(Up|Down), is_sure, ...}, ...]
      segs: [{id, start_element_id, end_element_id, is_sure, dir, element_list}, ...]
    """
    klus: list[dict[str, Any]] = rust_output.get("klus", [])
    klcs: list[dict[str, Any]] = rust_output.get("klcs", [])
    bis_data: list[dict[str, Any]] = rust_output.get("bis", [])
    segs: list[dict[str, Any]] = rust_output.get("segs", [])

    if not klus or not segs:
        return []

    # Lookup helpers
    bi_by_idx: dict[int, dict[str, Any]] = {int(bi["idx"]): bi for bi in bis_data}
    klc_by_idx: dict[int, dict[str, Any]] = {int(klc["idx"]): klc for klc in klcs}

    def _klu_start_from_klc(klc_idx: int) -> int:
        """Return the first KLU index covered by a KLC, or fall back to klc_idx itself."""
        klc = klc_by_idx.get(klc_idx)
        if klc is not None:
            bki = klc.get("klu_start_idx")
            if bki is not None:
                return int(bki)
        return klc_idx

    def _klu_end_from_klc(klc_idx: int) -> int:
        """Return the last KLU index covered by a KLC, or fall back to klc_idx itself."""
        klc = klc_by_idx.get(klc_idx)
        if klc is not None:
            eki = klc.get("klu_end_idx")
            if eki is not None:
                return int(eki)
        return klc_idx

    def _klu_safe(idx: int) -> dict[str, Any]:
        if 0 <= idx < len(klus):
            return klus[idx]
        return klus[0] if klus else {}

    dir_map: dict[str, str] = {"Up": "UP", "Down": "DOWN"}

    segment_records: list[SegmentRecord] = []
    for seg in segs:
        element_list: list[int] = [int(e) for e in seg.get("element_list", [])]
        if not element_list:
            continue

        first_bi = bi_by_idx.get(element_list[0])
        last_bi = bi_by_idx.get(element_list[-1])
        if first_bi is None or last_bi is None:
            continue

        first_klc_idx = int(first_bi["begin_klc_idx"])
        last_klc_idx = int(last_bi["end_klc_idx"])

        begin_klu_idx = _klu_start_from_klc(first_klc_idx)
        end_klu_idx = _klu_end_from_klc(last_klc_idx)

        begin_klu = _klu_safe(begin_klu_idx)
        end_klu = _klu_safe(end_klu_idx)

        t1 = _ms_timestamp_to_iso(begin_klu.get("time", 0))
        t2 = _ms_timestamp_to_iso(end_klu.get("time", 0))

        seg_dir = dir_map.get(str(seg.get("dir", "")), "UP")

        # p1: begin value of first bi (Up→low, Down→high)
        first_bi_dir = str(first_bi.get("direction", "Up"))
        p1 = float(begin_klu["low"]) if first_bi_dir == "Up" else float(begin_klu["high"])

        # p2: end value of last bi (Up→high, Down→low)
        last_bi_dir = str(last_bi.get("direction", "Up"))
        p2 = float(end_klu["high"]) if last_bi_dir == "Up" else float(end_klu["low"])

        # high/low across all KLUs covered by the segment
        seg_high = -float("inf")
        seg_low = float("inf")
        for klu_idx in range(begin_klu_idx, min(end_klu_idx + 1, len(klus))):
            klu = klus[klu_idx]
            seg_high = max(seg_high, float(klu.get("high", 0)))
            seg_low = min(seg_low, float(klu.get("low", 0)))

        if seg_high == -float("inf"):
            seg_high = max(float(p1), float(p2))
        if seg_low == float("inf"):
            seg_low = min(float(p1), float(p2))

        segment_records.append(
            SegmentRecord(
                idx=int(seg.get("id", 0)),
                begin_idx=begin_klu_idx,
                end_idx=end_klu_idx,
                t1=t1,
                t2=t2,
                p1=p1,
                p2=p2,
                high=seg_high,
                low=seg_low,
                dir=seg_dir,
                is_sure=bool(seg.get("is_sure", True)),
            )
        )

    return segment_records


def compute_level0_from_klines_rust(
    symbol: str,
    base_level: str,
    klines: Iterable[KlineRecord | Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
) -> LevelResult:
    """Compute level0 Bi/Seg using the Rust chan_py engine, then annotate ZS/structure in Python.

    Falls back to compute_level0_from_klines if chan_py is unavailable or raises.
    """
    if not _CHAN_PY_AVAILABLE:
        _log.info("chan_py not available – falling back to Python level0")
        return compute_level0_from_klines(
            symbol=symbol, base_level=base_level, klines=klines, config=config, use_rust=False
        )

    base_level_text, _kl_type = parse_base_level(base_level)

    try:
        klines_json = _klines_to_json_for_rust(klines)
        rust_raw = chan_py.compute_level0(klines_json)  # type: ignore[union-attr]
    except Exception:
        _log.warning("chan_py.compute_level0 failed – falling back to Python level0", exc_info=True)
        return compute_level0_from_klines(
            symbol=symbol, base_level=base_level, klines=klines, config=config, use_rust=False
        )

    rust_data: dict[str, Any] = json.loads(rust_raw) if isinstance(rust_raw, str) else rust_raw
    segment_records = _build_segment_records_from_rust(rust_data)

    # Use the existing build_level_from_segments to compute ZS and structure annotations
    bar_count = len(rust_data.get("klus", []))
    meta = {
        "kind": "level0",
        "symbol": symbol,
        "base_level": base_level,
        "bar_count": bar_count,
        "engine": "rust_chan_py",
        "seg_bsp_rule": "rust_chan_py_segbsp",
        "structure_rule": "center_expansion_connector_v1",
    }

    if not segment_records:
        return make_level_result(
            base_level=base_level,
            depth=0,
            source_level_id=None,
            confirmed_segments=[],
            preview_segments=[],
            confirmed_zs=[],
            preview_zs=[],
            confirmed_bsps=[],
            preview_bsps=[],
            meta=meta,
        )

    return build_level_from_segments(
        symbol=symbol,
        base_level=base_level,
        depth=0,
        segments=segment_records,
        meta=meta,
    )


def compute_level0_from_klines(
    symbol: str,
    base_level: str,
    klines: Iterable[KlineRecord | Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
    *,
    use_rust: bool = True,
):
    """Compute level0: Bi/Seg + ZS + structure annotations.

    When *use_rust* is True (default) and the Rust ``chan_py`` extension is
    available the computation delegates Bi/Seg detection to the Rust engine and
    only runs ZS / structure annotation in Python.  This flag is silently ignored
    when ``chan_py`` is not installed.
    """
    if use_rust and _CHAN_PY_AVAILABLE:
        try:
            return compute_level0_from_klines_rust(
                symbol=symbol, base_level=base_level, klines=klines, config=config
            )
        except Exception:
            _log.debug("Rust level0 path raised – falling back to Python", exc_info=True)

    base_level_text, kl_type = parse_base_level(base_level)
    conf = {
        "print_warning": False,
        "print_err_time": False,
    }
    if config:
        conf.update(dict(config))
    chan = CChan(code=symbol, lv_list=[kl_type], config=CChanConfig(conf), auto_load=False)
    chan.trigger_load({kl_type: klines_to_klu(klines)})
    return extract_level0(chan, kl_type, base_level_text, symbol)


def build_level_from_segments(
    *,
    symbol: str,
    base_level: str,
    depth: int,
    segments: Iterable[SegmentRecord | Mapping[str, Any]],
    source_level_id: str | None = None,
    meta: Mapping[str, Any] | None = None,
):
    normalized: list[SegmentRecord] = []
    for row in segments:
        item = row if isinstance(row, SegmentRecord) else _segment_record_from_mapping(row)
        normalized.append(item)
    normalized.sort(key=lambda item: (int(item.idx), int(item.begin_idx), int(item.end_idx)))
    normalized = [replace(item, idx=idx) for idx, item in enumerate(normalized)]

    segment_by_idx = {int(item.idx): item for item in normalized}
    zs_records = [
        _center_zs_to_record(idx, zs, segment_records=segment_by_idx)
        for idx, zs in enumerate(build_zs_list(normalized))
    ]
    annotated_segments = _annotate_segment_structure(normalized, zs_records)
    annotated_segments, strict_center_module = _annotate_strict_segment_structure(annotated_segments)

    confirmed_segments = [item for item in annotated_segments if item.is_sure]
    preview_segments = [item for item in annotated_segments if not item.is_sure]
    confirmed_zs = [item for item in zs_records if item.is_sure]
    preview_zs = [item for item in zs_records if not item.is_sure]

    payload_meta = {
        "kind": "recursive_source_level",
        "symbol": symbol,
        "base_level": base_level,
        "structure_rule": "center_expansion_connector_v1",
        "structure_counts": {
            STRUCTURE_CENTER: sum(1 for item in annotated_segments if item.structure_type == STRUCTURE_CENTER),
            STRUCTURE_EXPANSION: sum(1 for item in annotated_segments if item.structure_type == STRUCTURE_EXPANSION),
            STRUCTURE_CONNECTOR: sum(1 for item in annotated_segments if item.structure_type == STRUCTURE_CONNECTOR),
        },
        "strict_structure_rule": str(strict_center_module["structure_rule"]),
        "strict_structure_counts": dict(strict_center_module["structure_counts"]),
        "strict_center_module": strict_center_module,
    }
    if meta:
        payload_meta.update(dict(meta))

    return make_level_result(
        base_level=base_level,
        depth=depth,
        source_level_id=source_level_id,
        confirmed_segments=confirmed_segments,
        preview_segments=preview_segments,
        confirmed_zs=confirmed_zs,
        preview_zs=preview_zs,
        confirmed_bsps=[],
        preview_bsps=[],
        meta=payload_meta,
    )


# ---------------------------------------------------------------------------
# Self-test: compare Python vs Rust level0 output on sample klines
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    _SAMPLE_KLINES: list[dict[str, Any]] = [
        {"time": "2024-01-02 09:30:00", "open": 10.0, "high": 10.5, "low": 9.8, "close": 10.2, "volume": 1000},
        {"time": "2024-01-02 09:31:00", "open": 10.2, "high": 10.6, "low": 10.1, "close": 10.4, "volume": 1200},
        {"time": "2024-01-02 09:32:00", "open": 10.4, "high": 10.7, "low": 10.0, "close": 10.1, "volume": 900},
        {"time": "2024-01-02 09:33:00", "open": 10.1, "high": 10.3, "low": 9.7, "close": 9.9, "volume": 1500},
        {"time": "2024-01-02 09:34:00", "open": 9.9, "high": 10.2, "low": 9.6, "close": 10.0, "volume": 1100},
        {"time": "2024-01-02 09:35:00", "open": 10.0, "high": 10.8, "low": 9.9, "close": 10.7, "volume": 1300},
        {"time": "2024-01-02 09:36:00", "open": 10.7, "high": 11.0, "low": 10.5, "close": 10.6, "volume": 800},
        {"time": "2024-01-02 09:37:00", "open": 10.6, "high": 10.9, "low": 10.3, "close": 10.8, "volume": 950},
        {"time": "2024-01-02 09:38:00", "open": 10.8, "high": 11.2, "low": 10.6, "close": 10.9, "volume": 1400},
        {"time": "2024-01-02 09:39:00", "open": 10.9, "high": 11.1, "low": 10.4, "close": 10.5, "volume": 1050},
        {"time": "2024-01-02 09:40:00", "open": 10.5, "high": 10.7, "low": 10.1, "close": 10.3, "volume": 1150},
        {"time": "2024-01-02 09:41:00", "open": 10.3, "high": 10.6, "low": 9.9, "close": 10.0, "volume": 1250},
        {"time": "2024-01-02 09:42:00", "open": 10.0, "high": 10.4, "low": 9.7, "close": 10.2, "volume": 1350},
        {"time": "2024-01-02 09:43:00", "open": 10.2, "high": 10.9, "low": 10.0, "close": 10.8, "volume": 1000},
        {"time": "2024-01-02 09:44:00", "open": 10.8, "high": 11.3, "low": 10.5, "close": 11.0, "volume": 1600},
        {"time": "2024-01-02 09:45:00", "open": 11.0, "high": 11.2, "low": 10.4, "close": 10.6, "volume": 1400},
        {"time": "2024-01-02 09:46:00", "open": 10.6, "high": 10.7, "low": 10.2, "close": 10.4, "volume": 900},
        {"time": "2024-01-02 09:47:00", "open": 10.4, "high": 10.9, "low": 10.3, "close": 10.8, "volume": 1100},
        {"time": "2024-01-02 09:48:00", "open": 10.8, "high": 11.1, "low": 10.5, "close": 10.7, "volume": 1000},
        {"time": "2024-01-02 09:49:00", "open": 10.7, "high": 11.0, "low": 10.4, "close": 10.9, "volume": 1200},
    ]

    print("=" * 60)
    print("chan_py Rust Bridge Self-Test")
    print("=" * 60)

    py_result = compute_level0_from_klines(
        symbol="TEST",
        base_level="1M",
        klines=_SAMPLE_KLINES,
        use_rust=False,
    )
    py_segs = py_result.data.all_segments()
    py_seg_count = len(py_segs)
    py_dirs = [s.dir for s in py_segs]
    py_closes = [s.p2 for s in py_segs]
    print(f"\nPython path: {py_seg_count} segments")
    for i, seg in enumerate(py_segs):
        print(f"  Seg[{i}] dir={seg.dir} p1={seg.p1:.4f} p2={seg.p2:.4f} "
              f"high={seg.high:.4f} low={seg.low:.4f} is_sure={seg.is_sure}")

    if _CHAN_PY_AVAILABLE:
        rust_result = compute_level0_from_klines(
            symbol="TEST",
            base_level="1M",
            klines=_SAMPLE_KLINES,
            use_rust=True,
        )
        rust_segs = rust_result.data.all_segments()
        rust_seg_count = len(rust_segs)
        rust_dirs = [s.dir for s in rust_segs]
        rust_closes = [s.p2 for s in rust_segs]
        print(f"\nRust path:  {rust_seg_count} segments")
        for i, seg in enumerate(rust_segs):
            print(f"  Seg[{i}] dir={seg.dir} p1={seg.p1:.4f} p2={seg.p2:.4f} "
                  f"high={seg.high:.4f} low={seg.low:.4f} is_sure={seg.is_sure}")

        print("\n--- Comparison ---")
        match = True

        if py_seg_count != rust_seg_count:
            print(f"  SEGMENT COUNT MISMATCH: Python={py_seg_count} vs Rust={rust_seg_count}")
            match = False
        else:
            print(f"  Segment count match: {py_seg_count}")

        if py_dirs == rust_dirs:
            print(f"  Direction match: {py_dirs}")
        else:
            print(f"  DIRECTION MISMATCH: Python={py_dirs} vs Rust={rust_dirs}")
            match = False

        for i, (py_seg, rust_seg) in enumerate(zip(py_segs, rust_segs)):
            p_close = round(py_seg.p2, 4)
            r_close = round(rust_seg.p2, 4)
            if abs(p_close - r_close) < 0.001:
                print(f"  Seg[{i}] close match: {p_close:.4f}")
            else:
                print(f"  Seg[{i}] CLOSE MISMATCH: Python={p_close:.4f} vs Rust={r_close:.4f}")
                match = False

        if match:
            print("\n  *** ALL CHECKS PASSED ***")
        else:
            print("\n  *** SOME CHECKS FAILED ***")
    else:
        print("\nchan_py not installed – Rust path skipped")
        print("Install chan_py to enable the Rust comparison test.")
