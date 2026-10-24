"""Recheck source coverage, projections, rule witnesses, code scope, and tests."""
from __future__ import annotations
import argparse, ast, hashlib, json, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'delivery/src'),str(ROOT/'tools')]
from assemble_front_extend_review import read_xml
from chan_recursive_engine.pipeline.l0_whole_priority import (
    RULE_VERSION, normalize_source, same_level_geometry_rows,build_candidates,
    recompute_reverse_origin_witness,REVERSE_ORIGIN_FAILURE,
)
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext

def load(p):return json.loads(Path(p).read_text())
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--before',type=Path,required=True);ap.add_argument('--after',type=Path,required=True)
    ap.add_argument('--baseline-root',type=Path,required=True)
    ap.add_argument('--output',type=Path,default=ROOT/'review/reverse_origin_verification.json')
    a=ap.parse_args();bundles={k:load(p/'full/bundle.json')for k,p in [('before',a.before),('after',a.after)]}
    result={'rule':RULE_VERSION,'scope':'saved_XAUUSD_not_all_markets','versions':{},'source_scope':{},'probes':{}}
    for key,b in bundles.items():
        vv={};ctx=b['manifest']['coordinate_context']['formal']['levels']
        runs={v['level']:v for v in b['manifest']['level_runs']}
        for i in range(5):
            level=f'L{i}';rows=b['levels'][level]['segments'];units=ctx.get(level,{}).get('final_units',[])
            if i==4:
                q=load((a.before if key=='before' else a.after)/'L4_readonly/payload.json');units=q['final_units'];rows=q['segments']
            ids=[int(r['idx']) for r in rows]
            coverage=[int(j) for u in units for j in u['segment_indices']]
            walks=[u for u in units if u['unit_type']=='walk']
            assert coverage==ids,(key,level,'coverage')
            assert len(set(coverage))==len(coverage)
            if i<4:
                actual=[r['source_level_local_indices'] for r in b['levels'][f'L{i+1}']['segments']]
                expected=[u['segment_indices'] for u in walks]
                assert actual==expected,(key,level,'projection')
            normalized=same_level_geometry_rows(normalize_source(rows),base_level=level)
            by={r['idx']:r for r in normalized};context=L0ThirdBspContext(normalized)
            violations=[];checks=[]
            for u in walks:
                rr=[by[j]for j in u['segment_indices']]
                w=recompute_reverse_origin_witness(rr,third_bsp_context=context)
                checks.append({'range':[rr[0]['idx'],rr[-1]['idx']],'witness':w})
                if w is not None:violations.append({'range':[rr[0]['idx'],rr[-1]['idx']],**w})
            if key=='after':assert not violations,(level,violations)
            vv[level]={'input_count':len(rows),'walk_count':len(walks),'three_count':sum(len(u['segment_indices'])==3 for u in walks),
                'coverage_exact_once':True,'projection_matches':True if i<4 else 'L4_readonly_no_L5',
                'nonwalks':[{'type':u['unit_type'],'range':[u['segment_indices'][0],u['segment_indices'][-1]]}for u in units if u['unit_type']!='walk'],
                'new_rule_violation_count':len(violations),'new_rule_violations':violations,'checks':checks}
        result['versions'][key]=vv
    result['L0_input_identical']=bundles['before']['levels']['L0']['segments']==bundles['after']['levels']['L0']['segments']
    assert result['L0_input_identical']
    # All probes use the full L0 BSP context, not a clipped chart as new input.
    rows=same_level_geometry_rows(normalize_source(bundles['after']['levels']['L0']['segments']),base_level='L0')
    starts=[603,610,615,618,163,257,266]
    g,d=build_candidates(rows,_start_offsets=starts)
    raw,rd=build_candidates(rows,_start_offsets=starts,_apply_reverse_origin_gate=False)
    context=L0ThirdBspContext(rows)
    for start,end in [(604,610),(611,615),(616,618),(611,619),(619,621),(619,625),(164,172),(258,266),(267,285)]:
        rr=rows[start-1:end]
        result['probes'][f'{start}-{end}']={'before_admitted':any(c['end_offset']==end-1 for c in raw.get(start-1,[])),
            'after_admitted':any(c['end_offset']==end-1 for c in g.get(start-1,[])),
            'witness':recompute_reverse_origin_witness(rr,third_bsp_context=context),
            'prices':[rr[0]['p1']]+[r['p2']for r in rr]}
    assert result['probes']['611-619']['before_admitted'] and not result['probes']['611-619']['after_admitted']
    assert result['probes']['611-619']['witness']['prefix_range']==[611,615]
    assert result['probes']['611-619']['witness']['reverse_range']==[616,618]
    for k in ['611-615','616-618','619-625','164-172','258-266']:assert result['probes'][k]['after_admitted']
    cp=Path('delivery/src/chan_recursive_engine')
    old={str(p.relative_to(a.baseline_root)):sha(p)for p in (a.baseline_root/cp).rglob('*.py')}
    new={str(p.relative_to(ROOT)):sha(p)for p in (ROOT/cp).rglob('*.py')}
    changed=[k for k in new if old.get(k)!=new[k]]
    result['source_scope']={'changed_core_files':changed,'unchanged_core_count':sum(old.get(k)==v for k,v in new.items()),'core_sha256':new}
    assert sorted(changed)==sorted(['delivery/src/chan_recursive_engine/pipeline/l0_whole_priority.py','delivery/src/chan_recursive_engine/pipeline/final_walk_audit.py'])
    key=cp/'pipeline/l0_whole_priority.py'
    def functions(path):
        return {n.name:ast.dump(n,include_attributes=False)for n in ast.parse(path.read_text()).body if isinstance(n,(ast.FunctionDef,ast.ClassDef))}
    old_f=functions(a.baseline_root/key);new_f=functions(ROOT/key)
    keep=['minimum_completed_prefix_path','_furthest_completed_prefix_path','minimum_cover_path','_select_left_extreme_anchor','normalize_source','same_level_geometry_rows','V9NineRoleFeasibilityIndex','V9UnabsorbableDdggIndex']
    result['source_scope']['AST_unchanged']={k:old_f[k]==new_f[k] for k in keep};assert all(result['source_scope']['AST_unchanged'].values())
    result['tests']={k:read_xml(p)for k,p in [('new',a.after/'new_tests.xml'),('before',a.before/'regression.xml'),('after',a.after/'regression.xml')]}
    result['tests']['new_failure_ids']=sorted(set(result['tests']['after']['failure_ids'])-set(result['tests']['before']['failure_ids']))
    result['tests']['resolved_failure_ids']=sorted(set(result['tests']['before']['failure_ids'])-set(result['tests']['after']['failure_ids']))
    for key,p in [('before',a.before),('after',a.after)]:
        summary=load(p/'full/summary.json')
        if key=='after':
            for path,h in summary['source_sha256'].items():assert sha(ROOT/path)==h,(path,'full_run_source_hash')
        result['versions'][key]['summary']=summary
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2));print(a.output)
    print('old rejected L0',result['versions']['before']['L0']['new_rule_violation_count'])
    print('new counts',[(k,v.get('walk_count'))for k,v in result['versions']['after'].items()])
if __name__=='__main__':main()
