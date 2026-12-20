import calendar,hashlib,json,os,sys,time
from functools import lru_cache
from pathlib import Path
from datetime import datetime
ROOT=Path(__file__).resolve().parent;REPO=ROOT.parents[1]
sys.path[:0]=[str(REPO/'rust_core/src'),str(REPO/'delivery/src')]
# No historical verified checkpoint exists here. Use the official stateless
# prefix API, rather than fabricating a frozen production predecessor.
os.environ['CHAN_INCREMENTAL_SCOPE']='off'
os.environ['CHAN_PENDING_WINDOW_L2_COUNT']='2'
from chan_recursive_engine.production_api import build_official_sidepath_snapshot,validate_l0_to_l4_sidepath_bundle
from chan_recursive_engine.signals.indicators.macd import compute_macd_rows
from chan_recursive_engine.signals.macd_divergence import build_segment_macd_metrics_by_idx
from chan_bsp.macd_input import ValidatedMacdRows,_macd_prefix_revisions
from chan_bsp.bundle import build_official_bsp_event_bundle
from chan_bsp.online.orchestrator import OnlineBspOrchestrator
from chan_bsp.online.nesting_positioning import observe_live_nesting_positioning,live_nesting_revision
from chan_bsp.online.l0_internal import _bound_native,_fractal_evidence
from chan_bsp.online import l0_internal as internal_observer_module
from a_share_scanner.internal_prediction import analyze_internal_prediction
from chan_bsp.events import BSP_RULES_REVISION
# Harness-only memoization of a pure timestamp parser. Every miss invokes the
# original parser; no structure, MACD, readiness gate or price is mocked.
original_time_parser=internal_observer_module._parse_time
internal_observer_module._parse_time=lru_cache(maxsize=100000)(original_time_parser)
from chan_recursive_engine.signals.indicators import macd as indicator_module
original_indicator_time_parser=indicator_module.parse_time_key
indicator_module.parse_time_key=lru_cache(maxsize=100000)(original_indicator_time_parser)
def rev(x):return 'sha256:'+hashlib.sha256(json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
prefixes=json.loads((ROOT/'case_prefixes.json').read_text(encoding='utf-8'))
raw=json.loads((ROOT/'closed_input.json').read_text(encoding='utf-8'));macd=compute_macd_rows(raw)
time_index=tuple(x['time_key'] for x in macd)
prefix_revisions=_macd_prefix_revisions(macd)
revs={n:prefix_revisions[n] for n in range(prefixes[0]['prefix_bar_count'],len(macd)+1)}
formal_observer=OnlineBspOrchestrator(symbol='EURUSD',base_level='1M',state_path=None)
previous_state=None;last_l0_revision=None;bundle=None;validation=None;positioning=None;results=[];actual_updates=0
gate_line=next(i for i,x in enumerate((REPO/'rust_core/src/chan_bsp/online/nesting_positioning.py').read_text(encoding='utf-8').splitlines(),1)
               if 'if not div.get' in x)
selected={'2025-01-21 '+t+':00' for t in ('10:41','11:35','11:41','11:43','12:29','12:30','12:31','23:41')}
started=time.perf_counter()
for ordinal,r in enumerate(prefixes,1):
    n=r['prefix_bar_count'];rows=raw[:n];source=r['terminal_source'];cutoff=r['closed_bar_time']
    validated=ValidatedMacdRows(macd[:n],source_count=n,source_first_time=time_index[0],source_last_time=time_index[n-1],
          source_first_close=rows[0]['close'],source_last_close=rows[-1]['close'],macd_revision=revs[n],time_index=time_index[:n],
          prefix_revisions=prefix_revisions[:n+1],copy_rows=False)
    native=next(x for x in source['segments'] if x['idx']==189)
    assert native['t1']=='2025-01-21 05:15:00'
    bound,chain=_bound_native(native,strokes_by_idx={x['idx']:x for x in source['strokes']},offset=0,rows=rows)
    internal=analyze_internal_prediction(strokes=chain,rows=rows,parent=bound,symbol='EURUSD',macd_rows=validated)
    fractal=_fractal_evidence(native=bound,terminal_source=source,rows=rows,offset=0,base_level='1M',cutoff=cutoff)
    a=next(x for x in source['segments'] if x['idx']==187)
    metrics=build_segment_macd_metrics_by_idx(segments=[a,native],klines=rows,macd_rows=validated)
    area_a=metrics[187]['negative_area'];area_c=metrics[189]['negative_area']
    record={'time':cutoff,'prefix_bar_count':n,'latest_close':rows[-1]['close'],
        'parent':native,'internal_proof':internal,'endpoint_fractal':fractal,
        'age_bars':n-1-native['end_bar_idx'],'outer_area_a':area_a,'outer_area_c':area_c,
        'outer_area_shrink':area_c<area_a,'price_below_A_endpoint':native['p2']<a['p2'],'case_live_captures':[],
        'ready_observations':[],'new_hints':[],'formal_case_decision':None,'formal_historical_case_events':[]}
    try:
        if r['l0_revision']!=last_l0_revision:
            next_bundle=build_official_sidepath_snapshot(r['l0_segments'],symbol='EURUSD',base_level='1M')
            next_validation=validate_l0_to_l4_sidepath_bundle(next_bundle)
            if next_validation.get('passed') is not True:raise ValueError('sidepath_contract_failed:'+str(next_validation.get('errors')))
            bundle=next_bundle;validation=next_validation
            last_l0_revision=r['l0_revision'];actual_updates+=1
        captures=[]
        def local_trace(frame,event,arg):
            if event=='line' and frame.f_lineno==gate_line:
                x=frame.f_locals;c=x.get('c') or {}
                if c.get('t1')=='2025-01-21 05:15:00':
                    captures.append({k:x.get(k) for k in ('a','b','c','center','core_roots','returned','first_return','completed_returns','div')})
            return local_trace
        def global_trace(frame,event,arg):
            return local_trace if frame.f_code.co_name=='build_live_nesting_observations' else None
        snapshot=formal_observer.snapshot()
        if cutoff in selected:sys.settrace(global_trace)
        try:events=build_official_bsp_event_bundle(bundle=bundle,symbol='EURUSD',base_level='1M',klines=rows,macd_rows=validated,
             contract_validation=validation,terminal_source=source,bundle_revision=validation['bundle_revision'],
             first_class_anchor_ledger=snapshot.get('realtime_first_class_anchor_ledger') or [],
             l0_trend_turn_anchor_ledger=snapshot.get('realtime_l0_trend_turn_anchor_ledger') or [])
        finally:sys.settrace(None)
        if events.get('status')!='ok':raise ValueError('event_bundle_unavailable:'+str(events.get('reason')))
        opened=datetime.fromisoformat(rows[-1]['time'])
        clock={'as_of_bar_seq':calendar.timegm(opened.utctimetuple()),'as_of_bar_close_time':cutoff,'generation_seq':ordinal,
               'snapshot_revision':events['snapshot_revision'],'rules_revision':BSP_RULES_REVISION}
        formal_state=formal_observer.observe(event_bundle=events,clock=clock,warmup=not snapshot.get('last_clock'))
        live=events['live_nesting_observations']
        lc={**clock,'snapshot_revision':rev({'structure':events['snapshot_revision'],'native_source':live.get('native_source_revision'),'status':live.get('status')}),
             'rules_revision':rev({'positioning':live_nesting_revision(),'source_policy':live.get('source_policy_revision')})}
        positioning=observe_live_nesting_positioning(payload=live,clock=lc,previous_state=positioning,klines=rows,formal_events=events.get('events') or [],
             processed_at='isolated_readonly_replay:'+cutoff)
        def case_item(x):
            return (x.get('bsp_code')=='3B' and (190 in (x.get('terminal_l0_root_indices') or [])
                or 190 in ((x.get('critical_leg') or {}).get('root_l0_segment_indices') or [])
                or (x.get('terminal_geometry') or {}).get('t1')=='2025-01-21 05:15:00'))
        record.update(contract_passed=True,event_bundle_status=events['status'],case_live_captures=captures,
            ready_observations=[x for x in live.get('observations') or [] if case_item(x)],
            new_hints=[x for x in positioning.get('new_alerts') or [] if case_item(x)],
            live_status=live['status'],live_reason=live.get('reason'),
            prospective_setup_count=events.get('prospective_tail_setup_count'),
            formal_historical_case_events=[x for x in events.get('historical_morphology_events') or [] if case_item(x)],
            formal_case_events=[x for x in events.get('events') or [] if case_item(x)],
            internal_live_evaluation=next((x for x in live.get('internal_evaluations') or [] if x.get('native_segment_idx')==189),None),
            update_mode=(bundle.get('authoritative_outcome') or {}).get('update_mode'))
        decision=formal_state.get('current_decision') or {}
        if decision.get('emitted') and case_item(decision.get('signal') or {}):record['formal_case_decision']=decision
        if cutoff in selected:
            (ROOT/('events_'+cutoff[11:16].replace(':','')+'.json')).write_text(json.dumps(events,ensure_ascii=False),encoding='utf-8')
            (ROOT/('bundle_'+cutoff[11:16].replace(':','')+'.json')).write_text(json.dumps(bundle,ensure_ascii=False),encoding='utf-8')
    except Exception as exc:
        sys.settrace(None)
        record.update(contract_passed=False,chain_error=type(exc).__name__+': '+str(exc),live_status='unavailable')
    results.append(record)
    if ordinal%100==0:print(json.dumps({'processed':ordinal,'time':cutoff,'elapsed_s':round(time.perf_counter()-started,1),
                                     'blocked_prefixes':sum(x.get('contract_passed') is not True for x in results)},ensure_ascii=False),flush=True)
(ROOT/'replay_results.json').write_text(json.dumps(results,ensure_ascii=False),encoding='utf-8')
protected=json.loads((ROOT/'protected_hashes_before.json').read_text(encoding='utf-8'))
assert all(hashlib.sha256(Path(path).read_bytes()).hexdigest()==h for path,h in protected.items())
case_ready=[x for x in results if x['ready_observations']]
case_hints=[x for x in results if x['new_hints']]
summary={'prefix_count':len(results),'first':results[0]['time'],'last':results[-1]['time'],'actual_structural_updates':actual_updates,
     'valid_contract_prefixes':sum(x.get('contract_passed') is True for x in results),
     'blocked_prefixes':[{'time':x['time'],'reason':x.get('chain_error')} for x in results if x.get('contract_passed') is not True],
     'case_ready_count':len(case_ready),'case_hint_count':len(case_hints),
     'first_hint_time':None if not case_hints else case_hints[0]['time'],
     'first_hint_price':None if not case_hints else case_hints[0]['new_hints'][0]['hint_price'],
     'formal_case_decision_count':sum(x['formal_case_decision'] is not None for x in results),
     'case_MACD_gate_reached_prefix_count':sum(bool(x['case_live_captures']) for x in results),
     'independent_terminal_audit_every_prefix':True,'state_policy':'official_stateless_current_prefix_snapshots_with_in_memory_observer_clock',
     'historical_production_checkpoint_available':False,'production_frozen_checkpoint_replay_claimed':False,
     'harness_only_pure_time_parser_cache':True,'decision_gates_mocked':False,
     'canonical_macd_prefix_hashes_from_production_helper':True,'line_trace_selected_evidence_prefixes_only':True,
     'source_rules_config_unchanged':True,'broker_run':False,'real_MT5_written':False,'push_enabled':False,
     'elapsed_s':round(time.perf_counter()-started,1)}
(ROOT/'verification.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(summary,ensure_ascii=False),flush=True)
