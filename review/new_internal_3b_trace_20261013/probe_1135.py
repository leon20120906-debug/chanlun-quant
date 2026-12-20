import json,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parent;REPO=ROOT.parents[1]
sys.path[:0]=[str(REPO/'rust_core/src'),str(REPO/'delivery/src')]
from chan_recursive_engine.production_api import build_official_sidepath_snapshot,validate_l0_to_l4_sidepath_bundle
from chan_bsp.bundle import build_official_bsp_event_bundle
from chan_recursive_engine.signals.indicators.macd import compute_macd_rows
from chan_recursive_engine.signals.macd_divergence import build_segment_macd_metrics_by_idx
r=json.loads((ROOT/'native_1135_full.json').read_text(encoding='utf-8'))
raw=json.loads((ROOT/'closed_input.json').read_text(encoding='utf-8'))[:r['prefix_bar_count']]
macd=compute_macd_rows(raw)
start=time.perf_counter();bundle=build_official_sidepath_snapshot(r['segments'],symbol='EURUSD',base_level='1M')
validation=validate_l0_to_l4_sidepath_bundle(bundle)
captures=[]
def trace(frame,event,arg):
    if frame.f_code.co_name=='build_live_nesting_observations' and event=='line':
        x=frame.f_locals;c=x.get('c') or {}
        if c.get('t1')=='2025-01-21 05:15:00' and frame.f_lineno==148:
            captures.append({k:x.get(k) for k in ('a','b','c','center','core_roots','returned','first_return','completed_returns','ma','mc','div')})
    return trace
sys.settrace(trace)
try:events=build_official_bsp_event_bundle(bundle=bundle,symbol='EURUSD',base_level='1M',klines=raw,macd_rows=macd,contract_validation=validation,terminal_source=r['terminal_source'])
finally:sys.settrace(None)
(ROOT/'probe1135_bundle.json').write_text(json.dumps(bundle,ensure_ascii=False),encoding='utf-8')
(ROOT/'probe1135_events.json').write_text(json.dumps(events,ensure_ascii=False),encoding='utf-8')
(ROOT/'probe1135_gate_capture.json').write_text(json.dumps(captures,ensure_ascii=False,indent=2),encoding='utf-8')
parents=[x for x in r['terminal_source']['segments'] if x['idx'] in (187,189)]
m=build_segment_macd_metrics_by_idx(segments=parents,klines=raw,macd_rows=macd)
print(json.dumps({'elapsed':time.perf_counter()-start,'contract':validation.get('passed'),'events_status':events.get('status'),
    'live_status':(events.get('live_nesting_observations') or {}).get('status'),
    'live_reason':(events.get('live_nesting_observations') or {}).get('reason'),
    'live_observations':(events.get('live_nesting_observations') or {}).get('observations'),
    'capture':captures,'outer_metrics':m},ensure_ascii=False))
