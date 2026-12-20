"""Regression cases for the V70 forming-parent contract."""
from test_live_bsp_generator import _forming_l2, _ts, _synthetic_klines_and_macd
from chan_bsp.live_generator import generate_live_bsp_snapshot
from chan_bsp.live_generator.trend_state import _extract_l0_inside_active_l1
from chan_bsp.live_generator.common import parse_dt
from chan_bsp.live_generator.nesting import build_interval_nesting_ladder


def _case(buy=True, cross=False, touch=False, second=False):
    f = (lambda p:p) if buy else (lambda p:220-p)
    def leg(i,a,b,x,y,sure=True):
        return dict(idx=i,t1=_ts(a),t2=_ts(b),p1=f(x),p2=f(y),is_sure=sure)
    lo,hi=sorted([f(101),f(107)])
    segments=[
        leg(1,0,5,90,108), leg(2,5,10,108,101), leg(3,10,15,101,107),
        leg(4,15,20,107,102),leg(5,20,25,102,118),
    ]
    if second:
        segments.extend([leg(6,25,35,118,109),leg(7,35,40,109,121)])
        active=leg(8,40,50,121,110,False)
    else:
        active=leg(6,25,50,118,107 if touch else 108,False)
    l2=_forming_l2(25,50,f(118),f(108),6) if cross else _forming_l2(0,25,f(90),f(118),1)
    bundle=dict(levels={'L1':dict(segments=segments,preview_segments=[active]),'L2':l2},
                centers_by_level={'L1':[dict(start_seg_idx=2,end_seg_idx=4,zd=lo,zg=hi,is_sure=True)]})
    bars,_=_synthetic_klines_and_macd(60,base=f(112))
    if not buy:
        bars=[dict(r,low=110,high=111) for r in bars]
    return bundle,bars


def _run(b,c,**kw):
    x=generate_live_bsp_snapshot(bundle=b,klines=c,**kw)
    e=x['dimension_2_bsp_expectation']
    return x,{(i['bsp_type'],i['stage']) for i in [e['primary'],*e['secondary']]}


def test_same_l2_first_untouched_return_after_l2_extremum_is_eligible_but_not_second_or_touch():
    for buy in (True,False):
        code='3B' if buy else '3S'
        b,c=_case(buy)
        x,types=_run(b,c)
        l1=x['dimension_1_trend_state']['l1']
        assert l1['scope_boundary']['l1_member_indices']==list(range(1,7))
        assert l1['scope_boundary']['extremum_time']==_ts(25)
        assert l1['scope_boundary']['as_of']==_ts(59)
        assert (code,'WATCH_ZONE') in types
        assert (code,'INVALIDATED') in _run(*_case(buy,touch=True))[1]
        assert not any(e[0]==code for e in _run(*_case(buy,second=True))[1])


def test_old_center_and_departure_cannot_seed_third_in_new_forming_l2():
    for buy in (True,False):
        b,c=_case(buy,cross=True)
        x,types=_run(b,c)
        l1=x['dimension_1_trend_state']['l1']
        assert l1['scope_boundary']['verified'] and l1['scope_boundary']['l1_member_indices']==[6]
        assert l1['reference_center'] is None
        assert types=={('WAIT','WAIT_STRUCTURE')}


def test_confirmed_only_and_unanchored_l2_are_context_not_active_candidates():
    b,c=_case()
    pending=b['levels']['L2'].pop('preview_segments')
    x,_=_run(b,c)
    assert x['dimension_1_trend_state']['l1']['scope_kind']=='NO_FORMING_L2'
    b['levels']['L2']={'preview_segments':pending}
    x,t=_run(b,c)
    assert x['dimension_1_trend_state']['l1']['scope_kind']=='UNVERIFIED_FORMING_L2_START'
    assert t=={('WAIT','WAIT_STRUCTURE')}


def test_no_l0_borrowing_when_target_has_no_in_window_l0():
    target=dict(t1=_ts(10),t2=_ts(20),source_start_segment_idx=4)
    crossing=dict(idx=4,t1=_ts(9),t2=_ts(12),is_sure=True)
    future=dict(idx=5,t1=_ts(15),t2=_ts(22),is_sure=False)
    l0=_extract_l0_inside_active_l1({'segments':[crossing],'preview_segments':[future]},
                                  active_l1_tail=target,last_confirmed_l1=None,cutoff=parse_dt(_ts(20)))
    assert l0['l0_segments']==[] and l0['terminal_l0'] is None


def test_scope_blocks_prior_first_anchor_on_fresh_bounce_and_first_return():
    b,c=_case()
    l1=b['levels']['L1']
    l1['preview_segments'][0].update(p2=110)
    # Suppress the unrelated 3B and retain a valid historical anchor at the L2 boundary.
    b['centers_by_level']['L1']=[]
    b['levels']['L2']=_forming_l2(20,25,102,118,5)
    previous={'source':'live_l1_first_trigger','leg_start':_ts(15),'direction':'down',
              'start_price':107,'price':102,'observed_at':_ts(21)}
    x,types=_run(b,c,first_anchors={'1B':previous})
    assert x['dimension_1_trend_state']['l1']['scope_boundary']['l1_member_indices']==[5,6]
    assert types=={('WAIT','WAIT_STRUCTURE')}


def test_foreign_fractal_and_pen_do_not_borrow_to_confirm_same_l2_candidate():
    b,c=_case()
    b['levels']['L0']={'preview_segments':[dict(idx=10,t1=_ts(30),t2=_ts(52),p1=118,p2=108,is_sure=False)]}
    evidence=dict(as_of_bar_time=_ts(59),as_of_close_time=_ts(60),
                  strokes=[dict(t1=_ts(28),t2=_ts(40),p1=118,p2=108)],
                  fractals=[dict(type='bottom',confirmed=True,formed_at_time=_ts(32),
                                 left=dict(time_begin=_ts(28)),
                                 middle=dict(time_begin=_ts(29),time_end=_ts(30),low=108)),
                            dict(type='bottom',confirmed=True,formed_at_time=_ts(61),
                                 left=dict(time_begin=_ts(53)),
                                 middle=dict(time_begin=_ts(55),time_end=_ts(55),low=108))])
    x,types=_run(b,c,terminal_source=evidence)
    steps=x['dimension_3_interval_nesting']['steps']
    assert steps[2]['evidence']['target_start']==_ts(25)
    assert steps[2]['evidence']['terminal_l0_start']==_ts(30)
    assert steps[2]['evidence']['same_l0_stroke_count']==0
    assert steps[2]['evidence']['same_l0_fractal_count']==0
    assert ('3B','WATCH_ZONE') in types
