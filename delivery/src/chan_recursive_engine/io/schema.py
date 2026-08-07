from __future__ import annotations

from typing import Any, Iterable

from .models import RecursiveResult


REQUIRED_INFO_KEYS = {"symbol", "base_level", "update_time", "max_depth", "mode"}
REQUIRED_LAYER_KEYS = {"level_id", "depth", "source_level_id", "stats", "data", "stop_reason"}
REQUIRED_DATA_KEYS = {
    "segments",
    "zs",
    "bsps",
    "active_segment",
    "active_zs",
    "active_bsp",
    "confirmed_segments",
    "preview_segments",
    "confirmed_zs",
    "preview_zs",
    "confirmed_bsps",
    "preview_bsps",
    "meta",
}


def validate_recursive_payload(payload: RecursiveResult | dict[str, Any]) -> None:
    data = payload.to_dict() if isinstance(payload, RecursiveResult) else payload
    if not isinstance(data, dict):
        raise ValueError("payload must be a dict")
    info = data.get("info")
    if not isinstance(info, dict) or not REQUIRED_INFO_KEYS.issubset(info.keys()):
        raise ValueError("payload.info is invalid")
    layers = data.get("layers")
    if not isinstance(layers, list) or not layers:
        raise ValueError("payload.layers must be a non-empty list")
    for layer in layers:
        _validate_layer(layer)


def _validate_layer(layer: Any) -> None:
    if not isinstance(layer, dict) or not REQUIRED_LAYER_KEYS.issubset(layer.keys()):
        raise ValueError("layer shape is invalid")
    data = layer.get("data")
    if not isinstance(data, dict) or not REQUIRED_DATA_KEYS.issubset(data.keys()):
        raise ValueError("layer.data shape is invalid")
    _validate_records(data.get("confirmed_segments"), required=("idx", "t1", "t2", "p1", "p2", "dir", "is_sure"))
    _validate_records(data.get("preview_segments"), required=("idx", "t1", "t2", "p1", "p2", "dir", "is_sure"))
    _validate_records(data.get("confirmed_zs"), required=("idx", "t1", "t2", "zg", "zd", "is_sure"))
    _validate_records(data.get("preview_zs"), required=("idx", "t1", "t2", "zg", "zd", "is_sure"))
    _validate_records(data.get("confirmed_bsps"), required=("idx", "segment_idx", "bar_idx", "t", "p", "type", "is_buy", "is_seg", "is_sure"))
    _validate_records(data.get("preview_bsps"), required=("idx", "segment_idx", "bar_idx", "t", "p", "type", "is_buy", "is_seg", "is_sure"))


def _validate_records(items: Any, *, required: Iterable[str]) -> None:
    if not isinstance(items, list):
        raise ValueError("record list is invalid")
    required_keys = set(required)
    for item in items:
        if not isinstance(item, dict) or not required_keys.issubset(item.keys()):
            raise ValueError(f"record keys missing: {required_keys}")
