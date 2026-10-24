"""Actual same-input before/after L1 output for whole-priority delivery."""
from pathlib import Path
import sys,json,html,difflib
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'var/ver9_l1_paired_members_delivery'
sys.path.insert(0,str(ROOT/'scripts'))
from build_rule_change_visuals import Image,ImageDraw,text,dashed,arrow,BG,INK,MUTED,BLUE,GREEN,ORANGE,GRID
sys.path.insert(0,str(ROOT/'delivery/src'))
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks

def read(p):return json.loads(p.read_text(encoding='utf-8'))
def lev(report,level):return next(e for e in report['levels'] if e['level']==level)
def geom(payload):return [(u['unit_type'],u['start_seg_idx'],u['end_seg_idx'],u.get('direction'),u.get('start_price'),u.get('end_price')) for u in payload['final_units']]
def bounds(payload):return {u['start_seg_idx']-1 for u in payload['final_units']}|{u['end_seg_idx'] for u in payload['final_units']}
def walk_count(payload):return sum(u['unit_type']=='walk' for u in payload['final_units'])

def draw(before,after,ba,aa,start,end,oldrev,newrev):
 rows=[r for r in before['segments'] if start<=r['idx']<=end];by={r['idx']:r for r in rows};values=[r[k] for r in rows for k in ('low','high')];lo,hi=min(values),max(values);pad=max(1,(hi-lo)*.12);lo-=pad;hi+=pad
 im=Image.new('RGB',(1900,1250),BG);d=ImageDraw.Draw(im)
 text(d,(55,25),f'真实 L1 {start}–{end}｜相同输入，实际分区前后对照',40)
 oldunits=[u for u in before['final_units'] if start<=u['start_seg_idx'] and u['end_seg_idx']<=end];newunits=[u for u in after['final_units'] if start<=u['start_seg_idx'] and u['end_seg_idx']<=end]
 text(d,(55,89),f'本窗口走势：{sum(u["unit_type"]=="walk" for u in oldunits)} → {sum(u["unit_type"]=="walk" for u in newunits)}；切口取自两次完整正式输出，不是局部替代猜测。',25,MUTED)
 for n,(payload,audit,title,col) in enumerate([(before,ba,'V14 修改前',ORANGE),(after,aa,'V15 修改后',BLUE)]):
  top=222+n*450;bottom=top+260;x=lambda i:155+(i-start+1)/(end-start+1)*1595;y=lambda v:bottom-(v-lo)/(hi-lo)*(bottom-top)
  text(d,(55,top-54),title,29,col)
  for j in range(5):
   v=lo+(hi-lo)*j/4;d.line((155,y(v),1750,y(v)),fill=GRID,width=1);text(d,(135,y(v)-9),f'{v:.2f}',20,MUTED,anchor='right')
  for rec in audit['unit_audits']:
   if rec.get('status') not in ('pass','fail'):continue
   if not(start<=rec['start_seg_idx'] and rec['end_seg_idx']<=end):continue
   for c in rec.get('centers',[]):
    a,b=c['start_seg_idx'],c['end_seg_idx'];d.rectangle((x(a-1),y(c['zg']),x(b),y(c['zd'])),fill='#d4e9df',outline=GREEN,width=2)
  for r in rows:
   d.line((x(r['idx']-.5),y(r['low']),x(r['idx']-.5),y(r['high'])),fill='#c4cbd2',width=2)
   d.line((x(r['idx']-1),y(r['p1']),x(r['idx']),y(r['p2'])),fill='#8995a1',width=3)
  units=oldunits if n==0 else newunits
  for j,u in enumerate(units):
   a,b=u['start_seg_idx'],u['end_seg_idx'];color=col if u['unit_type']=='walk' else MUTED
   arrow(d,(x(a-1),y(by[a]['p1'])),(x(b),y(by[b]['p2'])),color,5)
   dashed(d,(x(b),top),(x(b),bottom+8),color,1,7)
   label=f'{a}–{b}' if u['unit_type']=='walk' else f'{a}–{b} {u["unit_type"]}'
   text(d,((x(a-1)+x(b))/2,bottom+22+(j%2)*28),label,23,color,anchor='center')
  stride=max(1,len(rows)//24)
  for r in rows:
   if (r['idx']-start)%stride==0:text(d,(x(r['idx']-.5),bottom+93),str(r['idx']),19,MUTED,anchor='center')
  text(d,(1750,bottom+121),'L1 输入 seg 时间顺序 →',22,MUTED,anchor='right')
 text(d,(55,1094),'来源：同一 XAUUSD / 1M 的 5727 seg 完整输入，递推 L1；前后横纵坐标相同。',24,MUTED)
 text(d,(55,1134),'灰折线＝p1/p2；细灰线＝各 seg 原始高低范围；绿色＝本方案审计中枢；彩箭头＝实际走势。',23,MUTED)
 text(d,(55,1177),'前：'+oldrev,19,MUTED);text(d,(55,1210),'后：'+newrev,19,MUTED)
 name=f'actual-l1-{start}-{end}.png';im.save(OUT/name)
 return {'range':[start,end],'image':name,'before':[[u['start_seg_idx'],u['end_seg_idx'],u['unit_type']] for u in oldunits],'after':[[u['start_seg_idx'],u['end_seg_idx'],u['unit_type']] for u in newunits]}

def main():
 br=read(ROOT/'var/ver9_l1_whole_priority_delivery/after/formal_report.json');ar=read(OUT/'after/formal_report.json');bs=read(ROOT/'var/ver9_l1_whole_priority_delivery/after/summary.json');ats=read(OUT/'after/summary.json');bp=lev(br,'L1')['payload'];ap=lev(ar,'L1')['payload']
 assert [(r['idx'],r['p1'],r['p2'],r['low'],r['high']) for r in bp['segments']]==[(r['idx'],r['p1'],r['p2'],r['low'],r['high']) for r in ap['segments']]
 ba=read(ROOT/'var/ver9_l1_whole_priority_delivery/after_l1_audit.json');aa=audit_final_same_level_walks(ap)
 (OUT/'before_l1_audit.json').write_text(json.dumps(ba,ensure_ascii=False,indent=2),encoding='utf-8');(OUT/'after_l1_audit.json').write_text(json.dumps(aa,ensure_ascii=False,indent=2),encoding='utf-8')
 common=bounds(bp)&bounds(ap);cases=[];used=set()
 for a,b in [(113,121),(31,45),(323,333),(251,293)]:
  start=max(v for v in common if v<a)+1;end=min(v for v in common if v>=b)
  if (start,end) in used:continue
  used.add((start,end));cases.append(draw(bp,ap,ba,aa,start,end,bs['algorithm_revision'],ats['algorithm_revision']))
 same_l0=geom(lev(br,'L0')['payload'])==geom(lev(ar,'L0')['payload']);flat=lambda p:[i for u in p['final_units'] for i in u['segment_indices']]
 levels={e['level']:{'before_walk_count':walk_count(lev(br,e['level'])['payload']) if any(o['level']==e['level'] for o in br['levels']) else None,'after_walk_count':walk_count(e['payload']),'after_projection_count':e['output_segment_count']} for e in ar['levels']}
 comp={'algorithm_revision':ats['algorithm_revision'],'l0_geometry_same':same_l0,'l1_same_coverage':flat(bp)==flat(ap),'l1_before_walk_count':walk_count(bp),'l1_after_walk_count':walk_count(ap),'l1_before_audit_failures':ba['fail_count'],'l1_after_audit_failures':aa['fail_count'],'nonwalk_before':[(u['unit_type'],u['start_seg_idx'],u['end_seg_idx']) for u in bp['final_units'] if u['unit_type']!='walk'],'nonwalk_after':[(u['unit_type'],u['start_seg_idx'],u['end_seg_idx']) for u in ap['final_units'] if u['unit_type']!='walk'],'levels':levels,'contract':ats['contract_validation'],'elapsed_seconds':ats['elapsed_seconds'],'cases':cases}
 (OUT/'comparison.json').write_text(json.dumps(comp,ensure_ascii=False,indent=2),encoding='utf-8')
 changed=[];diff=[];before=OUT/'source_before'
 for f in sorted((ROOT/'delivery/src').rglob('*.py')):
  rel=f.relative_to(ROOT/'delivery/src');old=before/rel;oldtext=old.read_text(encoding='utf-8') if old.exists() else '';new=f.read_text(encoding='utf-8')
  if oldtext!=new:changed.append('delivery/src/'+rel.as_posix());diff.extend(difflib.unified_diff(oldtext.splitlines(True),new.splitlines(True),fromfile='V14/'+str(rel),tofile='V15/'+str(rel)))
 for rel in ['tests/ver9/test_whole_priority.py','AGENTS.md','CODEX_HANDOFF.md']:
  old=OUT/'files_before'/rel;new=ROOT/rel
  if old.read_bytes()!=new.read_bytes():changed.append(rel);diff.extend(difflib.unified_diff(old.read_text(encoding='utf-8').splitlines(True),new.read_text(encoding='utf-8').splitlines(True),fromfile='before/'+rel,tofile='after/'+rel))
 (OUT/'changed_files.json').write_text(json.dumps(changed,ensure_ascii=False,indent=2),encoding='utf-8');(OUT/'code_changes.diff').write_text(''.join(diff),encoding='utf-8')
 body=['<h1>V15：L1 延伸成员成对确认</h1>','<p>以下为相同输入的完整正式前后结果。延伸的两段都触及固定核心区间，才一起计入成员；未配对段不扩大 DD/GG。候选与正式审计同步，原有最少走势优先保持。</p>']
 body += ['<img src="'+c['image']+'">' for c in cases]
 body += ['<details><summary>完整分析框架：改动定位与执行顺序</summary><img src="framework-before.png"><img src="framework-after.png"></details>','<p><a href="validation.json">验证记录</a> · <a href="code_changes.diff">修改差异</a> · <a href="comparison.json">实际比较数据</a></p>','<pre>'+html.escape(json.dumps({k:v for k,v in comp.items() if k!='cases'},ensure_ascii=False,indent=2))+'</pre>','<p>L2+ 自身规则未改，输出会随 L1 投影变化。当前结果是一次完整快照；不是逐段确认、不重绘或所有未来输入完备性的证明。</p>']
 (OUT/'report.html').write_text('<!doctype html><meta charset="utf-8"><title>L1 延伸成员成对确认</title><style>body{font-family:"Times New Roman",KaiTi,serif;max-width:1600px;margin:30px auto;background:#f6f8fb;color:#142b42;font-size:23px}img{width:100%;margin:20px 0}pre{font-family:"Times New Roman",KaiTi,serif;font-size:18px;white-space:pre-wrap}</style>'+''.join(body),encoding='utf-8')
 print(json.dumps({k:v for k,v in comp.items() if k!='cases'},ensure_ascii=False))
if __name__=='__main__':
 import os
 os.environ['CHAN_L0_RULESET']='ver9'
 main()
