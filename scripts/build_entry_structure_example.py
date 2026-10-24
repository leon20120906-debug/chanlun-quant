"""Schematic only: a one-seg versus three-seg entry structure."""
from PIL import Image, ImageDraw
from build_rule_change_visuals import BG, INK, MUTED, BLUE, GREEN, ORANGE, GRID, OUT, text, paragraph, dashed


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (1900, 1040), BG)
    d = ImageDraw.Draw(im)
    text(d, (65, 35), "理解你的意思｜起始结构可以包含三个 seg", 46)
    text(d, (65, 105), "以上涨候选为例：蓝色＝起始结构，绿色＝后续中枢核心。示意数据，不是计算结果。", 28, MUTED)
    cases = [([0, 8, 4, 7, 5], 1, "情形 A：一个 seg 进入中枢"),
             ([0, 8, 5, 11, 7, 10, 8], 3, "情形 B：上—下—上，共同构成起始结构")]
    for col, (points, entry_end, title) in enumerate(cases):
        ox = 65 + col * 925
        text(d, (ox, 206), title, 31, BLUE)
        xl, xr, top, bottom = ox + 45, ox + 830, 294, 656
        n = len(points) - 1
        x = lambda idx: xl + idx / n * (xr - xl)
        y = lambda price: bottom - price / 12 * (bottom - top)
        d.rectangle((xl, top, xr, bottom), fill="#ffffff")
        for i in range(n + 1):
            d.line((x(i), top, x(i), bottom), fill=GRID, width=1)
        lows = [min(points[i], points[i + 1]) for i in range(entry_end, n)]
        highs = [max(points[i], points[i + 1]) for i in range(entry_end, n)]
        zd, zg = max(lows), min(highs)
        d.rectangle((x(entry_end), y(zg), x(n), y(zd)), fill="#dbeee6", outline=GREEN, width=3)
        for i in range(n):
            color = BLUE if i < entry_end else GREEN
            d.line((x(i), y(points[i]), x(i + 1), y(points[i + 1])), fill=color, width=6)
            text(d, (x(i + 0.5), bottom + 20), f"seg {i + 1}", 25, color, "center")
        bar_y = bottom + 67
        for a, b, label, color in [(0, entry_end, "起始结构", BLUE), (entry_end, n, "中枢核心", GREEN)]:
            d.rounded_rectangle((x(a) + 2, bar_y, x(b) - 2, bar_y + 39), radius=5, fill=color)
            text(d, ((x(a) + x(b)) / 2, bar_y + 7), label, 25, "#ffffff", "center")
        if col == 1:
            # The crossing triple 2..4 also has non-empty geometric intersection.
            lo = max(min(points[i], points[i + 1]) for i in range(1, 4))
            hi = min(max(points[i], points[i + 1]) for i in range(1, 4))
            assert lo <= hi
            box = (x(1), y(hi), x(4), y(lo))
            for a, b in [((box[0], box[1]), (box[2], box[1])), ((box[0], box[3]), (box[2], box[3])),
                         ((box[0], box[1]), (box[0], box[3])), ((box[2], box[1]), (box[2], box[3]))]:
                dashed(d, a, b, ORANGE, 3, 8)
            text(d, (ox + 46, 799), "橙框：seg 2–4 也可能有重叠，却跨越起始结构与中枢。", 26, ORANGE)
        else:
            text(d, (ox + 46, 799), "排除一个入场 seg 后，剩余三段构成核心。", 27, MUTED)
    d.line((65, 866, 1835, 866), fill=GRID, width=2)
    paragraph(d, (65, 903), "这说明：初始中枢不能仅凭“最早的反向三段重叠”确定。\n需要先明确起始结构的识别依据，避免把跨界窗口提前认成中枢。", 1760, 31, INK)
    text(d, (65, 1003), "右图按你提出的角色安排作示意，尚未证明这组示意数据必须如此划分；本轮未改算法。", 22, MUTED)
    output = OUT / "05-entry-structure-example.png"
    im.save(output)
    print(output)


if __name__ == "__main__":
    main()
