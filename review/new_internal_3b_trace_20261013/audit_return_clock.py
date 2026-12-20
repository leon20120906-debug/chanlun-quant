import json,sys,hashlib,time,os
from pathlib import Path
P=Path(__file__).resolve().parent;REPO=P.parents[1]
sys.path[:0]=[str(REPO/'delivery/src'),str(REPO/'rust_core/src')]
os.environ['CHAN_INCREMENTAL_SCOPE']='off'
from chan_recursive_engine.pipeline import l0_whole_priority as W
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.production_api import build_official_sidepath_snapshot,validate_l0_to_l4_sidepath_bundle
main=json.loads((P/'case_prefixes.json').read_text(encoding='utf-8'))
early=json.loads((P/'early_return_prefixes.json').read_text(encoding='utf-8'))
gap=json.loads((P/'gap_return_prefixes.json').read_text(encoding='utf-8'))
all_prefixes=sorted({q['closed_bar_time']:q for q in [*early,*gap,*main]}.values(),key=lambda q:q['closed_bar_time'])
Q=[q for q in all_prefixes if any(a['idx']+1==190 and a['t1']=='2025-01-21 05:15:00' and a['p1']==1.03999 for a in q['l0_segments'])]
raw=json.loads((P/'closed_input.json').read_text(encoding='utf-8'))
out=[];cache={};started=time.perf_counter()
for q in Q:
    key=q['l0_revision']
    if key not in cache:
        rows=W.normalize_source([{**a,'idx':a['idx']+1} for a in q['l0_segments']]);ids=[a['idx'] for a in rows]
        ctx=L0ThirdBspContext(rows);by={a['idx']:a for a in rows}
        starts=[ids.index(i) for i in [184,188] if i in ids]
        graph,diag=W.build_candidates(rows,third_bsp_context=ctx,_start_offsets=starts,_end_limits={s:ids.index(190) for s in starts})
        def edge(first,last,g,domain):
            return next((c for v in g.values() for c in v if c['start_seg_idx']==first and c['end_seg_idx']==last),None)
        c7=edge(184,190,graph,rows);c3=edge(188,190,graph,rows)
        right=len(rows)
        while right and rows[right-1]['is_sure'] is False:right-=1
        domain=[a for a in rows[:right] if a['idx']>=179]
        structural,_=W.build_candidates(domain,third_bsp_context=ctx,_apply_reverse_origin_gate=False,_segment_by_idx=by)
        q0,_=W._v27_extreme_reverse_filtered_graph(domain,structural,third_bsp_context=ctx,segment_by_idx=by)
        qualified,_,qw=W._v30_three_seg_strict_successor_qualified_graph(domain,structural,q0,third_bsp_context=ctx,segment_by_idx=by)
        strict=W._v30_q0_survivor_graph(q0,qualified)
        completed,proofs=W._v27_completed_candidate_graph(domain,qualified,strict_confirmation_graph=strict,strict_successor_qualification_witnesses=qw)
        done=edge(188,190,completed,domain);witness=proofs.get((done['start_offset'],done['end_offset']+1)) if done else None
        cache[key]={'fixed_184_190_shape_admitted':c7 is not None,'replacement_188_190_shape_admitted':c3 is not None,
            'replacement_terminal_strict':W._candidate_terminal_is_directional_p1_p2_extreme(rows,c3) if c3 else False,
            'replacement_sources_sure':all(by[i]['is_sure'] for i in [188,189,190]),
            'replacement_completed':done is not None,'completion_witness':witness,
            'C_endpoint':{k:by[190][k] for k in ['t2','p2','is_sure']},
            'successor_sources':[{k:a[k] for k in ['idx','t2','p2','is_sure']} for a in rows if 191<=a['idx']<=193]}
    out.append({'time':q['closed_bar_time'],'close':raw[q['prefix_bar_count']-1]['close'],**cache[key]})
assert not any(x['fixed_184_190_shape_admitted'] for x in out)
first=next(x for x in out if x['replacement_completed'])
assert first['time']=='2025-01-21 17:09:00'
checks=[]
for t in ['17:08','17:09']:
    q=next(q for q in Q if q['closed_bar_time']=='2025-01-21 '+t+':00')
    b=build_official_sidepath_snapshot(q['l0_segments'],symbol='EURUSD',base_level='1M')
    v=validate_l0_to_l4_sidepath_bundle(b);assert v['passed']
    selected=next((a for a in b['levels']['L1']['segments'] if a['source_root_l0_segment_indices']==[188,189,190]),None)
    watch=next((a for a in b['watch_segments_by_level']['L1'] if a['source_root_l0_segment_indices']==[188,189,190]),None)
    (P/('return_bundle_'+t.replace(':','')+'.json')).write_text(json.dumps(b,ensure_ascii=False),encoding='utf-8')
    checks.append({'time':q['closed_bar_time'],'contract_passed':v['passed'],'formal_L1_return':selected,'watch_L1_return':watch})
assert checks[0]['formal_L1_return'] is None and checks[1]['formal_L1_return'] is not None
(P/'return_structure_clock.json').write_text(json.dumps(out,ensure_ascii=False),encoding='utf-8')
center_first=next(q['closed_bar_time'] for q in all_prefixes if all(any(a['idx']+1==i and a['is_sure'] for a in q['l0_segments']) for i in [185,186,187]))
first_shape=next(x['time'] for x in out if x['replacement_188_190_shape_admitted'])
source_changes=[];previous=False
for x in out:
    if x['replacement_sources_sure']!=previous:
        source_changes.append({'time':x['time'],'sources_sure':x['replacement_sources_sure']});previous=x['replacement_sources_sure']
summary={'prefixes':len(out),'first_prefix':out[0]['time'],'last_prefix':out[-1]['time'],'unique_tail_revisions':len(cache),'fixed_184_190_first_admitted':None,
    'core_185_187_first_all_sources_sure':center_first,'replacement_first_shape_admitted':first_shape,
    'replacement_source_confirmation_changes':source_changes,
    'replacement_first_terminal_strict':next(x['time'] for x in out if x['replacement_terminal_strict']),
    'replacement_first_sources_sure':next(x['time'] for x in out if x['replacement_sources_sure']),
    'replacement_first_complete':first,'full_official_snapshot_checks':checks,
    'scope':'bound candidate and production completion graph, plus two full official stateless snapshots; not a historical frozen production checkpoint',
    'elapsed_s':round(time.perf_counter()-started,2),'push_enabled':False,'source_rules_modified':False}
protected=json.loads((P/'protected_hashes_before.json').read_text(encoding='utf-8'))
assert all(hashlib.sha256(Path(f).read_bytes()).hexdigest()==h for f,h in protected.items())
summary['protected_files_unchanged']=len(protected)
(P/'return_structure_verification.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'prefixes':len(out),'first_completed':first['time'],'reference_close':first['close'],'full_contracts':2,'elapsed_s':summary['elapsed_s']},ensure_ascii=False))
