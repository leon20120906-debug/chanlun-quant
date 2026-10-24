"""Independent arithmetic/source checks on two actually computed bundles."""
from __future__ import annotations
import argparse,ast,hashlib,json
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def load(p):return json.loads(p.read_text(encoding='utf-8'))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def dumpfunc(p,n):
    tree=ast.parse(p.read_text());return next(ast.dump(f,include_attributes=False)for f in tree.body if isinstance(f,(ast.FunctionDef,ast.AsyncFunctionDef)) and f.name==n)
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--before',required=True,type=Path);p.add_argument('--after',required=True,type=Path);p.add_argument('--baseline-code',required=True,type=Path);p.add_argument('--output',type=Path,default=ROOT/'review/role_independent_verification.json');a=p.parse_args()
    report={'checks':{},'core_files':{}};bundles={}
    for key,folder in [('before',a.before),('after',a.after)]:
        b=load(folder/'full/bundle.json');bundles[key]=b;ctx=b['manifest']['coordinate_context']['formal']['levels'];runs={r['level']:r for r in b['manifest']['level_runs']};checks={}
        for j in range(4):
            level=f'L{j}';rows=b['levels'][level]['segments'];units=ctx[level]['final_units'];by={r['idx']:r for r in rows}
            flat=[i for u in units for i in u['segment_indices']];assert flat==[r['idx']for r in rows]
            walks=[u for u in units if u['unit_type']=='walk'];projected=b['levels'][f'L{j+1}']['segments']
            assert [u['segment_indices']for u in walks]==[r['source_level_local_indices']for r in projected]
            for w,r in zip(walks,projected):
                ids=w['segment_indices'];rr=[by[i]for i in ids]
                assert r['p1']==rr[0]['p1'] and r['p2']==rr[-1]['p2']
                roots=[k for q in rr for k in q.get('source_root_l0_segment_indices',[q['idx']])]
                assert r['source_root_l0_segment_indices']==list(dict.fromkeys(roots))
                if len(ids)>3:
                    lo=min(min(q['p1'],q['p2'])for q in rr);hi=max(max(q['p1'],q['p2'])for q in rr)
                    up=rr[-1]['p2']>rr[0]['p1']
                    both=(rr[0]['p1']==(lo if up else hi) and rr[-1]['p2']==(hi if up else lo))
                    full=lambda q:min(q['p1'],q['p2'])==lo and max(q['p1'],q['p2'])==hi
                    assert both or full(rr[0]) or full(rr[-1])
            audit=runs[level]['fallback_after'];assert audit['fail_count']==0
            for u in audit['unit_audits']:
                if u['status']!='pass':continue
                centers=u.get('centers',[])
                for c in centers:
                    ids=c['member_global_indices'];core=c['core_member_global_indices'];assert len(ids)<9
                    prices=lambda i:(min(by[i]['p1'],by[i]['p2']),max(by[i]['p1'],by[i]['p2']))
                    assert c['zd']==max(prices(i)[0]for i in core) and c['zg']==min(prices(i)[1]for i in core)
                    assert c['dd']==min(prices(i)[0]for i in ids) and c['gg']==max(prices(i)[1]for i in ids)
                for k,c in enumerate(centers):
                    for d in centers[k+1:]:assert max(c['dd'],d['dd'])>min(c['gg'],d['gg'])
            checks[level]={'inputs':len(rows),'walks':len(walks),'three':sum(len(u['segment_indices'])==3 for u in walks),'audit_pass':audit['pass_count'],'audit_fail':audit['fail_count'],'coverage_exact_once':True,'projection_members_exact':True,'long_endpoint_violations':0,'actual_center_nine_or_ddgg_violations':0,'nonwalks':[{'type':u['unit_type'],'start':min(u['segment_indices']),'end':max(u['segment_indices'])}for u in units if u['unit_type']!='walk']}
        report['checks'][key]=checks
    assert bundles['before']['levels']['L0']['segments']==bundles['after']['levels']['L0']['segments'];report['same_formal_L0_input']=True
    src=Path('delivery/src/chan_recursive_engine');changed=[];unchanged=[]
    for f in sorted((ROOT/src).rglob('*.py')):
        rel=f.relative_to(ROOT);old=a.baseline_code/rel
        report['core_files'][str(rel)]={'sha256':sha(f),'old_sha256':sha(old)if old.exists()else None}
        (unchanged if old.exists()and old.read_bytes()==f.read_bytes()else changed).append(str(rel))
    report['changed_core_files']=changed;report['unchanged_core_file_count']=len(unchanged)
    fp=src/'pipeline/l0_whole_priority.py'
    names=['minimum_completed_prefix_path','_furthest_completed_prefix_path','minimum_cover_path','_select_left_extreme_anchor','normalize_source','same_level_geometry_rows']
    report['ast_unchanged']={name:dumpfunc(ROOT/fp,name)==dumpfunc(a.baseline_code/fp,name)for name in names}
    assert all(report['ast_unchanged'].values())
    report['old_existing_test_files_byte_identical']=all((ROOT/p.relative_to(a.baseline_code)).read_bytes()==p.read_bytes()for p in (a.baseline_code/'tests/ver9').glob('test_*.py'))
    assert report['old_existing_test_files_byte_identical']
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps({k:v for k,v in report.items()if k!='core_files'},ensure_ascii=False))
if __name__=='__main__':main()
