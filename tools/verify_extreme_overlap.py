"""Recheck the new relation from raw p1/p2, coverage, source hashes and test XML.

Old selected role interpretations are inspected under the new relation without
pretending that their old audits used the new rule. This is not a market scanner.
"""
from __future__ import annotations
import argparse, ast, hashlib, json, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'delivery/src'),str(ROOT/'tools')]
from assemble_front_extend_review import read_xml
from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION,normalize_source,same_level_geometry_rows,build_candidates,minimum_completed_prefix_path
from chan_recursive_engine.pipeline.l0_movement_classifier import _detect_complete_walk_internal_centers_v2 as parse

def load(p): return json.loads(Path(p).read_text())
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def raw_checks(rows,centers):
    """Independent arithmetic using audit member indices, not cached dd/gg."""
    if len(centers)<2 or not rows:return []
    by={int(r['idx']):r for r in rows};first=rows[0]
    p=float(first['p1']);q=float(first['p2']);up=q>p
    allp=[float(r[k]) for r in rows for k in ('p1','p2')]
    if abs(p-(min(allp) if up else max(allp)))>1e-10:return []
    sl,sh=sorted((p,q));m=[]
    for c in centers:
        ids=c.get('member_global_indices') or c.get('segment_indices') or []
        assert ids and all(i in by for i in ids)
        z=[float(by[i][k]) for i in ids for k in ('p1','p2')]
        m.append((min(ids),ids,min(z),max(z)))
    m.sort();out=[]
    for j,(_,ids,dd,gg) in enumerate(m[1:],2):
        lo,hi=max(sl,dd),min(sh,gg)
        if lo<=hi:
            rel='touch' if lo==hi else 'contained_by_segment' if sl<=dd and gg<=sh else 'segment_contained_by_center' if dd<=sl and sh<=gg else 'partial_overlap'
            out.append({'initial_segment_idx':int(first['idx']),'initial_segment_prices':[p,q],
                'initial_segment_range':[sl,sh],'center_ordinal':j,'center_member_indices':ids,
                'center_member_dd_gg':[dd,gg],'intersection':[lo,hi],'relation':rel,
                'initial_segment_fullspan':abs(sl-min(allp))<=1e-10 and abs(sh-max(allp))<=1e-10})
    return out

def local_paths(rows,lo,hi):
    graph,diag=build_candidates(rows,_start_offsets=list(range(lo-1,hi)))
    g={s-(lo-1):[dict(c,start_offset=c['start_offset']-(lo-1),end_offset=c['end_offset']-(lo-1))
        for c in cs if c['end_offset']<hi] for s,cs in graph.items() if lo-1<=s<hi}
    path=minimum_completed_prefix_path(hi-lo+1,g,terminal_allowed=lambda _:False)
    result={'range':[lo,hi],'path':[[s+lo,e+lo-1]for s,e,w in path.edges if w] if path else None,
       'candidate_ranges':[[s+lo,c['end_offset']+lo]for s,cs in g.items()for c in cs]}
    if path:result['walk_count']=path.walk_count
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--before',type=Path,required=True);p.add_argument('--after',type=Path,required=True);p.add_argument('--baseline-root',type=Path,required=True);p.add_argument('--output',type=Path,default=ROOT/'review/extreme_overlap_verification.json');a=p.parse_args()
    out={'rule':RULE_VERSION,'scope':'saved_XAUUSD_fixed_and_full_not_all_markets','versions':{},'source_scope':{},'probes':{}}
    bundles={k:load(folder/'full/bundle.json')for k,folder in [('before',a.before),('after',a.after)]}
    for key,folder in [('before',a.before),('after',a.after)]:
        b=bundles[key];ctx=b['manifest']['coordinate_context']['formal']['levels'];runs={r['level']:r for r in b['manifest']['level_runs']};vv={}
        for i in range(5):
            level=f'L{i}';rows=b['levels'][level]['segments'];units=ctx.get(level,{}).get('final_units',[])
            audit=runs.get(level,{}).get('fallback_after',{})
            if i==4:
                payload=load(folder/'L4_readonly/payload.json');rows=payload['segments'];units=payload['final_units'];audit=load(folder/'L4_readonly/audit.json')
            ids=[r['idx']for r in rows];cov=[j for u in units for j in u['segment_indices']]
            assert cov==ids and len(cov)==len(set(cov)),(key,level,'coverage')
            walks=[u for u in units if u['unit_type']=='walk']
            if i<4:assert [r['source_level_local_indices'] for r in b['levels'][f'L{i+1}']['segments']]==[u['segment_indices']for u in walks],(key,level,'projection')
            by={r['idx']:r for r in rows};am={(u.get('start_seg_idx'),u.get('end_seg_idx')):u for u in audit.get('unit_audits',[])}
            checks=[]
            for u in walks:
                ui=u['segment_indices'];aa=am[(min(ui),max(ui))];rr=[by[j]for j in ui]
                centers=aa.get('centers',[]);w=raw_checks(rr,centers)
                checks.append({'range':[min(ui),max(ui)],'witnesses':w,'center_count':len(centers)})
                assert all(len(c.get('member_global_indices')or c.get('segment_indices'))<9 for c in centers)
                envelopes=[]
                for c in centers:
                    mids=c.get('member_global_indices')or c.get('segment_indices')
                    cp=[float(by[j][k])for j in mids for k in ('p1','p2')]
                    envelopes.append((min(cp),max(cp)))
                assert all(max(x[0],y[0])>min(x[1],y[1])for j,x in enumerate(envelopes)for y in envelopes[j+1:]),(key,level,'independent DDGG')
                if key=='after':
                    assert not w,(level,w)
                    assert aa.get('status')!='fail',(level,aa)
            assert audit.get('fail_count',0)==0,(key,level,'audit')
            vv[level]={'input_count':len(rows),'walk_count':len(walks),'three_count':sum(len(u['segment_indices'])==3 for u in walks),
                'coverage_exact_once':True,'projection_matches':True if i<4 else 'readonly_no_L5','audit':{k:audit.get(k)for k in ['pass_count','fail_count','pending_count','excluded_count']},
                'checks':checks,'new_relation_violation_count':sum(bool(c['witnesses'])for c in checks),
                'nonwalks':[{'type':u['unit_type'],'range':[min(u['segment_indices']),max(u['segment_indices'])]}for u in units if u['unit_type']!='walk']}
        summary=load(folder/'full/summary.json');assert summary['contract_passed'] and summary['contract_error_count']==0
        vv['summary']=summary;out['versions'][key]=vv
        if key=='after':
            for f,h in summary['source_sha256'].items():assert sha(ROOT/f)==h,(f,'source/run mismatch')
    out['same_input_by_level']={level:bundles['before']['levels'][level]['segments']==bundles['after']['levels'][level]['segments']for level in ['L0','L1','L2','L3','L4']}
    assert out['same_input_by_level']['L0']
    rows=same_level_geometry_rows(normalize_source(bundles['after']['levels']['L0']['segments']),base_level='L0')
    old_bad=[c for c in out['versions']['before']['L0']['checks']if c['witnesses']]
    graph,_=build_candidates(rows,_start_offsets=[c['range'][0]-1 for c in old_bad])
    out['old_selected_candidate_rechecks']=[{'range':c['range'],'new_candidate_admitted':any(k['end_offset']==c['range'][1]-1 for k in graph.get(c['range'][0]-1,[]))}for c in old_bad]
    out['probes']['fixed_924_936']=local_paths(rows,924,936)
    out['probes']['fixed_924_973']=local_paths(rows,924,973)
    out['probes']['suffix_937_973']=local_paths(rows,937,973)
    out['probes']['fixed_three_five_five_then_suffix_count']=3+out['probes']['suffix_937_973']['walk_count']
    assert out['probes']['fixed_924_936']['path']==[[924,926],[927,931],[932,936]]
    assert out['probes']['fixed_924_973']['path']==[[924,932],[933,937],[938,940],[941,973]]
    rr=rows[923:936];r=parse(rr,policy='ver9')
    out['probes']['rejected_924_936']={'violations':r['protected_structure_violations'],'witnesses':r.get('initial_extreme_overlap_witnesses',[])}
    out['probes']['synthetic_not_market']=[]
    prices=[rr[0]['p1']]+[v['p2']for v in rr]
    for end in [2956.3,2982.0,2991.99,2992.0]:
        pp=prices.copy();pp[1]=end;ss=normalize_source([dict(idx=j+1,p1=x,p2=y,is_sure=True)for j,(x,y)in enumerate(zip(pp,pp[1:]))]);roles=parse(ss,policy='ver9');graph,_=build_candidates(ss)
        out['probes']['synthetic_not_market'].append({'first_prices':pp[:2],'admitted':any(c['end_offset']==12 for c in graph.get(0,[])),'violations':roles['protected_structure_violations'],'witnesses':roles.get('initial_extreme_overlap_witnesses',[])})
    cp=Path('delivery/src/chan_recursive_engine');old={str(f.relative_to(a.baseline_root)):sha(f)for f in (a.baseline_root/cp).rglob('*.py')};new={str(f.relative_to(ROOT)):sha(f)for f in (ROOT/cp).rglob('*.py')}
    out['source_scope']={'modified_core_files':[f for f in old if new.get(f)!=old[f]],'added_core_files':[f for f in new if f not in old],'removed_core_files':[f for f in old if f not in new],'unchanged_core_count':sum(old.get(f)==h for f,h in new.items()),'core_sha256':new}
    path=cp/'pipeline/l0_whole_priority.py'
    def defs(path):return {n.name:ast.dump(n,include_attributes=False)for n in ast.parse(path.read_text()).body if isinstance(n,(ast.FunctionDef,ast.ClassDef))}
    of,nf=defs(a.baseline_root/path),defs(ROOT/path);out['source_scope']['all_whole_priority_functions_AST_unchanged']=of==nf;assert of==nf
    oldtests={str(f.relative_to(a.baseline_root)):sha(f)for f in (a.baseline_root/'tests/ver9').glob('*.py')}
    out['source_scope']['old_test_files_unchanged']=all(sha(ROOT/f)==h for f,h in oldtests.items());assert out['source_scope']['old_test_files_unchanged']
    ts={k:read_xml(f)for k,f in [('before',a.before/'regression.xml'),('after',a.after/'regression.xml'),('new',a.after/'new_tests.xml')]}
    ts['new_failure_ids']=sorted(set(ts['after']['failure_ids'])-set(ts['before']['failure_ids']));ts['resolved_failure_ids']=sorted(set(ts['before']['failure_ids'])-set(ts['after']['failure_ids']));assert not ts['new_failure_ids'] and not ts['resolved_failure_ids'];assert ts['new']['failed']==0
    out['tests']=ts
    out['focus']={}
    for k,b in bundles.items():
        us=b['manifest']['coordinate_context']['formal']['levels']['L0']['final_units']
        out['focus'][k]={f'{lo}-{hi}':[[min(u['segment_indices']),max(u['segment_indices'])]for u in us if min(u['segment_indices'])<=hi and max(u['segment_indices'])>=lo]for lo,hi in [(924,973),(164,178),(258,285),(604,625)]}
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(out,ensure_ascii=False,indent=2));print(a.output)
    print(json.dumps({'versions':{k:{l:(v[l]['walk_count'],v[l]['three_count'],v[l]['new_relation_violation_count'])for l in ['L0','L1','L2','L3','L4']}for k,v in out['versions'].items()},'probes':out['probes']['fixed_924_973'],'scope':{k:v for k,v in out['source_scope'].items()if k!='core_sha256'},'same_inputs':out['same_input_by_level']},ensure_ascii=False,indent=2))
if __name__=='__main__':main()
