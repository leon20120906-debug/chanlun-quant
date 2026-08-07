from __future__ import annotations

from typing import Any, Mapping


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def sell_layer_bundle_to_dict(bundle: Any) -> dict[str, Any]:
    layers_out: dict[str, list[dict[str, Any]]] = {}
    for level, rows in (getattr(bundle, "layers", None) or {}).items():
        layers_out[str(level)] = [dict(item) for item in rows]

    groups_out: dict[str, list[dict[str, Any]]] | None = None
    raw_groups = getattr(bundle, "groups_by_level", None)
    if raw_groups is not None:
        groups_out = {str(level): [dict(item) for item in rows] for level, rows in raw_groups.items()}

    zs_out: dict[str, list[dict[str, Any]]] | None = None
    raw_zs = getattr(bundle, "zs_by_level", None)
    if raw_zs is not None:
        zs_out = {str(level): [dict(item) for item in rows] for level, rows in raw_zs.items()}

    meta_out: dict[str, Any] | None = None
    raw_meta = getattr(bundle, "meta", None)
    if raw_meta is not None:
        meta_out = dict(raw_meta)

    return {
        "symbol": str(getattr(bundle, "symbol", "")),
        "base_level": str(getattr(bundle, "base_level", "")),
        "layers": layers_out,
        "klines": [dict(item) for item in (getattr(bundle, "klines", None) or [])],
        "groups_by_level": groups_out,
        "zs_by_level": zs_out,
        "meta": meta_out,
    }


def sell_layer_bundle_from_dict(data: Mapping[str, Any]) -> Any:
    from .sell_points import SellLayerBundle

    layers_in: dict[str, list[dict[str, Any]]] = {}
    for level, rows in (data.get("layers") or {}).items():
        layers_in[str(level)] = [dict(item) for item in rows]

    groups_in: dict[str, list[dict[str, Any]]] | None = None
    raw_groups = data.get("groups_by_level")
    if raw_groups is not None:
        groups_in = {str(level): [dict(item) for item in rows] for level, rows in dict(raw_groups).items()}

    zs_in: dict[str, list[dict[str, Any]]] | None = None
    raw_zs = data.get("zs_by_level")
    if raw_zs is not None:
        zs_in = {str(level): [dict(item) for item in rows] for level, rows in dict(raw_zs).items()}

    meta_in: dict[str, Any] | None = None
    raw_meta = data.get("meta")
    if raw_meta is not None:
        meta_in = dict(raw_meta)

    return SellLayerBundle(
        symbol=str(data.get("symbol") or ""),
        base_level=str(data.get("base_level") or ""),
        layers=layers_in,
        klines=[dict(item) for item in (data.get("klines") or [])],
        groups_by_level=groups_in,
        zs_by_level=zs_in,
        meta=meta_in,
    )
