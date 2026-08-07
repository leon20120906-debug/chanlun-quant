from __future__ import annotations

import sys
from pathlib import Path as _PathForBootstrap

# Ensure scripts/ is on sys.path so ``import _paths`` works from domain subdirs.
_SCRIPTS_DIR = _PathForBootstrap(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))


"""Standalone, observe-only causal prefix CLI; never sends Telegram."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths  # noqa: E402
add_project_paths()
from a_share_scanner.causal import CausalObserver  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Observe verified closed-5M prefixes without publishing")
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--clock", type=Path, required=True)
    parser.add_argument("--state-root", type=Path, default=Path("var/a_share/state/causal"))
    parser.add_argument("--strategy-fingerprint", default="")
    # The online causal capability is intentionally disabled in production;
    # accepting an enable switch here would create a second, unreviewed
    # publication path.
    parser.add_argument("--enable", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.enable:
        parser.error("--enable is permanently disabled; observe-only mode cannot publish")
    bundle = json.loads(args.bundle.read_text(encoding="utf-8"))
    clock = json.loads(args.clock.read_text(encoding="utf-8"))
    observer = CausalObserver(symbol=args.symbol, state_root=args.state_root, strategy=args.strategy_fingerprint or None, enabled=False)
    result = observer.observe(event_bundle=bundle, clock=clock)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("publishable") is True else 2


if __name__ == "__main__":
    raise SystemExit(main())
