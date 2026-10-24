"""Framework location for V5; actual comparisons are added from saved run data."""
import argparse

from PIL import Image, ImageDraw

from build_rule_change_visuals import ROOT, BG, INK, MUTED, BLUE, GREEN, ORANGE, GRID, arrow, text, paragraph

OUT = ROOT / "var/ver9_third_bsp_visuals"


def framework(implemented=False):
    OUT.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (1900, 1410), BG)
    d = ImageDraw.Draw(im)
    phase = "实施后" if implemented else "实施前"
    status = "本轮已修改" if implemented else "本轮待实施"
    text(d, (65, 32), f"{phase}定位｜三类点确认与历史切口分开处理", 42)
    text(d, (65, 102), f"蓝色＝{status}；灰色＝保留；橙色＝本次不解决。节点编号沿用上一版。", 27, MUTED)
    text(d, (65, 166), "程序执行顺序：快照选区 → 事件约束 → 重算", 31, BLUE)
    nodes = [
        ("01", "输入 L0 seg", "使用已确认数据；未确认物理尾部仍观察"),
        ("02", "枚举完整候选范围", "保留既有端点 profile"),
        ("03", "九成员角色可行性预检", "仅拒绝证明；不代替后续完整检查"),
        ("04", "枚举并选择角色分配", "保留 V4 的九成员、DD/GG 和角色选择"),
        ("05", "按角色检查 → 合法候选图", "建图保留；反向事件产生后过滤跨 A 候选"),
        ("06", "精确 DP 与事件约束迭代", "先求分区；仅从选中角色导出 A，再重算"),
        ("07", "选中走势同规则复核", "与候选准入使用同一三类点事实"),
        ("08", "L1+ 递归与交付", "根 L0 审计同步；高层规则仍沿用原算法"),
    ]
    for i, (num, title, note) in enumerate(nodes):
        y = 225+i*125
        active = num in {"05", "06", "07", "08"}
        d.rounded_rectangle((65, y, 820, y+100), radius=9,
                            fill="#e4effa" if active else "white",
                            outline=BLUE if active else GRID, width=2)
        text(d, (83, y+17), num, 29, BLUE if active else MUTED)
        text(d, (150, y+13), title, 28)
        text(d, (150, y+60), note, 23, MUTED)
        if i < 7:
            arrow(d, (445, y+104), (445, y+122), MUTED, 2)

    text(d, (875, 167), "06b 新增：选中角色的三类点事实", 32, BLUE)
    paragraph(d, (875, 226),
              "单条已确认 L0 seg 可完成回抽／反弹确认。\n"
              "触碰 ZG / ZD 即返回中枢，严格在外才成立。\n"
              "同向三类点允许继续形成后续中枢。\n"
              "反向三类点确认后，旧走势结束在此前极值。", 960, 28, INK, 1.65)
    text(d, (875, 437), "06a 首次 DP → 06b 保护 A → 06c 约束后 DP", 27, BLUE)
    paragraph(d, (875, 484), "新分区若产生新的反向事件，继续约束与重算。\n只保护几何事件 A，不冻结原分区的旧切口。\n目标始终为：最少未覆盖段 → 最少走势数。", 960, 26, MUTED)
    text(d, (875, 616), "04a—04d 保留：核心、成员、重解释、硬保护", 27, GREEN)

    text(d, (875, 673), "seg 时间顺序：先有 A，后到 C 才确认", 31, BLUE)
    d.rounded_rectangle((875, 725, 1835, 1123), radius=9, fill="white", outline=GRID, width=2)
    d.rectangle((915, 851, 1800, 927), fill="#e4f2ec")
    text(d, (925, 866), "旧中枢区间", 24, GREEN)
    pts = [(1100, 880), (1260, 776), (1480, 1016), (1645, 975), (1770, 1049)]
    d.line(pts, fill=BLUE, width=5)
    for (px, py), label, color in [(pts[1], "A：最高点", INK), (pts[2], "B：向下离开", MUTED), (pts[3], "C：反弹不回", ORANGE)]:
        d.ellipse((px-6, py-6, px+6, py+6), fill=color)
        text(d, (px, py-38 if label.startswith("A") else py+18), label, 24, color, "center")
    text(d, (904, 1088), "到 C 确认三卖 → 历史切口落 A；下降走势对称。", 25, BLUE)

    d.rounded_rectangle((875, 1155, 1835, 1275), radius=9, fill="#fff0da")
    text(d, (895, 1175), "待解决：L1+ 端点细节、全量重算性能。", 27, ORANGE)
    text(d, (895, 1225), "不把这张时间示意图当成已实现的在线状态机。", 25, ORANGE)
    text(d, (65, 1312), "三类点依据几何和确认状态计算，不读取人工 seg 标签；最终另附同输入、同坐标的实际前后图。", 26, MUTED)
    im.save(OUT / ("01-framework-after.png" if implemented else "01-framework-before.png"))



def load_json(path):
    import json
    return json.loads(path.read_text(encoding="utf-8"))


def units_from(payload):
    if isinstance(payload, list):
        return payload
    for key in ("final_units", "units", "partition", "l0_partition"):
        value = payload.get(key)
        if isinstance(value, list):
            return value
    raise ValueError("No final unit list in partition payload")


def draw_panel(d, *, base, rows, units, roles, begin, end, lo, hi, title, color, events):
    from build_rule_change_visuals import dashed
    left, right = 135, 1815
    top, bottom = base + 55, base + 370
    xx = lambda value: left + (value - begin + 1) / (end - begin + 1) * (right - left)
    yy = lambda value: bottom - (value - lo) / (hi - lo) * (bottom - top)
    text(d, (65, base), title, 31, color)
    d.rectangle((left, top, right, bottom), fill="white")
    for j in range(6):
        value = lo + (hi - lo) * j / 5
        y = yy(value)
        d.line((left, y, right, y), fill=GRID, width=1)
        text(d, (left-12, y-10), f"{value:.2f}", 20, MUTED, "right")
    rowmap = {int(r["idx"]): r for r in rows}
    for case in roles:
        start, finish = case["local_range"]
        if finish < begin or start > end:
            continue
        payload = case.get("role_payload") or {}
        for center in payload.get("centers") or []:
            members = center.get("member_relative_offsets") or []
            if not members:
                continue
            a, b = max(begin-1, start+min(members)-1), min(end, start+max(members))
            if a >= b:
                continue
            d.rectangle((xx(a), yy(float(center["zg"])), xx(b), yy(float(center["zd"]))),
                        fill="#e5f2ec", outline=GREEN, width=2)
    for r in rows:
        idx = int(r["idx"])
        if begin <= idx <= end:
            d.line((xx(idx-1), yy(float(r["p1"])), xx(idx), yy(float(r["p2"]))), fill="#78838e", width=3)
    labels = []
    for u in units:
        a, b = int(u["start_seg_idx"]), int(u["end_seg_idx"])
        if b < begin or a > end:
            continue
        aa, bb = max(a, begin), min(b, end)
        official = u.get("unit_type", "walk") == "walk"
        cc = color if official else ORANGE
        d.line((xx(aa-1), yy(float(rowmap[aa]["p1"])), xx(bb), yy(float(rowmap[bb]["p2"]))), fill=cc, width=5)
        d.line((xx(aa-1), bottom+12, xx(bb), bottom+12), fill=cc, width=6)
        d.line((xx(bb), bottom+5, xx(bb), bottom+22), fill=cc, width=2)
        if len(units) < 10 or bb-aa >= 2:
            label_a = int(rowmap[aa].get("source_global_idx", aa))
            label_b = int(rowmap[bb].get("source_global_idx", bb))
            text(d, ((xx(aa-1)+xx(bb))/2, bottom+30), f"{label_a}–{label_b}", 20, cc, "center")
        labels.append((a,b))
    step = max(1, (end-begin+1)//13)
    for idx in range(begin-1, end+1, step):
        ref = rowmap.get(max(begin, idx), {})
        global_idx = idx + int(ref.get("source_global_idx", max(begin,idx))) - max(begin,idx)
        text(d, (xx(idx), bottom+65), str(global_idx), 20, MUTED, "center")
    for event in events:
        if event.get("relation_to_walk") != "reverse":
            continue
        cut = event.get("cut_extreme_global_idx")
        confirm = event.get("confirm_global_idx")
        if cut is not None and begin-1 <= int(cut) <= end:
            cut = int(cut)
            dashed(d, (xx(cut), top), (xx(cut), bottom), ORANGE, 2)
            text(d, (xx(cut), top+5), "A", 28, ORANGE, "center")
        if confirm is not None and begin <= int(confirm) <= end:
            confirm = int(confirm)
            r = rowmap[confirm]
            y = yy(float(event.get("confirmation_price", r["p2"])))
            d.ellipse((xx(confirm)-7,y-7,xx(confirm)+7,y+7),fill=ORANGE)
            text(d,(xx(confirm), y+15), "C",27,ORANGE,"center")


def real_comparison():
    import hashlib
    import math
    source = ROOT / "var/ver9_recent_1000_l0_l1/input_l0.json"
    old_path = ROOT / "var/ver9_role_reallocation_1000/l0_partition.json"
    new_path = ROOT / "var/ver9_third_bsp_1000/l0_partition.json"
    old_payload, new_payload = load_json(old_path), load_json(new_path)
    old_units, new_units = units_from(old_payload), units_from(new_payload)
    rows = load_json(source)["segments"]
    old_roles = load_json(ROOT / "var/ver9_third_bsp_baseline/target_roles.json")["cases"]
    new_roles_path = ROOT / "var/ver9_third_bsp_1000/target_roles.json"
    new_roles = load_json(new_roles_path)["cases"]
    protections = new_payload.get("third_bsp_boundary_protections", []) if isinstance(new_payload,dict) else []
    events = []
    for protection in protections:
        ev = protection.get("event", protection)
        if ev.get("confirm_global_idx") == 607:
            events.append(ev)
    if not events:
        for unit in new_units:
            events.extend(e for e in unit.get("third_bsp_events",[]) if e.get("confirm_global_idx") == 607)
    if not events:
        raise ValueError("Missing verified event C=local607 for actual comparison")
    cut = int(events[0]["cut_extreme_global_idx"])
    confirm = int(events[0]["confirm_global_idx"])
    old_bounds = {0, *[int(u["end_seg_idx"]) for u in old_units]}
    new_bounds = {0, *[int(u["end_seg_idx"]) for u in new_units]}
    shared = sorted(old_bounds & new_bounds)
    begin = max((b for b in shared if b <= cut-4),default=0)+1
    end = min((b for b in shared if b >= confirm+6),default=max(old_bounds))
    focus = [r for r in rows if begin <= int(r["idx"]) <= end]
    lo = math.floor((min(float(r["low"]) for r in focus)-7)/10)*10
    hi = math.ceil((max(float(r["high"]) for r in focus)+7)/10)*10
    im = Image.new("RGB", (1900, 1510), BG)
    d = ImageDraw.Draw(im)
    text(d,(65,32),"实际计算前后｜确认在 C，边界必须落在此前 A",43)
    text(d,(65,101),"灰线＝输入 L0 seg；粗线＝输出走势；绿色区域＝该次实际选中的中枢；橙色＝A / C",26,MUTED)
    text(d,(65,151),f"同一 1000 seg 输入；原始编号 {begin+4727}–{end+4727}；上下两图使用相同横纵坐标",26,MUTED)
    for i,(units,roles,title,color) in enumerate([
        (old_units,old_roles,"修改前 V4：原分区",BLUE),
        (new_units,new_roles,"修改后 V5：加入反向三类点边界后重新分区",GREEN)]):
        draw_panel(d,base=215+i*515,rows=rows,units=units,roles=roles,begin=begin,end=end,lo=lo,hi=hi,title=title,color=color,events=events)
    ev=events[0]
    paragraph(d,(65,1260),f"中枢 ZD={ev['center_zd']:.2f}；C={confirm+4727}，反弹最高价 {ev['confirmation_price']:.2f} < ZD；"
              f"A={cut+4727}，此前最高价 {ev['cut_extreme_price']:.2f}。\n"
              "A / C 为 V5 重算后保留且经审计的来源事件；它们在上图仅用于对照定位。",1770,27,INK)
    text(d,(65,1355),"规则：V4 role_reallocation → V5 third_bsp_boundaries；数据来源：离线 input_l0.json",24,MUTED)
    text(d,(65,1398),f"输入 SHA256：{hashlib.sha256(source.read_bytes()).hexdigest()}",23,MUTED)
    text(d,(65,1441),"这是实际计算输出；局部前后图不等于整条时间分析规则已得到证明。",24,MUTED)
    im.save(OUT / "02-real-partition-before-after.png")


def synthetic_comparisons():
    import math
    old = load_json(ROOT / "var/ver9_third_bsp_evidence/before.json")
    new = load_json(ROOT / "var/ver9_third_bsp_evidence/after.json")
    old_map={c["name"]:c for c in old["cases"]}
    for count,case in enumerate(new["cases"],3):
        previous=old_map[case["name"]]
        rows=case["rows"]
        if rows != previous["rows"]:
            raise ValueError(f"Different inputs for {case['name']}")
        begin,end=int(rows[0]["idx"]),int(rows[-1]["idx"])
        lo=min(float(r.get("low",min(r["p1"],r["p2"]))) for r in rows)
        hi=max(float(r.get("high",max(r["p1"],r["p2"]))) for r in rows)
        margin=max(1,(hi-lo)*.12)
        lo,hi=lo-margin,hi+margin
        im=Image.new("RGB",(1900,1500),BG)
        d=ImageDraw.Draw(im)
        text(d,(65,32),f"合成输入的实际计算｜{case['name']}",40)
        text(d,(65,101),"相同输入、相同区间、相同坐标；绿色区域为实际角色中枢，灰线为输入，粗线为分区",26,MUTED)
        for i,(item,title,color) in enumerate([(previous,"修改前 V4",BLUE),(case,"修改后 V5",GREEN)]):
            role=item.get("role_payload")
            roles=item.get("roles") or ([{"local_range":[begin,end],"role_payload":role}] if role else [])
            draw_panel(d,base=195+i*510,rows=rows,units=item["partition"],roles=roles,begin=begin,end=end,lo=lo,hi=hi,title=title,color=color,events=item.get("events",[]))
        descriptions=[]
        for ev in case.get("events",[]):
            relation="同向，允许延续" if ev.get("relation_to_walk")=="same_direction" else f"反向，A={ev.get('cut_extreme_global_idx')}"
            descriptions.append(f"{ev['event_type']}：C={ev['confirm_global_idx']}；{relation}")
        paragraph(d,(65,1225),"；".join(descriptions) or "该输入未确认有效三类点；具体分区见实际输出。",1750,28,INK)
        text(d,(65,1340),"规则："+str(old["rule_version"]),23,MUTED)
        text(d,(65,1385),"规则："+str(new["rule_version"]),23,MUTED)
        text(d,(65,1430),"来源：before.json / after.json 的合成 rows。非市场样本；并非手绘预期结果。",24,MUTED)
        im.save(OUT / f"{count:02d}-synthetic-{case['name']}.png")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--implemented", action="store_true")
    parser.add_argument("--actual", action="store_true")
    args = parser.parse_args()
    framework(args.implemented)
    if args.actual:
        real_comparison()
        synthetic_comparisons()
    print(OUT)
