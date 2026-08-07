from __future__ import annotations

from typing import Any, Mapping, Sequence

from .context import SignalContext, build_signal_context
from .models import SIGNAL_SCHEMA_VERSION, RealtimeSignal
from .pipeline import run_three_layer_signal_pipeline
from .rules.registry import get_enabled_realtime_signal_rules


def _normalize_signal(
    raw_signal: RealtimeSignal | Mapping[str, Any],
    *,
    idx: int,
    context: SignalContext,
) -> RealtimeSignal:
    signal = raw_signal if isinstance(raw_signal, RealtimeSignal) else RealtimeSignal.from_mapping(raw_signal)
    if not signal.symbol:
        signal.symbol = context.symbol
    if not signal.base_level:
        signal.base_level = context.base_level
    return signal.normalized(idx=idx)


def run_realtime_signal_engine(
    *,
    symbol: str,
    base_level: str,
    layers: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    groups_by_level: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    zs_by_level: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    klines: Sequence[Mapping[str, Any]] | None = None,
    config: Mapping[str, Any] | None = None,
    rules: Sequence[Any] | None = None,
    meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    context = build_signal_context(
        symbol=symbol,
        base_level=base_level,
        layers=layers,
        groups_by_level=groups_by_level,
        zs_by_level=zs_by_level,
        klines=klines,
        meta=meta,
    )
    decision_chain = run_three_layer_signal_pipeline(context=context, config=config or {})
    enabled_rules = list(rules) if rules is not None else get_enabled_realtime_signal_rules(config or {})
    raw_signals: list[RealtimeSignal | Mapping[str, Any]] = list(decision_chain.get("signals") or [])
    for rule in enabled_rules:
        raw_signals.extend(list(rule.evaluate(context)))

    normalized = [
        _normalize_signal(raw_signal, idx=idx, context=context).to_dict()
        for idx, raw_signal in enumerate(raw_signals)
    ]
    normalized.sort(
        key=lambda item: (
            str(item.get("level") or ""),
            int(item.get("anchor_segment_idx") or 0),
            int(item.get("idx") or 0),
        )
    )
    normalized = [
        RealtimeSignal.from_mapping(item, fallback_idx=idx).normalized(idx=idx).to_dict()
        for idx, item in enumerate(normalized)
    ]

    signals_by_level: dict[str, list[dict[str, Any]]] = {level: [] for level in context.levels}
    for item in normalized:
        level = str(item.get("level") or "").upper()
        signals_by_level.setdefault(level, []).append(dict(item))

    counts = {level: int(len(items)) for level, items in signals_by_level.items()}
    counts["total"] = int(len(normalized))
    return {
        "kind": "realtime_signals",
        "schema_version": SIGNAL_SCHEMA_VERSION,
        "revision": "realtime_signal_engine_v1",
        "symbol": str(symbol),
        "base_level": str(base_level),
        "ruleset": str((config or {}).get("ruleset") or "empty_v1"),
        "levels": list(context.levels),
        "rule_count": int(len(enabled_rules)),
        "rules": [
            {
                "rule_id": str(getattr(rule, "rule_id", "")),
                "levels": sorted(str(item).upper() for item in getattr(rule, "levels", set())),
            }
            for rule in enabled_rules
        ],
        "signals": normalized,
        "signals_by_level": signals_by_level,
        "counts": counts,
        "decision_chain": {
            key: value
            for key, value in decision_chain.items()
            if key != "signals"
        },
        "context_counts": {
            level: {
                "segments": int(len(ctx.segments)),
                "groups": int(len(ctx.groups)),
                "zs": int(len(ctx.zs)),
                "lower_level_segments": int(len(ctx.lower_level_segments)),
            }
            for level, ctx in context.by_level.items()
        },
    }
