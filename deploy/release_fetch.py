"""Fetch and verify the fixed public Chan9 Windows release.

This module only downloads into a new file and extracts into a new staging
directory.  Applying an update to an installed project is deliberately owned by
the caller.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any


_API = "https://api.github.com/repos/leon20120906-debug/chanlun-quant/releases/latest"
_ASSET = "Chan9_Win64_Ashare.zip"
_MANIFEST = "deploy/sha256.json"
_ROOT = "chan9"
_MAX_API = 2 * 1024 * 1024
_MAX_ARCHIVE = 1024 * 1024 * 1024
_MAX_MEMBER = 512 * 1024 * 1024
_MAX_EXPANDED = 2 * 1024 * 1024 * 1024
_MAX_FILES = 100_000
_MAX_RATIO = 500
_HEX = re.compile(r"[0-9a-f]{64}")
_TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,126}")
_INVALID = set('<>:"\\|?*')
_RESERVED = {
    "CON", "PRN", "AUX", "NUL", "CLOCK$",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
    "COM¹", "COM²", "COM³", "LPT¹", "LPT²", "LPT³",
}
_ALLOWED_DOWNLOAD_HOSTS = {
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}


def _request(url: str, *, timeout: int = 45):
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "chan9-public-updater",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    return urllib.request.urlopen(request, timeout=timeout)


def _download_host(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (
        host in _ALLOWED_DOWNLOAD_HOSTS or host.endswith(".githubusercontent.com")
    )


def latest() -> dict[str, Any]:
    """Return the single verified asset from the repository's latest release."""
    try:
        with _request(_API) as response:
            raw = response.read(_MAX_API + 1)
    except (OSError, urllib.error.URLError) as exc:
        raise RuntimeError("无法读取 GitHub 最新正式版本。") from exc
    if len(raw) > _MAX_API:
        raise ValueError("GitHub 版本信息超过安全上限。")
    try:
        release = json.loads(raw)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("GitHub 版本信息不是有效 JSON。") from exc
    if (
        not isinstance(release, dict)
        or release.get("draft") is not False
        or release.get("prerelease") is not False
        or not _TAG.fullmatch(str(release.get("tag_name") or ""))
    ):
        raise ValueError("GitHub 最新版本不是可安装的正式版本。")
    assets = [
        item for item in release.get("assets", [])
        if isinstance(item, dict) and item.get("name") == _ASSET
    ]
    if len(assets) != 1:
        raise ValueError("正式版本没有唯一的 Windows 部署包。")
    asset = assets[0]
    digest = str(asset.get("digest") or "")
    match = re.fullmatch(r"sha256:([0-9a-f]{64})", digest)
    size = asset.get("size")
    asset_id = asset.get("id")
    url = str(asset.get("browser_download_url") or "")
    expected_prefix = (
        "https://github.com/leon20120906-debug/chanlun-quant/releases/download/"
    )
    if (
        not match
        or type(size) is not int
        or not 0 < size <= _MAX_ARCHIVE
        or type(asset_id) is not int
        or asset_id <= 0
        or asset.get("state") != "uploaded"
        or url != expected_prefix + release["tag_name"] + "/" + _ASSET
        or not url.endswith("/" + _ASSET)
        or not _download_host(url)
    ):
        raise ValueError("Windows 部署包缺少可信的大小或 SHA-256。")
    return {
        "tag": str(release["tag_name"]),
        "url": url,
        "sha256": match.group(1),
        "size": size,
        "id": asset_id,
    }


def download(info: dict[str, Any], dest: Path) -> Path:
    """Download one release asset into an absolute, previously absent file."""
    dest = Path(dest)
    if not dest.is_absolute() or dest.name != _ASSET:
        raise ValueError("下载目标必须是全新绝对路径，并使用正式文件名。")
    parent = dest.parent
    if (
        not parent.is_dir()
        or parent.resolve() != parent
        or os.path.lexists(dest)
        or not _HEX.fullmatch(str(info.get("sha256") or ""))
        or type(info.get("size")) is not int
        or not 0 < info["size"] <= _MAX_ARCHIVE
        or not _download_host(str(info.get("url") or ""))
    ):
        raise ValueError("下载目标或版本信息不安全。")
    digest = hashlib.sha256()
    total = 0
    created = False
    try:
        with _request(str(info["url"]), timeout=120) as response:
            if not _download_host(response.geturl()):
                raise ValueError("下载被重定向到非 GitHub 地址。")
            with dest.open("xb") as output:
                created = True
                while True:
                    block = response.read(1024 * 1024)
                    if not block:
                        break
                    total += len(block)
                    if total > info["size"]:
                        raise ValueError("下载内容超过正式版本记录的大小。")
                    digest.update(block)
                    output.write(block)
                output.flush()
                os.fsync(output.fileno())
        if total != info["size"] or digest.hexdigest() != info["sha256"]:
            raise ValueError("下载文件的大小或 SHA-256 不匹配。")
        return dest
    except Exception:
        if created and os.path.lexists(dest):
            try:
                dest.unlink()
            except OSError:
                pass
        raise


def validate_name(name: str) -> str:
    """Validate one manifest-relative Windows file path and return its NFC form."""
    if not isinstance(name, str) or not name or name != unicodedata.normalize("NFC", name):
        raise ValueError("清单包含空名称或非规范 Unicode 名称。")
    raw_parts = name.split("/")
    if (
        "\\" in name
        or name.startswith("/")
        or name.endswith("/")
        or ":" in name
        or any(part in ("", ".", "..") for part in raw_parts)
    ):
        raise ValueError("清单包含绝对路径或 Windows 重定向路径。")
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise ValueError("清单包含路径穿越。")
    for part in path.parts:
        if (
            len(part) > 255
            or part[-1] in (" ", ".")
            or any(ord(char) < 32 or char in _INVALID for char in part)
            or part.split(".", 1)[0].upper() in _RESERVED
        ):
            raise ValueError("清单包含 Windows 不安全文件名。")
    if len(name) > 1024:
        raise ValueError("清单路径超过安全上限。")
    return name


def _canonical(name: str) -> tuple[str, ...]:
    return tuple(part.casefold() for part in PurePosixPath(validate_name(name)).parts)


def _inspect_archive(archive: Path):
    archive = Path(archive)
    if (
        not archive.is_absolute()
        or not archive.is_file()
        or archive.resolve() != archive
        or archive.stat().st_nlink != 1
        or archive.stat().st_size > _MAX_ARCHIVE
    ):
        raise ValueError("更新压缩包不是安全的本地普通文件。")
    try:
        package = zipfile.ZipFile(archive)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ValueError("更新压缩包无法读取。") from exc
    try:
        infos = package.infolist()
        if not infos or len(infos) > _MAX_FILES:
            raise ValueError("更新压缩包文件数量异常。")
        by_name: dict[str, zipfile.ZipInfo] = {}
        canonical: dict[tuple[str, ...], str] = {}
        expanded = 0
        for item in infos:
            if item.is_dir() or item.filename.endswith("/") or item.flag_bits & 1:
                raise ValueError("更新压缩包包含目录项、链接或加密内容。")
            if item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise ValueError("更新压缩包使用了不支持的压缩格式。")
            mode = (item.external_attr >> 16) & 0xFFFF
            if mode and stat.S_IFMT(mode) not in (0, stat.S_IFREG):
                raise ValueError("更新压缩包包含链接或特殊文件。")
            if item.external_attr & 0x400:
                raise ValueError("更新压缩包包含重解析点。")
            if item.orig_filename != item.filename or not item.filename.startswith(_ROOT + "/"):
                raise ValueError("压缩包包含非规范文件路径。")
            validate_name(item.filename)
            parts = PurePosixPath(item.filename).parts
            if len(parts) < 2 or parts[0] != _ROOT:
                raise ValueError("更新压缩包不是单一 chan9 根目录。")
            relative = "/".join(parts[1:])
            validate_name(relative)
            key = _canonical(relative)
            if key in canonical or relative in by_name:
                raise ValueError("更新压缩包包含 Windows 同名冲突。")
            canonical[key] = relative
            by_name[relative] = item
            if item.file_size < 0 or item.file_size > _MAX_MEMBER:
                raise ValueError("更新压缩包成员超过安全上限。")
            if item.file_size and item.file_size / max(1, item.compress_size) > _MAX_RATIO:
                raise ValueError("更新压缩包压缩比异常。")
            expanded += item.file_size
            if expanded > _MAX_EXPANDED:
                raise ValueError("更新压缩包展开后超过安全上限。")
        keys = set(canonical)
        for key in keys:
            for end in range(1, len(key)):
                if key[:end] in canonical:
                    raise ValueError("更新压缩包存在文件与目录冲突。")
        manifest_info = by_name.get(_MANIFEST)
        if manifest_info is None or manifest_info.file_size > 8 * 1024 * 1024:
            raise ValueError("更新压缩包缺少可验证清单。")
        try:
            manifest = json.loads(package.read(manifest_info))
        except (UnicodeError, json.JSONDecodeError, zipfile.BadZipFile) as exc:
            raise ValueError("更新清单无法读取。") from exc
        if not isinstance(manifest, dict):
            raise ValueError("更新清单格式错误。")
        checked: dict[str, str] = {}
        seen: set[tuple[str, ...]] = set()
        for name, digest in manifest.items():
            validate_name(name)
            key = _canonical(name)
            if key in seen or name == _MANIFEST or not _HEX.fullmatch(str(digest)):
                raise ValueError("更新清单包含重复名称或无效 SHA-256。")
            seen.add(key)
            checked[name] = str(digest)
        if set(checked) != set(by_name) - {_MANIFEST}:
            raise ValueError("更新清单与压缩包文件不完全一致。")
        return package, by_name, checked
    except Exception:
        package.close()
        raise


def extract(archive: Path, stage: Path) -> Path:
    """Extract and hash-check into a new stage/chan9 directory."""
    stage = Path(stage)
    if (
        not stage.is_absolute()
        or os.path.lexists(stage)
        or not stage.parent.is_dir()
        or stage.parent.resolve() != stage.parent
    ):
        raise ValueError("解压暂存目录必须是全新绝对路径。")
    package, by_name, manifest = _inspect_archive(Path(archive))
    created = False
    try:
        stage.mkdir()
        created = True
        root = stage / _ROOT
        root.mkdir()
        for name, expected in manifest.items():
            target = root.joinpath(*PurePosixPath(name).parts)
            if not target.is_relative_to(root):
                raise ValueError("更新文件越过暂存目录。")
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.parent.resolve() != target.parent or os.path.lexists(target):
                raise ValueError("更新文件目标存在重定向或冲突。")
            digest = hashlib.sha256()
            with package.open(by_name[name]) as source, target.open("xb") as output:
                while True:
                    block = source.read(1024 * 1024)
                    if not block:
                        break
                    digest.update(block)
                    output.write(block)
            if digest.hexdigest() != expected:
                raise ValueError("更新文件 SHA-256 校验失败。")
        manifest_target = root / _MANIFEST
        manifest_target.parent.mkdir(parents=True, exist_ok=True)
        with manifest_target.open("xb") as output:
            output.write(package.read(by_name[_MANIFEST]))
        if set(
            path.relative_to(root).as_posix()
            for path in root.rglob("*") if path.is_file()
        ) != set(by_name):
            raise ValueError("解压后的更新文件不完整。")
        return root.resolve()
    except Exception:
        if created and stage.exists() and stage.resolve() == stage:
            shutil.rmtree(stage)
        raise
    finally:
        package.close()


__all__ = ["latest", "download", "extract", "validate_name"]
