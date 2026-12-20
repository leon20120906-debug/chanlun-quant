"""Select the rule source shared by MT5 preflight and spawned workers."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path


def activate_mt5_rule_source(repo_root: Path) -> Path:
    source = (repo_root / "delivery" / "src").resolve()
    snapshot = os.environ.get("CHAN_MT5_CYCLE_DELIVERY_SRC")
    if snapshot:
        source = Path(snapshot).resolve()
        snapshot_parent = (repo_root / "artifacts" / "mt5_sync" / "logs").resolve()
        if source.parent != snapshot_parent or not re.fullmatch(r"\.rule_src_[0-9a-f]{32}", source.name):
            raise RuntimeError(f"Invalid MT5 cycle rule source: {source}")
        package_init = source / "chan_recursive_engine" / "__init__.py"
        if not package_init.is_file() or not (package_init.parent / "production_api.py").is_file():
            raise RuntimeError(f"Incomplete MT5 cycle rule source: {source}")
        loaded = sys.modules.get("chan_recursive_engine")
        if loaded is not None and Path(loaded.__file__ or "").resolve() != package_init:
            raise RuntimeError(f"MT5 rule package was already imported from {loaded.__file__}")

    path = str(source)
    while path in sys.path:
        sys.path.remove(path)
    sys.path.insert(0, path)
    return source
