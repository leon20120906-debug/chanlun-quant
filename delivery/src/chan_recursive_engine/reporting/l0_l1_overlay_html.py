from __future__ import annotations

from html import escape
from typing import Any, Mapping


def _line_css_for_direction(prefix: str, direction: str) -> str:
    return f"{prefix}-up" if str(direction).upper() == "UP" else f"{prefix}-down"


def render_l0_l1_overlay_html(
    *,
    l0_segments: list[Mapping[str, Any]],
    l1_segments: list[Mapping[str, Any]],
    title: str,
    subtitle: str,
    l0_line_width: float = 0.9,
    l1_line_width: float = 4.8,
) -> str:
    return render_l0_l1_l2_overlay_html(
        l0_segments=l0_segments,
        l1_segments=l1_segments,
        l2_segments=[],
        title=title,
        subtitle=subtitle,
        l0_line_width=l0_line_width,
        l1_line_width=l1_line_width,
        l2_line_width=7.0,
    )


def render_l0_l1_l2_overlay_html(
    *,
    l0_segments: list[Mapping[str, Any]],
    l1_segments: list[Mapping[str, Any]],
    l2_segments: list[Mapping[str, Any]],
    title: str,
    subtitle: str,
    l0_line_width: float = 0.9,
    l1_line_width: float = 4.8,
    l2_line_width: float = 7.2,
) -> str:
    width = 3600
    height = 1100
    pad_l, pad_r, pad_t, pad_b = 72.0, 30.0, 82.0, 78.0
    draw_w = width - pad_l - pad_r
    draw_h = height - pad_t - pad_b

    all_segments = [*l0_segments, *l1_segments, *l2_segments]
    min_idx = min(int(seg["begin_idx"]) for seg in all_segments)
    max_idx = max(int(seg["end_idx"]) for seg in all_segments)
    min_price = min(float(seg["low"]) for seg in all_segments)
    max_price = max(float(seg["high"]) for seg in all_segments)
    pr = max(max_price - min_price, 1e-9)
    margin = pr * 0.05
    min_price -= margin
    max_price += margin

    def xmap(v: int | float) -> float:
        return pad_l + (float(v) - min_idx) / max(max_idx - min_idx, 1e-9) * draw_w

    def ymap(v: int | float) -> float:
        return pad_t + (max_price - float(v)) / max(max_price - min_price, 1e-9) * draw_h

    parts: list[str] = []
    parts.append(f"<!doctype html><html><head><meta charset='utf-8'><title>{escape(title)}</title><style>")
    parts.append(
        "body{margin:0;background:#0b1020;color:#e2e8f0;font-family:Segoe UI,Arial,sans-serif;}"
        "svg{display:block;width:100vw;height:100vh;background:#0b1020;}"
        ".grid{stroke:#1f2a44;stroke-width:1;opacity:.45}"
        ".axis{fill:#64748b;font-size:10px}"
        f".l0-up{{stroke:#34d399;stroke-width:{l0_line_width};opacity:.55}}"
        f".l0-down{{stroke:#f87171;stroke-width:{l0_line_width};opacity:.55}}"
        f".l1-up{{stroke:#22c55e;stroke-width:{l1_line_width};opacity:.95;stroke-linecap:round}}"
        f".l1-down{{stroke:#ef4444;stroke-width:{l1_line_width};opacity:.95;stroke-linecap:round}}"
        f".l2-up{{stroke:#38bdf8;stroke-width:{l2_line_width};opacity:.98;stroke-linecap:round}}"
        f".l2-down{{stroke:#f59e0b;stroke-width:{l2_line_width};opacity:.98;stroke-linecap:round}}"
        ".l1-label,.l2-label{fill:#f8fafc;font-size:11px;font-weight:700;paint-order:stroke;stroke:#111827;stroke-width:2}"
        ".title{fill:#f8fafc;font-size:20px;font-weight:700}"
        ".sub{fill:#94a3b8;font-size:12px}"
        "</style></head><body>"
    )
    parts.append(f"<svg viewBox='0 0 {width} {height}' preserveAspectRatio='none'>")

    step = max(1, (max_idx - min_idx) // 24)
    for idx in range(min_idx, max_idx + 1, step):
        x = xmap(idx)
        parts.append(f"<line class='grid' x1='{x:.2f}' y1='{pad_t:.2f}' x2='{x:.2f}' y2='{pad_t + draw_h:.2f}'/>")
        parts.append(f"<text class='axis' x='{x:.2f}' y='{pad_t + draw_h + 15:.2f}' text-anchor='middle'>{idx}</text>")

    for k in range(9):
        y = pad_t + draw_h * k / 8
        price = max_price - (max_price - min_price) * k / 8
        parts.append(f"<line class='grid' x1='{pad_l:.2f}' y1='{y:.2f}' x2='{width - pad_r:.2f}' y2='{y:.2f}'/>")
        parts.append(f"<text class='axis' x='{pad_l - 6:.2f}' y='{y + 3:.2f}' text-anchor='end'>{price:.2f}</text>")

    for seg in l0_segments:
        css = _line_css_for_direction("l0", str(seg.get("dir", "")))
        x1 = xmap(float(seg["begin_idx"]))
        x2 = xmap(float(seg["end_idx"]))
        y1 = ymap(float(seg["p1"]))
        y2 = ymap(float(seg["p2"]))
        tip = f"L0 seg{seg.get('idx')} {seg.get('dir')} [{seg.get('begin_idx')},{seg.get('end_idx')}]"
        parts.append(f"<line class='{css}' x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}'><title>{escape(tip)}</title></line>")

    for seg in l1_segments:
        css = _line_css_for_direction("l1", str(seg.get("dir", "")))
        x1 = xmap(float(seg["begin_idx"]))
        x2 = xmap(float(seg["end_idx"]))
        y1 = ymap(float(seg["p1"]))
        y2 = ymap(float(seg["p2"]))
        label_x = (x1 + x2) / 2.0
        label_y = min(y1, y2) - 6.0
        tip = f"L1 seg{seg.get('idx')} {seg.get('dir')} [{seg.get('begin_idx')},{seg.get('end_idx')}] src={seg.get('source_begin_idx')}-{seg.get('source_end_idx')}"
        parts.append(f"<line class='{css}' x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}'><title>{escape(tip)}</title></line>")
        parts.append(f"<text class='l1-label' x='{label_x:.2f}' y='{label_y:.2f}' text-anchor='middle'>L1-{int(seg['idx'])}</text>")

    for seg in l2_segments:
        css = _line_css_for_direction("l2", str(seg.get("dir", "")))
        x1 = xmap(float(seg["begin_idx"]))
        x2 = xmap(float(seg["end_idx"]))
        y1 = ymap(float(seg["p1"]))
        y2 = ymap(float(seg["p2"]))
        label_x = (x1 + x2) / 2.0
        label_y = min(y1, y2) - 12.0
        tip = f"L2 seg{seg.get('idx')} {seg.get('dir')} [{seg.get('begin_idx')},{seg.get('end_idx')}] src={seg.get('source_begin_idx')}-{seg.get('source_end_idx')}"
        parts.append(f"<line class='{css}' x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}'><title>{escape(tip)}</title></line>")
        parts.append(f"<text class='l2-label' x='{label_x:.2f}' y='{label_y:.2f}' text-anchor='middle'>L2-{int(seg['idx'])}</text>")

    parts.append(f"<text class='title' x='{pad_l:.2f}' y='32'>{escape(title)}</text>")
    parts.append(f"<text class='sub' x='{pad_l:.2f}' y='52'>{escape(subtitle)}</text>")
    parts.append(f"<text class='sub' x='{pad_l:.2f}' y='69'>L0 = thin lines, L1 = thick lines, L2 = thickest lines</text>")
    parts.append("</svg></body></html>")
    return "".join(parts)


__all__ = ["render_l0_l1_overlay_html", "render_l0_l1_l2_overlay_html"]
