"""Append-only logical K-line cache with a legacy combined-file view.

The existing ``*_combined_klines.json`` remains the compatibility baseline.
Incremental writes add immutable delta chunks and atomically advance a small
generation file; readers merge the baseline and referenced deltas in order.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

SCHEMA_VERSION = "mt5_kline_cache_store_v2"
LEGACY_SCHEMA_VERSION = "mt5_kline_cache_store_v1"
GENERATION_SCHEMA_VERSION = "mt5_kline_cache_generation_v2"
CHUNK_SIZE = 1024
MAX_DELTA_CHAIN = 16
INDEX_MAGIC = b"MT5IDX02"
INDEX_HEADER = struct.Struct("<8sQQQ")


def _time_text(row: Mapping[str, Any]) -> str:
    value = row.get("time") or row.get("datetime") or row.get("timestamp") or ""
    return str(value).strip().replace("T", " ").replace("Z", "").replace(".", "-")[:19]


def _parse_time(value: Any) -> datetime | None:
    text = str(value or "").strip().replace("T", " ").replace("Z", "")[:19]
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y.%m.%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y.%m.%d %H:%M",
    ):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _epoch_us(value: datetime) -> int:
    """Encode a parsed naive UTC timestamp as a stable signed int64."""
    aware = value.replace(tzinfo=timezone.utc)
    return int(aware.timestamp()) * 1_000_000 + int(aware.microsecond)


def _datetime_from_epoch_us(value: int) -> datetime:
    seconds, micros = divmod(int(value), 1_000_000)
    return datetime.fromtimestamp(seconds, tz=timezone.utc).replace(tzinfo=None) + timedelta(
        microseconds=micros
    )


def _canonical_row(row: Mapping[str, Any]) -> str:
    return json.dumps(dict(row), ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _chunk_digest(rows: Sequence[Mapping[str, Any]], start: int, end: int) -> str:
    hasher = hashlib.sha256()
    for ordinal in range(start, end):
        payload = {"ordinal": ordinal, "row": dict(rows[ordinal])}
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
        hasher.update(len(encoded).to_bytes(8, "big"))
        hasher.update(encoded)
    return hasher.hexdigest()


def _merkle_root(digests: Sequence[str]) -> str:
    if not digests:
        return "sha256:" + hashlib.sha256(b"").hexdigest()
    layer = [str(value) for value in digests]
    while len(layer) > 1:
        next_layer: list[str] = []
        for index in range(0, len(layer), 2):
            right = layer[index + 1] if index + 1 < len(layer) else layer[index]
            next_layer.append(
                hashlib.sha256((layer[index] + right).encode("ascii")).hexdigest()
            )
        layer = next_layer
    return "sha256:" + layer[0]


def _chunk_merkle_revision(rows: Sequence[Mapping[str, Any]], *, chunk_size: int = CHUNK_SIZE) -> str:
    digests = [
        _chunk_digest(rows, start, min(len(rows), start + chunk_size))
        for start in range(0, len(rows), chunk_size)
    ]
    return _merkle_root(digests)


def chunk_merkle_revision(
    rows: Sequence[Mapping[str, Any]], *, chunk_size: int = CHUNK_SIZE
) -> str:
    """Stable ordinal-bound Merkle digest shared by full and incremental paths."""
    return _chunk_merkle_revision(rows, chunk_size=chunk_size)


@dataclass(frozen=True)
class KlineOrderProof:
    """Strict ordering and closed-prefix proof bound to one cache generation."""

    schema_version: str
    symbol: str
    base_level: str
    row_count: int
    first_time: str
    last_time: str
    order_revision: str
    closed_row_count: int
    closed_merkle_revision: str
    generation_epoch: int
    generation_index: int
    tail_time: str
    strict: bool = True
    chunk_digests: tuple[str, ...] = ()
    closed_chunk_digests: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "symbol": self.symbol,
            "base_level": self.base_level,
            "row_count": int(self.row_count),
            "first_time": self.first_time,
            "last_time": self.last_time,
            "order_revision": self.order_revision,
            "closed_row_count": int(self.closed_row_count),
            "closed_merkle_revision": self.closed_merkle_revision,
            "generation_epoch": int(self.generation_epoch),
            "generation_index": int(self.generation_index),
            "tail_time": self.tail_time,
            "strict": bool(self.strict),
            "chunk_digests": list(self.chunk_digests),
            "closed_chunk_digests": list(self.closed_chunk_digests),
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "KlineOrderProof | None":
        try:
            raw_chunks = value.get("chunk_digests") or ()
            raw_closed_chunks = value.get("closed_chunk_digests") or ()
            if isinstance(raw_chunks, (str, bytes)) or isinstance(raw_closed_chunks, (str, bytes)):
                return None
            return cls(
                schema_version=str(value.get("schema_version") or ""),
                symbol=str(value.get("symbol") or ""),
                base_level=str(value.get("base_level") or ""),
                row_count=int(value.get("row_count") or 0),
                first_time=str(value.get("first_time") or ""),
                last_time=str(value.get("last_time") or ""),
                order_revision=str(value.get("order_revision") or ""),
                closed_row_count=int(value.get("closed_row_count") or 0),
                closed_merkle_revision=str(value.get("closed_merkle_revision") or ""),
                generation_epoch=int(value.get("generation_epoch") or 0),
                generation_index=int(value.get("generation_index") or 0),
                tail_time=str(value.get("tail_time") or ""),
                strict=bool(value.get("strict", True)),
                chunk_digests=tuple(str(item) for item in raw_chunks),
                closed_chunk_digests=tuple(
                    str(item) for item in raw_closed_chunks
                ),
            )
        except (TypeError, ValueError):
            return None


@dataclass
class KlineCacheSnapshot:
    """One logical cache view loaded once for a processing cycle."""

    rows: list[dict[str, Any]]
    proof: KlineOrderProof
    generation: dict[str, Any]
    strict_validated: bool
    time_keys: list[str]
    metrics: dict[str, Any]
    epoch_index: list[int]
    time_index: list[datetime]
    first_changed_ordinal: int | None = None
    pending_delta_rows: list[dict[str, Any]] | None = None

    @property
    def closed_rows(self) -> list[dict[str, Any]]:
        # The final source row is the only row without a later-row closure
        # proof.  Return the existing row objects; callers must not mutate.
        return self.rows[:-1]

    @property
    def closed_time_index(self) -> tuple[datetime, ...]:
        return tuple(self.time_index[:-1])

    @property
    def generation_revision(self) -> str:
        return str(self.generation.get("revision") or "")

    def prefix_before(self, before_dt: datetime) -> list[dict[str, Any]]:
        cutoff = before_dt.strftime("%Y-%m-%d %H:%M:%S")
        end = bisect_left(self.time_keys, cutoff)
        return self.rows[:end]

    def merge_fetched_rows(self, fetched: Sequence[Mapping[str, Any]]) -> tuple[bool, str, int]:
        """Apply an overlap/suffix fetch without rebuilding a second full dict list."""
        self.pending_delta_rows = []
        incoming = [row for row in fetched if isinstance(row, Mapping)]
        if not incoming:
            return True, "empty_fetch", 0
        incoming_keys = [_time_text(row) for row in incoming]
        if any(not key for key in incoming_keys):
            return False, "invalid_fetch_time", 0
        incoming_times = [_parse_time(key) for key in incoming_keys]
        if any(value is None for value in incoming_times):
            return False, "invalid_fetch_time", 0
        if any(left >= right for left, right in zip(incoming_times, incoming_times[1:])):
            return False, "fetch_not_strictly_increasing", 0
        if self.time_keys and incoming_keys[0] < self.time_keys[0]:
            return False, "fetch_before_cached_prefix", 0
        changed = 0
        inserted = 0
        first_changed: int | None = None
        for incoming_index, (key, raw) in enumerate(zip(incoming_keys, incoming)):
            position = bisect_left(self.time_keys, key)
            if position < len(self.time_keys) and self.time_keys[position] == key:
                if self.rows[position] != raw:
                    persisted = raw if isinstance(raw, dict) else dict(raw)
                    self.rows[position] = persisted
                    self.pending_delta_rows.append(dict(persisted))
                    changed += 1
                    first_changed = position if first_changed is None else min(first_changed, position)
                continue
            if position < len(self.time_keys):
                return False, "historical_gap_requires_full_validation", changed
            persisted = raw if isinstance(raw, dict) else dict(raw)
            self.time_keys.insert(position, key)
            self.rows.insert(position, persisted)
            self.pending_delta_rows.append(dict(persisted))
            parsed = incoming_times[incoming_index]
            assert parsed is not None
            epoch = _epoch_us(parsed)
            self.epoch_index.insert(position, epoch)
            self.time_index.insert(position, parsed)
            inserted += 1
            first_changed = position if first_changed is None else min(first_changed, position)
        if first_changed is not None:
            self.first_changed_ordinal = (
                first_changed
                if self.first_changed_ordinal is None
                else min(self.first_changed_ordinal, first_changed)
            )
        return True, "overlap_suffix_merged", changed + inserted


def store_dir(symbol_dir: Path, stub: str) -> Path:
    return Path(symbol_dir) / f"{stub}_kline_cache"


def generation_path(symbol_dir: Path, stub: str) -> Path:
    return store_dir(symbol_dir, stub) / f"{stub}_generation.json"


def tail_snapshot_path(symbol_dir: Path, stub: str) -> Path:
    return store_dir(symbol_dir, stub) / f"{stub}_tail_snapshot.json"


def epoch_index_path(
    symbol_dir: Path, stub: str, generation_epoch: int, generation_index: int
) -> Path:
    return store_dir(symbol_dir, stub) / (
        f"{stub}_epoch_{int(generation_epoch)}_generation_{int(generation_index)}.idx"
    )


def _write_epoch_index(
    path: Path,
    epoch_index: Sequence[int],
    *,
    generation_epoch: int,
    generation_index: int,
) -> None:
    values = [int(value) for value in epoch_index]
    payload = bytearray(INDEX_HEADER.pack(INDEX_MAGIC, len(values), int(generation_epoch), int(generation_index)))
    if values:
        payload.extend(struct.pack(f"<{len(values)}q", *values))
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_bytes(payload)
    os.replace(temp, path)


def _load_epoch_index(
    path: Path, *, generation_epoch: int, generation_index: int
) -> list[int] | None:
    try:
        payload = path.read_bytes()
    except OSError:
        return None
    if len(payload) < INDEX_HEADER.size:
        return None
    magic, count, epoch, index = INDEX_HEADER.unpack_from(payload, 0)
    if magic != INDEX_MAGIC or int(epoch) != int(generation_epoch) or int(index) != int(generation_index):
        return None
    expected = INDEX_HEADER.size + int(count) * 8
    if expected != len(payload):
        return None
    if not count:
        return []
    return list(struct.unpack_from(f"<{int(count)}q", payload, INDEX_HEADER.size))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def _relative_file_path(symbol_dir: Path, path: Path) -> str:
    return Path(os.path.relpath(path, Path(symbol_dir))).as_posix()


def _file_binding(
    symbol_dir: Path,
    path: Path,
    *,
    relative_path: str | None = None,
    previous: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    stat = path.stat()
    previous = previous if isinstance(previous, Mapping) else None
    if previous is not None and (
        str(previous.get("path") or "") == str(relative_path or _relative_file_path(symbol_dir, path))
        and int(previous.get("size") or -1) == int(stat.st_size)
        and int(previous.get("mtime_ns") or -1) == int(stat.st_mtime_ns)
        and str(previous.get("sha256") or "")
    ):
        digest = str(previous["sha256"])
    else:
        digest = _sha256_file(path)
    return {
        "path": str(relative_path or _relative_file_path(symbol_dir, path)),
        "size": int(stat.st_size),
        "mtime_ns": int(stat.st_mtime_ns),
        "sha256": digest,
    }


def _manifest_digest(value: Mapping[str, Any]) -> str:
    payload = dict(value)
    payload.pop("manifest_sha256", None)
    return "sha256:" + hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()


def _finalize_manifest(value: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(value)
    result["manifest_sha256"] = _manifest_digest(result)
    return result


def _manifest_self_matches(generation: Mapping[str, Any]) -> bool:
    expected = str(generation.get("manifest_sha256") or "")
    return bool(expected and expected == _manifest_digest(generation))


def _binding_path(symbol_dir: Path, raw_path: Any) -> Path | None:
    if not raw_path:
        return None
    root = Path(symbol_dir).resolve()
    candidate = (root / Path(str(raw_path))).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def _validate_one_binding(symbol_dir: Path, binding: Mapping[str, Any]) -> tuple[bool, bool]:
    path = _binding_path(symbol_dir, binding.get("path"))
    if path is None or not path.exists():
        return False, False
    try:
        stat = path.stat()
        expected_size = int(binding.get("size"))
        expected_mtime = int(binding.get("mtime_ns"))
    except (OSError, TypeError, ValueError):
        return False, False
    if stat.st_size == expected_size and stat.st_mtime_ns == expected_mtime:
        return True, True
    try:
        return _sha256_file(path) == str(binding.get("sha256") or ""), False
    except OSError:
        return False, False


def _validate_file_bindings(
    generation: Mapping[str, Any], *, symbol_dir: Path, combined_path: Path, stub: str
) -> tuple[bool, dict[str, int]]:
    bindings = generation.get("file_bindings")
    if not isinstance(bindings, Mapping):
        return False, {"hash_reused_files": 0, "hash_checked_files": 0}
    all_bindings: list[Mapping[str, Any]] = []
    base_binding = bindings.get("base")
    index_binding = bindings.get("index")
    delta_bindings = bindings.get("deltas")
    if not isinstance(base_binding, Mapping) or not isinstance(index_binding, Mapping) or not isinstance(delta_bindings, list):
        return False, {"hash_reused_files": 0, "hash_checked_files": 0}
    if Path(str(base_binding.get("path") or "")).name != Path(combined_path).name:
        return False, {"hash_reused_files": 0, "hash_checked_files": 0}
    resolved_base = _binding_path(symbol_dir, base_binding.get("path"))
    if resolved_base is None or resolved_base != Path(combined_path).resolve():
        return False, {"hash_reused_files": 0, "hash_checked_files": 0}
    if str(generation.get("index_file") or "") != Path(str(index_binding.get("path") or "")).name:
        return False, {"hash_reused_files": 0, "hash_checked_files": 0}
    expected_deltas = [Path(str(item)).name for item in generation.get("deltas") or []]
    actual_deltas = [Path(str(item.get("path") or "")).name for item in delta_bindings if isinstance(item, Mapping)]
    if expected_deltas != actual_deltas or len(actual_deltas) != len(delta_bindings):
        return False, {"hash_reused_files": 0, "hash_checked_files": 0}
    all_bindings.extend([base_binding, index_binding])
    all_bindings.extend(item for item in delta_bindings if isinstance(item, Mapping))
    reused = checked = 0
    for binding in all_bindings:
        valid, stat_reused = _validate_one_binding(symbol_dir, binding)
        if not valid:
            return False, {"hash_reused_files": reused, "hash_checked_files": checked}
        if stat_reused:
            reused += 1
        else:
            checked += 1
    return True, {"hash_reused_files": reused, "hash_checked_files": checked}


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(temp, path)


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def _compact_delta_rows(
    root: Path,
    delta_names: Sequence[str],
    appended_rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Collapse referenced overlay rows without copying the unchanged base."""
    merged: dict[str, dict[str, Any]] = {}
    for raw_name in delta_names:
        payload = _load_json(root / Path(str(raw_name)).name)
        delta_rows = payload.get("rows") if isinstance(payload, Mapping) else None
        if not isinstance(delta_rows, list):
            raise ValueError("referenced delta is unreadable during compaction")
        for row in delta_rows:
            if not isinstance(row, Mapping):
                continue
            key = str(row.get("time") or "").strip()
            if key:
                merged[key] = dict(row)
    for row in appended_rows:
        key = str(row.get("time") or "").strip()
        if key:
            merged[key] = dict(row)
    return [merged[key] for key in sorted(merged)]


def load_generation(symbol_dir: Path, stub: str) -> dict[str, Any] | None:
    value = _load_json(generation_path(symbol_dir, stub))
    return dict(value) if isinstance(value, Mapping) else None


def _generation_epoch(previous: Mapping[str, Any] | None) -> int:
    try:
        value = int((previous or {}).get("generation_epoch") or 0)
    except (TypeError, ValueError):
        value = 0
    return value if value > 0 else int(datetime.now().timestamp() * 1_000_000_000)


def _generation_index(previous: Mapping[str, Any] | None) -> int:
    value = (previous or {}).get("generation_index")
    if value is None:
        value = (previous or {}).get("generation")
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _reused_chunk_digests(
    rows: Sequence[Mapping[str, Any]],
    *,
    previous: Sequence[str] = (),
    first_changed_ordinal: int | None = None,
    closed: bool = False,
) -> tuple[tuple[str, ...], int]:
    row_count = max(0, len(rows) - 1) if closed else len(rows)
    chunk_count = (row_count + CHUNK_SIZE - 1) // CHUNK_SIZE
    if not previous or first_changed_ordinal is None:
        start_chunk = 0
    else:
        changed = int(first_changed_ordinal)
        if closed:
            changed = min(changed, max(0, row_count - 1))
        start_chunk = max(0, changed // CHUNK_SIZE)
    reused_count = min(start_chunk, len(previous), chunk_count)
    digests = list(previous[:reused_count])
    for chunk in range(reused_count, chunk_count):
        start = chunk * CHUNK_SIZE
        end = min(row_count, start + CHUNK_SIZE)
        digests.append(_chunk_digest(rows, start, end))
    return tuple(digests), reused_count


def _build_order_proof(
    rows: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    base_level: str,
    generation_epoch: int,
    generation_index: int,
    strict: bool = True,
    parse_times: bool = True,
    time_keys: Sequence[str] | None = None,
    epoch_index: Sequence[int] | None = None,
    previous_proof: KlineOrderProof | None = None,
    first_changed_ordinal: int | None = None,
) -> tuple[KlineOrderProof, list[str], list[int]] | None:
    provided_time_keys = time_keys
    keys: list[str] = []
    epoch_values: list[int] = []
    previous_dt: datetime | None = None
    if provided_time_keys is not None:
        if len(provided_time_keys) != len(rows):
            return None
        normalized_keys = [str(value) for value in provided_time_keys]
        if any(not key for key in normalized_keys):
            return None
        if any(left >= right for left, right in zip(normalized_keys, normalized_keys[1:])):
            return None
        keys = normalized_keys
        if epoch_index is not None:
            if len(epoch_index) != len(rows):
                return None
            epoch_values = [int(value) for value in epoch_index]
            if any(left >= right for left, right in zip(epoch_values, epoch_values[1:])):
                return None
        else:
            for key in keys:
                parsed = _parse_time(key)
                if parsed is None:
                    return None
                epoch_values.append(_epoch_us(parsed))
    else:
        for row in rows:
            if not isinstance(row, Mapping):
                return None
            key = _time_text(row)
            if not key:
                return None
            parsed = _parse_time(key)
            if parse_times:
                if parsed is None or (previous_dt is not None and parsed <= previous_dt):
                    return None
                previous_dt = parsed
            elif keys and key <= keys[-1]:
                return None
            if parsed is None:
                return None
            keys.append(key)
            epoch_values.append(_epoch_us(parsed))
    closed_count = max(0, len(rows) - 1)
    previous_chunks = previous_proof.chunk_digests if previous_proof is not None else ()
    previous_closed_chunks = previous_proof.closed_chunk_digests if previous_proof is not None else ()
    chunk_digests, _reused = _reused_chunk_digests(
        rows,
        previous=previous_chunks,
        first_changed_ordinal=first_changed_ordinal,
    )
    closed_chunk_digests, _closed_reused = _reused_chunk_digests(
        rows,
        previous=previous_closed_chunks,
        first_changed_ordinal=first_changed_ordinal,
        closed=True,
    )
    proof = KlineOrderProof(
        schema_version=GENERATION_SCHEMA_VERSION,
        symbol=str(symbol),
        base_level=str(base_level),
        row_count=len(rows),
        first_time=keys[0] if keys else "",
        last_time=keys[-1] if keys else "",
        order_revision=_merkle_root(chunk_digests),
        closed_row_count=closed_count,
        closed_merkle_revision=_merkle_root(closed_chunk_digests),
        generation_epoch=int(generation_epoch),
        generation_index=int(generation_index),
        tail_time=keys[-1] if keys else "",
        strict=bool(strict),
        chunk_digests=chunk_digests,
        closed_chunk_digests=closed_chunk_digests,
    )
    return proof, keys, epoch_values


def _generation_proof(generation: Mapping[str, Any] | None) -> KlineOrderProof | None:
    if not isinstance(generation, Mapping):
        return None
    raw = generation.get("order_proof")
    if not isinstance(raw, Mapping):
        return None
    return KlineOrderProof.from_mapping(raw)


def _validate_generation_identity(
    generation: Mapping[str, Any] | None,
    *,
    symbol: str,
    base_level: str,
) -> bool:
    if not isinstance(generation, Mapping):
        return False
    if not _manifest_self_matches(generation):
        return False
    if str(generation.get("schema_version") or "") != SCHEMA_VERSION:
        return False
    if str(generation.get("generation_schema_version") or "") != GENERATION_SCHEMA_VERSION:
        return False
    if str(generation.get("symbol") or "").upper() != str(symbol).upper():
        return False
    if str(generation.get("base_level") or "").upper() != str(base_level).upper():
        return False
    try:
        epoch = int(generation.get("generation_epoch") or 0)
        index = int(generation.get("generation_index") or 0)
        row_count = int(generation.get("row_count"))
    except (TypeError, ValueError):
        return False
    proof = _generation_proof(generation)
    if proof is None:
        return False
    # The small manifest is the commit identity.  If its counters, digest,
    # or proof binding disagree, do not trust an incremental append; the
    # caller will take the strict full-recompute path instead.
    if proof.schema_version != GENERATION_SCHEMA_VERSION:
        return False
    if proof.symbol.upper() != str(symbol).upper() or proof.base_level.upper() != str(base_level).upper():
        return False
    if proof.generation_epoch != epoch or proof.generation_index != index:
        return False
    if row_count != proof.row_count or str(generation.get("revision") or "") != proof.order_revision:
        return False
    if proof.closed_row_count != max(0, proof.row_count - 1) or proof.tail_time != proof.last_time:
        return False
    if proof.row_count and (not proof.chunk_digests or not proof.closed_chunk_digests):
        return False
    return epoch > 0 and index >= 0


def load_logical_snapshot(
    combined_path: Path,
    *,
    symbol_dir: Path,
    stub: str,
    symbol: str = "",
    base_level: str = "",
    strict: bool = True,
) -> KlineCacheSnapshot | None:
    """Load the logical cache exactly once and bind it to generation v2.

    ``strict=False`` is used by append callers after a trusted v2 generation
    has been found; only overlap/suffix checks are then performed by
    ``KlineCacheSnapshot.merge_fetched_rows``.  Missing/corrupt identity or a
    legacy generation always returns ``None`` so the caller safely falls back
    to one strict full validation.
    """
    payload = _load_json(Path(combined_path))
    if not isinstance(payload, Mapping):
        return None
    rows = payload.get("rows")
    if not isinstance(rows, list):
        return None
    generation = load_generation(symbol_dir, stub)
    if not _validate_generation_identity(generation, symbol=symbol or str(payload.get("symbol") or ""), base_level=base_level or str(payload.get("base_level") or "")):
        return None
    generation = dict(generation or {})
    proof = _generation_proof(generation)
    if proof is None:
        return None
    if symbol and str(payload.get("symbol") or "").upper() != str(symbol).upper():
        return None
    if base_level and str(payload.get("base_level") or "").upper() != str(base_level).upper():
        return None
    bindings_ok, binding_metrics = _validate_file_bindings(
        generation,
        symbol_dir=Path(symbol_dir),
        combined_path=Path(combined_path),
        stub=stub,
    )
    if not bindings_ok:
        return None
    index_name = Path(str(generation.get("index_file") or "")).name
    index_path = store_dir(symbol_dir, stub) / index_name
    epoch_index = _load_epoch_index(
        index_path,
        generation_epoch=proof.generation_epoch,
        generation_index=proof.generation_index,
    )
    if epoch_index is None or len(epoch_index) != proof.row_count:
        return None
    # Apply every referenced delta to one timestamp index, then sort once.
    # This is equivalent to repeated ``merge_kline_rows`` calls (later rows
    # overwrite earlier rows and every persisted row is copied), without
    # copying and sorting the full history once per delta file.
    delta_names = list(generation.get("deltas") or [])
    logical_rows: list[dict[str, Any]]
    merged_by_time: dict[str, dict[str, Any]] | None = None
    if delta_names:
        merged_by_time = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            key = str(row.get("time") or "").strip()
            if key:
                merged_by_time[key] = dict(row)
    for raw_name in delta_names:
        path = store_dir(symbol_dir, stub) / Path(str(raw_name)).name
        delta_payload = _load_json(path)
        delta_rows = delta_payload.get("rows") if isinstance(delta_payload, Mapping) else None
        if not isinstance(delta_rows, list):
            return None
        assert merged_by_time is not None
        for row in delta_rows:
            if not isinstance(row, Mapping):
                continue
            key = str(row.get("time") or "").strip()
            if key:
                merged_by_time[key] = dict(row)
    if merged_by_time is None:
        logical_rows = [row for row in rows if isinstance(row, dict)]
    else:
        logical_rows = [merged_by_time[key] for key in sorted(merged_by_time)]
    if int(proof.row_count) != len(logical_rows):
        return None
    time_keys = [_time_text(row) for row in logical_rows]
    if any(not key for key in time_keys):
        return None
    if any(left >= right for left, right in zip(epoch_index, epoch_index[1:])):
        return None
    time_index = [_datetime_from_epoch_us(value) for value in epoch_index]
    if strict:
        rebuilt = _build_order_proof(
            logical_rows,
            symbol=str(symbol or payload.get("symbol") or ""),
            base_level=str(base_level or payload.get("base_level") or ""),
            generation_epoch=proof.generation_epoch,
            generation_index=proof.generation_index,
            strict=True,
            parse_times=True,
        )
        if rebuilt is None or rebuilt[0] != replace(proof, strict=True):
            return None
        proof = rebuilt[0]
    elif any(left >= right for left, right in zip(time_keys, time_keys[1:])):
        return None
    return KlineCacheSnapshot(
        rows=logical_rows,
        proof=proof,
        generation=generation,
        strict_validated=bool(strict),
        time_keys=time_keys,
        metrics={
            "strict_validation": bool(strict),
            "loaded_rows": len(logical_rows),
            **binding_metrics,
        },
        epoch_index=epoch_index,
        time_index=time_index,
    )


def _load_base_rows(combined_path: Path) -> list[dict[str, Any]]:
    payload = _load_json(Path(combined_path))
    rows = payload.get("rows") if isinstance(payload, Mapping) else None
    return [dict(row) for row in rows or [] if isinstance(row, Mapping)]


def load_logical_rows(
    combined_path: Path,
    *,
    symbol_dir: Path,
    stub: str,
    before_dt: datetime | None = None,
) -> list[dict[str, Any]]:
    """Load the compatibility base plus only generation-referenced deltas."""
    snapshot = load_logical_snapshot(
        combined_path,
        symbol_dir=symbol_dir,
        stub=stub,
        strict=False,
    )
    if snapshot is not None:
        rows = snapshot.rows
        if before_dt is not None:
            return snapshot.prefix_before(before_dt)
        return rows
    rows = _load_base_rows(combined_path)
    generation = load_generation(symbol_dir, stub)
    if generation:
        delta_names = generation.get("deltas") or []
        merged_by_time: dict[str, dict[str, Any]] | None = None
        for raw_name in delta_names:
            name = Path(str(raw_name)).name
            payload = _load_json(store_dir(symbol_dir, stub) / name)
            delta_rows = payload.get("rows") if isinstance(payload, Mapping) else None
            if isinstance(delta_rows, list):
                if merged_by_time is None:
                    merged_by_time = {}
                    for row in rows:
                        key = str(row.get("time") or "").strip()
                        if key:
                            merged_by_time[key] = dict(row)
                for row in delta_rows:
                    if not isinstance(row, Mapping):
                        continue
                    key = str(row.get("time") or "").strip()
                    if key:
                        merged_by_time[key] = dict(row)
        if merged_by_time is not None:
            rows = [merged_by_time[key] for key in sorted(merged_by_time)]
    if before_dt is not None:
        filtered: list[dict[str, Any]] = []
        for row in rows:
            raw_time = row.get("time") or row.get("datetime") or row.get("timestamp")
            text = str(raw_time or "").replace("T", " ").replace("Z", "")[:19]
            try:
                parsed = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                try:
                    parsed = datetime.strptime(text, "%Y.%m.%d %H:%M:%S")
                except ValueError:
                    continue
            if parsed < before_dt:
                filtered.append(row)
        return filtered
    return rows


def _next_generation(previous: Mapping[str, Any] | None) -> int:
    try:
        return int((previous or {}).get("generation") or 0) + 1
    except (TypeError, ValueError):
        return 1


def commit_full_baseline(
    *,
    combined_path: Path,
    symbol_dir: Path,
    stub: str,
    payload: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    root = store_dir(symbol_dir, stub)
    if root.exists():
        for child in root.glob(f"{stub}_delta_*.json"):
            child.unlink(missing_ok=True)
        for child in root.glob(f"{stub}_epoch_*_generation_*.idx"):
            child.unlink(missing_ok=True)
    root.mkdir(parents=True, exist_ok=True)
    generation_epoch = _generation_epoch(None)
    generation_index = 1
    identity_symbol = str(payload.get("symbol") or "")
    identity_level = str(payload.get("base_level") or "")
    proof_result = _build_order_proof(
        rows,
        symbol=identity_symbol,
        base_level=identity_level,
        generation_epoch=generation_epoch,
        generation_index=generation_index,
        strict=True,
        parse_times=True,
    )
    if proof_result is None:
        raise ValueError("full baseline rows must be strictly increasing and timestamped")
    proof, time_keys, epoch_index = proof_result
    generation = generation_index
    _atomic_json(Path(combined_path), payload)
    index_path = epoch_index_path(symbol_dir, stub, generation_epoch, generation_index)
    _write_epoch_index(
        index_path,
        epoch_index,
        generation_epoch=generation_epoch,
        generation_index=generation_index,
    )
    tail = [dict(row) for row in rows[-256:] if isinstance(row, Mapping)]
    _atomic_json(
        tail_snapshot_path(symbol_dir, stub),
        {
            "schema_version": SCHEMA_VERSION,
            "generation": generation,
            "generation_epoch": generation_epoch,
            "generation_index": generation_index,
            "rows": tail,
        },
    )
    metadata = {
        "schema_version": SCHEMA_VERSION,
        "generation_schema_version": GENERATION_SCHEMA_VERSION,
        "stub": stub,
        "symbol": identity_symbol,
        "base_level": identity_level,
        "generation": generation,
        "generation_epoch": generation_epoch,
        "generation_index": generation_index,
        "deltas": [],
        "base_file": Path(combined_path).name,
        "row_count": len(rows),
        "tail_snapshot": tail_snapshot_path(symbol_dir, stub).name,
        "index_file": index_path.name,
        "order_proof": proof.to_dict(),
        "revision": proof.order_revision,
    }
    metadata["file_bindings"] = {
        "base": _file_binding(symbol_dir, Path(combined_path)),
        "deltas": [],
        "index": _file_binding(symbol_dir, index_path),
    }
    metadata = _finalize_manifest(metadata)
    _atomic_json(generation_path(symbol_dir, stub), metadata)
    metadata["_epoch_index"] = epoch_index
    metadata["_time_keys"] = time_keys
    return metadata


def append_delta(
    *,
    symbol_dir: Path,
    stub: str,
    rows: Sequence[Mapping[str, Any]],
    base_row_count: int,
    tail_rows: Sequence[Mapping[str, Any]] | None = None,
    symbol: str = "",
    base_level: str = "",
    logical_rows: Sequence[Mapping[str, Any]] | None = None,
    time_keys: Sequence[str] | None = None,
    epoch_index: Sequence[int] | None = None,
    first_changed_ordinal: int | None = None,
) -> dict[str, Any]:
    root = store_dir(symbol_dir, stub)
    root.mkdir(parents=True, exist_ok=True)
    previous = load_generation(symbol_dir, stub) or {
        "schema_version": SCHEMA_VERSION,
        "stub": stub,
        "generation": 0,
        "deltas": [],
    }
    generation_epoch = _generation_epoch(previous)
    generation_index = _generation_index(previous) + 1
    generation = generation_index
    clean_rows = [dict(row) for row in rows if isinstance(row, Mapping)]
    if any(not _time_text(row) for row in clean_rows) or any(
        left >= right
        for left, right in zip(
            [_time_text(row) for row in clean_rows],
            [_time_text(row) for row in clean_rows][1:],
        )
    ):
        raise ValueError("append rows must be strictly increasing and timestamped")
    merged = logical_rows if isinstance(logical_rows, list) else (list(logical_rows) if logical_rows is not None else None)
    deltas = [Path(str(item)).name for item in previous.get("deltas") or []]
    previous_proof = _generation_proof(previous)
    compact_chain = (
        merged is not None
        and time_keys is not None
        and epoch_index is not None
        and previous_proof is not None
        and len(deltas) + (1 if clean_rows else 0) > MAX_DELTA_CHAIN
    )
    persisted_rows = (
        _compact_delta_rows(root, deltas, clean_rows)
        if compact_chain
        else clean_rows
    )
    if persisted_rows:
        digest = hashlib.sha256(
            json.dumps(persisted_rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:16]
        marker = "compact_" if compact_chain else ""
        name = f"{stub}_delta_{generation:08d}_{marker}{digest}.json"
        _atomic_json(
            root / name,
            {
                "schema_version": SCHEMA_VERSION,
                "generation": generation,
                "generation_epoch": generation_epoch,
                "rows": persisted_rows,
            },
        )
        if compact_chain:
            deltas = [name]
        else:
            deltas.append(name)
    tail_source = tail_rows if tail_rows is not None else clean_rows
    tail = [dict(row) for row in tail_source[-256:] if isinstance(row, Mapping)]
    _atomic_json(
        tail_snapshot_path(symbol_dir, stub),
        {
            "schema_version": SCHEMA_VERSION,
            "generation": generation,
            "generation_epoch": generation_epoch,
            "generation_index": generation_index,
            "rows": tail,
        },
    )
    if merged is not None:
        proof_result = _build_order_proof(
            merged,
            symbol=symbol,
            base_level=base_level,
            generation_epoch=generation_epoch,
            generation_index=generation_index,
            strict=False,
            parse_times=False,
            time_keys=time_keys,
            epoch_index=epoch_index,
            previous_proof=previous_proof,
            first_changed_ordinal=first_changed_ordinal,
        )
    else:
        proof_result = None
    if proof_result is None:
        if previous_proof is None:
            raise ValueError("append requires a valid generation proof")
        proof = KlineOrderProof(
            **{
                **previous_proof.to_dict(),
                "generation_index": generation_index,
                "generation_epoch": generation_epoch,
            }
        )
    else:
        proof, merged_time_keys, merged_epoch_index = proof_result
    if proof_result is None:
        merged_time_keys = list(time_keys or [])
        merged_epoch_index = list(epoch_index or [])
        prior_index_name = str(previous.get("index_file") or "")
        index_path = root / Path(prior_index_name).name if prior_index_name else None
    else:
        merged_time_keys = list(merged_time_keys)
        merged_epoch_index = list(merged_epoch_index)
        index_path = epoch_index_path(symbol_dir, stub, generation_epoch, generation_index)
    if merged_epoch_index and index_path is not None:
        _write_epoch_index(
            index_path,
            merged_epoch_index,
            generation_epoch=generation_epoch,
            generation_index=generation_index,
        )
    elif logical_rows is not None or index_path is None:
        raise ValueError("append logical rows require an epoch index")
    metadata = {
        "schema_version": SCHEMA_VERSION,
        "generation_schema_version": GENERATION_SCHEMA_VERSION,
        "stub": stub,
        "symbol": str(symbol or previous.get("symbol") or ""),
        "base_level": str(base_level or previous.get("base_level") or ""),
        "generation": generation,
        "generation_epoch": generation_epoch,
        "generation_index": generation_index,
        "deltas": deltas,
        "base_file": str(previous.get("base_file") or ""),
        "row_count": len(merged) if merged is not None else int(base_row_count) + len(clean_rows),
        "tail_snapshot": tail_snapshot_path(symbol_dir, stub).name,
        "index_file": index_path.name,
        "order_proof": proof.to_dict(),
        "revision": proof.order_revision,
    }
    previous_bindings = previous.get("file_bindings") if isinstance(previous, Mapping) else None
    previous_delta_bindings = (
        previous_bindings.get("deltas")
        if isinstance(previous_bindings, Mapping) and isinstance(previous_bindings.get("deltas"), list)
        else []
    )
    delta_binding_by_name = {
        Path(str(item.get("path") or "")).name: item
        for item in previous_delta_bindings
        if isinstance(item, Mapping)
    }
    base_file = Path(str(previous.get("base_file") or ""))
    base_path = Path(symbol_dir) / base_file.name
    metadata["file_bindings"] = {
        "base": _file_binding(
            symbol_dir,
            base_path,
            previous=(previous_bindings.get("base") if isinstance(previous_bindings, Mapping) else None),
        ),
        "deltas": [
            _file_binding(
                symbol_dir,
                root / delta_name,
                previous=delta_binding_by_name.get(delta_name),
            )
            for delta_name in deltas
        ],
        "index": _file_binding(symbol_dir, index_path),
    }
    metadata = _finalize_manifest(metadata)
    _atomic_json(generation_path(symbol_dir, stub), metadata)
    if merged_epoch_index:
        metadata["_epoch_index"] = merged_epoch_index
    return metadata


__all__ = [
    "CHUNK_SIZE",
    "GENERATION_SCHEMA_VERSION",
    "KlineCacheSnapshot",
    "KlineOrderProof",
    "LEGACY_SCHEMA_VERSION",
    "MAX_DELTA_CHAIN",
    "SCHEMA_VERSION",
    "append_delta",
    "chunk_merkle_revision",
    "commit_full_baseline",
    "epoch_index_path",
    "generation_path",
    "load_generation",
    "load_logical_snapshot",
    "load_logical_rows",
    "store_dir",
    "tail_snapshot_path",
]
