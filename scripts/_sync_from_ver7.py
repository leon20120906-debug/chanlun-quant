"""MAINTENANCE/ARCHIVE TOOL — never part of the V8 production path.

This one-way migration helper is retained only for an explicitly supervised
historical recovery.  Normal setup, path discovery and production runners
must never import or execute it.

Preserves ver8 path conventions:
  - delivery/  (not ver5_delivery_layer/...)
  - rust_core/ flattened (not chan-core-2026-final/)
  - scripts/{sidepath,audit,a_share,mt5}/ + bootstrap + shims
  - higher_level.py delivery-aware root resolution
"""
from __future__ import annotations

MAINTENANCE_ONLY = True

import hashlib
import re
import shutil
from pathlib import Path
from typing import Sequence

# Runtime path slots are populated only after explicit CLI validation.  Importing
# this maintenance module therefore has no filesystem side effects and cannot
# accidentally resolve a production checkout.
SOURCE: Path | None = None
DESTINATION: Path | None = None
SOURCE_DEL: Path | None = None
SOURCE_RUST: Path | None = None
DESTINATION_DEL: Path | None = None
DESTINATION_RUST: Path | None = None

SKIP_PARTS = {
    "__pycache__",
    ".pytest_cache",
    "egg-info",
    "target",
    "kline_cache",
    "artifacts",
    ".git",
}
TEXT_EXTS = {
    ".py",
    ".rs",
    ".toml",
    ".md",
    ".json",
    ".txt",
    ".ini",
    ".yml",
    ".yaml",
    ".csv",
    ".cmd",
    ".ps1",
    ".mq5",
    ".mqh",
    ".html",
    ".css",
    ".js",
}


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def should_skip(path: Path) -> bool:
    return any(part in SKIP_PARTS or part.endswith(".egg-info") for part in path.parts)


def transform_text(text: str) -> str:
    pairs = [
        (
            "ver5_delivery_layer/chan.py_ver5_release_20260511_120936(1)",
            "delivery",
        ),
        (
            "ver5_delivery_layer\\chan.py_ver5_release_20260511_120936(1)",
            "delivery",
        ),
        ("rust_core/chan-core-2026-final", "rust_core"),
        ("rust_core\\chan-core-2026-final", "rust_core"),
        (
            '"ver5_delivery_layer" / "chan.py_ver5_release_20260511_120936(1)"',
            '"delivery"',
        ),
        (
            "'ver5_delivery_layer' / 'chan.py_ver5_release_20260511_120936(1)'",
            "'delivery'",
        ),
        ('"rust_core" / "chan-core-2026-final"', '"rust_core"'),
        ("'rust_core' / 'chan-core-2026-final'", "'rust_core'"),
        ("chan.py_ver5_release_20260511_120936(1)", "delivery"),
    ]
    out = text
    for a, b in pairs:
        out = out.replace(a, b)
    destination = str(DESTINATION or Path("<destination>"))
    out = re.sub(r"D:[\\/]+trading[\\/]chan\.py_ver[4567]", lambda _match: destination, out)
    return out


def copy_file(src: Path, dst: Path, *, text_transform: bool = True) -> str:
    """Return 'new'|'updated'|'same'|'skip'."""
    if should_skip(src):
        return "skip"
    dst.parent.mkdir(parents=True, exist_ok=True)
    raw = src.read_bytes()
    is_text = src.suffix.lower() in TEXT_EXTS or src.name in {".gitignore", "VERSION"}
    if is_text and text_transform:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = None
        if text is not None:
            text = transform_text(text).replace("\ufeff", "")
            data = text.encode("utf-8")
        else:
            data = raw
    else:
        data = raw

    if dst.is_file():
        if sha(dst) == hashlib.sha256(data).hexdigest():
            # also equal if raw same without transform
            if dst.read_bytes() == data:
                return "same"
            # transformed content equals existing
            if hashlib.sha256(dst.read_bytes()).hexdigest() == hashlib.sha256(data).hexdigest():
                return "same"
    action = "updated" if dst.is_file() else "new"
    dst.write_bytes(data)
    return action


def sync_tree(src_root: Path, dst_root: Path, *, rel_prefix: str = "") -> dict[str, int]:
    stats = {"new": 0, "updated": 0, "same": 0, "skip": 0}
    if not src_root.is_dir():
        print(f"missing src {src_root}")
        return stats
    for src in src_root.rglob("*"):
        if not src.is_file() or should_skip(src):
            continue
        rel = src.relative_to(src_root)
        dst = dst_root / rel
        status = copy_file(src, dst)
        stats[status] = stats.get(status, 0) + 1
        if status in {"new", "updated"}:
            print(f"  {status:7} {rel_prefix}{rel}")
    return stats


BOOT = """from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""


def ensure_bootstrap(py: Path) -> None:
    text = py.read_text(encoding="utf-8")
    if "_PathForBootstrap" in text:
        # still strip duplicate futures / BOM
        text = text.replace("\ufeff", "")
        lines = text.splitlines(keepends=True)
        out = []
        seen_future = False
        for line in lines:
            if line.startswith("from __future__ import annotations"):
                if seen_future:
                    continue
                seen_future = True
            out.append(line)
        py.write_text("".join(out), encoding="utf-8", newline="\n")
        return
    text = text.replace("\ufeff", "")
    if text.startswith("from __future__ import annotations"):
        rest = text.split("\n", 1)[1] if "\n" in text else ""
        while rest.startswith("\n"):
            rest = rest[1:]
        # drop second future if present at start of rest
        if rest.startswith("from __future__ import annotations"):
            rest = rest.split("\n", 1)[1] if "\n" in rest else ""
            while rest.startswith("\n"):
                rest = rest[1:]
        new = BOOT + rest
    else:
        new = BOOT + text
    # one future only
    lines = new.splitlines(keepends=True)
    out = []
    seen = False
    for line in lines:
        if line.startswith("from __future__ import annotations"):
            if seen:
                continue
            seen = True
        out.append(line)
    py.write_text("".join(out), encoding="utf-8", newline="\n")


DOMAIN_BY_NAME: dict[str, str] = {}
for domain, names in {
    "sidepath": [
        "run_l0_to_l4_sidepath_batch.py",
        "run_l0_to_l4_sidepath_job.py",
        "generate_l0_to_l4_sidepath_bundle.py",
        "compare_l0_to_l4_sidepath_with_main.py",
        "validate_sidepath_all_inputs.py",
        "check_l0_to_l4_sidepath_mt5_runtime.py",
        "diagnose_sidepath_anomalies.py",
        "generate_sidepath_anomaly_html.py",
        "audit_l0_to_l4_sidepath_readiness.py",
        "run_ver7_same_level_smoke.py",
        "validate_same_level_recursive_full_inputs.py",
        "validate_l0_same_level_full_inputs.py",
        "generate_same_level_recursive.py",
    ],
    "audit": [
        "analyze_bsp_manual_review.py",
        "analyze_bsp_online_manual_review.py",
        "analyze_movement_proxy_evidence.py",
        "analyze_real_xauusd_1000_l0.py",
        "analyze_recent_500_l1_manual_review.py",
        "audit_candidate_l1_vs_existing.py",
        "audit_l0_movements.py",
        "audit_l1_extreme_fallback_batch.py",
        "generate_bsp_actual_case_html.py",
        "generate_bsp_trade_signal_demo.py",
        "generate_final_walk_fallback_audit.py",
        "generate_l0_complex_center_fine_splits.py",
        "generate_l0_complex_center_simple_walk_split_audit.py",
        "generate_l0_confirmed_l1_segments.py",
        "generate_l0_dynamic_split_audit.py",
        "generate_l0_parent_internal_centers.py",
        "generate_l0_same_level_walks.py",
        "generate_l0_stage1_same_level_after_upgrade_a.py",
        "generate_l0_stage2_ordinary_third_bsp_refinement_audit.py",
        "generate_l0_stage3_pending_ggdd_parent_split_audit.py",
        "generate_l0_stage3_pending_ggdd_parent_split_full_view.py",
        "generate_l0_stage4_mixed_recomposition_full_view.py",
        "generate_l0_stage5_third_bsp_recomposition_full_view.py",
        "generate_l0_upgrade_b_ggdd_overlap_audit.py",
        "generate_l0_upgrade_b_simplified_view.py",
        "generate_l1_bsp_signal_review_html.py",
        "generate_real_xauusd_1000_l0_l1_review_html.py",
        "generate_recent_500_l0_l1_review_html.py",
        "replay_bsp_online_prefixes.py",
    ],
}.items():
    for n in names:
        DOMAIN_BY_NAME[n] = domain


def resolve_v8_script_target(name: str, v7_rel: Path) -> Path:
    # a_share / mt5 nested in v7
    parts = v7_rel.parts
    if len(parts) > 1 and parts[0] in {"a_share", "mt5"}:
        return DESTINATION / "scripts" / v7_rel
    if name in DOMAIN_BY_NAME:
        return DESTINATION / "scripts" / DOMAIN_BY_NAME[name] / name
    if name == "run_a_share_major_indices_daily_analysis.py":
        return DESTINATION / "scripts" / "a_share" / name
    if name == "install_windows_tasks.ps1":
        return DESTINATION / "scripts" / "a_share" / name
    # default: keep under scripts/
    return DESTINATION / "scripts" / v7_rel


def write_import_shim(shim_path: Path, domain: str, name: str) -> None:
    mod = name[:-3] if name.endswith(".py") else name
    text = f'''"""Compatibility shim — implementation lives in scripts/{domain}/{name}.

Supports both ``python scripts/{name}`` and ``from {mod} import ...`` used by tests.
"""
from __future__ import annotations

import importlib.util
import runpy
import sys
from pathlib import Path

_TARGET = Path(__file__).resolve().parent / "{domain}" / "{name}"
_SPEC = importlib.util.spec_from_file_location("__chan_shim_{mod}", _TARGET)
if _SPEC is None or _SPEC.loader is None:
    raise ImportError(f"unable to load moved script: {{_TARGET}}")
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
for _key, _value in vars(_MOD).items():
    if _key in {{"__name__", "__file__", "__package__", "__loader__", "__spec__", "__cached__", "__builtins__"}}:
        continue
    globals()[_key] = _value

if __name__ == "__main__":
    runpy.run_path(str(_TARGET), run_name="__main__")
'''
    shim_path.write_text(text, encoding="utf-8", newline="\n")


def sync_repo_scripts() -> None:
    src_root = SOURCE / "scripts"
    print("\n== scripts ==")
    for src in src_root.rglob("*"):
        if not src.is_file() or should_skip(src):
            continue
        if src.name.startswith("_"):
            continue  # keep ver8 _paths.py etc.
        rel = src.relative_to(src_root)
        name = src.name
        dst = resolve_v8_script_target(name, rel)
        # Never overwrite ver8-only tooling
        if dst.name in {
            "_paths.py",
            "setup_clone.ps1",
            "setup_clone.sh",
            "verify_clone.py",
            "_sync_from_ver7.py",
        }:
            continue
        status = copy_file(src, dst)
        if status in {"new", "updated"} and dst.suffix == ".py":
            # path normalize leftover ENGINE blocks
            text = dst.read_text(encoding="utf-8")
            text = transform_text(text)
            # common hardcoded REPO paths
            text = text.replace(
                'VER5_SRC = REPO_ROOT / "delivery" / "src"',
                "from _paths import VER5_SRC, REPO_ROOT, add_project_paths  # noqa: E402\n"
                "add_project_paths()",
            )
            text = text.replace(
                'ENGINE = ROOT / "delivery" / "src"',
                "from _paths import VER5_SRC as ENGINE, REPO_ROOT as ROOT, add_project_paths  # noqa: E402\n"
                "add_project_paths()",
            )
            text = text.replace(
                'CORE_ROOT = REPO_ROOT / "rust_core"',
                "from _paths import RUST_CORE_ROOT as CORE_ROOT, REPO_ROOT, add_project_paths  # noqa: E402\n"
                "add_project_paths()",
            )
            text = text.replace(
                'CORE = ROOT / "rust_core"',
                "from _paths import RUST_CORE_ROOT as CORE, REPO_ROOT as ROOT, add_project_paths  # noqa: E402\n"
                "add_project_paths()",
            )
            dst.write_text(text, encoding="utf-8", newline="\n")
            if dst.parent.name in {"sidepath", "audit", "a_share", "mt5"}:
                ensure_bootstrap(dst)
            print(f"  {status:7} scripts/{dst.relative_to(DESTINATION / 'scripts')}")
            # refresh shim at scripts/<name> if domain-mapped
            if name in DOMAIN_BY_NAME or name == "run_a_share_major_indices_daily_analysis.py":
                domain = DOMAIN_BY_NAME.get(name, "a_share")
                shim = DESTINATION / "scripts" / name
                write_import_shim(shim, domain, name)
                print(f"  shim    scripts/{name}")


def fix_delivery_tests() -> None:
    tests = DESTINATION_DEL / "tests"
    if not tests.is_dir():
        return
    print("\n== fix delivery/tests path depths ==")
    for py in tests.glob("*.py"):
        text = py.read_text(encoding="utf-8")
        orig = text
        text = text.replace(
            "Path(__file__).resolve().parents[3]",
            "Path(__file__).resolve().parents[2]",
        )
        text = re.sub(r"\s*/\s*[\"']chan-core-2026-final[\"']", "", text)
        # mql root
        if "DrawChan" in text or ".mq5" in text:
            if 'parents[1] / "mql"' not in text and "test_sidepath_mt5" in py.name:
                text = text.replace(
                    "ROOT = Path(__file__).resolve().parents[1]",
                    'ROOT = Path(__file__).resolve().parents[1] / "mql"',
                )
            if "release_root = Path(__file__).resolve().parents[1]" in text and "mql" not in text:
                text = text.replace(
                    "release_root = Path(__file__).resolve().parents[1]",
                    'release_root = Path(__file__).resolve().parents[1] / "mql"',
                )
        if text != orig:
            py.write_text(text, encoding="utf-8", newline="\n")
            print(f"  fixed {py.name}")


def fix_delivery_mql_scripts() -> None:
    """Ensure install/setup/compile still use delivery/mql."""
    for rel in (
        "scripts/install_chan_ea.py",
        "scripts/setup_new_machine.py",
        "scripts/compile_mt5_artifacts.py",
    ):
        p = DESTINATION_DEL / rel
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8")
        orig = text
        if "MQL_DIR" not in text and "ROOT = Path(__file__).resolve().parents[1]" in text:
            text = text.replace(
                "ROOT = Path(__file__).resolve().parents[1]",
                'ROOT = Path(__file__).resolve().parents[1]\nMQL_DIR = ROOT / "mql"',
                1,
            )
        text = re.sub(
            r"ROOT\s*/\s*([\"'])((?:Chan|Draw)[^\"']+\.(?:mq5|ex5|mqh))\1",
            r"MQL_DIR / \1\2\1",
            text,
        )
        text = text.replace("src = ROOT / name", "src = MQL_DIR / name")
        text = re.sub(
            r"target = ROOT / name",
            'target = Path(name)\n        if not target.is_absolute():\n            target = MQL_DIR / name',
            text,
        )
        if text != orig:
            p.write_text(text, encoding="utf-8", newline="\n")
            print(f"  mql-path fixed {rel}")


def patch_higher_level() -> None:
    p = DESTINATION_RUST / "src" / "mt5_sync_support" / "higher_level.py"
    if not p.is_file():
        return
    text = p.read_text(encoding="utf-8")
    if 'candidate / "delivery"' in text and "delivery_src = repo_root / \"delivery\" / \"src\"" in text:
        print("\n== higher_level already ver8-aware ==")
        return
    # Replace find/resolve helpers if ver7 overwrote them
    old_find = '''def _find_repo_root(start: Path | None = None) -> Path:
    current = (start or Path(__file__)).resolve()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        if (candidate / "rust_core").is_dir() and (candidate / "ver5_delivery_layer").is_dir():
            return candidate
    raise RuntimeError(f"unable to locate repo root containing rust_core and ver5_delivery_layer from {current}")


def _resolve_ver5_src(repo_root: Path) -> Path:
    delivery_root = repo_root / "ver5_delivery_layer"
    release_roots = sorted(path for path in delivery_root.glob("chan.py_ver5_release_*") if path.is_dir())
    for release_root in release_roots:
        src = release_root / "src"
        if src.is_dir():
            return src
    raise RuntimeError(f"unable to locate ver5 delivery src under {delivery_root}")
'''
    new_find = '''def _find_repo_root(start: Path | None = None) -> Path:
    current = (start or Path(__file__)).resolve()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        # ver8: delivery/ + rust_core/
        if (candidate / "rust_core").is_dir() and (candidate / "delivery").is_dir():
            if (candidate / "delivery" / "src").is_dir():
                return candidate
        # legacy ver7 markers
        if (candidate / "rust_core").is_dir() and (candidate / "ver5_delivery_layer").is_dir():
            return candidate
    raise RuntimeError(
        f"unable to locate repo root containing rust_core and delivery from {current}"
    )


def _resolve_ver5_src(repo_root: Path) -> Path:
    # ver8 flat delivery package
    delivery_src = repo_root / "delivery" / "src"
    if delivery_src.is_dir():
        return delivery_src
    # legacy nested release under ver5_delivery_layer
    delivery_root = repo_root / "ver5_delivery_layer"
    release_roots = sorted(
        path for path in delivery_root.glob("chan.py_ver5_release_*") if path.is_dir()
    )
    for release_root in release_roots:
        src = release_root / "src"
        if src.is_dir():
            return src
    raise RuntimeError(f"unable to locate delivery src under {repo_root}")
'''
    if old_find in text:
        text = text.replace(old_find, new_find)
        p.write_text(text, encoding="utf-8", newline="\n")
        print("\n== patched higher_level.py for ver8 paths ==")
    elif "ver5_delivery_layer" in text and 'delivery").is_dir()' not in text:
        # softer patch
        text2 = text
        text2 = text2.replace(
            'if (candidate / "rust_core").is_dir() and (candidate / "ver5_delivery_layer").is_dir():\n            return candidate',
            'if (candidate / "rust_core").is_dir() and (candidate / "delivery").is_dir():\n'
            '            if (candidate / "delivery" / "src").is_dir():\n'
            "                return candidate\n"
            '        if (candidate / "rust_core").is_dir() and (candidate / "ver5_delivery_layer").is_dir():\n'
            "            return candidate",
        )
        if "def _resolve_ver5_src" in text2 and 'repo_root / "delivery" / "src"' not in text2:
            text2 = re.sub(
                r"def _resolve_ver5_src\(repo_root: Path\) -> Path:\n(?:    .*\n)+?(?=\nREPO_ROOT|\ndef )",
                new_find.split("def _resolve_ver5_src")[0]
                + "def _resolve_ver5_src"
                + new_find.split("def _resolve_ver5_src")[1]
                + "\n",
                text2,
                count=1,
            )
        if text2 != text:
            p.write_text(text2, encoding="utf-8", newline="\n")
            print("\n== soft-patched higher_level.py ==")
        else:
            print("\n== WARN: could not auto-patch higher_level.py; check manually ==")
    else:
        print("\n== higher_level path helpers OK ==")


def sync_mql() -> None:
    print("\n== mql ==")
    mql_dst = DESTINATION_DEL / "mql"
    mql_dst.mkdir(parents=True, exist_ok=True)
    for src in SOURCE_DEL.iterdir():
        if src.is_file() and src.suffix.lower() in {".mq5", ".ex5", ".mqh"}:
            status = copy_file(src, mql_dst / src.name, text_transform=src.suffix.lower() != ".ex5")
            if status in {"new", "updated"}:
                print(f"  {status:7} mql/{src.name}")


def run_confirmed_sync() -> None:
    print(f"SOURCE_DEL={SOURCE_DEL}")
    print(f"SOURCE_RUST={SOURCE_RUST}")
    print(f"DESTINATION_DEL={DESTINATION_DEL}")
    print(f"DESTINATION_RUST={DESTINATION_RUST}")

    print("\n== delivery/src ==")
    sync_tree(SOURCE_DEL / "src", DESTINATION_DEL / "src", rel_prefix="delivery/src/")

    print("\n== delivery/tests ==")
    sync_tree(SOURCE_DEL / "tests", DESTINATION_DEL / "tests", rel_prefix="delivery/tests/")
    fix_delivery_tests()

    print("\n== delivery/scripts ==")
    sync_tree(SOURCE_DEL / "scripts", DESTINATION_DEL / "scripts", rel_prefix="delivery/scripts/")
    fix_delivery_mql_scripts()

    print("\n== delivery/config (no *.local.json) ==")
    for src in (SOURCE_DEL / "config").glob("*"):
        if not src.is_file():
            continue
        if src.name.endswith(".local.json"):
            print(f"  skip local {src.name}")
            continue
        status = copy_file(src, DESTINATION_DEL / "config" / src.name)
        if status in {"new", "updated"}:
            print(f"  {status:7} delivery/config/{src.name}")

    sync_mql()

    print("\n== rust_core/src ==")
    sync_tree(SOURCE_RUST / "src", DESTINATION_RUST / "src", rel_prefix="rust_core/src/")
    patch_higher_level()

    print("\n== rust_core/crates ==")
    sync_tree(SOURCE_RUST / "crates", DESTINATION_RUST / "crates", rel_prefix="rust_core/crates/")

    print("\n== rust_core/tests ==")
    sync_tree(SOURCE_RUST / "tests", DESTINATION_RUST / "tests", rel_prefix="rust_core/tests/")

    print("\n== rust_core/scripts ==")
    if (SOURCE_RUST / "scripts").is_dir():
        sync_tree(SOURCE_RUST / "scripts", DESTINATION_RUST / "scripts", rel_prefix="rust_core/scripts/")

    print("\n== rust_core/config (no local) ==")
    for src in (SOURCE_RUST / "config").glob("*"):
        if not src.is_file():
            continue
        if ".local." in src.name and not src.name.endswith(".template.json"):
            # allow templates only; skip machine local
            if not src.name.endswith(".template.json"):
                print(f"  skip local {src.name}")
                continue
        if src.name.endswith(".local.json") and "template" not in src.name:
            print(f"  skip local {src.name}")
            continue
        status = copy_file(src, DESTINATION_RUST / "config" / src.name)
        if status in {"new", "updated"}:
            print(f"  {status:7} rust_core/config/{src.name}")

    # top-level rust files of interest
    for name in ("Cargo.toml", "Cargo.lock", "full_sync.py", "sync_1min.py", "test_sync.py"):
        src = SOURCE_RUST / name
        if src.is_file():
            status = copy_file(src, DESTINATION_RUST / name)
            if status in {"new", "updated"}:
                print(f"  {status:7} rust_core/{name}")

    print("\n== repo tests ==")
    sync_tree(SOURCE / "tests", DESTINATION / "tests", rel_prefix="tests/")

    print("\n== repo tools ==")
    sync_tree(SOURCE / "tools", DESTINATION / "tools", rel_prefix="tools/")

    print("\n== repo docs (skip ver8-authored) ==")
    keep = {"ARCHITECTURE_BOUNDARIES.md", "QUICKSTART.md"}
    for src in (SOURCE / "docs").glob("*"):
        if not src.is_file():
            continue
        if src.name in keep:
            print(f"  keep ver8 {src.name}")
            continue
        status = copy_file(src, DESTINATION / "docs" / src.name)
        if status in {"new", "updated"}:
            print(f"  {status:7} docs/{src.name}")

    # pytest.ini from v7 needs path rewrite — already transform_text
    for name in ("pytest.ini",):
        src = SOURCE / name
        if src.is_file():
            status = copy_file(src, DESTINATION / name)
            # force ver8 pythonpath
            text = (DESTINATION / name).read_text(encoding="utf-8")
            text = re.sub(
                r"pythonpath\s*=\s*\n(?:[ \t]+.+\n)+",
                "pythonpath =\n"
                "    delivery/src\n"
                "    rust_core/src\n"
                "    scripts\n",
                text,
            )
            (DESTINATION / name).write_text(text, encoding="utf-8", newline="\n")
            print(f"  ensured pytest.ini pythonpath ({status})")

    sync_repo_scripts()

    # preserve ver8 README (do not overwrite with tiny ver7 readme)
    print("\n== done (README/CONTRIBUTING/LICENSE left as ver8 public docs) ==")



def _checkout_root() -> Path:
    """Return the checkout containing this script, never a caller default."""

    return Path(__file__).resolve().parents[1]


def _git_worktree_is_clean(checkout: Path) -> bool:
    import subprocess

    result = subprocess.run(
        ["git", "-C", str(checkout), "status", "--porcelain", "--untracked-files=all"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"unable to inspect destination git worktree (exit {result.returncode})"
        )
    return not result.stdout.strip()


def _validate_maintenance_request(
    source: Path, destination: Path, *, checkout_root: Path | None = None
) -> tuple[Path, Path, Path, Path]:
    source = Path(source).expanduser().resolve()
    destination = Path(destination).expanduser().resolve()
    checkout = (checkout_root or _checkout_root()).expanduser().resolve()
    if source == destination:
        raise ValueError("source and destination must be different")
    if destination != checkout:
        raise ValueError("destination must be this script's current checkout")
    if not source.is_dir():
        raise ValueError(f"source directory does not exist: {source}")
    if not destination.is_dir():
        raise ValueError(f"destination directory does not exist: {destination}")
    if not _git_worktree_is_clean(destination):
        raise ValueError("destination git worktree must be clean")
    delivery_candidates = sorted(
        (source / "ver5_delivery_layer").glob("chan.py_ver5_release_*")
    )
    source_delivery = next((path for path in delivery_candidates if path.is_dir()), None)
    if source_delivery is None and (source / "delivery" / "src").is_dir():
        source_delivery = source / "delivery"
    if source_delivery is None:
        raise ValueError("source must contain ver5_delivery_layer release or delivery/src")
    source_rust = source / "rust_core" / "chan-core-2026-final"
    if not (source_rust / "Cargo.toml").is_file():
        source_rust = source / "rust_core"
    if not source_rust.is_dir():
        raise ValueError("source must contain rust_core")
    return source, destination, source_delivery, source_rust


def configure_paths(source: Path, destination: Path, *, checkout_root: Path | None = None) -> None:
    """Install validated runtime paths for the confirmed maintenance pass."""

    global SOURCE, DESTINATION, SOURCE_DEL, SOURCE_RUST, DESTINATION_DEL, DESTINATION_RUST
    SOURCE, DESTINATION, SOURCE_DEL, SOURCE_RUST = _validate_maintenance_request(
        source, destination, checkout_root=checkout_root
    )
    DESTINATION_DEL = DESTINATION / "delivery"
    DESTINATION_RUST = DESTINATION / "rust_core"


def _build_parser():
    import argparse

    parser = argparse.ArgumentParser(
        description="Explicitly supervised V7-to-V8 maintenance migration (dry-run by default)."
    )
    parser.add_argument("--source", required=True, help="source checkout to read")
    parser.add_argument("--destination", required=True, help="this script's current checkout")
    parser.add_argument(
        "--confirm-maintenance",
        action="store_true",
        help="allow writes after all fail-closed checks pass",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        configure_paths(Path(args.source), Path(args.destination))
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"maintenance refused: {exc}")
        return 2
    confirm_maintenance = bool(args.confirm_maintenance)
    if not confirm_maintenance:
        print("dry-run: validation passed; no files written (use --confirm-maintenance to write)")
        return 0
    run_confirmed_sync()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
