from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from build_rule_change_visuals import Image,ImageDraw,text,paragraph,arrow,BG,BLUE,GREEN,MUTED,ORANGE
out=Path(__file__).resolve().parents[1]/'var/ver9_l1_whole_priority_delivery';out.mkdir(parents=True,exist_ok=True)
after='--after' in sys.argv
im=Image.new('RGB',(1900,1410),BG);d=ImageDraw.Draw(im)
text(d,(65,28),('实施后' if after else '实施前定位')+'｜L1 合法整体优先，重新比较全部候选切法',41)
text(d,(65,96),'蓝色＝本轮'+('已修改' if after else '拟修改')+'节点；灰色＝沿用；橙色＝范围与待验证限制。',27,MUTED)
nodes=[('01','原始 L0 seg 输入','价格、方向、确认状态'),('02','根 L0 候选枚举','维持现有端点政策'),('03','根 L0 角色可行性预检','维持既有快捷拒绝证明'),('04','根 L0 完整 V2 角色解释','中枢、最大成员、角色保护均保留'),('05','根 L0 硬规则检查','九成员 / DD/GG / 三类点及返回保护'),('06','根 L0 精确 DP','覆盖 → 最少走势 → 极值质量'),('07','根 L0 最终审计','维持 V13 规则'),('08','递归与交付：L1 最少合法分区','全候选比较 → 精确 DP → 正式审计')]
for i,(num,title,note) in enumerate(nodes):
 y=195+i*126;col=BLUE if num=='08' else MUTED;d.rounded_rectangle((65,y,910,y+104),radius=8,fill='white',outline=col,width=2);text(d,(85,y+15),num,28,col);text(d,(155,y+14),title,29);text(d,(155,y+62),note,24,MUTED)
 if i<7:arrow(d,(480,y+108),(480,y+123),MUTED,2)
text(d,(970,195),'04 子节点：本轮均未修改',30,MUTED)
paragraph(d,(970,250),'04a 反向三段共同重叠\n04b 最大成对成员\n04c 同簇角色选择\n04d 起始 / 连接 / 跨解释保护',825,28)
text(d,(970,445),'08 内的程序执行顺序',30,BLUE)
paragraph(d,(970,500),'L0 正式走势投影为 L1 seg\n→ 重新比较完整区间的候选起止\n→ 保留 L1 中枢硬规则和 V12 端点资格\n→ 精确 DP：完整覆盖、少走势、极值同分\n→ 独立审计，再投影到 L2+',830,27)
text(d,(970,790),'seg 时间顺序（与执行顺序分开）',30,GREEN)
paragraph(d,(970,847),'输入按 seg 1 → 2 → 3 → … 排列。\n规则求解使用完整快照，可能重选早先切口。\n这不是逐段实时确认状态机。',825,27)
text(d,(970,1010),'范围和限制',30,ORANGE)
paragraph(d,(970,1065),'只改 L1 选择优先级；L0 / L2+ 自身规则保留。\n不以旧切口或 frozen 标签代替真实结构约束。\n不能通过新增残段或 pending 降低走势数量。',825,26)
text(d,(65,1270),'规则目标：合法整段优先于多个合法短段；端点与结构条件先检查，合格候选再比较。',27,BLUE)
text(d,(65,1330),'来源：用户确认的 L1 三段 / 一段图例；V13 → V14；框架编号沿用前轮 01–08 与 04a–04d。',25,MUTED)
im.save(out/('framework-after.png' if after else 'framework-before.png'))
