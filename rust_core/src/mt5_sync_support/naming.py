from __future__ import annotations

_LEVEL_TOKEN_MAP = {
    "1M": "KL_TYPE_K_1M",
    "5M": "KL_TYPE_K_5M",
    "15M": "KL_TYPE_K_15M",
    "30M": "KL_TYPE_K_30M",
    "60M": "KL_TYPE_K_60M",
    "1H": "KL_TYPE_K_60M",
    "4H": "KL_TYPE_K_4H",
    "1D": "KL_TYPE_K_DAY",
}

def safe_filename_token(value: str) -> str:
    text = str(value or "").strip()
    for ch in (" ", "'", "/", "\\", ":"):
        text = text.replace(ch, "_")
    return text.replace(".", "_")

def legacy_level_token(base_level: str) -> str:
    key = str(base_level or "").strip().upper()
    if key not in _LEVEL_TOKEN_MAP:
        supported = ", ".join(sorted(_LEVEL_TOKEN_MAP.keys()))
        raise ValueError(f"unsupported base level for MT5 file naming: {base_level}; supported={supported}")
    return _LEVEL_TOKEN_MAP[key]

def build_symbol_level_stub(symbol: str, base_level: str) -> str:
    return f"{safe_filename_token(symbol)}_{legacy_level_token(base_level)}"

def _build_raw_stub(symbol: str, base_level: str) -> str:
    """Old raw stub format: EURUSD_1M"""
    return f"{symbol}_{base_level}"
