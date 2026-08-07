from __future__ import annotations

import argparse
import html
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from .batch_runner import build_layers_from_klines
from .kline_cache import load_cached_klines


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_dt(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    digits = "".join(ch for ch in text if ch.isdigit())
    for length, fmt in ((14, "%Y%m%d%H%M%S"), (12, "%Y%m%d%H%M"), (8, "%Y%m%d")):
        if len(digits) >= length:
            try:
                return datetime.strptime(digits[:length], fmt)
            except ValueError:
                continue
    return None


def _safe_file_token(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff_.-]+", "_", text)
    return text.replace(".", "_") or "unknown"


def _segment_idx(segment: Mapping[str, Any], fallback: int = 0) -> int:
    idx = _as_int(segment.get("idx"), 0)
    if idx:
        return idx
    match = re.search(r"(\d+)$", str(segment.get("name") or ""))
    if match:
        return int(match.group(1))
    return int(fallback)


def _segment_direction(segment: Mapping[str, Any]) -> str:
    p1 = _as_float(segment.get("p1"))
    p2 = _as_float(segment.get("p2"))
    if p2 > p1:
        return "up"
    if p2 < p1:
        return "down"
    return "flat"


@dataclass
class _PanelMetrics:
    min_dt: datetime
    max_dt: datetime
    min_price: float
    max_price: float
    width: float
    height: float
    pad_left: float
    pad_right: float
    pad_top: float
    pad_bottom: float

    def x(self, dt: datetime) -> float:
        total = max(1.0, (self.max_dt - self.min_dt).total_seconds())
        draw_w = self.width - self.pad_left - self.pad_right
        return self.pad_left + ((dt - self.min_dt).total_seconds() / total) * draw_w

    def y(self, price: float) -> float:
        span = max(1e-9, self.max_price - self.min_price)
        draw_h = self.height - self.pad_top - self.pad_bottom
        return self.pad_top + (self.max_price - float(price)) / span * draw_h


def _collect_time_bounds(level_segments: Sequence[Mapping[str, Any]]) -> tuple[datetime, datetime] | None:
    dts: list[datetime] = []
    for raw in level_segments:
        segment = dict(raw)
        for key in ("t1", "t2"):
            dt = _parse_dt(segment.get(key))
            if dt is not None:
                dts.append(dt)
    if not dts:
        return None
    return min(dts), max(dts)


def _make_panel_metrics(
    *,
    segments: Sequence[Mapping[str, Any]],
    width: float,
    height: float,
    global_time_bounds: tuple[datetime, datetime] | None,
) -> _PanelMetrics | None:
    time_bounds = global_time_bounds or _collect_time_bounds(segments)
    if time_bounds is None:
        return None
    prices: list[float] = []
    for raw in segments:
        segment = dict(raw)
        prices.extend([_as_float(segment.get("p1")), _as_float(segment.get("p2"))])
        if segment.get("high") is not None:
            prices.append(_as_float(segment.get("high")))
        if segment.get("low") is not None:
            prices.append(_as_float(segment.get("low")))
    if not prices:
        return None
    min_price = min(prices)
    max_price = max(prices)
    if max_price <= min_price:
        max_price = min_price + 1.0
    margin = (max_price - min_price) * 0.08
    return _PanelMetrics(
        min_dt=time_bounds[0],
        max_dt=time_bounds[1],
        min_price=min_price - margin,
        max_price=max_price + margin,
        width=width,
        height=height,
        pad_left=86.0,
        pad_right=38.0,
        pad_top=34.0,
        pad_bottom=46.0,
    )


def _draw_grid(metrics: _PanelMetrics, *, title: str) -> list[str]:
    parts: list[str] = []
    left = metrics.pad_left
    right = metrics.width - metrics.pad_right
    top = metrics.pad_top
    bottom = metrics.height - metrics.pad_bottom
    parts.append(f"<rect x='0' y='0' width='{metrics.width}' height='{metrics.height}' rx='14' fill='#0f172a'/>")
    parts.append(f"<text x='{left}' y='22' fill='#e2e8f0' font-size='15' font-weight='700'>{html.escape(title)}</text>")
    for i in range(5):
        y = top + (bottom - top) * i / 4
        price = metrics.max_price - (metrics.max_price - metrics.min_price) * i / 4
        parts.append(f"<line x1='{left}' y1='{y:.2f}' x2='{right}' y2='{y:.2f}' stroke='#1e293b' stroke-width='1'/>")
        parts.append(f"<text x='12' y='{y + 4:.2f}' fill='#94a3b8' font-size='11'>{price:.2f}</text>")
    parts.append(f"<line x1='{left}' y1='{top}' x2='{left}' y2='{bottom}' stroke='#334155'/>")
    parts.append(f"<line x1='{left}' y1='{bottom}' x2='{right}' y2='{bottom}' stroke='#334155'/>")
    return parts


def _draw_price_line(parts: list[str], *, metrics: _PanelMetrics, price: float, label: str, color: str) -> None:
    if price <= 0:
        return
    y = metrics.y(price)
    left = metrics.pad_left
    right = metrics.width - metrics.pad_right
    parts.append(f"<line x1='{left}' y1='{y:.2f}' x2='{right}' y2='{y:.2f}' stroke='{color}' stroke-dasharray='6 6'/>")
    parts.append(f"<text x='{right - 120:.2f}' y='{y - 5:.2f}' fill='{color}' font-size='12'>{html.escape(label)} {price:.2f}</text>")


def _draw_anchor(parts: list[str], *, metrics: _PanelMetrics, candidate: Mapping[str, Any]) -> None:
    dt = _parse_dt(candidate.get("anchor_time"))
    price = _as_float(candidate.get("anchor_price"))
    if dt is None:
        return
    x = metrics.x(dt)
    top = metrics.pad_top
    bottom = metrics.height - metrics.pad_bottom
    parts.append(f"<line x1='{x:.2f}' y1='{top}' x2='{x:.2f}' y2='{bottom}' stroke='#f59e0b' stroke-width='1.5' stroke-dasharray='5 5'/>")
    if price > 0:
        y = metrics.y(price)
        parts.append(f"<circle cx='{x:.2f}' cy='{y:.2f}' r='5' fill='#f59e0b'/>")
        parts.append(f"<text x='{x + 8:.2f}' y='{y - 8:.2f}' fill='#fbbf24' font-size='12'>anchor</text>")


def _draw_l1_centers(parts: list[str], *, metrics: _PanelMetrics, l1_segments: Sequence[Mapping[str, Any]], centers: Sequence[Mapping[str, Any]]) -> None:
    by_idx = {_segment_idx(segment, pos): dict(segment) for pos, segment in enumerate(l1_segments)}
    for center in centers:
        start_seg = by_idx.get(_as_int(center.get("start_segment_idx")))
        end_seg = by_idx.get(_as_int(center.get("end_segment_idx")))
        core = dict(center.get("core_range") or {})
        zd = _as_float(core.get("zd"))
        zg = _as_float(core.get("zg"))
        if start_seg is None or end_seg is None or zd <= 0 or zg <= 0:
            continue
        t1 = _parse_dt(start_seg.get("t1"))
        t2 = _parse_dt(end_seg.get("t2"))
        if t1 is None or t2 is None:
            continue
        x1 = metrics.x(t1)
        x2 = metrics.x(t2)
        y1 = metrics.y(zg)
        y2 = metrics.y(zd)
        parts.append(f"<rect x='{x1:.2f}' y='{y1:.2f}' width='{max(2.0, x2 - x1):.2f}' height='{max(2.0, y2 - y1):.2f}' fill='#2563eb' opacity='.16' stroke='#60a5fa'/>")
        parts.append(f"<text x='{x1 + 6:.2f}' y='{y1 + 15:.2f}' fill='#bfdbfe' font-size='12'>ZS{_as_int(center.get('center_idx'))}</text>")


def _draw_segments(
    *,
    segments: Sequence[Mapping[str, Any]],
    metrics: _PanelMetrics,
    title: str,
    candidate: Mapping[str, Any],
    centers: Sequence[Mapping[str, Any]] | None = None,
    level: str = "",
) -> str:
    parts = [f"<svg viewBox='0 0 {metrics.width} {metrics.height}' width='100%' height='{metrics.height:.0f}'>"]
    parts.extend(_draw_grid(metrics, title=title))
    if centers and level.upper() == "L1":
        _draw_l1_centers(parts, metrics=metrics, l1_segments=segments, centers=centers)
    for pos, raw in enumerate(segments):
        segment = dict(raw)
        t1 = _parse_dt(segment.get("t1"))
        t2 = _parse_dt(segment.get("t2"))
        if t1 is None or t2 is None:
            continue
        p1 = _as_float(segment.get("p1"))
        p2 = _as_float(segment.get("p2"))
        x1 = metrics.x(t1)
        x2 = metrics.x(t2)
        y1 = metrics.y(p1)
        y2 = metrics.y(p2)
        direction = _segment_direction(segment)
        color = "#ef4444" if direction == "up" else "#22c55e" if direction == "down" else "#94a3b8"
        width = "2.4" if level.upper() == "L1" else "1.7"
        parts.append(f"<line x1='{x1:.2f}' y1='{y1:.2f}' x2='{x2:.2f}' y2='{y2:.2f}' stroke='{color}' stroke-width='{width}'/>")
        parts.append(f"<circle cx='{x2:.2f}' cy='{y2:.2f}' r='2.8' fill='{color}'/>")
        if level.upper() == "L1" or pos % 3 == 0:
            parts.append(f"<text x='{x2 + 4:.2f}' y='{y2 - 4:.2f}' fill='#cbd5e1' font-size='10'>{_segment_idx(segment, pos)}</text>")
    _draw_price_line(parts, metrics=metrics, price=_as_float(candidate.get("latest_price")), label="latest", color="#38bdf8")
    _draw_price_line(parts, metrics=metrics, price=_as_float(candidate.get("invalid_price")), label="invalid", color="#f87171")
    _draw_anchor(parts, metrics=metrics, candidate=candidate)
    parts.append("</svg>")
    return "".join(parts)


def render_candidate_l1_l0_html(*, candidate: Mapping[str, Any], layers: Mapping[str, Sequence[Mapping[str, Any]]], title: str = "") -> str:
    l1_segments = [dict(item) for item in layers.get("L1", [])]
    l0_segments = [dict(item) for item in layers.get("L0", [])]
    bounds = _collect_time_bounds([*l1_segments, *l0_segments])
    width = 1500.0
    l1_metrics = _make_panel_metrics(segments=l1_segments, width=width, height=360.0, global_time_bounds=bounds)
    l0_metrics = _make_panel_metrics(segments=l0_segments, width=width, height=430.0, global_time_bounds=bounds)
    evidence = dict(candidate.get("evidence") or {})
    profile = dict(evidence.get("profile") or {})
    centers = list(profile.get("centers") or [])
    heading = title or f"{candidate.get('rank', '')}. {candidate.get('symbol', '')} {candidate.get('name', '')}"
    parts: list[str] = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        f"<title>{html.escape(str(heading))}</title>",
        "<style>",
        "body{margin:0;background:#020617;color:#e2e8f0;font-family:Arial,'Microsoft YaHei',sans-serif;}",
        ".wrap{padding:22px 26px 40px}.card{background:#0b1120;border:1px solid #1e293b;border-radius:16px;padding:16px;margin:14px 0;}",
        ".meta{display:grid;grid-template-columns:repeat(6,minmax(120px,1fr));gap:10px;margin-top:12px}.kv{background:#111827;border:1px solid #243244;border-radius:10px;padding:8px 10px;}",
        ".k{color:#94a3b8;font-size:12px}.v{font-weight:700;margin-top:3px;}a{color:#93c5fd}",
        "</style></head><body><div class='wrap'>",
        f"<h1>{html.escape(str(heading))}</h1>",
        "<div class='card'><div class='meta'>",
    ]
    meta_items = [
        ("score", candidate.get("score")),
        ("buy_type", candidate.get("buy_type")),
        ("status", candidate.get("status")),
        ("l1_structure", candidate.get("l1_structure")),
        ("l0", candidate.get("l0_confirmation")),
        ("reason", candidate.get("reason")),
        ("latest", candidate.get("latest_price")),
        ("entry_low", candidate.get("entry_zone_low")),
        ("entry_high", candidate.get("entry_zone_high")),
        ("invalid", candidate.get("invalid_price")),
        ("anchor_time", candidate.get("anchor_time")),
        ("anchor_price", candidate.get("anchor_price")),
    ]
    for key, value in meta_items:
        parts.append(f"<div class='kv'><div class='k'>{html.escape(str(key))}</div><div class='v'>{html.escape(str(value))}</div></div>")
    parts.append("</div></div>")
    if l1_metrics is not None:
        parts.append("<div class='card'>")
        parts.append(_draw_segments(segments=l1_segments, metrics=l1_metrics, title="L1 线段结构（含中枢与候选锚点）", candidate=candidate, centers=centers, level="L1"))
        parts.append("</div>")
    if l0_metrics is not None:
        parts.append("<div class='card'>")
        parts.append(_draw_segments(segments=l0_segments, metrics=l0_metrics, title="L0 线段结构（买点时机酝酿）", candidate=candidate, level="L0"))
        parts.append("</div>")
    parts.append("</div></body></html>")
    return "".join(parts)


def _render_index(files: Sequence[Mapping[str, Any]]) -> str:
    rows: list[str] = []
    for item in files:
        if item.get("ok"):
            path = Path(str(item.get("path") or ""))
            rows.append(
                "<tr>"
                f"<td>{_as_int(item.get('rank'))}</td>"
                f"<td>{html.escape(str(item.get('symbol') or ''))}</td>"
                f"<td>{html.escape(str(item.get('name') or ''))}</td>"
                f"<td>{_as_float(item.get('score')):.2f}</td>"
                f"<td><a href='{html.escape(path.name)}'>打开L1/L0图</a></td>"
                "</tr>"
            )
        else:
            rows.append(f"<tr><td></td><td>{html.escape(str(item.get('symbol') or ''))}</td><td colspan='3'>{html.escape(str(item.get('reason') or ''))}</td></tr>")
    return (
        "<!doctype html><html><head><meta charset='utf-8'><title>A股候选线段图</title>"
        "<style>body{font-family:Arial,'Microsoft YaHei',sans-serif;background:#f8fafc;color:#0f172a;margin:24px}"
        "table{border-collapse:collapse;background:white;width:100%;box-shadow:0 2px 12px #dbe3ef}"
        "th,td{border-bottom:1px solid #e2e8f0;padding:9px 12px;text-align:left}th{background:#0f172a;color:white}</style>"
        "</head><body><h1>A股候选 Top L1/L0 线段图</h1><table><thead>"
        "<tr><th>rank</th><th>symbol</th><th>name</th><th>score</th><th>chart</th></tr>"
        "</thead><tbody>"
        + "".join(rows)
        + "</tbody></table></body></html>"
    )


def generate_top_candidate_charts(
    *,
    candidates_json: str | Path,
    output_dir: str | Path,
    cache_root: str | Path = "data/a_share/kline_cache",
    base_level: str = "5M",
    top_n: int = 10,
) -> dict[str, Any]:
    candidates_path = Path(candidates_json)
    payload = json.loads(candidates_path.read_text(encoding="utf-8"))
    candidates = [dict(item) for item in list(payload.get("candidates") or [])[: max(0, int(top_n))]]
    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    files: list[dict[str, Any]] = []
    for candidate in candidates:
        symbol = str(candidate.get("symbol") or "")
        rows = load_cached_klines(cache_root, symbol, base_level)
        if not rows:
            files.append({"symbol": symbol, "ok": False, "reason": "missing_cached_klines"})
            continue
        layers = build_layers_from_klines(symbol=symbol, base_level=base_level, klines=rows, max_depth=2, recursive_refinement_enabled=True)
        rank = _as_int(candidate.get("rank"))
        file_name = f"rank_{rank:03d}_{_safe_file_token(symbol)}_L1_L0.html"
        title = f"Rank {rank} {symbol} {candidate.get('name', '')} L1/L0"
        html_text = render_candidate_l1_l0_html(candidate=candidate, layers=layers, title=title)
        out_path = out_root / file_name
        out_path.write_text(html_text, encoding="utf-8")
        files.append({"symbol": symbol, "name": str(candidate.get("name") or ""), "rank": rank, "score": _as_float(candidate.get("score")), "ok": True, "path": str(out_path)})
    index_path = out_root / "index.html"
    index_path.write_text(_render_index(files), encoding="utf-8")
    manifest = {
        "kind": "a_share_candidate_l1_l0_charts",
        "candidates_json": str(candidates_path),
        "output_dir": str(out_root),
        "top_n": int(top_n),
        "file_count": int(sum(1 for item in files if item.get("ok"))),
        "files": files,
        "index": str(index_path),
    }
    manifest_path = out_root / "chart_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="render-a-share-candidate-charts")
    parser.add_argument("--candidates-json", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--cache-root", default=Path("data/a_share/kline_cache"), type=Path)
    parser.add_argument("--base-level", default="5M")
    parser.add_argument("--top-n", type=int, default=10)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    manifest = generate_top_candidate_charts(
        candidates_json=args.candidates_json,
        output_dir=args.output_dir,
        cache_root=args.cache_root,
        base_level=args.base_level,
        top_n=int(args.top_n),
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
