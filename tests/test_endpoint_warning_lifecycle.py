from chan_bsp.endpoint_warning import reconcile_endpoint_warning


def test_warning_needs_new_observation_and_cannot_repeat_after_exit():
    side = {"event_id": "example", "side": "buy", "event_time": "2026-10-20 10:01:00", "event_price": 35.0}

    def observe(candidate, previous, minute, transition="append", formal=()):
        return reconcile_endpoint_warning(candidate, prior=previous, transition=transition,
                                          cutoff=f"2026-10-20 10:{minute:02}:00", price=36.0,
                                          expire_minutes=5, formal=formal)

    old, markers = observe(side, None, 2, "reset")
    assert not markers
    assert not observe(side, old, 3)[1]
    empty, _ = observe(None, None, 2, "reset")
    active, first = observe(side, empty, 3)
    assert first[0]["signal_time"].endswith("10:03:00")
    assert observe(side, active, 4)[1] == first
    for next_candidate, time, formal in ((None, 4, ()), (side, 4, (side,)), (side, 9, ())):
        ended, markers = observe(next_candidate, active, time, formal=formal)
        assert not markers
        assert not observe(side, ended, time+1)[1]
