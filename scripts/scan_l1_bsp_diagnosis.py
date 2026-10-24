"""Read-only diagnostic: V15 L1 selected centers and proposed BSP protection."""
from pathlib import Path
import json,sys,argparse
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'delivery/src'))
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
parser=argparse.ArgumentParser();parser.add_argument('--report',type=Path,default=ROOT/'var/ver9_l1_paired_members_delivery/after/formal_report.json');parser.add_argument('--audit',type=Path,default=ROOT/'var/ver9_l1_paired_members_delivery/after_l1_audit.json');parser.add_argument('--output',type=Path,default=ROOT/'var/ver9_l1_bsp_diagnosis');args=parser.parse_args();OUT=args.output;OUT.mkdir(parents=True,exist_ok=True)
read=lambda p:json.loads(p.read_text(encoding='utf-8'))
r=read(args.report);p=next(x['payload'] for x in r['levels'] if x['level']=='L1');a=read(args.audit);rows=p['segments'];formal=next(x for x in r['levels'] if x['level']=='L0')['formal_next_segments'];source={x['idx']:x for x in formal};
for row in rows:
 if row['idx'] in source:
  f=source[row['idx']];assert all(row[k]==f[k] for k in ('p1','p2','low','high'));row['is_sure']=f['is_sure']
by={x['idx']:x for x in rows};ctx=L0ThirdBspContext(rows);records=[]
for u in a['unit_audits']:
 if u.get('status')!='pass':continue
 seq=[by[i] for i in range(u['start_seg_idx'],u['end_seg_idx']+1)];pos={x['idx']:j for j,x in enumerate(seq)}
 role={'valid':True,'walk_direction':u['direction'],'centers':[{'center_id':c['center_id'],'zd':c['zd'],'zg':c['zg'],'core_relative_offsets':[pos[i] for i in c['core_segment_indices']],'member_relative_offsets':[pos[i] for i in c['segment_indices']]} for c in u['centers']]}
 ev=ctx.events_for_role_payload(candidate_rows=seq,role_payload=role);ret=ctx.return_events_for_role_payload(candidate_rows=seq,role_payload=role)
 reverse=[e for e in ev if e['requires_split'] and e['leave_global_idx']<=u['end_seg_idx']]
 records.append({'range':[u['start_seg_idx'],u['end_seg_idx']],'direction':u['direction'],'centers':u['centers'],'events_using_L0_scope':ev,'return_inside_using_L0_scope':ret,'reverse_leave_inside_using_L0_scope':reverse})
summary={'baseline':str(args.report),'walk_count':len(records),'center_count':sum(len(x['centers']) for x in records),'event_count':sum(len(x['events_using_L0_scope']) for x in records),'return_inside_count':sum(len(x['return_inside_using_L0_scope']) for x in records),'reverse_leave_inside_count':sum(len(x['reverse_leave_inside_using_L0_scope']) for x in records),'affected_walk_count':sum(bool(x['return_inside_using_L0_scope'] or x['reverse_leave_inside_using_L0_scope']) for x in records),'confirmation_flags':{str(k):sum(x.get('is_sure') is k for x in rows) for k in [True,False,None]},'confirmation_source':'L0 formal_next_segments matched on idx and p1/p2/low/high; unmatched sources remain unknown','limitation':'L0 scope adapter is a diagnostic hypothesis; selected L1 centers are preserved, but independent-core retirement semantics need review.'}
(OUT/'scan.json').write_text(json.dumps({'summary':summary,'records':records},ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(summary,ensure_ascii=False))
for x in records:
 if x['return_inside_using_L0_scope'] or x['reverse_leave_inside_using_L0_scope']:print(json.dumps(x,ensure_ascii=False))
