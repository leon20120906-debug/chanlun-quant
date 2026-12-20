"""Create a release from a verified previous ZIP and an audited Git diff, never from live data."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from github_update import INDEX, VERSION, TOOLS, digest, inventory, protected, smoke
from release_fetch import extract, validate_name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--from-commit", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--build", required=True, type=int)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    def git(*cmd):
        return subprocess.check_output(["git", "-C", str(repo), *cmd])
    if digest(args.base) != args.sha256.lower() or not re.fullmatch("[0-9a-f]{40}", args.from_commit):
        raise ValueError("Check the previous official archive hash and its full source commit.")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,80}", args.tag):
        raise ValueError("Invalid tag")
    head = git("rev-parse", "HEAD").decode().strip()
    git("merge-base", "--is-ancestor", args.from_commit, head)
    changes = git("diff", "--no-renames", "--name-only", "-z", args.from_commit, head).decode().split("\0")
    args.out.mkdir(parents=True, exist_ok=False)
    out = args.out.resolve()
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = extract(args.base.resolve(), Path(tmp) / "stage")
        old, _ = inventory(root)
        if old["build"] >= args.build or args.tag == old["tag"]:
            raise ValueError("Choose a higher build and a fresh release tag.")
        for name in filter(None, changes):
            validate_name(name)
            if name.startswith(".github/") or name == "release/CORE_MANIFEST.json":
                continue
            if (protected(name) or name.startswith(("runtime/", "delivery/mql/", "native_binding/",
                                                    "rust_core/crates/", "rust_core/target/"))
                    or name.endswith((".dll", ".pyd", ".exe", ".ex5", ".lock", ".toml", ".bat"))
                    or (name.endswith(".cmd") and name not in TOOLS)
                    or name.startswith("requirements") or name in (INDEX, VERSION)):
                raise ValueError(f"Rebuild and review a full installation for this change: {name}")
            if not name.endswith((".py", ".ps1", ".cmd", ".md", ".html", ".gitignore")):
                raise ValueError("Review this file before packaging: " + name)
            file = root / name
            if not git("ls-tree", "-z", head, "--", name):
                file.unlink(missing_ok=True)
                continue
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(git("show", f"{head}:{name}"))
        version = {"product": "chan9-windows-x64", "build": args.build, "tag": args.tag, "commit": head}
        (root / VERSION).write_text(json.dumps(version, indent=2), encoding="utf8")
        manifest = {p.relative_to(root).as_posix(): digest(p)
                    for p in sorted(root.rglob("*")) if p.is_file() and p != root / INDEX}
        (root / INDEX).write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf8")
        inventory(root)
        smoke(root)
        for name, members in (("Chan9_Win64_Ashare.zip", [*manifest, INDEX]),
                              ("Chan9_Updater.zip", sorted(TOOLS))):
            with zipfile.ZipFile(out / name, "x", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
                for rel in members:
                    path = root / rel
                    if rel != INDEX and digest(path) != manifest[rel]:
                        raise ValueError("Source changed during packaging: " + rel)
                    z.write(path, "chan9/" + rel)
            print(name, digest(out / name))


if __name__ == "__main__":
    main()
