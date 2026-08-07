from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..io.data_sources import supported_base_levels_text, supported_data_sources_text
from ..io.mt5_snapshot import build_mt5_chart_snapshot_from_segments, dump_mt5_chart_snapshot_json
from ..io.source_loader import build_default_prefix, load_or_fetch_klines, normalize_snapshot_rows
from ..pipeline.alternating_group_flow import run_alternating_group_flow_from_klines
from ..reporting.group_box_flow_html import render_group_box_flow_html
from ..reporting.l0_l1_overlay_html import render_l0_l1_l2_overlay_html


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chan-recursive-alternating",
        description="v3 alternating-only grouped flow with pluggable data source and base level.",
    )
    parser.add_argument("--data-source", type=str, default="file", help=f"data source: {supported_data_sources_text()}")
    parser.add_argument("--input", type=Path, default=None, help="required when data-source=file")
    parser.add_argument("--symbol", type=str, default="XAUUSD")
    parser.add_argument("--base-level", type=str, default="1M", help=f"base timeframe: {supported_base_levels_text()}")
    parser.add_argument("--max-depth", type=int, default=2)
    parser.add_argument("--start-date", type=str, default="2025-01-01")
    parser.add_argument("--end-date", type=str, default="")
    parser.add_argument("--chunk-days", type=int, default=14)
    parser.add_argument("--market", type=str, default="auto")
    parser.add_argument("--instrument", type=str, default="stock")
    parser.add_argument("--max-retry", type=int, default=3)
    parser.add_argument("--max-bars", type=int, default=120000)
    parser.add_argument("--yfinance-auto-adjust", action="store_true")
    parser.add_argument("--ab-min-run-len", type=int, default=1)
    parser.add_argument("--ab-confirm-opposite-len", type=int, default=1)
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts"))
    parser.add_argument("--output-prefix", type=str, default="")
    parser.add_argument("--line-width", type=float, default=0.85)
    parser.add_argument("--mt5-layer", type=str, default="L1", choices=["L0", "L1", "L2"], help="which final segment layer to export for MT5")
    parser.add_argument("--mt5-output", type=Path, default=None, help="optional direct MT5 snapshot output path")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    klines, source_meta = load_or_fetch_klines(
        data_source=str(args.data_source),
        input_path=args.input,
        symbol=str(args.symbol),
        base_level=str(args.base_level),
        start_date=str(args.start_date),
        end_date=str(args.end_date),
        chunk_days=int(args.chunk_days),
        market=str(args.market),
        instrument=str(args.instrument),
        max_retry=int(args.max_retry),
        max_bars=int(args.max_bars),
        yfinance_auto_adjust=bool(args.yfinance_auto_adjust),
    )

    symbol = str(source_meta.get("symbol") or args.symbol)
    base_level = str(source_meta.get("base_level") or args.base_level).upper()
    prefix = str(args.output_prefix).strip() or build_default_prefix(
        source_meta=source_meta,
        symbol=symbol,
        base_level=base_level,
    )
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    input_snapshot_path = output_dir / f"{prefix}_input_snapshot.json"
    preview_json_path = output_dir / f"{prefix}_alternating_preview.json"
    boxed_json_path = output_dir / f"{prefix}_alternating_group_boxed.json"
    boxed_html_path = output_dir / f"{prefix}_alternating_group_boxed.html"
    stage2_refinement_json_path = output_dir / f"{prefix}_stage2_refinement.json"
    l2_refinement_json_path = output_dir / f"{prefix}_l2_refinement.json"
    l1_json_path = output_dir / f"{prefix}_l1_final_segments.json"
    l2_json_path = output_dir / f"{prefix}_l2_final_segments.json"
    l0_json_path = output_dir / f"{prefix}_l0_segments.json"
    mt5_json_path = output_dir / f"{prefix}_mt5_segments.json"
    l0_l1_l2_overlay_html_path = output_dir / f"{prefix}_l0_l1_l2_overlay.html"
    manifest_path = output_dir / f"{prefix}_alternating_flow_manifest.json"

    normalized_rows = normalize_snapshot_rows(klines)
    input_snapshot_path.write_text(json.dumps(normalized_rows, ensure_ascii=False), encoding="utf-8")

    payload = run_alternating_group_flow_from_klines(
        symbol=symbol,
        base_level=base_level,
        klines=normalized_rows,
        max_depth=int(args.max_depth),
        ab_min_run_len=int(args.ab_min_run_len),
        ab_confirm_opposite_len=int(args.ab_confirm_opposite_len),
        connect_group_gaps=True,
        mark_connected_groups=True,
        enable_singleton_contained_merge=True,
        enable_adjacent_same_direction_merge=True,
    )

    derived = dict(payload.get("_derived") or {})
    l0_segments = list(derived.get("l0_segments") or [])
    stage2_refinement = dict(payload.get("stage2_refinement") or {})
    l1_projection = dict(payload.get("l1_projection") or {})
    l1_segments = list(l1_projection.get("final_l1_segments") or [])
    l2_stage = dict(payload.get("l2_stage") or {})
    l2_refinement = dict(payload.get("l2_refinement") or {})
    l2_projection = dict(payload.get("l2_projection") or {})
    l2_segments = list(l2_projection.get("final_l2_segments") or [])
    preview_payload = {
        "input": str(input_snapshot_path),
        "source_meta": source_meta,
        "symbol": symbol,
        "base_level": base_level,
        "max_depth": int(args.max_depth),
        **payload["preview"],
    }
    preview_json_path.write_text(json.dumps(preview_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    boxed_payload = {
        "input": str(input_snapshot_path),
        "source_meta": source_meta,
        "symbol": symbol,
        "base_level": base_level,
        "max_depth": int(args.max_depth),
        **payload["group_box_flow"],
    }
    boxed_json_path.write_text(json.dumps(boxed_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    stage2_refinement_payload = {
        "input_snapshot": str(input_snapshot_path),
        "source_group_boxed_json": str(boxed_json_path),
        "source_meta": source_meta,
        "symbol": symbol,
        "base_level": base_level,
        **stage2_refinement,
    }
    stage2_refinement_json_path.write_text(json.dumps(stage2_refinement_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    l2_refinement_payload = {
        "input_snapshot": str(input_snapshot_path),
        "source_l1_json": str(l1_json_path),
        "source_meta": source_meta,
        "symbol": symbol,
        "base_level": base_level,
        **l2_refinement,
    }
    l2_refinement_json_path.write_text(json.dumps(l2_refinement_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    l1_payload = {
        "input_snapshot": str(input_snapshot_path),
        "source_group_boxed_json": str(boxed_json_path),
        "source_meta": source_meta,
        "symbol": symbol,
        "base_level": base_level,
        **l1_projection,
    }
    l1_json_path.write_text(json.dumps(l1_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    l2_payload = {
        "input_snapshot": str(input_snapshot_path),
        "source_l1_json": str(l1_json_path),
        "source_meta": source_meta,
        "symbol": symbol,
        "base_level": base_level,
        "l2_stage": l2_stage,
        **l2_projection,
    }
    l2_json_path.write_text(json.dumps(l2_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    mt5_layer = str(args.mt5_layer).upper()
    l0_snapshot = build_mt5_chart_snapshot_from_segments(
        l0_segments,
        symbol=symbol,
        base_level=base_level,
        layer="L0",
        source_info={
            "kind": "alternating_only_flow",
            "input_snapshot": str(input_snapshot_path),
            "source_json": str(l0_json_path),
            "segment_layer": "L0",
            "source_segment_count": int(len(l0_segments)),
        },
    )
    dump_mt5_chart_snapshot_json(l0_snapshot, l0_json_path)

    if mt5_layer == "L0":
        mt5_segments = l0_segments
        mt5_source_json = l0_json_path
    elif mt5_layer == "L1":
        mt5_segments = l1_segments
        mt5_source_json = l1_json_path
    else:
        mt5_segments = l2_segments
        mt5_source_json = l2_json_path
    mt5_snapshot = build_mt5_chart_snapshot_from_segments(
        mt5_segments,
        symbol=symbol,
        base_level=base_level,
        layer=mt5_layer,
        source_info={
            "kind": "alternating_only_flow",
            "input_snapshot": str(input_snapshot_path),
            "source_json": str(mt5_source_json),
            "segment_layer": mt5_layer,
            "source_segment_count": int(len(mt5_segments)),
        },
    )
    dump_mt5_chart_snapshot_json(mt5_snapshot, mt5_json_path)
    mt5_target_path = None
    if args.mt5_output is not None:
        mt5_target_path = dump_mt5_chart_snapshot_json(mt5_snapshot, args.mt5_output)

    subtitle = (
        f"data_source={source_meta.get('data_source')} | "
        f"groups: {payload['group_box_flow']['counts']['initial_group_count']} -> "
        f"{payload['group_box_flow']['counts']['after_singleton_group_count']} -> "
        f"{payload['group_box_flow']['counts']['final_group_count']} | "
        f"upgrade-review={payload['group_box_flow']['counts'].get('upgrade_review_overlap_center_group_count', 0)} | "
        f"stage2-refined={stage2_refinement.get('refined_group_count', 0)} | "
        f"l2-refined={l2_refinement.get('refined_group_count', 0)}"
    )
    html = render_group_box_flow_html(
        segments=l0_segments,
        groups=list(payload["group_box_flow"]["groups_final"]),
        review_candidates=list((payload["group_box_flow"].get("upgrade_review") or {}).get("overlap_center_groups") or []),
        title=f"{symbol} alternating-only grouped flow (v3)",
        subtitle=subtitle,
        line_width=float(args.line_width),
    )
    boxed_html_path.write_text(html, encoding="utf-8")

    overlay_html = render_l0_l1_l2_overlay_html(
        l0_segments=l0_segments,
        l1_segments=l1_segments,
        l2_segments=l2_segments,
        title=f"{symbol} L0 + L1 + L2 overlay (v3 alternating-only)",
        subtitle=(
            f"data_source={source_meta.get('data_source')} | "
            f"L0={len(l0_segments)} | L1={len(l1_segments)} | L2={len(l2_segments)} | "
            f"L1 continuity={'pass' if l1_projection.get('continuity_check_passed') else 'fail'} | "
            f"L2 continuity={'pass' if l2_projection.get('continuity_check_passed') else 'fail'}"
        ),
    )
    l0_l1_l2_overlay_html_path.write_text(overlay_html, encoding="utf-8")

    manifest = {
        "version": "v3",
        "flow": "alternating_only",
        "source_meta": source_meta,
        "symbol": symbol,
        "base_level": base_level,
        "max_depth": int(args.max_depth),
        "ab_min_run_len": int(args.ab_min_run_len),
        "ab_confirm_opposite_len": int(args.ab_confirm_opposite_len),
        "files": {
            "input_snapshot": str(input_snapshot_path),
            "preview_json": str(preview_json_path),
            "boxed_json": str(boxed_json_path),
            "boxed_html": str(boxed_html_path),
            "stage2_refinement_json": str(stage2_refinement_json_path),
            "l2_refinement_json": str(l2_refinement_json_path),
            "l1_json": str(l1_json_path),
            "l2_json": str(l2_json_path),
            "l0_json": str(l0_json_path),
            "mt5_segments_json": str(mt5_json_path),
            "l0_l1_l2_overlay_html": str(l0_l1_l2_overlay_html_path),
        },
        "summary": {
            "l0_segment_count": int(payload["l0_segment_count"]),
            "preview_connected_group_count": int(payload["preview"]["connected_group_count"]),
            "final_group_count": int(payload["group_box_flow"]["counts"]["final_group_count"]),
            "stage2_refined_group_count": int(stage2_refinement.get("refined_group_count") or 0),
            "stage2_effective_split_group_count": int(stage2_refinement.get("effective_split_group_count") or 0),
            "l2_refined_group_count": int(l2_refinement.get("refined_group_count") or 0),
            "l2_effective_split_group_count": int(l2_refinement.get("effective_split_group_count") or 0),
            "final_l0_segment_count": int(len(l0_segments)),
            "final_l1_segment_count": int(l1_projection.get("final_l1_segment_count") or 0),
            "final_l2_segment_count": int(l2_projection.get("final_l2_segment_count") or 0),
            "mt5_layer": mt5_layer,
            "mt5_segment_count": int(len(mt5_segments)),
        },
    }
    if mt5_target_path is not None:
        manifest["files"]["mt5_segments_target_json"] = str(mt5_target_path)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({**manifest, "manifest_path": str(manifest_path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
