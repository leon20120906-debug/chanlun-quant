"""Read-only L1 adjacent-triple coarsening candidates, using current L1 audit."""
from pathlib import Path
import sys,json,collections,time,argparse
ROOT=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser();parser.add_argument('--report',type=Path,default=ROOT/'var/ver9_bsp_return_guard/after/formal_report.json');parser.add_argument('--output',type=Path,default=ROOT/'var/ver9_l1_whole_priority_evidence/scan.json');args=parser.parse_args();args.output.parent.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(ROOT/'delivery/src'))
from chan_recursive_engine.pipeline.l0_movement_classifier import _legal_simple_walk_candidate,_apply_visual_endpoint_fields,_candidate_favorable_move
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision
p=json.loads(args.report.read_text(encoding='utf-8'))
e=next(e for e in p['levels'] if e['level']=='L1');payload=e['payload'];rows=payload['segments'];by={r['idx']:r for r in rows};units=payload['final_units']
hits=[];reject=collections.Counter();examined=0;t=time.perf_counter()
for pos in range(len(units)-2):
 group=units[pos:pos+3]
 if not all(u['unit_type']=='walk' for u in group):continue
 if any(a['end_seg_idx']+1!=b['start_seg_idx'] for a,b in zip(group,group[1:])):continue
 examined+=1;a=group[0]['start_seg_idx'];b=group[-1]['end_seg_idx'];indices=list(range(a,b+1))
 c=_legal_simple_walk_candidate({'center_id':-1,'parent_trend_id':-1},indices,by,0,len(indices))
 if c is None:reject['candidate_geometry']+=1;continue
 _apply_visual_endpoint_fields(c,by);c.update(final_unit_id=1,label='L1.scan',unit_type='walk',source_layer='diagnostic_whole_candidate')
 audit=audit_final_same_level_walks({'base_level':'L1','segments':rows,'final_units':[c]})
 if audit['fail_count']:
  for u in audit['failed_units']:
   for issue in u.get('issue_types',[]):reject[issue]+=1
  continue
 hits.append({'range':[a,b],'old_ranges':[[u['start_seg_idx'],u['end_seg_idx']] for u in group],'old_source_layers':[u.get('source_layer') for u in group],'candidate':c,'audit':audit})
result={'algorithm_revision':sidepath_algorithm_revision(),'source':str(args.report.resolve()),'input_count':len(rows),'final_walk_count':sum(u['unit_type']=='walk' for u in units),'examined_adjacent_triples':examined,'single_walk_audit_pass_count':len(hits),'reject_reason_counts':dict(reject),'elapsed_seconds':time.perf_counter()-t,'limitations':'Passing local L1 audit is a candidate lead; third-BSP boundary provenance and surrounding partition compatibility still require independent verification. Overlapping windows are not additive improvements.','hits':hits}
args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps({k:v for k,v in result.items() if k!='hits'},ensure_ascii=False));print('candidate ranges',[(h['range'],h['old_ranges']) for h in hits][:12])
