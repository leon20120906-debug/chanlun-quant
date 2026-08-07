from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence


DEFAULT_SIGNAL_LEVELS = ("L0", "L1", "L2")


def _level_sort_key(level: str) -> tuple[int, str]:
    text = str(level or "").upper()
    if text.startswith("L"):
        try:
            return int(text[1:]), text
        except ValueError:
            return 999, text
    return 999, text


@dataclass
class SignalLevelContext:
    symbol: str
    base_level: str
    level: str
    segments: list[dict[str, Any]]
    groups: list[dict[str, Any]] = field(default_factory=list)
    zs: list[dict[str, Any]] = field(default_factory=list)
    lower_level_segments: list[dict[str, Any]] = field(default_factory=list)
    klines: list[dict[str, Any]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class SignalContext:
    symbol: str
    base_level: str
    levels: list[str]
    by_level: dict[str, SignalLevelContext]
    klines: list[dict[str, Any]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def level(self, level: str) -> SignalLevelContext:
        return self.by_level[str(level).upper()]


def build_signal_context(
    *,
    symbol: str,
    base_level: str,
    layers: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    groups_by_level: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    zs_by_level: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    klines: Sequence[Mapping[str, Any]] | None = None,
    meta: Mapping[str, Any] | None = None,
) -> SignalContext:
    layer_map = {str(key).upper(): [dict(item) for item in value] for key, value in dict(layers or {}).items()}
    group_map = {
        str(key).upper(): [dict(item) for item in value]
        for key, value in dict(groups_by_level or {}).items()
    }
    zs_map = {str(key).upper(): [dict(item) for item in value] for key, value in dict(zs_by_level or {}).items()}
    level_names = sorted(
        set(DEFAULT_SIGNAL_LEVELS) | set(layer_map) | set(group_map) | set(zs_map),
        key=_level_sort_key,
    )
    rows = [dict(item) for item in list(klines or [])]
    by_level: dict[str, SignalLevelContext] = {}
    for level in level_names:
        lower_level_name = f"L{_level_sort_key(level)[0] - 1}" if _level_sort_key(level)[0] > 0 else ""
        by_level[level] = SignalLevelContext(
            symbol=str(symbol),
            base_level=str(base_level),
            level=level,
            segments=list(layer_map.get(level) or []),
            groups=list(group_map.get(level) or []),
            zs=list(zs_map.get(level) or []),
            lower_level_segments=list(layer_map.get(lower_level_name) or []),
            klines=rows,
            meta=dict(meta or {}),
        )
    return SignalContext(
        symbol=str(symbol),
        base_level=str(base_level),
        levels=level_names,
        by_level=by_level,
        klines=rows,
        meta=dict(meta or {}),
    )
