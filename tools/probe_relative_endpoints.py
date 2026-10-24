"""Review the three marked intervals using the full, unchanged L0 source context."""
import argparse,inspect,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'delivery/src'))
from chan_recursive_engine.pipeline.l0_whole_priority import build_candidates,normalize_source,same_level_geometry_rows,RULE_VERSION
from chan_recursive_engine.pipeline.final_walk_audit import _endpoint_audit

def main():
    p=argparse.ArgumentParser();p.add_argument('--bundle',required=True,type=Path);p.add_argument('--output',required=True,type=Path);a=p.parse_args()
    b=json.loads(a.bundle.read_text());raw=b['levels']['L0']['segments'];rows=same_level_geometry_rows(normalize_source(raw), base_level="L0");by={r['idx']:r for r in rows}
    cases=[(405,409,407),(410,420,414),(604,614,610)]
    positions={r['idx']:i for i,r in enumerate(rows)}
    g,d=build_candidates(rows,_start_offsets=[positions[s]for s,_,_ in cases])
    result={'rule':RULE_VERSION,'source_count':len(rows),'cases':[],'diagnostics':d}
    for s,e,t in cases:
        rr=[by[i]for i in range(s,e+1)];short=[by[i]for i in range(s,t+1)]
        choices=g.get(positions[s],[]); unit={'direction':rr[0]['direction'],'start_seg_idx':s,'end_seg_idx':e}
        kw={'use_visual_segment_endpoints':True}
        if 'require_relative_terminal_extreme' in inspect.signature(_endpoint_audit).parameters:kw['require_relative_terminal_extreme']=True
        result['cases'].append({'start':s,'old_end':e,'marked_end':t,'prices':[rr[0]['p1']]+[r['p2']for r in rr],
            'old_candidate_admitted':any(rows[c['end_offset']]['idx']==e for c in choices),
            'marked_candidate_admitted':any(rows[c['end_offset']]['idx']==t for c in choices),
            'admitted_ends':[rows[c['end_offset']]['idx']for c in choices],
            'old_candidate_endpoint_audit':_endpoint_audit(unit,rr,**kw),
            'marked_candidate_endpoint_audit':_endpoint_audit(dict(unit,end_seg_idx=t),short,**kw)})
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2));print(a.output)
if __name__=='__main__':main()
