from __future__ import annotations

"""Backward-compatible console-script wrapper for the MT5 sync package.

The implementation lives under ``chan_recursive_engine.mt5_sync`` so the CLI
entrypoint no longer owns data fetching, analysis, export, and cycle logic.
This module deliberately re-exports legacy private helper names because local
smoke tests and downstream scripts imported them during the transition.
"""

from ..mt5_sync import cli as _impl

globals().update({name: getattr(_impl, name) for name in dir(_impl) if not name.startswith("__")})


if __name__ == "__main__":
    raise SystemExit(_impl.main())
