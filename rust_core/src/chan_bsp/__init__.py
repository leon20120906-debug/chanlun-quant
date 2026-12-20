"""Keep the live generator independent of the optional offline detectors."""

from importlib import import_module


_EXPORTS = {
    "BSP_RULES_REVISION": ".events",
    "bsp_event_revision": ".events",
    "source_fingerprint": ".events",
    "stable_bsp_event_id": ".events",
    "stable_second_class_event_id": ".events",
    "build_terminal_interval_nesting_path": ".interval_nesting",
    "MOVEMENT_PROXY_RULES_REVISION": ".movement_qualification",
    "qualify_official_leg": ".movement_qualification",
    "detect_third_class_events": ".third_class",
    "detect_first_class_events": ".first_class",
    "detect_second_class_events": ".second_class",
    "promote_with_locator_confirmation": ".promoter",
    "trigger_confirmed_bsp_event": ".triggering",
    "classify_l2_context": ".l2_context",
    "append_realtime_l0_trend_turn_anchor": ".online.l0_trend_turn_anchor",
    "build_realtime_l0_trend_turn_anchor_candidates": ".online.l0_trend_turn_anchor",
    "validate_realtime_l0_trend_turn_anchor": ".online.l0_trend_turn_anchor",
}
__all__ = tuple(_EXPORTS)


def __getattr__(name: str):
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(name)
    value = getattr(import_module(module, __name__), name)
    globals()[name] = value
    return value
