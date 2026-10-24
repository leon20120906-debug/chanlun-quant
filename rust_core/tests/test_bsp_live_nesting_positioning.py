from copy import deepcopy
from datetime import datetime,timedelta
from pathlib import Path
import json,sys
import pytest
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'rust_core/src'),str(ROOT/'delivery/src'),str(ROOT/'tests/ver9')]
from chan_bsp.online.nesting_positioning import build_live_nesting_observations,observe_live_nesting_positioning,LIVE_NESTING_RULES_REVISION
from mt5_sync_support.sidepath_observers import SidepathObserverStage
from chan_recursive_engine.signals import l0_terminal as terminal
from chan_recursive_engine.signals import macd_divergence as metrics_module
from test_l0_terminal import _source,_klines,_stamp,_metrics,_patch_metrics

def clock(minute):
 return {'as_of_bar_seq':minute,'as_of_bar_close_time':_stamp(minute),'generation_seq':minute,'snapshot_revision':f'prefix-{minute}','rules_revision':LIVE_NESTING_RULES_REVISION}
def fixture(monkeypatch,direction='down'):
 _patch_metrics(monkeypatch,direction=direction)
 source=_source(direction=direction);bars=_klines(direction=direction)
 sign=1 if direction=='down' else -1
 def price(x):return x if sign==1 else 200-x
 def row(idx,d,start,end,p1,p2,sure=True):return {'idx':idx,'direction':d,'t1':_stamp(start),'t2':_stamp(end),'p1':price(p1),'p2':price(p2),'is_sure':sure,'source_root_l0_segment_indices':[idx]}
 other='up' if direction=='down' else 'down'
 raw=[row(1,direction,0,20,95,80),row(2,other,20,40,80,100),row(3,direction,40,60,100,85),row(4,other,60,64,85,120),row(5,direction,64,68,120,100),row(6,other,68,70,100,110),row(7,direction,70,76,110,98,False)]
 # native up fixture starts90 and ends103; mirror raw down C manually binds.
 if direction=='up':
  raw[6].update(p1=90.,p2=103.)
  raw[5]['p2']=90.;raw[4]['p2']=100.;raw[5]['p1']=100.
 l1=[dict(r) for r in raw[:3]]
 center={'center_id':1,'core_segment_indices':[1,2,3],'segment_indices':[1,2,3],'end_seg_idx':3,'zd':85. if sign==1 else 104.,'zg':95. if sign==1 else 115.}
 bundle={'levels':{'L0':{'segments':raw[:-1],'watch_segments':raw},'L1':{'segments':l1,'watch_segments':l1}},'centers_by_level':{'L1':[]},'watch_centers_by_level':{'L1':[center]}}
 def bound_metrics(*,segments,**kwargs):
  result={}
  for r in segments:
   m=dict(_metrics(direction=direction)[2 if r['idx']==7 else 0]);m.update(segment_t1=r['t1'],segment_t2=r['t2'],source_root_l0_segment_indices=r['source_root_l0_segment_indices'],macd_revision='same-prefix')
   result[r['idx']]=m
  return result
 monkeypatch.setattr(metrics_module,'build_segment_macd_metrics_by_idx',bound_metrics)
 macd=[{'time_key':datetime.fromisoformat(r['time']),'macd':0.,'dif':0.,'dea':0.} for r in bars]
 return bundle,source,bars,macd

def build(data):
 b,s,k,m=data
 return build_live_nesting_observations(bundle=b,terminal_source=s,klines=k,l0_metrics={},macd_rows=m,symbol='XAUUSD',base_level='1M')

@pytest.mark.parametrize('direction',['down','up'])
def test_native_nested_hint_before_formal_l1_and_watch_tail(monkeypatch,direction):
 data=fixture(monkeypatch,direction);payload=build(data)
 assert payload['status']=='ok',payload
 assert len(payload['observations'])==1,payload
 obs=payload['observations'][0]
 assert obs['bsp_code']==('3B' if direction=='down' else '3S')
 assert obs['formal_bsp'] is False and obs['execution_allowed'] is False
 assert obs['terminal_l0_root_indices']==[7]
 assert obs['terminal_evidence']['current_stroke_complete'] is False
 assert obs['evidence_complete_time']==_stamp(80)


def test_native_root_mismatch_future_fractal_and_second_return_rejected(monkeypatch):
 data=fixture(monkeypatch);data[1]['segments'][0]['source_root_l0_segment_indices']=[999]
 assert not build(data)['observations']
 data=fixture(monkeypatch);data[1]['fractals'][0]['formed_at_time']=_stamp(82)
 assert not build(data)['observations']
 data=fixture(monkeypatch);data[0]['levels']['L1']['watch_segments'].append({'idx':4,'direction':'down','is_sure':True,'source_root_l0_segment_indices':[4,5]})
 blocked=build(data)
 assert not blocked['observations'] and 'first_return_already_completed' in blocked['evaluations'][0]['missing_evidence']


def test_one_response_allowed_later_response_cannot_reuse_old_c(monkeypatch):
 data=fixture(monkeypatch);raw=data[0]['levels']['L0']['watch_segments']
 raw.append({'idx':8,'direction':'up','t1':_stamp(76),'t2':_stamp(79),'p1':98.,'p2':107.,'is_sure':False,'source_root_l0_segment_indices':[8]})
 assert build(data)['observations'][0]['response_l0_root_indices']==[8]
 raw.append({'idx':9,'direction':'down','t1':_stamp(79),'t2':_stamp(80),'p1':107.,'p2':101.,'is_sure':False,'source_root_l0_segment_indices':[9]})
 assert not build(data)['observations']


def ready_payload():
 obs={'observation_id':'same-live-C','bsp_code':'3B','side':'buy','pivot_time':_stamp(76),'pivot_price':98.,'center':{'zd':85.,'zg':90.},'center_root_indices':[1,2,3],'terminal_l0_root_indices':[7],'evidence_complete_time':_stamp(80),'trigger_price':106.,'status':'POSITIONING_READY','formal_bsp':False,'execution_allowed':False}
 return {'status':'ok','observations':[obs],'evaluations':[obs]}


def test_issuance_duplicate_invalidation_and_immutable_past():
 p=ready_payload();s=observe_live_nesting_positioning(payload={'status':'ok'},clock=clock(79),klines=_klines(direction='down')[:79])
 s=observe_live_nesting_positioning(payload=p,clock=clock(80),previous_state=s,klines=_klines(direction='down')[:80])
 assert len(s['new_alerts'])==1
 issued=deepcopy(s['alerts'][0]);assert issued['first_hint_time']==_stamp(80)
 s=observe_live_nesting_positioning(payload=p,clock=clock(80),previous_state=s)
 assert not s['new_alerts'] and s['alerts']==[issued]
 failed=[{**_klines(direction='down')[-1],'time':_stamp(80),'low':97.}]
 s=observe_live_nesting_positioning(payload=p,clock=clock(81),previous_state=s,klines=failed)
 assert s['records']['same-live-C']['status']=='INVALIDATED'
 assert s['alerts']==[issued] and len(s['journal'])==2
 assert s['display_markers'][0]['hint_time']==issued['first_hint_time'] and s['display_markers'][0]['status']=='INVALIDATED'


@pytest.mark.parametrize('mode',['initial','gap','rule','same_bar_change'])
def test_warmup_gap_rule_upgrade_and_nonadvancing_change_never_backfill(mode):
 p=ready_payload();s=observe_live_nesting_positioning(payload={'status':'ok'},clock=clock(79))
 if mode=='initial':s={}
 if mode=='gap':s['gap']=True
 if mode=='rule':s['rules_revision']='old'
 if mode=='same_bar_change':
  changed={**clock(79),'snapshot_revision':'changed'}
  s=observe_live_nesting_positioning(payload=p,clock=changed,previous_state=s)
  assert s['gap'] and s['observation_status']=='blocked'
 s=observe_live_nesting_positioning(payload=p,clock=clock(80),previous_state=s)
 assert not s['alerts']
 s=observe_live_nesting_positioning(payload=p,clock=clock(81),previous_state=s)
 assert not s['alerts']


def test_staged_adapter_preserves_private_state_and_exports_separate_lane(monkeypatch,tmp_path):
 import mt5_sync_support.sidepath_observers as adapter
 path=tmp_path/'state.json';path.write_text(json.dumps({'setups':{'retired':{'state':'CANCELLED'}},'live_nesting_positioning':observe_live_nesting_positioning(payload={'status':'ok'},clock=clock(79))}))
 def formal(**kwargs):
  prior=json.loads(path.read_text());prior['formal_outbox']=['unchanged'];path.write_text(json.dumps(prior));return {'observation_status':'observed'}
 monkeypatch.setattr(adapter,'observe_official_bsp_prefix',formal)
 stage=SidepathObserverStage(symbol='XAUUSD',base_level='1M',online_state_path=path)
 payload={'status':'ok','snapshot_revision':'prefix80','events':[],'live_nesting_observations':ready_payload()}
 # UTC epoch must agree with the actual bar clock for adapter calls.
 prior=json.loads(path.read_text());import calendar
 prior['live_nesting_positioning']['last_clock']['as_of_bar_seq']=calendar.timegm(datetime.fromisoformat(_stamp(78)).utctimetuple())
 policy=adapter._canonical_revision({'positioning':LIVE_NESTING_RULES_REVISION,'source_policy':None})
 prior['live_nesting_positioning']['last_clock']['rules_revision']=policy
 prior['live_nesting_positioning']['source_policy_revision']=policy
 path.write_text(json.dumps(prior))
 result=stage.observe_bsp(event_bundle=payload,klines=_klines(direction='down')[:80])
 persisted=json.loads(path.read_text())
 assert persisted['setups']['retired']['state']=='CANCELLED'
 assert persisted['formal_outbox']==['unchanged']
 assert len(persisted['live_nesting_positioning']['alerts'])==1
 assert payload['live_nesting_positioning']==result['live_nesting_positioning']


def test_native_bridge_keeps_list_api_and_terminal_source(monkeypatch,tmp_path):
 from mt5_sync_support import job
 source={'schema_version':1,'strokes':[{'idx':0}]}
 monkeypatch.setattr(job,'run_rust_l0',lambda *args,**kw:{'segments':[{'idx':0}],'terminal_source':source})
 rows=job._run_symbol_rust_l0(base_level='1M',legacy_stub='gold',symbol_dir=tmp_path,rust_bin='unused',rust_timeout=1,analysis_rows=[])
 assert isinstance(rows,list) and rows==[{'idx':0}] and rows.terminal_source is source


def test_formal_upgrade_requires_same_core_and_terminal_roots_and_is_observed_now():
 p=ready_payload();s=observe_live_nesting_positioning(payload={'status':'ok'},clock=clock(79))
 s=observe_live_nesting_positioning(payload=p,clock=clock(80),previous_state=s,klines=_klines(direction='down')[:80])
 e={'bsp_code':'3B','side':'buy','event_time':_stamp(76),'event_price':98.,'event_revision':'formal-revision',
    'center':{'core_root_l0_segment_indices':[1,2,3]},'critical_leg':{'root_l0_segment_indices':[5,6,999]}}
 s=observe_live_nesting_positioning(payload=p,clock=clock(81),previous_state=s,formal_events=[e])
 assert s['records']['same-live-C']['status']=='ACTIVE'
 e['critical_leg']['root_l0_segment_indices']=[5,6,7]
 s=observe_live_nesting_positioning(payload=p,clock=clock(82),previous_state=s,formal_events=[e])
 assert s['records']['same-live-C']['status']=='FORMAL_SHAPE_CONFIRMED'
 assert s['records']['same-live-C']['status_at']==_stamp(82)
 assert s['alerts'][0]['first_hint_time']==_stamp(80)


def test_shared_macd_slice_is_time_bound(monkeypatch):
 _patch_metrics(monkeypatch,direction='down')
 bars=_klines(direction='down')
 supplied=[{'time_key':datetime.fromisoformat(r['time']),'macd':0.,'dif':0.,'dea':0.} for r in bars]
 supplied[-1]['time_key']=datetime.fromisoformat(_stamp(82))
 result=terminal.analyze_l0_terminals(_source(direction='down'),klines=bars,market_time=_stamp(81),macd_rows=supplied)
 assert 'supplied_macd_prefix_mismatch' in result['errors']
 assert not result['observations'][0]['timing_ready']


def test_mt5_advisory_joins_same_transaction_and_rolls_back(tmp_path):
 from mt5_sync_support import higher_level
 from chan_recursive_engine.pipeline.publication_transaction import create_transaction_group
 root=tmp_path/'mt5';root.mkdir();stub='XAUUSD_KL_TYPE_K_1M'
 destination=root/(stub+'_live_nesting.json');destination.write_text('{"old":true}')
 group=create_transaction_group(tmp_path/'local',stub=stub)
 journal={'transaction_group':group,'transactions':[]}
 state=observe_live_nesting_positioning(payload={'status':'ok'},clock=clock(79))
 state=observe_live_nesting_positioning(payload=ready_payload(),clock=clock(80),previous_state=state,klines=_klines(direction='down')[:80])
 path=higher_level._stage_live_nesting_display(positioning=state,mt5_dir=root,stub=stub,publication_journal=journal)
 displayed=json.loads(path.read_text())
 assert displayed['execution_allowed'] is False and displayed['formal_bsp'] is False
 assert displayed['display_markers'][0]['hint_time']==_stamp(80)
 assert str(destination.name) in higher_level._official_mt5_names(stub)
 higher_level._rollback_publication_journal(journal)
 assert json.loads(destination.read_text())=={'old':True}


def test_source_rule_change_keeps_old_hint_unknown_and_never_confirms_on_warmup():
 p=ready_payload();s=observe_live_nesting_positioning(payload={'status':'ok'},clock=clock(79))
 s=observe_live_nesting_positioning(payload=p,clock=clock(80),previous_state=s,klines=_klines(direction='down')[:80])
 issued=deepcopy(s['alerts'])
 c={**clock(81),'rules_revision':'new-geometry-policy'}
 s=observe_live_nesting_positioning(payload=p,clock=c,previous_state=s)
 assert s['observation_status']=='warmup' and not s['new_alerts']
 assert s['records']['same-live-C']['status']=='UNKNOWN' and s['alerts']==issued


def test_native_end_earlier_than_local_break_does_not_hide_positioning_time(monkeypatch):
 data=fixture(monkeypatch)
 segment=data[1]['segments'][0];segment['is_sure']=True
 segment['termination'].update(reason='native_end',all_constituent_strokes_sure=True,element_inside_is_sure=True,retained_eigen_third_was_sure=True,native_end_known_at=_stamp(77))
 p=build(data)
 assert len(p['observations'])==1
 assert p['observations'][0]['evidence_complete_time']==_stamp(80)
 assert p['observations'][0]['trigger_price']==106.


def test_historical_shape_event_cannot_upgrade_live_record():
 p=ready_payload();s=observe_live_nesting_positioning(payload={'status':'ok'},clock=clock(79))
 s=observe_live_nesting_positioning(payload=p,clock=clock(80),previous_state=s,klines=_klines(direction='down')[:80])
 e={'bsp_code':'3B','side':'buy','event_time':_stamp(76),'event_price':98.,'event_revision':'historical-revision',
    'analysis_lane':'historical_morphology','center':{'core_root_l0_segment_indices':[1,2,3]},'critical_leg':{'root_l0_segment_indices':[5,6,7]}}
 s=observe_live_nesting_positioning(payload=p,clock=clock(81),previous_state=s,formal_events=[e])
 assert s['records']['same-live-C']['status']=='ACTIVE'
