"""Assemble a self-contained viewer from the frozen offline chart assets."""
from __future__ import annotations

import base64
import gzip
import hashlib
import html
from html.parser import HTMLParser
import json
from pathlib import Path

from geometry import require


HERE = Path(__file__).resolve().parent
ASSET_SHA256 = {
    "gc7000/results_viewer_core.js": "7781238efb372c8b3764973f419775aa9968333fa4a9cc920fa9a2aee208c6b8",
    "gc7000/results_viewer_app.js": "5407c62c7cfeab51eb099d9afb84e4e7c88600083b31b3a1cf464678d4f57951",
    "results_browser.template.html": "cf8d9f6aeaeaa6733489bcfdd07a1897965f9cde95b4050aa52698668f58624e",
    "vendor/pako_inflate.min.js": "2ca27e9a8dae569cdeac42752ed1aed1afeff7f19282d3cc12c0aaa54a08bc04",
    "vendor/PAKO-LICENSE.txt": "86017d38f6c7f25ab0b8b01a326f6361ddf321c89c3a5623ca11abbc20c3ec6c",
}
RECEIPT_UI = r'''
  function bindReceipt(dataset) {
    const receipt = document.getElementById("source-receipt");
    receipt.replaceChildren();
    const prov = dataset.provenance, run = dataset.currentRun;
    const historical = run.acceptanceCategory === "historical_preview";
    const labels = {
      strict_business_equal: "严格全量业务字段比较一致",
      strict_comparison_failed: "严格全量业务字段比较未通过",
      diagnostic_business_equal: "历史诊断比较业务字段一致；旧交付检查误报",
      comparison_pending: "全量字段比较待核验",
      comparison_unbound: "全量字段比较证据待核对",
    };
    const rows = [
      ["验收", historical ? `历史结果保存核验通过（${prov.savedVerifierChecks} 项）` : `本机独立核验通过（${prov.savedVerifierChecks} 项）`],
      ["基线比较", labels[prov.comparison.status]],
      ["代码指纹", prov.sourceRevision],
      ["结果指纹", prov.bundleRevision],
      ["输入指纹", prov.inputFileSha256],
      ["运行配置", historical ? prov.runtimeProfile.profileId : `${prov.runtimeProfile.profileId} · ${prov.runtimeProfile.profileSha256}`],
      ["核心分析", `${run.coreBuildSeconds} 秒`],
      ["原运行摘要总计", `${run.totalSeconds} 秒`],
      ["横坐标", "按 L0 来源编号排列，五级共享价格轴"],
      ["生成中", "虚线显示本级保存的生成范围端点，原始来源可点击查看"],
      ["L4", "仅显示终端正式投影"],
    ];
    if (!historical) rows.splice(8, 0,
      ["完整进程", `${run.processWallSeconds} 秒 · CPU ${run.processCpuSeconds} 秒 · 峰值工作集 ${numberText(run.processPeakWorkingSetBytes / (1024 ** 2))} MiB`]);
    for (const [key, value] of rows) receipt.append(htmlElement("dt", "", key), htmlElement("dd", "", value));
  }
'''.replace(r"`", chr(96)).replace(r"$", "$").lstrip("\n")
SUMMARY_UI = r'''    const historical = run.acceptanceCategory === "historical_preview";
    const timing = historical ? `历史核心分析 ${durationText(run.coreBuildSeconds)} · 原运行摘要 ${durationText(run.totalSeconds)}`
      : `核心分析 ${durationText(run.coreBuildSeconds)} · 完整进程 ${durationText(run.processWallSeconds)}`;
    const acceptance = historical ? "历史预览" : "本机保存结果独立核验通过";
    document.getElementById("dataset-summary").textContent = `${timing} · 正式线段 ${counts} · ${acceptance}`;
    document.getElementById("dataset-summary").title = historical ? "历史默认 GC 的运行摘要" :
      `核心分析 ${run.coreBuildSeconds} 秒；原运行摘要 ${run.totalSeconds} 秒；完整进程 ${run.processWallSeconds} 秒。`;
'''.replace(r"`", chr(96)).replace(r"$", "$")


def once(text, marker, replacement):
    require(text.count(marker) == 1, f"Viewer marker mismatch: {marker}")
    return text.replace(marker, replacement, 1)


def replace_block(text, start, end, replacement):
    left = text.index(start)
    right = text.index(end, left)
    return text[:left] + replacement + text[right:]


def asset_text(root, name):
    content = (root / name).read_bytes()
    require(hashlib.sha256(content).hexdigest() == ASSET_SHA256[name], f"Frozen viewer asset differs: {name}")
    return content.decode("utf-8").replace("\r\n", "\n")


def statuses(report):
    title = f"本机独立核验 {report['acceptedCount']}/{report['expectedCount']} 个品种"
    if report["mode"] == "historical_preview":
        return '<p class="batch-status" id="batch-status">历史预览 · 恒生科技指数 · P9 默认 GC</p>'
    rows = []
    for row in report["symbols"]:
        count = f"{row['sourceCount']:,}"
        counts = row.get("currentRun", {}).get("formalLevelCounts")
        level_counts = "/".join(str(counts[level]) for level in ("L0", "L1", "L2", "L3", "L4")) if counts else "—"
        rows.append(
            f"<tr><th scope=\"row\">{html.escape(row['symbol'])}</th><td>{count}</td>"
            f"<td>{html.escape(row['label'])}</td><td>{level_counts}</td></tr>"
        )
    state = " open" if report["acceptedCount"] == 0 else ""
    return (
        f'<p class="batch-status" id="batch-status">{title}</p>'
        f'<details id="batch-status-table"{state}><summary>各品种状态</summary><div class="status-table"><table>'
        '<thead><tr><th scope="col">品种</th><th scope="col">完整来源</th><th scope="col">状态</th>'
        '<th scope="col">正式 L0–L4</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div></details>"
    )


def embed(datasets):
    index, payloads = [], []
    for position, dataset in enumerate(datasets):
        raw = (json.dumps(dataset, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
        compressed = gzip.compress(raw, compresslevel=9, mtime=0)
        require(gzip.decompress(compressed) == raw, "Geometry compression mismatch")
        metadata = {
            "id": f"verified-dataset-{position}",
            **{key: dataset[key] for key in ("key", "symbol", "sourceCount", "datasetRevision")},
            "runtimeProfileSha256": dataset["provenance"]["runtimeProfile"]["profileSha256"],
            "encoding": "gzip-base64", "compressedBytes": len(compressed), "uncompressedBytes": len(raw),
            "uncompressedSha256": hashlib.sha256(raw).hexdigest(),
        }
        index.append(metadata)
        payloads.append(
            f'<script type="application/octet-stream" id="{metadata["id"]}">'
            f'{base64.b64encode(compressed).decode("ascii")}</script>'
        )
    return json.dumps(index, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c"), "\n".join(payloads)


class HTMLCheck(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.labels = []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        require(not any(key in attrs for key in ("href", "src", "srcset")), "Viewer has an external resource")
        if "id" in attrs:
            require(attrs["id"] not in self.ids, "Duplicate HTML ID")
            self.ids.add(attrs["id"])
        if tag == "label":
            self.labels.append(attrs["for"])


def render(handoff, datasets, report):
    root = handoff / "visualization"
    template = asset_text(root, "results_browser.template.html")
    title = "恒生科技 L0–L4 历史划分预览" if report["mode"] == "historical_preview" else "V66 L0–L4 离线划分"
    template = template.replace("全品种 L0–L4 结果浏览器", title)
    template = once(template, 'system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif',
                    '"Times New Roman","KaiTi","STKaiti",serif')
    template = once(template, "  </style>", '''    .batch-status { margin-bottom: 4px; color: var(--muted); }
    #batch-status-table { margin: 6px 0 12px; }
    .status-table { overflow-x: auto; margin: 8px 0; }
    .status-table table { width: 100%; border-collapse: collapse; text-align: left; }
    .status-table th, .status-table td { padding: 6px 8px; border-bottom: 1px solid var(--line); white-space: nowrap; }
  </style>''')
    template = once(template, '  <p class="muted small" id="dataset-heading"></p>',
                    f'  {statuses(report)}\n  <p class="muted small" id="dataset-heading"></p>')
    if datasets:
        core = asset_text(root, "gc7000/results_viewer_core.js")
        gate = (HERE / "viewer_gate.js").read_text(encoding="utf-8-sig")
        core = replace_block(core, "  function validate(dataset,", "  function createDatasetSelector(", gate + "\n")
        app = asset_text(root, "gc7000/results_viewer_app.js")
        app = replace_block(app, "  function bindReceipt(", "  async function setDataset(", RECEIPT_UI)
        app = replace_block(app, '    document.getElementById("dataset-summary").textContent = `全量核心分析'.replace(r"`", chr(96)),
                            "    sourceControl.max", SUMMARY_UI)
        license_text = asset_text(root, "vendor/PAKO-LICENSE.txt")
        inflater = f"/*!\n{license_text}\n*/\n" + asset_text(root, "vendor/pako_inflate.min.js")
    else:
        template = once(template, "正在解压当前品种…", "本批还没有可绘图的独立核验结果。")
        template = replace_block(template, '  <div class="toolbar">', '  <p id="viewer-error"', "")
        core = app = inflater = ""
    index, payloads = embed(datasets)
    for marker, value in {
        "__VERIFIED_DATASET_INDEX_JSON__": index,
        "__VERIFIED_DATASET_SCRIPTS__": payloads,
        "__BUNDLED_INFLATER_JS__": inflater,
        "__RESULTS_VIEWER_CORE_JS__": core,
        "__RESULTS_VIEWER_APP_JS__": app,
    }.items():
        template = once(template, marker, value)
    validator = HTMLCheck()
    validator.feed(template)
    require(all(target in validator.ids for target in validator.labels), "Unbound control label")
    return template, {"passed": True, "offline": True, "embeddedCount": len(datasets),
                      "frozenAssets": ASSET_SHA256, "oneDatasetDecodedAtOnce": True}
