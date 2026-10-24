from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from build_rule_change_visuals import Image,ImageDraw,text,paragraph,arrow,BG,BLUE,GREEN,MUTED,ORANGE
out=Path(__file__).resolve().parents[1]/'var/ver9_bsp_return_guard';out.mkdir(parents=True,exist_ok=True)
after='--after' in sys.argv
im=Image.new('RGB',(1900,1410),BG);d=ImageDraw.Draw(im)
text(d,(65,28),('实施后' if after else '实施前定位')+'｜根 L0 三类点确认后返回中枢必须拆分',41)
text(d,(65,96),'蓝色＝本轮'+('已修改' if after else '拟修改')+'节点；灰色＝沿用；橙色＝范围与待验证限制。',27,MUTED)
nodes=[('01','原始 L0 seg 输入','价格、方向、确认状态'),('02','根 L0 候选枚举','维持现有端点政策'),('03','根 L0 角色可行性预检','维持既有快捷拒绝证明'),('04','根 L0 完整 V2 角色解释','中枢、最大成员、角色保护均保留'),('05','根 L0 候选硬规则检查','新增：三类点后返回原中枢 → 拒绝整段'),('06','根 L0 精确 DP','覆盖 → 最少走势 → 极值质量'),('07','根 L0 最终审计','原始价格与角色重新检查，不依赖已存证明'),('08','递归与交付','返回越界作为硬失败；L1+自身规则保留')]
for i,(num,title,note) in enumerate(nodes):
 y=195+i*126;col=BLUE if num in ['05','07','08'] else MUTED;d.rounded_rectangle((65,y,910,y+104),radius=8,fill='white',outline=col,width=2);text(d,(85,y+15),num,28,col);text(d,(155,y+14),title,29);text(d,(155,y+62),note,24,MUTED)
 if i<7:arrow(d,(480,y+108),(480,y+123),MUTED,2)
text(d,(970,195),'04 子节点：本轮均未修改',30,MUTED)
paragraph(d,(970,250),'04a 反向三段共同重叠\n04b 最大成对成员\n04c 同簇角色选择\n04d 起始 / 连接 / 跨解释保护',825,28)
text(d,(970,445),'05 内的程序执行顺序',30,BLUE)
paragraph(d,(970,500),'已选 V2 角色的固定中枢\n→ 按全源确认上下文识别三买 / 三卖\n→ 查找确认后首个已确认的反向返回\n→ 候选若包含返回 seg，拒绝入图\n→ 完整合法候选图交精确 DP 选最少分区',830,27)
text(d,(970,790),'seg 时间顺序（与执行顺序分开）',30,GREEN)
paragraph(d,(970,847),'旧核心 → 离开 → 三买确认 → 再次返回。\n未确认的返回不触发；触碰 ZG / ZD 即算返回。\n程序按完整快照求解，不是逐段确认状态机。',825,27)
text(d,(970,1010),'范围和限制',30,ORANGE)
paragraph(d,(970,1065),'只改根 L0；既有 L1 端点规则保留。\n三买后未返回仍允许同向走势延续。\n切口不固定在三买、返回或极值点；\n未来返回不能提前拒绝尚未包含返回的候选。',825,26)
text(d,(65,1270),'排序保持：完整合法覆盖 → 走势数量最少 → 极值同分优先；返回不能改名为尾部绕过。',27,BLUE)
text(d,(65,1330),'来源：用户确认的 B 情形强制拆分；V12 → V13，框架编号沿用 01–08 与 04a–04d。',25,MUTED)
im.save(out/('framework-after.png' if after else 'framework-before.png'))
