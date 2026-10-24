"""Explain initial-center qualification using the verified sample prices."""
from PIL import Image, ImageDraw
from build_rule_change_visuals import BG, INK, MUTED, BLUE, GREEN, GRID, OLD, OUT, read, text, paragraph, arrow


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = [r for r in read(OLD / "input_l0.json")["segments"] if 5307 <= r["source_global_idx"] <= 5310]
    core = rows[1:]
    zd = max(r["low"] for r in core)
    zg = min(r["high"] for r in core)
    assert [r["direction"] for r in rows] == ["down", "up", "down", "up"]
    assert all(r["is_sure"] for r in rows) and zd <= zg
    im = Image.new("RGB", (1900, 1210), BG)
    d = ImageDraw.Draw(im)
    text(d, (65, 36), "初始中枢怎么确定｜方向 + 三段确认 + 公共区间 + 最早出现", 43)
    text(d, (65, 103), "前提：固定候选走势起点。本例从 5307 开始向下；不由后面的窗口评分决定第一个中枢。", 28, BLUE)
    boxes = [(65, "02 固定候选起点 / 方向"), (675, "04a 检查三段是否合格"), (1285, "04c 选择最早成立者")]
    for i, (left, label) in enumerate(boxes):
        d.rounded_rectangle((left, 176, left + 550, 252), radius=9, fill="#e6eff9" if i else "#ffffff", outline=GRID, width=2)
        text(d, (left + 275, 199), label, 29, BLUE if i else INK, "center")
        if i < 2:
            arrow(d, (left + 560, 214), (left + 599, 214), MUTED, 3)

    text(d, (65, 301), "① 为什么从 5308 开始检查？", 33)
    text(d, (1000, 301), "② 三段究竟重叠在哪里？", 33)
    xl, xr, top, bottom = 145, 890, 397, 713
    x = lambda i: xl + (i - 5306) / 4 * (xr - xl)
    y = lambda p: bottom - (p - 4080) / 80 * (bottom - top)
    d.rectangle((xl, top, xr, bottom), fill="#ffffff")
    for p in (4090, 4110, 4130, 4150):
        d.line((xl, y(p), xr, y(p)), fill=GRID, width=1)
        text(d, (xl - 12, y(p) - 10), str(p), 22, MUTED, "right")
    d.rectangle((x(5307), y(zg), x(5310), y(zd)), fill="#dbefe7", outline=GREEN, width=3)
    for r in rows:
        i = r["source_global_idx"]
        color = MUTED if i == 5307 else BLUE
        d.line((x(i - 1), y(r["p1"]), x(i), y(r["p2"])), fill=color, width=5)
        label = f"{i} 入场↓" if i == 5307 else f"{i} {'↑' if r['direction'] == 'up' else '↓'}"
        text(d, (x(i - 0.5), bottom + 22), label, 25, color, "center")
    text(d, (x(5308.5), top + 100), "上—下—上：下跌候选的反向三段", 26, GREEN, "center")
    text(d, (145, 368), "5307 为入场首段，不放进初始核心", 25, MUTED)
    text(d, (145, 783), "三段确认后，5308–5310 满足核心成立条件。", 27, BLUE)

    bx0, bx1 = 1150, 1805
    px = lambda p: bx0 + (p - 4090) / 30 * (bx1 - bx0)
    d.rectangle((px(zd), 400, px(zg), 695), fill="#dbefe7")
    for p in (4090, 4100, 4110, 4120):
        d.line((px(p), 396, px(p), 696), fill=GRID, width=1)
        text(d, (px(p), 708), str(p), 22, MUTED, "center")
    for i, r in enumerate(core):
        py = 444 + i * 96
        text(d, (1010, py - 11), str(r["source_global_idx"]), 27, BLUE)
        d.line((px(r["low"]), py, px(r["high"]), py), fill=BLUE, width=7)
        for p in (r["low"], r["high"]):
            d.line((px(p), py - 10, px(p), py + 10), fill=BLUE, width=3)
            text(d, (px(p), py + 20), f"{p:.2f}", 21, MUTED, "center")
    text(d, (1000, 368), "绿色竖带：三段价格范围共同覆盖的部分", 25, GREEN)
    text(d, (1000, 771), "ZD = max(4091.87, 4092.68, 4092.68) = 4092.68", 26)
    text(d, (1000, 815), "ZG = min(4117.42, 4117.42, 4107.39) = 4107.39", 26)
    text(d, (1000, 861), "公共区间：[4092.68, 4107.39]，成立。", 29, GREEN)

    d.line((65, 932, 1835, 932), fill=GRID, width=2)
    text(d, (65, 965), "③ 为什么它是“初始”？", 33)
    paragraph(d, (65, 1018), "从固定起点向后检查，它是第一组同时满足方向、确认与重叠条件的三段。\n不合格就继续向后寻找；合格后保留其初始身份，后面的合格窗口不能仅凭评分取代它。", 1760, 29)
    text(d, (65, 1138), "这是项目规则的具体化说明，未修改算法；该结论针对固定候选起点，不证明该起点是全局唯一正确切口。", 24, MUTED)
    output = OUT / "04-initial-center-conditions.png"
    im.save(output)
    print(f"{output}\nverified ZD={zd}, ZG={zg}, all three segments confirmed")


if __name__ == "__main__":
    main()
