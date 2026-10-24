"""Deterministic schematic for the unresolved connector upgrade boundary."""
from PIL import Image, ImageDraw
from build_rule_change_visuals import BG, INK, MUTED, BLUE, GREEN, ORANGE, GRID, OUT, text


def points(n):
    return [0, 10] + [4 if i % 2 == 0 else 9 for i in range(2, n)] + [12]


def plot(d, pts, top, entry, member_end, hidden=None):
    n = len(pts) - 1
    left, right, bottom = 115, 1780, top + 220
    x = lambda i: left + i / n * (right - left)
    y = lambda p: bottom - p / 12 * 200
    d.rectangle((left, top, right, bottom), fill="white")
    for p in (0, 4, 9, 12):
        d.line((left, y(p), right, y(p)), fill=GRID)
        text(d, (left - 15, y(p) - 10), str(p), 21, MUTED, "right")
    d.rectangle((x(entry), y(9), x(member_end), y(4)), fill="#dbefe7", outline=GREEN, width=2)
    if hidden:
        a, b = hidden
        d.rectangle((x(a - 1), y(9), x(b), y(4)), fill="#fff0d8", outline=ORANGE, width=3)
    for i in range(1, n + 1):
        color = BLUE if i <= entry else GREEN if i <= member_end else MUTED
        d.line((x(i - 1), y(pts[i - 1]), x(i), y(pts[i])), fill=color, width=5)
        text(d, (x(i - .5), bottom + 14), str(i), 25, color, "center")
    by = bottom + 53
    for a, b, label, color in [(1, entry, f"起始 {entry} 段", BLUE),
                                (entry + 1, member_end, f"中枢 {member_end - entry} 段", GREEN),
                                (member_end + 1, n, "离开", MUTED)]:
        d.rounded_rectangle((x(a - 1) + 2, by, x(b) - 2, by + 57), radius=5, fill=color)
        text(d, ((x(a - 1) + x(b)) / 2, by + 14), label, 25, "white", "center")
    return x, by + 57


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    pts = points(11)
    assert max(min(a,b) for a,b in zip(pts[1:10],pts[2:11])) == 4
    assert min(max(a,b) for a,b in zip(pts[1:10],pts[2:11])) == 9
    im = Image.new("RGB", (1900, 1150), BG)
    d = ImageDraw.Draw(im)
    text(d, (65, 35), "图 1｜你已经说明的情况：只挪两段，让 9 段变成 7 段", 42)
    text(d, (65, 101), "同一组 11 段示意价格；上下图坐标完全相同。蓝色＝起始，绿色＝中枢，灰色＝离开。", 27, MUTED)
    text(d, (65, 165), "原解释：第 2—10 段都算中枢成员，共 9 段。", 31)
    plot(d, pts, 215, 1, 10)
    text(d, (65, 599), "重新分配：把第 2、3 段放入起始结构；第 4—10 段留下 7 段。", 31, GREEN)
    plot(d, pts, 651, 3, 10)
    text(d, (65, 1044), "这里的起始结构只有 3 段，即使三段重叠，也没有把完整九段重叠都装进去。", 29, BLUE)
    text(d, (65, 1101), "示意图，用于说明角色分配；不是生产算法修改后的结果。", 23, MUTED)
    im.save(OUT / "07-reallocation-you-allow.png")

    pts = points(19)
    # Segments 2..10 lie wholly inside the proposed 1..11 entry prefix.
    internal = [(pts[i-1], pts[i]) for i in range(2,11)]
    assert len(internal) == 9 and max(min(a,b) for a,b in internal) == 4
    assert min(max(a,b) for a,b in internal) == 9
    im = Image.new("RGB", (1900, 1010), BG)
    d = ImageDraw.Draw(im)
    text(d, (65, 35), "图 2｜我问的是更进一步：起始结构内部，也装进了九段重叠", 40)
    text(d, (65, 104), "这次是假设把第 1—11 段都叫作起始结构，只把第 12—18 段叫作中枢。", 29, BLUE)
    text(d, (65, 174), "橙框第 2—10 段：9 段共同覆盖同一价格区间，而且全部位于蓝色起始结构内。", 29, ORANGE)
    x, by = plot(d, pts, 236, 11, 18, (2,10))
    yy = by + 40
    d.line((x(1), yy - 13, x(1), yy, x(10), yy, x(10), yy - 13), fill=ORANGE, width=4)
    text(d, ((x(1)+x(10))/2, yy + 17), "第 2—10 段：完整九段重叠", 28, ORANGE, "center")
    text(d, (65, 749), "我的疑问只在这个橙框：", 35)
    text(d, (65, 813), "它还能因为归到“起始结构”，就免于九段升级吗？", 37, ORANGE)
    text(d, (65, 885), "中间连接结构也有同样的问题：如果九段重叠完整落在连接结构里面，是否仍要升级？", 27)
    text(d, (65, 954), "示意数据；橙框只标出一个九段见证，未断言该区域的最大成员数恰好为 9。未修改算法。", 23, MUTED)
    im.save(OUT / "08-connector-nine-question.png")
    print("Rendered two schematics; verified nine internal segments share [4, 9].")


if __name__ == "__main__":
    main()
