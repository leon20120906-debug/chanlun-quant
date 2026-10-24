from __future__ import annotations

import argparse
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TRACE = ROOT / "var" / "ver9_recent_1000_l0_l1" / "execution_trace_94_95.json"
DEFAULT_OUTPUT = ROOT / "var" / "ver9_recent_1000_l0_l1" / "wrong_analysis_flow.html"


HTML_TEMPLATE = r'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ver9 错误放行流程回放｜94→95 / 95→96</title>
<style>
:root {
  --bg: #0b111a;
  --panel: #121c28;
  --panel-2: #172435;
  --line: #2a3a4d;
  --muted: #9eb1c6;
  --text: #e9f0f7;
  --cyan: #4de1d0;
  --blue: #6fb3ff;
  --amber: #ffc857;
  --red: #ff6565;
  --purple: #bd91ff;
  --green: #84e7a5;
  --shadow: 0 18px 52px rgba(0, 0, 0, .24);
}
* { box-sizing: border-box; }
html, body { margin: 0; min-height: 100%; background: var(--bg); color: var(--text); }
body {
  font-family: "Times New Roman", "KaiTi", "楷体", serif;
  line-height: 1.45;
  background:
    radial-gradient(circle at 8% 0%, rgba(77, 225, 208, .09), transparent 32rem),
    radial-gradient(circle at 94% 10%, rgba(111, 179, 255, .08), transparent 30rem),
    var(--bg);
}
button, a { font: inherit; }
button { color: inherit; }
a { color: var(--cyan); text-decoration: none; }
a:hover { text-decoration: underline; }
.app { width: min(1500px, calc(100% - 36px)); margin: 0 auto; padding: 22px 0 42px; }
.hero { padding: 24px 28px 22px; border: 1px solid var(--line); border-radius: 20px; background: linear-gradient(135deg, rgba(23,36,53,.96), rgba(16,25,38,.93)); box-shadow: var(--shadow); }
.eyebrow { color: var(--cyan); font-size: 12px; letter-spacing: .13em; text-transform: uppercase; }
h1 { margin: 8px 0 8px; font-size: clamp(25px, 3vw, 42px); line-height: 1.1; font-weight: 700; }
.lead { max-width: 980px; margin: 0; color: #c7d6e6; font-size: 16px; }
.toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 9px; margin-top: 18px; }
.case-btn, .step-btn, .pager { border: 1px solid #38506b; border-radius: 10px; background: #142237; cursor: pointer; padding: 8px 12px; transition: .16s ease; }
.case-btn:hover, .step-btn:hover, .pager:hover { border-color: var(--cyan); transform: translateY(-1px); }
.case-btn.active { color: #07151a; border-color: var(--cyan); background: var(--cyan); font-weight: 700; }
.toolbar a { padding: 8px 12px; border: 1px solid #38506b; border-radius: 10px; background: #101c2c; }
.notice { margin-top: 16px; padding: 10px 12px; border-left: 3px solid var(--amber); color: #dce7f3; background: rgba(255, 200, 87, .08); border-radius: 0 8px 8px 0; }
.layout { display: grid; grid-template-columns: 224px minmax(0, 1fr); gap: 18px; margin-top: 18px; align-items: start; }
.sidebar { position: sticky; top: 12px; padding: 15px; border: 1px solid var(--line); border-radius: 16px; background: rgba(18,28,40,.92); box-shadow: var(--shadow); }
.sidebar h2 { margin: 0 0 10px; font-size: 15px; color: #dbe9f7; }
.step-list { display: grid; gap: 7px; }
.step-btn { text-align: left; width: 100%; color: var(--muted); font-size: 13px; }
.step-btn.active { border-color: var(--blue); color: #eef7ff; background: rgba(111,179,255,.14); }
.side-note { margin-top: 15px; padding-top: 13px; border-top: 1px solid var(--line); color: var(--muted); font-size: 12px; }
.content { min-width: 0; display: grid; gap: 14px; }
.panel { border: 1px solid var(--line); border-radius: 16px; background: rgba(18,28,40,.94); box-shadow: var(--shadow); overflow: hidden; }
.panel-head { padding: 14px 17px 10px; border-bottom: 1px solid rgba(42,58,77,.72); display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.panel-head h2, .panel-head h3 { margin: 0; font-size: 18px; }
.panel-head p { margin: 4px 0 0; color: var(--muted); font-size: 13px; }
.panel-body { padding: 15px 17px 17px; }
.badges { display: flex; flex-wrap: wrap; gap: 7px; }
.badge { border: 1px solid #3d5369; border-radius: 999px; padding: 4px 8px; color: #c7d6e6; font-size: 12px; background: #101b2b; }
.badge.good { border-color: rgba(132,231,165,.52); color: var(--green); background: rgba(132,231,165,.08); }
.badge.bad { border-color: rgba(255,101,101,.64); color: #ffb0b0; background: rgba(255,101,101,.09); }
.badge.warn { border-color: rgba(255,200,87,.62); color: #ffe4a1; background: rgba(255,200,87,.08); }
.summary-grid { display: grid; grid-template-columns: repeat(4, minmax(0,1fr)); gap: 9px; }
.metric { padding: 10px 11px; border: 1px solid #2b4055; border-radius: 11px; background: #101a28; }
.metric small { display: block; color: var(--muted); font-size: 11px; }
.metric strong { display: block; margin-top: 4px; font-size: 16px; }
.chart-wrap { position: relative; padding: 6px 8px 2px; background: #0d1723; }
svg { display: block; width: 100%; height: auto; min-height: 310px; }
.grid-line { stroke: #243446; stroke-width: 1; }
.axis-label { fill: #8fa7be; font-size: 11px; }
.seg-line { stroke: #627b94; stroke-width: 2.2; opacity: .55; transition: .16s ease; cursor: crosshair; }
.seg-line.dim { opacity: .22; }
.seg-line.focus { stroke: var(--cyan); stroke-width: 4.5; opacity: .98; }
.seg-line.member { stroke: var(--blue); stroke-width: 4; opacity: .96; }
.seg-line.connector { stroke: #8d9eb0; stroke-dasharray: 4 4; opacity: .65; }
.seg-line.bridge { stroke: var(--amber); stroke-width: 4; opacity: .95; }
.seg-line.leave { stroke: var(--amber); stroke-width: 4; opacity: .94; }
.seg-line.violation { stroke: var(--red); stroke-width: 5; opacity: 1; }
.seg-line.third { stroke: #ff9c62; stroke-width: 5; opacity: 1; }
.point { fill: #c9d7e4; opacity: .78; }
.zone-fixed { fill: rgba(77,225,208,.13); stroke: var(--cyan); stroke-width: 1.5; }
.zone-ddgg { fill: rgba(189,145,255,.08); stroke: var(--purple); stroke-width: 1.6; stroke-dasharray: 7 5; }
.zone-early { fill: rgba(255,101,101,.07); stroke: var(--red); stroke-width: 1.7; stroke-dasharray: 5 4; }
.zone-target { fill: rgba(255,200,87,.07); stroke: var(--amber); stroke-width: 1.6; stroke-dasharray: 3 4; }
.bridge-zone { fill: rgba(255,200,87,.09); stroke: var(--amber); stroke-width: 1; stroke-dasharray: 2 4; }
.zone-label { fill: #c9d7e4; font-size: 11px; }
.chart-legend { display: flex; flex-wrap: wrap; gap: 10px; padding: 8px 14px 12px; color: var(--muted); font-size: 12px; }
.legend-item { display: inline-flex; align-items: center; gap: 5px; }
.swatch { width: 24px; height: 0; border-top: 3px solid #627b94; }
.swatch.cyan { border-color: var(--cyan); }
.swatch.blue { border-color: var(--blue); }
.swatch.red { border-color: var(--red); }
.swatch.amber { border-color: var(--amber); }
.swatch.purple { border-color: var(--purple); border-top-style: dashed; }
.step-title { color: var(--cyan); font-size: 13px; letter-spacing: .05em; }
.flow-nav { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 10px 17px 0; }
.pager { color: #c7d6e6; font-size: 13px; }
.pager:disabled { opacity: .38; cursor: default; transform: none; }
.step-counter { color: var(--muted); font-size: 12px; }
.facts { display: grid; grid-template-columns: repeat(4, minmax(0,1fr)); gap: 10px; }
.fact { min-height: 116px; padding: 11px 12px; border: 1px solid #2b4055; border-radius: 11px; background: #101a28; }
.fact h4 { margin: 0 0 6px; color: #a8c4e0; font-size: 13px; }
.fact p { margin: 0; color: #d7e3ef; font-size: 13px; }
.fact.omission { border-color: rgba(255,101,101,.45); background: rgba(255,101,101,.055); }
.fact.omission h4 { color: #ffb0b0; }
.callout { margin-top: 12px; padding: 11px 12px; border-radius: 10px; border: 1px solid rgba(255,200,87,.48); background: rgba(255,200,87,.07); color: #f7e8b6; font-size: 13px; }
.callout.critical { border-color: rgba(255,101,101,.56); background: rgba(255,101,101,.08); color: #ffd0d0; }
.candidate-table, .evidence-table { width: 100%; border-collapse: collapse; font-size: 12px; }
th, td { padding: 7px 8px; border-bottom: 1px solid #273a4d; text-align: left; vertical-align: top; }
th { color: #a8c4e0; font-weight: 600; }
td { color: #d5e1ed; }
tr.selected { background: rgba(77,225,208,.1); }
tr.hard { background: rgba(255,101,101,.07); }
code, .mono { font-family: "Times New Roman", "KaiTi", "楷体", Consolas, monospace; color: #dcecff; }
.trace-list { display: grid; gap: 7px; }
details { border: 1px solid #2b4055; border-radius: 10px; background: #101a28; }
summary { cursor: pointer; padding: 9px 11px; color: #cfe1f4; font-size: 13px; }
summary:hover { color: var(--cyan); }
.details-body { padding: 0 11px 11px; }
pre { overflow: auto; margin: 0; padding: 10px; border: 1px solid #26394e; border-radius: 8px; background: #09111c; color: #cfe1f4; font: 12px/1.42 "Times New Roman", "KaiTi", "楷体", Consolas, monospace; white-space: pre-wrap; }
.two-col { display: grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap: 12px; }
.evidence-note { color: var(--muted); font-size: 12px; margin: 9px 0 0; }
.footer-note { color: var(--muted); font-size: 12px; padding: 4px 3px 0; }
@media (max-width: 1000px) {
  .layout { grid-template-columns: 1fr; }
  .sidebar { position: static; }
  .step-list { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  .summary-grid, .facts { grid-template-columns: repeat(2, minmax(0,1fr)); }
}
@media (max-width: 640px) {
  .app { width: min(100% - 18px, 1500px); padding-top: 9px; }
  .hero { padding: 17px; }
  .step-list { grid-template-columns: repeat(2, minmax(0,1fr)); }
  .summary-grid, .facts, .two-col { grid-template-columns: 1fr; }
  .panel-body { padding: 12px; }
}
</style>
</head>
<body>
<div class="app">
  <header class="hero">
    <div class="eyebrow">ver9 / wrong admission replay</div>
    <h1>94→95 / 95→96：原流程为什么放行了两个长块</h1>
    <p class="lead">这是同一份生产代码快照的证据回放：把原来错误分析中“代码返回可通过”逐步展开，再与用户已经确定的真实九成员和三卖规则对照。页面不修复算法，也不是在线逐 seg 重放。</p>
    <div class="toolbar">
      <button class="case-btn active" data-case="left">94→95 · 19 seg</button>
      <button class="case-btn" data-case="right">95→96 · 15 seg</button>
      <a href="review.html">打开原始 1000 seg HTML</a>
      <a href="execution_trace_94_95.json" download>下载 execution_trace_94_95.json</a>
    </div>
    <div class="notice">口径：代码回放原样未修复；所有“遗漏证据”来自同一 trace 与交接约定的独立规则核对。DP 的红色六块是截图推定的诊断对照，不是修复方案。</div>
  </header>

  <div class="layout">
    <aside class="sidebar">
      <h2>流程步骤</h2>
      <div id="stepList" class="step-list"></div>
      <div class="side-note">当前 case 的图、卡片、源码和 trace 会随步骤同步切换。悬停图中线段可看 local/global seg、端点、方向和原代码最终角色。</div>
    </aside>

    <main class="content">
      <section class="panel" id="summaryPanel"></section>
      <section class="panel">
        <div class="panel-head">
          <div><div class="step-title" id="chartStepTitle"></div><h2 id="chartTitle"></h2><p id="chartSubtitle"></p></div>
          <div class="badges" id="chartBadges"></div>
        </div>
        <div class="chart-wrap"><svg id="chart" viewBox="0 0 1100 385" role="img" aria-label="seg price chart"></svg></div>
        <div class="chart-legend">
          <span class="legend-item"><i class="swatch"></i>原始 seg</span>
          <span class="legend-item"><i class="swatch cyan"></i>当前候选/选中</span>
          <span class="legend-item"><i class="swatch blue"></i>V2 角色成员</span>
          <span class="legend-item"><i class="swatch amber"></i>桥/leave/目标规则检查</span>
          <span class="legend-item"><i class="swatch red"></i>用户规则指出的硬问题</span>
          <span class="legend-item"><i class="swatch purple"></i>DD/GG 包络</span>
        </div>
      </section>
      <section class="panel">
        <div class="flow-nav"><button class="pager" id="prevBtn">← 上一步</button><span class="step-counter" id="stepCounter"></span><button class="pager" id="nextBtn">下一步 →</button></div>
        <div class="panel-head"><div><div class="step-title" id="stepKicker"></div><h2 id="stepHeading"></h2><p id="stepDescription"></p></div></div>
        <div class="panel-body"><div id="facts" class="facts"></div><div id="stepCallout"></div></div>
      </section>
      <section class="panel" id="detailPanel"></section>
      <section class="panel" id="tracePanel"></section>
      <section class="panel" id="sourcePanel"></section>
      <div class="footer-note">生成物：<span class="mono">wrong_analysis_flow.html</span> · 内嵌 trace，不访问网络、不 fetch 本地文件、不改变生产代码。</div>
    </main>
  </div>
</div>

<script>
const TRACE = __TRACE_JSON__;

const STEP_NAMES = [
  "端点过滤",
  "核心枚举 / 成对延伸",
  "角色评分 / 选择",
  "冲突吸收",
  "硬校验放行",
  "DP 选择",
  "目标规则复核"
];

const CASE_NOTES = {
  left: {
    label: "94→95",
    title: "下降走势：19 个 seg 被放行为一个长块",
    direction: "down",
    summary: "代码最后选中 global 5307–5325，V2 角色解释显示主中枢 5312–5318 只有 7 个成员；但 5319、5320 仍触碰固定 ZD/ZG，应成为第 8、9 个成员。",
    selected: { start: 5312, end: 5318, core: [5312, 5313, 5314], extensions: [[5315,5316],[5317,5318]], fixed: [4096.13,4124.57], ddgg: [4095.5,4133.62] },
    earlyCenters: [
      { label: "早解释 A", start: 5308, end: 5312, ddgg: [4091.87,4126.37], fixed: [4092.68,4107.39] },
      { label: "早解释 B", start: 5314, end: 5318, ddgg: [4096.13,4133.62], fixed: [4113.1,4124.57] }
    ],
    lowerCenter: { label: "下方第二中枢", start: 5322, end: 5324, fixed: [4041.36,4058.02], ddgg: [4041.22,4086.07] },
    bridge: { start: 5319, end: 5321, label: "代码桥预留 5319–5321" },
    trueNine: [5312,5313,5314,5315,5316,5317,5318,5319,5320],
    critical: "真实九成员硬规则：5312–5314 核心 + 5315/16、5317/18、5319/20 三对延伸 = 9；代码返回 7，随后把 5319/5320 放进桥预留。",
    stepDescriptions: [
      "先看 19 个方向交替的源 seg、候选走势 down，以及 legacy_compatible 端点条件。",
      "候选生成阶段遍历奇数滑窗，先找前三个重叠段核心，再调用 paired_extension_end 成对延伸；此步尚未做角色评分选择。",
      "候选生成后才进入 complete_candidate_role_order_score_v2；角色排序最终选 rel5，即 global 5312。",
      "早滑窗解释确实产生 DD/GG 重叠，但后来的 7 成员角色链被当成可吸收解释，冲突报警被移除。",
      "V2 hard check 对选中的角色返回 []，于是候选被标为 hard-clean；这只说明代码当前检查通过。",
      "DP 在剩余候选中优化 (未覆盖原子数, 走势数, 端点惩罚)，因此把 34 段拼成两条长走势。",
      "把代码 admitted 与用户规则分开复核后，94→95 必须因真实 9seg 中枢拆分。"
    ],
    steps: [
      { input: "global 5307–5325；19 个方向交替的源 seg；候选走势 down；源 walk 端点状态为 strict_both_endpoints。", code: "build_candidates 枚举奇数长度候选；端点过滤通过后继续进入候选生成。", returned: "trace 标记 matches_original_report=true；该范围没有在端点层被拒绝。", omission: "端点层没有表达‘达到真实 9seg 必须升级’这一用户硬规则。" },
      { input: "候选生成阶段的奇数滑窗；主核候选 rel5 的 paired_extension_end trace。", code: "build_candidates 调 _legal_simple_walk_candidate；V2 用 paired_extension_end 成对延伸，并按后续独立核心预留桥边界。", returned: "rel5：next_independent_start=15，bridge_length=7，extension_limit=11，returned_extension_end=11；global 5319–5321 对应 rel12–14 未进入该扩展。", omission: "5319/5320 仍 touch fixed [4096.13,4124.57]；预留计算发生在角色选择前，但不应抹掉第 8、9 个成员证据。" },
      { input: "候选 facts 已生成，包含多个相互滑动的核心和延伸解释。", code: "complete_candidate_role_order_score_v2 计算 prefix、extension、bridge、overlap 特征后排序。", returned: "selected relative_start=5 → global 5312；主中枢成员 5312–5318，member_count=7；另有 global 5322–5324 的 3 成员中心。", omission: "同一数据还给出早解释 5308–5312 与 5314–5318；两者 DD/GG 分别 [4091.87,4126.37]、[4096.13,4133.62]，相互重叠。" },
      { input: "早解释候选中存在两个 DD/GG 重叠中心；后来的 selected 7-member chain 带 extension。", code: "_later_role_explanation_absorbs_conflict 两次返回 absorbed=true；随后移除 center_dd_gg_overlap。", returned: "selected_protection_facts.hard_structure_violations=[]；早解释的 overlap 不再阻止放行。", omission: "吸收只证明集合包含关系，未证明真实中枢可被改写为 7 成员；它把应触发拆分的事实变成了角色重解释。" },
      { input: "选中角色：5312–5318 主中枢 + 5322–5324 下方中心 + 5325 leave。", code: "_l0_v2_hard_structure_violations 只对 V2 member/extension 角色构造中心并跑 _walk_structure_violations。", returned: "hard_check_return=[]；candidate_selection.selected_protection_facts 也是 hard_structure_violations=[]。", omission: "独立核对的 9-member witness 为 5312–5320、all_confirmed=true；当前 gate 没有把 5319/5320 计入成员。" },
      { input: "global 5307–5340 共 34 个原子；代码 admitted 图与截图红线都完整覆盖。", code: "minimum_cover_path 的目标按 residual → walk_count → endpoint_penalty 排序。", returned: "代码 objective=[0,2,0]，红线对照=[0,6,2]；第一级 0=0，第二级 2<6 决定代码选择，端点项不决定此次比较。", omission: "DP 只会在已 admitted 候选中求最少；硬规则漏检后，最优解自然保留两个长块。" },
      { input: "将代码返回、用户已定规则和截图红线分别核对。", code: "本页不回写代码，只做事后审计。", returned: "原分析错误地把 hard-clean 说成规则合法。", omission: "94→95 的正确结论是 9seg 中枢强制拆分；红色六块只是截图推定对照，不是本页提交的修复分区。" }
    ]
  },
  right: {
    label: "95→96",
    title: "上升走势：leave 中存在三卖，但 gate 没检查",
    direction: "up",
    summary: "代码选中 global 5329–5333 的 core+extension，把 5334–5340 当 leave；但目标中枢 5327–5329 的 ZD=4071.46，5333 下破后 5334 反弹高点 4064.27 仍低于 ZD，三卖成立。",
    selected: { start: 5329, end: 5333, core: [5329,5330,5331], extensions: [[5332,5333]], fixed: [4071.46,4079.52], ddgg: [4053.92,4089.4] },
    targetCenter: { label: "目标原核", start: 5327, end: 5329, fixed: [4071.46,4079.52], ddgg: [4053.92,4089.4] },
    prefix: { start: 5326, end: 5328, label: "prefix 5326–5328" },
    leaves: { start: 5334, end: 5340, label: "leave 5334–5340" },
    thirdSell: { leave: 5333, leaveP2: 4053.92, rebound: 5334, reboundHigh: 4064.27, zd: 4071.46 },
    critical: "三卖硬证据：5333 down 从 4082.32 到 4053.92；5334 up 高点 4064.27 < ZD 4071.46，差 7.19。V8 已有对应检测函数，但 V9 L0 gate 没把它接入候选硬校验。",
    stepDescriptions: [
      "先看 15 个方向交替的源 seg、候选走势 up，以及端点条件。",
      "候选生成阶段遍历主要核心起点，并先按固定 ZD/ZG 做成对延伸；此步尚未做角色评分选择。",
      "候选生成后才进入角色排序，最终选择 relative_start=3，即 global 5329。",
      "这里没有左案那样的 DD/GG 冲突吸收；真正的漏点是 leave 中的三卖没有进入 V9 hard gate。",
      "V2 hard check 返回 []，因为它只检查 member/extension 的结构保护；leave 价格没有触发三卖拒绝。",
      "DP 把左案和右案作为连续 34 段一起优化，右案也因此保持一条长块。",
      "独立按用户规则核对 5327–5329 的 ZD/ZG 与 5333/5334，三卖要求这里拆开。"
    ],
    steps: [
      { input: "global 5326–5340；15 个方向交替的源 seg；候选走势 up；源 walk 端点状态为 strict_both_endpoints。", code: "build_candidates 先按方向、奇数长度和端点规则筛选，未检查三卖。", returned: "trace 标记 matches_original_report=true；范围通过端点层。", omission: "端点通过不代表走势内部没有三卖。" },
      { input: "候选生成阶段的主要核心起点 rel1、3、5、7；先计算各自的 paired extension。", code: "paired_extension_end 对 rel3 返回 extension_end=7；此阶段只生成 core/extension 候选，不做角色排序。", returned: "rel3 的 fixed ZD/ZG=[4071.46,4079.52]，extension_end=7；5334–5340 尚未被作为最终 leave 解释。", omission: "三卖检查仍未发生；5333/5334 的下破与反弹证据要在后续独立规则审计中保留。" },
      { input: "候选 facts 已生成；prefix=5326–5328，selected core=5329–5331，extension=5332–5333。", code: "角色评分计算 prefix、extension、overlap 特征，最终选择 relative_start=3。", returned: "selected core global 5329–5331，extension 5332–5333，member_count=5；之后 5334–5340 全部作为 leave。", omission: "目标原核 5327–5329 使用同一 fixed ZD/ZG；前缀与滑窗偏移不能掩盖后续 5333/5334 的反向卖点。" },
      { input: "目标原核 5327–5329；5333 down 的 p2=4053.92；5334 up 的 high=4064.27。", code: "当前 V9 hard gate 只收 protected_structure_violations 与 member/extension 的 _walk_structure_violations。", returned: "没有冲突吸收；hard gate 仍无第三类卖点返回。", omission: "existing V8 center_third_bsp_in_interval 的规则正好覆盖 down endpoint<ZD + rebound high<ZD，但没有接入这里的 V9 候选拒绝。" },
      { input: "selected member/extension 角色与一个 terminal leave tail。", code: "_l0_v2_hard_structure_violations 不扫描 leave 内的三卖事件。", returned: "hard_check_return=[]；candidate_selection.selected_protection_facts.hard_structure_violations=[]。", omission: "以用户规则独立计算，4064.27 < 4071.46，third_sell=true，distance_below_zd=7.19；该长块不能继续作为一条上升走势。" },
      { input: "与左案合并的 34 段候选图；代码 admitted 图与截图红线都完整覆盖。", code: "minimum_cover_path 以 walk_count 为第二目标，先比较 residual，再比较走势条数。", returned: "代码 objective=[0,2,0]，红线对照=[0,6,2]；第一级 0=0，第二级 2<6 决定代码选择，端点项不决定此次比较。", omission: "DP 不会主动发现未接入的三卖规则；必须先把三卖变成候选硬拒绝，DP 才会重新切分。" },
      { input: "独立核对目标原核、固定区间与离开段价格。", code: "本页只展示证据，不修改 gate。", returned: "原分析把‘V2 hard-clean’称为合法，漏掉了三卖。", omission: "95→96 的正确结论是出现三类卖点后拆分；V8 函数已存在，不能描述成需要从零新增一套规则。" }
    ]
  }
};

let currentCase = "left";
let currentStep = 0;

function rawCase() { return TRACE[currentCase]; }
function note() { return CASE_NOTES[currentCase]; }
function globalIdx(seg) { return Number(seg.source_global_idx ?? seg.idx); }
function localIdx(seg) { return Number(seg.idx); }
function segByGlobal(g) { return rawCase().segments.find(s => globalIdx(s) === g); }
function relativeOf(g) { return globalIdx(segByGlobal(g)) - Number(rawCase().relative_offset_zero_global); }
function roleAtGlobal(g) {
  const s = segByGlobal(g);
  if (!s) return "unknown";
  const off = globalIdx(s) - Number(rawCase().relative_offset_zero_global);
  return rawCase().role_payload.segment_roles?.find(r => Number(r.relative_offset) === off)?.role || "unassigned";
}
function money(value) { return Number(value).toFixed(2); }
function rangeText(range) { return `${range[0]}–${range[1]}`; }
function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
}

function selectedCandidate() {
  return rawCase().role_payload.candidate_selection?.candidates?.find(c => Number(c.relative_start) === Number(rawCase().role_payload.candidate_selection?.selected_relative_start));
}

function renderSummary() {
  const r = rawCase();
  const n = note();
  const dp = TRACE.dp;
  const issue = currentCase === "left" ? "真实 9seg 中枢" : "三卖未接入 gate";
  document.getElementById("summaryPanel").innerHTML = `
    <div class="panel-head"><div><div class="step-title">当前回放</div><h2>${esc(n.label)} · ${esc(n.title)}</h2><p>${esc(n.summary)}</p></div><div class="badges"><span class="badge bad">代码 admitted</span><span class="badge warn">用户规则：${esc(issue)}</span></div></div>
    <div class="panel-body"><div class="summary-grid">
      <div class="metric"><small>原始范围</small><strong>${rangeText(r.global_range)}</strong></div>
      <div class="metric"><small>段数 / 方向</small><strong>${r.source_walk.segment_count} · ${r.source_walk.direction}</strong></div>
      <div class="metric"><small>代码硬校验返回</small><strong class="mono">${JSON.stringify(r.hard_check_return)}</strong></div>
      <div class="metric"><small>全局 DP</small><strong class="mono">${JSON.stringify(dp.objective)}</strong></div>
    </div><div class="callout critical">${esc(n.critical)}</div></div>`;
}

function stepClass(step) {
  if (currentCase === "left") return step === 4 || step === 6 ? "critical" : "normal";
  return step >= 4 ? "critical" : "normal";
}

function renderStepList() {
  document.getElementById("stepList").innerHTML = STEP_NAMES.map((name, i) => `<button class="step-btn ${i === currentStep ? "active" : ""}" data-step="${i}">${i + 1}. ${name}</button>`).join("");
  document.querySelectorAll(".step-btn").forEach(btn => btn.addEventListener("click", () => { currentStep = Number(btn.dataset.step); render(); }));
}

function renderFacts() {
  const s = note().steps[currentStep];
  document.getElementById("stepKicker").textContent = `STEP ${currentStep + 1} / ${STEP_NAMES.length}`;
  document.getElementById("stepHeading").textContent = `${STEP_NAMES[currentStep]} · ${note().label}`;
  document.getElementById("stepDescription").textContent = note().stepDescriptions[currentStep];
  document.getElementById("stepCounter").textContent = `${currentStep + 1} / ${STEP_NAMES.length}`;
  document.getElementById("prevBtn").disabled = currentStep === 0;
  document.getElementById("nextBtn").disabled = currentStep === STEP_NAMES.length - 1;
  document.getElementById("facts").innerHTML = [
    ["输入", s.input, ""],
    ["代码实际做法", s.code, ""],
    ["实际返回", s.returned, ""],
    ["遗漏证据", s.omission, "omission"]
  ].map(([title, body, cls]) => `<article class="fact ${cls}"><h4>${title}</h4><p>${esc(body)}</p></article>`).join("");
  const critical = currentCase === "left" && currentStep === 4 || currentCase === "right" && currentStep >= 4;
  document.getElementById("stepCallout").innerHTML = critical ? `<div class="callout critical">${esc(note().critical)}</div>` : "";
}

function svgEl(tag, attrs = {}, text = "") {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, String(v)));
  if (text) el.textContent = text;
  return el;
}

function renderChart() {
  const svg = document.getElementById("chart");
  svg.replaceChildren();
  const r = rawCase();
  const n = note();
  const segs = r.segments;
  const W = 1100, H = 385, pad = { l: 60, r: 24, t: 25, b: 45 };
  const prices = segs.flatMap(s => [Number(s.p1), Number(s.p2), Number(s.low), Number(s.high)]);
  if (currentCase === "left") prices.push(4095.5, 4133.62, 4041.22, 4086.07);
  else prices.push(4053.92, 4089.4, 4071.46, 4079.52);
  const lo = Math.min(...prices), hi = Math.max(...prices), span = Math.max(hi - lo, 1);
  const y = p => pad.t + (hi + span * .05 - Number(p)) / (span * 1.1) * (H - pad.t - pad.b);
  const x = off => pad.l + (Number(off) / segs.length) * (W - pad.l - pad.r);
  const offOf = g => globalIdx(segByGlobal(g)) - Number(r.relative_offset_zero_global);
  const baseMin = lo - span * .05, baseMax = hi + span * .05;
  const yFor = p => pad.t + (baseMax - Number(p)) / (baseMax - baseMin) * (H - pad.t - pad.b);
  const defs = svgEl("defs");
  const arrow = svgEl("marker", { id: "arrow", viewBox: "0 0 10 10", refX: 8, refY: 5, markerWidth: 5, markerHeight: 5, orient: "auto-start-reverse" });
  arrow.appendChild(svgEl("path", { d: "M 0 0 L 10 5 L 0 10 z", fill: "#ff6565" }));
  defs.appendChild(arrow);
  const pattern = svgEl("pattern", { id: "bridgePattern", width: 8, height: 8, patternUnits: "userSpaceOnUse", patternTransform: "rotate(30)" });
  pattern.appendChild(svgEl("line", { x1: 0, y1: 0, x2: 0, y2: 8, stroke: "#ffc857", "stroke-width": 2, opacity: .5 }));
  defs.appendChild(pattern);
  svg.appendChild(defs);
  for (let i = 0; i < 5; i++) {
    const value = baseMin + (baseMax - baseMin) * i / 4;
    svg.appendChild(svgEl("line", { x1: pad.l, y1: yFor(value), x2: W - pad.r, y2: yFor(value), class: "grid-line" }));
    svg.appendChild(svgEl("text", { x: 6, y: yFor(value) + 4, class: "axis-label" }, money(value)));
  }
  const drawBox = (start, end, bounds, cls, label, labelY = null) => {
    const x0 = x(offOf(start)) - 5, x1 = x(offOf(end) + 1) + 5;
    const y0 = yFor(bounds[1]), y1 = yFor(bounds[0]);
    svg.appendChild(svgEl("rect", { x: x0, y: y0, width: Math.max(x1 - x0, 12), height: Math.max(y1 - y0, 4), class: cls, rx: 4 }));
    if (label) svg.appendChild(svgEl("text", { x: x0 + 5, y: labelY ?? Math.max(y0 - 5, 14), class: "zone-label" }, label));
  };
  const showRole = currentStep >= 2;
  if (showRole) {
    const c = rawCase().role_payload.centers?.[0];
    if (c) {
      const start = globalIdx(segs[Number(c.core_relative_offsets?.[0] ?? c.member_relative_offsets[0])]);
      const end = globalIdx(segs[Number(c.member_relative_offsets?.at(-1))]);
      drawBox(start, end, c.fixed_zd_zg, "zone-fixed", `V2 fixed ZD/ZG ${money(c.zd)}/${money(c.zg)}`);
      drawBox(start, end, c.member_dd_gg, "zone-ddgg", `selected DD/GG ${money(c.dd)}/${money(c.gg)}`, yFor(c.member_dd_gg[1]) + 15);
    }
  }
  if (currentCase === "left" && currentStep >= 1) {
    if (currentStep >= 3) for (const c of n.earlyCenters) drawBox(c.start, c.end, c.ddgg, "zone-early", `${c.label} DD/GG ${money(c.ddgg[0])}/${money(c.ddgg[1])}`);
    if (currentStep >= 2 && n.lowerCenter) drawBox(n.lowerCenter.start, n.lowerCenter.end, n.lowerCenter.ddgg, "zone-ddgg", `${n.lowerCenter.label} DD/GG`, yFor(n.lowerCenter.ddgg[1]) + 14);
    if (currentStep === 1) drawBox(n.selected.core[0], n.selected.core[2], n.selected.fixed, "zone-target", `待评分候选核心 ${n.selected.core[0]}–${n.selected.core[2]} ZD/ZG`, yFor(n.selected.fixed[1]) - 5);
  }
  if (currentCase === "right" && currentStep >= 1) {
    if (currentStep >= 4) drawBox(n.targetCenter.start, n.targetCenter.end, n.targetCenter.fixed, "zone-target", `目标原核 ZD/ZG ${money(n.targetCenter.fixed[0])}/${money(n.targetCenter.fixed[1])}`, yFor(n.targetCenter.fixed[1]) - 5);
    if (currentStep === 1) drawBox(n.selected.core[0], n.selected.core[2], n.selected.fixed, "zone-target", `待评分候选核心 ${n.selected.core[0]}–${n.selected.core[2]} ZD/ZG`, yFor(n.selected.fixed[1]) + 15);
  }
  if (currentCase === "left" && currentStep >= 1) {
    const bx0 = x(offOf(n.bridge.start)) - 3, bx1 = x(offOf(n.bridge.end) + 1) + 3;
    svg.appendChild(svgEl("rect", { x: bx0, y: pad.t, width: bx1 - bx0, height: H - pad.t - pad.b, class: "bridge-zone", fill: "url(#bridgePattern)", rx: 3 }));
    svg.appendChild(svgEl("text", { x: bx0 + 4, y: pad.t + 14, class: "zone-label" }, "桥预留"));
  }
  const roleMap = new Map((r.role_payload.segment_roles || []).map(v => [Number(v.relative_offset), v]));
  for (let i = 0; i < segs.length; i++) {
    const s = segs[i], g = globalIdx(s), role = roleMap.get(i)?.role || "";
    let cls = "seg-line";
    if (currentStep >= 2 && role.includes("center")) cls += " member";
    if (currentStep >= 2 && role === "connector") cls += " connector";
    if (currentStep >= 2 && role === "leave") cls += " leave";
    if (currentCase === "left" && currentStep >= 1 && g >= n.bridge.start && g <= n.bridge.end) cls = "seg-line bridge";
    if (currentCase === "left" && currentStep >= 4 && n.trueNine.includes(g)) cls = "seg-line violation";
    if (currentCase === "right" && currentStep >= 4 && (g === n.thirdSell.leave || g === n.thirdSell.rebound)) cls = "seg-line third";
    if (currentStep === 0) cls = "seg-line";
    const line = svgEl("line", { x1: x(i), y1: yFor(s.p1), x2: x(i + 1), y2: yFor(s.p2), class: cls });
    const title = `local ${localIdx(s)} · global ${g} · ${s.direction || s.dir} · p1 ${money(s.p1)} → p2 ${money(s.p2)} · 原代码最终角色 ${role || "unassigned"}`;
    line.appendChild(svgEl("title", {}, title));
    svg.appendChild(line);
    svg.appendChild(svgEl("circle", { cx: x(i), cy: yFor(s.p1), r: 2.4, class: "point" }));
  }
  const last = segs.at(-1);
  svg.appendChild(svgEl("circle", { cx: x(segs.length), cy: yFor(last.p2), r: 2.4, class: "point" }));
  for (let i = 0; i < segs.length; i++) {
    const s = segs[i], g = globalIdx(s);
    if (i === 0 || i === segs.length - 1 || i % Math.max(1, Math.floor(segs.length / 6)) === 0) {
      svg.appendChild(svgEl("text", { x: x(i), y: H - 16, class: "axis-label", "text-anchor": "middle" }, String(g)));
    }
  }
  if (currentCase === "right" && currentStep >= 4) {
    const a = segByGlobal(n.thirdSell.leave), b = segByGlobal(n.thirdSell.rebound);
    svg.appendChild(svgEl("line", { x1: x(offOf(n.thirdSell.leave)), y1: yFor(a.p2), x2: x(offOf(n.thirdSell.rebound) + 1), y2: yFor(b.high), stroke: "#ff6565", "stroke-width": 1.8, "marker-end": "url(#arrow)" }));
    svg.appendChild(svgEl("text", { x: x(offOf(n.thirdSell.rebound) + 1) + 5, y: yFor(b.high) - 5, class: "zone-label" }, "三卖：反弹仍低于 ZD"));
  }
  document.getElementById("chartStepTitle").textContent = `STEP ${currentStep + 1} · ${STEP_NAMES[currentStep]}`;
  document.getElementById("chartTitle").textContent = `${n.label} · ${n.title}`;
  document.getElementById("chartSubtitle").textContent = currentStep === 5 ? "下方流程同时展示 34 段总览；当前局部图仍保留角色和价格证据。" : "颜色随步骤表示原流程如何逐步把证据排除或放行。";
  document.getElementById("chartBadges").innerHTML = `<span class="badge">local ${rangeText(r.local_range)}</span><span class="badge">global ${rangeText(r.global_range)}</span><span class="badge ${r.matches_original_report ? "good" : "bad"}">matches original report: ${r.matches_original_report}</span>`;
}

function renderDetail() {
  const r = rawCase(), n = note(), step = currentStep;
  let html = "";
  if (step === 2 || step === 3 || step === 4) {
    const candidates = r.role_payload.candidate_selection?.candidates || [];
    html += `<div class="panel-head"><div><div class="step-title">候选与角色证据</div><h3>原代码最终 V2 解析到底选了什么</h3><p>表格展示 trace 中的候选评分；绿色行是角色选择，红色行是候选级硬问题。</p></div></div><div class="panel-body"><table class="candidate-table"><thead><tr><th>相对 / 全局起点</th><th>延伸末端</th><th>成员数</th><th>独立中心数</th><th>硬问题</th><th>role score</th></tr></thead><tbody>`;
    for (const c of candidates) {
      const gs = globalIdx(r.segments[Number(c.relative_start)]), ge = globalIdx(r.segments[Number(c.extension_end)]);
      const selected = Number(c.relative_start) === Number(r.role_payload.candidate_selection?.selected_relative_start);
      html += `<tr class="${selected ? "selected" : ""} ${c.hard_structure_violations?.length ? "hard" : ""}"><td><span class="mono">rel ${c.relative_start} → global ${gs}</span></td><td>${ge} <span class="mono">(rel ${c.extension_end})</span></td><td>${c.max_member_extension_count}</td><td>${c.independent_center_count}</td><td>${c.hard_structure_violations?.length ? esc(c.hard_structure_violations.join(", ")) : "—"}</td><td>${c.role_order_score}</td></tr>`;
    }
    html += `</tbody></table><p class="evidence-note">selected_relative_start=${r.role_payload.candidate_selection?.selected_relative_start}; selected_protection_facts=${esc(JSON.stringify(r.role_payload.candidate_selection?.selected_protection_facts || {}))}</p></div>`;
  } else if (step === 5) {
    html += renderDPDetail();
  } else if (step === 6) {
    html += `<div class="panel-head"><div><div class="step-title">事后目标规则审计</div><h3>我此前误判的三处</h3><p>以下是此前回复的结论与证据核对错误。</p></div></div><div class="panel-body"><div class="facts"><article class="fact omission"><h4>1. 把程序自检通过当规则合法</h4><p>hard_check_return=[] 只代表当前 V9 gate 没有拒绝候选，不代表它满足用户已经确定的结构规则。</p></article><article class="fact omission"><h4>2. 未独立核对九成员 / 三卖</h4><p>左案没有独立把 5319/5320 计入第 8、9 成员；右案没有独立核对 5333/5334 的三卖价格关系。</p></article><article class="fact omission"><h4>3. 误称三卖需要新增</h4><p>V8 已有 center_third_bsp_in_interval 及对应 third_sell 规则；问题是 V9 L0 gate 没接入，不是从零新增概念。</p></article></div><div class="two-col"><div class="callout critical">${esc(n.critical)}</div><div class="callout">正确的交付口径：先把这些硬规则纳入候选合法性，再让 DP 在合法候选中最小化走势数。</div></div></div>`;
  } else {
    html += `<div class="panel-head"><div><div class="step-title">局部证据</div><h3>从源段进入候选图</h3></div></div><div class="panel-body"><p class="evidence-note">原始段、端点状态、walk 方向和报告匹配状态已经嵌入页面顶部和悬停图中。继续点击步骤可查看候选角色、桥边界和硬校验返回。</p></div>`;
  }
  document.getElementById("detailPanel").innerHTML = html;
}

function renderDPDetail() {
  const dp = TRACE.dp;
  const blocks = dp.red_inferred_six_blocks || [];
  let html = `<div class="panel-head"><div><div class="step-title">34 段全局 DP</div><h3>为什么 admitted 候选会得到两个长块</h3><p>局部图显示当前 case；下方并排展示代码 objective 与红线对照。第一级未覆盖原子相等，第二级 walk 数决定本次比较，端点项不决定此次选择。</p></div></div><div class="panel-body"><div class="summary-grid"><div class="metric"><small>代码 objective</small><strong class="mono">${JSON.stringify(dp.objective)}</strong></div><div class="metric"><small>红线 objective</small><strong class="mono">${JSON.stringify(dp.red_objective)}</strong></div><div class="metric"><small>第一级：未覆盖原子</small><strong>0 = 0</strong></div><div class="metric"><small>第二级：walk 数</small><strong>2 &lt; 6 → 代码胜出</strong></div><div class="metric"><small>第三级：端点惩罚</small><strong>0 vs 2，不决定</strong></div></div><div class="callout">DP 的词义是 <span class="mono">(residual, walk_count, endpoint_penalty)</span>：这次 residual 都为 0，真正把两案分开的，是代码 walk_count=2 小于红线 walk_count=6；endpoint_penalty 只在前两级相等后才有意义。</div><div class="chart-wrap" style="margin-top:12px"><svg id="dpOverview" viewBox="0 0 1100 145" role="img" aria-label="34 segment DP overview"></svg></div><table class="evidence-table" style="margin-top:12px"><thead><tr><th>截图推定块</th><th>代码当前 admission</th><th>端点状态</th><th>说明</th></tr></thead><tbody>`;
  for (const b of blocks) html += `<tr><td class="mono">${rangeText(b.global_range)}</td><td>${b.admitted_by_current_code ? "true" : "false"}</td><td>${esc(b.endpoint_status)}</td><td>penalty=${b.endpoint_penalty}；来源：${esc(dp.red_provenance)}</td></tr>`;
  html += `</tbody></table><p class="evidence-note">红色六块仅来自截图推断，并非用户逐块确认，也不是这里提交的修复分区。</p></div>`;
  setTimeout(renderDPOverview, 0);
  return html;
}

function renderDPOverview() {
  const svg = document.getElementById("dpOverview");
  if (!svg) return;
  svg.replaceChildren();
  const dp = TRACE.dp, start = dp.range_global[0], end = dp.range_global[1], W = 1100, H = 145, l = 45, r = 20;
  const x = g => l + (Number(g) - start) / (end - start + 1) * (W - l - r);
  svg.appendChild(svgEl("line", { x1: l, y1: 72, x2: W-r, y2: 72, stroke: "#526b84", "stroke-width": 2 }));
  for (let g=start; g<=end; g++) svg.appendChild(svgEl("circle", { cx: x(g), cy: 72, r: 2.4, fill: "#c9d7e4" }));
  const drawRange = (rg, y, cls, label) => { const x0=x(rg[0]), x1=x(rg[1]+1); svg.appendChild(svgEl("rect", { x:x0, y:y-12, width:x1-x0, height:24, rx:5, class: cls })); svg.appendChild(svgEl("text", { x:x0+4,y:y-17,class:"axis-label" }, label)); };
  for (const e of dp.selected_global_edges) drawRange(e, 72, "zone-fixed", `代码 ${e[0]}–${e[1]}`);
  for (const b of dp.red_inferred_six_blocks) drawRange(b.global_range, 122, "zone-early", `截图 ${b.global_range[0]}–${b.global_range[1]}`);
  svg.appendChild(svgEl("text", { x: 5, y: 77, class: "axis-label" }, "DP"));
  svg.appendChild(svgEl("text", { x: 5, y: 127, class: "axis-label" }, "红线"));
}

function relevantTrace() {
  const r = rawCase();
  const calls = r.trace_calls_unique || [];
  const names = currentCase === "left" ? {
    0: [],
    1: ["paired_extension_end"],
    2: ["_candidate_center_facts"],
    3: ["_later_role_explanation_absorbs_conflict"],
    4: [],
    5: [],
    6: []
  } : {
    0: [],
    1: ["paired_extension_end"],
    2: ["_candidate_center_facts"],
    3: [],
    4: [],
    5: [],
    6: []
  };
  const wanted = names[currentStep] || [];
  const found = calls.filter(c => wanted.includes(c.function));
  const payload = { trace_call_count: r.trace_call_count, unique_calls: found.length ? found : "本步骤对应的返回值在 role_payload / hard_check_return 中，未重复打印全部调用。", hard_check_return: r.hard_check_return, selected_candidate: r.role_payload.candidate_selection?.selected_relative_start ?? null };
  if (currentStep === 3 && currentCase === "left") payload.absorption = calls.filter(c => c.function === "_later_role_explanation_absorbs_conflict");
  if (currentStep === 5) payload.dp = TRACE.dp;
  if (currentStep === 6) payload.independent_rule_evidence = TRACE.hard_rule_evidence;
  return payload;
}

function renderTrace() {
  const r = rawCase();
  const payload = relevantTrace();
  document.getElementById("tracePanel").innerHTML = `<div class="panel-head"><div><div class="step-title">trace 摘要</div><h3>本步骤对应的真实返回值</h3><p>trace 是对未修复生产代码的回放；这里仅展开与当前步骤有关的少量字段。</p></div></div><div class="panel-body"><div class="badges"><span class="badge">unique calls ${r.trace_calls_unique.length}</span><span class="badge">raw calls ${r.trace_call_count}</span><span class="badge ${r.hard_check_return.length ? "bad" : "good"}">hard_check ${JSON.stringify(r.hard_check_return)}</span></div><details style="margin-top:10px"><summary>展开当前步骤 trace JSON</summary><div class="details-body"><pre>${esc(JSON.stringify(payload, null, 2))}</pre></div></details><details style="margin-top:8px"><summary>展开原代码最终角色 payload 摘要</summary><div class="details-body"><pre>${esc(JSON.stringify({valid:r.role_payload.valid, segment_count:r.role_payload.segment_count, segment_roles:r.role_payload.segment_roles, centers:r.role_payload.centers, protected_structure_violations:r.role_payload.protected_structure_violations, candidate_selection:r.role_payload.candidate_selection}, null, 2))}</pre></div></details></div>`;
}

function renderSources() {
  const idsByStep = [
    ["candidate_gate"],
    ["bridge", "candidate_gate"],
    ["score", "candidate_gate"],
    [currentCase === "right" ? "v8_third_sell" : "absorb", "hard_check"],
    ["hard_check", ...(currentCase === "right" ? ["v8_third_sell"] : [])],
    ["dp"],
    [currentCase === "right" ? "v8_third_sell" : "hard_check"]
  ];
  const ids = [...new Set([...(idsByStep[currentStep] || []), "candidate_gate", "bridge", "score", "absorb", "hard_check", "v8_third_sell", "dp"])];
  const snippetById = new Map((TRACE.code_snippets || []).map(s => [s.id, s]));
  const snippets = ids.map(id => snippetById.get(id)).filter(Boolean);
  document.getElementById("sourcePanel").innerHTML = `<div class="panel-head"><div><div class="step-title">源码对照</div><h3>函数和行号（可折叠）</h3><p>当前步骤相关函数默认排在前面；其余保留为可展开的上下文。</p></div></div><div class="panel-body"><div class="trace-list">${snippets.map((s, i) => `<details ${i === 0 ? "open" : ""}><summary><span class="mono">${esc(s.id)}</span> · ${esc(s.path)} · L${s.start_line}–${s.end_line}</summary><div class="details-body"><pre>${esc(s.text)}</pre></div></details>`).join("")}</div></div>`;
}

function render() {
  renderSummary(); renderStepList(); renderFacts(); renderChart(); renderDetail(); renderTrace(); renderSources();
  document.querySelectorAll(".case-btn").forEach(btn => btn.classList.toggle("active", btn.dataset.case === currentCase));
}

document.querySelectorAll(".case-btn").forEach(btn => btn.addEventListener("click", () => { currentCase = btn.dataset.case; currentStep = 0; render(); }));
document.getElementById("prevBtn").addEventListener("click", () => { if (currentStep > 0) { currentStep--; render(); } });
document.getElementById("nextBtn").addEventListener("click", () => { if (currentStep < STEP_NAMES.length - 1) { currentStep++; render(); } });
render();
</script>
</body>
</html>
'''


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the self-contained wrong admission flow HTML.")
    parser.add_argument("--trace", type=Path, default=DEFAULT_TRACE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    trace_path = args.trace if args.trace.is_absolute() else ROOT / args.trace
    output_path = args.output if args.output.is_absolute() else ROOT / args.output
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    payload = json.dumps(trace, ensure_ascii=False, separators=(",", ":"))
    html = HTML_TEMPLATE.replace("__TRACE_JSON__", payload)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")
    print(f"wrote {output_path} ({output_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
