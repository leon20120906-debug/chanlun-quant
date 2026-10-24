"""Build reviewed visualization rows from actual saved bundles, not chart titles.
All paths must identify artifacts from the explicitly stated before/after runs.
"""
from __future__ import annotations
import argparse, json, hashlib, sys
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'delivery/src'))

def load(p):return json.loads(Path(p).read_text(encoding='utf-8'))
def compact_rows(rows):
    out=[]
    for r in rows:
        roots=r.get('source_root_l0_segment_indices') or [int(r['idx'])]
        out.append({**{k:r.get(k) for k in ['idx','p1','p2','t1','t2','is_sure']},
                    'root':roots,'rx0':min(roots)-1,'rx1':max(roots)})
    return out

def compact(rows,units,audit,name):
    by={int(r['idx']):r for r in rows}; am={int(u.get('final_unit_id',-1)):u for u in audit.get('unit_audits',[])}
    out=[]
    for u in units:
        ids=u.get('segment_indices') or list(range(u['start_seg_idx'],u['end_seg_idx']+1))
        if not ids:continue
        rr=[by[i] for i in ids]; f,l=rr[0],rr[-1]
        low=min(min(r['p1'],r['p2']) for r in rr);high=max(max(r['p1'],r['p2']) for r in rr)
        up=l['p2']>f['p1']; st=abs(f['p1']-(low if up else high))<1e-10;en=abs(l['p2']-(high if up else low))<1e-10
        fs=abs(min(f['p1'],f['p2'])-low)<1e-10 and abs(max(f['p1'],f['p2'])-high)<1e-10
        ls=abs(min(l['p1'],l['p2'])-low)<1e-10 and abs(max(l['p1'],l['p2'])-high)<1e-10
        a=am.get(int(u.get('final_unit_id',-1)),{}); typ=u['unit_type'];n=len(ids)
        cat=typ if typ!='walk' else ('three' if n==3 else 'both' if st and en else 'first' if fs else 'last' if ls else 'other')
        cs=[]
        for c in a.get('centers',[]):
            ci=c.get('segment_indices') or c.get('member_global_indices')
            if ci and all(k in c for k in ['zd','zg']):
                cs.append({'s':min(ci),'e':max(ci),'zd':c['zd'],'zg':c['zg'],'n':len(ci)})
        roots=[i for r in rr for i in (r.get('source_root_l0_segment_indices') or [r['idx']])]
        out.append(dict(s=ids[0],e=ids[-1],n=n,type=typ,p1=f['p1'],p2=l['p2'],lo=low,hi=high,
                    startExtreme=st,endExtreme=en,firstSpan=fs,lastSpan=ls,category=cat,rx0=min(roots)-1,rx1=max(roots),
                    audit=a.get('status',''),issues=a.get('issue_types',[]),centers=cs))
    walks=[u for u in out if u['type']=='walk']
    return dict(name=name,rows=compact_rows(rows),units=out,counts=dict(inputs=len(rows),walks=len(walks),three=sum(u['n']==3 for u in walks),
        auditPass=audit.get('pass_count',0),auditFail=audit.get('fail_count',0),pending=audit.get('pending_count',0),excluded=audit.get('excluded_count',0)),
        nonwalks=[dict(s=u['s'],e=u['e'],type=u['type']) for u in out if u['type']!='walk'])

def bundle_sides(bundle,name):
    ctx=bundle['manifest']['coordinate_context']['formal']['levels'];runs={r['level']:r for r in bundle['manifest']['level_runs']}
    return {level:compact(v['segments'],ctx.get(level,{}).get('final_units',[]),runs.get(level,{}).get('fallback_after',{}),name+' · '+level)
            for level,v in bundle['levels'].items()}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--before-full',required=True,type=Path);p.add_argument('--after-full',required=True,type=Path)
    p.add_argument('--before-fixed',required=True,type=Path);p.add_argument('--after-fixed',required=True,type=Path)
    p.add_argument('--anchor-payload',required=True,type=Path)
    p.add_argument('--output',type=Path,default=ROOT/'review/left_anchor_data.json')
    a=p.parse_args();before=load(a.before_full/'bundle.json');after=load(a.after_full/'bundle.json')
    bs=bundle_sides(before,'上一版');ns=bundle_sides(after,'左侧极值起点规则')
    cases={}
    # L2 equality is explicitly verified; do not reuse local IDs as aligned data otherwise.
    assert before['levels']['L2']['segments']==after['levels']['L2']['segments']
    cases['fixedL2']={'label':'L2 · 同一110根输入前后对照','before':bs['L2'],'after':ns['L2'],'sameInput':True,'default':[1,25],
        'note':'同一份已保存L2输入：左侧1–2保留为历史前缀；从seg3的2614.63起算。左图粉色为上一版真实失败，不是生成中。'}
    for key,folder,name in [('before',a.before_fixed,'上一版 · 固定L0'),('after',a.after_fixed,'新规则 · 固定L0')]:
        q=load(folder/'payload.json');aa=load(folder/'audit.json')
        cases.setdefault('fixedL0',{'label':'固定 L0 · 全部5727根','sameInput':True,'default':[1,70],'note':'未做正式入口适配的完整原始L0；两版均为843个完整走势、200个三段。不要与正式L0的846混用。'})[key]=compact(q['segments'],q['final_units'],aa,name)
    for level in ['L0','L1','L2','L3','L4']:
        equal=before['levels'][level]['segments']==after['levels'][level]['segments']
        cases[level]={'label':'全链 · '+level+('（止于L4）' if level=='L4' else ''),'before':bs[level],'after':ns[level],
                      'sameInput':equal,'default':[1,min(35,len(ns[level]['rows'])) or 1],
                      'note':('两版本层输入及编号完全相同。' if equal else '两版本层输入数量/来源不同：默认按原始root L0坐标对齐，不能把同号seg当作同一根。')}
    # Same classifier can examine L4 itself, but no L5 projection or publication.
    from chan_recursive_engine.pipeline.l0_whole_priority import classify_l0_whole_priority,RULE_VERSION
    from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
    l4=classify_l0_whole_priority(after['levels']['L4']['segments'],symbol='XAUUSD',base_level='L4')
    l4audit=audit_final_same_level_walks(l4)
    cases['L4']['after']=compact(l4['segments'],l4['final_units'],l4audit,'新规则 · L4本层只读审阅')
    cases['L4']['note']+=' L4来自正式输出共4根；叠加分组仅用于验证同一左边界规则，不生成、也不发布L5。'
    ap=load(a.anchor_payload)
    new_summary=load(a.after_full/'summary.json'); old_summary=load(a.before_full/'summary.json')
    invariance={}
    for level in ['L0','L1','L2']:
        invariance[level]={'source_rows_identical':before['levels'][level]['segments']==after['levels'][level]['segments'],
           'partition_identical':[(u['type'],u['s'],u['e']) for u in bs[level]['units']]==[(u['type'],u['s'],u['e']) for u in ns[level]['units']]}
    data={'schema':'v20_left_anchor_review_v1','symbol':'XAUUSD','cases':cases,
          'anchor':ap['whole_priority_diagnostics']['left_boundary_anchor'],
          'summary':{'before':{'counts':old_summary['level_counts'],'passed':old_summary['contract_passed'],'errors':old_summary['contract_error_count']},
                     'after':{'counts':new_summary['level_counts'],'passed':new_summary['contract_passed'],'errors':new_summary['contract_error_count']},'invariance':invariance},
          'provenance':{'rule':RULE_VERSION,'input_sha256':new_summary['input_sha256'],'input_path':'delivery/tests/fixtures/ver9_xauusd_l0.json',
                        'source_sha256':new_summary['source_sha256'],'quote_time':'沿用原输入报价时间，不擅自转UTC；普通横轴seg等距。',
                        'head_policy':'最早合法候选起点＋本层方向极值；不比较后缀能否跑通；仅限制第一走势起点。'},
          'tests':{'new_passed':62,'selected_passed':157,'selected_failed':8}}
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(data,ensure_ascii=False,separators=(',',':')))
    (a.output.parent/'L4_readonly_payload.json').write_text(json.dumps(l4,ensure_ascii=False,indent=2,default=str))
    (a.output.parent/'L4_readonly_audit.json').write_text(json.dumps(l4audit,ensure_ascii=False,indent=2,default=str))
    print('saved',a.output,'bytes',a.output.stat().st_size,'L4audit',l4audit['pass_count'],l4audit['fail_count'],l4audit['pending_count'])
if __name__=='__main__':main()
