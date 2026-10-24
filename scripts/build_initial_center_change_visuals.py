"""Render actual v2/v3 first-center role evidence, without running classification."""
from __future__ import annotations

import hashlib
import json
import math

from PIL import Image, ImageDraw

from build_rule_change_visuals import (
    ROOT, OLD, BG, INK, MUTED, BLUE, GREEN, ORANGE, GRID,
    arrow, dashed, paragraph, read, text,
)

BASE = ROOT / "var/ver9_initial_center_baseline"
AFTER = ROOT / "var/ver9_initial_center_1000"
OUT = ROOT / "var/ver9_initial_center_visuals"
EXT = "#399384"


def case(data, interval=(5326, 5340)):
    return next(c for c in data["cases"] if c["global_range"] == list(interval))


def first_facts(c):
    p = c["role_payload"]
    center = p["centers"][0]
    origin = c["global_range"][0]
    offsets = center["core_relative_offsets"]
    return {
        "core": [origin + offsets[0], origin + offsets[-1]],
        "entry_count": offsets[0],
        "member_count": center["member_count"],
        "zd": center["zd"], "zg": center["zg"],
    }


def framework(before, after):
    im = Image.new("RGB", (1900, 1370), BG)
    d = ImageDraw.Draw(im)
    text(d, (65, 35), "本次改动｜04c：先确定最早中枢，再得到起始结构", 44)
    text(d, (65, 105), "蓝色为本次修改；灰色沿用既有规则；橙色为下一步尚未处理的位置。", 27, MUTED)
    nodes = [
        ("01", "输入 L0 seg", "规范化、确认状态与连续性校验"),
        ("02", "固定候选起点，枚举完整范围", "端点 profile 不变"),
        ("03", "九成员快捷拒绝", "门槛与索引不变；验证快慢等价"),
        ("04", "中枢角色解释", "本次只改 04c 的初始核心选择"),
        ("05", "硬校验 → 合法候选图", "保留九成员、DD/GG 等保护"),
        ("06", "精确 DP 选择分区", "先完整覆盖，再最少走势"),
        ("07", "选中走势同规则复核", "使用相同的 V9 初始核心规则"),
        ("08", "L1+ 递归与交付", "高层级继续沿用 legacy 规则"),
    ]
    for i, (num, label, note) in enumerate(nodes):
        y = 194 + i * 123
        changed = num == "04"
        d.rounded_rectangle((65, y, 755, y + 96), radius=11,
                            fill="#e4effa" if changed else "#ffffff",
                            outline=BLUE if changed else GRID, width=3 if changed else 2)
        text(d, (87, y + 18), num, 32, BLUE if changed else MUTED)
        text(d, (153, y + 18), label, 29, BLUE if changed else INK)
        text(d, (153, y + 60), note, 23, MUTED)
        if i < 7:
            arrow(d, (410, y + 101), (410, y + 119), MUTED, 3)
    text(d, (850, 194), "04 内部：资格与保护保留，改变首核选择", 32)
    rows = [
        ("04a", "三段核心资格", "反向三段 + 公共交集；沿用原口径"),
        ("04b", "成员与桥接解释", "本次不调整配对延伸与桥接成员"),
        ("04c", "按时间选择最早合格核心", "不再用评分或保护分支改写初始身份"),
        ("04d", "DD/GG 冲突保护", "发现违规仍拒绝，不靠换初始核消除证据"),
    ]
    for i, (num, title, note) in enumerate(rows):
        y = 257 + i * 111
        active = num == "04c"
        d.rounded_rectangle((850, y, 1835, y + 90), radius=9,
                            fill="#deebfa" if active else "#edf1f5")
        text(d, (875, y + 16), num, 27, BLUE if active else MUTED)
        text(d, (965, y + 13), title, 29, BLUE if active else INK)
        text(d, (965, y + 53), note, 24, MUTED)
        if i < 3:
            arrow(d, (1320, y + 94), (1320, y + 107), MUTED, 2)
    arrow(d, (760, 609), (834, 524), BLUE, 4)
    text(d, (850, 735), "起始结构长度由结果反推", 33, BLUE)
    paragraph(d, (850, 789), "逐个检查符合方向的三段窗口，包含跨界窗口。\n第一次形成有效核心后，它之前的连续 seg 才是起始结构。\n允许 1、3、5、7……段，不给前缀设固定长度上限。", 985, 27)
    bf, af = first_facts(before), first_facts(after)
    text(d, (850, 959), "同一候选 5326–5340 的实际变化", 29)
    text(d, (850, 1012), f"修改前：起始 {bf['entry_count']} seg，核心 {bf['core'][0]}–{bf['core'][1]}", 28, MUTED)
    text(d, (850, 1058), f"修改后：起始 {af['entry_count']} seg，核心 {af['core'][0]}–{af['core'][1]}", 28, GREEN)
    d.rounded_rectangle((850, 1120, 1835, 1210), radius=9, fill="#fff0da")
    text(d, (872, 1138), "尚未处理：成员生命周期的后续调整、三买卖点准入。", 26, ORANGE)
    text(d, (872, 1176), "本次没有把整个 V2 改成逐段在线状态机。", 25, ORANGE)
    text(d, (65, 1262), "范围：固定候选起点与原始 seg 时，最早核心身份不因后续评分改变；全局分区仍允许快照重算。", 25, MUTED)
    text(d, (65, 1310), "两版角色来自实际解析；原有 DD/GG 修复保留。图中节点编号与上次框架一致。", 24, MUTED)
    im.save(OUT / "01-framework-initial-center.png")


def roles_plot(source_rows, before, after, old_summary, new_summary):
    im = Image.new("RGB", (1900, 1500), BG)
    d = ImageDraw.Draw(im)
    text(d, (65, 35), "实际前后对比｜起始结构与初始核心的归属改变", 44)
    text(d, (65, 105), "蓝色＝起始结构　深绿＝初始核心　浅绿＝其延伸成员　灰色＝其他角色", 27, MUTED)
    text(d, (65, 154), "同一候选范围 5326–5340，放大显示前 9 个 seg；两图原始价格、横纵坐标完全相同。", 26, MUTED)
    focus = [r for r in source_rows if 5326 <= r["source_global_idx"] <= 5334]
    x = lambda n: 135 + (n - 5325) / 9 * (1828 - 135)
    low = math.floor(min(r["low"] for r in focus) / 10) * 10 - 10
    high = math.ceil(max(r["high"] for r in focus) / 10) * 10
    if high <= low:
        raise ValueError("Invalid chart price domain")
    for panel, (c, label) in enumerate(((before, "修改前"), (after, "修改后"))):
        f = first_facts(c)
        base = 227 + panel * 520
        text(d, (65, base), f"{label}：起始 {f['entry_count']} seg；初始核心 {f['core'][0]}–{f['core'][1]}", 34, MUTED if panel == 0 else GREEN)
        top, bottom = base + 70, base + 358
        y = lambda p: bottom - (p - low) / (high - low) * (bottom - top)
        d.rectangle((135, top, 1828, bottom), fill="#ffffff")
        for p in range(int(low), int(high) + 1, 20):
            d.line((135, y(p), 1828, y(p)), fill=GRID, width=1)
            text(d, (119, y(p) - 11), str(p), 23, MUTED, "right")
        for idx in range(5325, 5335):
            d.line((x(idx), top, x(idx), bottom), fill="#edf1f5", width=1)
        d.rectangle((x(f["core"][0] - 1), y(f["zg"]), x(f["core"][1]), y(f["zd"])),
                    fill="#dfefe7", outline=GREEN, width=3)
        dashed(d, (x(f["core"][0] - 1), top), (x(f["core"][0] - 1), bottom), BLUE, 2)
        roles = {c["global_range"][0] + r["relative_offset"]: r for r in c["role_payload"]["segment_roles"]}
        descriptions = {
            "entry": ("起始", BLUE), "core": ("初始核心", GREEN),
            "extension": ("延伸成员", EXT), "other": ("其他", MUTED),
        }
        groups = []
        for r in focus:
            idx = r["source_global_idx"]
            role = roles[idx]
            category = ("entry" if idx < f["core"][0] else
                        "core" if role["role"] == "center_member" and role["center_id"] == 0 else
                        "extension" if role["role"] == "center_extension" and role["center_id"] == 0 else "other")
            color = descriptions[category][1]
            d.line((x(idx - 1), y(r["p1"]), x(idx), y(r["p2"])), fill=color, width=6)
            d.ellipse((x(idx) - 4, y(r["p2"]) - 4, x(idx) + 4, y(r["p2"]) + 4), fill=color)
            text(d, (x(idx - 0.5), bottom + 15), str(idx), 25, color, "center")
            if groups and groups[-1][2] == category:
                groups[-1][1] = idx
            else:
                groups.append([idx, idx, category])
        for a, b, category in groups:
            label_text, color = descriptions[category]
            by = bottom + 55
            d.rounded_rectangle((x(a - 1) + 3, by, x(b) - 3, by + 68), radius=5, fill=color)
            cx = (x(a - 1) + x(b)) / 2
            text(d, (cx, by + 9), label_text, 23, "#ffffff", "center")
            text(d, (cx, by + 39), str(a) if a == b else f"{a}–{b}", 24, "#ffffff", "center")
        text(d, (148, top - 29), f"固定 ZD / ZG：{f['zd']:.2f}–{f['zg']:.2f}　初始中枢成员：{f['member_count']}", 24, MUTED)

    bf, af = first_facts(before), first_facts(after)
    text(d, (65, 1264), f"本例：核心起点 {bf['core'][0]} → {af['core'][0]}；起始结构 {bf['entry_count']} → {af['entry_count']} seg。", 31, GREEN)
    old_count = old_summary["unit_type_counts"].get("walk", 0)
    new_count = new_summary["unit_type_counts"].get("walk", 0)
    text(d, (65, 1321), f"同一 1000 seg 的完整重算：L0 走势 {old_count} → {new_count}。这不是以走势数量增减作为正确性标准。", 27, MUTED)
    text(d, (65, 1372), "本图比较固定候选的真实角色解析；候选是否进入最终分区，仍由硬检查与 DP 决定。三买卖点尚未接入。", 24, MUTED)
    text(d, (65, 1420), "输入哈希一致；原始编号 = 窗口编号 + 4727。角色范围由解析结果读取，不是手工指定切口。", 24, MUTED)
    text(d, (65, 1460), f"旧指纹：{old_summary['algorithm_revision'][:26]}…　新指纹：{new_summary['algorithm_revision'][:26]}…", 21, MUTED)
    im.save(OUT / "02-initial-center-before-after.png")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    source_path = OLD / "input_l0.json"
    source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
    before = read(BASE / "target_roles.json")
    after = read(AFTER / "target_roles.json")
    old_summary = read(ROOT / "var/ver9_center_fix_1000/summary.json")
    new_summary = read(AFTER / "summary.json")
    for document in (before, after):
        if document["source_sha256"] != source_hash:
            raise ValueError("Role evidence input hash mismatch")
    for document in (old_summary, new_summary):
        if document["source_file_sha256"] != source_hash:
            raise ValueError("Partition evidence input hash mismatch")
    bc, ac = case(before), case(after)
    framework(bc, ac)
    roles_plot(read(source_path)["segments"], bc, ac, old_summary, new_summary)
    evidence = {
        "source_sha256": source_hash,
        "before_roles": str(BASE / "target_roles.json"), "after_roles": str(AFTER / "target_roles.json"),
        "before_version": before["rule_version"], "after_version": after["rule_version"],
        "before_first_center": first_facts(bc), "after_first_center": first_facts(ac),
        "scope": "Fixed candidate 5326-5340, V9 initial-core selection only",
        "three_bsp_implemented": False,
    }
    (OUT / "evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(evidence, ensure_ascii=False))


if __name__ == "__main__":
    main()
