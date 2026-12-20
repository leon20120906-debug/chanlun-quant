"""One-click portable update. Run using the private bootstrap interpreter, not the live one."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release_fetch as fetch
from update_guard import assert_idle

INDEX = "deploy/sha256.json"
VERSION = "deploy/version.json"
STORE = ".chan-update"
LEGACY = {
    "5548b6130c32b0f90586b200028c6c7ed7f1acd1751ab66090944563a912163e": "20261220-local",
    "c5f29e04581c9306acfab354142d2466c569ac8149f201fba299c0dd211af2ab": "v71-r4f-ashare-win64",
}
REQUIRED = {"runtime/python.exe", "runtime/pythonw.exe", "deploy/portable.py",
            "run_a_share_l0.cmd", "run_mt5_sync_18_half_hourly.cmd", "rust_core/target/release/seg_runner.exe"}
TOOLS = {"03_从GitHub更新.cmd", "deploy/start_update.ps1", "deploy/github_update.py",
         "deploy/release_fetch.py", "deploy/update_guard.py"}
SHA = re.compile("[a-f0-9]{64}")


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def protected(name):
    key = name.casefold()
    parts = key.split("/")
    return (parts[0] in {STORE, ".git", ".venv", ".codex", ".agents", "var", "artifacts", "output",
                         "review", "data", "archive", "backups", "logs"}
            or key.startswith(("delivery/data/", "rust_core/test_data/", "rust_core/config_sets/"))
            or "config" in parts or ".cargo" in parts or "state" in parts or "cache" in parts
            or key == "deploy/mt5-files.txt" or ".local." in key or parts[-1].startswith(".env")
            or key.endswith((".dpapi", ".log", ".db", ".sqlite", ".sqlite3", ".pem", ".key", ".pfx")))


def checked(root, name):
    fetch.validate_name(name)
    path = root / name
    if path.resolve() != path:
        raise RuntimeError(f"检测到重定向路径，已停止：{name}")
    if os.path.lexists(path):
        s = path.lstat()
        require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and not path.is_symlink()
                and not getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                f"非常规文件：{name}")
    return path


def fingerprint(root, name):
    p = checked(root, name)
    return digest(p) if p.is_file() else None


def inventory(root):
    raw = checked(root, INDEX).read_bytes()
    identity = hashlib.sha256(raw).hexdigest()
    mapping = json.loads(raw)
    require(isinstance(mapping, dict) and REQUIRED <= mapping.keys() and INDEX not in mapping,
            "必须使用完整的 Chan9 Windows 便携版。")
    require(len({n.casefold() for n in mapping}) == len(mapping), "文件清单重名。")
    for name, value in mapping.items():
        fetch.validate_name(name)
        require(SHA.fullmatch(value), "文件清单格式不正确。")
    if identity in LEGACY:
        version = {"build": 0, "tag": LEGACY[identity]}
    else:
        require(TOOLS | {VERSION} <= mapping.keys() and fingerprint(root, VERSION) == mapping[VERSION],
                "无法确定版本，未改动现有安装。")
        version = json.loads((root / VERSION).read_bytes())
        require(version["product"] == "chan9-windows-x64" and type(version["build"]) is int
                and version["build"] > 0 and re.fullmatch(r"[A-Za-z0-9._-]{1,90}", version["tag"]),
                "版本标识无效。")
    mapping[INDEX] = identity
    return version, mapping


def changes(root, old, new):
    # Only previous package members may be replaced. Never synchronize a whole directory.
    conflicts, rows = [], []
    all_names = old.keys() | new.keys()
    require(len({n.casefold() for n in all_names}) == len(all_names), "包内路径的大小写有冲突。")
    for name in sorted(all_names - {INDEX, VERSION}) + [VERSION, INDEX]:
        if protected(name):
            continue
        before, after = old.get(name), new.get(name)
        if before == after:
            continue
        actual = fingerprint(root, name)
        if actual == after:
            continue
        if actual != before:
            conflicts.append(name)
        else:
            rows.append([name, before, after])
    require(not conflicts, "以下文件有本地改动，未覆盖，请先核对：\n" + "\n".join(conflicts[:12]))
    return rows


def smoke(root):
    # check-update runs the package's offline tests without seeding or changing any live state.
    result = subprocess.run([str(root / "runtime/python.exe"), "-B", "-E", "-X", "utf8",
                             str(root / "deploy/portable.py"), "check-update"],
                            cwd=root, capture_output=True, encoding="utf8", errors="replace", timeout=240)
    require(result.returncode == 0, "离线自检失败：" + (result.stderr or result.stdout)[-700:])


def write_json(path, data):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=path.parent, delete=False) as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def replace_one(root, name, expected, desired, source):
    require(not protected(name), f"拒绝写入本地数据：{name}")
    target = checked(root, name)
    actual = digest(target) if target.exists() else None
    if actual == desired:
        return
    require(actual == expected, f"文件在更新过程中发生变化：{name}")
    if desired is None:
        # Removed from the new manifest. The verified original is already in the backup.
        target.unlink()
    else:
        item = checked(source, name)
        require(digest(item) == desired, f"文件校验失败：{name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, prefix=".chan9-") as stream:
            temp = Path(stream.name)
            with item.open("rb") as f:
                shutil.copyfileobj(f, stream)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            require(digest(temp) == desired and fingerprint(root, name) == expected, f"文件变化：{name}")
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
    require(fingerprint(root, name) == desired, f"写入后校验失败：{name}")


def restore(root):
    state = root / STORE
    pending = checked(state, "pending.json")
    plan = json.loads(pending.read_bytes())
    require(plan["root"] == str(root) and re.fullmatch(r"backup-[0-9-]+", plan["backup"]),
            "恢复记录不属于当前目录。")
    backup = state / plan["backup"]
    require(backup.resolve(strict=True) == backup, "备份路径异常。")
    for name, before, after in reversed(plan["changes"]):
        require(not protected(name) and all(v is None or SHA.fullmatch(v) for v in (before, after)),
                "恢复记录无效。")
        replace_one(root, name, after, before, backup)
    os.replace(pending, backup / "restored.json")


def install(root, staged, info, old, new):
    rows = changes(root, old, new)
    require(rows and rows[-1][0] == INDEX, "更新清单异常。")
    state = root / STORE
    pending = state / "pending.json"
    require(not os.path.lexists(pending), "上一次更新尚未恢复。")
    # Avoid even a temporary mixed version if an unchanged program file has local edits.
    for name in old.keys() & new.keys():
        if old[name] == new[name] and not protected(name):
            require(fingerprint(root, name) == old[name], f"本地程序已修改或缺失，未更新：{name}")
    backup = state / datetime.now().strftime("backup-%Y%m%d-%H%M%S-%f")
    backup.mkdir()
    for name, before, _ in rows:
        if before is None:
            continue
        path = backup / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(checked(root, name), path)
        require(digest(path) == before, "备份内容与旧版不一致：" + name)
    plan = dict(root=str(root), backup=backup.name, tag=info["tag"], sha256=info["sha256"], changes=rows)
    assert_idle(root)
    write_json(pending, plan)
    try:
        for name, before, after in rows:
            replace_one(root, name, before, after, staged)
        smoke(root)
        require(inventory(root)[1] == new, "更新后版本不匹配。")
        os.replace(pending, backup / "applied.json")
    except BaseException:
        print("更新未完成，正在恢复旧版。", flush=True)
        restore(root)
        print("已恢复旧版。")
        raise
    print(f"已更新到 {info['tag']}。变更 {len(rows)} 个程序文件。\n备份：{backup}")
    if any(n.startswith("delivery/mql/") for n, _, _ in rows):
        print("包内指标已有更新。外部 MT5 目录未改动，如需使用新版指标请另行运行 01。")


def update(root):
    state = root / STORE
    require(root.resolve() == root and state.resolve(strict=True) == state and not (root / ".git").exists(),
            "请在独立的便携版根目录运行。")
    if os.path.lexists(state / "pending.json"):
        assert_idle(root)
        restore(root)
        print("上次更新中断，已恢复之前的程序。请再次运行 03 检查更新。")
        return
    version, old = inventory(root)
    print(f"本机版本 {version['tag']}，正在检查 GitHub 最新正式版。", flush=True)
    info = fetch.latest()
    if version["tag"] == info["tag"]:
        print("已是最新正式版，无需更新。")
        return
    require(shutil.disk_usage(state).free > max(1024**3, info["size"] * 10), "请预留至少 1 GB 可用空间。")
    assert_idle(root)
    print("正在下载并验证 " + info["tag"], flush=True)
    with tempfile.TemporaryDirectory(dir=state, prefix="stage-") as temp:
        archive = Path(temp) / "Chan9_Win64_Ashare.zip"
        fetch.download(info, archive)
        staged = fetch.extract(archive, Path(temp) / "new")
        release, new = inventory(staged)
        require(release["tag"] == info["tag"] and release["build"] > version["build"],
                "标签不一致或版本没有升高，已拒绝降级。")
        require(TOOLS | {"deploy/ashare_job.py", "deploy/ashare_tasks.ps1", "02_管理A股自动任务.cmd",
                         "rust_core/target/release/cache_filter.exe", "rust_core/target/release/chan_py.dll"} <= new.keys(),
                "更新包缺少原有的任务入口或运行组件。")
        # Check compatibility with this machine's actual settings, never write back defaults.
        for name in ("rust_core/config/mt5_sync.18.json", "rust_core/config/a_share_trading_calendar_2026.json",
                     "rust_core/config/a_share_daily_scanner.json"):
            shutil.copyfile(checked(root, name), checked(staged, name))
        print("正在隔离目录中验证新版。", flush=True)
        smoke(staged)
        print("正在备份并安装，完成前请不要启动其他任务。", flush=True)
        install(root, staged, info, old, new)


if __name__ == "__main__":
    folder = Path(__file__).resolve().parent
    try:
        require(folder.name == "boot" and folder.parent.name == STORE, "请双击 03_从GitHub更新.cmd。")
        update(folder.parents[1])
    except Exception as exc:
        print("更新停止：" + str(exc))
        if (folder.parent / "pending.json").exists():
            print("恢复尚未完成，请保留 .chan-update 目录，关闭占用文件的程序后重新运行 03。")
        sys.exit(1)
