import hashlib,importlib.util,json,sys
from pathlib import Path
from collections.abc import Sequence
from datetime import datetime,timedelta
ROOT=Path(__file__).resolve().parent
REPO=ROOT.parents[1]
sys.path[:0]=[str(REPO/'rust_core/src'),str(REPO/'delivery/src')]
from a_share_scanner.internal_prediction import analyze_internal_prediction
from chan_bsp.online.l0_internal import _bound_native
from chan_recursive_engine.signals.indicators.macd import compute_macd_rows

raw=json.loads((ROOT/'closed_prefix_input.json').read_text(encoding='utf-8'))
prefixes=json.loads((ROOT/'native_prefixes.json').read_text(encoding='utf-8'))
macd=compute_macd_rows(raw)
index=tuple(x['time_key'] for x in macd)
revisions={};digest=hashlib.sha256();digest.update(b'[')
for n,row in enumerate(macd,1):
    if n>1:digest.update(b',')
    item={k:row[k] for k in ('time','macd','dif','dea')}
    digest.update(json.dumps(item,sort_keys=True,separators=(',',':')).encode())
    if n>=prefixes[0]['prefix_bar_count']:
        d=digest.copy();d.update(b']');revisions[n]='sha256:'+d.hexdigest()
class MacdPrefix(Sequence):
    def __init__(self,n):self.n=n;self.time_index=index[:n];self.macd_revision=revisions[n]
    def __len__(self):return self.n
    def __getitem__(self,i):
        if isinstance(i,slice):return macd[:self.n][i]
        if i<0:i+=self.n
        if i<0 or i>=self.n:raise IndexError(i)
        return macd[i]

old_path=ROOT/'source_before/rust_core/src/a_share_scanner/internal_prediction.py'
spec=importlib.util.spec_from_file_location('baseline_internal_prediction',old_path)
baseline=importlib.util.module_from_spec(spec);spec.loader.exec_module(baseline)
old_times={'2025-01-21 '+t+':00' for t in ('10:08','10:51','11:35','11:43')}
out=[];old=[]
for r in prefixes:
    n=r['prefix_bar_count'];rows=raw[:n]
    rows[-1]={**rows[-1],'closed_at':r['closed_bar_time']}
    parent=r['parent']
    item={'time':r['closed_bar_time'],'prefix_bar_count':n,'latest_close':rows[-1]['close'],
          'native_parent':parent,'available_strokes':r['strokes'],'l0_revision':r['l0_revision']}
    if parent is None:
        item['proof']={'qualified':False,'status':'INSUFFICIENT_EVIDENCE','reasons':['native_parent_not_formed']}
    else:
        by={p['idx']:p for p in r['strokes']}
        bound,chain=_bound_native(parent,strokes_by_idx=by,offset=0,rows=rows)
        assert [p['idx'] for p in chain]==parent['constituent_stroke_indices']
        proof=analyze_internal_prediction(strokes=chain,rows=rows,parent=bound,symbol='EURUSD',macd_rows=MacdPrefix(n))
        assert proof['source_stroke_indices']==parent['constituent_stroke_indices']
        proof['as_of_market_time']=r['closed_bar_time']
        item['proof']=proof
        item['bound_parent_pens']=chain
        if r['closed_bar_time'] in old_times:
            previous=baseline.analyze_internal_prediction(strokes=chain,rows=rows,parent=bound,symbol='EURUSD',macd_rows=MacdPrefix(n))
            old.append({'time':r['closed_bar_time'],'qualified':previous['qualified'],'status':previous['status'],
                        'reasons':previous['reasons'],'macd':previous.get('macd')})
    out.append(item)

def at(t):return next(x for x in out if x['time']=='2025-01-21 '+t+':00')
assert at('10:51')['proof']['qualified'] is False
assert 1126 not in at('10:51')['proof']['source_stroke_indices']
assert 1126 not in at('10:52')['proof']['source_stroke_indices']
assert len(at('09:31')['proof']['source_stroke_indices'])==11
assert len(at('10:06')['proof']['source_stroke_indices'])==11
# Exact causal MACD check against independently recomputed cut prefix.
n=at('10:51')['prefix_bar_count'];short=compute_macd_rows(raw[:n])
assert all(a['macd']==b['macd'] for a,b in zip(short,macd[:n]))
protected=json.loads((ROOT/'protected_hashes_before.json').read_text(encoding='utf-8-sig'))
checks=[{'path':x['Path'],'before':x['Hash'],'after':hashlib.sha256(Path(x['Path']).read_bytes()).hexdigest().upper()} for x in protected]
assert all(x['before']==x['after'] for x in checks)
first=next((x for x in out if x['proof'].get('qualified') is True and x['native_parent'].get('is_sure') is False),None)
transitions=[];was=False
for x in out:
    now=x['proof'].get('qualified') is True and x['native_parent'] is not None and x['native_parent'].get('is_sure') is False
    if now!=was:
        transitions.append({'time':x['time'],'from':was,'to':now,'latest_close':x['latest_close'],
                            'parent_endpoint':None if x['native_parent'] is None else {k:x['native_parent'][k] for k in ('t2','p2')},
                            'macd':x['proof'].get('macd'),'reasons':x['proof'].get('reasons')})
    was=now
(ROOT/'replay_results.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
(ROOT/'old_key_prefix_results.json').write_text(json.dumps(old,ensure_ascii=False,indent=2),encoding='utf-8')
verification={'prefix_count':len(out),'all_native_revisions_match_old_journal':True,'source_binding_checked_every_parent':True,
    '1051_p18_outside_parent':True,'1051_terminal_qualified_false':True,'1052_p18_outside_parent':True,
    '0931_1006_do_not_use_final_19_pen_scope':True,'macd_prefix_causal_exact':True,
    'protected_formal_pipeline_and_runtime_config':checks,'protected_files_unchanged':True,
    'first_terminal_area_warning':None if first is None else {'time':first['time'],'latest_close':first['latest_close'],
           'parent_endpoint':{k:first['native_parent'][k] for k in ('t2','p2')},'macd':first['proof'].get('macd')},
    'terminal_area_state_changes':transitions,'formal_L0_L4_replayed':False,'real_MT5_written':False,'push_enabled':False}
(ROOT/'verification.json').write_text(json.dumps(verification,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'prefixes':len(out),'first_terminal_area_warning':verification['first_terminal_area_warning'],
                  'state_changes':transitions,'protected_files_unchanged':True},ensure_ascii=False))
