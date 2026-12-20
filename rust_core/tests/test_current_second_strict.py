"""A first return has to stay strictly on the safe side of its actual first."""
import pytest

from chan_bsp.live_generator.expectations import _evaluate_second_bsp_bounded_lookback
from a_share_scanner.current_second import detect_current_sublevel_point, follow_second


@pytest.mark.parametrize("level", ["l0", "l1"])
@pytest.mark.parametrize("sell", [False, True])
def test_second_requires_strict_hold_including_wicks(level, sell):
    def p(x):
        return 220 - x if sell else x

    def leg(i, x, y):
        a, b = p(x), p(y)
        return dict(idx=i, p1=a, p2=b, low=min(a, b), high=max(a, b), is_sure=i != 3,
                    t1=f"2026-12-11 10:{(i-1)*10:02d}:00", t2=f"2026-12-11 10:{i*10:02d}:00",
                    direction="up" if a < b else "down")

    first, departure = leg(1, 120, 109), leg(2, 109, 118)
    anchor = dict(source=f"live_{level}_first_trigger", leg_start=first["t1"],
                  direction=first["direction"], start_price=p(120), price=p(109),
                  observed_at="2026-12-11 10:15:00")

    def candidate(extreme, **kwargs):
        state = {level: dict(recent_confirmed_segments=[first, departure],
                             active_tail=leg(3, 118, extreme)), "latest_time": "2026-12-11 10:35:00"}
        return _evaluate_second_bsp_bounded_lookback(
            state, first_anchors={"1S" if sell else "1B": anchor}, level=level, **kwargs)[0]

    safe = candidate(110)
    assert safe["stage"] == "WATCH_ZONE" and safe["formal_trend_bsp"]
    for low in (109, 108.2):
        watch = candidate(low)
        assert watch["stage"] == "WAIT_STRUCTURE" and watch["_limited_break"]
        assert not watch["formal_trend_bsp"] and watch["invalidation_price"] == p(109)
    assert candidate(107)["stage"] == "INVALIDATED"
    wick = {"time": "2026-12-11 10:35:00", "high" if sell else "low": p(108.2)}
    assert candidate(110, closed_klines=[wick])["stage"] == "WAIT_STRUCTURE"


def _pen_candidate_case(sell, *, third=False, touch=False):
    p = lambda value: 220-value if sell else value
    values = (
        [104,112,108,114,109,118,112,116,110,114,107 if touch else 109.5]
        if third else [100,108,104,110,105,112,106,110,104,108,103]
    )
    times = [f"2026-12-11 10:{minute:02d}:00" for minute in range(0, 60, 5)]
    strokes = []
    for i, (left, right) in enumerate(zip(values, values[1:])):
        a, b = p(left), p(right)
        strokes.append(dict(
            idx=20+i, t1=times[i], t2=times[i+1], p1=a, p2=b,
            low=min(a,b), high=max(a,b), direction="up" if b>a else "down",
            is_sure=i < len(values)-2,
        ))
    endpoint = values[-1]
    rows = [
        dict(time=times[i], open=p(value), high=p(value), low=p(value), close=p(value))
        for i, value in enumerate(values)
    ]
    rows.append(dict(
        time=times[-1], open=p(endpoint+1), high=p(endpoint+1),
        low=p(endpoint+1), close=p(endpoint+1),
    ))
    sign = 1 if sell else -1
    macd = [
        dict(time=row["time"], close=row["close"], macd=sign*.2, dif=sign*.5, dea=sign*.4)
        for row in rows
    ]
    # Return reference (index 5) is stronger than its leaving stroke (index 9).
    macd[6].update(macd=sign*5, dif=sign*2, dea=sign*2)
    macd[10].update(macd=sign*1, dif=sign*3, dea=sign*3)
    key = "high" if sell else "low"
    fractal = dict(
        type="top" if sell else "bottom", confirmed=True, formed_at_time=times[-1],
        middle={key:p(endpoint), "time_begin":times[10], "time_end":times[10]},
    )
    def segment(idx, subset, ids):
        return dict(
            idx=idx, t1=subset[0]["t1"], t2=subset[-1]["t2"],
            p1=subset[0]["p1"], p2=subset[-1]["p2"],
            low=min(row["low"] for row in subset), high=max(row["high"] for row in subset),
            direction=subset[-1]["direction"], is_sure=False,
            constituent_stroke_indices=ids,
        )
    dep_idx = 8 if third else 11
    departure = segment(dep_idx, strokes[:5], [row["idx"] for row in strokes[:5]])
    returned = segment(dep_idx+1, strokes[5:], [row["idx"] for row in strokes[5:]])
    first = dict(
        source="live_l0_first_trigger", leg_start="2026-12-11 09:30:00",
        leg_end=times[0], direction="up" if sell else "down",
        start_price=p(120), price=p(100), observed_at="2026-12-11 10:05:00",
    )
    center = dict(
        start_seg_idx=5, end_seg_idx=7, zd=min(p(101),p(107)),
        zg=max(p(101),p(107)), dd=min(p(100),p(109)), gg=max(p(100),p(109)),
        segment_indices=[5,6,7], is_sure=True,
    ) if third else None
    return dict(
        anchors={"1S" if sell else "1B": first} if not third else {},
        center=center, departure=departure, returned=returned,
        strokes=strokes, fractals=[fractal],
        rows=rows, prebuilt_macd_rows=macd,
    )


@pytest.mark.parametrize("sell", [False, True])
def test_current_pen_return_structure_locates_second_before_parent_l0_settles(sell):
    result = detect_current_sublevel_point(**_pen_candidate_case(sell))
    assert result["recommendation"] is None
    pick = result["candidate"]
    assert pick["bsp_code"] == ("2S" if sell else "2B")
    assert pick["price"] == (117 if sell else 103)
    assert pick["trigger_basis"] == "native_double_pending_return_candidate"
    assert pick["a_share_pen_approximation"] is True
    assert pick["claims_complete_lower_level_walk"] is False
    assert pick["sublevel_return"]["divergence_confirmed"] is True
    assert pick["sublevel_return"]["strict_macd_auxiliary"] is False
    assert len(pick["source_spans"]["departure_strokes"]) == 5
    assert len(pick["source_spans"]["return_strokes"]) == 5
    assert result["second_status"]["stage"] == "SUBLEVEL_CANDIDATE"


@pytest.mark.parametrize("sell", [False, True])
def test_current_pen_return_structure_locates_strict_third_and_rejects_touch(sell):
    result = detect_current_sublevel_point(**_pen_candidate_case(sell, third=True))
    assert result["recommendation"] is None
    assert result["candidate"]["bsp_code"] == ("3S" if sell else "3B")
    assert result["candidate"]["revocable"] is True
    assert detect_current_sublevel_point(
        **_pen_candidate_case(sell, third=True, touch=True))["candidate"] is None


@pytest.mark.parametrize("sell", [False, True])
def test_combined_candidate_uses_the_firsts_origin_center_not_current_center(sell):
    case = _pen_candidate_case(sell, third=True)
    p = lambda value: 220-value if sell else value
    departure = case["departure"]
    origin = dict(
        start_seg_idx=4, end_seg_idx=departure["idx"]-2,
        zd=min(p(101),p(107)), zg=max(p(101),p(107)),
        dd=min(p(100),p(109)), gg=max(p(100),p(109)),
    )
    first_code = "1S" if sell else "1B"
    case["anchors"] = {first_code: dict(
        source="live_l0_first_trigger", leg_start="2026-12-11 09:30:00",
        leg_end=departure["t1"], direction="up" if sell else "down",
        start_price=p(120), price=departure["p1"], observed_at="2026-12-11 10:05:00",
        origin_center=origin,
    )}
    combined = detect_current_sublevel_point(**case)["candidate"]
    assert combined["bsp_code"] == ("2S+3S" if sell else "2B+3B")
    assert combined["source_spans"]["origin_center"] == origin
    case["anchors"][first_code]["origin_center"] = dict(origin, end_seg_idx=origin["end_seg_idx"]-1)
    separate = detect_current_sublevel_point(**case)["candidate"]
    assert separate["bsp_code"] == ("2S" if sell else "2B")


@pytest.mark.parametrize("sell", [False, True])
def test_two_pens_and_a_fractal_do_not_claim_a_second_or_third(sell):
    case = _pen_candidate_case(sell)
    first, last = case["strokes"][0], case["strokes"][-1]
    case["strokes"] = [first, last]
    case["departure"].update(
        t1=first["t1"], t2=first["t2"], p1=first["p1"], p2=first["p2"],
        low=first["low"], high=first["high"], direction=first["direction"],
        constituent_stroke_indices=[first["idx"]],
    )
    case["returned"].update(
        t1=last["t1"], t2=last["t2"], p1=last["p1"], p2=last["p2"],
        low=last["low"], high=last["high"], direction=last["direction"],
        constituent_stroke_indices=[last["idx"]],
    )
    assert detect_current_sublevel_point(**case)["candidate"] is None


@pytest.mark.parametrize("sell", [False, True])
def test_old_sublevel_fractal_is_not_first_published_late(sell):
    case = _pen_candidate_case(sell)
    price = case["rows"][-1]["close"]
    for minute in (60,65):
        stamp = f"2026-12-11 11:{minute-60:02d}:00"
        case["rows"].append(dict(time=stamp, open=price, high=price, low=price, close=price))
        case["prebuilt_macd_rows"].append(dict(
            time=stamp, close=price, macd=.1, dif=.2, dea=.15))
    assert detect_current_sublevel_point(**case)["candidate"] is None


@pytest.mark.parametrize("sell", [False, True])
def test_counterturn_tail_does_not_complete_a_live_sublevel_candidate(sell):
    p = lambda value: 220-value if sell else value
    code = "1S" if sell else "1B"
    first = dict(
        source="live_l0_first_trigger", leg_start="2026-12-11 09:00:00",
        leg_end="2026-12-11 09:30:00", direction="up" if sell else "down",
        start_price=p(120), price=p(100), observed_at="2026-12-11 09:35:00",
    )
    segments = [
        dict(idx=i, t1=f"2026-12-11 10:{i*5:02d}:00",
             t2=f"2026-12-11 10:{(i+1)*5:02d}:00", p1=p(105+i), p2=p(106+i),
             direction="down" if sell else "up", is_sure=False)
        for i in range(3)
    ]
    result = {"_sublevel_second_status": {
        "code": "2S" if sell else "2B", "stage": "SUBLEVEL_CANDIDATE",
        "price": p(103), "limit": p(100),
    }}
    track = follow_second(code, first, segments, [{"time":"2026-12-11 10:20:00"}], result)
    assert track["stage"] == "SUBLEVEL_CANDIDATE" and track["active"] is True
