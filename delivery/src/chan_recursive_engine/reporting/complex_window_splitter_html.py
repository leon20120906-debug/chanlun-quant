from __future__ import annotations

from html import escape
from typing import Any, Mapping


def render_complex_window_splitter_html(
    payload: Mapping[str, Any],
    *,
    title: str,
) -> str:
    groups = list(payload.get("groups") or [])
    if not groups:
        return f"<html><body><h1>{escape(title)}</h1><p>No qualified groups.</p></body></html>"

    panel_width = 3200
    panel_height = 980
    pad_l, pad_r, pad_t, pad_b = 80.0, 40.0, 90.0, 120.0
    draw_w = panel_width - pad_l - pad_r
    draw_h = panel_height - pad_t - pad_b

    parts: list[str] = []
    parts.append(f"<!doctype html><html><head><meta charset='utf-8'><title>{escape(title)}</title><style>")
    parts.append(
        "body{margin:0;background:#0b1020;color:#e2e8f0;font-family:Segoe UI,Arial,sans-serif;}"
        ".wrap{padding:14px 18px 40px;}"
        ".panel{margin:0 0 16px 0;border:1px solid #1f2a44;border-radius:14px;overflow:hidden;background:#0b1020;box-shadow:0 6px 18px rgba(0,0,0,.22)}"
        ".panel-head{padding:10px 14px 4px 14px;background:#0f172a;border-bottom:1px solid #1f2a44;}"
        ".panel-title{font-size:18px;font-weight:700;color:#f8fafc;margin:0 0 4px 0;}"
        ".panel-meta{font-size:12px;color:#94a3b8;margin:2px 0;}"
        "svg{display:block;width:100%;height:auto;background:#0b1020;}"
        ".grid{stroke:#1f2a44;stroke-width:1;opacity:.45}"
        ".axis{fill:#64748b;font-size:10px}"
        ".seg-up{stroke:#34d399;stroke-width:2.2;opacity:.95}"
        ".seg-down{stroke:#f87171;stroke-width:2.2;opacity:.95}"
        ".seg-label{fill:#e2e8f0;font-size:12px;font-weight:700;paint-order:stroke;stroke:#111827;stroke-width:3}"
        ".seg-bottom-label{fill:#94a3b8;font-size:9px;font-weight:600}"
        ".coarse-center{fill:rgba(244,114,182,.06);stroke:#f472b6;stroke-width:3.0;stroke-dasharray:11 4}"
        ".phase-center{fill:rgba(96,165,250,.10);stroke:#60a5fa;stroke-width:2.8}"
        ".trend-up{fill:none;stroke:#22c55e;stroke-width:3.0}"
        ".trend-down{fill:none;stroke:#ef4444;stroke-width:3.0}"
        ".block-label{fill:#f8fafc;font-size:12px;font-weight:700;paint-order:stroke;stroke:#111827;stroke-width:3}"
        ".title{fill:#f8fafc;font-size:20px;font-weight:700}"
        ".sub{fill:#94a3b8;font-size:12px}"
        "</style></head><body><div class='wrap'>"
    )

    for group in groups:
        segments = list(group.get("segments") or [])
        blocks = list(group.get("blocks") or [])
        coarse_centers = list(group.get("coarse_centers") or [])
        if not segments:
            continue
        min_idx = min(int(seg["idx"]) for seg in segments)
        max_idx = max(int(seg["idx"]) for seg in segments) + 1
        min_price = min(float(seg["low"]) for seg in segments)
        max_price = max(float(seg["high"]) for seg in segments)
        margin = max((max_price - min_price) * 0.06, 0.2)
        min_price -= margin
        max_price += margin

        def xmap(i: int | float) -> float:
            return pad_l + (float(i) - min_idx) / max(max_idx - min_idx, 1e-9) * draw_w

        def ymap(p: int | float) -> float:
            return pad_t + (max_price - float(p)) / max(max_price - min_price, 1e-9) * draw_h

        seg_by_idx = {int(seg["idx"]): dict(seg) for seg in segments}
        svg: list[str] = []
        svg.append(f"<svg viewBox='0 0 {panel_width} {panel_height}' preserveAspectRatio='none'>")

        for idx in range(min_idx, max_idx + 1):
            x = xmap(idx)
            svg.append(f"<line class='grid' x1='{x:.2f}' y1='{pad_t:.2f}' x2='{x:.2f}' y2='{pad_t + draw_h:.2f}'/>")
            if idx < max_idx:
                label_y = pad_t + draw_h + 22 + (10 if (idx - min_idx) % 2 else 0)
                svg.append(
                    f"<text class='seg-bottom-label' x='{xmap(idx + 0.5):.2f}' y='{label_y:.2f}' text-anchor='middle'>{idx}</text>"
                )

        for k in range(0, 9):
            y = pad_t + draw_h * k / 8
            price = max_price - (max_price - min_price) * k / 8
            svg.append(f"<line class='grid' x1='{pad_l:.2f}' y1='{y:.2f}' x2='{panel_width - pad_r:.2f}' y2='{y:.2f}'/>")
            svg.append(f"<text class='axis' x='{pad_l - 8:.2f}' y='{y + 3:.2f}' text-anchor='end'>{price:.2f}</text>")

        for seg in segments:
            idx = int(seg["idx"])
            x1, x2 = xmap(idx), xmap(idx + 1)
            xm = (x1 + x2) / 2.0
            direction = str(seg.get("dir", "")).lower().strip()
            css = "seg-up" if direction == "up" else "seg-down"
            if direction == "up":
                y1 = ymap(float(seg["low"]))
                y2 = ymap(float(seg["high"]))
            else:
                y1 = ymap(float(seg["high"]))
                y2 = ymap(float(seg["low"]))
            ym = (y1 + y2) / 2.0
            label_dy = -8.0 if abs(y2 - y1) > 18 else (-14.0 if direction == "up" else 14.0)
            tip = f"seg{idx} dir={direction} low={seg['low']} high={seg['high']}"
            svg.append(
                f"<line class='{css}' x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}'><title>{escape(tip)}</title></line>"
            )
            svg.append(
                f"<text class='seg-label' x='{xm:.2f}' y='{ym + label_dy:.2f}' text-anchor='middle'>seg{idx}</text>"
            )

        for pos, center in enumerate(coarse_centers, 1):
            x1 = xmap(int(center["start_seg"]))
            x2 = xmap(int(center["end_seg"]) + 1)
            y1 = ymap(float(center["center_high"]))
            y2 = ymap(float(center["center_low"]))
            rx, ry = min(x1, x2), min(y1, y2)
            rw, rh = abs(x2 - x1), abs(y2 - y1)
            tip = (
                f"coarse center #{pos} seg={center['start_seg']}-{center['end_seg']} "
                f"overlap={center['center_low']}-{center['center_high']} count={center['segment_count']}"
            )
            svg.append(
                f"<rect class='coarse-center' x='{rx:.2f}' y='{ry:.2f}' width='{rw:.2f}' height='{max(rh,10):.2f}'><title>{escape(tip)}</title></rect>"
            )
            svg.append(f"<text class='block-label' x='{rx + 4:.2f}' y='{ry + 13:.2f}'>MC{pos}</text>")

        for pos, block in enumerate(blocks, 1):
            x1 = xmap(int(block["start_seg"]))
            x2 = xmap(int(block["end_seg"]) + 1)
            rx = min(x1, x2)
            rw = abs(x2 - x1)
            if block["kind"] == "center":
                y1 = ymap(float(block["zone_high"]))
                y2 = ymap(float(block["zone_low"]))
                ry = min(y1, y2)
                rh = abs(y2 - y1)
                css = "phase-center"
                label = f"C{pos}:{block['start_seg']}-{block['end_seg']}"
                tip = (
                    f"phase center seg={block['start_seg']}-{block['end_seg']} "
                    f"zone={block['zone_low']}-{block['zone_high']} source={block.get('source','')}"
                )
            else:
                window = [seg_by_idx[idx] for idx in range(int(block["start_seg"]), int(block["end_seg"]) + 1) if idx in seg_by_idx]
                high = max(float(seg["high"]) for seg in window)
                low = min(float(seg["low"]) for seg in window)
                y1 = ymap(high)
                y2 = ymap(low)
                ry = min(y1, y2)
                rh = abs(y2 - y1)
                css = "trend-up" if str(block.get("direction")) == "up" else "trend-down"
                label = f"T{pos}:{block['start_seg']}-{block['end_seg']}"
                tip = (
                    f"trend seg={block['start_seg']}-{block['end_seg']} dir={block.get('direction')} source={block.get('source','')}"
                )
            svg.append(
                f"<rect class='{css}' x='{rx:.2f}' y='{ry:.2f}' width='{rw:.2f}' height='{max(rh,10):.2f}'><title>{escape(tip)}</title></rect>"
            )
            label_y = ry - 4 if ry > pad_t + 18 else ry + 14
            svg.append(f"<text class='block-label' x='{rx + 4:.2f}' y='{label_y:.2f}'>{escape(label)}</text>")

        svg.append(f"<text class='title' x='{pad_l:.2f}' y='34'>{escape(str(group.get('group_label')))}</text>")
        block_summary = ' | '.join(
            f"{block['kind']}:{block['start_seg']}-{block['end_seg']}" + (f"({block.get('direction')})" if block.get('direction') else '')
            for block in blocks
        )
        notes = '；'.join(str(item) for item in (group.get('notes') or []))
        svg.append(f"<text class='sub' x='{pad_l:.2f}' y='54'>blocks: {escape(block_summary)}</text>")
        svg.append(f"<text class='sub' x='{pad_l:.2f}' y='70'>notes: {escape(notes)}</text>")
        svg.append("</svg>")

        parts.append("<section class='panel'>")
        parts.append("<div class='panel-head'>")
        parts.append(f"<div class='panel-title'>{escape(str(group.get('group_label')))} complex split</div>")
        parts.append(f"<div class='panel-meta'>seg range: {group.get('start_seg')} - {group.get('end_seg')} | total segs: {group.get('segment_count')}</div>")
        parts.append("<div class='panel-meta'>粉色虚框 = 原始大中枢(>=11 seg)；蓝框 = phase center；绿/红框 = trend；每根线段本体旁直接标注 seg 序号</div>")
        parts.append("</div>")
        parts.append(''.join(svg))
        parts.append("</section>")

    parts.append("</div></body></html>")
    return ''.join(parts)
