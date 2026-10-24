from __future__ import annotations

import json
import multiprocessing
from pathlib import Path
from typing import Any, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "mt5_sync.defaults.json"
DEFAULT_SYMBOLS = (
    "EURUSD",
    "NZDUSD",
    "USDJPY",
    "XAGUSD",
    "XAUUSD",
    "澳大利亞指数",
    "标准普尔500指数",
    "德国40指数",
    "恒生指数",
    "恒生科技指数",
    "日本225指数",
    "美国原油 - 现货.",
    "美铜",
    "纳斯达克100",
    "天然气 - 现货.",
    "中国A50指数 Micro",
    "比特币",
    "以太坊",
)
DEFAULT_BASE_LEVELS = ("1M",)
DEFAULT_START_DATE = "2025-01-01"
DEFAULT_WINDOW_DAYS = 40
DEFAULT_WINDOW_OVERLAP_DAYS = 5
DEFAULT_FETCH_CHUNK_DAYS = 14
DEFAULT_RUN_INTERVAL_SECONDS = 1800
DEFAULT_MAX_DEPTH = 2
DEFAULT_RECENT_L2_SEGMENT_COUNT = 10
DEFAULT_INCREMENTAL_ENABLED = True
DEFAULT_INCREMENTAL_TAIL_L2_SEGMENT_COUNT = 3
DEFAULT_INCREMENTAL_WARMUP_DAYS = 15
DEFAULT_RECURSIVE_REFINEMENT_ENABLED = True
DEFAULT_BSP_RECENT_L2_CASE_COUNT = 5
DEFAULT_SIGNAL_PUSH_ENABLED = True
DEFAULT_SIGNAL_PUSH_CONFIG_PATH = PROJECT_ROOT / "config" / "mt5_signal_push.json"
DEFAULT_EA_SIGNAL_EXPIRE_MINUTES = 30
DEFAULT_OUTPUT_DIR = Path("artifacts") / "mt5_periodic_sync"
DEFAULT_MT5_FILES_DIR = Path("AUTO")
DEFAULT_MAX_WORKERS = min(3, max(1, multiprocessing.cpu_count() - 1))
DEFAULT_MT5_FILE_REPLACE_RETRIES = 30
DEFAULT_MT5_FILE_REPLACE_RETRY_SECONDS = 0.2
DEFAULT_MT5_COPY_REPLACE_RETRIES = 3
DEFAULT_MT5_COPY_REPLACE_RETRY_SECONDS = 0.05

_CONFIG_KEYS = {
    "symbols", "base_levels", "start_date", "end_date", "window_days", "overlap_days", "fetch_chunk_days",
    "max_depth", "recent_l2_segment_count", "incremental_enabled", "incremental_tail_l2_segment_count",
    "incremental_warmup_days", "recursive_refinement_enabled", "max_workers", "output_dir", "mt5_files_dir",
    "l0_input_path", "run_interval_seconds", "signal_push_enabled", "signal_push_config_path",
}


def parse_list_args(values: Sequence[str] | None, *, default: Sequence[str]) -> list[str]:
    if not values:
        return [str(item) for item in default]
    resolved: list[str] = []
    for value in values:
        for part in str(value).split(","):
            text = str(part).strip()
            if text:
                resolved.append(text)
    return resolved or [str(item) for item in default]


def load_mt5_sync_config(path: str | Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"mt5 sync config not found: {config_path}")
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"mt5 sync config must be a JSON object: {config_path}")
    unknown_keys = sorted(set(payload.keys()) - _CONFIG_KEYS)
    if unknown_keys:
        raise RuntimeError(f"unsupported mt5 sync config keys: {', '.join(unknown_keys)}")
    payload.setdefault("config_path", str(config_path))
    return payload


