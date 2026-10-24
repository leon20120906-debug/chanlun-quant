"""Probe the three documented windows against saved data, never production exceptions."""
import argparse, json, os, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--source', type=Path, default=ROOT/'delivery/src')
p.add_argument('--output', type=Path, required=True)
a=p.parse_args(); sys.path.insert(0,str(a.source.resolve()))
os.environ['CHAN_L0_RULESET']='ver9'
os.environ['CHAN_L0_ENDPOINT_POLICY']='legacy_compatible'
from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION, normalize_source, same_level_geometry_rows, build_candidates, classify_l0_whole_priority
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision
base=ROOT/'data/v22/inputs'
out={'rule_version':RULE_VERSION, 'algorithm_revision':sidepath_algorithm_revision(), 'ordinary_candidates':[]}
for symbol,start,ends in [('德国40指数',1033,[1037,1039]),('以太坊',13678,[13682,13684])]:
    path=base/(symbol+'_KL_TYPE_K_1M')/'input.json'
    data=json.loads(path.read_text(encoding='utf-8')); rows=normalize_source(data['segments'])
    context=L0ThirdBspContext(rows)
    for end in ends:
        chunk=[r for r in rows if start<=int(r['idx'])<=end]
        graph,diagnostic=build_candidates(chunk,third_bsp_context=context)
        selected=next((c for c in graph.get(0,[]) if c['end_offset']==len(chunk)-1),None)
        out['ordinary_candidates'].append({'symbol':symbol,'coordinate':'saved raw L0 idx','input':str(path.relative_to(ROOT)),'range':[start,end], 'prices':[chunk[0]['p1']]+[r['p2'] for r in chunk], 'admitted':selected is not None,'endpoint_admission_channel':selected.get('endpoint_admission_channel') if selected else None, 'partition_endpoint_status':selected.get('partition_endpoint_status') if selected else None, 'prefix3_origin_extension_used':selected.get('prefix3_origin_extension_used') if selected else None, 'rejections':diagnostic['candidate_rejection_counts']})
path=ROOT/'data/v22/regression/nasdaq_v20_l1.json'
b=json.loads(path.read_text(encoding='utf-8'))
rows=b['segments']
payload=classify_l0_whole_priority(rows,base_level='L1',symbol='纳斯达克100')
audit=audit_final_same_level_walks(payload)
out['nasdaq_fixed_saved_L1']={'input':str(path.relative_to(ROOT)), 'input_count':len(rows), 'left_boundary_anchor':payload['whole_priority_diagnostics']['left_boundary_anchor'], 'first_units':[{k:u.get(k) for k in ['unit_type','start_seg_idx','end_seg_idx','segment_count','endpoint_admission_channel']} for u in payload['final_units'][:4]], 'audit_failures':audit['fail_count'], 'coverage_exact_once':[i for u in payload['final_units'] for i in u['segment_indices']]==[r['idx'] for r in rows]}
out['nasdaq_fixed_saved_L1']['formal_walk_ranges']=[[u['start_seg_idx'],u['end_seg_idx']] for u in payload['final_units'] if u['unit_type']=='walk']
out['nasdaq_fixed_saved_L1']['formal_covered_count']=sum(len(u['segment_indices']) for u in payload['final_units'] if u['unit_type']=='walk')
out['nasdaq_fixed_saved_L1']['nonwalk_ranges']=[{'type':u['unit_type'],'range':[u['start_seg_idx'],u['end_seg_idx']]} for u in payload['final_units'] if u['unit_type']!='walk']
a.output.parent.mkdir(parents=True,exist_ok=True)
a.output.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'rule_version':RULE_VERSION,'ordinary_candidates':out['ordinary_candidates'],'nasdaq_fixed_saved_L1':{k:v for k,v in out['nasdaq_fixed_saved_L1'].items() if k!='formal_walk_ranges'}},ensure_ascii=False),flush=True)
