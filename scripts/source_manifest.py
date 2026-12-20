"""Generate the release inventory from staged Git blobs. No untracked inputs."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "release/CORE_MANIFEST.json"


def main():
    names = subprocess.check_output(["git", "ls-files", "-s", "-z"], cwd=ROOT)
    files = []
    with subprocess.Popen(["git", "cat-file", "--batch"], cwd=ROOT, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as git:
        try:
            for row in names.split(bytes(1)):
                if not row:
                    continue
                head, raw_path = row.split(bytes([9]), 1)
                mode, oid, stage = head.split()
                if stage != b"0" or mode not in (b"100644", b"100755"):
                    raise ValueError("unmerged or non-file Git entry")
                name = raw_path.decode("utf-8")
                if name == MANIFEST:
                    continue
                git.stdin.write(oid + bytes([10]))
                git.stdin.flush()
                actual, kind, size = git.stdout.readline().split()
                if actual != oid or kind != b"blob":
                    raise ValueError("unexpected Git object")
                content = git.stdout.read(int(size))
                if len(content) != int(size) or git.stdout.read(1) != bytes([10]):
                    raise ValueError("truncated Git object")
                files.append(dict(path=name, size=int(size), sha256=hashlib.sha256(content).hexdigest()))
        finally:
            git.stdin.close()
        if git.wait():
            raise RuntimeError("git cat-file failed")
    metadata = dict(schema_version="v71_r4f_core_source_manifest_v1",
                    project_version="chan.py_ver9_V71_R4F", file_count=len(files)+1,
                    content_bytes_excluding_this_manifest=sum(r["size"] for r in files),
                    manifest_self_excluded=True, files=files)
    (ROOT / MANIFEST).write_bytes((json.dumps(metadata, ensure_ascii=False, indent=2) + chr(10)).encode("utf-8"))
    print(f"Indexed {len(files)} files plus {MANIFEST}")


if __name__ == "__main__":
    main()
