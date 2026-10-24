from __future__ import annotations

"""Ordinary-copy migration helpers for ver5 cache/universe data."""
import hashlib
import json
import os
import shutil
import uuid
import csv
from pathlib import Path
from typing import Any, Iterable, Mapping

try:
    from chan_recursive_engine.a_share.universe import normalize_cn_symbol
except Exception:  # pragma: no cover
    normalize_cn_symbol = lambda value: str(value or "").strip().lower()  # type: ignore


def sha256_file(path: str | Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_cache_json(path: Path, *, expected_symbol: str | None = None, base_level: str | None = None) -> None:
    """Validate the minimum on-disk cache shape before inventory/copy.

    A migration must not certify a file merely because it is non-empty.  The
    cache contract is a JSON object with a list-valued ``rows`` field; when
    metadata is present it must agree with the filename and requested level.
    Empty rows remain allowed for the low-level copy helper so maintenance
    fixtures can be inventoried without pretending they contain market data.
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid cache JSON: {path}") from exc
    if not isinstance(payload, Mapping) or not isinstance(payload.get("rows"), list):
        raise ValueError(f"cache structure must be an object with rows list: {path}")
    if expected_symbol is not None and payload.get("symbol") not in (None, ""):
        actual_symbol = normalize_cn_symbol(str(payload.get("symbol")))
        if actual_symbol != expected_symbol:
            raise ValueError(f"cache symbol metadata mismatch: {path}")
    if base_level is not None and payload.get("base_level") not in (None, ""):
        if str(payload.get("base_level")).upper() != str(base_level).upper():
            raise ValueError(f"cache base level metadata mismatch: {path}")
    if payload.get("row_count") not in (None, ""):
        try:
            if int(payload["row_count"]) != len(payload["rows"]):
                raise ValueError(f"cache row_count mismatch: {path}")
        except (TypeError, ValueError) as exc:
            if isinstance(exc, ValueError) and str(exc).startswith("cache row_count mismatch"):
                raise
            raise ValueError(f"cache row_count is not an integer: {path}") from exc


def _copy_verified(source: Path, destination: Path) -> dict[str, Any]:
    if source.is_symlink():
        raise ValueError(f"symlink source is not allowed: {source}")
    if not source.is_file():
        raise FileNotFoundError(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        if destination.exists() and os.path.samefile(source, destination):
            raise ValueError(f"source and destination refer to same file: {source}")
    except FileNotFoundError:
        pass
    source_before = sha256_file(source)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    # shutil.copyfile is a normal copy and cannot create a hardlink.
    shutil.copyfile(source, temporary)
    with temporary.open("r+b") as handle:
        os.fsync(handle.fileno())
    source_after = sha256_file(source)
    if source_before != source_after:
        temporary.unlink(missing_ok=True)
        raise RuntimeError(f"source changed during migration: {source}")
    destination_digest = sha256_file(temporary)
    if destination_digest != source_before:
        temporary.unlink(missing_ok=True)
        raise RuntimeError(f"destination digest mismatch: {destination}")
    os.replace(temporary, destination)
    return {
        "source": str(source),
        "destination": str(destination),
        "size": destination.stat().st_size,
        "sha256": source_before,
        "copy_mode": "ordinary_copy",
    }


def build_sha256_inventory(root: str | Path, *, files: Iterable[Path] | None = None) -> dict[str, Any]:
    base = Path(root)
    selected = sorted(files or [path for path in base.rglob("*") if path.is_file()])
    entries = []
    for path in selected:
        relative = path.relative_to(base).as_posix()
        entries.append({"path": relative, "size": path.stat().st_size, "sha256": sha256_file(path)})
    return {"schema_version": "a_share_migration_inventory_v1", "root": str(base), "file_count": len(entries), "files": entries}


def copy_cache_with_inventory(
    source_root: str | Path,
    destination_root: str | Path,
    *,
    base_level: str = "5M",
    inventory_path: str | Path | None = None,
    expected_count: int | None = None,
    universe_symbols: Iterable[str] | None = None,
) -> dict[str, Any]:
    source = Path(source_root) / str(base_level).upper()
    destination = Path(destination_root) / str(base_level).upper()
    if not source.is_dir():
        raise FileNotFoundError(source)
    if any(path.is_dir() for path in source.iterdir()):
        raise ValueError("cache source must be a flat JSON directory")
    all_source_files = sorted(path for path in source.iterdir() if path.is_file())
    if any(path.suffix.lower() != ".json" for path in all_source_files):
        raise ValueError("cache source contains non-JSON files")
    source_files = sorted(source.glob("*.json"))
    if not source_files:
        raise ValueError("cache source is empty")
    if expected_count is not None and len(source_files) != int(expected_count):
        raise ValueError(f"cache file count {len(source_files)} != expected {int(expected_count)}")
    source_inventory_before = build_sha256_inventory(source, files=source_files)
    destination.mkdir(parents=True, exist_ok=True)
    if any(path.is_dir() for path in destination.iterdir()):
        raise ValueError("cache destination must be a flat JSON directory")
    destination_all_before = sorted(path for path in destination.iterdir() if path.is_file())
    if any(path.suffix.lower() != ".json" for path in destination_all_before):
        raise ValueError("destination contains non-JSON files")
    destination_files_before = sorted(destination.glob("*.json"))
    destination_names_before = {item.name for item in destination_files_before}
    source_names = {item.name for item in source_files}
    if destination_names_before - source_names:
        raise ValueError("destination contains cache files not present in source")
    if universe_symbols is not None:
        normalized_symbols = {normalize_cn_symbol(str(item)) for item in universe_symbols}
        expected_names = {item.replace(".", "_") + ".json" for item in normalized_symbols if item}
        if source_names != expected_names:
            raise ValueError("cache filenames do not exactly match normalized universe symbols")
    for path in source_files:
        expected_symbol = normalize_cn_symbol(path.stem.replace("_", "."))
        if not expected_symbol:
            raise ValueError(f"invalid normalized cache filename: {path.name}")
        _validate_cache_json(path, expected_symbol=expected_symbol, base_level=str(base_level).upper())
    copied: list[dict[str, Any]] = []
    for path in source_files:
        copied.append(_copy_verified(path, destination / path.name))
        try:
            if os.path.samefile(path, destination / path.name):
                raise ValueError(f"source and destination refer to same file: {path}")
        except FileNotFoundError:
            raise
    source_inventory_after = build_sha256_inventory(source, files=source_files)
    if source_inventory_before["files"] != source_inventory_after["files"]:
        raise RuntimeError("source inventory changed during migration")
    inventory = build_sha256_inventory(destination)
    if inventory["files"] != source_inventory_after["files"]:
        raise RuntimeError("source and destination inventories differ")
    inventory.update({"source_root": str(source), "destination_root": str(destination), "base_level": str(base_level).upper(), "copied": copied, "source_inventory_before": source_inventory_before, "source_inventory_after": source_inventory_after})
    if inventory_path is not None:
        target = Path(inventory_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(inventory, ensure_ascii=False, indent=2), encoding="utf-8")
    return inventory


def copy_stock_universe(source_path: str | Path, destination_path: str | Path, *, expected_count: int | None = None) -> dict[str, Any]:
    source = Path(source_path)
    destination = Path(destination_path)
    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    symbols = [normalize_cn_symbol(str(row.get("symbol") or row.get("code") or "")) for row in rows]
    if not rows:
        raise ValueError("stock universe is empty")
    if len(set(symbols)) != len(symbols) or any(not item for item in symbols):
        raise ValueError("universe must contain unique legal sh./sz. symbols")
    if expected_count is not None:
        if len(rows) != int(expected_count):
            raise ValueError(f"universe row count {len(rows)} != expected {int(expected_count)}")
    result = _copy_verified(source, destination)
    result["kind"] = "stock_universe"
    return result


__all__ = ["build_sha256_inventory", "copy_cache_with_inventory", "copy_stock_universe", "sha256_file"]
