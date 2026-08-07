"""Fix residual path depth / mql location issues after layout migration."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    tests = ROOT / "delivery" / "tests"
    for p in tests.glob("*.py"):
        t = p.read_text(encoding="utf-8")
        nt = t.replace(
            "Path(__file__).resolve().parents[3]",
            "Path(__file__).resolve().parents[2]",
        )
        if nt != t:
            p.write_text(nt, encoding="utf-8", newline="\n")
            print("parents depth:", p.name)

    p = tests / "test_same_level_sidepath_contracts.py"
    t = p.read_text(encoding="utf-8")
    nt = re.sub(r"\s*/\s*[\"']chan-core-2026-final[\"']", "", t)
    if nt != t:
        p.write_text(nt, encoding="utf-8", newline="\n")
        print("removed nested rust path from sidepath contracts test")

    p = tests / "test_sidepath_mt5_indicator.py"
    t = p.read_text(encoding="utf-8")
    if 'parents[1] / "mql"' not in t and "parents[1] / 'mql'" not in t:
        nt = t.replace(
            "ROOT = Path(__file__).resolve().parents[1]",
            'ROOT = Path(__file__).resolve().parents[1] / "mql"',
        )
        p.write_text(nt, encoding="utf-8", newline="\n")
        print("mq5 indicator test root -> mql/")

    # periodic integration may still look for mq5 at release root
    p = tests / "test_sidepath_periodic_integration.py"
    t = p.read_text(encoding="utf-8")
    if "release_root" in t and "mql" not in t:
        nt = t.replace(
            "release_root = Path(__file__).resolve().parents[1]",
            'release_root = Path(__file__).resolve().parents[1] / "mql"',
        )
        if nt != t:
            p.write_text(nt, encoding="utf-8", newline="\n")
            print("periodic integration release_root -> mql/")

    for rel in (
        "delivery/scripts/install_chan_ea.py",
        "delivery/scripts/setup_new_machine.py",
        "delivery/scripts/compile_mt5_artifacts.py",
    ):
        p = ROOT / rel
        if not p.is_file():
            print("missing", rel)
            continue
        t = p.read_text(encoding="utf-8")
        nt = t
        if "MQL_DIR" not in nt and "ROOT = Path(__file__).resolve().parents[1]" in nt:
            nt = nt.replace(
                "ROOT = Path(__file__).resolve().parents[1]",
                'ROOT = Path(__file__).resolve().parents[1]\nMQL_DIR = ROOT / "mql"',
                1,
            )
        nt = re.sub(
            r"ROOT\s*/\s*([\"'])((?:Chan|Draw)[^\"']+\.(?:mq5|ex5|mqh))\1",
            r"MQL_DIR / \1\2\1",
            nt,
        )
        # bare name lists that join with ROOT later
        if nt != t:
            p.write_text(nt, encoding="utf-8", newline="\n")
            print("mql paths:", rel)
        else:
            print("no change:", rel)

    p = ROOT / "rust_core" / "tests" / "test_bsp_event_bundle.py"
    t = p.read_text(encoding="utf-8")
    nt = re.sub(
        r"ver5_src\s*=\s*next\(\(repo_root\s*/\s*[\"']ver5_delivery_layer[\"']\)"
        r"\.glob\([\"']chan\.py_ver5_release_\*/src[\"']\)\)",
        'ver5_src = repo_root / "delivery" / "src"',
        t,
    )
    if nt != t:
        p.write_text(nt, encoding="utf-8", newline="\n")
        print("fixed test_bsp_event_bundle")
    elif "ver5_delivery_layer" in t:
        print("WARN still ver5_delivery_layer in test_bsp_event_bundle")
        for i, line in enumerate(t.splitlines(), 1):
            if "ver5_delivery" in line or "chan.py_ver5" in line:
                print(i, line)

    # Clean messy duplicate imports in audit scripts after normalize
    for py in (ROOT / "scripts").rglob("*.py"):
        if py.name.startswith("_"):
            continue
        t = py.read_text(encoding="utf-8")
        # remove obsolete local ROOT = parents[1] immediately before _paths REPO_ROOT import
        nt = re.sub(
            r"^ROOT = Path\(__file__\)\.resolve\(\)\.parents\[1\]\n"
            r"(from _paths import VER5_SRC as ENGINE, REPO_ROOT as ROOT, add_project_paths)",
            r"\1",
            t,
            flags=re.M,
        )
        nt = re.sub(
            r"^REPO_ROOT = Path\(__file__\)\.resolve\(\)\.parents\[1\]\n"
            r"(from _paths import RUST_CORE_ROOT as CORE_ROOT, REPO_ROOT, add_project_paths)",
            r"\1",
            nt,
            flags=re.M,
        )
        # collapse double add_project_paths import blocks
        nt = re.sub(
            r"(from _paths import RUST_CORE_ROOT as CORE_ROOT, REPO_ROOT, add_project_paths  # noqa: E402\n"
            r"add_project_paths\(\)\n)"
            r"from _paths import VER5_SRC, REPO_ROOT, add_project_paths  # noqa: E402\n"
            r"add_project_paths\(\)\n",
            r"from _paths import RUST_CORE_ROOT as CORE_ROOT, VER5_SRC, REPO_ROOT, add_project_paths  # noqa: E402\n"
            r"add_project_paths()\n",
            nt,
        )
        if nt != t:
            py.write_text(nt, encoding="utf-8", newline="\n")
            print("cleaned imports:", py.relative_to(ROOT))

    print("DONE fix")


if __name__ == "__main__":
    main()
