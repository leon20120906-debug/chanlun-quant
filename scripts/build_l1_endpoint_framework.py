from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from build_rule_change_visuals import Image,ImageDraw,text,paragraph,arrow,BG,BLUE,GREEN,MUTED,ORANGE
out=Path(__file__).resolve().parents[1]/'var/ver9_l1_endpoint_guard';out.mkdir(parents=True,exist_ok=True)
after='--after' in sys.argv
im=Image.new('RGB',(1900,1410),BG);d=ImageDraw.Draw(im)
text(d,(65,28),('实施后' if after else '实施前定位')+'｜L1 三段放松、长走势仅两类全幅例外',41)
text(d,(65,96),'蓝色＝本轮'+('已修改' if after else '拟修改')+'节点；灰色＝沿用；橙色＝范围与待验证限制。',27,MUTED)
nodes=[('01','原始 L0 seg 输入','价格、方向、确认状态'),('02','根 L0 候选枚举','维持现有端点政策'),('03','根 L0 角色可行性预检','维持既有快捷拒绝证明'),('04','根 L0 完整 V2 角色解释','中枢、最大成员、角色保护均保留'),('05','根 L0 硬规则检查','九成员 / DD/GG / 反向三类点'),('06','根 L0 精确 DP','覆盖 → 最少走势 → 极值质量'),('07','根 L0 最终审计','维持 V11 规则'),('08','递归与交付：L1 端点路径','候选资格 → 分区修复 → 正式审计')]
for i,(num,title,note) in enumerate(nodes):
 y=195+i*126;col=BLUE if num=='08' else MUTED;d.rounded_rectangle((65,y,910,y+104),radius=8,fill='white',outline=col,width=2);text(d,(85,y+15),num,28,col);text(d,(155,y+14),title,29);text(d,(155,y+62),note,24,MUTED)
 if i<7:arrow(d,(480,y+108),(480,y+123),MUTED,2)
text(d,(970,195),'04 子节点：本轮均未修改',30,MUTED)
paragraph(d,(970,250),'04a 反向三段共同重叠\n04b 最大成对成员\n04c 同簇角色选择\n04d 起始 / 连接 / 跨解释保护',825,28)
text(d,(970,445),'08 内的程序执行顺序',30,BLUE)
paragraph(d,(970,500),'L0 正式走势投影为 L1 seg\n→ 按视觉端点统一计算极值与全幅覆盖\n→ 3 seg 放松；5+ 双端极值或首 / 末全幅例外\n→ 对其他不合格长走势重新选择合法分区\n→ 正式审计，再投影到 L2+',830,27)
text(d,(970,790),'seg 时间顺序（与执行顺序分开）',30,GREEN)
paragraph(d,(970,847),'输入按 seg 1 → 2 → 3 → … 排列。\n规则求解使用完整快照，可能重选早先切口。\n这不是逐段实时确认状态机。',825,27)
text(d,(970,1010),'范围和限制',30,ORANGE)
paragraph(d,(970,1065),'只改 L1 端点语义；L2+ 接收变化后的输入，\n自身端点规则保留。中枢合法性不会因端点例外免检。\n实际结果见同输入前后图；示意图不作为实测证据。',825,26)
text(d,(65,1270),'规则目标：3 seg 极值优先；5+ 仅首段全幅 + 起点极值，或末段全幅 + 终点极值。',27,BLUE)
text(d,(65,1330),'来源：用户确认的 A / B / C 端点方案；框架编号沿用前轮 01–08 与 04a–04d。',25,MUTED)
im.save(out/('framework-after.png' if after else 'framework-before.png'))
