"""Independently scan returns using frozen V12 BSP detection and raw prices."""
from pathlib import Path
import json,sys,argparse,collections,hashlib
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'var/ver9_bsp_return_guard'
p=argparse.ArgumentParser();p.add_argument('--bundle',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
sys.path.insert(0,str(OUT/'source_before'))
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.l0_whole_priority import normalize_source
raw=json.loads((ROOT/'delivery/tests/fixtures/ver9_xauusd_l0.json').read_text(encoding='utf-8'));rows=normalize_source(raw['segments']);by={r['idx']:r for r in rows};context=L0ThirdBspContext(rows)
bundle=json.loads(a.bundle.read_text(encoding='utf-8'));payload=next(e['payload'] for e in bundle['analysis_report']['levels'] if e['level']=='L0');units=payload['final_units'];findings=[];outside_examples=[];same_events=0;returned_beyond=0
for u in units:
 if u.get('unit_type')!='walk':continue
 rr=[by[i] for i in u['segment_indices']];role=u.get('l0_whole_priority_role_facts',{})
 events=context.events_for_role_payload(candidate_rows=rr,role_payload=role)
 for e in events:
  if e['relation_to_walk']!='same_direction':continue
  same_events+=1
  direction='down' if e['event_type']=='third_buy' else 'up';edge=e['center_zg'] if direction=='down' else e['center_zd'];ret=None
  for r in rows[context.position_by_idx[e['confirm_global_idx']]+1:]:
   if r.get('is_sure') is False:break
   if r['direction']!=direction:continue
   value=r['low'] if direction=='down' else r['high']
   if (value<=edge if direction=='down' else value>=edge):ret=r;break
  if ret is None:continue
  finding={'walk_range':[u['start_seg_idx'],u['end_seg_idx']],'core':e['center_core_global_indices'],'members':e['center_member_global_indices'],'center_zd':e['center_zd'],'center_zg':e['center_zg'],'event_type':e['event_type'],'leave':e['leave_global_idx'],'confirm':e['confirm_global_idx'],'return':ret['idx'],'return_low':ret['low'],'return_high':ret['high'],'return_p1':ret['p1'],'return_p2':ret['p2'],'touch_exact':(ret['low'] if direction=='down' else ret['high'])==edge}
  if ret['idx']>u['end_seg_idx']:
   returned_beyond+=1
   if e['confirm_global_idx']<=u['end_seg_idx']:outside_examples.append(finding)
  else:findings.append(finding)
indices=[i for u in units for i in u.get('segment_indices',[])];walks=[u for u in units if u.get('unit_type')=='walk']
result={'basis':'All-row diagnostic L0 partition; BSP re-detected with frozen V12 engine from selected roles, return independently scanned using raw confirmed prices; no V13 return flags consumed.','algorithm_revision':bundle['manifest'].get('algorithm_revision'),'rule_version':payload['rule_version'],'input_count':len(rows),'walk_count':len(walks),'same_direction_events':same_events,'return_outside_candidate':returned_beyond,'violating_walk_count':len({tuple(f['walk_range']) for f in findings}),'return_violations':findings,'outside_examples':sorted(outside_examples,key=lambda f:(f['return']-f['walk_range'][1],f['walk_range'][0]))[:12],'exact_once':sorted(indices)==sorted(by) and len(indices)==len(set(indices)),'nonwalk_ranges':[[u['unit_type'],u['start_seg_idx'],u['end_seg_idx']] for u in units if u.get('unit_type')!='walk'],'source_sha256':hashlib.sha256((ROOT/'delivery/tests/fixtures/ver9_xauusd_l0.json').read_bytes()).hexdigest()}
a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps({k:v for k,v in result.items() if k not in ['return_violations','outside_examples']},ensure_ascii=False));print(json.dumps(findings[:5],ensure_ascii=False))
