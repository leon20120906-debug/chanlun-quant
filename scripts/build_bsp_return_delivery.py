"""Actual same-input L0 partitions and the new explicit return guard."""
from pathlib import Path
import json,sys,html,collections
sys.path.insert(0,str(Path(__file__).resolve().parent))
from build_rule_change_visuals import Image,ImageDraw,text,paragraph,dashed,BG,INK,MUTED,BLUE,GREEN,ORANGE,GRID
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'var/ver9_bsp_return_guard'
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def payload(b):return next(e['payload'] for e in b['analysis_report']['levels'] if e['level']=='L0')
def bounds(p):return {u['start_seg_idx']-1 for u in p['final_units']}|{u['end_seg_idx'] for u in p['final_units']}
def geometry(p):return [(u['unit_type'],u['start_seg_idx'],u['end_seg_idx'],u['direction'],u.get('start_price'),u.get('end_price')) for u in p['final_units']]
def draw(bp,ap,rows,lo_idx,hi_idx,filename,witness,before_revision,after_revision,synthetic=False):
 rr=[r for r in rows if lo_idx<=r['idx']<=hi_idx];by={r['idx']:r for r in rr};prices=[r[k] for r in rr for k in ['low','high']];lo=min(prices);hi=max(prices);pad=max((hi-lo)*.12,.5);lo-=pad;hi+=pad
 im=Image.new('RGB',(1820,1190),BG);d=ImageDraw.Draw(im)
 text(d,(50,24),('合成输入实算' if synthetic else '真实行情实算')+f'｜L0 seg {lo_idx}–{hi_idx} 修改前后',38)
 text(d,(50,83),'灰线：原始 seg；彩线：实际分区；绿框/虚线：原中枢固定范围；圆点：确认和返回。',24,MUTED)
 old=geometry(bp);new=geometry(ap)
 text(d,(50,128),'此例分区 '+('保持不变：旧规则已通过其他结构约束拆分。' if old==new else '发生实际变化，切口由完整合法候选图重新选择。'),25,GREEN)
 for n,(p,title,col) in enumerate([(bp,'V12 修改前',ORANGE),(ap,'V13 修改后',BLUE)]):
  top=245+n*400;bottom=top+245;x=lambda i:120+(i-(lo_idx-1))/(hi_idx-lo_idx+1)*1550;y=lambda v:bottom-(float(v)-lo)/(hi-lo)*(bottom-top)
  text(d,(50,top-46),title,28,col)
  for j in range(5):
   v=lo+(hi-lo)*j/4;d.line((120,y(v),1670,y(v)),fill=GRID,width=1);text(d,(105,y(v)-8),f'{v:.2f}',18,MUTED,anchor='right')
  if witness:
   zd,zg=witness['center_zd'],witness['center_zg'];core=witness['core'];d.rectangle((x(core[0]-1),y(zg),x(core[-1]),y(zd)),fill='#d9ece3',outline=GREEN,width=2)
   for v in [zd,zg]:dashed(d,(x(core[0]-1),y(v)),(1670,y(v)),GREEN,1,6)
  for r in rr:d.line((x(r['idx']-1),y(r['p1']),x(r['idx']),y(r['p2'])),fill='#8b97a3',width=3)
  uu=[u for u in p['final_units'] if lo_idx<=u['start_seg_idx'] and u['end_seg_idx']<=hi_idx]
  for j,u in enumerate(uu):
   a,b=u['start_seg_idx'],u['end_seg_idx'];color=col if u['unit_type']=='walk' else MUTED
   d.line((x(a-1),y(by[a]['p1']),x(b),y(by[b]['p2'])),fill=color,width=5)
   dashed(d,(x(b),top),(x(b),bottom+10),color,1,5)
   text(d,((x(a-1)+x(b))/2,bottom+22+(j%2)*25),f'{a}–{b}',22,color,anchor='center')
  if witness:
   for tag,key,color in [('确认','confirm',BLUE),('返回','return',ORANGE)]:
    i=witness[key]
    if i in by:
     v=by[i]['low'] if witness['event_type']=='third_buy' else by[i]['high'];d.ellipse((x(i)-6,y(v)-6,x(i)+6,y(v)+6),fill=color)
     text(d,(x(i)+12,y(v)-32 if tag=='确认' else y(v)+14),f'{tag} {i}',22,color)
  stride=max(1,len(rr)//25)
  for r in rr:
   if (r['idx']-lo_idx)%stride==0:text(d,(x(r['idx']),bottom+82),str(r['idx']),17,MUTED,anchor='center')
  text(d,(1670,bottom+110),'seg 时间顺序 →',21,MUTED,anchor='right')
 text(d,(50,1037),('来源：此前 B 图合成价格；前后均为实际 classify_l0_whole_priority 输出。' if synthetic else '来源：同一 XAUUSD / 1M 的 5727 seg 输入；完整快照重算，原始 L0 序号。'),22,MUTED)
 text(d,(50,1080),'前：'+before_revision,19,MUTED);text(d,(50,1113),'后：'+after_revision,19,MUTED)
 text(d,(50,1150),'返回前可保留合法走势；不固定三买、返回或极值切口；本图不表示逐段实时确认算法。',23,MUTED)
 im.save(OUT/filename)
 return {'range':[lo_idx,hi_idx],'image':filename,'before':[v for v in old if lo_idx<=v[1] and v[2]<=hi_idx],'after':[v for v in new if lo_idx<=v[1] and v[2]<=hi_idx]}
def main():
 bb=read(ROOT/'var/ver9_l1_endpoint_guard/after/bundle.json');ab=read(OUT/'after/bundle.json');bp=payload(bb);ap=payload(ab);br=read(OUT/'before_scan.json');ar=read(OUT/'after_scan.json');rows=read(ROOT/'delivery/tests/fixtures/ver9_xauusd_l0.json')['segments'];common=bounds(bp)&bounds(ap)
 samples=[]
 for event in ['third_buy','third_sell']:
  f=next((f for f in br['outside_examples'] if f['event_type']==event),None)
  if f:samples.append(f)
 samples.extend(br['return_violations'][:2]);cases=[];used=set()
 for f in samples:
  start=max(i for i in common if i<f['walk_range'][0])+1;end=min(i for i in common if i>=f['return'])
  if (start,end) in used:continue
  used.add((start,end));cases.append(draw(bp,ap,rows,start,end,f'actual-l0-{start}-{end}.png',f,br['algorithm_revision'],ar['algorithm_revision']))
 sb=read(OUT/'synthetic_before.json');sa=read(OUT/'synthetic_after.json');sf={'core':[2,3,4],'center_zd':100,'center_zg':110,'event_type':'third_buy','confirm':6,'return':8}
 cases.append(draw(sb['payload'],sa['payload'],sb['rows'],1,11,'synthetic-b-actual.png',sf,br['algorithm_revision'],ar['algorithm_revision'],synthetic=True))
 s=read(OUT/'after/summary.json');compar={'before_version':bp['rule_version'],'after_version':ap['rule_version'],'source_sha256':br['source_sha256'],'same_l0_partition_geometry':geometry(bp)==geometry(ap),'before_walk_count':br['walk_count'],'after_walk_count':ar['walk_count'],'return_violations_before':br['violating_walk_count'],'return_violations_after':ar['violating_walk_count'],'exact_once':ar['exact_once'],'nonwalk_before':br['nonwalk_ranges'],'nonwalk_after':ar['nonwalk_ranges'],'candidate_rejections':ap['whole_priority_diagnostics'].get('candidate_rejection_counts',{}),'cases':cases,'full_contract':s['contract_validation'],'algorithm_revision':s['algorithm_revision'],'limitations':'Synthetic diagrams are labeled; unchanged actual partitions are not claimed as repaired defects. One historical fixture does not prove all inputs.'};(OUT/'comparison.json').write_text(json.dumps(compar,ensure_ascii=False,indent=2),encoding='utf-8')
 sections=['<h1>V13：三类点后返回中枢必须拆分</h1>','<p>根 L0 的已确认三买后，已确认反向 seg 触及 ZG 即要求拆分；三卖与 ZD 镜像。返回前仍允许同向走势延续，切口由合法候选图及精确 DP 选择。</p>','<img src="framework-after.png">','<details><summary>实施前定位图</summary><img src="framework-before.png"></details>']
 sections += ['<img src="'+c['image']+'">' for c in cases]
 sections += ['<p><a href="code_changes.diff">源码差异</a> · <a href="validation.json">验证记录</a></p>','<pre>'+html.escape(json.dumps({k:v for k,v in compar.items() if k!='cases'},ensure_ascii=False,indent=2))+'</pre>','<p>独立扫描沿用冻结 V12 的三类点识别，再按原始价格查返回，不读取 V13 返回证明标签。旧全量已无此类漏拆时，新规则是直接硬保护，不宣称修好了不存在的历史错误。</p>']
 (OUT/'report.html').write_text('<!doctype html><meta charset="utf-8"><title>V13 返回中枢规则</title><style>body{font-family:"Times New Roman",KaiTi,serif;max-width:1500px;margin:30px auto;background:#f6f8fb;font-size:22px;color:#142b42}img{width:100%;margin:20px 0}pre{font-family:"Times New Roman",KaiTi,serif;font-size:18px;white-space:pre-wrap}</style>'+''.join(sections),encoding='utf-8');print(json.dumps({k:v for k,v in compar.items() if k!='cases'},ensure_ascii=False))
if __name__=='__main__':main()
