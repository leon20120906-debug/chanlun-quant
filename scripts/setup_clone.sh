#!/usr/bin/env bash
# Python/Rust bootstrap for Linux/macOS. The complete MT5 path requires Windows.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
BUILD_RUST=0; DEV=0; SKIP_PIP=0
for arg in "$@"; do
  case "$arg" in
    --build-rust) BUILD_RUST=1 ;; --dev) DEV=1 ;; --skip-pip) SKIP_PIP=1 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done
python3 -c 'import struct,sys; assert sys.version_info >= (3,11) and struct.calcsize("P") == 8, "Python 3.11+ 64-bit required"'
mkdir -p var output artifacts var/a_share/cache var/a_share/state var/a_share/runtime delivery/data/a_share/kline_cache
copy_template() { [[ -f "$2" ]] || cp "$1" "$2"; }
copy_template rust_core/config/mt5_sync.local.template.json rust_core/config/mt5_sync.local.json
copy_template rust_core/config/a_share_production.local.template.json rust_core/config/a_share_production.local.json
copy_template config/telegram.local.template.json config/telegram.local.json
if [[ "$SKIP_PIP" -eq 0 ]]; then
  [[ -x .venv/bin/python ]] || python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  if [[ "$DEV" -eq 1 ]]; then .venv/bin/python -m pip install -e './delivery[dev]'; else .venv/bin/python -m pip install -e ./delivery; fi
fi
PYTHON=.venv/bin/python; [[ -x "$PYTHON" ]] || PYTHON=python3
if [[ "$BUILD_RUST" -eq 1 ]]; then
  cargo build --manifest-path rust_core/Cargo.toml -p chan-core-tools --bins --release --locked --target-dir rust_core/target
fi
"$PYTHON" scripts/verify_clone.py
echo 'V71 R4F algorithm bootstrap complete. MT5 synchronization is Windows-only and was not started.'
