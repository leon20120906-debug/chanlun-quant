"""Same-input formal L1 endpoint comparison; no market connections."""
from pathlib import Path
import sys,json,hashlib,collections,html
sys.path.insert(0,str(Path(__file__).resolve().parent))
from build_rule_change_visuals import Image,ImageDraw,text,paragraph,dashed,BG,INK,MUTED,BLUE,GREEN,RED,ORANGE,GRID
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'var/ver9_l1_endpoint_guard'
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def save(name,obj):(OUT/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
def payload(report,level):return next(e['payload'] for e in report['levels'] if e['level']==level)
def audit(p):return p['fallback_repair']['after_audit']
def geom(units):return [(u.get('unit_type'),u['start_seg_idx'],u['end_seg_idx'],u.get('direction'),u.get('start_price'),u.get('end_price')) for u in units]
def boundary(units):return {u['start_seg_idx']-1 for u in units}|{u['end_seg_idx'] for u in units}
def compact(p):
 units=p['final_units'];atoms=[i for u in units for i in u.get('segment_indices',[])];a=audit(p)
 return {'walk_count':sum(u.get('unit_type')=='walk' for u in units),'unit_count':len(units),'residual_count':sum(u.get('unit_type') in ['residual','historical_prefix_residual'] for u in units),'pending_count':sum(u.get('unit_type')=='boundary_pending' for u in units),'audit_pass':a['pass_count'],'audit_fail':a['fail_count'],'endpoint_statuses':dict(collections.Counter(u.get('endpoint_audit',{}).get('status','none') for u in a['unit_audits'])),'exact_once_all_units':sorted(atoms)==sorted(s['idx'] for s in p['segments']) and len(set(atoms))==len(atoms),'nonwalk_ranges':[[u['unit_type'],u['start_seg_idx'],u['end_seg_idx']] for u in units if u.get('unit_type')!='walk'],'projection_blocked_walks':[[u['start_seg_idx'],u['end_seg_idx']] for u in units if u.get('unit_type')=='walk' and u.get('recursive_projection_blocked')],'failed_ranges':[[u['start_seg_idx'],u['end_seg_idx'],u['issue_types']] for u in a['failed_units']]}
def independent_endpoint_check(p):
 rows={s['idx']:s for s in p['segments']};failures=[];statuses=collections.Counter()
 for u in p['final_units']:
  if u.get('unit_type')!='walk':continue
  rr=[rows[i] for i in u['segment_indices']];count=len(rr)
  if count<5:statuses['short_allowed']+=1;continue
  lo=min(min(float(r['p1']),float(r['p2'])) for r in rr);hi=max(max(float(r['p1']),float(r['p2'])) for r in rr)
  eq=lambda a,b:abs(a-b)<=1e-10
  start,end=float(rr[0]['p1']),float(rr[-1]['p2']);up=u['direction']=='up'
  start_ok=eq(start,lo if up else hi);end_ok=eq(end,hi if up else lo)
  first_full=eq(min(float(rr[0]['p1']),float(rr[0]['p2'])),lo) and eq(max(float(rr[0]['p1']),float(rr[0]['p2'])),hi)
  last_full=eq(min(float(rr[-1]['p1']),float(rr[-1]['p2'])),lo) and eq(max(float(rr[-1]['p1']),float(rr[-1]['p2'])),hi)
  status='strict_both' if start_ok and end_ok else 'first_full' if first_full and start_ok else 'last_full' if last_full and end_ok else 'violation'
  statuses[status]+=1
  if status=='violation':failures.append([u['start_seg_idx'],u['end_seg_idx']])
 return {'basis':'independent raw p1/p2 scan; no candidate or audit flags consumed','statuses':dict(statuses),'failures':failures}

def draw_case(bp,ap,begin,end,filename,bs,ass):
 rows=[s for s in bp['segments'] if begin<=s['idx']<=end]
 assert rows==[s for s in ap['segments'] if begin<=s['idx']<=end]
 vals=[float(s[k]) for s in rows for k in ['p1','p2']]
 lo,hi=min(vals),max(vals);pad=max((hi-lo)*.1,1);lo-=pad;hi+=pad
 im=Image.new('RGB',(1900,1290),BG);d=ImageDraw.Draw(im)
 text(d,(55,27),f'实际正式 L1｜seg {begin}–{end} 同输入前后切分',40)
 text(d,(55,88),'灰线：实际 L1 seg；彩线：正式分区；浅绿框：该版本审计识别的中枢 ZD / ZG。',25,MUTED)
 text(d,(55,129),'两图横纵坐标相同；索引为正式 L1 局部序号，不是原始 L0 seg 编号。',25,MUTED)
 for n,(p,label,color) in enumerate([(bp,'修改前 V11',ORANGE),(ap,'修改后 V12',BLUE)]):
  top=235+n*440;bottom=top+275;x=lambda idx:115+(idx-(begin-1))/(end-begin+1)*1690;y=lambda val:bottom-(float(val)-lo)/(hi-lo)*(bottom-top)
  text(d,(60,top-50),label,29,color)
  for j in range(5):
   v=lo+(hi-lo)*j/4;d.line((115,y(v),1805,y(v)),fill=GRID,width=1);text(d,(100,y(v)-9),f'{v:.2f}',19,MUTED,anchor='right')
  audits={u['final_unit_id']:u for u in audit(p)['unit_audits']}
  units=[u for u in p['final_units'] if begin<=u['start_seg_idx'] and u['end_seg_idx']<=end]
  for u in units:
   au=audits.get(u['final_unit_id'],{})
   for c in au.get('centers',[]):
    ids=c.get('segment_indices',[])
    if ids:
     lx,rx=x(max(begin,min(ids))-1),x(min(end,max(ids)))
     if rx>=lx and 'zg' in c and 'zd' in c:d.rectangle((lx,y(c['zg']),rx,y(c['zd'])),fill='#e6f3ee',outline=GREEN,width=1)
  for s in rows:d.line((x(s['idx']-1),y(s['p1']),x(s['idx']),y(s['p2'])),fill='#8894a0',width=3)
  byidx={s['idx']:s for s in rows}
  for j,u in enumerate(units):
   a,b=u['start_seg_idx'],u['end_seg_idx'];walk=u.get('unit_type')=='walk';col=color if walk else MUTED
   if walk:
    d.line((x(a-1),y(byidx[a]['p1']),x(b),y(byidx[b]['p2'])),fill=col,width=5)
    for px,py in [(x(a-1),y(byidx[a]['p1'])),(x(b),y(byidx[b]['p2']))]:d.ellipse((px-4,py-4,px+4,py+4),fill=col)
   dashed(d,(x(b),top),(x(b),bottom+10),col,1,5)
   text(d,((x(a-1)+x(b))/2,bottom+28+(j%2)*27),f'{a}–{b}'+('' if walk else ' 待定'),21,col,anchor='center')
  stride=max(1,(end-begin+1)//25)
  for s in rows:
   if (s['idx']-begin)%stride==0:text(d,(x(s['idx']),bottom+97),str(s['idx']),17,MUTED,anchor='center')
  text(d,(960,bottom+130),'seg 时间顺序 →',23,MUTED,anchor='center')
 text(d,(55,1115),'源：XAUUSD / 1M 原始 5727 seg → 已确认前缀正式递归；完整快照计算后比较，不是逐段确认过程。',24,MUTED)
 text(d,(55,1160),'前：'+bs['algorithm_revision'],20,MUTED)
 text(d,(55,1194),'后：'+ass['algorithm_revision'],20,MUTED)
 text(d,(55,1232),'图中任何分区变化均来自实际 formal_report.json；中枢使用各自版本的审计结果。',23,MUTED)
 im.save(OUT/filename)
 return {'range':[begin,end],'image':filename,'before':geom([u for u in bp['final_units'] if begin<=u['start_seg_idx'] and u['end_seg_idx']<=end]),'after':geom([u for u in ap['final_units'] if begin<=u['start_seg_idx'] and u['end_seg_idx']<=end])}
def main():
 before=read(OUT/'before/formal_report.json');after=read(OUT/'after/formal_report.json');bs=read(OUT/'before/summary.json');ass=read(OUT/'after/summary.json');bp=payload(before,'L1');ap=payload(after,'L1')
 assert bp['segments']==ap['segments'],'Formal L1 input changed: cannot use local-index comparison'
 common=boundary(bp['final_units'])&boundary(ap['final_units']);ranges=[]
 for a,b in [(55,68),(237,241),(439,455),(642,646),(26,30),(574,578)]:
  left=max(x for x in common if x<a)+1;right=min(x for x in common if x>=b)
  if (left,right) not in ranges:ranges.append((left,right))
 cases=[draw_case(bp,ap,a,b,f'actual-l1-{a}-{b}.png',bs,ass) for a,b in ranges]
 counts=[]
 for lev in ['L0','L1','L2','L3']:
  b=payload(before,lev);a=payload(after,lev);counts.append({'level':lev,'before':sum(u.get('unit_type')=='walk' for u in b['final_units']),'after':sum(u.get('unit_type')=='walk' for u in a['final_units'])})
 comp={'source_sha256':hashlib.sha256((ROOT/'delivery/tests/fixtures/ver9_xauusd_l0.json').read_bytes()).hexdigest(),'before_revision':bs['algorithm_revision'],'after_revision':ass['algorithm_revision'],'same_formal_l1_input':bp['segments']==ap['segments'],'same_l0_partition_geometry':geom(payload(before,'L0')['final_units'])==geom(payload(after,'L0')['final_units']),'before_l1':compact(bp),'after_l1':compact(ap),'independent_before':independent_endpoint_check(bp),'independent_after':independent_endpoint_check(ap),'walk_counts':counts,'projected_output_counts':{'before':{e['level']:e['output_segment_count'] for e in before['levels']},'after':{e['level']:e['output_segment_count'] for e in after['levels']}},'cases':cases,'contract_before':bs['contract_validation'],'contract_after':ass['contract_validation'],'scope':'Only L1 endpoint semantics changed; L2+ receives changed projection. One historical snapshot is not universal correctness proof.'};save('comparison.json',comp)
 sections=['<h1>L1 端点规则实际落地</h1>','<p>3 seg 允许非极值并优先极值；5 seg 及以上要求双端极值，或首段全幅＋起点极值，或末段全幅＋终点极值。其他长走势端点失败进入修复，不以轻微警告豁免。</p>','<img src="framework-after.png">','<details><summary>实施前框架定位</summary><img src="framework-before.png"></details>']
 for c in cases:sections.append('<img src="'+c['image']+'">')
 sections+=['<p><a href="validation.json">验证记录</a> · <a href="code_changes.diff">实际源码差异</a></p>','<h2>实际计算证据</h2>','<pre>'+html.escape(json.dumps({k:v for k,v in comp.items() if k!='cases'},ensure_ascii=False,indent=2))+'</pre>','<p>完整 before / after 目录包含正式报告、交付 bundle、审计和契约。L0 边界与价格对照单独列出；高层变化是输入传播。图中中心是当前层审计的实际解释，不代表本轮改写了 L1 中枢规则。</p>']
 (OUT/'report.html').write_text('<!doctype html><meta charset="utf-8"><title>L1 端点规则</title><style>body{font-family:"Times New Roman",KaiTi,serif;max-width:1500px;margin:32px auto;background:#f6f8fb;color:#142b42;font-size:22px}img{width:100%;margin:20px 0}pre{font-family:"Times New Roman",KaiTi,serif;font-size:18px;white-space:pre-wrap}</style>'+''.join(sections),encoding='utf-8');print(json.dumps({k:v for k,v in comp.items() if k!='cases'},ensure_ascii=False))
if __name__=='__main__':main()
