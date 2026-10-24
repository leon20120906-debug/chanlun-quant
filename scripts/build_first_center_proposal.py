"""Draw a rule proposal, explicitly separate from computed before/after output."""
from __future__ import annotations

from PIL import Image, ImageDraw

from build_rule_change_visuals import (
    BG, INK, MUTED, BLUE, GREEN, GRID, OLD, OUT,
    arrow, dashed, paragraph, read, text,
)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (1900, 1170), BG)
    d = ImageDraw.Draw(im)
    text(d, (65, 35), "第一条建议｜初始中枢按时间确立", 48)
    text(d, (65, 109), "定位 04a / 04c：第一个中枢如何确定。规则提案，尚未修改算法。", 30, BLUE)
    labels = ["01 输入", "02 候选", "03 九成员", "04 中枢解释", "05 硬校验", "06 最少分区", "07 再复核", "08 递归"]
    for i, label in enumerate(labels):
        left = 65 + i * 225
        d.rounded_rectangle((left, 188, left + 198, 264), radius=10,
                            fill="#deebf9" if i == 3 else "#ffffff",
                            outline=BLUE if i == 3 else GRID, width=3 if i == 3 else 2)
        text(d, (left + 99, 211), label, 27, BLUE if i == 3 else MUTED, "center")
        if i < 7:
            arrow(d, (left + 202, 226), (left + 220, 226), MUTED, 2)

    rows = [r for r in read(OLD / "input_l0.json")["segments"] if 5307 <= r["source_global_idx"] <= 5315]
    for panel in range(2):
        ox = 65 + panel * 925
        heading = "现有机制：多个核心参与角色选择" if panel == 0 else "建议机制：首个合格核心确立为 C0"
        text(d, (ox, 318), heading, 32, MUTED if panel == 0 else GREEN)
        text(d, (ox, 368), "同一段原始数据；下图解释机制，不表示最终分区", 23, MUTED)
        xl, xr, top, bottom = ox + 70, ox + 845, 431, 728
        x = lambda idx: xl + (idx - 5306) / 9 * (xr - xl)
        y = lambda price: bottom - (price - 4088) / 65 * (bottom - top)
        d.rectangle((xl, top, xr, bottom), fill="#ffffff")
        for price in range(4090, 4151, 10):
            d.line((xl, y(price), xr, y(price)), fill=GRID, width=1)
            text(d, (xl - 12, y(price) - 10), str(price), 21, MUTED, "right")
        for idx in range(5307, 5316):
            text(d, (x(idx - 0.5), bottom + 16), str(idx), 22, MUTED, "center")
        d.rectangle((x(5307), y(4107.39), x(5310), y(4092.68)),
                    fill="#dceafb" if panel == 0 else "#d8efe8",
                    outline=BLUE if panel == 0 else GREEN, width=3)
        if panel == 0:
            d.rectangle((x(5311), y(4124.57), x(5314), y(4096.13)),
                        fill="#e9edf2", outline=MUTED, width=3)
        else:
            for price in (4092.68, 4107.39):
                dashed(d, (x(5310), y(price)), (xr, y(price)), GREEN, 2)
            dashed(d, (x(5310), top), (x(5310), bottom), GREEN, 2)
        for r in rows:
            idx = r["source_global_idx"]
            d.line((x(idx - 1), y(r["p1"]), x(idx), y(r["p2"])), fill="#526c81", width=4)
        if panel == 0:
            text(d, (x(5308.5), y(4092.68) + 12), "A：5308–5310", 23, BLUE, "center")
            text(d, (x(5312.5), y(4124.57) - 30), "B：5312–5314", 23, MUTED, "center")
            paragraph(d, (ox, 795), "先枚举 A、B 等窗口，再评分和保护判定。\n这套机制尚未规定：最早成立的核心必须保留身份。", 850, 28, MUTED)
        else:
            text(d, (x(5308.5), y(4092.68) + 12), "C0：5308–5310", 23, GREEN, "center")
            text(d, (x(5310) + 12, top + 12), "从 5311 开始相对 C0 分析", 25, GREEN)
            paragraph(d, (ox, 795), "到 5310，C0 的核心与初始 ZD / ZG 确立。\n后面的窗口不能仅因评分更高，就把 C0 改成连接段。", 850, 28, GREEN)

    d.line((65, 918, 1835, 918), fill=GRID, width=2)
    text(d, (65, 949), "本条只验收：初始核心是谁、何时成立、初始 ZD / ZG 是多少。", 31)
    paragraph(d, (65, 1005), "固定同一起点和已确认原始 seg，后续新增 seg 不得仅因窗口评分改变初始中枢身份。\n成员延伸、三买卖点和最终分区另行逐条调整；上游 seg 或候选起点改变时，允许重新分析。", 1760, 27, MUTED)
    text(d, (65, 1118), "图中是待讨论的机制对比，不是已经跑出的修改后结果；原始数据取自已核验的 1000 seg 样本。", 23, MUTED)
    output = OUT / "03-first-center-proposal.png"
    im.save(output)
    print(output)


if __name__ == "__main__":
    main()
