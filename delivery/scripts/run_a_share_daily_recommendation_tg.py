from __future__ import annotations

import argparse
import html
import json
import sys
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from chan_recursive_engine.a_share.batch_runner import run_daily_scan  # noqa: E402
from chan_recursive_engine.a_share.cli import load_config  # noqa: E402
from chan_recursive_engine.a_share.report import write_daily_reports  # noqa: E402
from chan_recursive_engine.a_share.universe import dump_universe_csv, fetch_tdx_sh_sz_universe, load_universe_csv  # noqa: E402
from chan_recursive_engine.notify.telegram import TelegramClient, load_telegram_config  # noqa: E402

DEFAULT_CONFIG = ROOT / "config" / "a_share_daily_recommendation.json"
DEFAULT_UNIVERSE = ROOT / "config" / "a_share_full_universe.csv"
DEFAULT_LOG_DIR = ROOT / "output" / "a_share_daily_tg_logs"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="run-a-share-daily-recommendation-tg")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--universe-csv", type=Path, default=DEFAULT_UNIVERSE)
    parser.add_argument("--telegram-config", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--no-send", action="store_true")
    parser.add_argument("--refresh-universe", action="store_true")
    return parser.parse_args()


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _load_or_refresh_universe(path: Path, *, refresh: bool) -> list[Any]:
    if path.exists() and not refresh:
        return load_universe_csv(path)
    rows = fetch_tdx_sh_sz_universe()
    dump_universe_csv(rows, path)
    return rows


def _candidate_bucket(candidate: Mapping[str, Any]) -> str:
    bucket = str(candidate.get("signal_bucket") or "").strip().lower()
    if bucket in {"enter", "watch"}:
        return bucket
    return "enter" if str(candidate.get("entry_action") or "") == "enter" else "watch"


def _candidate_status_label(candidate: Mapping[str, Any]) -> str:
    bucket = _candidate_bucket(candidate)
    if bucket == "enter":
        return "进"
    if bucket == "watch":
        return "备"
    return str(candidate.get("entry_label") or candidate.get("entry_action") or "").strip()


def _format_candidate_line(idx: int, candidate: Mapping[str, Any]) -> str:
    symbol = html.escape(str(candidate.get("symbol") or ""))
    name = html.escape(str(candidate.get("name") or ""))
    label = html.escape(str(candidate.get("buy_label") or candidate.get("buy_type") or ""))
    status = html.escape(_candidate_status_label(candidate))
    return f"{idx}. <b>{name}</b> {symbol}｜买点：{label}｜状态：{status}"


def build_telegram_message(
    *,
    trade_date: str,
    summary: Mapping[str, Any],
    candidates: Sequence[Mapping[str, Any]],
    max_enter_items: int = 20,
    max_watch_items: int = 30,
) -> str:
    enter = [dict(item) for item in candidates if _candidate_bucket(item) == "enter"]
    watch = [dict(item) for item in candidates if _candidate_bucket(item) == "watch"]
    summary_data = dict(summary.get("summary") or {})
    lines = [
        f"<b>A股每日买点扫描 {html.escape(trade_date)}</b>",
        "周期：5M｜范围：最近半年｜股票池：全A",
        f"成功：{_as_int(summary_data.get('success_count'))}｜失败：{_as_int(summary_data.get('failure_count'))}｜候选：{len(candidates)}",
        "",
        f"<b>【进】当下可执行：{len(enter)}只</b>",
    ]
    if enter:
        lines.extend(_format_candidate_line(idx, item) for idx, item in enumerate(enter[:max_enter_items], start=1))
    else:
        lines.append("今日无进场信号")
    lines.extend(["", f"<b>【备】最近2个L2观察：{len(watch)}只</b>"])
    if watch:
        lines.extend(_format_candidate_line(idx, item) for idx, item in enumerate(watch[:max_watch_items], start=1))
    else:
        lines.append("今日无观察信号")
    return "\n".join(lines)


def _load_candidates(path: str | Path) -> list[dict[str, Any]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return [dict(item) for item in payload.get("candidates") or []]


def main(argv: list[str] | None = None) -> int:
    args = _parse_args() if argv is None else _parse_args_from(argv)
    started_at = datetime.now()
    trade_date = started_at.strftime("%Y-%m-%d")
    log_dir = DEFAULT_LOG_DIR / trade_date
    log_dir.mkdir(parents=True, exist_ok=True)
    try:
        config = load_config(args.config)
        if args.output_dir is not None:
            config["output_dir"] = str(args.output_dir)
        output_dir = Path(str(config.get("output_dir") or ROOT / "output" / "a_share_daily"))
        config["refresh"] = bool(config.get("refresh", True))
        stocks = _load_or_refresh_universe(args.universe_csv, refresh=bool(args.refresh_universe))
        result = run_daily_scan(stocks=stocks, config=config)
        files = write_daily_reports(
            candidates=list(result["candidates"]),
            results=list(result["results"]),
            output_dir=output_dir,
            trade_date=trade_date,
            meta={
                "config_path": str(args.config),
                "stock_count": int(result["stock_count"]),
                "success_count": int(result["success_count"]),
                "failure_count": int(result["failure_count"]),
                "telegram_push": True,
            },
        )
        summary = json.loads(Path(files["summary"]).read_text(encoding="utf-8"))
        candidates = _load_candidates(files["json"])
        tg_conf = dict(config.get("telegram") or {})
        message = build_telegram_message(
            trade_date=trade_date,
            summary=summary,
            candidates=candidates,
            max_enter_items=_as_int(tg_conf.get("max_enter_items"), 20),
            max_watch_items=_as_int(tg_conf.get("max_watch_items"), 30),
        )
        (log_dir / "latest_message.html").write_text(message, encoding="utf-8")
        manifest = {
            "ok": True,
            "trade_date": trade_date,
            "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "summary": {key: value for key, value in result.items() if key not in {"candidates", "results"}},
            "files": files,
        }
        stale_error = log_dir / "latest_error.json"
        if stale_error.exists():
            stale_error.unlink()
        if not args.no_send:
            tg_path = args.telegram_config or Path(str(tg_conf.get("config_path") or ROOT / "config" / "telegram.local.json"))
            creds = load_telegram_config(tg_path)
            client = TelegramClient(bot_token=creds["bot_token"], chat_id=creds["chat_id"])
            client.send_message(message)
            if bool(tg_conf.get("send_html", True)):
                client.send_document(files["html"], caption=f"A股买点HTML {trade_date}")
            if bool(tg_conf.get("send_csv", True)):
                client.send_document(files["csv"], caption=f"A股买点CSV {trade_date}")
            manifest["telegram"] = {"sent": True}
        else:
            manifest["telegram"] = {"sent": False, "reason": "no_send"}
        (log_dir / "latest_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        failure = {
            "ok": False,
            "trade_date": trade_date,
            "started_at": started_at.strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "reason": str(exc),
            "traceback": traceback.format_exc(),
        }
        (log_dir / "latest_error.json").write_text(json.dumps(failure, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(failure, ensure_ascii=False, indent=2))
        return 1


def _parse_args_from(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="run-a-share-daily-recommendation-tg")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--universe-csv", type=Path, default=DEFAULT_UNIVERSE)
    parser.add_argument("--telegram-config", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--no-send", action="store_true")
    parser.add_argument("--refresh-universe", action="store_true")
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())

