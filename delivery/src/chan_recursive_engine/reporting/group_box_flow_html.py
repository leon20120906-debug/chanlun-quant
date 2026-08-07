from __future__ import annotations

from html import escape
from typing import Any, Mapping


def render_group_box_flow_html(
    *,
    segments: list[Mapping[str, Any]],
    groups: list[Mapping[str, Any]],
    review_candidates: list[Mapping[str, Any]] | None = None,
    title: str,
    subtitle: str,
    line_width: float = 0.85,
    show_seg_labels: bool = False,
) -> str:
    width = 3200
    height = 1100
    pad_l, pad_r, pad_t, pad_b = 70.0, 30.0, 80.0, 70.0
    draw_w = width - pad_l - pad_r
    draw_h = height - pad_t - pad_b

    min_idx = min(int(s["idx"]) for s in segments)
    max_idx = max(int(s["idx"]) for s in segments) + 1
    min_price = min(float(s["low"]) for s in segments)
    max_price = max(float(s["high"]) for s in segments)
    pr = max(max_price - min_price, 1e-9)
    margin = pr * 0.04
    min_price -= margin
    max_price += margin

    def xmap(i: int | float) -> float:
        return pad_l + (float(i) - min_idx) / max(max_idx - min_idx, 1e-9) * draw_w

    def ymap(p: int | float) -> float:
        return pad_t + (max_price - float(p)) / max(max_price - min_price, 1e-9) * draw_h

    review_by_label = {
        str(item.get("label")): dict(item)
        for item in (review_candidates or [])
        if str(item.get("label") or "").strip()
    }

    parts: list[str] = []
    parts.append(f"<!doctype html><html><head><meta charset='utf-8'><title>{escape(title)}</title><style>")
    parts.append(
        "body{margin:0;background:#0b1020;color:#e2e8f0;font-family:Segoe UI,Arial,sans-serif;}"
        "svg{display:block;width:100vw;height:100vh;background:#0b1020;}"
        ".grid{stroke:#1f2a44;stroke-width:1;opacity:.45}"
        ".axis{fill:#64748b;font-size:10px}"
        f".seg-up{{stroke:#34d399;stroke-width:{line_width};opacity:.9}}"
        f".seg-down{{stroke:#f87171;stroke-width:{line_width};opacity:.9}}"
        ".box-up{fill:none;stroke:#22d3ee;stroke-width:2.2}"
        ".box-down{fill:none;stroke:#fbbf24;stroke-width:2.2}"
        ".box-merged{fill:none;stroke:#c084fc;stroke-width:2.9;stroke-dasharray:9 4}"
        ".box-review{fill:rgba(244,114,182,.06);stroke:#f472b6;stroke-width:3.2;stroke-dasharray:11 4}"
        ".center-box{fill:rgba(255,255,255,.05);stroke:#f8fafc;stroke-width:1.5;stroke-dasharray:4 3}"
        ".lbl{fill:#f8fafc;font-size:10px;font-weight:700;paint-order:stroke;stroke:#111827;stroke-width:2}"
        ".center-label{fill:#fdf2f8;font-size:9px;font-weight:700;paint-order:stroke;stroke:#111827;stroke-width:2}"
        ".seg-label{fill:#cbd5e1;font-size:8.5px;font-weight:700;paint-order:stroke;stroke:#020617;stroke-width:2.4}"
        ".title{fill:#f8fafc;font-size:20px;font-weight:700}"
        ".sub{fill:#94a3b8;font-size:12px}"
        "</style></head><body>"
    )
    parts.append(f"<svg viewBox='0 0 {width} {height}' preserveAspectRatio='none'>")

    for idx in range(min_idx, max_idx + 1, 5):
        x = xmap(idx)
        parts.append(f"<line class='grid' x1='{x:.2f}' y1='{pad_t:.2f}' x2='{x:.2f}' y2='{pad_t + draw_h:.2f}'/>")
        if (idx - min_idx) % 10 == 0:
            parts.append(
                f"<text class='axis' x='{x:.2f}' y='{pad_t + draw_h + 15:.2f}' text-anchor='middle'>{idx}</text>"
            )

    for k in range(0, 9):
        y = pad_t + draw_h * k / 8
        price = max_price - (max_price - min_price) * k / 8
        parts.append(f"<line class='grid' x1='{pad_l:.2f}' y1='{y:.2f}' x2='{width - pad_r:.2f}' y2='{y:.2f}'/>")
        parts.append(f"<text class='axis' x='{pad_l - 6:.2f}' y='{y + 3:.2f}' text-anchor='end'>{price:.2f}</text>")

    for seg in segments:
        idx = int(seg["idx"])
        x1, x2 = xmap(idx), xmap(idx + 1)
        y1, y2 = ymap(float(seg["p1"])), ymap(float(seg["p2"]))
        direction = str(seg.get("dir", "")).upper().strip()
        css = "seg-up" if direction == "UP" else "seg-down"
        tip = f"seg{idx} dir={direction} low={seg['low']} high={seg['high']}"
        parts.append(
            f"<line class='{css}' x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}'>"
            f"<title>{escape(tip)}</title></line>"
        )
        if show_seg_labels:
            mx = (x1 + x2) / 2
            my = (y1 + y2) / 2
            dy = -4 if y2 <= y1 else 12
            anchor = "start" if abs(y2 - y1) < 10 else "middle"
            parts.append(
                f"<text class='seg-label' x='{mx:.2f}' y='{my + dy:.2f}' text-anchor='{anchor}'>seg{idx}</text>"
            )

    for group in groups:
        start_seg_idx = int(group["start_seg_idx"])
        end_seg_idx = int(group["end_seg_idx"])
        price_high = float(group["price_high"])
        price_low = float(group["price_low"])
        x1 = xmap(start_seg_idx)
        x2 = xmap(end_seg_idx + 1)
        y1 = ymap(price_high)
        y2 = ymap(price_low)
        rx, ry = min(x1, x2), min(y1, y2)
        rw, rh = abs(x2 - x1), abs(y2 - y1)
        group_label = str(group.get("label", ""))
        review_item = review_by_label.get(group_label)
        is_merged = len(list(group.get("source_labels") or [])) > 1 or len(list(group.get("absorbed_singletons") or [])) > 0
        if review_item is not None:
            css = "box-review"
        elif is_merged:
            css = "box-merged"
        else:
            css = "box-up" if str(group.get("direction")) == "up" else "box-down"
        tip = (
            f"{group_label} dir={group.get('direction')} seg={start_seg_idx}-{end_seg_idx} "
            f"count={group.get('segment_count')} from={group.get('source_labels')} "
            f"absorbed={group.get('absorbed_singletons')}"
        )
        if review_item is not None:
            tip += (
                f" | review_candidate overlap_centers={review_item.get('overlap_center_count')} "
                f"threshold={review_item.get('review_min_segment_count')}"
            )
        parts.append(
            f"<rect class='{css}' x='{rx:.2f}' y='{ry:.2f}' width='{rw:.2f}' height='{rh:.2f}'>"
            f"<title>{escape(tip)}</title></rect>"
        )
        label_y = ry - 4 if ry > pad_t + 14 else ry + 12
        suffix = " [R]" if review_item is not None else ("*" if is_merged else "")
        parts.append(
            f"<text class='lbl' x='{rx + 3:.2f}' y='{label_y:.2f}'>{escape(group_label + suffix)}</text>"
        )
        if review_item is not None:
            centers = list(review_item.get("overlap_centers") or [])
            for pos, center in enumerate(centers, 1):
                cx1 = xmap(int(center["start_seg_idx"]))
                cx2 = xmap(int(center["end_seg_idx"]) + 1)
                cy1 = ymap(float(center["center_high"]))
                cy2 = ymap(float(center["center_low"]))
                crx, cry = min(cx1, cx2), min(cy1, cy2)
                crw, crh = abs(cx2 - cx1), abs(cy2 - cy1)
                ctip = (
                    f"{group_label} center#{pos} seg={center.get('start_seg_idx')}-{center.get('end_seg_idx')} "
                    f"overlap={center.get('center_low')}-{center.get('center_high')} "
                    f"count={center.get('segment_count')}"
                )
                parts.append(
                    f"<rect class='center-box' x='{crx:.2f}' y='{cry:.2f}' width='{crw:.2f}' height='{crh:.2f}'>"
                    f"<title>{escape(ctip)}</title></rect>"
                )
                parts.append(
                    f"<text class='center-label' x='{crx + 3:.2f}' y='{cry + 11:.2f}'>Z{pos}</text>"
                )

    parts.append(f"<text class='title' x='{pad_l:.2f}' y='30'>{escape(title)}</text>")
    parts.append(f"<text class='sub' x='{pad_l:.2f}' y='50'>{escape(subtitle)}</text>")
    parts.append(
        f"<text class='sub' x='{pad_l:.2f}' y='67'>[R] means upgrade-review candidate; Z1/Z2/... marks overlap-price centers inside that group; * means merged/absorbed groups</text>"
    )
    parts.append("</svg></body></html>")
    return "".join(parts)
