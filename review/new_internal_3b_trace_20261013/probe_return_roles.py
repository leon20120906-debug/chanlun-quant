import sys,json
from pathlib import Path
P=Path(__file__).resolve().parent;REPO=P.parents[1]
sys.path[:0]=[str(REPO/'delivery/src'),str(REPO/'rust_core/src')]
from chan_recursive_engine.pipeline.l0_whole_priority import normalize_source,build_candidates
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.l0_movement_classifier import _legal_simple_walk_candidate,_l0_v2_hard_structure_violations
B=json.loads((P/'bundle_1135.json').read_text(encoding='utf-8'))
rows=normalize_source(B['watch_segments_by_level']['L0']);by={r['idx']:r for r in rows};ids=[r['idx'] for r in rows]
out={};context=L0ThirdBspContext(rows)
for first,last in [(184,186),(184,188),(184,190),(188,190),(179,187)]:
    start=ids.index(first);end=ids.index(last)
    graph,diag=build_candidates(rows,_start_offsets=[start],_end_limits={start:end},third_bsp_context=context)
    candidate=_legal_simple_walk_candidate({'center_id':-1},ids,by,start,end-start+1)
    role=context.select_role_interpretation(rows[start:end+1],apply_bsp_gate=True,preserve_non_extreme_front_members=True)
    out[f'{first}-{last}']={'accepted':any(x['end_seg_idx']==last for x in graph.get(start,[])),
        'accepted_shorter_ranges':[x['segment_indices'] for x in graph.get(start,[])],
        'diagnostics':diag,'candidate':candidate,'independent_role':role,
        'independent_role_hard_failures':_l0_v2_hard_structure_violations(candidate,segment_by_idx=by,policy='ver9',role_payload=role) if candidate else None}
(P/'return_role_probe.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:{'accepted':v['accepted'],'rejections':v['diagnostics'].get('candidate_rejection_counts'),'role_valid':v['independent_role'].get('valid'),'hard_failures':v['independent_role_hard_failures'],'roles':{x:v['independent_role'].get(x) for x in ['enter_relative_offsets','leave_relative_offsets','connector_relative_offsets']}} for k,v in out.items()},ensure_ascii=False))
