from __future__ import annotations

import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
import release_fetch


def _archive(path: Path, files=None):
    files = files or {".gitignore": b"var/\n", "中文/文件.txt": b"data"}
    manifest = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
        for name, data in files.items():
            package.writestr("chan9/" + name, data)
        package.writestr("chan9/deploy/sha256.json", json.dumps(manifest))
    return files


@pytest.mark.parametrize("name", [
    "", "../x", "/x", "C:/x", "a\\b", "a./x.", "CON.txt", "a/<x>",
    "a//b", "a/./b", "a/../b", "x\x00y",
])
def test_validate_name_rejects_windows_aliases(name):
    with pytest.raises(ValueError):
        release_fetch.validate_name(name)


def test_extract_checks_manifest_and_unicode(tmp_path):
    archive = tmp_path / "archive.zip"
    files = _archive(archive)
    root = release_fetch.extract(archive.resolve(), (tmp_path / "stage").resolve())
    assert {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()} == {
        *files, "deploy/sha256.json",
    }
    assert (root / "中文/文件.txt").read_bytes() == b"data"


@pytest.mark.parametrize("files", [
    {"CON.txt": b"x"},
    {"a": b"x", "a/b": b"y"},
    {"A.txt": b"x", "a.TXT": b"y"},
    {"../escape": b"x"},
])
def test_extract_rejects_unsafe_names(tmp_path, files):
    archive = tmp_path / "archive.zip"
    _archive(archive, files)
    stage = (tmp_path / "stage").resolve()
    with pytest.raises(ValueError):
        release_fetch.extract(archive.resolve(), stage)
    assert not stage.exists()


def test_extract_rejects_unlisted_file(tmp_path):
    archive = tmp_path / "archive.zip"
    _archive(archive)
    with zipfile.ZipFile(archive, "a") as package:
        package.writestr("chan9/extra.txt", b"extra")
    with pytest.raises(ValueError, match="不完全一致"):
        release_fetch.extract(archive.resolve(), (tmp_path / "stage").resolve())


class _Response:
    def __init__(self, data, url):
        self.data = io.BytesIO(data)
        self.url = url
    def read(self, size=-1):
        return self.data.read(size)
    def geturl(self):
        return self.url
    def __enter__(self):
        return self
    def __exit__(self, *_):
        return None


def test_latest_and_download_are_digest_bound(tmp_path, monkeypatch):
    content = b"PK-test"
    digest = hashlib.sha256(content).hexdigest()
    url = (
        "https://github.com/leon20120906-debug/chanlun-quant/releases/download/"
        "v1/Chan9_Win64_Ashare.zip"
    )
    payload = json.dumps({
        "draft": False, "prerelease": False, "tag_name": "v1",
        "assets": [{
            "id": 9, "name": "Chan9_Win64_Ashare.zip", "state": "uploaded",
            "size": len(content), "digest": "sha256:" + digest,
            "browser_download_url": url,
        }],
    }).encode()
    monkeypatch.setattr(
        release_fetch, "_request",
        lambda target, timeout=45: _Response(payload if target == release_fetch._API else content, target),
    )
    info = release_fetch.latest()
    assert info == {"tag": "v1", "url": url, "sha256": digest, "size": len(content), "id": 9}
    target = (tmp_path / "Chan9_Win64_Ashare.zip").resolve()
    assert release_fetch.download(info, target) == target
    assert target.read_bytes() == content
    with pytest.raises(ValueError):
        release_fetch.download(info, target)


def test_download_removes_bad_content(tmp_path, monkeypatch):
    content = b"bad"
    target = (tmp_path / "Chan9_Win64_Ashare.zip").resolve()
    info = {
        "url": "https://github.com/x", "size": len(content),
        "sha256": "0" * 64,
    }
    monkeypatch.setattr(release_fetch, "_request", lambda *_a, **_k: _Response(content, info["url"]))
    with pytest.raises(ValueError, match="不匹配"):
        release_fetch.download(info, target)
    assert not target.exists()


def test_download_does_not_remove_concurrently_created_file(tmp_path, monkeypatch):
    target = (tmp_path / "Chan9_Win64_Ashare.zip").resolve()
    info = {
        "url": "https://github.com/x", "size": 3,
        "sha256": hashlib.sha256(b"new").hexdigest(),
    }
    def raced(*_args, **_kwargs):
        target.write_bytes(b"other process")
        return _Response(b"new", info["url"])
    monkeypatch.setattr(release_fetch, "_request", raced)
    with pytest.raises(FileExistsError):
        release_fetch.download(info, target)
    assert target.read_bytes() == b"other process"
