"""Illustrate variable odd entry length; verify earliest core in each schematic."""
from PIL import Image, ImageDraw
from build_rule_change_visuals import BG, MUTED, BLUE, GREEN, GRID, OUT, text, paragraph


def bounds(points, start):
    pairs = list(zip(points[start:start + 3], points[start + 1:start + 4]))
    zd = max(min(a, b) for a, b in pairs)
    zg = min(max(a, b) for a, b in pairs)
    return zd, zg


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (1900, 1320), BG)
    d = ImageDraw.Draw(im)
    text(d, (65, 34), "第一条规则补全｜起始结构不固定 seg 数量", 46)
    text(d, (65, 102), "起始结构 = 第一个有效中枢之前的连续前缀；可以是 1、3、5、7……个 seg。", 30, BLUE)
    text(d, (65, 158), "以下为上涨示意，按“下—上—下”及三段公共交集检查核心；只画起始结构与初始核心，不是完整走势。", 24, MUTED)

    for panel, length in enumerate((1, 3, 5, 7)):
        points = [0.0]
        for i in range(length):
            points.append(float(4 * (i // 2 + 1)) if i % 2 == 0 else points[-1] - 1)
        peak = points[-1]
        points += [peak - 3, peak + 2, peak - 2]
        # Up candidate: only D-U-D windows are core candidates. Include windows
        # crossing the proposed entry boundary, rather than skipping that boundary.
        candidates = [(i, bounds(points, i)) for i in range(1, len(points) - 3, 2)]
        valid = [i for i, (zd, zg) in candidates if zd <= zg]
        assert valid and valid[0] == length, (length, candidates)
        zd, zg = bounds(points, length)
        col, row = panel % 2, panel // 2
        ox, oy = 65 + col * 925, 242 + row * 421
        text(d, (ox, oy), f"{length} 个 seg 起始 → 第 {length + 1}–{length + 3} 段形成首个核心", 30)
        xl, xr, top, bottom = ox + 30, ox + 844, oy + 68, oy + 287
        n = len(points) - 1
        x = lambda idx: xl + idx / n * (xr - xl)
        y = lambda p: bottom - p / (max(points) + 1) * (bottom - top)
        d.rectangle((xl, top, xr, bottom), fill="#ffffff")
        d.rectangle((x(length), y(zg), xr, y(zd)), fill="#dceee7", outline=GREEN, width=3)
        for i in range(n):
            color = BLUE if i < length else GREEN
            d.line((x(i), y(points[i]), x(i + 1), y(points[i + 1])), fill=color, width=5)
            text(d, (x(i + 0.5), bottom + 15), str(i + 1), 23, color, "center")
        by = bottom + 53
        for a, b, label, color in [(0, length, "起始结构", BLUE), (length, n, "初始核心", GREEN)]:
            d.rounded_rectangle((x(a) + 2, by, x(b) - 2, by + 36), radius=5, fill=color)
            text(d, ((x(a) + x(b)) / 2, by + 5), label, 24, "#ffffff", "center")
        if length == 5:
            text(d, (ox + 30, oy + 383), "已核对：2–4、4–6 均无公共交集；6–8 首次满足。", 24, MUTED)
        if length == 7:
            text(d, (ox + 30, oy + 383), "已核对：2–4、4–6、6–8 均不成立；8–10 首次满足。", 24, MUTED)

    d.line((65, 1093, 1835, 1093), fill=GRID, width=2)
    paragraph(d, (65, 1129), "判定顺序：向后扫描 → 遇到第一组有效中枢 → 把它之前的 seg 归为起始结构。\n不能先定“起始段有 5 或 7 段”，再跳过更早已成立的中枢；跨边界窗口也必须检查。", 1760, 30)
    text(d, (65, 1251), "四例的首个合格核心位置已用三段交集计算核对。图为规则说明，不是生产算法修改后的结果。", 24, MUTED)
    output = OUT / "06-variable-entry-rule.png"
    im.save(output)
    print(f"{output}\nVerified earliest core offsets: 1, 3, 5, 7 (including crossing windows).")


if __name__ == "__main__":
    main()
