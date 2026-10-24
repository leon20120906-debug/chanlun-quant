"""Synthetic fixed-core illustration, not a before/after engine result."""
from pathlib import Path
import json,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from build_rule_change_visuals import Image,ImageDraw,text,paragraph,dashed,arrow,BG,INK,MUTED,BLUE,GREEN,ORANGE,RED,GRID
OUT=Path(__file__).resolve().parents[1]/'var/ver9_center_return_discussion';OUT.mkdir(parents=True,exist_ok=True)
A=[90,112,100,110,100,122,105,128,106,118,103,125]
B=[90,112,100,110,100,122,114,128,106,118,103,125]
im=Image.new('RGB',(1780,1480),BG);d=ImageDraw.Draw(im)
text(d,(50,28),'要区分：持续回到旧中枢，还是三买成立后再次返回',39)
text(d,(50,88),'人工示意；两图仅 seg 6 的回抽低点不同。不是实际行情，也不是代码修改前后结果。',25,MUTED)
text(d,(50,129),'固定旧核心为 seg 2–4，ZD = 100，ZG = 110；所有示意 seg 均假设已确认。',25,MUTED)
for n,(values,title,col) in enumerate([(A,'A｜回抽仍入中枢：没有确认三买',GREEN),(B,'B｜先确认三买，再重新跌回旧中枢',BLUE)]):
 base=195+n*535;top=base+76;bottom=base+345
 x=lambda v:130+v/11*1530
 y=lambda v:bottom-(v-86)/(133-86)*(bottom-top)
 text(d,(55,base),title,31,col)
 d.rectangle((x(1),y(110),x(11),y(100)),fill='#edf4f0')
 d.rectangle((x(1),y(110),x(4),y(100)),fill='#d2e9df',outline=GREEN,width=2)
 for val in [90,100,110,120,130]:
  dashed(d,(130,y(val)),(1660,y(val)),GREEN if val in [100,110] else GRID,1,7)
  text(d,(112,y(val)-10),str(val),21,MUTED,anchor='right')
 text(d,(1668,y(110)-13),'ZG',22,GREEN);text(d,(1668,y(100)-9),'ZD',22,GREEN)
 for i in range(1,12):
  color=GREEN if 2<=i<=4 else '#8794a0'
  if i in [5,6,7,8]:color=col if i<8 else ORANGE
  d.line((x(i-1),y(values[i-1]),x(i),y(values[i])),fill=color,width=5 if i in [6,8] else 3)
 for i in range(12):
  d.ellipse((x(i)-3,y(values[i])-3,x(i)+3,y(values[i])+3),fill=MUTED)
 for i in range(1,12):text(d,((x(i-1)+x(i))/2,bottom+14),str(i),21,MUTED,anchor='center')
 text(d,(1660,bottom+43),'seg 时间顺序 →',22,MUTED,anchor='right')
 text(d,((x(1)+x(4))/2,y(100)+16),'旧核心 2–4',22,GREEN,anchor='center')
 if n==0:
  text(d,(x(6)-35,y(126)),'105 ≤ 110，回抽入中枢',24,GREEN,anchor='center')
  text(d,(x(6)+30,y(105)+17),'回到中枢',24,GREEN)
  yy=bottom+81;d.line((x(1),yy,x(10),yy),fill=GREEN,width=5)
  for z in [1,10]:d.line((x(z),yy-7,x(z),yy+7),fill=GREEN,width=3)
  text(d,((x(1)+x(10))/2,yy+17),'固定此核心：2–4 + (5,6) + (7,8) + (9,10) = 9 个连续成员',25,GREEN,anchor='center')
 else:
  d.ellipse((x(6)-7,y(114)-7,x(6)+7,y(114)+7),fill=BLUE)
  text(d,(x(6)-12,y(132)),'三买 B：114 > 110',25,BLUE,anchor='center')
  d.ellipse((x(8)-7,y(106)-7,x(8)+7,y(106)+7),fill=ORANGE)
  text(d,(x(8)+20,y(106)+17),'D：106，再次返回',24,ORANGE)
  yy=bottom+81
  d.line((x(1),yy,x(4),yy),fill=GREEN,width=5)
  text(d,((x(1)+x(4))/2,yy+17),'旧核心：3 成员',25,GREEN,anchor='center')
  d.line((x(5),yy,x(7),yy),fill=RED,width=3)
  text(d,((x(5)+x(7))/2,yy+17),'连续性已中断',25,RED,anchor='center')
  d.line((x(7),yy,x(10),yy),fill=ORANGE,width=5)
  text(d,((x(7)+x(10))/2,yy+17),'后续 8–10：另查归属',25,ORANGE,anchor='center')
text(d,(55,1285),'主要防止：把 B 图隔开的震荡补回旧中枢，误算成员数，或吞掉后续独立结构。',29,INK)
text(d,(55,1340),'旧中枢成员停止延伸 ≠ 整段上升走势必须结束；后续重叠也不自动等于一个新中枢。',27,BLUE)
text(d,(55,1393),'A 的九成员针对固定核心解释，最终是否拆分仍须检查其他合法解释；本图不预判最终切口。',24,MUTED)
text(d,(55,1435),'当前 V12 已有连续性中断保护；是否仍有实际误归属，尚无真实案例证实。本次未修改规则代码。',24,MUTED)
im.save(OUT/'continuous-vs-return.png')
(OUT/'example.json').write_text(json.dumps({'kind':'synthetic_fixed_core_explanation','current_rule':'ver9_legal_whole_priority_v12_l1_endpoint_guard','core_segments':[2,3,4],'zd':100,'zg':110,'continuous':A,'third_buy_then_return':B,'limits':'Not actual engine output; no claim of an observed defect or mandatory global partition.'},ensure_ascii=False,indent=2),encoding='utf-8')
print(OUT/'continuous-vs-return.png')
