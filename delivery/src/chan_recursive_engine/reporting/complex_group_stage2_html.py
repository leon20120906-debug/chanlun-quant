from __future__ import annotations

from html import escape
from typing import Any, Mapping


def render_complex_group_stage2_html(
    *,
    payload: Mapping[str, Any],
    segments_by_group: Mapping[str, list[Mapping[str, Any]]],
    title: str,
) -> str:
    groups = list(payload.get("groups") or [])
    cards: list[str] = []

    for group in groups:
        label = str(group.get("group_label") or "")
        segments = list(segments_by_group.get(label) or [])
        if not segments:
            continue
        tags = list((group.get("stage2_flags") or {}).get("tags") or [])
        tag_text = " ".join(f"[{item}]" for item in tags) if tags else "[--]"

        width = min(max(860, 90 * len(segments)), 1600)
        height = 560
        pad_l, pad_r, pad_t, pad_b = 60.0, 30.0, 70.0, 55.0
        draw_w = width - pad_l - pad_r
        draw_h = height - pad_t - pad_b

        min_idx = min(int(item["idx"]) for item in segments)
        max_idx = max(int(item["idx"]) for item in segments) + 1
        min_price = min(float(item["low"]) for item in segments)
        max_price = max(float(item["high"]) for item in segments)
        margin = max((max_price - min_price) * 0.08, 1e-6)
        min_price -= margin
        max_price += margin

        def xmap(idx: int | float) -> float:
            return pad_l + (float(idx) - min_idx) / max(max_idx - min_idx, 1e-9) * draw_w

        def ymap(price: int | float) -> float:
            return pad_t + (max_price - float(price)) / max(max_price - min_price, 1e-9) * draw_h

        parts: list[str] = []
        parts.append(f"<div class='card' style='max-width:{width}px'>")
        parts.append(
            f"<svg viewBox='0 0 {width} {height}' preserveAspectRatio='xMidYMid meet'>"
        )
        for idx in range(min_idx, max_idx + 1):
            x = xmap(idx)
            css = "grid grid-major" if (idx - min_idx) % 5 == 0 else "grid"
            parts.append(f"<line class='{css}' x1='{x:.2f}' y1='{pad_t:.2f}' x2='{x:.2f}' y2='{pad_t + draw_h:.2f}'/>")
            parts.append(
                f"<text class='axis' x='{x:.2f}' y='{pad_t + draw_h + 15:.2f}' text-anchor='middle'>{idx}</text>"
            )
        for step in range(0, 9):
            y = pad_t + draw_h * step / 8
            price = max_price - (max_price - min_price) * step / 8
            parts.append(f"<line class='grid' x1='{pad_l:.2f}' y1='{y:.2f}' x2='{width - pad_r:.2f}' y2='{y:.2f}'/>")
            parts.append(f"<text class='axis' x='{pad_l - 8:.2f}' y='{y + 4:.2f}' text-anchor='end'>{price:.2f}</text>")

        for seg in segments:
            idx = int(seg["idx"])
            x1 = xmap(idx)
            x2 = xmap(idx + 1)
            y1 = ymap(float(seg["p1"]))
            y2 = ymap(float(seg["p2"]))
            css = "seg-up" if str(seg.get("dir", "")).upper() == "UP" else "seg-down"
            parts.append(
                f"<line class='{css}' x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}'/>"
            )
            mx = (x1 + x2) / 2
            my = (y1 + y2) / 2
            parts.append(f"<text class='seg-label' x='{mx:.2f}' y='{my - 6:.2f}' text-anchor='middle'>seg{idx}</text>")

        for pos, center in enumerate(list(group.get("centers") or []), 1):
            x1 = xmap(int(center["start_seg_idx"]))
            x2 = xmap(int(center["end_seg_idx"]) + 1)
            y1 = ymap(float(center["center_high"]))
            y2 = ymap(float(center["center_low"]))
            parts.append(
                f"<rect class='center-box' x='{min(x1, x2):.2f}' y='{min(y1, y2):.2f}' width='{abs(x2-x1):.2f}' height='{abs(y2-y1):.2f}'/>"
            )
            parts.append(
                f"<text class='center-label' x='{min(x1, x2) + 3:.2f}' y='{min(y1, y2) + 12:.2f}'>Z{pos}</text>"
            )

        for block in list(group.get("blocks") or []):
            x1 = xmap(int(block["start_seg_idx"]))
            x2 = xmap(int(block["end_seg_idx"]) + 1)
            seg_window = [
                item
                for item in segments
                if int(block["start_seg_idx"]) <= int(item["idx"]) <= int(block["end_seg_idx"])
            ]
            if not seg_window:
                continue
            y1 = ymap(max(float(item["high"]) for item in seg_window))
            y2 = ymap(min(float(item["low"]) for item in seg_window))
            cls = "block-open" if block["completion_reason"] == "open_end" else "block-closed"
            parts.append(
                f"<rect class='{cls}' x='{min(x1, x2):.2f}' y='{min(y1, y2):.2f}' width='{abs(x2-x1):.2f}' height='{abs(y2-y1):.2f}'/>"
            )
            parts.append(
                f"<text class='block-label' x='{min(x1, x2)+4:.2f}' y='{min(y1, y2)-4:.2f}'>{escape(block['completion_reason'])}</text>"
            )

        for signal in list(group.get("completion_signals") or []):
            x = xmap(int(signal["boundary_seg_idx"]) + 1)
            parts.append(
                f"<line class='boundary-line' x1='{x:.2f}' y1='{pad_t:.2f}' x2='{x:.2f}' y2='{pad_t + draw_h:.2f}'/>"
            )
            parts.append(
                f"<text class='boundary-label' x='{x + 3:.2f}' y='{pad_t + 14:.2f}'>{escape(signal['reason'])}@{signal['boundary_seg_idx']}</text>"
            )

        parts.append(
            f"<text class='title' x='{pad_l:.2f}' y='26'>{escape(label)} [{escape(str(group.get('stage1_decision') or '').upper())}] {escape(tag_text)}</text>"
        )
        parts.append(
            f"<text class='subtitle' x='{pad_l:.2f}' y='45'>stage2_case={escape(str(group.get('stage2_case') or ''))} blocks={len(list(group.get('blocks') or []))} centers={int(group.get('overlap_center_count') or 0)} remaining_open={str(bool(group.get('remaining_open_block'))).lower()}</text>"
        )
        parts.append("</svg></div>")
        cards.append("".join(parts))

    metrics = dict(payload.get("metrics") or {})
    html = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        f"<title>{escape(title)}</title>",
        "<style>",
        "body{margin:0;background:#0b1020;color:#e2e8f0;font-family:Segoe UI,Arial,sans-serif;}",
        ".page{padding:18px 20px 28px;}",
        "h1{margin:0 0 8px;font-size:22px;color:#f8fafc;}",
        ".meta{margin:0 0 18px;color:#94a3b8;font-size:13px;}",
        ".card{margin:0 auto 18px;padding:10px;background:#111827;border:1px solid #243047;border-radius:14px;box-shadow:0 10px 24px rgba(0,0,0,.24);}",
        "svg{display:block;width:100%;height:auto;background:#0b1020;border-radius:10px;}",
        ".grid{stroke:#1f2a44;stroke-width:1;opacity:.35}.grid-major{opacity:.55}",
        ".axis{fill:#64748b;font-size:10px}",
        ".seg-up{stroke:#34d399;stroke-width:2.2;opacity:.92}.seg-down{stroke:#f87171;stroke-width:2.2;opacity:.92}",
        ".seg-label{fill:#cbd5e1;font-size:9px;font-weight:700;paint-order:stroke;stroke:#020617;stroke-width:2.3}",
        ".center-box{fill:rgba(248,250,252,.05);stroke:#f8fafc;stroke-width:1.6;stroke-dasharray:5 4}",
        ".center-label{fill:#fde68a;font-size:9px;font-weight:700;paint-order:stroke;stroke:#111827;stroke-width:2}",
        ".block-closed{fill:rgba(56,189,248,.08);stroke:#38bdf8;stroke-width:2.4}",
        ".block-open{fill:rgba(163,230,53,.06);stroke:#a3e635;stroke-width:2.2;stroke-dasharray:8 4}",
        ".block-label{fill:#f8fafc;font-size:10px;font-weight:700;paint-order:stroke;stroke:#111827;stroke-width:2}",
        ".boundary-line{stroke:#c084fc;stroke-width:2.4;stroke-dasharray:9 4}",
        ".boundary-label{fill:#f5d0fe;font-size:9px;font-weight:700;paint-order:stroke;stroke:#111827;stroke-width:2}",
        ".title{fill:#f8fafc;font-size:18px;font-weight:700}",
        ".subtitle{fill:#94a3b8;font-size:12px}",
        "</style></head><body><div class='page'>",
        f"<h1>{escape(title)}</h1>",
        f"<div class='meta'>review={metrics.get('review_group_count', 0)} / split={metrics.get('split_group_count', 0)} / no_split={metrics.get('no_split_group_count', 0)} / signals={metrics.get('completion_signal_count', 0)} / tags: [NC]=没中枢 [C9+]=有9+seg中枢 [OV]=有中枢full-range重叠</div>",
        *cards,
        "</div></body></html>",
    ]
    return "".join(html)
