"""Inspect focal candidates against the COMPLETE saved source/BSP context."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'delivery/src'))
from chan_recursive_engine.pipeline.l0_whole_priority import normalize_source,same_level_geometry_rows,build_candidates,RULE_VERSION
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.l0_movement_classifier import _l0_v2_hard_structure_violations

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--bundle',required=True,type=Path);p.add_argument('--output',type=Path,default=ROOT/'review/role_candidate_probes.json');a=p.parse_args()
 b=json.loads(a.bundle.read_text());rows=same_level_geometry_rows(normalize_source(b['levels']['L0']['segments']),base_level='L0');by={r['idx']:r for r in rows};ctx=L0ThirdBspContext(rows);out={'rule':RULE_VERSION,'source':'full formal L0; no physical clipping or re-anchoring','cases':[]}
 for s,e in [(258,266),(258,268),(267,285),(164,172),(164,174),(164,176),(164,178)]:
  rr=[by[i]for i in range(s,e+1)];graph,stats=build_candidates(rr,third_bsp_context=ctx);role=ctx.select_role_interpretation(rr)
  accepted=any(c['end_offset']==len(rr)-1 for c in graph.get(0,[]))
  out['cases'].append({'start':s,'end':e,'n':len(rr),'prices':[rr[0]['p1']]+[r['p2']for r in rr],'candidate_accepted':accepted,'role':role})
 assert out['cases'][0]['candidate_accepted'];assert not out['cases'][1]['candidate_accepted'];assert out['cases'][4]['candidate_accepted']
 a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(out,ensure_ascii=False,indent=2));print([(c['start'],c['end'],c['candidate_accepted'])for c in out['cases']])
if __name__=='__main__':main()
