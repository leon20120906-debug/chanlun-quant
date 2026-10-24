"""Draw project-rule questions; schematics only, no production behavior changes."""
from pathlib import Path

from PIL import Image, ImageDraw

from build_rule_change_visuals import BG, INK, MUTED, BLUE, GREEN, RED, ORANGE, GRID, text, paragraph

OUT = Path(__file__).resolve().parents[1] / "var/ver9_third_bsp_questions"
W = 1700


def canvas(title, subtitle, height):
    im = Image.new("RGB", (W, height), BG)
    d = ImageDraw.Draw(im)
    text(d, (55, 32), title, 39)
    paragraph(d, (55, 93), subtitle, 1580, 25, MUTED)
    return im, d


def dashed(d, a, b, color=MUTED, width=2):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = max(abs(dx), abs(dy), 1)
    for k in range(0, int(length), 18):
        end = min(k + 10, length)
        d.line((a[0] + dx*k/length, a[1] + dy*k/length,
                a[0] + dx*end/length, a[1] + dy*end/length), fill=color, width=width)


def plot(d, points, box, lo=-3, hi=19, center=(1, 4, 4, 9), numbered=False):
    left, top, right, bottom = box
    n = len(points) - 1
    x = lambda i: left + i / n * (right - left)
    y = lambda p: bottom - (p-lo)/(hi-lo)*(bottom-top)
    d.rectangle(box, fill="white")
    a, b, zd, zg = center
    d.rectangle((x(a), y(zg), x(b), y(zd)), fill="#dcefe9", outline=GREEN, width=2)
    for p, label in ((zd, f"ZD = {zd}"), (zg, f"ZG = {zg}")):
        dashed(d, (left, y(p)), (right, y(p)), GREEN)
        text(d, (left-12, y(p)-11), label, 21, GREEN, "right")
    for i in range(1, n+1):
        d.line((x(i-1), y(points[i-1]), x(i), y(points[i])), fill=INK if i <= b else BLUE, width=5)
        if numbered:
            text(d, (x(i-.5), bottom+13), str(i), 22, MUTED, "center")
    return x, y


def point(d, x, y, label, color=RED, offset=(0, -36)):
    d.ellipse((x-7, y-7, x+7, y+7), fill=color)
    text(d, (x+offset[0], y+offset[1]), label, 28, color, "center")


def question_one():
    im, d = canvas("问题 1｜同方向的三买，也必须结束整个上升走势吗？",
                   "绿框是已识别的旧中枢；蓝线为后续 seg。本图先假定买卖点确认资格成立，只问走势能否继续。", 1130)
    text(d, (55, 157), "待确认：向上离开 → 回抽低点高于 ZG → 再向上，并形成独立的上方中枢", 27, BLUE)
    pts = [-2, 10, 4, 9, 4, 14, 11, 16, 12, 18]
    x, y = plot(d, pts, (175, 213, 1610, 505))
    d.rectangle((x(5), y(14), x(8), y(12)), outline=ORANGE, width=3)
    text(d, (x(6.6), y(14)-35), "后续中枢", 26, ORANGE, "center")
    point(d, x(6), y(11), "回抽低点 11 > ZG 9", BLUE, (90, 21))
    text(d, (55, 540), "这里是否允许仍是一段上升走势，包含前后两个中枢？", 33, BLUE)

    text(d, (55, 641), "你已明确：上升走势内出现反方向三卖，需要拆分。下面这一点不再重问。", 27, GREEN)
    pts = [-2, 10, 4, 9, 4, 12, 1, 3, 0]
    x, y = plot(d, pts, (175, 700, 1610, 979), lo=-3, hi=16)
    point(d, x(7), y(3), "反弹高点 3 < ZD 4", RED, (-25, 33))
    text(d, (55, 1063), "示意图；不是行情回放。上图假定其他九成员、DD/GG、端点条件均合法。", 24, MUTED)
    im.save(OUT / "01-same-direction-continuation.png")


def question_two():
    im, d = canvas("问题 2｜什么样的回抽结构，才有资格确认三买？",
                   "每条实线小段都表示一条已确认的输入 L0 seg。两种情况的回抽最低点都在 ZG 上方。", 1080)
    for top, title, pts, tail in (
        (231, "只有一条向下 seg 完成回抽", [14, 11], "1 条 seg"),
        (641, "多条 seg 组成一段完整的向下走势", [14, 11, 13, 10], "图中用 3 条举例，不预设长度上限"),
    ):
        text(d, (55, top-64), title, 32, BLUE)
        left, right, bottom = 230, 1360, top+217
        x = lambda i: left+i/(len(pts)-1)*(right-left)
        y = lambda p: bottom-(p-8)/8*217
        d.rectangle((175, top-8, 1610, bottom), fill="white")
        dashed(d, (175, y(9)), (1610, y(9)), GREEN)
        text(d, (160, y(9)-12), "ZG = 9", 22, GREEN, "right")
        for i in range(1, len(pts)):
            d.line((x(i-1), y(pts[i-1]), x(i), y(pts[i])), fill=BLUE, width=5)
            text(d, ((x(i-1)+x(i))/2, bottom+18), f"seg {i}", 23, MUTED, "center")
        point(d, x(len(pts)-1), y(pts[-1]), f"最低点 {pts[-1]}", BLUE, (25, -40))
        text(d, (1510, top+57), "已完成", 26, GREEN, "center")
        text(d, (55, bottom+67), tail, 25, MUTED)
    text(d, (55, 989), "请明确：上图的单条 seg 是否已经足够，还是必须先形成下图这种完整回抽走势？", 28)
    text(d, (55, 1040), "只问结构级别；未确认尾部仍观察，不因价格暂时停在边界外就认定完成。", 23, MUTED)
    im.save(OUT / "02-confirmation-structure.png")


def question_three():
    im, d = canvas("问题 3｜回抽恰好碰到边界，算不算回到中枢？",
                   "三幅图只有回抽最低价不同；旧中枢上边界均为 ZG = 9，回抽结构均已完成。", 690)
    for index, (low, label, color) in enumerate(((11, "高于边界：11 > 9", BLUE), (9, "恰好触界：9 = 9", ORANGE), (8, "进入区间：8 < 9", RED))):
        left = 120+index*550
        top, right, bottom = 220, left+460, 481
        y = lambda p: bottom-(p-6)/10*(bottom-top)
        d.rectangle((left, top, right, bottom), fill="white")
        d.rectangle((left, y(9), right, bottom), fill="#dcefe9")
        d.line((left, y(9), right, y(9)), fill=GREEN, width=3)
        text(d, (left+9, y(9)+12), "中枢内部", 22, GREEN)
        d.line((left+30, y(14), left+230, y(low), right-20, y(15)), fill=color, width=5)
        point(d, left+230, y(low), str(low), color, (0, -33))
        text(d, (left+230, 524), label, 26, color, "center")
    text(d, (55, 592), "只需回答中图：触到 ZG，是否就不算三买？三卖对应触到 ZD，是否采用同一口径？", 28)
    text(d, (55, 648), "这是三买／三卖自己的边界定义；不能直接拿 DD/GG 的接触规则替你决定。", 23, MUTED)
    im.save(OUT / "03-touching-boundary.png")


def question_four():
    im, d = canvas("问题 4｜三卖在 C 点确认，旧上升走势应结束在哪里？",
                   "本图假定 C 已满足三卖确认条件，只问历史切口。反弹 B→C 画出 3 条 seg；数字是 seg 编号。", 920)
    pts = [-2, 10, 4, 9, 4, 12, 1, 2.7, 1.6, 3, 0]
    x, y = plot(d, pts, (175, 235, 1610, 603), lo=-3, hi=16, numbered=True)
    point(d, x(5), y(12), "A：离开前的最高点", RED, (0, -42))
    point(d, x(6), y(1), "B：向下离开的低点", BLUE, (-35, 37))
    point(d, x(9), y(3), "C：反弹终点，低于 ZD", ORANGE, (0, -40))
    text(d, (55, 715), "请指出旧上升走势的终点；切口确定后，其余段的归属按完整覆盖、不丢不重推导。", 29)
    text(d, (55, 775), "我的建议：到 C 确认三卖后，把旧走势终点定在 A；从 A 开始构造后续走势。", 28, BLUE)
    text(d, (55, 845), "确认发生的位置与历史切口可以不同。现有端点极值和完整覆盖规则仍需满足。", 25, MUTED)
    im.save(OUT / "04-confirmation-versus-cut.png")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    question_one()
    question_two()
    question_three()
    question_four()
    print(f"Rendered 4 rule-question schematics to {OUT}; production code unchanged.")
