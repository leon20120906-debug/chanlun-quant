"""Bounded offline V9 candidate benchmark with a selectable frozen source tree."""
from __future__ import annotations
import argparse,cProfile,hashlib,json,pstats,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def main():
 p=argparse.ArgumentParser();p.add_argument('--source-root',type=Path,default=ROOT/'delivery/src');p.add_argument('--output',type=Path,required=True);p.add_argument('--start',type=int,default=5300);p.add_argument('--sizes',type=int,nargs='+',default=[100,200]);p.add_argument('--profile',action='store_true');args=p.parse_args()
 sys.path.insert(0,str(args.source_root.resolve()))
 from chan_recursive_engine.pipeline.l0_whole_priority import normalize_source,build_candidates,minimum_cover_path,RULE_VERSION
 from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
 from chan_recursive_engine.pipeline.l0_movement_classifier import _detect_complete_walk_internal_centers_v2
 source=ROOT/'delivery/tests/fixtures/ver9_xauusd_l0.json';all_rows=normalize_source(json.loads(source.read_text(encoding='utf-8'))['segments'])
 result={'rule_version':RULE_VERSION,'source_root':str(args.source_root.resolve()),'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'profiled':args.profile,'python':sys.version,'cases':[]}
 for n in args.sizes:
  rows=[r for r in all_rows if args.start<=r['idx']<args.start+n];assert len(rows)==n
  ctx=L0ThirdBspContext(all_rows);prof=cProfile.Profile() if args.profile else None
  wall=time.perf_counter();cpu=time.process_time()
  if prof:prof.enable()
  candidates,diagnostics=build_candidates(rows,endpoint_policy='legacy_compatible',third_bsp_context=ctx,apply_third_bsp_gate=True)
  if prof:prof.disable()
  elapsed=time.perf_counter()-wall;cpu_elapsed=time.process_time()-cpu
  dt=time.perf_counter();path=minimum_cover_path(n,candidates,allow_unresolved=True);dp_elapsed=time.perf_counter()-dt;assert path
  selected_roles=[{'edge':list(edge),'role':_detect_complete_walk_internal_centers_v2(rows[edge[0]:edge[1]],policy='ver9')} for edge in path.edges if edge[2]]
  serialized=json.dumps(candidates,sort_keys=True,separators=(',',':'));role_serialized=json.dumps(selected_roles,sort_keys=True,separators=(',',':'))
  case={'range':[args.start,args.start+n-1],'segments':n,'build_wall_seconds':elapsed,'build_cpu_seconds':cpu_elapsed,'dp_wall_seconds':dp_elapsed,'diagnostics':diagnostics,'graph_sha256':hashlib.sha256(serialized.encode()).hexdigest(),'selected_roles_sha256':hashlib.sha256(role_serialized.encode()).hexdigest(),'path_edges':[list(e) for e in path.edges],'objective':{'walks':path.walk_count,'unresolved':path.unresolved_segment_count,'endpoint_penalty':path.endpoint_penalty},'candidates':candidates,'selected_roles':selected_roles}
  if prof:
   stats=pstats.Stats(prof);case['profile_top_cumulative']=[{'file':k[0],'line':k[1],'function':k[2],'primitive_calls':v[0],'calls':v[1],'self_seconds':v[2],'cumulative_seconds':v[3]} for k,v in sorted(stats.stats.items(),key=lambda item:item[1][3],reverse=True)[:30]]
  result['cases'].append(case)
  print(json.dumps({k:v for k,v in case.items() if k not in ['candidates','selected_roles','profile_top_cumulative','diagnostics','path_edges']},ensure_ascii=False),flush=True)
  args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
if __name__=='__main__':main()
