from __future__ import annotations

from typing import Any, Mapping

from .context import SignalContext
from .hierarchy import build_l2_line_direction_bias
from .l0_trigger import build_l0_timing_trigger
from .l1_profile import build_l1_expected_bsp_setups
from .models import RealtimeSignal, TradeSetup, TradeTrigger, TrendBias


def build_l1_trade_setups(
    *,
    context: SignalContext,
    biases: list[TrendBias],
    config: Mapping[str, Any] | None = None,
) -> list[TradeSetup]:
    _ = config
    parent_bias = biases[0] if biases else build_l2_line_direction_bias(context)
    return build_l1_expected_bsp_setups(context=context, parent_bias=parent_bias)


def build_l0_trade_triggers(
    *,
    context: SignalContext,
    setups: list[TradeSetup],
    config: Mapping[str, Any] | None = None,
) -> list[TradeTrigger]:
    _ = config
    triggers: list[TradeTrigger] = []
    for setup in setups:
        if setup.status != "candidate":
            continue
        if setup.side not in {"buy", "sell"}:
            continue
        triggers.append(build_l0_timing_trigger(context=context, setup=setup, config=config))
    return triggers


def convert_triggers_to_realtime_signals(
    *,
    context: SignalContext,
    triggers: list[TradeTrigger],
) -> list[RealtimeSignal]:
    signals: list[RealtimeSignal] = []
    for trigger in triggers:
        signals.append(
            RealtimeSignal(
                idx=0,
                id="",
                symbol=context.symbol,
                base_level=context.base_level,
                level=trigger.level,
                side=trigger.side,
                type=trigger.trigger_type,
                status=trigger.status,
                anchor_segment_idx=trigger.anchor_segment_idx,
                anchor_time=trigger.anchor_time,
                anchor_price=trigger.anchor_price,
                created_at_segment_idx=trigger.anchor_segment_idx,
                updated_at_segment_idx=trigger.anchor_segment_idx,
                rule_id=trigger.rule_id,
                reason=trigger.reason,
                evidence=dict(trigger.evidence),
            )
        )
    return signals


def run_three_layer_signal_pipeline(
    *,
    context: SignalContext,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    biases = [build_l2_line_direction_bias(context)]
    setups = build_l1_trade_setups(context=context, biases=biases, config=config)
    triggers = build_l0_trade_triggers(context=context, setups=setups, config=config)
    signals = convert_triggers_to_realtime_signals(context=context, triggers=triggers)
    return {
        "revision": "three_layer_signal_pipeline_v1",
        "biases": [item.to_dict() for item in biases],
        "setups": [item.to_dict() for item in setups],
        "triggers": [item.to_dict() for item in triggers],
        "counts": {
            "biases": int(len(biases)),
            "setups": int(len(setups)),
            "triggers": int(len(triggers)),
            "signals": int(len(signals)),
        },
        "signals": signals,
    }
