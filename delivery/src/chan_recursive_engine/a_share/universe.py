from __future__ import annotations

import csv
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping

from .models import StockMeta


SH_PREFIXES = ("600", "601", "603", "605", "688")
SZ_PREFIXES = ("000", "001", "002", "003", "300", "301", "302")


def normalize_cn_symbol(value: Any) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return ""
    if "." in text:
        prefix, code = text.split(".", 1)
        digits = "".join(ch for ch in code if ch.isdigit())
        if prefix == "sh" and len(digits) == 6 and digits.startswith(SH_PREFIXES):
            return f"{prefix}.{digits}"
        if prefix == "sz" and len(digits) == 6 and digits.startswith(SZ_PREFIXES):
            return f"{prefix}.{digits}"
        return ""
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) != 6:
        return ""
    if digits.startswith(SH_PREFIXES):
        return f"sh.{digits}"
    if digits.startswith(SZ_PREFIXES):
        return f"sz.{digits}"
    return ""


def is_sh_sz_stock_symbol(value: Any) -> bool:
    return bool(normalize_cn_symbol(value))


def infer_exchange(symbol: str) -> str:
    normalized = normalize_cn_symbol(symbol)
    if normalized.startswith("sh."):
        return "SH"
    if normalized.startswith("sz."):
        return "SZ"
    return ""


def infer_board(symbol: str) -> str:
    normalized = normalize_cn_symbol(symbol)
    code = normalized.split(".", 1)[1] if "." in normalized else ""
    if code.startswith("688"):
        return "科创板"
    if code.startswith(("300", "301", "302")):
        return "创业板"
    if code.startswith(("002", "003")):
        return "深市中小盘"
    if code.startswith(("600", "601", "603", "605")):
        return "沪市主板"
    if code.startswith(("000", "001")):
        return "深市主板"
    return ""


def is_tradeable_name(name: str) -> bool:
    text = str(name or "").strip().upper()
    if not text:
        return True
    blocked_tokens = ("ST", "退", "退市", "PT")
    return all(token not in text for token in blocked_tokens)


def normalize_stock_meta(raw: Mapping[str, Any] | StockMeta) -> StockMeta | None:
    meta = raw if isinstance(raw, StockMeta) else StockMeta.from_mapping(raw)
    symbol = normalize_cn_symbol(meta.symbol)
    if not symbol:
        return None
    if not is_tradeable_name(meta.name):
        return None
    return StockMeta(
        symbol=symbol,
        name=meta.name,
        exchange=meta.exchange or infer_exchange(symbol),
        board=meta.board or infer_board(symbol),
        listed_date=meta.listed_date,
        industry=meta.industry,
        market_cap=meta.market_cap,
        avg_turnover_20d=meta.avg_turnover_20d,
    )


def normalize_universe(items: Iterable[Mapping[str, Any] | StockMeta]) -> list[StockMeta]:
    by_symbol: dict[str, StockMeta] = {}
    for item in items:
        meta = normalize_stock_meta(item)
        if meta is None:
            continue
        by_symbol[meta.symbol] = meta
    return [by_symbol[symbol] for symbol in sorted(by_symbol)]


def load_universe_csv(path: str | Path) -> list[StockMeta]:
    file_path = Path(path)
    with file_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return normalize_universe(reader)


def dump_universe_csv(items: Iterable[StockMeta], path: str | Path) -> Path:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    rows = [item.to_dict() for item in normalize_universe(items)]
    fieldnames = [
        "symbol",
        "name",
        "exchange",
        "board",
        "listed_date",
        "industry",
        "market_cap",
        "avg_turnover_20d",
    ]
    with file_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return file_path


def _tdx_security_pages(market_id: int, *, page_size: int = 1000, max_pages: int = 80) -> list[dict[str, Any]]:
    from chan_recursive_engine.io.data_sources import _connect_tdx_hq  # type: ignore

    api = _connect_tdx_hq(max_retry=2)
    try:
        rows: list[dict[str, Any]] = []
        total_count = 0
        try:
            total_count = int(api.get_security_count(market_id) or 0)
        except Exception:
            total_count = 0
        resolved_pages = max_pages
        if total_count > 0:
            resolved_pages = min(max_pages, (total_count + page_size - 1) // page_size)
        empty_pages = 0
        for page in range(resolved_pages):
            start = page * page_size
            page_rows = api.get_security_list(market_id, start) or []
            if not page_rows:
                empty_pages += 1
                if empty_pages >= 5 and start >= total_count:
                    break
                continue
            empty_pages = 0
            rows.extend(dict(item) for item in page_rows)
            if len(page_rows) < page_size and start >= total_count:
                break
        return rows
    finally:
        try:
            api.disconnect()
        except Exception:
            pass


def fetch_tdx_sh_sz_universe() -> list[StockMeta]:
    rows: list[dict[str, Any]] = []
    for market_id, prefix in ((1, "sh"), (0, "sz")):
        for raw in _tdx_security_pages(market_id):
            code = str(raw.get("code") or "")
            symbol = normalize_cn_symbol(f"{prefix}.{code}")
            if not symbol:
                continue
            name = re.sub(r"\s+", "", str(raw.get("name") or ""))
            rows.append(
                {
                    "symbol": symbol,
                    "name": name,
                    "exchange": infer_exchange(symbol),
                    "board": infer_board(symbol),
                }
            )
    return normalize_universe(rows)


def fetch_baostock_sh_sz_universe(*, day: str = "", fallback_days: int = 10) -> list[StockMeta]:
    try:
        import baostock as bs
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"baostock import failed: {exc}") from exc

    day_text = str(day or "").strip()
    candidate_days: list[str] = []
    if day_text:
        start_day = datetime.strptime(day_text, "%Y-%m-%d")
    else:
        start_day = datetime.now()
    for offset in range(max(1, int(fallback_days))):
        candidate_days.append((start_day - timedelta(days=offset)).strftime("%Y-%m-%d"))

    login_info = bs.login()
    try:
        if getattr(login_info, "error_code", "0") != "0":
            raise RuntimeError(f"baostock login failed: {login_info.error_msg}")
        last_error = ""
        for query_day in candidate_days:
            rows: list[dict[str, Any]] = []
            rs = bs.query_all_stock(day=query_day)
            if rs.error_code != "0":
                last_error = str(rs.error_msg)
                continue
            fields = list(getattr(rs, "fields", []) or ["code", "tradeStatus", "code_name"])
            while rs.error_code == "0" and rs.next():
                raw = dict(zip(fields, rs.get_row_data()))
                if str(raw.get("tradeStatus") or "1") != "1":
                    continue
                symbol = normalize_cn_symbol(raw.get("code"))
                if not symbol:
                    continue
                rows.append(
                    {
                        "symbol": symbol,
                        "name": str(raw.get("code_name") or ""),
                        "exchange": infer_exchange(symbol),
                        "board": infer_board(symbol),
                    }
                )
            normalized = normalize_universe(rows)
            if normalized:
                return normalized
        raise RuntimeError(last_error or "baostock universe returned empty result")
    finally:
        try:
            bs.logout()
        except Exception:
            pass


def fetch_sh_sz_universe(*, day: str = "") -> list[StockMeta]:
    try:
        rows = fetch_baostock_sh_sz_universe(day=day)
        if rows:
            return rows
    except Exception:
        pass
    return fetch_tdx_sh_sz_universe()
