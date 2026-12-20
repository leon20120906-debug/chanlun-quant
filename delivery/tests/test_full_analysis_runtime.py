"""The analysis GC lease must not leak or corrupt another caller's settings."""
from __future__ import annotations

import gc
import json
import os
import threading

import pytest

from chan_recursive_engine.pipeline import full_analysis_runtime as runtime


@pytest.fixture(autouse=True)
def restore_gc_state(monkeypatch):
    original, enabled = gc.get_threshold(), gc.isenabled()
    monkeypatch.delenv(runtime.GC_THRESHOLD_ENV, raising=False)
    gc.enable()
    gc.set_threshold(700, 10, 10)
    try:
        yield
    finally:
        gc.set_threshold(*original)
        (gc.enable if enabled else gc.disable)()


def test_default_profile_restores_thresholds_and_preserves_other_gc_settings():
    before = (gc.isenabled(), gc.get_debug(), gc.get_freeze_count(), tuple(gc.callbacks))
    with runtime.use_full_analysis_runtime():
        assert gc.get_threshold() == (50_000, 20, 20)
        assert (gc.isenabled(), gc.get_debug(), gc.get_freeze_count(), tuple(gc.callbacks)) == before
    assert gc.get_threshold() == (700, 10, 10)


def test_exception_restores_settings():
    with pytest.raises(RuntimeError, match="builder failed"):
        with runtime.use_full_analysis_runtime():
            raise RuntimeError("builder failed")
    assert gc.get_threshold() == (700, 10, 10)


def test_nested_scope_does_not_restore_while_parent_is_active():
    with runtime.use_full_analysis_runtime():
        with runtime.use_full_analysis_runtime():
            assert gc.get_threshold() == (50_000, 20, 20)
        assert gc.get_threshold() == (50_000, 20, 20)
    assert gc.get_threshold() == (700, 10, 10)


def test_overlapping_threads_restore_only_after_last_analysis():
    first_entered = threading.Event()
    second_entered = threading.Event()
    first_left = threading.Event()
    observed = []
    errors = []

    def first():
        try:
            with runtime.use_full_analysis_runtime():
                first_entered.set()
                assert second_entered.wait(3)
            first_left.set()
        except BaseException as exc:
            errors.append(exc)

    def second():
        try:
            assert first_entered.wait(3)
            with runtime.use_full_analysis_runtime():
                second_entered.set()
                assert first_left.wait(3)
                observed.append(gc.get_threshold())
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=first), threading.Thread(target=second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert not any(thread.is_alive() for thread in threads)
    assert errors == []
    assert observed == [(50_000, 20, 20)]
    assert gc.get_threshold() == (700, 10, 10)


@pytest.mark.skipif(not hasattr(os, "fork"), reason="fork is not available")
def test_child_process_does_not_release_an_inherited_parent_lease():
    read_fd, write_fd = os.pipe()
    child = False
    child_pid = None
    with runtime.use_full_analysis_runtime():
        child_pid = os.fork()
        child = child_pid == 0
        if child:
            os.close(read_fd)
        else:
            os.close(write_fd)
    if child:
        try:
            before = gc.get_threshold()
            with runtime.use_full_analysis_runtime():
                during = gc.get_threshold()
            after = gc.get_threshold()
            os.write(write_fd, json.dumps([before, during, after]).encode())
        finally:
            os.close(write_fd)
            os._exit(0)
    try:
        data = json.loads(os.read(read_fd, 4096))
    finally:
        os.close(read_fd)
        _, status = os.waitpid(child_pid, 0)
    assert status == 0
    assert data == [[700, 10, 10], [50_000, 20, 20], [700, 10, 10]]
    assert gc.get_threshold() == (700, 10, 10)


def test_larger_callers_threshold_is_never_lowered():
    gc.set_threshold(100_000, 30, 40)
    with runtime.use_full_analysis_runtime():
        assert gc.get_threshold() == (100_000, 30, 40)
    assert gc.get_threshold() == (100_000, 30, 40)


@pytest.mark.parametrize("before, expected", [
    ((100_000, 10, 15), (100_000, 20, 20)),
    ((700, 30, 10), (50_000, 30, 20)),
    ((700, 10, 40), (50_000, 20, 40)),
    ((700, 0, 10), (50_000, 0, 20)),
    ((700, 10, 0), (50_000, 20, 0)),
    ((700, 0, 0), (50_000, 0, 0)),
])
def test_each_positive_generation_has_a_floor_without_overriding_zero(before, expected):
    gc.set_threshold(*before)
    with runtime.use_full_analysis_runtime():
        assert gc.get_threshold() == expected
    assert gc.get_threshold() == before


@pytest.mark.parametrize("disabled", [True, False])
def test_disabled_collection_is_respected(disabled):
    if disabled:
        gc.disable()
    else:
        gc.set_threshold(0, 10, 10)
    before = (gc.isenabled(), gc.get_threshold())
    with runtime.use_full_analysis_runtime():
        assert (gc.isenabled(), gc.get_threshold()) == before
    assert (gc.isenabled(), gc.get_threshold()) == before


def test_environment_switch_can_disable_tuning(monkeypatch):
    monkeypatch.setenv(runtime.GC_THRESHOLD_ENV, "0")
    with runtime.use_full_analysis_runtime():
        assert gc.get_threshold() == (700, 10, 10)
    assert gc.get_threshold() == (700, 10, 10)


def test_external_threshold_change_is_preserved_even_through_another_scope():
    with runtime.use_full_analysis_runtime():
        gc.set_threshold(900, 11, 12)
        with runtime.use_full_analysis_runtime():
            assert gc.get_threshold() == (900, 11, 12)
    assert gc.get_threshold() == (900, 11, 12)


def test_external_gc_disable_is_preserved():
    with runtime.use_full_analysis_runtime():
        gc.disable()
    assert not gc.isenabled()
    assert gc.get_threshold() == (700, 10, 10)


def test_nested_higher_requested_threshold_shares_original_lease(monkeypatch):
    with runtime.use_full_analysis_runtime():
        monkeypatch.setenv(runtime.GC_THRESHOLD_ENV, "120000")
        with runtime.use_full_analysis_runtime():
            assert gc.get_threshold() == (120_000, 20, 20)
        assert gc.get_threshold() == (120_000, 20, 20)
    assert gc.get_threshold() == (700, 10, 10)


def test_explicit_generation_zero_override_retains_generation_one_and_two_floors(monkeypatch):
    monkeypatch.setenv(runtime.GC_THRESHOLD_ENV, "20000")
    with runtime.use_full_analysis_runtime():
        assert gc.get_threshold() == (20_000, 20, 20)
    assert gc.get_threshold() == (700, 10, 10)


def test_external_zero_for_older_generation_is_preserved_after_lease():
    with runtime.use_full_analysis_runtime():
        gc.set_threshold(50_000, 0, 20)
        with runtime.use_full_analysis_runtime():
            assert gc.get_threshold() == (50_000, 0, 20)
    assert gc.get_threshold() == (50_000, 0, 20)


@pytest.mark.parametrize("value", ["-1", "not-an-integer"])
def test_invalid_configuration_fails_before_touching_gc(monkeypatch, value):
    monkeypatch.setenv(runtime.GC_THRESHOLD_ENV, value)
    with pytest.raises(ValueError, match=runtime.GC_THRESHOLD_ENV):
        with runtime.use_full_analysis_runtime():
            pytest.fail("invalid profile must not execute the builder")
    assert gc.get_threshold() == (700, 10, 10)


def test_production_and_direct_authoritative_calls_share_tuned_entry(monkeypatch):
    from chan_recursive_engine import production_api
    from chan_recursive_engine.pipeline import same_level_delivery

    observed = []

    def stop_at_entry(rows):
        observed.append(gc.get_threshold())
        raise RuntimeError("entry reached")

    monkeypatch.setattr(same_level_delivery, "_reject_external_observation_marker", stop_at_entry)
    for builder in (production_api.build_authoritative_sidepath_outcome,
                    same_level_delivery.build_authoritative_l0_to_l4_outcome):
        with pytest.raises(RuntimeError, match="entry reached"):
            builder([], force_full=True)
        assert gc.get_threshold() == (700, 10, 10)
    assert observed == [(50_000, 20, 20), (50_000, 20, 20)]


def test_stateless_delivery_tunes_its_cold_classifier(monkeypatch):
    from chan_recursive_engine.pipeline import same_level_delivery

    def stop_at_classifier(*args, **kwargs):
        assert gc.get_threshold() == (50_000, 20, 20)
        raise RuntimeError("classifier reached")

    monkeypatch.setattr(same_level_delivery, "classify_l0_to_l4", stop_at_classifier)
    with pytest.raises(RuntimeError, match="classifier reached"):
        same_level_delivery.build_l0_to_l4_delivery([])
    assert gc.get_threshold() == (700, 10, 10)
