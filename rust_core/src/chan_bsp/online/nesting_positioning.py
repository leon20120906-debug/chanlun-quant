"""Causal, revocable 3B/3S positioning. This module cannot publish formal BSPs."""
from __future__ import annotations
import bisect
import hashlib
import json
import math
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence
from ..macd import completed_leg_directional_macd_area_proxy
from .clock import validate_observation_clock

LIVE_NESTING_RULES_REVISION = 'live-nesting-pen-intercenter-terminal-area-v4'

def live_nesting_revision():
    """Expire advisory caches without changing authoritative V33 cuts."""
    from pathlib import Path
    from a_share_scanner import internal_prediction
    from .. import outer_intervals
    from . import l0_internal
    digest=hashlib.sha256()
    for source in (
        __file__, internal_prediction.__file__, l0_internal.__file__,
        outer_intervals.__file__,
    ):
        digest.update(Path(source).read_bytes())
    return 'sha256:'+digest.hexdigest()

def _time(value):
    return datetime.fromisoformat(str(value).replace('T',' ').replace('Z',''))
def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,default=str,separators=(',',':')).encode()).hexdigest()
def _dir(row):
    return str(row.get('direction') or row.get('dir') or '').lower()
def _roots(row):
    return [int(x) for x in row.get('source_root_l0_segment_indices',[])]
def _geometry(row):
    return (_dir(row),str(row.get('t1','')),str(row.get('t2','')),float(row['p1']),float(row['p2']))
def _same_geometry(a,b):
    aa,bb=_geometry(a),_geometry(b)
    return aa[:3]==bb[:3] and all(math.isclose(x,y,rel_tol=1e-10,abs_tol=1e-8) for x,y in zip(aa[3:],bb[3:]))
def _low(row):
    return min(float(row[k]) for k in ('p1','p2','low') if row.get(k) is not None)
def _high(row):
    return max(float(row[k]) for k in ('p1','p2','high') if row.get(k) is not None)

def build_live_nesting_observations(*, bundle, terminal_source, klines, l0_metrics, macd_rows, symbol, base_level):
    """Use current native prefixes, never a clipped final historical partition.

    A current C may be followed by one immediately opposite native L0. That
    opposite atom is reversal evidence, never silently included in C.
    Departures are provisional source-bound hypotheses; L1 is not projected.
    """
    from .l0_internal import build_internal_l0_observations
    internal=build_internal_l0_observations(bundle=bundle,terminal_source=terminal_source,
        klines=klines,macd_rows=macd_rows,symbol=symbol,base_level=base_level)
    result={'schema_version':'live_nesting_observations_v2','rules_revision':live_nesting_revision(),
            'status':'unavailable','reason':'native_terminal_source_missing','observations':[],
            'evaluations':[],'formal_bsp':False,'execution_allowed':False,
            'source_policy_revision':str((bundle.get('manifest') or {}).get('algorithm_revision') or ''),
            'internal_evaluations':list(internal.get('evaluations') or [])}
    if internal.get('status')!='ok':
        result['reason']=internal.get('reason') or 'internal_native_source_unavailable';return result
    result.update(status='ok',reason='',observations=list(internal.get('observations') or []),
                  evaluations=list(internal.get('evaluations') or []))
    native_analyses={int(r['native_segment_idx']):r for r in internal.get('native_analyses') or []}
    if not isinstance(terminal_source,Mapping) or not klines or not macd_rows:
        return result
    try:
        opened=_time(klines[-1].get('time') or klines[-1].get('time_key'))
        from mt5_sync_support.closed_bars import kline_close_time
        cutoff=kline_close_time(klines[-1],base_level=str(base_level).upper().removeprefix('KL_TYPE_K_'))
        if (_time(terminal_source.get('as_of_bar_time'))!=opened or
                _time(terminal_source.get('as_of_close_time'))!=cutoff):
            raise ValueError('native_terminal_prefix_clock_mismatch')
        if int(terminal_source.get('schema_version',0))!=1:
            raise ValueError('native_terminal_schema_mismatch')
        levels=bundle.get('levels') or {}
        l0_payload=levels.get('L0') or {}
        l0=sorted(list(l0_payload.get('watch_segments', l0_payload.get('segments', []))),key=lambda r:int(r['idx']))
        # The WATCH stream carries physical active native L0 atoms. Formal L0
        # intentionally omits them. Bind metrics independently to WATCH roots.
        from chan_recursive_engine.signals.macd_divergence import build_segment_macd_metrics_by_idx
        l0_metrics=build_segment_macd_metrics_by_idx(segments=l0[-4:],klines=klines,macd_rows=macd_rows)
        l1_payload=levels.get('L1') or {}
        l1={int(r['idx']):r for r in l1_payload.get('watch_segments',l1_payload.get('segments',[]))}
        if len(l0)<4:return result
        if any(_time(r['t2'])>opened for r in l0):raise ValueError('future_l0_source')
        native=list(terminal_source.get('segments') or [])
        strokes=list(terminal_source.get('strokes') or [])
        fractals=list(terminal_source.get('fractals') or [])
        times=getattr(macd_rows,'time_index',None)
        if times is None:times=[_time(r.get('time') or r.get('time_key')) for r in klines]
        result.update(status='ok',reason='',native_source_revision='sha256:'+_digest(terminal_source),as_of_close_time=cutoff.strftime('%Y-%m-%d %H:%M:%S'))
        centers=[]
        for center in [*(bundle.get('centers_by_level') or {}).get('L1',[]), *(bundle.get('watch_centers_by_level') or {}).get('L1',[])]:
            if center.get('watch_reason') == 'r4f_common_watch_only':
                continue
            ids=[int(i) for i in (center.get('core_segment_indices') or center.get('segment_indices') or [])]
            if len(ids)<3 or any(i not in l1 or l1[i].get('is_sure') is not True for i in ids):continue
            members=[l1[i] for i in ids]
            if any(_dir(a)==_dir(b) for a,b in zip(members,members[1:])):continue
            # The positioning hypothesis anchors the already visible 3-leg
            # core. A WATCH parent's optional extension may absorb a still
            # developing departure; it must not hide the core's first return.
            # This hypothesis does not rewrite the formal center roles.
            end=l1.get(max(ids))
            if end is None or end.get('is_sure') is not True or not _roots(end):continue
            roots=[i for r in members for i in _roots(r)]
            if not roots or len(set(roots))!=len(roots):continue
            centers.append((max(_roots(end)),center,end,roots))
        # Only the latest source-confirmed center is the live reference.
        if not centers:return result
        end_root,center,end,core_roots=max(centers,key=lambda x:x[0])
        start=next((i for i,r in enumerate(l0) if _roots(r) and min(_roots(r))==end_root+1),None)
        if start is None:return result
        if str(end['t2'])!=str(l0[start]['t1']) or abs(float(end['p2'])-float(l0[start]['p1']))>1e-8:return result
        zg,zd=float(center['zg']),float(center['zd'])
        if not (math.isfinite(zg) and math.isfinite(zd) and zd<=zg):raise ValueError('invalid_center_bounds')
        for pos in (len(l0)-1,len(l0)-2):
            if pos<start+3:continue
            a,b,c=l0[pos-2:pos+1]
            direction=_dir(c)
            side='buy' if direction=='down' else 'sell' if direction=='up' else ''
            if not side or _dir(a)!=direction or _dir(b)==direction:continue
            trailing=l0[pos+1:]
            if len(trailing)>1 or any(_dir(r)==direction for r in trailing):continue
            if a.get('is_sure') is not True or b.get('is_sure') is not True:continue
            if any(str(x['t2'])!=str(y['t1']) or abs(float(x['p2'])-float(y['p1']))>1e-8 for x,y in zip(l0[start:pos+2],l0[start+1:pos+2])):continue
            expected_leave='up' if side=='buy' else 'down'
            leave_positions=[i for i in range(start,pos-2) if _dir(l0[i])==expected_leave]
            if not leave_positions:continue
            leave_pos=(max(leave_positions,key=lambda i:float(l0[i]['p2'])) if side=='buy' else min(leave_positions,key=lambda i:float(l0[i]['p2'])))
            leave=l0[leave_pos]
            if not (float(leave['p2'])>zg if side=='buy' else float(leave['p2'])<zd):continue
            returned=l0[leave_pos+1:pos+1]
            if not returned or _dir(returned[0])!=direction:continue
            # A completed opposite L1 before C proves this is a later retest.
            completed_returns=[r for r in l1.values() if _dir(r)==direction and r.get('is_sure') is True and _roots(r)
                   and min(_roots(r))>end_root and max(_roots(r))<max(_roots(c))]
            first_return=not completed_returns
            if not (min(_low(r) for r in returned)>zg if side=='buy' else max(_high(r) for r in returned)<zd):continue
            if not (float(c['p2'])<float(a['p2']) if side=='buy' else float(c['p2'])>float(a['p2'])):continue
            union=[i for r in returned for i in _roots(r)]
            if not union or union!=list(range(union[0],union[-1]+1)):continue
            ma,mc=l0_metrics.get(int(a['idx']),{}),l0_metrics.get(int(c['idx']),{})
            if not all(str(m.get('segment_t1'))==str(r['t1']) and str(m.get('segment_t2'))==str(r['t2']) and list(m.get('source_root_l0_segment_indices') or [])==_roots(r) for m,r in ((ma,a),(mc,c))):continue
            if not ma.get('macd_revision') or ma.get('macd_revision')!=mc.get('macd_revision'):continue
            div=completed_leg_directional_macd_area_proxy(ma,mc,direction=direction)
            if not div.get('macd_area_shrink'):continue
            matched=[r for r in native if _same_geometry(r,c)]
            if len(matched)!=1:continue
            target=matched[0]
            if target.get('source_root_l0_segment_indices') is not None and _roots(target)!=_roots(c):continue
            ids=list(target.get('constituent_stroke_indices') or [])
            selected=[r for r in strokes if r.get('idx') in ids]
            if len(selected)!=len(ids):continue
            source={**terminal_source,'segments':[target],'strokes':selected,'fractals':fractals}
            bound=native_analyses.get(int(target['idx'])) or {}
            proof=bound.get('proof') or {}
            fractal=bound.get('fractal') or {}
            obs={'internal_evidence':proof,'fractal':fractal,
                 'missing_evidence':list(proof.get('reasons') or []) + ([] if fractal.get('confirmed') else ['current_extreme_fractal_missing'])}
            ready=bool(first_return and proof.get('terminal_qualified') is True and fractal.get('confirmed') is True
                       and target.get('is_sure') is False and bound.get('event_age_bars',49)<=48)
            pivot={'time':c['t2'],'price':float(c['p2'])}
            identity={'side':side,'center_roots':core_roots,'zd':zd,'zg':zg,
                      'terminal_start':c['t1'],'terminal_p1':c['p1'],'terminal_roots':_roots(c)}
            item={'observation_id':'ln_'+_digest(identity)[:32],'symbol':str(symbol).upper(),
                'bsp_code':'3B' if side=='buy' else '3S','side':side,
                'status':'POSITIONING_READY' if ready else 'WATCH',
                'missing_evidence':(["first_return_already_completed"] if not first_return else []) + list(obs.get('missing_evidence') or []),
                'earlier_completed_return_indices':[r['idx'] for r in completed_returns],
                'pivot_time':str(pivot['time']),'pivot_price':float(pivot['price']),
                'native_root_binding':{'native_segment_idx':target['idx'],'watch_root_indices':_roots(c),'method':'unique_exact_geometry_at_same_closed_prefix'},
                'terminal_identity':obs.get('identity'), 'terminal_geometry':dict(zip(('direction','t1','t2','p1','p2'),_geometry(c))),
                'terminal_l0_root_indices':_roots(c),'response_l0_root_indices':[i for r in trailing for i in _roots(r)],
                'center_basis':'confirmed_core_only_positioning_hypothesis',
                'departure_episode_rule':'current_l1_first_return_not_previously_completed',
                'return_root_indices':union,'center_root_indices':core_roots,'center':{'zd':zd,'zg':zg},
                'departure_qualification':'PROVISIONAL_NATIVE_L0_EXTREME',
                'departure_root_indices':[i for r in l0[start:leave_pos+1] for i in _roots(r)],
                'evidence_complete_time':fractal.get('evidence_time') if ready else None,
                'trigger_price':float(klines[-1]['close']) if ready else None,
                'internal_evidence':proof,'internal_kind':proof.get('internal_structure_kind'),
                'pen_count':bound.get('pen_count',len(selected)),
                'area_a':(proof.get('macd') or {}).get('previous_leg_macd_area'),
                'area_c':(proof.get('macd') or {}).get('current_leg_macd_area'),
                'internal_area_semantics':'intercenter_baseline_vs_current_terminal_leave',
                'max_age_bars':48,
                'l0_divergence':div,'terminal_evidence':obs,'formal_bsp':False,'execution_allowed':False,
                'as_of_close_time':result['as_of_close_time'],
                'source_revision':'sha256:'+_digest(source),'revocable':True,
                'semantic_mapping':'engineering_only'}
            result['evaluations'].append(item)
            if ready:result['observations'].append(item)
        return result
    except (ValueError,KeyError,TypeError,OverflowError) as exc:
        result.update(status='unavailable',reason=str(exc),observations=[],evaluations=[])
        return result

def observe_live_nesting_positioning(*, payload, clock, previous_state=None, klines=(), formal_events=(), processed_at=None):
    """Append immutable issuance records and later state changes, never EA outbox."""
    state=deepcopy(dict(previous_state or {}))
    state.setdefault('schema_version','live_nesting_state_v1')
    state.setdefault('records',{})
    state.setdefault('alerts',[])
    state.setdefault('journal',[])
    state.setdefault('last_clock',{})
    state.setdefault('gap',False)
    state['new_alerts']=[]
    def display_state():
        state['display_markers']=[{
            'alert_id':r['alert_id'],'bsp_code':r['issued']['bsp_code'],
            'side':r['issued']['side'],'hint_time':r['issued']['first_hint_time'],
            'hint_price':r['issued']['hint_price'],'pivot_time':r['issued']['pivot_time'],
            'pivot_price':r['issued']['pivot_price'],'status':r['status'],
            'status_at':r['status_at'],'formal_bsp':False,'execution_allowed':False,
            'status_reason':r.get('status_reason',''),
            **{key:r['issued'].get(key) for key in ('internal_kind','pen_count','area_a','area_c')},
        } for r in list(state['records'].values())[-50:]]
        return state
    prior=state['last_clock']
    now=validate_observation_clock(clock)
    if prior and int(now['as_of_bar_seq'])<=int(prior['as_of_bar_seq']):
        if (now['snapshot_revision']!=prior['snapshot_revision'] or now['rules_revision']!=prior['rules_revision']
                or str(payload.get('status'))!='ok'):
            state.update(gap=True,observation_status='blocked',observation_reason='nonadvancing_native_snapshot_changed')
            for record in state['records'].values():
                if record['status'] in {'ACTIVE','UNKNOWN'}:
                    if record['status']!='UNKNOWN':state['journal'].append({'alert_id':record['alert_id'],'from':record['status'],'to':'UNKNOWN','at':now['as_of_bar_close_time'],'reason':'nonadvancing_native_snapshot_changed'})
                    record.update(status='UNKNOWN',status_at=now['as_of_bar_close_time'],status_reason='nonadvancing_native_snapshot_changed')
        return display_state()
    if prior:now=validate_observation_clock(clock,previous_clock=prior)
    rule_changed=(state.get('rules_revision')!=LIVE_NESTING_RULES_REVISION or
                  (bool(prior) and state.get('source_policy_revision',prior['rules_revision'])!=now['rules_revision']))
    warmup=not prior or rule_changed or state['gap']
    cutoff=now['as_of_bar_close_time']
    available=str(payload.get('status'))=='ok'
    evaluations={r['observation_id']:r for r in payload.get('evaluations') or []}
    prior_qualification=state.get('qualification_by_id') or {}
    def transition(record,status,reason):
        if record['status']==status:return
        state['journal'].append({'alert_id':record['alert_id'],'from':record['status'],'to':status,
            'at':cutoff,'reason':reason})
        record.update(status=status,status_at=cutoff,status_reason=reason)
    new_rows=[r for r in klines if not prior or _time(r.get('time') or r.get('time_key'))>=_time(prior['as_of_bar_close_time'])]
    for record in state['records'].values():
        if record['status'] in {'INVALIDATED','FORMAL_SHAPE_CONFIRMED','EXPIRED','WITHDRAWN'}:continue
        issued=record['issued']
        if any((_low(r)<issued['pivot_price'] if issued['side']=='buy' else _high(r)>issued['pivot_price']) for r in new_rows):
            transition(record,'INVALIDATED','positioning_extreme_broken');continue
        if (issued['bsp_code'] in {'3B','3S'} and any(
                (_low(r)<=issued['center']['zg'] if issued['side']=='buy' else _high(r)>=issued['center']['zd']) for r in new_rows)):
            transition(record,'INVALIDATED','center_boundary_broken');continue
        if sum(_time(r.get('time') or r.get('time_key'))>_time(issued['pivot_time']) for r in klines)>48:
            transition(record,'EXPIRED','candidate_age_exceeded_48_closed_bars');continue
        if record['status']=='NATIVE_SEGMENT_ENDED' and (warmup or not available):
            continue
        if warmup:
            transition(record,'UNKNOWN','warmup_prefix_never_confirms_old_alert');continue
        if not available:
            transition(record,'UNKNOWN','current_native_source_unavailable');continue
        matched=next((e for e in formal_events if e.get('analysis_lane')!='historical_morphology'
            and e.get('state')!='HISTORICAL_ANALYSIS_ONLY' and e.get('analysis_state')!='HISTORICAL_ANALYSIS_ONLY'
            and e.get('bsp_code')==issued['bsp_code'] and
            str(e.get('event_time'))==issued['pivot_time'] and
            math.isclose(float(e.get('event_price',math.nan)),issued['pivot_price'],abs_tol=1e-8)
            and e.get('side')==issued['side'] and bool(e.get('event_revision'))
            and set(issued['center_root_indices']) == set((e.get('center') or {}).get('core_root_l0_segment_indices') or [])
            and set(issued['terminal_l0_root_indices']).issubset(set((e.get('critical_leg') or {}).get('root_l0_segment_indices') or []))
            and max((e.get('critical_leg') or {}).get('root_l0_segment_indices') or [-1])==max(issued['terminal_l0_root_indices'])),None)
        if matched:
            transition(record,'FORMAL_SHAPE_CONFIRMED','current_prefix_formal_shape_confirmed');continue
        current_native=next((r.get('native_segment_end') for r in payload.get('internal_evaluations') or []
            if (r.get('native_segment_end') or {}).get('confirmed') is True
            and set((r.get('native_segment_end') or {}).get('root_l0_indices') or [])==set(issued['terminal_l0_root_indices'])
            and str((r.get('native_segment_end') or {}).get('t1'))==str((issued.get('terminal_geometry') or {}).get('t1'))
            and str((r.get('native_segment_end') or {}).get('t2'))==issued['pivot_time']
            and math.isclose(float((r.get('native_segment_end') or {}).get('p2',math.nan)),issued['pivot_price'],abs_tol=1e-8)),None)
        if current_native:
            transition(record,'NATIVE_SEGMENT_ENDED','native_parent_end_confirmed_formal_BSP_pending');continue
        if record['status']=='NATIVE_SEGMENT_ENDED':continue
        if rule_changed:transition(record,'UNKNOWN','positioning_rule_changed')
        elif not available:transition(record,'UNKNOWN','current_native_source_unavailable')
        elif record['observation_id'] in evaluations:
            if evaluations[record['observation_id']]['status']!='POSITIONING_READY':
                transition(record,'UNKNOWN','positioning_evidence_no_longer_ready')
            else:transition(record,'ACTIVE','current_prefix_evidence_present')
        else:transition(record,'WITHDRAWN','candidate_no_longer_in_current_scope')
    for obs in payload.get('observations') or []:
        identity=obs['observation_id']
        if identity in state['records'] or warmup or not available:continue
        evidence=obs.get('evidence_complete_time')
        # Old fractal evidence may qualify only now.  Issue the actual WATCH
        # -> READY transition, but never backfill a ready warmup snapshot.
        newly_qualified=(prior_qualification.get(identity)!='POSITIONING_READY')
        if (not evidence or _time(evidence)>_time(cutoff)
                or (_time(evidence)<=_time(prior['as_of_bar_close_time']) and not newly_qualified)):continue
        issued={**deepcopy(obs),'alert_id':'hint_'+_digest([identity,LIVE_NESTING_RULES_REVISION])[:32],
                'first_hint_time':cutoff,'decision_cutoff_time':cutoff,
                'published_at_utc':processed_at or datetime.now(timezone.utc).isoformat(),
                'source_bar_seq':now['as_of_bar_seq'],'display_label':obs['bsp_code']+'定位',
                'hint_price':float(klines[-1]['close']) if klines else obs['trigger_price']}
        record={'alert_id':issued['alert_id'],'observation_id':identity,'issued':issued,
                'status':'ACTIVE','status_at':cutoff,'status_reason':'whole_parent_divergence_and_fractal_first_observed'}
        state['records'][identity]=record
        state['alerts'].append(deepcopy(issued))
        state['new_alerts'].append(deepcopy(issued))
        state['journal'].append({'alert_id':issued['alert_id'],'from':None,'to':'ACTIVE','at':cutoff,'reason':record['status_reason']})
    state.update(last_clock=now,rules_revision=LIVE_NESTING_RULES_REVISION,source_policy_revision=now['rules_revision'],gap=not available,
        observation_status='blocked' if not available else 'warmup' if warmup else 'observed',
        observation_reason=payload.get('reason',''),formal_bsp=False,execution_allowed=False,
        qualification_by_id={identity: row.get('status') for identity,row in evaluations.items()},
        internal_evaluations=deepcopy(payload.get('internal_evaluations') or []))
    return display_state()
