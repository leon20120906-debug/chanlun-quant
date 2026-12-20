"""Run the Ver9 Right-Edge 3-Dimension Live BSP Generator on real saved MT5 V70 data.

Outputs:
  - var/live_bsp_mvp/live_bsp_summary.json
  - var/live_bsp_mvp/report.html  (interactive visual report)

Zero modification to production MT5 files or V70 partitioning state.
"""
from __future__ import annotations

import argparse
import html
import json
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "rust_core" / "src", ROOT / "delivery" / "src"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import chan_py
from chan_bsp.live_generator import generate_live_bsp_snapshot
from chan_bsp.live_generator.common import (
    as_float,
    extract_tail_klines_and_macd,
    parse_dt,
)
from mt5_sync_support.native_evidence import select_right_edge_native_source


def _read_tail_klines_fast(path: Path, *, max_bytes: int = 2_400_000, max_bars: int = 12_000) -> list[dict[str, Any]]:
    """Read only the rightmost K-line rows from a large *_combined_klines.json file."""
    size = path.stat().st_size
    if size <= max_bytes:
        payload = json.loads(path.read_text(encoding="utf-8"))
        rows = payload.get("rows") if isinstance(payload, Mapping) else payload
        return list(rows[-max_bars:]) if isinstance(rows, list) else []

    with path.open("rb") as handle:
        handle.seek(size - max_bytes)
        chunk = handle.read().decode("utf-8", errors="ignore")

    # Find the first clean object boundary `},{"close"` or `},{` inside the rows array
    marker = chunk.find("},{")
    if marker < 0:
        payload = json.loads(path.read_text(encoding="utf-8"))
        rows = payload.get("rows") if isinstance(payload, Mapping) else []
        return list(rows[-max_bars:])

    fragment = "[" + chunk[marker + 2 :]
    # Strip trailing `}` of outer object so fragment ends with `]`
    end_bracket = fragment.rfind("]")
    if end_bracket < 0:
        return []
    rows = json.loads(fragment[: end_bracket + 1])
    return list(rows[-max_bars:]) if isinstance(rows, list) else []


def _load_mt5_symbol_bundle(symbol_dir: Path) -> tuple[str, str, dict[str, Any], list[dict[str, Any]]] | None:
    stub = symbol_dir.name
    l0_path = symbol_dir / f"{stub}_L0.json"
    l1_path = symbol_dir / f"{stub}_L1.json"
    l1c_path = symbol_dir / f"{stub}_L1_centers.json"
    l2_path = symbol_dir / f"{stub}_L2.json"
    l2c_path = symbol_dir / f"{stub}_L2_centers.json"
    kl_path = symbol_dir / f"{stub}_combined_klines.json"
    if not (l0_path.is_file() and l1_path.is_file() and l1c_path.is_file() and kl_path.is_file()):
        return None

    l0 = json.loads(l0_path.read_text(encoding="utf-8"))
    l1 = json.loads(l1_path.read_text(encoding="utf-8"))
    l1c = json.loads(l1c_path.read_text(encoding="utf-8"))
    l2 = json.loads(l2_path.read_text(encoding="utf-8")) if l2_path.is_file() else {}
    l2c = json.loads(l2c_path.read_text(encoding="utf-8")) if l2c_path.is_file() else {}
    klines = _read_tail_klines_fast(kl_path)
    if not klines:
        return None

    symbol = str(l1c.get("symbol") or stub.split("_KL_TYPE_")[0])
    base_level = str(l1c.get("base_level") or "1M")

    # Align klines cutoff to the exported L0/L1 snapshot clock so live chart matches V70 snapshot
    latest_l0_t2 = None
    for pool in (l0.get("preview_segments") or [], l0.get("segments") or [], l1.get("preview_segments") or []):
        if pool:
            dt = parse_dt(pool[-1].get("t2"))
            if dt is not None and (latest_l0_t2 is None or dt > latest_l0_t2):
                latest_l0_t2 = dt
    if latest_l0_t2 is not None:
        filtered = [r for r in klines if (parse_dt(r.get("time")) or latest_l0_t2) <= latest_l0_t2]
        if filtered:
            klines = filtered

    bundle = {
        "symbol": symbol,
        "base_level": base_level,
        "levels": {
            "L0": {"segments": l0.get("segments") or [], "preview_segments": l0.get("preview_segments") or []},
            "L1": {"segments": l1.get("segments") or [], "preview_segments": l1.get("preview_segments") or []},
            "L2": {"segments": l2.get("segments") or [], "preview_segments": l2.get("preview_segments") or []},
            "L3": {"segments": [], "preview_segments": []},
        },
        "centers_by_level": {
            "L1": {"centers": l1c.get("centers") or [], "preview_centers": l1c.get("preview_centers") or []},
            "L2": {"centers": l2c.get("centers") or [], "preview_centers": l2c.get("preview_centers") or []},
        },
        "watch_centers_by_level": {
            "L1": {"centers": l1c.get("preview_centers") or []},
            "L2": {"centers": l2c.get("preview_centers") or []},
        },
    }
    return symbol, base_level, bundle, klines


def _extract_rust_right_edge_terminal_source(
    klines: Sequence[Mapping[str, Any]],
    *,
    base_level: str,
    earliest_l1_time: str | None,
    rust_tail_bars: int = 3500,
) -> tuple[dict[str, Any] | None, float]:
    """Run Rust chan_py on the bounded right-edge tail K-lines to obtain strokes & fractals."""
    t0 = time.perf_counter()
    slice_rows = list(klines[-rust_tail_bars:])
    if len(slice_rows) < 30:
        return None, 0.0
    compact_rows = [
        (
            str(r.get("time", "")),
            float(r.get("open", 0.0)),
            float(r.get("high", 0.0)),
            float(r.get("low", 0.0)),
            float(r.get("close", 0.0)),
            float(r.get("volume", 0.0) or 0.0),
        )
        for r in slice_rows
    ]
    freq = str(base_level or "1M").strip().upper().removeprefix("KL_TYPE_K_")
    raw_json = chan_py.run_l0_snapshot_json(json.dumps(compact_rows, separators=(",", ":")), freq, True)
    payload = json.loads(raw_json)
    ts = payload.get("terminal_source")
    if isinstance(ts, Mapping) and ts.get("segments"):
        try:
            ts = select_right_edge_native_source(ts, min_segments=16, earliest_time=earliest_l1_time)
        except ValueError:
            pass
    return (dict(ts) if isinstance(ts, Mapping) else None), round((time.perf_counter() - t0) * 1000.0, 2)


def _build_chart_payload(
    bundle: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]],
    terminal_source: Mapping[str, Any] | None,
    snapshot: Mapping[str, Any],
) -> dict[str, Any]:
    """Pack compact right-edge visualization series for the standalone HTML report."""
    l1 = snapshot["dimension_1_trend_state"]["l1"]
    l0 = snapshot["dimension_1_trend_state"]["l0"]
    primary = snapshot["dimension_2_bsp_expectation"]["primary"]

    recent_l1 = list(l1.get("recent_confirmed_segments") or [])[-6:]
    active_tail = l1.get("active_tail")
    all_l1 = [*recent_l1, *([active_tail] if active_tail else [])]

    earliest_dt = None
    for seg in all_l1:
        dt = parse_dt(seg.get("t1"))
        if dt is not None and (earliest_dt is None or dt < earliest_dt):
            earliest_dt = dt
    ref_center = l1.get("reference_center")
    if ref_center:
        dt = parse_dt(ref_center.get("start_time"))
        if dt is not None and (earliest_dt is None or dt < earliest_dt):
            earliest_dt = dt

    # Keep right-edge klines covering the displayed L1 window (downsample lightly if > 500 bars for crisp SVG)
    vis_klines = [
        r for r in klines
        if earliest_dt is None or (parse_dt(r.get("time")) or earliest_dt) >= earliest_dt
    ]
    if not vis_klines:
        vis_klines = list(klines[-240:])

    _, macd_rows, _ = extract_tail_klines_and_macd(klines, earliest_needed_dt=earliest_dt, warmup_bars=260)
    macd_by_time = {str(m.get("time") or ""): float(m.get("macd") or 0.0) for m in macd_rows}

    step = max(1, len(vis_klines) // 260)
    sampled_bars = []
    for i in range(0, len(vis_klines), step):
        chunk = vis_klines[i : i + step]
        t = str(chunk[-1].get("time") or "")
        sampled_bars.append(
            {
                "t": t,
                "o": float(chunk[0]["open"]),
                "h": max(float(x["high"]) for x in chunk),
                "l": min(float(x["low"]) for x in chunk),
                "c": float(chunk[-1]["close"]),
                "m": round(macd_by_time.get(t, 0.0), 6),
            }
        )

    # Filter L0 segments in window
    raw_l0 = [*(bundle["levels"]["L0"]["segments"][-40:]), *(bundle["levels"]["L0"]["preview_segments"])]
    vis_l0 = [
        {
            "t1": s.get("t1"),
            "t2": s.get("t2"),
            "p1": as_float(s.get("p1")),
            "p2": as_float(s.get("p2")),
            "is_sure": bool(s.get("is_sure", False)),
        }
        for s in raw_l0
        if earliest_dt is None or (parse_dt(s.get("t2")) or earliest_dt) >= earliest_dt
    ]

    vis_strokes = []
    if isinstance(terminal_source, Mapping):
        for st in (terminal_source.get("strokes") or [])[-24:]:
            vis_strokes.append(
                {
                    "t1": st.get("t1"),
                    "t2": st.get("t2"),
                    "p1": as_float(st.get("p1")),
                    "p2": as_float(st.get("p2")),
                    "is_sure": bool(st.get("is_sure", False)),
                }
            )

    vis_centers = []
    for c in [*(l1.get("active_centers") or []), *([ref_center] if ref_center else [])]:
        if not c:
            continue
        key = (c.get("name"), c.get("zd"), c.get("zg"))
        if any((x["name"], x["zd"], x["zg"]) == key for x in vis_centers):
            continue
        vis_centers.append(
            {
                "name": str(c.get("name") or "中枢"),
                "t1": str(c.get("start_time") or ""),
                "t2": str(c.get("end_time") or ""),
                "zd": as_float(c.get("zd")),
                "zg": as_float(c.get("zg")),
                "dd": as_float(c.get("dd")),
                "gg": as_float(c.get("gg")),
                "watch_only": bool(c.get("watch_only")),
                "segment_count": c.get("segment_count"),
            }
        )

    return {
        "bars": sampled_bars,
        "l1": [
            {
                "name": s.get("name", ""),
                "t1": s.get("t1"),
                "t2": s.get("t2"),
                "p1": as_float(s.get("p1")),
                "p2": as_float(s.get("p2")),
                "is_sure": bool(s.get("is_sure", False)),
            }
            for s in all_l1
        ],
        "l0": vis_l0,
        "strokes": vis_strokes,
        "centers": vis_centers,
        "invalidation_price": primary.get("invalidation_price"),
        "invalidation_rule_cn": primary.get("invalidation_rule_cn"),
    }


def _render_html_report(items: Sequence[Mapping[str, Any]], out_path: Path) -> None:
    data_json = json.dumps(items, ensure_ascii=False).replace("</", "<\\/")
    html_text = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Ver9 V70 当下买卖点生成器 · 真实行情三维度验收报告</title>
  <style>
    :root {{
      --bg: #f6f7f9;
      --card: #ffffff;
      --border: #dfe3ea;
      --text: #1c2430;
      --muted: #5a6577;
      --primary: #1d5fd6;
      --ok: #15803d;
      --warn: #b45309;
      --fail: #b91c1c;
      --wait: #64748b;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 18px 22px;
      background: var(--bg);
      color: var(--text);
      font-family: "Times New Roman", "KaiTi", "楷体", "STKaiti", serif;
      font-size: 15px;
      line-height: 1.55;
    }}
    .header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: baseline;
      gap: 12px;
      border-bottom: 2px solid var(--border);
      padding-bottom: 10px;
      margin-bottom: 14px;
    }}
    .header h1 {{ margin: 0; font-size: 22px; }}
    .meta {{ color: var(--muted); font-size: 14px; }}
    .kpi-row {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
      gap: 10px;
      margin-bottom: 14px;
    }}
    .kpi {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 10px 14px;
    }}
    .kpi .k {{ font-size: 13px; color: var(--muted); }}
    .kpi .v {{ font-size: 22px; font-weight: bold; margin-top: 2px; }}
    .layout {{
      display: grid;
      grid-template-columns: 270px 1fr;
      gap: 14px;
      align-items: start;
    }}
    @media (max-width: 960px) {{
      .layout {{ grid-template-columns: 1fr; }}
    }}
    .sidebar {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 8px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }}
    .sym-btn {{
      text-align: left;
      border: 1px solid var(--border);
      background: #fff;
      border-radius: 6px;
      padding: 8px 10px;
      cursor: pointer;
      font-family: inherit;
      font-size: 14px;
    }}
    .sym-btn.active {{
      border-color: var(--primary);
      background: #eff5ff;
    }}
    .sym-top {{ display: flex; justify-content: space-between; align-items: center; font-weight: bold; }}
    .sym-sub {{ font-size: 12px; color: var(--muted); margin-top: 2px; }}
    .pill {{
      display: inline-block;
      padding: 1px 7px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: bold;
    }}
    .st-TRIGGERED {{ background: #dcfce7; color: var(--ok); }}
    .st-DIVERGENCE_WARNING {{ background: #fef3c7; color: var(--warn); }}
    .st-WATCH_ZONE {{ background: #dbeafe; color: var(--primary); }}
    .st-WAIT_STRUCTURE {{ background: #f1f5f9; color: var(--wait); }}
    .st-INVALIDATED {{ background: #fee2e2; color: var(--fail); }}
    .main {{
      display: flex;
      flex-direction: column;
      gap: 12px;
      min-width: 0;
    }}
    .card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px 14px;
    }}
    .card h2 {{
      margin: 0 0 8px 0;
      font-size: 16px;
      border-bottom: 1px solid var(--border);
      padding-bottom: 5px;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }}
    .toggles {{ display: flex; gap: 12px; font-size: 13px; color: var(--muted); font-weight: normal; }}
    .toggles label {{ cursor: pointer; display: inline-flex; align-items: center; gap: 4px; }}
    .dim-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
      gap: 12px;
    }}
    .step-row {{
      display: flex;
      gap: 8px;
      align-items: flex-start;
      padding: 6px 0;
      border-bottom: 1px dashed #eceff4;
    }}
    .step-row:last-child {{ border-bottom: none; }}
    .dot {{
      width: 10px;
      height: 10px;
      border-radius: 50%;
      margin-top: 6px;
      flex-shrink: 0;
    }}
    .dot-PASS {{ background: var(--ok); }}
    .dot-WARN {{ background: var(--warn); }}
    .dot-WAIT {{ background: #94a3b8; }}
    .dot-FAIL {{ background: var(--fail); }}
    .dot-UNAVAILABLE {{ background: #cbd5e1; }}
    .sec-item {{
      border-top: 1px dashed var(--border);
      padding-top: 6px;
      margin-top: 6px;
      font-size: 13px;
      color: var(--muted);
    }}
    svg {{ width: 100%; height: auto; display: block; }}
  </style>
</head>
<body>
  <div class="header">
    <h1>Ver9 V70 当下买卖点生成器 · 真实行情三维度验收报告</h1>
    <div class="meta">主级别：L1 波段 ｜ 口径：有界右端局部回看 + 5 层区间套 ｜ 彻底跳过全历史买卖点扫描</div>
  </div>
  <div id="kpi-row" class="kpi-row"></div>
  <div class="layout">
    <div id="sidebar" class="sidebar"></div>
    <div class="main">
      <div class="card">
        <h2>
          <span id="chart-title">走势结构与区间套实景图</span>
          <span class="toggles">
            <label><input type="checkbox" id="chk-l0" checked /> 显示 L0 次级别</label>
            <label><input type="checkbox" id="chk-stroke" checked /> 显示底层笔</label>
          </span>
        </h2>
        <div id="chart-box"></div>
      </div>
      <div class="dim-grid">
        <div class="card">
          <h2>维度 1｜现在的走势类型</h2>
          <div id="dim1"></div>
        </div>
        <div class="card">
          <h2>维度 2｜现在的买卖点预期</h2>
          <div id="dim2"></div>
        </div>
      </div>
      <div class="card">
        <h2>
          <span>维度 3｜一步步区间套 5 层亮灯进度</span>
          <span id="stage-badge" class="pill"></span>
        </h2>
        <div id="dim3"></div>
      </div>
    </div>
  </div>

  <script>
    const ITEMS = {data_json};
    let activeIdx = 0;

    function fmtNum(v) {{
      if (v === null || v === undefined || Number.isNaN(Number(v))) return "-";
      return Number(v).toLocaleString("en-US", {{ maximumFractionDigits: 5 }});
    }}

    function renderKpis() {{
      const total = ITEMS.length;
      const triggered = ITEMS.filter(x => x.snapshot.dimension_2_bsp_expectation.primary.stage === "TRIGGERED").length;
      const warning = ITEMS.filter(x => x.snapshot.dimension_2_bsp_expectation.primary.stage === "DIVERGENCE_WARNING").length;
      const watch = ITEMS.filter(x => x.snapshot.dimension_2_bsp_expectation.primary.stage === "WATCH_ZONE").length;
      const avgMs = total ? (ITEMS.reduce((a, x) => a + x.snapshot.performance.elapsed_ms, 0) / total).toFixed(1) : "0";
      document.getElementById("kpi-row").innerHTML = `
        <div class="kpi"><div class="k">实跑真实 V70 品种</div><div class="v">${{total}} 个</div></div>
        <div class="kpi"><div class="k">底层精准触发 / 背驰预警</div><div class="v" style="color:var(--ok)">${{triggered}} / ${{warning}}</div></div>
        <div class="kpi"><div class="k">已进入买卖点观察区</div><div class="v" style="color:var(--primary)">${{watch}} 个</div></div>
        <div class="kpi"><div class="k">生成器平均耗时（无历史扫描）</div><div class="v">${{avgMs}} ms</div></div>
      `;
    }}

    function renderSidebar() {{
      const sb = document.getElementById("sidebar");
      sb.innerHTML = ITEMS.map((item, i) => {{
        const p = item.snapshot.dimension_2_bsp_expectation.primary;
        return `
          <button class="sym-btn ${{i === activeIdx ? 'active' : ''}}" data-idx="${{i}}">
            <div class="sym-top">
              <span>${{item.symbol}}</span>
              <span class="pill st-${{p.stage}}">${{p.bsp_type}}</span>
            </div>
            <div class="sym-sub">${{p.stage_cn}} · ${{item.snapshot.performance.elapsed_ms}} ms</div>
          </button>
        `;
      }}).join("");
      sb.querySelectorAll(".sym-btn").forEach(btn => {{
        btn.addEventListener("click", () => {{
          activeIdx = Number(btn.dataset.idx);
          renderAll();
        }});
      }});
    }}

    function parseTs(t) {{
      if (!t) return NaN;
      return Date.parse(String(t).replace(/\\./g, "-").replace(" ", "T"));
    }}

    function renderChart(item) {{
      const ch = item.chart;
      const bars = ch.bars || [];
      if (!bars.length) {{
        document.getElementById("chart-box").innerHTML = "<p>暂无图表 K 线数据</p>";
        return;
      }}
      const W = 900, H = 340, padL = 62, padR = 24, padT = 16, priceH = 225, macdTop = 258, macdH = 60;
      const showL0 = document.getElementById("chk-l0").checked;
      const showStroke = document.getElementById("chk-stroke").checked;

      const times = bars.map(b => parseTs(b.t));
      const xAtTime = (tStr) => {{
        const target = parseTs(tStr);
        if (Number.isNaN(target)) return padL;
        let lo = 0, hi = times.length - 1;
        while (lo < hi) {{
          const mid = (lo + hi) >> 1;
          if (times[mid] < target) lo = mid + 1; else hi = mid;
        }}
        return padL + (lo / Math.max(1, times.length - 1)) * (W - padL - padR);
      }};

      const allPrices = [];
      bars.forEach(b => {{ allPrices.push(b.h, b.l); }});
      (ch.l1 || []).forEach(s => {{ if (s.p1 != null) allPrices.push(s.p1); if (s.p2 != null) allPrices.push(s.p2); }});
      (ch.centers || []).forEach(c => {{ if (c.zd != null) allPrices.push(c.zd); if (c.zg != null) allPrices.push(c.zg); }});
      if (ch.invalidation_price != null) allPrices.push(ch.invalidation_price);
      let pMin = Math.min(...allPrices), pMax = Math.max(...allPrices);
      const span = Math.max(1e-6, pMax - pMin);
      pMin -= span * 0.06; pMax += span * 0.06;
      const yAtP = (p) => padT + ((pMax - p) / (pMax - pMin)) * priceH;

      let svg = `<svg viewBox="0 0 ${{W}} ${{H}}">`;
      // Grid lines
      for (let g = 0; g <= 4; g++) {{
        const pv = pMin + ((pMax - pMin) * g) / 4;
        const y = yAtP(pv);
        svg += `<line x1="${{padL}}" y1="${{y.toFixed(1)}}" x2="${{W - padR}}" y2="${{y.toFixed(1)}}" stroke="#eef1f6" stroke-width="1"/>`;
        svg += `<text x="${{padL - 6}}" y="${{(y + 4).toFixed(1)}}" text-anchor="end" font-size="11" fill="#64748b">${{fmtNum(pv)}}</text>`;
      }}

      // Centers
      (ch.centers || []).forEach(c => {{
        if (c.zd == null || c.zg == null) return;
        const x1 = xAtTime(c.t1), x2 = Math.max(x1 + 14, xAtTime(c.t2));
        const y1 = yAtP(c.zg), y2 = yAtP(c.zd);
        const stroke = c.watch_only ? "#d97706" : "#1d5fd6";
        const dash = c.watch_only ? 'stroke-dasharray="5 3"' : "";
        svg += `<rect x="${{x1.toFixed(1)}}" y="${{y1.toFixed(1)}}" width="${{(x2 - x1).toFixed(1)}}" height="${{Math.max(2, y2 - y1).toFixed(1)}}" fill="${{stroke}}" fill-opacity="0.12" stroke="${{stroke}}" stroke-width="1.3" ${{dash}}/>`;
        svg += `<text x="${{(x1 + 4).toFixed(1)}}" y="${{(y1 - 4).toFixed(1)}}" font-size="12" fill="${{stroke}}">${{c.name}} [${{fmtNum(c.zd)}}, ${{fmtNum(c.zg)}}] (${{c.segment_count || 3}}段)</text>`;
      }});

      // Candlesticks (subtle)
      bars.forEach((b, idx) => {{
        const x = padL + (idx / Math.max(1, bars.length - 1)) * (W - padL - padR);
        const col = b.c >= b.o ? "#cbd5e1" : "#94a3b8";
        svg += `<line x1="${{x.toFixed(1)}}" y1="${{yAtP(b.h).toFixed(1)}}" x2="${{x.toFixed(1)}}" y2="${{yAtP(b.l).toFixed(1)}}" stroke="${{col}}" stroke-width="1"/>`;
      }});

      // Rust Strokes
      if (showStroke) {{
        (ch.strokes || []).forEach(s => {{
          if (s.p1 == null || s.p2 == null) return;
          svg += `<line x1="${{xAtTime(s.t1).toFixed(1)}}" y1="${{yAtP(s.p1).toFixed(1)}}" x2="${{xAtTime(s.t2).toFixed(1)}}" y2="${{yAtP(s.p2).toFixed(1)}}" stroke="#10b981" stroke-width="1.1" stroke-opacity="0.7" ${{s.is_sure ? '' : 'stroke-dasharray="2 2"'}}/>`;
        }});
      }}

      // L0 segments
      if (showL0) {{
        (ch.l0 || []).forEach(s => {{
          if (s.p1 == null || s.p2 == null) return;
          svg += `<line x1="${{xAtTime(s.t1).toFixed(1)}}" y1="${{yAtP(s.p1).toFixed(1)}}" x2="${{xAtTime(s.t2).toFixed(1)}}" y2="${{yAtP(s.p2).toFixed(1)}}" stroke="#f59e0b" stroke-width="1.6" ${{s.is_sure ? '' : 'stroke-dasharray="4 3"'}}/>`;
        }});
      }}

      // L1 segments
      (ch.l1 || []).forEach(s => {{
        if (s.p1 == null || s.p2 == null) return;
        const col = s.is_sure ? "#1d5fd6" : "#b91c1c";
        svg += `<line x1="${{xAtTime(s.t1).toFixed(1)}}" y1="${{yAtP(s.p1).toFixed(1)}}" x2="${{xAtTime(s.t2).toFixed(1)}}" y2="${{yAtP(s.p2).toFixed(1)}}" stroke="${{col}}" stroke-width="2.5" ${{s.is_sure ? '' : 'stroke-dasharray="6 4"'}}/>`;
      }});

      // Hard Invalidation Line
      if (ch.invalidation_price != null) {{
        const yi = yAtP(ch.invalidation_price);
        svg += `<line x1="${{padL}}" y1="${{yi.toFixed(1)}}" x2="${{W - padR}}" y2="${{yi.toFixed(1)}}" stroke="#dc2626" stroke-width="1.5" stroke-dasharray="6 4"/>`;
        svg += `<text x="${{W - padR - 4}}" y="${{(yi - 5).toFixed(1)}}" text-anchor="end" font-size="12" font-weight="bold" fill="#dc2626">硬失效线：${{fmtNum(ch.invalidation_price)}}</text>`;
      }}

      // MACD sub-panel
      const mMax = Math.max(1e-6, ...bars.map(b => Math.abs(b.m)));
      const mMid = macdTop + macdH / 2;
      svg += `<line x1="${{padL}}" y1="${{mMid}}" x2="${{W - padR}}" y2="${{mMid}}" stroke="#cbd5e1" stroke-width="1"/>`;
      svg += `<text x="${{padL - 6}}" y="${{mMid + 4}}" text-anchor="end" font-size="11" fill="#64748b">MACD</text>`;
      bars.forEach((b, idx) => {{
        const x = padL + (idx / Math.max(1, bars.length - 1)) * (W - padL - padR);
        const h = (Math.abs(b.m) / mMax) * (macdH / 2 - 2);
        const y = b.m >= 0 ? mMid - h : mMid;
        svg += `<line x1="${{x.toFixed(1)}}" y1="${{y.toFixed(1)}}" x2="${{x.toFixed(1)}}" y2="${{(y + h).toFixed(1)}}" stroke="${{b.m >= 0 ? '#dc2626' : '#16a34a'}}" stroke-width="2"/>`;
      }});

      svg += `</svg>`;
      document.getElementById("chart-box").innerHTML = svg;
    }}

    function renderDetails(item) {{
      const s = item.snapshot;
      const d1 = s.dimension_1_trend_state;
      const d2 = s.dimension_2_bsp_expectation;
      const d3 = s.dimension_3_interval_nesting;
      const p = d2.primary;

      document.getElementById("chart-title").textContent = `${{item.symbol}}（${{s.base_level}}）· 截至 ${{s.as_of_time}} · 现价 ${{fmtNum(s.as_of_price)}}`;
      document.getElementById("dim1").innerHTML = `
        <p style="margin:0 0 8px 0;"><b>一句话坐标：</b>${{d1.summary_cn}}</p>
        <div><b>大级别 L2：</b>${{d1.l2.regime_cn}} / ${{d1.l2.phase_cn}}</div>
        <div><b>主级别 L1：</b>${{d1.l1.regime_cn}}（${{d1.l1.price_position_cn}}）</div>
        <div><b>9段升级距离：</b>${{d1.l1.remaining_segments_to_nine_upgrade != null ? '当前 ' + d1.l1.reference_center_member_count + ' 段，还差 ' + d1.l1.remaining_segments_to_nine_upgrade + ' 段' : '暂无参考中枢'}}</div>
        <div><b>次级别 L0：</b>当前 L1 内部共 ${{d1.l0.l0_count_inside_current_l1}} 根 L0（${{d1.l0.has_internal_l0_center ? '已成次级中枢' : '暂未成次级中枢'}}）</div>
      `;

      const secHtml = (d2.secondary || []).map(sec => `
        <div class="sec-item">
          <b>备选【${{sec.bsp_type}} · ${{sec.stage_cn}}】</b>：${{sec.headline_cn}}
        </div>
      `).join("");

      document.getElementById("dim2").innerHTML = `
        <div style="margin-bottom:6px;">
          <span class="pill st-${{p.stage}}">${{p.bsp_type}} · ${{p.stage_cn}}</span>
          <span style="margin-left:6px;font-size:13px;color:var(--muted);">${{p.formal_trend_bsp ? '正式买卖点体系' : '盘整背驰 / 观望提示'}}</span>
        </div>
        <div style="font-weight:bold;margin-bottom:4px;">${{p.headline_cn}}</div>
        <div style="margin-bottom:4px;"><b>观察条件：</b>${{p.watch_condition_cn}}</div>
        <div style="color:var(--fail);"><b>硬失效线：</b>${{p.invalidation_price != null ? fmtNum(p.invalidation_price) + ' — ' : ''}}${{p.invalidation_rule_cn}}</div>
        ${{secHtml}}
      `;

      const badge = document.getElementById("stage-badge");
      badge.className = `pill st-${{d3.final_stage}}`;
      badge.textContent = `${{d3.final_stage_cn}}（${{d3.passed_steps}}/${{d3.total_steps}} 层绿灯）`;

      document.getElementById("dim3").innerHTML = (d3.steps || []).map(st => `
        <div class="step-row">
          <div class="dot dot-${{st.status}}"></div>
          <div>
            <div><b>第 ${{st.step}} 层｜${{st.level}}：${{st.title_cn}}</b></div>
            <div style="font-size:13px;color:var(--muted);">${{st.detail_cn}}</div>
          </div>
        </div>
      `).join("");
    }}

    function renderAll() {{
      renderSidebar();
      const item = ITEMS[activeIdx];
      if (!item) return;
      renderChart(item);
      renderDetails(item);
    }}

    document.getElementById("chk-l0").addEventListener("change", () => renderChart(ITEMS[activeIdx]));
    document.getElementById("chk-stroke").addEventListener("change", () => renderChart(ITEMS[activeIdx]));
    renderKpis();
    renderAll();
  </script>
</body>
</html>
"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_text, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Ver9 Live BSP Generator on real saved MT5 V70 symbols.")
    parser.add_argument(
        "--mt5-root",
        default=str(ROOT / "artifacts" / "mt5_sync_v24"),
        help="Path to MT5 V70 artifact root directory.",
    )
    parser.add_argument(
        "--out-dir",
        default=str(ROOT / "var" / "live_bsp_mvp"),
        help="Output directory on D drive for JSON summary and HTML report.",
    )
    parser.add_argument(
        "--symbols",
        nargs="*",
        default=None,
        help="Optional filter of symbol folder prefixes (e.g. XAUUSD EURUSD).",
    )
    args = parser.parse_args()

    mt5_root = Path(args.mt5_root)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    candidate_dirs = sorted(
        p for p in mt5_root.iterdir()
        if p.is_dir() and not p.name.startswith("_") and p.name != "logs"
    )
    if args.symbols:
        wanted = {s.lower() for s in args.symbols}
        candidate_dirs = [p for p in candidate_dirs if any(p.name.lower().startswith(w) for w in wanted)]

    # Put XAUUSD first for immediate review
    candidate_dirs.sort(key=lambda p: (0 if p.name.startswith("XAUUSD") else 1, p.name))

    report_items: list[dict[str, Any]] = []
    for sym_dir in candidate_dirs:
        loaded = _load_mt5_symbol_bundle(sym_dir)
        if loaded is None:
            continue
        symbol, base_level, bundle, klines = loaded
        # Determine earliest time of active L1 tail so Rust stroke window never truncates it
        l1_previews = bundle["levels"]["L1"]["preview_segments"]
        earliest_l1_time = str(l1_previews[0].get("t1") or "") if l1_previews else None
        terminal_source, rust_ms = _extract_rust_right_edge_terminal_source(
            klines,
            base_level=base_level,
            earliest_l1_time=earliest_l1_time,
        )
        snapshot = generate_live_bsp_snapshot(
            bundle=bundle,
            klines=klines,
            terminal_source=terminal_source,
            symbol=symbol,
            base_level=base_level,
        )
        chart = _build_chart_payload(bundle, klines, terminal_source, snapshot)
        report_items.append(
            {
                "symbol": symbol,
                "folder": sym_dir.name,
                "rust_tail_ms": rust_ms,
                "snapshot": snapshot,
                "chart": chart,
            }
        )
        p = snapshot["dimension_2_bsp_expectation"]["primary"]
        d3 = snapshot["dimension_3_interval_nesting"]
        print(
            f"[{symbol}] {p['bsp_type']:6s} | {p['stage']:18s} | "
            f"nesting={d3['passed_steps']}/{d3['total_steps']} | "
            f"gen={snapshot['performance']['elapsed_ms']:.1f}ms (rust_tail={rust_ms:.1f}ms) | "
            f"{p['headline_cn']}"
        )

    summary_path = out_dir / "live_bsp_summary.json"
    summary_payload = [
        {"symbol": item["symbol"], "rust_tail_ms": item["rust_tail_ms"], "snapshot": item["snapshot"]}
        for item in report_items
    ]
    summary_path.write_text(json.dumps(summary_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    html_path = out_dir / "report.html"
    _render_html_report(report_items, html_path)
    print(f"\nSaved {len(report_items)} real symbols -> {summary_path}")
    print(f"Interactive HTML report -> {html_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
