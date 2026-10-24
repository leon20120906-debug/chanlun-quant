"""Same-source local candidate/role comparisons for the connector rule."""
import argparse,json,hashlib,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def main():
 p=argparse.ArgumentParser();p.add_argument('--source-root',type=Path,default=ROOT/'delivery/src');p.add_argument('--output',type=Path,required=True);a=p.parse_args();sys.path.insert(0,str(a.source_root.resolve()))
 from chan_recursive_engine.pipeline.l0_whole_priority import build_candidates,minimum_cover_path,normalize_source,RULE_VERSION
 from chan_recursive_engine.pipeline.l0_movement_classifier import _detect_complete_walk_internal_centers_v2
 from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
 from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision
 source=ROOT/'delivery/tests/fixtures/ver9_xauusd_l0.json';all_rows=normalize_source(json.loads(source.read_text())['segments']);ctx=L0ThirdBspContext(all_rows)
 before=json.loads((ROOT/'var/ver9_connector_center_guard/before.json').read_text(encoding='utf-8'));ranges=sorted({tuple(x['walk_range']) for x in before['violations']}|{(2942,2970)})
 result={'rule_version':RULE_VERSION,'algorithm_revision':sidepath_algorithm_revision(),'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'context':'same complete 5727 source for selected-role BSP; fixed local candidate domains','cases':[]}
 for begin,end in ranges:
  rows=[r for r in all_rows if begin<=r['idx']<=end];candidates,diag=build_candidates(rows,third_bsp_context=ctx,apply_third_bsp_gate=True);path=minimum_cover_path(len(rows),candidates,allow_unresolved=True);assert path
  units=[];roles=[]
  for start,stop,legal in path.edges:
   units.append({'start_seg_idx':rows[start]['idx'],'end_seg_idx':rows[stop-1]['idx'],'segment_count':stop-start,'unit_type':'walk' if legal else 'residual','direction':rows[start]['direction']})
   if legal:roles.append({'local_range':[rows[start]['idx'],rows[stop-1]['idx']],'role_payload':_detect_complete_walk_internal_centers_v2(rows[start:stop],policy='ver9')})
  result['cases'].append({'range':[begin,end],'rows':rows,'partition':units,'selected_roles':roles,'objective':{'walks':path.walk_count,'unresolved':path.unresolved_segment_count,'endpoint_penalty':path.endpoint_penalty},'original_whole_role':_detect_complete_walk_internal_centers_v2(rows,policy='ver9')})
 a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps({'version':RULE_VERSION,'cases':len(result['cases']),'output':str(a.output)}))
if __name__=='__main__':main()
