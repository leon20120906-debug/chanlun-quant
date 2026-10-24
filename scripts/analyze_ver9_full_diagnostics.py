"""Describe actual full-output boundaries without changing production rules."""
from __future__ import annotations
import argparse,json,sys,time
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'delivery/src'))
from chan_recursive_engine.pipeline.l0_movement_classifier import _detect_complete_walk_internal_centers_v2,_legal_simple_walk_candidate,_l0_v2_hard_structure_violations
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.l0_whole_priority import normalize_source,RULE_VERSION,EPSILON

def complete_center_in_span(chunk, start, end):
 # Independent price scan: entering row, reverse three-row overlap core,
 # maximal touching pairs inside the span, then a structural leave row.
 if end-start+1 < 5:return None
 direction=chunk[start]['direction']
 for k in range(start+1,end-2):
  if chunk[k]['direction']==direction:continue
  core=chunk[k:k+3];zd=max(float(r['low']) for r in core);zg=min(float(r['high']) for r in core)
  if zd>zg:continue
  member_end=k+2;scan=k+3
  while scan+1<end and all(float(chunk[t]['low'])<=zg and float(chunk[t]['high'])>=zd for t in [scan,scan+1]):member_end=scan+1;scan+=2
  return {'span_range':[chunk[start]['idx'],chunk[end]['idx']],'enter':chunk[k-1]['idx'],'core_range':[chunk[k]['idx'],chunk[k+2]['idx']],'member_range':[chunk[k]['idx'],chunk[member_end]['idx']],'member_count':member_end-k+1,'leave':chunk[member_end+1]['idx'],'zd':zd,'zg':zg}
 return None

def analyze(directory:Path,*,state=None,max_triple_segments=500):
 started=time.perf_counter();summary=json.loads((directory/'summary.json').read_text(encoding='utf-8'));payload=json.loads((directory/'l0_payload.json').read_text(encoding='utf-8'));graph=json.loads((directory/'root_candidate_graph.json').read_text(encoding='utf-8'))
 rows=normalize_source(payload['segments']);by={r['idx']:r for r in rows};units=payload['final_units'];walks=[u for u in units if u['unit_type']=='walk'];ctx=L0ThirdBspContext(rows)
 def source_range(a,b):return [int(by[a].get('source_global_idx',a)),int(by[b].get('source_global_idx',b))]
 centers=[];role_issues=[];ddgg=[];member_nine=[];noncenter_nine=[];truncated_pairs=[];entry_centers=[];connector_centers=[];connector_spans=[]
 for u in walks:
  ids=list(map(int,u['segment_indices']));chunk=[by[i] for i in ids];role=_detect_complete_walk_internal_centers_v2(chunk,policy='ver9');zs=role.get('centers',[])
  if zs:
   witness=complete_center_in_span(chunk,0,min(zs[0]['core_relative_offsets'])-1)
   if witness:entry_centers.append({'walk_range':[ids[0],ids[-1]],**witness})
   for previous,current in zip(zs,zs[1:]):
    a=max(previous['member_relative_offsets'])+1;b=min(current['core_relative_offsets'])-1
    connector_spans.append({'walk_range':[ids[0],ids[-1]],'range':[chunk[a]['idx'],chunk[b]['idx']],'segments':b-a+1})
    witness=complete_center_in_span(chunk,a,b)
    if witness:connector_centers.append({'walk_range':[ids[0],ids[-1]],**witness})
  if role.get('protected_structure_violations'):role_issues.append({'range':[ids[0],ids[-1]],'issues':role['protected_structure_violations']})
  for w in role.get('non_center_nine_member_witnesses',[]):noncenter_nine.append({'walk_range':[ids[0],ids[-1]],'witness':w})
  for zi,z in enumerate(zs):
   ms=list(map(int,z['member_relative_offsets']));cs=list(map(int,z['core_relative_offsets']));item={'walk_range':[ids[0],ids[-1]],'core_indices':[ids[k] for k in cs],'member_indices':[ids[k] for k in ms],'member_count':len(ms),'zd':z['zd'],'zg':z['zg'],'dd':z['dd'],'gg':z['gg']};centers.append(item)
   if len(ms)>=9:member_nine.append(item)
   e=ms[-1];next_core=min(zs[zi+1]['core_relative_offsets']) if zi+1<len(zs) else len(ids)
   if e+2<len(ids)-1 and e+2<next_core and all(float(chunk[k]['high'])>=float(z['zd']) and float(chunk[k]['low'])<=float(z['zg']) for k in [e+1,e+2]):
    truncated_pairs.append(item|{'omitted_pair':[ids[e+1],ids[e+2]]})
  for i,z in enumerate(zs):
   for other in zs[i+1:]:
    if max(float(z['dd']),float(other['dd']))<=min(float(z['gg']),float(other['gg'])):ddgg.append({'walk_range':[ids[0],ids[-1]],'left':z,'right':other})
 # This checks every admitted root edge spanning multiple selected walks, not just triples.
 starts={int(u['start_seg_idx']):i for i,u in enumerate(units)};ends={int(u['end_seg_idx']):i for i,u in enumerate(units)};nonwalk_prefix=[0]
 for u in units:nonwalk_prefix.append(nonwalk_prefix[-1]+int(u['unit_type']!='walk'))
 mergeable=[]
 for e in graph['edges']:
  i,j=starts.get(e['start']),ends.get(e['end'])
  if i is not None and j is not None and j>i and nonwalk_prefix[j+1]==nonwalk_prefix[i]:mergeable.append(e|{'selected_walks':j-i+1,'source_range':source_range(e['start'],e['end'])})
 attempts=[];reason_counts=Counter();skipped=[]
 for i in range(len(units)-2):
  group=units[i:i+3]
  if any(u['unit_type']!='walk' for u in group):continue
  ids=[int(k) for u in group for k in u['segment_indices']];a,b=ids[0],ids[-1]
  if len(ids)>max_triple_segments:skipped.append({'range':[a,b],'segments':len(ids)});continue
  if state is not None:state.update(phase='triple_boundary_diagnosis',triple_position=i,triple_total=len(units)-2,current_range=[a,b])
  chunk=[by[k] for k in ids];direction=chunk[0]['direction'];move=float(chunk[-1]['p2'])-float(chunk[0]['p1']);move=move if direction=='up' else -move;reasons=[];detail={}
  if move<=EPSILON:reasons=['net_direction']
  else:
   candidate=_legal_simple_walk_candidate({'center_id':-1},ids,by,0,len(ids))
   if candidate is None:reasons=['simple_geometry']
   else:
    role=_detect_complete_walk_internal_centers_v2(chunk,policy='ver9');failures=_l0_v2_hard_structure_violations(candidate,segment_by_idx=by,policy='ver9',role_payload=role)
    if failures is None:reasons=['unjudgeable_structure']
    elif failures:reasons=sorted(set(failures));detail={'centers':role.get('centers',[]),'non_center_nine_member_witnesses':role.get('non_center_nine_member_witnesses',[])}
    else:
     events=ctx.events_for_role_payload(candidate_rows=chunk,role_payload=role);over=[e for e in events if e.get('requires_split') and b>=int(e['leave_global_idx'])]
     if over:reasons=['reverse_third_bsp'];detail={'events':over}
     else:reasons=['legal_merge_omitted'];detail={'centers':role.get('centers',[]),'events':events}
  reason_counts.update(reasons);attempts.append({'range':[a,b],'source_range':source_range(a,b),'segments':len(ids),'walk_ranges':[[u['start_seg_idx'],u['end_seg_idx']] for u in group],'reasons':reasons,**detail})
 result={'rule_version':RULE_VERSION,'algorithm_revision':summary['algorithm_revision'],'source_file_sha256':summary['source_file_sha256'],'input_segment_count':len(rows),'formal_walks':len(walks),'unit_type_counts':dict(Counter(u['unit_type'] for u in units)),'walk_length_histogram':dict(sorted(Counter(len(u['segment_indices']) for u in walks).items())),'short_walks_le5':sum(len(u['segment_indices'])<=5 for u in walks),'zero_center_walks':len(walks)-len({tuple(c['walk_range']) for c in centers}),'center_member_histogram':dict(sorted(Counter(c['member_count'] for c in centers).items())),'selected_centers':centers,'selected_role_issues':role_issues,'selected_entry_center_violations':entry_centers,'selected_connector_center_violations':connector_centers,'connector_spans':connector_spans,'selected_member_nine_violations':member_nine,'selected_noncenter_nine_violations':noncenter_nine,'selected_ddgg_overlap_violations':ddgg,'selected_premature_pair_truncations':truncated_pairs,'admitted_multiwalk_merge_count':len(mergeable),'admitted_multiwalk_merges':mergeable,'triple_attempt_count':len(attempts),'triple_reason_counts_nonexclusive':dict(reason_counts),'triple_attempts':attempts,'triple_skipped':skipped,'elapsed_seconds':round(time.perf_counter()-started,3),'limits':['Rejection stages short-circuit: later BSP checks are not evaluated after earlier structural failure; counts are not exhaustive independent causes.','The admitted-edge scan covers every multiwalk merge in the actual generated candidate graph; it is not an independent proof that generation includes every mathematically possible role interpretation.','Triple diagnostics directly rerun complete V9 role checks, bypassing the fast rejection prefilter; reasons are nonexclusive, and windows above the explicit limit are listed.','Selected-role reparse shares the production interpreter; the additional pair-extension price check is independent of its emitted role labels.']}
 ledger=[]
 for left,right in zip(walks,walks[1:]):
  related=[{'range':t['range'],'reasons':t['reasons']} for t in attempts if t['range'][0]<=left['start_seg_idx'] and t['range'][1]>=right['end_seg_idx']]
  ledger.append({'cut_after':left['end_seg_idx'],'left_range':[left['start_seg_idx'],left['end_seg_idx']],'right_range':[right['start_seg_idx'],right['end_seg_idx']],'nearby_triple_checks':related})
 (directory/'boundary_ledger.json').write_text(json.dumps({'algorithm_revision':summary['algorithm_revision'],'boundary_count':len(ledger),'meaning':'Every cut between consecutive formal walks, with local triple evidence. Exact candidate-graph DP supplies the global objective. Rejection stages short-circuit.','boundaries':ledger},ensure_ascii=False,indent=2),encoding='utf-8')
 (directory/'full_findings.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
 return result
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('directory',type=Path);a=p.parse_args();r=analyze(a.directory);print(json.dumps({k:r[k] for k in ['formal_walks','short_walks_le5','center_member_histogram','admitted_multiwalk_merge_count','triple_attempt_count','triple_reason_counts_nonexclusive','elapsed_seconds']},ensure_ascii=False))
