"""V70 right-edge qualification, symmetric price paths and no history lookup."""
from __future__ import annotations

from datetime import datetime, timedelta
import unittest

from chan_bsp.live_generator.expectations import build_current_bsp_expectations, remember_live_first_anchor

EPOCH = datetime(2026, 12, 7, 9)


def clock(i):
    return (EPOCH + timedelta(minutes=i)).isoformat(sep=" ")


def leg(i, a, b, *, sure=True):
    return dict(idx=i, t1=clock(i-1), t2=clock(i), p1=a, p2=b,
                low=min(a,b), high=max(a,b), direction="up" if b > a else "down", is_sure=sure)


def trend(rows, tail, center=None, price=None, latest=24):
    return {"l1": {"recent_confirmed_segments": rows, "active_tail": tail,
                   "reference_center": center, "active_centers": [center] if center else []},
            "latest_time": clock(latest), "latest_price": tail["p2"] if price is None else price}


def first(code, a):
    return remember_live_first_anchor(
        {}, candidate={"bsp_type": code, "formal_trend_bsp": True, "_target_leg": a},
        nesting={"final_stage": "TRIGGERED", "steps": [{"status": "PASS", "evidence": {
            "matched_fractal": {"type": "bottom" if code == "1B" else "top",
                                "price": a["p2"], "formed_at_time": clock(a["idx"]+1)},
        }}]}, latest=clock(a["idx"]+1),
    )


def statuses(state, **kwargs):
    return {(r["bsp_type"], r["stage"]) for r in build_current_bsp_expectations(state, **kwargs)["all_candidates"]}


class Rules(unittest.TestCase):
    def test_second_requires_a_first_trigger_and_exactly_first_return(self):
        for code, follow in (("1B","2B"), ("1S","2S")):
            reflect = (lambda p:p) if code == "1B" else (lambda p:220-p)
            legs = [leg(i, reflect(a), reflect(b)) for i,a,b in (
                (10,120,100), (11,100,120), (12,120,106), (13,106,124), (14,124,112),
            )]
            a, b, c, d, e = legs
            observed = first(code, a)
            self.assertIn(code, observed)
            self.assertNotIn((follow,"WATCH_ZONE"), statuses(trend([a,b], c)))
            self.assertIn((follow,"WAIT_STRUCTURE"), statuses(trend([a], b), first_anchors=observed))
            # The direct expectation API must also reject a shape with no formal projection.
            self.assertIn((follow,"WAIT_STRUCTURE"),
                          statuses(trend([a,b], dict(c, is_sure=False)), first_anchors=observed))
            self.assertFalse(any(kind == follow for kind, _ in statuses(trend([a,b], c), first_anchors=observed)))
            later = statuses(trend([a,b,c,d], dict(e, is_sure=False)), first_anchors=observed)
            self.assertFalse(any(kind == follow for kind, _ in later))
            # Micro-break makes the first pullback a new local extreme.
            # It still does not become a fresh 1B/1S on the second pullback.
            c2 = leg(12,reflect(120),reflect(98))
            d2 = leg(13,reflect(98),reflect(124))
            later = statuses(trend([a,b,c2,d2], dict(e, is_sure=False)), first_anchors=observed)
            self.assertFalse(any(kind == follow for kind, _ in later))

    def test_first_is_not_seeded_by_terminal_shape_without_l1_trigger(self):
        a = leg(10,120,100)
        candidate = {"bsp_type": "1B", "formal_trend_bsp": True, "_target_leg": a}
        self.assertFalse(remember_live_first_anchor(
            {}, candidate=candidate, nesting={"final_stage": "DIVERGENCE_WARNING"}, latest=clock(11),
        ))
        observed = first("1B", a)
        self.assertNotIn(("2B","WATCH_ZONE"), statuses(trend([a,leg(11,100,120)], leg(12,120,106), latest=10), first_anchors=observed))
        fake = dict(a, p2=99.0, low=99.0)
        self.assertNotIn(("2B","WATCH_ZONE"), statuses(trend([fake,leg(11,99,120)], leg(12,120,106)), first_anchors=observed))

    def test_third_touch_is_invalid_and_later_return_does_not_restart(self):
        for direction, code in (("up","3B"), ("down","3S")):
            reflect = (lambda p:p) if direction=="up" else (lambda p:220-p)
            center = {"name":"A","start_seg_idx":2,"end_seg_idx":4,"segment_count":3,
                      "zd": 101.0 if direction=="up" else 113.0,
                      "zg": 107.0 if direction=="up" else 119.0,"is_sure":True}
            launch=leg(5,reflect(102),reflect(118))
            hold=leg(6,reflect(118),reflect(108),sure=False)
            touch=leg(6,reflect(118),reflect(107),sure=False)
            self.assertIn((code,"WATCH_ZONE"), statuses(trend([launch],hold,center), approved_centers=[center]))
            self.assertIn((code,"INVALIDATED"), statuses(trend([launch],touch,center), approved_centers=[center]))
            self.assertNotIn((code,"WATCH_ZONE"), statuses(trend([launch, touch,leg(7,reflect(107),reflect(123))],
                                                         leg(8,reflect(123),reflect(110)),center)))
            self.assertNotIn((code,"WATCH_ZONE"), statuses(trend([launch], leg(8,reflect(123),reflect(110)), center)))
            latest_bar = {"time":clock(7), "low":107 if direction == "up" else 112, "high":108 if direction=="up" else 113}
            self.assertIn((code,"INVALIDATED"), statuses(trend([launch],hold,center), closed_klines=[latest_bar]))

    def test_connector_candidate_overlap_cannot_seed_third(self):
        center = {"name":"A","start_seg_idx":2,"end_seg_idx":4,"segment_count":3,
                  "zd":101.0,"zg":107.0,"is_sure":True}
        launch, ret = leg(5,102,118),leg(6,118,108,sure=False)
        self.assertEqual(statuses(trend([launch],ret,center),approved_centers=[]), {("WAIT","WAIT_STRUCTURE")})
        for role in ("connector","连接段"):
            self.assertEqual(statuses(trend([launch],ret,{**center,"source_role":role}),approved_centers=[center]),
                             {("WAIT","WAIT_STRUCTURE")})
        self.assertEqual(statuses(trend([launch],ret,{**center,"watch_only":True}),approved_centers=[center]),
                         {("WAIT","WAIT_STRUCTURE")})

    def test_wick_outside_center_without_a_real_departure_is_not_three(self):
        center = {"name":"A","start_seg_idx":2,"end_seg_idx":4,"segment_count":3,
                  "zd":101.0,"zg":107.0,"is_sure":True}
        wick = {**leg(5,102,106),"high":110}
        self.assertNotIn(("3B","WATCH_ZONE"), statuses(trend([wick],leg(6,106,105),center)))


if __name__ == "__main__":
    unittest.main()
