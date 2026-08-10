#!/usr/bin/env bash
# Bootstrap a fresh clone (Linux/macOS). MT5 features remain Windows-oriented.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
echo "==> repo: $ROOT"

mkdir -p var output artifacts \
  var/a_share/cache var/a_share/state var/a_share/runtime \
  delivery/data/a_share/kline_cache

copy_tpl() {
  local src="$1" dst="$2"
  if [[ -f "$dst" ]]; then
    echo "    keep existing $dst"
    return
  fi
  if [[ -f "$src" ]]; then
    cp "$src" "$dst"
    echo "    created $dst"
  fi
}

echo "==> local config templates"
copy_tpl rust_core/config/mt5_sync.local.template.json rust_core/config/mt5_sync.local.json
# delivery/config/mt5_sync.local.json is manual/legacy-only; do not generate it.
copy_tpl rust_core/config/a_share_production.local.template.json rust_core/config/a_share_production.local.json
copy_tpl config/telegram.local.template.json config/telegram.local.json

echo "==> create/use .venv and install dependencies"
VENV_ROOT="$ROOT/.venv"
VENV_PYTHON="$VENV_ROOT/bin/python"
if [[ ! -x "$VENV_PYTHON" ]]; then
  python3 -m venv "$VENV_ROOT"
fi
if [[ ! -x "$VENV_PYTHON" ]]; then
  echo "Unable to create V8 virtualenv: $VENV_PYTHON" >&2
  exit 1
fi
"$VENV_PYTHON" -m pip install --upgrade pip
"$VENV_PYTHON" -m pip install -r requirements.txt

export PYTHONPATH="$ROOT/delivery/src:$ROOT/rust_core/src:$ROOT/scripts${PYTHONPATH:+:$PYTHONPATH}"
"$VENV_PYTHON" - <<'PY'
from _paths import REPO_ROOT, add_project_paths
add_project_paths()
import chan_recursive_engine
print("OK", REPO_ROOT)
PY

if [[ "${1:-}" == "--build-rust" ]]; then
  cargo build --manifest-path rust_core/Cargo.toml --workspace --bins --release
fi

echo "Bootstrap complete. See README.md / docs/QUICKSTART.md"
