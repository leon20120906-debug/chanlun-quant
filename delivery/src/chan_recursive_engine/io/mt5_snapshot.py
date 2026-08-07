from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping


SCHEMA_VERSION = "mt5_chart_v1"
ALLOWED_LAYERS = {"AUTO", "RAW", "L0", "L1", "L2"}


def _as_mapping(raw: Mapping[str, Any] | Any) -> Mapping[str, Any]:
    if isinstance(raw, Mapping):
        return raw
    to_dict = getattr(raw, "to_dict", None)
    if callable(to_dict):
        mapped = to_dict()
        if isinstance(mapped, Mapping):
            return mapped
    raise TypeError("segment records must be mappings or expose to_dict()")


def _json_safe(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, set):
        return [_json_safe(item) for item in sorted(value, key=lambda item: str(item))]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _normalize_layer(layer: str | None) -> str:
    text = str(layer or "AUTO").strip().upper()
    return text if text in ALLOWED_LAYERS else "AUTO"


def _require_int(value: Any, field: str) -> int:
    if value is None or value == "":
        raise ValueError(f"segment field missing: {field}")
    return int(value)


def _require_float(value: Any, field: str) -> float:
    if value is None or value == "":
        raise ValueError(f"segment field missing: {field}")
    return round(float(value), 8)


def _optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    return int(value)


def _optional_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    return round(float(value), 8)


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off", ""}:
        return False
    return bool(value)


def _mapping_path_value(mapping: Mapping[str, Any], *path: str) -> Any:
    current: Any = mapping
    for key in path:
        if not isinstance(current, Mapping):
            return None
        current = current.get(key)
        if current is None:
            return None
    return current


def _is_line_like(raw: Mapping[str, Any]) -> bool:
    geometry = str(raw.get("geometry") or "").strip().lower()
    role = str(raw.get("role") or "").strip().lower()
    if geometry and geometry != "line":
        return False
    if role == "center_box":
        return False
    return True


def normalize_mt5_chart_segment(raw: Mapping[str, Any] | Any, *, fallback_idx: int | None = None) -> dict[str, Any] | None:
    mapping = _as_mapping(raw)
    if not _is_line_like(mapping):
        return None

    idx_value = mapping.get("idx")
    if idx_value in (None, ""):
        idx_value = fallback_idx if fallback_idx is not None else 0
    begin_idx = _require_int(mapping.get("begin_idx"), "begin_idx")
    end_idx = _require_int(mapping.get("end_idx"), "end_idx")
    t1 = _optional_str(mapping.get("t1"))
    t2 = _optional_str(mapping.get("t2"))
    if not t1 or not t2:
        raise ValueError("segment field missing: t1/t2")
    p1 = _require_float(mapping.get("p1"), "p1")
    p2 = _require_float(mapping.get("p2"), "p2")

    high_value = mapping.get("high")
    low_value = mapping.get("low")
    high = _optional_float(high_value)
    low = _optional_float(low_value)
    if high is None:
        high = round(max(p1, p2), 8)
    if low is None:
        low = round(min(p1, p2), 8)

    direction = _optional_str(mapping.get("dir")) or _optional_str(mapping.get("direction"))
    direction = str(direction or "").upper()
    if direction not in {"UP", "DOWN"}:
        direction = "UP" if p2 >= p1 else "DOWN"

    segment: dict[str, Any] = {
        "idx": int(idx_value),
        "begin_idx": int(begin_idx),
        "end_idx": int(end_idx),
        "t1": t1,
        "t2": t2,
        "p1": p1,
        "p2": p2,
        "high": float(high),
        "low": float(low),
        "dir": direction,
        "is_sure": _coerce_bool(mapping.get("is_sure", False)),
    }

    for key in ("source_begin_idx", "source_end_idx", "center_region_id", "source_l1_idx", "part_index", "part_count", "final_segment_id", "source_group_segment_count"):
        value = _optional_int(mapping.get(key))
        if value is not None:
            segment[key] = value

    for key in ("geometry", "role", "source_type", "mode", "level_decision", "source_group_label"):
        value = _optional_str(mapping.get(key))
        if value is not None:
            segment[key] = value

    return segment


def _normalize_mt5_segments(segments: Iterable[Mapping[str, Any] | Any]) -> tuple[list[dict[str, Any]], int, int]:
    normalized: list[dict[str, Any]] = []
    raw_count = 0
    skipped_count = 0
    for fallback_idx, raw in enumerate(segments):
        raw_count += 1
        normalized_segment = normalize_mt5_chart_segment(raw, fallback_idx=fallback_idx)
        if normalized_segment is None:
            skipped_count += 1
            continue
        normalized.append(normalized_segment)

    normalized.sort(key=lambda item: (int(item["idx"]), int(item["begin_idx"]), int(item["end_idx"])))
    return normalized, raw_count, skipped_count


def _extract_symbol(payload: Mapping[str, Any]) -> str | None:
    candidates = (
        payload.get("symbol"),
        _mapping_path_value(payload, "info", "symbol"),
        _mapping_path_value(payload, "info", "code"),
        _mapping_path_value(payload, "data", "meta", "symbol"),
    )
    for candidate in candidates:
        text = _optional_str(candidate)
        if text:
            return text
    return None


def _extract_base_level(payload: Mapping[str, Any]) -> str | None:
    candidates = (
        payload.get("base_level"),
        _mapping_path_value(payload, "info", "base_level"),
        _mapping_path_value(payload, "info", "level"),
        _mapping_path_value(payload, "data", "meta", "base_level"),
    )
    for candidate in candidates:
        text = _optional_str(candidate)
        if text:
            return text.upper()
    return None


def _extract_recursive_layer(payload: Mapping[str, Any], *, layer: str, depth: int) -> tuple[list[Any], dict[str, Any]]:
    layers = payload.get("layers")
    if not isinstance(layers, list) or not layers:
        raise ValueError("payload has no recursive layers")

    if layer == "L1":
        layer_index = 1
    elif layer == "L2":
        layer_index = 2
    else:
        layer_index = max(0, int(depth))
    layer_index = min(layer_index, len(layers) - 1)

    layer_payload = layers[layer_index]
    if not isinstance(layer_payload, Mapping):
        raise ValueError("recursive layer payload is invalid")
    data = layer_payload.get("data")
    if not isinstance(data, Mapping):
        raise ValueError("recursive layer data payload is invalid")
    meta = data.get("meta")
    meta = meta if isinstance(meta, Mapping) else {}

    if layer != "RAW":
        final_segments = meta.get("final_segments")
        if isinstance(final_segments, list):
            return list(final_segments), {
                "kind": "recursive_layer.final_segments",
                "layer_index": int(layer_index),
                "layer_id": layer_payload.get("level_id"),
                "source_depth": int(layer_payload.get("depth", layer_index)),
                "source_level_id": layer_payload.get("source_level_id"),
                "source_segment_count": len(final_segments),
            }
        final_segments = meta.get("final_l1_segments")
        if isinstance(final_segments, list):
            return list(final_segments), {
                "kind": "recursive_layer.final_l1_segments",
                "layer_index": int(layer_index),
                "layer_id": layer_payload.get("level_id"),
                "source_depth": int(layer_payload.get("depth", layer_index)),
                "source_level_id": layer_payload.get("source_level_id"),
                "source_segment_count": len(final_segments),
            }
        final_segments = meta.get("final_l2_segments")
        if isinstance(final_segments, list):
            return list(final_segments), {
                "kind": "recursive_layer.final_l2_segments",
                "layer_index": int(layer_index),
                "layer_id": layer_payload.get("level_id"),
                "source_depth": int(layer_payload.get("depth", layer_index)),
                "source_level_id": layer_payload.get("source_level_id"),
                "source_segment_count": len(final_segments),
            }

    segments = data.get("segments")
    if isinstance(segments, list):
        return list(segments), {
            "kind": "recursive_layer.segments",
            "layer_index": int(layer_index),
            "layer_id": layer_payload.get("level_id"),
            "source_depth": int(layer_payload.get("depth", layer_index)),
            "source_level_id": layer_payload.get("source_level_id"),
            "source_segment_count": len(segments),
        }

    confirmed_segments = data.get("confirmed_segments")
    preview_segments = data.get("preview_segments")
    combined: list[Any] = []
    if isinstance(confirmed_segments, list):
        combined.extend(confirmed_segments)
    if isinstance(preview_segments, list):
        combined.extend(preview_segments)
    if combined:
        return combined, {
            "kind": "recursive_layer.confirmed_plus_preview",
            "layer_index": int(layer_index),
            "layer_id": layer_payload.get("level_id"),
            "source_depth": int(layer_payload.get("depth", layer_index)),
            "source_level_id": layer_payload.get("source_level_id"),
            "source_segment_count": len(combined),
        }

    raise ValueError("recursive payload does not contain any segment records")


def resolve_mt5_segments_from_payload(
    payload: Mapping[str, Any] | Any,
    *,
    layer: str = "AUTO",
    depth: int = 1,
) -> tuple[list[Any], dict[str, Any]]:
    mapping = _as_mapping(payload)
    layer_text = _normalize_layer(layer)

    if "segments" in mapping and isinstance(mapping.get("segments"), list):
        segments = list(mapping.get("segments") or [])
        return segments, {
            "kind": "top_level.segments",
            "layer": layer_text,
            "source_segment_count": len(segments),
        }

    if layer_text in {"AUTO", "L1"}:
        final_segments = mapping.get("final_segments")
        if isinstance(final_segments, list):
            return list(final_segments), {
                "kind": "top_level.final_segments",
                "layer": "L1",
                "source_segment_count": len(final_segments),
            }
        final_segments = mapping.get("final_l1_segments")
        if isinstance(final_segments, list):
            return list(final_segments), {
                "kind": "top_level.final_l1_segments",
                "layer": "L1",
                "source_segment_count": len(final_segments),
            }
        l1_projection = mapping.get("l1_projection")
        if isinstance(l1_projection, Mapping):
            final_segments = l1_projection.get("final_l1_segments")
            if isinstance(final_segments, list):
                return list(final_segments), {
                    "kind": "l1_projection.final_l1_segments",
                    "layer": "L1",
                    "source_segment_count": len(final_segments),
                }

    if layer_text in {"AUTO", "L2"}:
        final_segments = mapping.get("final_l2_segments")
        if isinstance(final_segments, list):
            return list(final_segments), {
                "kind": "top_level.final_l2_segments",
                "layer": "L2",
                "source_segment_count": len(final_segments),
            }
        l2_projection = mapping.get("l2_projection")
        if isinstance(l2_projection, Mapping):
            final_segments = l2_projection.get("final_l2_segments")
            if isinstance(final_segments, list):
                return list(final_segments), {
                    "kind": "l2_projection.final_l2_segments",
                    "layer": "L2",
                    "source_segment_count": len(final_segments),
                }

    if "layers" in mapping:
        return _extract_recursive_layer(mapping, layer=layer_text, depth=depth)

    raise ValueError("payload does not contain segment records")


def build_mt5_chart_snapshot_from_segments(
    segments: Iterable[Mapping[str, Any] | Any],
    *,
    symbol: str,
    base_level: str,
    layer: str = "L1",
    source_info: Mapping[str, Any] | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    normalized_segments, raw_count, skipped_count = _normalize_mt5_segments(segments)
    resolved_symbol = _optional_str(symbol) or "UNKNOWN"
    resolved_base_level = (_optional_str(base_level) or "UNKNOWN").upper()
    resolved_layer = _normalize_layer(layer)

    snapshot_core = {
        "schema_version": SCHEMA_VERSION,
        "symbol": resolved_symbol,
        "base_level": resolved_base_level,
        "layer": resolved_layer,
        "segments": normalized_segments,
    }
    revision = "sha256:" + hashlib.sha256(_canonical_json(snapshot_core).encode("utf-8")).hexdigest()
    snapshot = {
        **snapshot_core,
        "generated_at": generated_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "revision": revision,
        "segment_count": len(normalized_segments),
    }
    source_payload: dict[str, Any] = {
        "kind": "direct_segments",
        "source_segment_count": int(raw_count),
        "mt5_segment_count": int(len(normalized_segments)),
        "skipped_non_line_segment_count": int(skipped_count),
    }
    if source_info:
        source_payload.update(_json_safe(source_info))
    snapshot["source"] = source_payload
    validate_mt5_chart_payload(snapshot)
    return snapshot


def build_mt5_chart_snapshot_from_payload(
    payload: Mapping[str, Any] | Any,
    *,
    layer: str = "AUTO",
    depth: int = 1,
    symbol: str | None = None,
    base_level: str | None = None,
    source_path: str | Path | None = None,
) -> dict[str, Any]:
    mapping = _as_mapping(payload)
    resolved_layer = _normalize_layer(layer)
    segments, source_info = resolve_mt5_segments_from_payload(mapping, layer=resolved_layer, depth=depth)
    source_payload = dict(source_info)
    if source_path is not None:
        source_payload["source_path"] = str(source_path)

    resolved_symbol = _optional_str(symbol) or _extract_symbol(mapping) or "UNKNOWN"
    resolved_base_level = ( _optional_str(base_level) or _extract_base_level(mapping) or "UNKNOWN" ).upper()
    return build_mt5_chart_snapshot_from_segments(
        segments,
        symbol=resolved_symbol,
        base_level=resolved_base_level,
        layer=resolved_layer if resolved_layer != "AUTO" else str(source_payload.get("layer", "L1")),
        source_info=source_payload,
    )


def validate_mt5_chart_payload(payload: Mapping[str, Any] | Any) -> None:
    mapping = _as_mapping(payload)
    if mapping.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("snapshot schema_version is invalid")
    for key in ("generated_at", "revision", "symbol", "base_level", "layer", "segments", "segment_count"):
        if key not in mapping:
            raise ValueError(f"snapshot field missing: {key}")
    if not isinstance(mapping.get("generated_at"), str) or not mapping.get("generated_at"):
        raise ValueError("snapshot generated_at is invalid")
    if not isinstance(mapping.get("revision"), str) or not mapping.get("revision"):
        raise ValueError("snapshot revision is invalid")
    if not isinstance(mapping.get("symbol"), str) or not mapping.get("symbol"):
        raise ValueError("snapshot symbol is invalid")
    if not isinstance(mapping.get("base_level"), str) or not mapping.get("base_level"):
        raise ValueError("snapshot base_level is invalid")
    if not isinstance(mapping.get("layer"), str) or not mapping.get("layer"):
        raise ValueError("snapshot layer is invalid")
    if not isinstance(mapping.get("segments"), list):
        raise ValueError("snapshot segments must be a list")
    if not isinstance(mapping.get("segment_count"), int):
        raise ValueError("snapshot segment_count must be an int")
    if int(mapping["segment_count"]) != len(mapping["segments"]):
        raise ValueError("snapshot segment_count does not match segments length")

    for segment in mapping["segments"]:
        if not isinstance(segment, Mapping):
            raise ValueError("snapshot segment entry is invalid")
        required_keys = {"idx", "begin_idx", "end_idx", "t1", "t2", "p1", "p2", "high", "low", "dir", "is_sure"}
        if not required_keys.issubset(segment.keys()):
            raise ValueError(f"snapshot segment keys missing: {required_keys}")
        if not isinstance(segment["idx"], int):
            raise ValueError("snapshot segment idx must be an int")
        for key in ("begin_idx", "end_idx"):
            if not isinstance(segment[key], int):
                raise ValueError(f"snapshot segment {key} must be an int")
        for key in ("t1", "t2", "dir"):
            if not isinstance(segment[key], str) or not segment[key]:
                raise ValueError(f"snapshot segment {key} is invalid")
        for key in ("p1", "p2", "high", "low"):
            if not isinstance(segment[key], (int, float)):
                raise ValueError(f"snapshot segment {key} must be numeric")
        if str(segment["dir"]).upper() not in {"UP", "DOWN"}:
            raise ValueError("snapshot segment dir must be UP or DOWN")
        if not isinstance(segment["is_sure"], bool):
            raise ValueError("snapshot segment is_sure must be a bool")

    source = mapping.get("source")
    if source is not None and not isinstance(source, Mapping):
        raise ValueError("snapshot source must be a mapping when present")


def dump_mt5_chart_snapshot_json(snapshot: Mapping[str, Any] | Any, output_path: str | Path) -> Path:
    payload = _as_mapping(snapshot)
    validate_mt5_chart_payload(payload)
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    # MT5 端当前仍用 FILE_ANSI 读取 JSON，快照保持 ASCII-only 可避免中文品种/路径元数据干扰解析。
    tmp_path.write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding="utf-8")
    tmp_path.replace(path)
    return path


def load_json_payload(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


__all__ = [
    "ALLOWED_LAYERS",
    "SCHEMA_VERSION",
    "build_mt5_chart_snapshot_from_payload",
    "build_mt5_chart_snapshot_from_segments",
    "dump_mt5_chart_snapshot_json",
    "load_json_payload",
    "normalize_mt5_chart_segment",
    "resolve_mt5_segments_from_payload",
    "validate_mt5_chart_payload",
]
