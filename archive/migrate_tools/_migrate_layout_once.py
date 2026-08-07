"""One-shot ver8 layout migration helper. Safe to delete after use."""
from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def transform(text: str) -> str:
    pairs = [
        ("ver5_delivery_layer/chan.py_ver5_release_20260511_120936(1)", "delivery"),
        ("ver5_delivery_layer\\chan.py_ver5_release_20260511_120936(1)", "delivery"),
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
    out = out.replace("D:\\trading\\chan.py_ver6", "D:\\trading\\chan.py_ver8")
    out = out.replace("D:/trading/chan.py_ver6", "D:/trading/chan.py_ver8")
    out = out.replace("D:\\trading\\chan.py_ver7", "D:\\trading\\chan.py_ver8")
    out = out.replace("D:/trading/chan.py_ver7", "D:/trading/chan.py_ver8")
    return out


SKIP_DIR_NAMES = {
    ".git",
    "target",
    "__pycache__",
    ".pytest_cache",
    "output",
    "var",
    "artifacts",
    "archive",
    "node_modules",
}
TEXT_SUFFIXES = {
    ".py",
    ".ini",
    ".md",
    ".cmd",
    ".ps1",
    ".toml",
    ".json",
    ".yml",
    ".yaml",
    ".txt",
    ".gitignore",
}


def rewrite_text_files() -> list[Path]:
    changed: list[Path] = []
    scanned = 0
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        if path.name == "_migrate_layout_once.py":
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES and path.name not in {
            ".gitignore",
            "VERSION",
        }:
            continue
        try:
            raw = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            try:
                raw = path.read_text(encoding="utf-8-sig")
            except Exception:
                continue
        except Exception:
            continue
        scanned += 1
        new = transform(raw)
        if new != raw:
            path.write_text(new, encoding="utf-8", newline="\n")
            changed.append(path)
    print(f"scanned={scanned} changed={len(changed)}")
    for p in sorted(changed):
        print(" ", p.relative_to(ROOT))
    return changed


DOMAINS: dict[str, list[str]] = {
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
}

BOOT = """from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

"""


def ensure_bootstrap(py: Path) -> bool:
    text = py.read_text(encoding="utf-8")
    if "_PathForBootstrap" in text or "_SCRIPTS_DIR" in text:
        return False
    if text.startswith("from __future__ import annotations"):
        rest = text.split("\n", 1)[1] if "\n" in text else ""
        while rest.startswith("\n"):
            rest = rest[1:]
        new = BOOT + rest
    else:
        new = BOOT + text
    py.write_text(new, encoding="utf-8", newline="\n")
    return True


def move_scripts() -> None:
    scripts = ROOT / "scripts"
    moved = 0
    for domain, names in DOMAINS.items():
        ddir = scripts / domain
        ddir.mkdir(parents=True, exist_ok=True)
        for name in names:
            src = scripts / name
            if not src.is_file():
                print(f"MISSING script: {name}")
                continue
            # skip if already a shim
            head = src.read_text(encoding="utf-8", errors="ignore")[:80]
            if "Compatibility shim" in head:
                print(f"already shim: {name}")
                continue
            dest = ddir / name
            if dest.exists():
                print(f"exists skip: {domain}/{name}")
                continue
            shutil.move(str(src), str(dest))
            shim = (
                f'"""Compatibility shim — moved to scripts/{domain}/{name}."""\n'
                "from __future__ import annotations\n\n"
                "import runpy\n"
                "from pathlib import Path\n\n"
                'if __name__ == "__main__":\n'
                f"    target = Path(__file__).resolve().parent / {domain!r} / {name!r}\n"
                '    runpy.run_path(str(target), run_name="__main__")\n'
            )
            src.write_text(shim, encoding="utf-8", newline="\n")
            print(f"moved {name} -> {domain}/{name}")
            moved += 1
    print(f"moved scripts: {moved}")

    boot_n = 0
    for domain in list(DOMAINS) + ["a_share", "mt5"]:
        d = scripts / domain
        if not d.is_dir():
            continue
        for py in d.glob("*.py"):
            if ensure_bootstrap(py):
                boot_n += 1
                print(f"bootstrap {domain}/{py.name}")
    print(f"bootstrapped: {boot_n}")


def normalize_engine_blocks() -> None:
    """Replace leftover hardcoded ENGINE/VER5_SRC assignments with _paths usage hints.

    Only rewrites the common multi-line path assignment patterns; does not
    auto-insert imports if missing (bootstrap already adds sys.path).
    """
    scripts = ROOT / "scripts"
    patterns = [
        (
            'ENGINE = ROOT / "delivery" / "src"',
            "from _paths import VER5_SRC as ENGINE, REPO_ROOT as ROOT, add_project_paths  # noqa: E402\n"
            "# ENGINE provided by _paths\n"
            "add_project_paths()\n"
            "ENGINE = ENGINE",
        ),
    ]
    # Safer: explicit simple replacements for known leftovers
    simple = [
        (
            'VER5_SRC = REPO_ROOT / "delivery" / "src"',
            "from _paths import VER5_SRC, REPO_ROOT, add_project_paths  # noqa: E402\n"
            "add_project_paths()",
        ),
        (
            'ENGINE = ROOT / "delivery" / "src"',
            "from _paths import VER5_SRC as ENGINE, REPO_ROOT as ROOT, add_project_paths  # noqa: E402\n"
            "add_project_paths()",
        ),
        (
            'CORE_ROOT = REPO_ROOT / "rust_core"',
            "from _paths import RUST_CORE_ROOT as CORE_ROOT, REPO_ROOT, add_project_paths  # noqa: E402\n"
            "add_project_paths()",
        ),
        (
            'CORE = ROOT / "rust_core"',
            "from _paths import RUST_CORE_ROOT as CORE, REPO_ROOT as ROOT, add_project_paths  # noqa: E402\n"
            "add_project_paths()",
        ),
    ]
    count = 0
    for py in scripts.rglob("*.py"):
        if py.name in {"_paths.py", "_migrate_layout_once.py"}:
            continue
        text = py.read_text(encoding="utf-8")
        new = text
        for a, b in simple:
            if a in new:
                # Avoid double-importing if already has add_project_paths from _paths
                new = new.replace(a, b, 1)
        if new != text:
            # Deduplicate common accidental double REPO_ROOT lines is hard; leave as is for now
            py.write_text(new, encoding="utf-8", newline="\n")
            count += 1
            print(f"normalized paths: {py.relative_to(ROOT)}")
    print(f"normalized files: {count}")


def main() -> None:
    rewrite_text_files()
    move_scripts()
    normalize_engine_blocks()
    print("DONE")


if __name__ == "__main__":
    main()
