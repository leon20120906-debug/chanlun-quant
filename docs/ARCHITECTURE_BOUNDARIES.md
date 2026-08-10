# chan.py_ver8 architecture boundaries

## Upstream acknowledgment

The classical Chan structure layer (K-line combine / Bi / Seg / ZS-style centers and related models under `delivery/src/chan_recursive_engine/chan_core/`) is **based on** the open-source project **[chan.py](https://github.com/Vespa314/chan.py)** by [Vespa314](https://github.com/Vespa314).

This repository adds recursive L0→L4 same-level engines, Rust acceleration, MT5/A-share delivery, and operational tooling. Please credit and license-respect the upstream project when redistributing.

## Current ownership

This workspace is the flat V8 monorepo. The V7 migration package is historical input only; it is not discovered or imported by production code.

- `delivery/`: Python delivery layer. Owns the complete deliverable path: the `chan_recursive_engine.production_api` L0→L4 public facade, MT5 JSON contracts, recursive sidepath rules, signals, notification/deployment scripts, MQL/EA under `delivery/mql/`, and machine setup material.
- `rust_core/`: Rust core workspace (flattened from former `chan-core-2026-final`). Owns high-performance Chan structure computation, MT5 sync engine Python facade (`src/mt5_sync_engine.py`), A-share scanner bridge, and BSP experiments.
- `scripts/`: repo-level orchestration entrypoints. Domain folders:
  - `scripts/sidepath/` — L0→L4 sidepath jobs, validators, smoke
  - `scripts/audit/` — analysis / HTML review / golden audits
  - `scripts/a_share/` — A-share production tasks
  - `scripts/mt5/` — MT5 smoke helpers
  - Top-level `scripts/*.py` are **import-compatible shims** to the domain folders (keep old CLI paths working).
- `tools/`: case-study and one-off analysis utilities.
- `tests/`: repo-level integration/smoke tests; package-specific tests remain under `delivery/tests/` and `rust_core/tests/`.
- `var/`, `output/`, `artifacts/`: generated state, not source architecture.
- `archive/`: migration notes, legacy `pychan`, one-shot migrate tools — not on the production import path.

## Path resolution

- Single source of truth: `scripts/_paths.py` (flat V8 markers only).
- Markers for repo root: `delivery/src` + `rust_core`
- Do **not** hardcode nested legacy release folders, timestamped release folders, or former Rust checkout names
- Do not hardcode `D:\trading\chan.py_verN`

## L0 to L4 recursive analysis boundary

- Stable production entry: `chan_recursive_engine.production_api` (L0→L4 bundle construction, validation, publication, and MT5 profile contracts). `chan_recursive_engine.pipeline.same_level_recursive.classify_l0_to_l4` remains a compatibility-level algorithm API, not a production import target.
- Supported range is intentionally capped at L4; L5+ is outside the project contract.
- `l0_movement_classifier.py` remains the compatibility rule owner.
- Production side-path orchestration lives in `same_level_sidepath_job.py`.
- The periodic MT5 scheduler invokes the side-path behind `higher_level_engine` modes (`legacy` / `shadow` / `sidepath`); delivery entrypoints delegate to the Rust-core runner.

## Entry-point rules

- Do not add new Python entrypoints at the workspace root. Put them under `scripts/<domain>/`.
- Prefer importing `scripts._paths` (or adding `scripts` to `sys.path` then `import _paths`) over reinventing path discovery.
- MQL sources live only under `delivery/mql/`.

## Package names (stable)

- Python package: `chan_recursive_engine` (under `delivery/src/`)
- Rust Python bridge modules on `rust_core/src/`: `mt5_sync_engine`, `mt5_sync_support`, `a_share_scanner`, `chan_bsp`
- Do not rename these packages for folder aesthetics — that breaks editable installs and cross-layer imports.

## Rust GNU toolchain verification

This workspace uses the `x86_64-pc-windows-gnu` Rust toolchain when configured. Workspace Cargo config: `rust_core/.cargo/config.toml`.

```powershell
cargo test --manifest-path rust_core\Cargo.toml --workspace --no-run
cargo test --manifest-path rust_core\Cargo.toml --workspace
```

## MT5 smoke verification

```powershell
cargo build --manifest-path rust_core\Cargo.toml --workspace --bins
python scripts\mt5\smoke_sync_once.py --symbol EURUSD --base-level 1M --days 3
```

## pytest

`pytest.ini` sets:

```text
pythonpath =
    delivery/src
    rust_core/src
    scripts
```

This keeps the local packages ahead of any globally editable install.

## Stage E note (package-internal)

No mass rename of `chan_recursive_engine` subpackages was performed. Further internal splits must keep facade modules and golden tests (see historical notes under `docs/` and package tests under `delivery/tests/`).
