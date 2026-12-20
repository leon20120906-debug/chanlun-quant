# Contributing

## Upstream

Core Chan structure concepts and much of the early engine design come from **[Vespa314/chan.py](https://github.com/Vespa314/chan.py)**. Keep that attribution visible in docs when you refactor `chan_core` or related modules. Do not remove LICENSE/attribution notices that belong to upstream code paths.

## Rules of the road

1. **Do not rename** Python packages `chan_recursive_engine` / `mt5_sync_*` for cosmetic reasons.
2. **Do not hardcode** machine paths. Use `scripts/_paths.py`.
3. **Never commit** `*.local.json`, tokens, or MT5 terminal paths.
4. Prefer new entrypoints under `scripts/<domain>/`.
5. High-risk rule changes need golden tests under `delivery/tests/`.

## Git workflow

See [Git 操作与回退](docs/GIT.md) for clone, review, branch conventions and safe upgrades. Keep the V71 MT5 profile and the V70 default profile distinct.

## Dev setup

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_clone.ps1 -Dev
.\.venv\Scripts\python.exe scripts\verify_clone.py --require-tracked
```

## Layout

See `docs/ARCHITECTURE_BOUNDARIES.md`.
