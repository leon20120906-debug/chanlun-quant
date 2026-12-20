from __future__ import annotations

"""Build and verify immutable, content-addressed A-share runtime bundles."""

import hashlib
import json
import os
import shutil
import stat
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo


SCHEMA = "a_share_daily_code_bundle_v1"
_SHANGHAI = ZoneInfo("Asia/Shanghai")
_DELIVERY_SUFFIXES = {".py", ".json", ".pyd"}
_REQUIRED_SCRIPTS = {
    "daily_code_bundle.py",
    "run_daily_buy_recommendation.py",
    "run_daily_durable.py",
    "run_daily_once.py",
    "run_daily_recommendation.py",
    "run_daily_supervised.py",
}
_REQUIRED_RELEASE = {"seg_runner.exe", "cache_filter.exe", "chan_py.dll"}


class CodeBundleError(RuntimeError):
    """A source snapshot could not be proven complete and immutable."""


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _measure(path: Path) -> dict[str, Any]:
    """Hash one stable file read and reject a write observed during that read."""

    before = path.stat()
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    after = path.stat()
    if (
        before.st_size != after.st_size
        or before.st_mtime_ns != after.st_mtime_ns
        or size != after.st_size
    ):
        raise CodeBundleError(f"bundle source changed while hashing: {path}")
    return {"sha256": digest.hexdigest(), "size": size}


def _write_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _source_map(
    source_root: Path,
    *,
    config_path: Path,
    calendar_path: Path,
) -> dict[str, Path]:
    root = source_root.resolve()
    paths: dict[str, Path] = {}

    def add(destination: str | Path, source: Path) -> None:
        relative_path = Path(destination)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            raise CodeBundleError(f"invalid bundle destination: {relative_path}")
        relative = relative_path.as_posix()
        unresolved = source.absolute()
        try:
            unresolved.relative_to(root)
            link_stop = root
        except ValueError:
            link_stop = unresolved.parent
        current = unresolved
        while True:
            is_junction = getattr(current, "is_junction", lambda: False)
            attributes = getattr(os.lstat(current), "st_file_attributes", 0)
            reparse = bool(
                attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            )
            if current.is_symlink() or is_junction() or reparse:
                raise CodeBundleError(f"bundle source is linked: {unresolved}")
            if current == link_stop or current.parent == current:
                break
            current = current.parent
        candidate = source.resolve()
        if relative in paths and paths[relative] != candidate:
            raise CodeBundleError(f"duplicate bundle destination: {relative}")
        if not candidate.is_file() or candidate.is_symlink():
            raise CodeBundleError(f"bundle source is missing or linked: {candidate}")
        paths[relative] = candidate

    delivery = root / "delivery" / "src"
    if not delivery.is_dir():
        raise CodeBundleError(f"delivery source root is missing: {delivery}")
    for source in sorted(delivery.rglob("*")):
        if (
            source.is_file()
            and "__pycache__" not in source.parts
            and source.suffix.lower() in _DELIVERY_SUFFIXES
        ):
            add(Path("delivery/src") / source.relative_to(delivery), source)

    rust_sources = root / "rust_core" / "src"
    if not rust_sources.is_dir():
        raise CodeBundleError(f"Rust Python source root is missing: {rust_sources}")
    for source in sorted(rust_sources.rglob("*.py")):
        if "__pycache__" not in source.parts:
            add(Path("rust_core/src") / source.relative_to(rust_sources), source)
    native = rust_sources / "chan_py.pyd"
    if native.is_file():
        add("rust_core/src/chan_py.pyd", native)

    scripts = root / "scripts" / "a_share"
    actual_scripts = {path.name for path in scripts.glob("*.py") if path.is_file()}
    missing_scripts = sorted(_REQUIRED_SCRIPTS - actual_scripts)
    if missing_scripts:
        raise CodeBundleError(
            "required daily scripts missing: " + ",".join(missing_scripts)
        )
    for source in sorted(scripts.glob("*.py")):
        add(Path("scripts/a_share") / source.name, source)
    add("scripts/_paths.py", root / "scripts" / "_paths.py")
    add("rust_core/Cargo.toml", root / "rust_core" / "Cargo.toml")
    add("rust_core/config/a_share_daily_scanner.json", config_path)
    add("rust_core/config/a_share_trading_calendar_2026.json", calendar_path)

    release = root / "rust_core" / "target" / "release"
    if not release.is_dir():
        raise CodeBundleError(f"release directory is missing: {release}")
    actual_release = {path.name for path in release.iterdir() if path.is_file()}
    missing_release = sorted(_REQUIRED_RELEASE - actual_release)
    if missing_release:
        raise CodeBundleError(
            "required release files missing: " + ",".join(missing_release)
        )
    for name in sorted(_REQUIRED_RELEASE):
        add(Path("rust_core/target/release") / name, release / name)
    for source in sorted(release.glob("*.dll")):
        add(Path("rust_core/target/release") / source.name, source)

    if not paths:
        raise CodeBundleError("bundle source inventory is empty")
    return dict(sorted(paths.items()))


def _inventory(paths: Mapping[str, Path]) -> dict[str, dict[str, Any]]:
    inventory: dict[str, dict[str, Any]] = {}
    for relative, source in sorted(paths.items()):
        evidence = _measure(source)
        inventory[relative] = {**evidence, "source_path": str(source)}
    return inventory


def _identity_files(
    files: Mapping[str, Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    return {
        relative: {
            "sha256": str(value.get("sha256") or ""),
            "size": int(value.get("size", -1)),
        }
        for relative, value in sorted(files.items())
    }


def _bundle_id(files: Mapping[str, Mapping[str, Any]]) -> str:
    identity = {"schema_version": SCHEMA, "files": _identity_files(files)}
    return hashlib.sha256(_canonical(identity)).hexdigest()


def _tree_paths(root: Path) -> set[str]:
    return {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() or path.is_symlink()
    }


def _verify_tree(
    root: Path,
    files: Mapping[str, Mapping[str, Any]],
) -> None:
    expected_paths = set(files)
    actual_paths = _tree_paths(root)
    if actual_paths != expected_paths:
        missing = sorted(expected_paths - actual_paths)
        extra = sorted(actual_paths - expected_paths)
        raise CodeBundleError(
            "bundle inventory mismatch: missing="
            + ",".join(missing[:5])
            + " extra="
            + ",".join(extra[:5])
        )
    for relative, evidence in files.items():
        path = root / relative
        if path.is_symlink() or not path.is_file():
            raise CodeBundleError(f"bundle file is missing or linked: {relative}")
        actual = _measure(path)
        if actual != {
            "sha256": str(evidence.get("sha256") or ""),
            "size": int(evidence.get("size", -1)),
        }:
            raise CodeBundleError(f"bundle file content mismatch: {relative}")


def verify_bundle(
    bundle_root: str | Path,
    manifest_path: str | Path,
    *,
    expected_id: str = "",
) -> dict[str, Any]:
    root = Path(bundle_root).resolve()
    manifest_file = Path(manifest_path).resolve()
    try:
        payload = json.loads(manifest_file.read_text(encoding="utf-8"))
    except Exception as exc:
        raise CodeBundleError("bundle manifest is unreadable") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != SCHEMA:
        raise CodeBundleError("bundle manifest schema mismatch")
    files = payload.get("files")
    if not isinstance(files, Mapping) or not files:
        raise CodeBundleError("bundle manifest file inventory is invalid")
    calculated_id = _bundle_id(files)
    recorded_id = str(payload.get("bundle_id") or "")
    if calculated_id != recorded_id or (expected_id and calculated_id != expected_id):
        raise CodeBundleError("bundle identity mismatch")
    if root.parent.name != calculated_id or manifest_file != root.parent / "manifest.json":
        raise CodeBundleError("bundle path is not content-addressed")
    if str(payload.get("bundle_root") or "") != str(root):
        raise CodeBundleError("bundle manifest root mismatch")
    if str(payload.get("manifest_path") or "") != str(manifest_file):
        raise CodeBundleError("bundle manifest path mismatch")
    sibling_names = {path.name for path in root.parent.iterdir()}
    if sibling_names != {"manifest.json", "repo"}:
        raise CodeBundleError("bundle directory contains unexpected entries")
    _verify_tree(root, files)
    return dict(payload)


def _remove_staging(path: Path, base: Path) -> None:
    resolved = path.resolve()
    base_resolved = base.resolve()
    if resolved.parent != base_resolved or not resolved.name.startswith(".s-"):
        raise CodeBundleError(f"refusing to remove non-staging path: {resolved}")
    if resolved.exists():
        shutil.rmtree(resolved)


def build_bundle(
    *,
    source_root: str | Path,
    bundle_base: str | Path,
    config_path: str | Path,
    calendar_path: str | Path,
) -> dict[str, Any]:
    source = Path(source_root).resolve()
    base = Path(bundle_base).resolve()
    base.mkdir(parents=True, exist_ok=True)
    config = Path(config_path).resolve()
    calendar = Path(calendar_path).resolve()
    source_paths = _source_map(
        source,
        config_path=config,
        calendar_path=calendar,
    )
    before = _inventory(source_paths)
    identity = _bundle_id(before)
    target = base / identity
    target_root = target / "repo"
    target_manifest = target / "manifest.json"
    if target.exists():
        verified = verify_bundle(target_root, target_manifest, expected_id=identity)
        after = _inventory(
            _source_map(
                source,
                config_path=config,
                calendar_path=calendar,
            )
        )
        if _identity_files(before) != _identity_files(after):
            raise CodeBundleError(
                "bundle sources changed during existing-bundle verification"
            )
        return verified

    # Keep the pre-commit path shorter than the 64-character final identity.
    # This avoids crossing legacy Windows MAX_PATH while copying deep modules.
    staging = base / f".s-{uuid.uuid4().hex}"
    staging_root = staging / "repo"
    try:
        for relative, source_path in source_paths.items():
            destination = staging_root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_path, destination)
            if destination.is_symlink() or os.path.samefile(source_path, destination):
                raise CodeBundleError(f"bundle copy is linked to source: {relative}")

        after = _inventory(
            _source_map(
                source,
                config_path=config,
                calendar_path=calendar,
            )
        )
        if _identity_files(before) != _identity_files(after):
            raise CodeBundleError("bundle sources changed while copying")
        _verify_tree(staging_root, before)

        manifest = {
            "schema_version": SCHEMA,
            "bundle_id": identity,
            "created_at": datetime.now(_SHANGHAI).isoformat(timespec="seconds"),
            "source_origin": str(source),
            "bundle_root": str(target_root),
            "manifest_path": str(target_manifest),
            "files": before,
        }
        _write_json(staging / "manifest.json", manifest)
        if {path.name for path in staging.iterdir()} != {"manifest.json", "repo"}:
            raise CodeBundleError("staging bundle contains unexpected entries")
        try:
            staging.rename(target)
        except FileExistsError:
            _remove_staging(staging, base)
        return verify_bundle(target_root, target_manifest, expected_id=identity)
    except Exception:
        _remove_staging(staging, base)
        raise


__all__ = ["CodeBundleError", "SCHEMA", "build_bundle", "verify_bundle"]
