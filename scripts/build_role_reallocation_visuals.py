"""Render the bounded role-reallocation change and its saved evidence."""
import json
import math
from PIL import Image, ImageDraw
from build_rule_change_visuals import ROOT, BG, INK, MUTED, BLUE, GREEN, ORANGE, GRID, arrow, text, paragraph

OUT = ROOT / "var/ver9_role_reallocation_visuals"
BASE = ROOT / "var/ver9_role_reallocation_baseline/target_roles.json"
AFTER = ROOT / "var/ver9_role_reallocation_1000/target_roles.json"


def framework():
    OUT.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (1900, 1330), BG)
    d = ImageDraw.Draw(im)
    text(d, (65, 35), "改动定位｜允许重新分配，但不能把九成员藏进连接结构", 43)
    text(d, (65, 105), "蓝色为本次实施范围；绿色为用户已确定的边界；橙色为未纳入本次的规则。", 27, MUTED)
    nodes = [
        ("01", "输入 L0 seg", "连续性、方向、价格、确认状态"),
        ("02", "枚举完整候选范围", "端点 profile 不变"),
        ("03", "九成员角色可行性预检", "无可行分配才拒绝；可能成立则继续检查"),
        ("04", "枚举并选择角色分配", "起始 / 中枢 / 中间连接均需一致解释"),
        ("05", "按角色检查 → 合法候选图", "存在合法解释才允许整段进入候选图"),
        ("06", "精确 DP 选择完整分区", "先最少未覆盖段，再最少走势数"),
        ("07", "选中走势同规则复核", "最终输出与候选准入口径一致"),
        ("08", "L1+ 递归与交付", "高层级沿用 legacy"),
    ]
    for i, (num, title, note) in enumerate(nodes):
        y = 185 + i * 122
        active = num in {"03", "04", "05", "07"}
        d.rounded_rectangle((65,y,795,y+99), radius=9, fill="#e4effa" if active else "white", outline=BLUE if active else GRID, width=2)
        text(d, (83,y+18), num, 30, BLUE if active else MUTED)
        text(d, (150,y+15), title, 28)
        text(d, (150,y+59), note, 23, MUTED)
        if i<7: arrow(d, (420,y+102),(420,y+119), MUTED, 2)
    text(d, (865,190), "04 的具体变化", 34, BLUE)
    details = [
        ("04a", "核心资格", "连续三段有共同交集，核心方向与走势相反。"),
        ("04b", "成员与连接归属", "允许边界调整，所有 seg 角色恰好覆盖一次。"),
        ("04c", "选择合法解释", "最早首核不再锁死；先找可成立的整段解释。"),
        ("04d", "升级与冲突保护", "连接结构内部完整九成员也要拒绝；保留 DD/GG。"),
    ]
    for i,(num,title,note) in enumerate(details):
        y=254+i*110
        d.rounded_rectangle((865,y,1835,y+88), radius=8, fill="#edf1f5" if i==0 else "#e4effa")
        text(d,(885,y+14),num,27,BLUE)
        text(d,(980,y+12),title,28)
        text(d,(885,y+54),note,24,MUTED)
    text(d,(865,735),"已确定的两种情况",33,GREEN)
    paragraph(d,(865,789),"允许：起始 1 + 中枢 9 → 起始 3 + 中枢 7。\n不允许：把完整九成员中枢装入起始或连接结构。\n起始 / 连接内部有三段重叠，本身不是违规。",965,28)
    d.rounded_rectangle((865,963,1835,1087),radius=9,fill="#fff0da")
    text(d,(887,983),"本次不接入三买卖点，不改全局 DP 目标。",27,ORANGE)
    text(d,(887,1035),"这是快照角色解释，不能当作在线不重绘承诺。",25,ORANGE)
    text(d,(65,1215),"框架定位图：实际变化另附同输入前后图；是否成立由结构检查决定，不以走势变少作证明。",27,MUTED)
    im.save(OUT / "01-framework-role-reallocation.png")


def synthetic_comparison(before, after, name, filename, title):
    old = next(c for c in before["synthetic_cases"] if c["name"] == name)
    new = next(c for c in after["synthetic_cases"] if c["name"] == name)
    assert old["rows"] == new["rows"]
    rows = old["rows"]
    n = len(rows)
    low = min(r["low"] for r in rows)
    high = max(r["high"] for r in rows)
    im = Image.new("RGB", (1900, 1280), BG)
    d = ImageDraw.Draw(im)
    text(d,(65,35),title,42)
    text(d,(65,105),"同一组构造输入的实际程序解析；上下图相同坐标。蓝＝起始 / 连接，绿＝中枢，灰＝离开。",26,MUTED)
    for panel,(c,label) in enumerate(((old,"修改前"),(new,"修改后"))):
        p=c["role_payload"]
        top=260+panel*440
        bottom=top+220
        x=lambda i: 120+i/n*1655
        y=lambda v: bottom-(v-low)/(high-low)*205
        status="拒绝整段" if c["failures"] else "本套解释通过硬校验"
        text(d,(65,top-83),f"{label}：{status}",34,ORANGE if c["failures"] else GREEN)
        facts="；".join(f"中枢 {i+1}：{z['member_count']} 段" for i,z in enumerate(p["centers"]))
        text(d,(65,top-35),facts,26,MUTED)
        d.rectangle((120,top,1775,bottom),fill="white")
        for j in range(5):
            price=low+(high-low)*j/4
            d.line((120,y(price),1775,y(price)),fill=GRID)
            text(d,(107,y(price)-11),f"{price:g}",21,MUTED,"right")
        for center in p["centers"]:
            members=center["member_relative_offsets"]
            d.rectangle((x(members[0]),y(center["zg"]),x(members[-1]+1),y(center["zd"])),fill="#dbefe7",outline=GREEN,width=2)
        role_rows=p["segment_roles"]
        for i,r in enumerate(rows):
            role=role_rows[i]["role"]
            color=BLUE if role=="connector" else GREEN if role.startswith("center_") else MUTED
            d.line((x(i),y(r["p1"]),x(i+1),y(r["p2"])),fill=color,width=5)
            text(d,(x(i+.5),bottom+14),str(i+1),24,color,"center")
        runs=[]
        for i,r in enumerate(role_rows):
            group=("center",r.get("center_id")) if r["role"].startswith("center_") else (r["role"],None)
            if not runs or runs[-1][2]!=group: runs.append([i,i+1,group])
            else: runs[-1][1]=i+1
        for start,end,(role,center_id) in runs:
            color=GREEN if role=="center" else BLUE if role=="connector" else MUTED
            label=("中枢" if role=="center" else "起始" if start==0 and role=="connector" else "连接" if role=="connector" else "离开")
            d.rounded_rectangle((x(start)+2,bottom+53,x(end)-2,bottom+113),radius=4,fill=color)
            text(d,((x(start)+x(end))/2,bottom+72),f"{label} {end-start}",23,"white","center")
    text(d,(65,1169),"这是规则回归样例的实算结果，不是市场行情，也不代表全部真实分区均已验证。",26,MUTED)
    text(d,(65,1219),f"旧版本：{before['rule_version']}   →   新版本：{after['rule_version']}",21,MUTED)
    im.save(OUT / filename)


def real_partition_comparison():
    olddir=ROOT / "var/ver9_initial_center_1000"
    newdir=ROOT / "var/ver9_role_reallocation_1000"
    if not (newdir / "l0_partition.json").exists():
        return
    load=lambda p: json.loads(p.read_text(encoding="utf-8"))
    old,new=load(olddir/"l0_partition.json"),load(newdir/"l0_partition.json")
    os,ns=load(olddir/"summary.json"),load(newdir/"summary.json")
    assert os["source_file_sha256"]==ns["source_file_sha256"]
    cuts=lambda units: {units[0]["start_seg_idx"]-1} | {u["end_seg_idx"] for u in units}
    common=sorted(cuts(old)&cuts(new))
    choices=[]
    for left,right in zip(common,common[1:]):
        a=[u for u in old if left<u["start_seg_idx"] and u["end_seg_idx"]<=right]
        b=[u for u in new if left<u["start_seg_idx"] and u["end_seg_idx"]<=right]
        if len(a)>len(b) and all(u["unit_type"]=="walk" for u in a+b):
            choices.append((right-left,left,right,a,b))
    if not choices:
        (OUT/"real_comparison_status.json").write_text(json.dumps({"shorter_partition_found":False},indent=2),encoding="utf-8")
        return
    _,left,right,oldunits,newunits=min(choices)
    source=load(ROOT/"var/ver9_recent_1000_l0_l1/input_l0.json")["segments"]
    rows=[r for r in source if left<r["idx"]<=right]
    mapping={r["idx"]:r["source_global_idx"] for r in source}
    lo=min(r["low"] for r in rows)
    hi=max(r["high"] for r in rows)
    padding=max((hi-lo)*.1,1)
    lo,hi=lo-padding,hi+padding
    evidence={"source_sha256":os["source_file_sha256"],"global_range":[mapping[left+1],mapping[right]],
              "before_ranges":[[mapping[u["start_seg_idx"]],mapping[u["end_seg_idx"]]] for u in oldunits],
              "after_ranges":[[mapping[u["start_seg_idx"]],mapping[u["end_seg_idx"]]] for u in newunits],
              "before_fingerprint":os.get("algorithm_revision"),"after_fingerprint":ns.get("algorithm_revision")}
    (OUT/"real_partition_evidence.json").write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding="utf-8")
    im=Image.new("RGB",(1900,1270),BG)
    d=ImageDraw.Draw(im)
    text(d,(65,35),"真实行情复算｜同一完整范围的走势分区前后对比",43)
    text(d,(65,103),f"原始 seg {mapping[left+1]}—{mapping[right]}；上下坐标一致。灰色是原始价格，彩色直线是最终走势。",27,MUTED)
    colors=[BLUE,GREEN,"#855b9b",ORANGE]
    for panel,(units,label) in enumerate(((oldunits,"修改前"),(newunits,"修改后"))):
        top=240+panel*460
        bottom=top+260
        x=lambda idx:120+(idx-left)/(right-left)*1655
        y=lambda value:bottom-(value-lo)/(hi-lo)*(bottom-top)
        text(d,(65,top-66),f"{label}：{len(units)} 个走势",35,BLUE if panel==0 else GREEN)
        d.rectangle((120,top,1775,bottom),fill="white")
        for k in range(5):
            price=lo+(hi-lo)*k/4
            d.line((120,y(price),1775,y(price)),fill=GRID)
            text(d,(106,y(price)-10),f"{price:.1f}",22,MUTED,"right")
        for r in rows:
            d.line((x(r["idx"]-1),y(r["p1"]),x(r["idx"]),y(r["p2"])),fill="#a5b1bc",width=3)
            text(d,(x(r["idx"]-.5),bottom+15),str(mapping[r["idx"]]),22,MUTED,"center")
        by={r["idx"]:r for r in rows}
        for i,u in enumerate(units):
            a,b=u["start_seg_idx"],u["end_seg_idx"]
            color=colors[i%len(colors)]
            d.line((x(a-1),y(by[a]["p1"]),x(b),y(by[b]["p2"])),fill=color,width=6)
            for px,py in [(x(a-1),y(by[a]["p1"])),(x(b),y(by[b]["p2"]))]:
                d.ellipse((px-6,py-6,px+6,py+6),fill=color)
            d.rounded_rectangle((x(a-1)+2,bottom+57,x(b)-2,bottom+116),radius=5,fill=color)
            text(d,((x(a-1)+x(b))/2,bottom+75),f"{mapping[a]}—{mapping[b]}",24,"white","center")
    text(d,(65,1157),"区间按前后共同边界选取，所有原始段完整覆盖一次；这张图展示实算分区，非手工指定目标。",26,MUTED)
    text(d,(65,1210),"数据：最近 1000 段 XAUUSD 离线输入；价格和原始编号来自同一份文件。三买卖点本次仍未接入。",25,MUTED)
    im.save(OUT/"04-real-partition-before-after.png")


if __name__ == "__main__":
    framework()
    if AFTER.exists():
        before=json.loads(BASE.read_text(encoding="utf-8"))
        after=json.loads(AFTER.read_text(encoding="utf-8"))
        assert before["source_sha256"]==after["source_sha256"]
        synthetic_comparison(before,after,"entry_9_to_7","02-entry-before-after.png","实际变化｜起始结构吸收两段，中枢从 9 段变为 7 段")
        synthetic_comparison(before,after,"middle_9_to_7","03-middle-before-after.png","实际变化｜中间连接吸收两段，后一个中枢从 9 段变为 7 段")
        real_partition_comparison()
    print(OUT / "01-framework-role-reallocation.png")
