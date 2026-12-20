"""Signal helpers loaded only by callers that explicitly request them."""

from importlib import import_module


_EXPORTS = {
    "IntervalConfirmResult": ".bsp_interval_confirm",
    "confirm_bsp_by_interval_nesting": ".bsp_interval_confirm",
    "compute_macd_rows": ".indicators.macd",
    "confirm_l0_center_first_class_bsp": ".l0_center_first_class_confirm",
    "is_terminal_candidate_l2_item": ".l2_candidate",
    "is_terminal_candidate_l2_mapping": ".l2_candidate",
    "L0InternalEndProbe": ".l0_internal_end_probe",
    "find_l0_internal_end_probe": ".l0_internal_end_probe",
    "L0InternalProbe": ".l0_internal_probe",
    "find_l0_internal_probe": ".l0_internal_probe",
    "L0MACDConfirmationProfile": ".l0_macd_confirmation",
    "L0SegmentMACDMetrics": ".l0_macd_confirmation",
    "map_macd_to_l0_segments": ".l0_macd_confirmation",
    "find_l0_projected_macd_divergence": ".l0_projected_macd_divergence",
    "L0PathProfile": ".l0_profile",
    "build_l0_path_profile_from_parent": ".l0_profile",
    "run_realtime_signal_engine": ".engine",
    "L0TimingProfile": ".l0_trigger",
    "build_l0_timing_profile": ".l0_trigger",
    "build_l0_timing_trigger": ".l0_trigger",
    "L1Center": ".l1_profile",
    "L1PathProfile": ".l1_profile",
    "build_l1_expected_bsp_setup": ".l1_profile",
    "build_l1_expected_bsp_setups": ".l1_profile",
    "build_l1_path_profile": ".l1_profile",
    "detect_l1_centers": ".l1_profile",
    "RealtimeSignal": ".models",
    "TradeSetup": ".models",
    "TradeTrigger": ".models",
    "TrendBias": ".models",
}
__all__ = tuple(_EXPORTS)


def __getattr__(name: str):
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(name)
    value = getattr(import_module(module, __name__), name)
    globals()[name] = value
    return value
