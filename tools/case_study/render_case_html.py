from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from _paths import add_project_paths

add_project_paths()

import json
from pathlib import Path

from chan_recursive_engine.reporting.l0_l1_overlay_html import render_l0_l1_l2_overlay_html


ROOT = Path(__file__).resolve().parent
ARTIFACTS = ROOT / "artifacts_hk_session_relaxed"


def load_json(name: str):
    return json.loads((ARTIFACTS / name).read_text(encoding="utf-8"))


def main() -> None:
    for prefix, title in [
        ("version5", "Tencent 0700.HK - Version 5 Full Flow"),
        ("rust", "Tencent 0700.HK - Rust L0 + Version 5 L1/L2"),
    ]:
        l0 = load_json(f"{prefix}_L0.json")
        l1 = load_json(f"{prefix}_L1.json")
        l2 = load_json(f"{prefix}_L2.json")
        html = render_l0_l1_l2_overlay_html(
            l0_segments=list(l0["data"]["segments"]),
            l1_segments=list(l1["final_l1_segments"]),
            l2_segments=list(l2["final_l2_segments"]),
            title=title,
            subtitle="1M base data, L0-L2 overlay, relaxed BSP profile",
        )
        (ARTIFACTS / f"{prefix}_l0_l1_l2_overlay.html").write_text(html, encoding="utf-8")


if __name__ == "__main__":
    main()
