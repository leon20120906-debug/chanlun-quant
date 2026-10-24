"""Render the archived DD/GG repair as reproducible, offline comparison images."""
from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OLD = ROOT / "var/ver9_recent_1000_l0_l1"
NEW = ROOT / "var/ver9_center_fix_1000"
OUT = ROOT / "var/ver9_rule_change_visuals"
FONT_CN = Path("C:/Windows/Fonts/simkai.ttf")
FONT_EN = Path("C:/Windows/Fonts/times.ttf")
BG, INK, MUTED = "#f6f8fb", "#142b42", "#526779"
BLUE, GREEN, RED, ORANGE = "#2469a0", "#087d67", "#bb493f", "#a76612"
GRID = "#dce3ea"


@lru_cache(maxsize=80)
def font(size, latin):
    return ImageFont.truetype(str(FONT_EN if latin else FONT_CN), size)


def runs(value):
    return re.findall(r"[\x00-\x7f]+|[^\x00-\x7f]+", str(value))


def width(value, size):
    return sum(font(size, chunk.isascii()).getlength(chunk) for chunk in runs(value))


def text(draw, xy, value, size=27, color=INK, anchor="left"):
    x, y = xy
    if anchor == "center":
        x -= width(value, size) / 2
    elif anchor == "right":
        x -= width(value, size)
    for chunk in runs(value):
        ft = font(size, chunk.isascii())
        draw.text((x, y), chunk, font=ft, fill=color, anchor="lt")
        x += ft.getlength(chunk)


def paragraph(draw, xy, value, max_width, size=27, color=INK, leading=1.45):
    x, y = xy
    line = ""
    for ch in str(value):
        if ch == "\n" or (line and width(line + ch, size) > max_width):
            text(draw, (x, y), line, size, color)
            y += size * leading
            line = "" if ch == "\n" else ch
        else:
            line += ch
    if line:
        text(draw, (x, y), line, size, color)
        y += size * leading
    return y


def arrow(draw, a, b, color=MUTED, thickness=4):
    import math
    draw.line((a, b), fill=color, width=thickness)
    angle = math.atan2(b[1] - a[1], b[0] - a[0])
    wings = [
        (b[0] - 15 * math.cos(angle + delta), b[1] - 15 * math.sin(angle + delta))
        for delta in (-0.45, 0.45)
    ]
    draw.polygon([b, *wings], fill=color)


def dashed(draw, a, b, color=MUTED, thickness=2, dash=9):
    import math
    length = math.dist(a, b)
    for offset in range(0, int(length), dash * 2):
        t1, t2 = offset / length, min(offset + dash, length) / length
        draw.line(((a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1),
                   (a[0] + (b[0] - a[0]) * t2, a[1] + (b[1] - a[1]) * t2)),
                  fill=color, width=thickness)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def framework():
    im = Image.new("RGB", (1900, 1510), BG)
    d = ImageDraw.Draw(im)
    text(d, (65, 38), "改动定位｜整个分析框架中的哪一处变了", 47)
    text(d, (67, 108), "本次修复：V9 根 L0 的 DD/GG 冲突撤销条件", 30, BLUE)
    text(d, (67, 159), "蓝色＝本次改动　灰色＝原有步骤　橙色＝仍待解决", 25, MUTED)

    nodes = [
        ("01", "原始 L0 seg 输入", "顺序、方向、价格与确认状态校验"),
        ("02", "确定有效范围，枚举候选走势", "物理首尾处理 + 端点 profile"),
        ("03", "九成员快捷拒绝证明", "成员 / 桥接与快捷索引本次未改"),
        ("04", "V2 中枢角色解释与保护", "展开见右侧：本次改动在 04d"),
        ("05", "候选硬校验 → 合法候选图", "只让合法候选进入下一步"),
        ("06", "精确 DP 选择完整分区", "先最少未覆盖段，再最少走势数"),
        ("07", "选中走势再次校验", "同样启用 V9 的新冲突条件"),
        ("08", "L0 → L1+ 递归与交付", "高层级仍沿用原有规则"),
    ]
    for i, (num, title, detail) in enumerate(nodes):
        y = 230 + i * 140
        changed = num == "04"
        d.rounded_rectangle((65, y, 755, y + 111), radius=13,
                            fill="#e7f0fa" if changed else "#ffffff",
                            outline=BLUE if changed else GRID, width=3 if changed else 2)
        text(d, (86, y + 22), num, 34, BLUE if changed else MUTED)
        text(d, (153, y + 20), title, 31, BLUE if changed else INK)
        text(d, (153, y + 67), detail, 24, MUTED)
        if i < len(nodes) - 1:
            arrow(d, (410, y + 115), (410, y + 136), MUTED, 3)

    text(d, (850, 229), "04 的内部执行顺序", 35)
    sub = [
        ("04a", "枚举符合方向的三段重叠核心"),
        ("04b", "延伸 / 桥接 → 各解释的成员、DD/GG"),
        ("04c", "评分，选择中枢角色解释"),
        ("04d", "判断 DD/GG 冲突是否允许撤销"),
    ]
    for i, (n, label) in enumerate(sub):
        y = 293 + i * 88
        d.rounded_rectangle((850, y, 1835, y + 67), radius=8,
                            fill="#dceafb" if i == 3 else "#eef2f6")
        text(d, (875, y + 19), n, 27, BLUE if i == 3 else MUTED)
        text(d, (957, y + 18), label, 28, BLUE if i == 3 else INK)
        if i < 3:
            arrow(d, (1320, y + 69), (1320, y + 85), MUTED, 2)
    arrow(d, (759, 707), (832, 591), BLUE, 4)

    text(d, (850, 660), "旧：只覆盖冲突后侧 B，就撤销 A / B 冲突", 29, RED)
    text(d, (850, 711), "新：同一个 C 必须完整覆盖 A 与 B 的成员", 29, GREEN)
    text(d, (850, 769), "本例的成员关系（横轴为 seg 编号）", 26, MUTED)
    x0, x1 = 1010, 1785
    sx = lambda n: x0 + (n - 5308) / 11 * (x1 - x0)
    lanes = [
        ("A 初始中枢", 5308, 5312, BLUE),
        ("B 后续中枢", 5314, 5318, GREEN),
        ("C 后选窗口", 5312, 5318, ORANGE),
    ]
    for i, (label, start, end, color) in enumerate(lanes):
        y = 832 + i * 68
        text(d, (855, y + 4), label, 24, color)
        d.rounded_rectangle((sx(start), y, sx(end + 1), y + 30), radius=6, fill=color)
        text(d, ((sx(start) + sx(end + 1)) / 2, y + 3), f"{start}–{end}", 24, "#ffffff", "center")
    paragraph(d, (850, 1035), "C 包含 B，却漏掉 A 的前部。\n因此本例冲突必须保留，原长走势不再准入。", 980, 29, INK)

    d.rounded_rectangle((850, 1160, 1835, 1350), radius=12, fill="#fff0da", outline="#e4c69d", width=2)
    text(d, (874, 1180), "待解决的位置：04 的顺序解释 + 05 的三买卖点准入", 28, ORANGE)
    paragraph(d, (874, 1229), "当前仍是枚举 / 评分 / 重解释。\n尚未实现完整的初始中枢逐段演变检查；右侧问题仍在。", 935, 26, ORANGE)
    text(d, (65, 1401), "这是程序执行顺序图。它不代表中枢已按 seg 时间逐段确认，也不代表整套规则已正确。", 27, MUTED)
    text(d, (65, 1450), "证据：DD/GG 修复存档（2026-09-08）｜制图：2026-09-11｜本轮未改分析代码", 22, MUTED)
    im.save(OUT / "01-framework-change.png")


def comparison(rows, old_units, new_units, evidence):
    im = Image.new("RGB", (1900, 1550), BG)
    d = ImageDraw.Draw(im)
    text(d, (65, 35), "修改前后｜同一批数据、同一段区间、相同坐标", 45)
    text(d, (65, 104), "灰细线＝原始 L0 seg　粗线＝算法输出走势　橙色＝本次仍未解决的右侧长走势", 27, MUTED)
    text(d, (65, 151), "原始 seg 5307–5340；原始编号 = 窗口编号 + 4727；两次使用相同的 1000 seg 输入", 26, MUTED)
    chart_left, chart_right = 138, 1825
    begin, end = 5307, 5340
    focus = [r for r in rows if begin <= r["source_global_idx"] <= end]
    x = lambda boundary: chart_left + (boundary - (begin - 1)) / (end - begin + 1) * (chart_right - chart_left)
    by = {r["source_global_idx"]: r for r in focus}
    lo, hi = 4010, 4160
    for panel, (units, title, color) in enumerate([
        (old_units, "修改前：左侧 1 条长走势被放行", RED),
        (new_units, "修改后：左侧拆为 3 条；右侧保持原样", GREEN),
    ]):
        base = 227 + panel * 475
        text(d, (65, base), title, 34, color)
        top, bottom = base + 65, base + 362
        y = lambda p: bottom - (p - lo) / (hi - lo) * (bottom - top)
        d.rectangle((chart_left, top, chart_right, bottom), fill="#ffffff")
        for price in range(4020, 4161, 20):
            py = y(price)
            d.line((chart_left, py, chart_right, py), fill=GRID, width=1)
            text(d, (chart_left - 15, py - 11), str(price), 22, MUTED, "right")
        for idx in range(begin - 1, end + 1, 2):
            d.line((x(idx), top, x(idx), bottom), fill="#edf1f5", width=1)
        d.rectangle((x(5325), top, x(5340), bottom), fill="#fff6e9")
        # The reference core is explicitly user-confirmed, not attributed to either parser output.
        zd, zg = 4092.68, 4107.39
        d.rectangle((x(5307), y(zg), x(5310), y(zd)), fill="#dceafb", outline=BLUE, width=2)
        for r in focus:
            idx = r["source_global_idx"]
            d.line((x(idx - 1), y(r["p1"]), x(idx), y(r["p2"])), fill="#667d91", width=3)
        spans = []
        for u in units:
            if u["unit_type"] != "walk":
                continue
            a = evidence["local_to_global"][str(u["start_seg_idx"])]
            b = evidence["local_to_global"][str(u["end_seg_idx"])]
            if b < begin or a > end:
                continue
            if not (begin <= a <= b <= end):
                raise ValueError("Comparison interval cuts through an output walk")
            line_color = ORANGE if a >= 5326 else (BLUE if a == 5316 else color)
            if a >= 5326:
                dashed(d, (x(a - 1), y(by[a]["p1"])), (x(b), y(by[b]["p2"])), line_color, 7, 15)
            else:
                d.line((x(a - 1), y(by[a]["p1"]), x(b), y(by[b]["p2"])), fill=line_color, width=7)
            for px, py in ((x(a - 1), y(by[a]["p1"])), (x(b), y(by[b]["p2"]))):
                d.ellipse((px - 6, py - 6, px + 6, py + 6), fill=line_color)
            if b < end:
                dashed(d, (x(b), top), (x(b), bottom + 6), line_color, 2)
            by0 = bottom + 51
            d.rounded_rectangle((x(a - 1) + 3, by0, x(b) - 3, by0 + 37), radius=5, fill=line_color)
            text(d, ((x(a - 1) + x(b)) / 2, by0 + 5), f"{a}–{b}", 24, "#ffffff", "center")
            spans.append([a, b])
        for idx in range(begin, end + 1):
            text(d, (x(idx - 0.5), bottom + 15), str(idx), 18, MUTED, "center")
        text(d, (145, top - 28), "蓝框：用户确认的初始核心 5308–5310（对照参照）", 22, BLUE)
        text(d, ((x(5325) + x(5340)) / 2, top + 11), "5326–5340：未改", 25, ORANGE, "center")
        evidence["before_ranges" if panel == 0 else "after_ranges"] = spans

    text(d, (65, 1190), "时间节点核对（非首次确认时刻）：中枢顺序 / 三买卖点检查仍待补齐", 30)
    milestones = [
        ("5310", "初始三段重叠", "ZG = 4107.39", BLUE),
        ("5315", "回抽低点 > 初始 ZG", "4113.10 > 4107.39", ORANGE),
        ("5318", "A / B 成员 DD/GG 重叠", "新规则保留此冲突", GREEN),
        ("5334", "右侧反弹高点 < ZD", "4064.27 < 4071.46", ORANGE),
    ]
    for i, (idx, line1, line2, color) in enumerate(milestones):
        cx = 281 + i * 449
        if i < 3:
            arrow(d, (cx + 28, 1274), (cx + 419, 1274), GRID, 3)
        d.ellipse((cx - 7, 1267, cx + 7, 1281), fill=color)
        text(d, (cx, 1230), idx, 29, color, "center")
        text(d, (cx, 1304), line1, 25, color, "center")
        text(d, (cx, 1344), line2, 25, color, "center")
    text(d, (65, 1417), "同源校验：输入 SHA-256 相同｜图中是已保存的实际计算结果；价格事件是对照核对，不是新增生产信号。", 23, MUTED)
    text(d, (65, 1460), "旧：" + evidence["before_revision"][:27] + "…　新：" + evidence["after_revision"][:27] + "…", 22, MUTED)
    text(d, (65, 1501), "粗线表示 L0 走势的端点连线；本图不冒充全部正式 L1，也不声称历史切口永久固定。", 22, MUTED)
    im.save(OUT / "02-before-after.png")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = read(OLD / "input_l0.json")["segments"]
    old_summary, new_summary = read(OLD / "summary.json"), read(NEW / "summary.json")
    source_hash = hashlib.sha256((OLD / "input_l0.json").read_bytes()).hexdigest()
    if not source_hash == old_summary["source_file_sha256"] == new_summary["source_file_sha256"]:
        raise ValueError("The before/after results do not share the exact same input")
    mapping = {str(r["idx"]): r["source_global_idx"] for r in rows}
    evidence = {
        "source_file": str(OLD / "input_l0.json"),
        "source_sha256": source_hash,
        "before_partition": str(OLD / "l0_partition.json"),
        "after_partition": str(NEW / "l0_partition.json"),
        "before_revision": old_summary["algorithm_revision"],
        "after_revision": new_summary["algorithm_revision"],
        "local_to_global": mapping,
        "result_scope": "Archived 2026-09-08 DD/GG repair; no classification run during rendering",
        "open_rule_questions": ["Initial-center chronological identity", "Third-BSP candidate admission"],
        "framework_locations": {
            "01": "l0_whole_priority.py:normalize_source",
            "02-03": "l0_whole_priority.py:classify_l0_whole_priority / build_candidates / NineMemberWitnessIndex",
            "04": "l0_movement_classifier.py:_detect_complete_walk_internal_centers_v2",
            "04d": "l0_movement_classifier.py:_later_role_explanation_absorbs_conflict (nested)",
            "05": "l0_movement_classifier.py:_l0_v2_hard_structure_violations; l0_whole_priority.py:build_candidates",
            "06": "l0_whole_priority.py:minimum_cover_path",
            "07": "l0_whole_priority.py:classify_l0_whole_priority final validation",
            "08": "same_level_recursive.py / same_level_delivery.py",
        },
    }
    framework()
    comparison(rows, read(OLD / "l0_partition.json"), read(NEW / "l0_partition.json"), evidence)
    del evidence["local_to_global"]
    (OUT / "evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output_dir": str(OUT), "before_ranges": evidence["before_ranges"],
                      "after_ranges": evidence["after_ranges"], "same_input": True}, ensure_ascii=False))


if __name__ == "__main__":
    main()
