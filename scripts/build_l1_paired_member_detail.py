"""Draw actual V14/V15 member envelopes on the accepted common L1 input."""
from pathlib import Path
import json,sys
from collections import Counter
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'var/ver9_l1_paired_members_delivery'
sys.path.insert(0,str(ROOT/'scripts'))
from build_rule_change_visuals import Image,ImageDraw,text,dashed,BG,GREEN,BLUE,ORANGE,MUTED,GRID
read=lambda p:json.loads(p.read_text(encoding='utf-8'))
br=read(ROOT/'var/ver9_l1_whole_priority_delivery/after/formal_report.json');ar=read(OUT/'after/formal_report.json')
level=lambda r:next(x['payload'] for x in r['levels'] if x['level']=='L1')
bp,ap=level(br),level(ar)
ba=read(OUT/'before_l1_audit.json');aa=read(OUT/'after_l1_audit.json')
centers=lambda a:[c for u in a['unit_audits'] for c in u.get('centers',[])]
bcs,acs=centers(ba),centers(aa)
bc=next(c for c in bcs if c['core_segment_indices']==[116,117,118]);ac=next(c for c in acs if c['core_segment_indices']==[116,117,118])
rows=[r for r in bp['segments'] if 115<=r['idx']<=121]
signature=lambda seq:[tuple(r[k] for k in ('idx','p1','p2','low','high')) for r in seq]
assert signature(rows)==signature([r for r in ap['segments'] if 115<=r['idx']<=121])
lo=min(r['low'] for r in rows)-30;hi=max(r['high'] for r in rows)+35
im=Image.new('RGB',(1900,1230),BG);d=ImageDraw.Draw(im)
text(d,(55,28),'119 离开、120 回抽不返｜实际程序修改前后',40)
text(d,(55,90),'相同 L1 输入 115–121；绿色为成员 DD/GG，深绿带为固定核心 ZD/ZG。',26,MUTED)
for n,(c,title,col) in enumerate([(bc,'V14 修改前：119 被单独计入成员',ORANGE),(ac,'V15 修改后：119 / 120 均不计入延伸成员',BLUE)]):
 top=218+n*430;bottom=top+265
 x=lambda i:160+(i-114)/7*1550
 y=lambda v:bottom-(v-lo)/(hi-lo)*265
 text(d,(55,top-62),title,30,col)
 for j in range(5):
  v=lo+(hi-lo)*j/4;d.line((160,y(v),1710,y(v)),fill=GRID,width=1);text(d,(140,y(v)-10),f'{v:.2f}',21,MUTED,anchor='right')
 a,b=c['start_seg_idx'],c['end_seg_idx']
 d.rectangle((x(a-1),y(c['gg']),x(b),y(c['dd'])),fill='#e3efe8',outline=GREEN,width=3)
 d.rectangle((x(115),y(c['zg']),x(118),y(c['zd'])),fill='#bcd9c9',outline=GREEN,width=2)
 dashed(d,(x(118),y(c['zg'])),(1710,y(c['zg'])),GREEN,2,8)
 for r in rows:
  color=GREEN if r['idx'] in c['segment_indices'] else (BLUE if r['idx']==119 else ORANGE if r['idx']==120 else MUTED)
  d.line((x(r['idx']-.5),y(r['low']),x(r['idx']-.5),y(r['high'])),fill='#b6bfc9',width=2)
  d.line((x(r['idx']-1),y(r['p1']),x(r['idx']),y(r['p2'])),fill=color,width=5)
  text(d,(x(r['idx']-.5),bottom+22),str(r['idx']),23,color,anchor='center')
 text(d,(1715,y(c['zg'])-9),f'ZG {c["zg"]:.2f}',21,GREEN)
 text(d,(185,bottom+65),f'成员 {c["segment_indices"]}；DD/GG {c["dd"]:.2f} / {c["gg"]:.2f}；离开 seg {c["leave_seg_idx"]}',25,col)
 text(d,(x(120)+14,y(rows[5]['p2'])-12),'120 低点 3283.65 > ZG',22,ORANGE)
text(d,(55,1080),'来源：同一 XAUUSD / 1M、5727 seg 完整离线重算；中枢取自各版本正式审计。',24,MUTED)
text(d,(55,1120),'这是成员归属的局部放大；完整走势切口另见全区间前后图。前后横纵坐标一致。',24,MUTED)
for n,p in enumerate([ROOT/'var/ver9_l1_whole_priority_delivery/after/summary.json',OUT/'after/summary.json']):
 text(d,(55,1160+n*30),('前：' if n==0 else '后：')+read(p)['algorithm_revision'],18,MUTED)
im.save(OUT/'actual-member-119-120.png')
e={'before':bc,'after':ac,'before_member_histogram':dict(Counter(len(c['segment_indices']) for c in bcs)),'after_member_histogram':dict(Counter(len(c['segment_indices']) for c in acs))}
(OUT/'member_comparison.json').write_text(json.dumps(e,ensure_ascii=False,indent=2),encoding='utf-8')
p=OUT/'report.html';s=p.read_text(encoding='utf-8');s=s.replace('<h1>','<img src="actual-member-119-120.png"><h1>',1);p.write_text(s,encoding='utf-8')
print(json.dumps(e,ensure_ascii=False))
