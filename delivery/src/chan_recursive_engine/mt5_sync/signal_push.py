from __future__ import annotations

import traceback
from pathlib import Path
from typing import Any

from ..notify.mt5_signal_push import load_mt5_signal_push_config, push_mt5_signals_from_manifest
from .files import write_json_atomic


def apply_signal_push_to_cycle_manifest(
    *,
    manifest: dict[str, Any],
    enabled: bool,
    config_path: str | Path,
) -> dict[str, Any]:
    if not enabled:
        result = {"enabled": False, "sent": False, "reason": "disabled"}
    else:
        try:
            config = load_mt5_signal_push_config(config_path)
            result = push_mt5_signals_from_manifest(manifest=manifest, config=config)
        except Exception as exc:
            result = {
                "enabled": True,
                "sent": False,
                "reason": str(exc),
                "traceback": traceback.format_exc(),
            }
    manifest["signal_push"] = result
    for key in ("manifest_path", "latest_manifest_path"):
        path_text = str(manifest.get(key) or "")
        if path_text:
            write_json_atomic(Path(path_text), manifest, ensure_ascii=False, indent=2)
    return result
