"""Workspace path resolution for chan.py_ver8.

All scripts/tests/tools should import from here instead of hardcoding
delivery or rust_core layout paths.
"""

from __future__ import annotations

import sys
from pathlib import Path


def find_repo_root(start: Path | None = None) -> Path:
    """Return the chan workspace root from any script location."""
    current = (start or Path(__file__)).resolve()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        # ver8 markers
        if (candidate / "delivery").is_dir() and (candidate / "rust_core").is_dir():
            if (candidate / "delivery" / "src").is_dir():
                return candidate
        # legacy ver7 markers (compat while migrating)
        if (candidate / "ver5_delivery_layer").is_dir() and (candidate / "rust_core").is_dir():
            return candidate
    raise RuntimeError(f"Unable to locate chan workspace root from {current}")


def _resolve_delivery_root(repo: Path) -> Path:
    delivery = repo / "delivery"
    if delivery.is_dir() and (delivery / "src").is_dir():
        return delivery
    legacy = repo / "ver5_delivery_layer"
    if legacy.is_dir():
        matches = sorted(legacy.glob("chan.py_ver5_release_*"))
        if matches:
            return matches[0]
    raise RuntimeError(f"Unable to resolve delivery root under {repo}")


def _resolve_rust_core_root(repo: Path) -> Path:
    """Prefer flattened rust_core/ (ver8); fall back to nested chan-core-2026-final."""
    flat = repo / "rust_core"
    if (flat / "Cargo.toml").is_file():
        return flat
    nested = flat / "chan-core-2026-final"
    if nested.is_dir() and (
        (nested / "Cargo.toml").is_file() or (nested / "src").is_dir()
    ):
        return nested
    if flat.is_dir() and (flat / "src").is_dir():
        return flat
    raise RuntimeError(f"Unable to resolve rust_core under {repo}")


REPO_ROOT = find_repo_root()
DELIVERY_ROOT = _resolve_delivery_root(REPO_ROOT)
# Backwards-compatible aliases used by older scripts
VER5_RELEASE_ROOT = DELIVERY_ROOT
VER5_SRC = DELIVERY_ROOT / "src"
DELIVERY_SRC = VER5_SRC
MQL_ROOT = DELIVERY_ROOT / "mql"
RUST_CORE_ROOT = _resolve_rust_core_root(REPO_ROOT)
RUST_PY_SRC = RUST_CORE_ROOT / "src"
OUTPUT_ROOT = REPO_ROOT / "output"
VAR_ROOT = REPO_ROOT / "var"
ARTIFACTS_ROOT = REPO_ROOT / "artifacts"
SCRIPTS_ROOT = REPO_ROOT / "scripts"
ARCHIVE_ROOT = REPO_ROOT / "archive"


def prepend_sys_path(path: Path) -> None:
    text = str(path)
    if text not in sys.path:
        sys.path.insert(0, text)


def ensure_scripts_on_path(start: Path | None = None) -> Path:
    """Make ``import _paths`` work from scripts/* subpackages."""
    scripts = SCRIPTS_ROOT if (SCRIPTS_ROOT / "_paths.py").is_file() else None
    if scripts is None:
        # bootstrap before SCRIPTS_ROOT is trusted
        here = (start or Path(__file__)).resolve()
        if here.is_file():
            here = here.parent
        for candidate in (here, *here.parents):
            if (candidate / "_paths.py").is_file() and candidate.name == "scripts":
                scripts = candidate
                break
        if scripts is None:
            scripts = Path(__file__).resolve().parent
    prepend_sys_path(scripts)
    return scripts


def add_project_paths(include_rust_py: bool = True) -> None:
    """Expose local Python delivery packages for scripts and smoke tests."""
    ensure_scripts_on_path()
    prepend_sys_path(DELIVERY_SRC)
    if include_rust_py:
        prepend_sys_path(RUST_PY_SRC)
