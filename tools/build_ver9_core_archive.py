#!/usr/bin/env python3
"""Package this checkout with portable ZIP paths; exclude runtime and local secrets."""
from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {'.git','__pycache__','.pytest_cache','.mypy_cache','.ruff_cache','.venv','venv','node_modules','target','var','output','dist','build'}


def included(path: Path) -> bool:
    relative = path.relative_to(ROOT)
    if any(part in SKIP_DIRS or part.endswith('.egg-info') for part in relative.parts):
        return False
    if path.suffix.lower() in {'.pyc','.pyo','.zip','.ttf','.otf','.woff','.woff2'}:
        return False
    if path.name in {'.env','.DS_Store'}:
        return False
    if '.local.' in path.name and '.template.' not in path.name:
        return False
    return path.is_file()


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    members=[p for p in sorted(ROOT.rglob('*')) if included(p) and p.resolve()!=args.output.resolve()]
    with zipfile.ZipFile(args.output,'w',zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
        for path in members:
            archive.write(path,arcname='chan_py_ver9/'+path.relative_to(ROOT).as_posix())
    with zipfile.ZipFile(args.output) as archive:
        corrupt=archive.testzip()
        if corrupt is not None: raise RuntimeError('ZIP CRC failed: '+corrupt)
    print(json.dumps({'output':str(args.output.resolve()),'files':len(members),'bytes':args.output.stat().st_size,
                      'sha256':hashlib.sha256(args.output.read_bytes()).hexdigest()},indent=2))
    return 0


if __name__=='__main__':raise SystemExit(main())
