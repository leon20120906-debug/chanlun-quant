from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""Generate the historical L2 detector demonstration.

The market series is deliberately constructed, but every BSP state transition
is produced by the production detector, interval-nesting promoter and trigger.
It bypasses the L1-only production bundle and therefore is retained only for
detector regression/audit; it is not the current production trading model.
"""

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence


REPO_ROOT = Path(__file__).resolve().parents[1]
from _paths import RUST_CORE_ROOT as CORE_ROOT, REPO_ROOT, add_project_paths  # noqa: E402
add_project_paths()
CORE_SRC = CORE_ROOT / "src"
if str(CORE_SRC) not in sys.path:
    sys.path.insert(0, str(CORE_SRC))

from chan_bsp.promoter import promote_with_locator_confirmation  # noqa: E402
from chan_bsp.third_class import detect_third_class_events  # noqa: E402
from chan_bsp.triggering import trigger_confirmed_bsp_event  # noqa: E402


START = datetime(2026, 1, 5, 9, 0)


def _timestamp(offset: int) -> str:
    return (START + timedelta(minutes=offset)).strftime("%Y-%m-%d %H:%M:%S")


def _segment(
    idx: int,
    direction: str,
    p1: float,
    p2: float,
    roots: Sequence[int],
    *,
    source_level: str,
    children: Sequence[int],
    name: str,
) -> dict[str, Any]:
    roots = list(roots)
    return {
        "idx": idx,
        "name": name,
        "direction": direction,
        "dir": direction.upper(),
        "p1": round(p1, 5),
        "p2": round(p2, 5),
        "low": round(min(p1, p2), 5),
        "high": round(max(p1, p2), 5),
        "t1": _timestamp(min(roots)),
        "t2": _timestamp(max(roots) + 1),
        "is_sure": True,
        "unit_type": "segment",
        "source_level": source_level,
        "source_level_local_indices": list(children),
        "source_root_l0_segment_indices": roots,
    }


def _metric(
    segment: Mapping[str, Any],
    *,
    area: float,
    peak: float,
    dif: float,
    dea: float,
    revision: str,
) -> dict[str, Any]:
    return {
        "segment_idx": int(segment["idx"]),
        "segment_t1": str(segment["t1"]),
        "segment_t2": str(segment["t2"]),
        "source_root_l0_segment_indices": list(segment["source_root_l0_segment_indices"]),
        "macd_revision": revision,
        "negative_area": area,
        "macd_negative_peak_abs": peak,
        "dif_low": dif,
        "dea_low": dea,
        "bar_count": 9,
    }


def _build_levels() -> dict[str, dict[str, list[dict[str, Any]]]]:
    # L2 #7/#8/#9 form the official center; #9 leaves upward and #10 is
    # the first completed pullback that remains above ZG.
    l2_points = [90, 100, 94, 105, 96, 108, 100, 108, 102, 120, 112]
    l0: list[dict[str, Any]] = []
    l1: list[dict[str, Any]] = []
    l2: list[dict[str, Any]] = []
    root_idx = 0
    l1_idx = 1

    for l2_idx, (start, end) in enumerate(zip(l2_points, l2_points[1:]), 1):
        direction = "up" if end > start else "down"
        delta = end - start
        l1_points = [start, start + delta * 0.62, start + delta * 0.38, end]
        l2_children: list[int] = []
        l2_roots: list[int] = []

        for l1_start, l1_end in zip(l1_points, l1_points[1:]):
            l1_direction = "up" if l1_end > l1_start else "down"
            l1_delta = l1_end - l1_start
            l0_points = [
                l1_start,
                l1_start + l1_delta * 0.62,
                l1_start + l1_delta * 0.38,
                l1_end,
            ]
            roots: list[int] = []
            l0_children: list[int] = []
            for l0_start, l0_end in zip(l0_points, l0_points[1:]):
                current_root = root_idx
                root_idx += 1
                roots.append(current_root)
                l0_idx = current_root + 1
                l0_children.append(l0_idx)
                l0.append(
                    _segment(
                        l0_idx,
                        "up" if l0_end > l0_start else "down",
                        l0_start,
                        l0_end,
                        [current_root],
                        source_level="L0_INPUT",
                        children=[current_root],
                        name=f"L0.{l0_idx}",
                    )
                )
            l1.append(
                _segment(
                    l1_idx,
                    l1_direction,
                    l1_start,
                    l1_end,
                    roots,
                    source_level="L0",
                    children=l0_children,
                    name=f"L1.{l1_idx}",
                )
            )
            l2_children.append(l1_idx)
            l2_roots.extend(roots)
            l1_idx += 1

        l2.append(
            _segment(
                l2_idx,
                direction,
                start,
                end,
                l2_roots,
                source_level="L1",
                children=l2_children,
                name=f"L2.{l2_idx}",
            )
        )

    # L0 #91 is the immediately adjacent upward reversal. Root provenance is
    # 0-based, while local segment idx remains 1-based exactly as delivery does.
    reversal_start = float(l0[-1]["p2"])
    l0.append(
        _segment(
            91,
            "up",
            reversal_start,
            reversal_start + 1.6,
            [90],
            source_level="L0_INPUT",
            children=[90],
            name="L0.91 reversal",
        )
    )

    l3 = [
        _segment(1, "up", 90, 105, range(0, 27), source_level="L2", children=[1, 2, 3], name="L3.1"),
        _segment(2, "down", 105, 100, range(27, 54), source_level="L2", children=[4, 5, 6], name="L3.2"),
        _segment(3, "up", 100, 112, range(54, 90), source_level="L2", children=[7, 8, 9, 10], name="L3.3 context"),
    ]
    l4 = [
        _segment(1, "up", 90, 112, range(0, 90), source_level="L3", children=[1, 2, 3], name="L4.1 context")
    ]
    return {
        "L0": {"segments": l0},
        "L1": {"segments": l1},
        "L2": {"segments": l2},
        "L3": {"segments": l3},
        "L4": {"segments": l4},
    }


def _audit_provenance(levels: Mapping[str, Any]) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    level_numbers = range(1, 5)
    for number in level_numbers:
        level = f"L{number}"
        child_level = f"L{number - 1}"
        children = {int(row["idx"]): row for row in levels[child_level]["segments"]}
        for parent in levels[level]["segments"]:
            child_ids = [int(value) for value in parent["source_level_local_indices"]]
            child_rows = [children[idx] for idx in child_ids]
            groups = [list(row["source_root_l0_segment_indices"]) for row in child_rows]
            union = [root for group in groups for root in group]
            parent_roots = list(parent["source_root_l0_segment_indices"])
            ordered = all(max(left) < min(right) for left, right in zip(groups, groups[1:]))
            exact = union == parent_roots and len(union) == len(set(union))
            checks.append(
                {
                    "parent": f"{level}#{parent['idx']}",
                    "declared_child_level": parent["source_level"],
                    "child_ids": child_ids,
                    "child_count": len(child_ids),
                    "root_range": [min(parent_roots), max(parent_roots)],
                    "ordered_non_overlapping": ordered,
                    "root_union_exact": exact,
                    "passed": parent["source_level"] == child_level and ordered and exact,
                }
            )
    l1_odd = all(len(row["source_level_local_indices"]) % 2 == 1 for row in levels["L1"]["segments"])
    return {
        "passed": all(row["passed"] for row in checks) and l1_odd,
        "l1_segment_count": len(levels["L1"]["segments"]),
        "l1_l0_child_counts": [len(row["source_level_local_indices"]) for row in levels["L1"]["segments"]],
        "all_l1_l0_child_counts_are_odd": l1_odd,
        "parent_child_checks": checks,
    }


def build_demo() -> dict[str, Any]:
    levels = _build_levels()
    centers = {
        "L2": {
            "centers": [
                {
                    "center_id": "demo-L2-center-7-9",
                    "zd": 102.0,
                    "zg": 108.0,
                    "start_seg_idx": 7,
                    "end_seg_idx": 9,
                    "leave_seg_idx": 10,
                    "segment_indices": [7, 8, 9],
                    "core_segment_indices": [7, 8, 9],
                }
            ]
        }
    }
    structural_events = detect_third_class_events(
        symbol="DEMO",
        base_level="1M",
        target_level="L2",
        levels=levels,
        centers_by_level=centers,
        as_of_root_l0_idx=90,
        input_snapshot_mode="current_live_snapshot",
        structure_manifest_revision="demo-structure-manifest-v1",
        algorithm_revision="same-level-demo-v1",
        level_revision="demo-l2-v1",
        level_revisions={f"L{number}": f"demo-l{number}-v1" for number in range(5)},
        center_revision="demo-center-v1",
        generation_revision="demo-generation-v1",
        snapshot_revision="demo-snapshot-v1",
    )
    if len(structural_events) != 1:
        raise RuntimeError(f"expected one strict L2 third-buy candidate, got {len(structural_events)}")
    structural = structural_events[0]

    l0 = levels["L0"]["segments"]
    l1 = levels["L1"]["segments"]
    metrics = {
        "L1": {
            28: _metric(l1[27], area=31.0, peak=2.8, dif=-1.8, dea=-1.5, revision="demo-macd-l1-v1"),
            30: _metric(l1[29], area=12.0, peak=1.2, dif=-0.6, dea=-0.45, revision="demo-macd-l1-v1"),
        },
        "L0": {
            88: _metric(l0[87], area=7.5, peak=0.8, dif=-0.52, dea=-0.41, revision="demo-macd-l0-v1"),
            90: _metric(l0[89], area=2.4, peak=0.25, dif=-0.15, dea=-0.11, revision="demo-macd-l0-v1"),
        },
    }
    promoted = promote_with_locator_confirmation(
        event=structural,
        levels=levels,
        macd_metrics_by_level=metrics,
        as_of_root_l0_idx=90,
        input_snapshot_mode="current_live_snapshot",
        locator_revision="demo-locator-v1",
    )
    triggered = trigger_confirmed_bsp_event(
        event=promoted,
        levels=levels,
        as_of_root_l0_idx=90,
        decision_revision="demo-decision-v1",
    )
    provenance = _audit_provenance(levels)

    expected_path = [("L2", 10), ("L1", 30), ("L0", 90)]
    actual_path = [(row["level"], row["segment_idx"]) for row in triggered["confirmation_path"]]
    assertions = {
        "provenance_passed": provenance["passed"],
        "strict_third_buy_detected": structural["bsp_code"] == "3B",
        "return_low_holds_zg": structural["event_price"] >= structural["center"]["zg"],
        "interval_nesting_path_exact": actual_path == expected_path,
        "l1_and_l0_divergence_both_present": [
            row["level"] for row in promoted["locator_confirmation"]["nested_divergence_evidence"]
        ] == ["L1", "L0"],
        "adjacent_l0_reversal_confirmed": promoted["locator_confirmation"]["adjacent_reversal_confirmed"] is True,
        "confirmation_is_current_tail": promoted["locator_confirmation"]["is_current_snapshot_tail"] is True,
        "detector_pipeline_triggered": triggered["analysis_state"] == "TRIGGERED",
        "grade_a_score_95": triggered["trigger"]["signal_grade"] == "A" and triggered["trigger"]["score"] == 95,
    }
    if not all(assertions.values()):
        raise RuntimeError(f"demo invariant failure: {assertions}")

    return {
        "schema_version": "bsp_trade_signal_demo_v1",
        "case_type": "legacy_l2_detector_demo_not_l1_production_trade_system",
        "production_trade_system": False,
        "current_trade_system": {"target_level": "L1", "locator_level": "L0", "trend_context_level": "L2", "risk_context_levels": ["L3", "L4"]},
        "rules_executed_by": [
            "chan_bsp.third_class.detect_third_class_events",
            "chan_bsp.promoter.promote_with_locator_confirmation",
            "chan_bsp.triggering.trigger_confirmed_bsp_event",
        ],
        "as_of_root_l0_idx": 90,
        "levels": levels,
        "centers_by_level": centers,
        "macd_metrics_by_level": metrics,
        "provenance_audit": provenance,
        "stage_events": {
            "structural_candidate": structural,
            "nesting_confirmed": promoted,
            "triggered": triggered,
        },
        "assertions": assertions,
    }


def _html(payload: Mapping[str, Any]) -> str:
    embedded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    pretty_event = json.dumps(payload["stage_events"]["triggered"], ensure_ascii=False, indent=2)
    template = r'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BSP 交易信号产生演示｜L0-L4 同图</title>
<style>
:root{--bg:#07111d;--panel:#0d1b2a;--line:#21354b;--text:#e6edf5;--muted:#8ea3b8;--green:#48d597;--red:#ff6b7a;--gold:#ffd166;--blue:#5bb8ff;--purple:#b790ff}
*{box-sizing:border-box}body{margin:0;background:linear-gradient(160deg,#06101b,#0b1725 50%,#07111d);color:var(--text);font:14px/1.55 "Microsoft YaHei",system-ui,sans-serif}
.wrap{max-width:1540px;margin:auto;padding:26px}.hero{display:grid;grid-template-columns:1fr auto;gap:20px;align-items:end;margin-bottom:18px}
h1{margin:0;font-size:28px}h2{margin:0 0 12px;font-size:18px}.sub{color:var(--muted);margin-top:6px}.badge{padding:9px 14px;border:1px solid #24694f;background:#0d3528;color:#7ef0b8;border-radius:999px;font-weight:800;letter-spacing:.06em}
.grid{display:grid;grid-template-columns:repeat(6,1fr);gap:10px;margin:16px 0}.card,.panel{background:rgba(13,27,42,.94);border:1px solid #1e3349;border-radius:14px}.card{padding:14px}.card b{display:block;font-size:20px}.card span{color:var(--muted);font-size:12px}.ok{color:var(--green)}.warn{color:var(--gold)}
.panel{padding:16px;margin:14px 0}.toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px}.toolbar button,.toggle{border:1px solid #2a445e;background:#102338;color:#dbe9f6;padding:7px 11px;border-radius:8px;cursor:pointer}.toggle input{vertical-align:-2px}.toolbar button.active{border-color:#48d597;color:#7ef0b8}
#chart{width:100%;height:auto;background:#081521;border-radius:10px}.legend{display:flex;gap:16px;flex-wrap:wrap;color:var(--muted);font-size:12px}.dot{display:inline-block;width:16px;height:3px;margin-right:5px;vertical-align:3px}
.flow{display:grid;grid-template-columns:repeat(6,1fr);gap:10px}.step{padding:12px;background:#0a1826;border:1px solid #20364c;border-radius:10px;position:relative}.step:not(:last-child):after{content:"→";position:absolute;right:-10px;top:35%;z-index:2;color:#5f7890;font-size:19px}.step strong{display:block;color:#fff;margin-bottom:5px}.step small{color:var(--muted)}
.two{display:grid;grid-template-columns:1.15fr .85fr;gap:14px}.rule{padding:10px 12px;margin:8px 0;border-left:3px solid var(--blue);background:#0a1826}.rule.fail{border-left-color:var(--red)}table{width:100%;border-collapse:collapse}th,td{padding:8px;border-bottom:1px solid #20364c;text-align:left}th{color:#8ea3b8;font-weight:500}
code{color:#8bd5ff}details pre{white-space:pre-wrap;max-height:520px;overflow:auto;background:#07111d;padding:12px;border-radius:8px;color:#b8c9da}.note{color:#a9bdd0;border-left:3px solid var(--gold);padding-left:10px}
@media(max-width:1000px){.grid,.flow{grid-template-columns:repeat(2,1fr)}.two{grid-template-columns:1fr}.hero{grid-template-columns:1fr}.step:after{display:none}}
</style>
</head>
<body><main class="wrap">
<section class="hero"><div><h1>历史 L2 detector 演示（非当前生产交易模型）</h1><div class="sub">本页绕过 L1-only bundle，仅保留用于 detector/区间套回归。当前生产模型是：L1 定义 BSP，L0 确认，L2 判断走势背景，L3/L4 负责风险。</div></div><div class="badge">LEGACY AUDIT · 非生产</div></section>

<section class="grid">
 <div class="card"><span>BSP 结构</span><b>三类买点 3B</b></div>
 <div class="card"><span>本页历史结构级别</span><b>L2（非生产）</b></div>
 <div class="card"><span>BSP 价 / 结构完成</span><b>112.00</b></div>
 <div class="card"><span>实际信号确认</span><b>113.60</b></div>
 <div class="card"><span>评分</span><b class="ok">95 / A</b></div>
 <div class="card"><span>失效边界</span><b class="warn">跌破 ZG 108</b></div>
</section>

<section class="panel">
 <div class="toolbar">
  <button id="focus" class="active">信号窗 root 50-90</button><button id="global">全局 root 0-90</button>
  <label class="toggle"><input type="checkbox" data-level="L0" checked> L0</label><label class="toggle"><input type="checkbox" data-level="L1" checked> L1</label><label class="toggle"><input type="checkbox" data-level="L2" checked> L2</label><label class="toggle"><input type="checkbox" data-level="L3" checked> L3</label><label class="toggle"><input type="checkbox" data-level="L4" checked> L4</label>
 </div>
 <svg id="chart" viewBox="0 0 1400 720" aria-label="L0-L4 shared chart"></svg>
 <div class="legend"><span><i class="dot" style="background:#7890a8"></i>L0</span><span><i class="dot" style="background:#5bb8ff"></i>L1</span><span><i class="dot" style="background:#ffd166"></i>L2</span><span><i class="dot" style="background:#b790ff"></i>L3</span><span><i class="dot" style="background:#48d597"></i>L4</span><span>绿色带：L2 中枢 [102,108]</span><span>红色菱形：BSP 结构点</span><span>绿色圆点：实际触发点</span></div>
</section>

<section class="panel"><h2>信号产生链条：六项缺一不可</h2><div class="flow">
 <div class="step"><strong>1. L2 中枢</strong><small>#7/#8/#9 构成中枢，ZD=102，ZG=108。</small></div>
 <div class="step"><strong>2. 离开 + 首次回抽</strong><small>#9 上离开至 120；#10 回抽最低 112 ≥ ZG。</small></div>
 <div class="step"><strong>3. L1 区间套</strong><small>L1 #28 与 #30 同向向下，MACD 面积 31 → 12。</small></div>
 <div class="step"><strong>4. L0 区间套</strong><small>L0 #88 与 #90 同向向下，MACD 面积 7.5 → 2.4。</small></div>
 <div class="step"><strong>5. 当前尾部反转</strong><small>L0 #91 紧邻向上，且 root 90 正是快照尾部。</small></div>
 <div class="step"><strong>6. 风险定级</strong><small>L3 +10、L4 +15；70+25=95，产生 A 级信号。</small></div>
</div></section>

<section class="two">
 <div class="panel"><h2>关键区别：BSP 点 ≠ 可执行信号时点</h2>
  <div class="rule"><b>BSP 结构点：</b>L2 #10 回抽完成于 root 89，价格 112。此时只证明“第三类买点结构成立”。</div>
  <div class="rule"><b>区间套路径：</b><code>L2 #10 → L1 #30 → L0 #90</code>，每一级都出现同向严格 MACD 背驰。</div>
  <div class="rule"><b>交易信号：</b>紧邻的 L0 #91 向上反转完成于 root 90，价格 113.60，且证据位于当前快照尾部，状态才从 <code>NESTING_CONFIRMED</code> 进入 <code>TRIGGERED</code>。</div>
  <p class="note">L3/L4 不改写“3B 是否成立”。它们只把基础分 70 调整到 95，并决定风险倍率 1.0。即使方向相反，BSP 仍可成立，但信号等级和仓位会下降。</p>
 </div>
 <div class="panel"><h2>任一条件失败，就没有交易信号</h2>
  <div class="rule fail">L2 #10 最低价 &lt; 108：回到中枢，3B 结构直接失效。</div>
  <div class="rule fail">只有 L0 背驰、L1 不背驰：区间套链条中断。</div>
  <div class="rule fail">没有紧邻反向 L0：只保留结构候选，不能触发。</div>
  <div class="rule fail">反转发生在历史位置而非当前尾部：只能作为历史锚点。</div>
  <div class="rule fail">任一级 provenance 子段集合不完整或错位：fail closed。</div>
 </div>
</section>

<section class="panel"><h2>人工审核索引</h2><table>
 <thead><tr><th>对象</th><th>子级来源</th><th>root-L0 范围</th><th>审核结论</th></tr></thead>
 <tbody><tr><td>L2 #10（回抽段 / BSP）</td><td>L1 #28,#29,#30</td><td>81-89</td><td class="ok">完整、顺序、无重叠</td></tr>
 <tr><td>L1 #30（末端段）</td><td>L0 #88,#89,#90</td><td>87-89</td><td class="ok">3 个 L0，奇数</td></tr>
 <tr><td>L3 #3（大方向）</td><td>L2 #7,#8,#9,#10</td><td>54-89</td><td class="ok">包含 BSP 临界段</td></tr>
 <tr><td>L4 #1（大方向）</td><td>L3 #1,#2,#3</td><td>0-89</td><td class="ok">包含 BSP 临界段</td></tr>
 <tr><td>L0 #91（触发段）</td><td>L0 input root 90</td><td>90</td><td class="ok">当前快照尾部</td></tr></tbody></table></section>

<section class="panel"><details><summary>展开机器证据：最终 production event JSON</summary><pre>__PRETTY_EVENT__</pre></details></section>
</main>
<script id="payload" type="application/json">__PAYLOAD__</script>
<script>
const data=JSON.parse(document.getElementById('payload').textContent);const svg=document.getElementById('chart');
const NS='http://www.w3.org/2000/svg';const colors={L0:'#7890a8',L1:'#5bb8ff',L2:'#ffd166',L3:'#b790ff',L4:'#48d597'};const widths={L0:1.2,L1:2.2,L2:4,L3:5,L4:7};
let view=[50,91];const visible={L0:true,L1:true,L2:true,L3:true,L4:true};
function el(tag,a={},text=''){const n=document.createElementNS(NS,tag);Object.entries(a).forEach(([k,v])=>n.setAttribute(k,v));if(text)n.textContent=text;return n}
function render(){svg.replaceChildren();const [xmin,xmax]=view,W=1400,H=720,L=70,R=24,T=35,B=58,ymin=86,ymax=124;
 const x=r=>L+(r-xmin)/(xmax-xmin)*(W-L-R), y=p=>T+(ymax-p)/(ymax-ymin)*(H-T-B);
 svg.append(el('rect',{x:0,y:0,width:W,height:H,fill:'#081521'}));
 for(let p=90;p<=120;p+=5){svg.append(el('line',{x1:L,y1:y(p),x2:W-R,y2:y(p),stroke:'#183047','stroke-width':1}));svg.append(el('text',{x:10,y:y(p)+4,fill:'#70879d','font-size':12},String(p)))}
 for(let r=Math.ceil(xmin/5)*5;r<=xmax;r+=5){svg.append(el('line',{x1:x(r),y1:T,x2:x(r),y2:H-B,stroke:'#10273a','stroke-width':1}));svg.append(el('text',{x:x(r)-9,y:H-25,fill:'#70879d','font-size':11},String(r)))}
 const centerX1=x(Math.max(54,xmin)),centerX2=x(Math.min(81,xmax));if(centerX2>centerX1){svg.append(el('rect',{x:centerX1,y:y(108),width:centerX2-centerX1,height:y(102)-y(108),fill:'#1bcf8b','fill-opacity':.12,stroke:'#48d597','stroke-dasharray':'6 5'}));svg.append(el('text',{x:centerX1+8,y:y(108)-7,fill:'#67e3ad','font-size':12},'L2 中枢 ZD 102 / ZG 108'))}
 for(const level of ['L0','L1','L2','L3','L4']){if(!visible[level])continue;for(const s of data.levels[level].segments){const roots=s.source_root_l0_segment_indices,a=Math.min(...roots),b=Math.max(...roots)+1;if(b<xmin||a>xmax)continue;svg.append(el('line',{x1:x(a),y1:y(s.p1),x2:x(b),y2:y(s.p2),stroke:colors[level],'stroke-width':widths[level],'stroke-linecap':'round',opacity:level==='L0'?.45:level==='L1'?.7:.92,'stroke-dasharray':level==='L3'?'9 5':''}));if(level==='L2'&&s.idx>=7){svg.append(el('text',{x:(x(a)+x(b))/2-16,y:(y(s.p1)+y(s.p2))/2-8,fill:colors[level],'font-size':12,'font-weight':700},'L2#'+s.idx));}}}
 if(89>=xmin&&89<=xmax){const bx=x(90),by=y(112);svg.append(el('polygon',{points:`${bx},${by-9} ${bx+9},${by} ${bx},${by+9} ${bx-9},${by}`,fill:'#ff6b7a',stroke:'#fff','stroke-width':1.5}));svg.append(el('text',{x:bx-178,y:by-18,fill:'#ff8794','font-size':14,'font-weight':800},'BSP 3B：L2#10 完成 @112'))}
 if(90>=xmin&&90<=xmax){const tx=x(91),ty=y(113.6);svg.append(el('circle',{cx:tx,cy:ty,r:8,fill:'#48d597',stroke:'#fff','stroke-width':2}));svg.append(el('text',{x:tx-225,y:ty-18,fill:'#75e9b5','font-size':14,'font-weight':800},'TRIGGERED：L0#91 反转 @113.60'))}
 svg.append(el('text',{x:W-210,y:22,fill:'#8298ad','font-size':12},`同一坐标视图：root ${xmin}-${xmax}`));}
document.querySelectorAll('[data-level]').forEach(c=>c.addEventListener('change',()=>{visible[c.dataset.level]=c.checked;render()}));
document.getElementById('focus').onclick=()=>{view=[50,91];document.getElementById('focus').classList.add('active');document.getElementById('global').classList.remove('active');render()};
document.getElementById('global').onclick=()=>{view=[0,91];document.getElementById('global').classList.add('active');document.getElementById('focus').classList.remove('active');render()};render();
</script></body></html>'''
    return template.replace("__PAYLOAD__", embedded).replace("__PRETTY_EVENT__", pretty_event)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "output")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    payload = build_demo()
    json_path = args.output_dir / "bsp_trade_signal_demo_official_L0_L4.json"
    html_path = args.output_dir / "bsp_trade_signal_demo_official_L0_L4.html"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    html_path.write_text(_html(payload), encoding="utf-8")
    summary = {
        "html": str(html_path),
        "json": str(json_path),
        "event_id": payload["stage_events"]["triggered"]["event_id"],
        "state": payload["stage_events"]["triggered"]["analysis_state"],
        "bsp_code": payload["stage_events"]["triggered"]["bsp_code"],
        "score": payload["stage_events"]["triggered"]["trigger"]["score"],
        "assertions": payload["assertions"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
