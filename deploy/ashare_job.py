"""Opt-in Windows scheduler entry. Setup never starts a scan or sends a message."""
from __future__ import annotations

import getpass
import http.client
import json
import os
import re
import subprocess
import sys
from datetime import datetime, time
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / d) for d in ("deploy", "scripts", "rust_core/src", "delivery/src")]
from a_share.current_daily import CALENDAR, DAILY, INTRADAY
from a_share_scanner.current_delivery import _chat_hash, _load_client, _verify_authorized_chat
from a_share_scanner.current_recipient import BINDING, LEGACY, load_enrollment, save_enrollment
from a_share_scanner.production_runtime import TradingCalendar, atomic_write_json
from ashare_monitor import monitor

LOCAL = ZoneInfo("Asia/Shanghai")
PYTHON = Path(sys.executable).with_name("python.exe")
MODES = {"intraday": INTRADAY, "daily": DAILY}


def _telegram(token, method, **params):
    # POST only to Telegram. Do not follow redirects or include the request URL in errors.
    conn = http.client.HTTPSConnection("api.telegram.org", timeout=15)
    try:
        conn.request("POST", "/bot" + token + "/" + method, urlencode(params),
                     {"Content-Type": "application/x-www-form-urlencoded"})
        response = conn.getresponse()
        data = json.loads(response.read(512 * 1024))
        if response.status != 200 or data.get("ok") is not True:
            raise ValueError
        return data["result"]
    finally:
        conn.close()


def _enroll():
    if os.path.lexists(ROOT / LEGACY):
        _verify_authorized_chat(ROOT, _chat_hash(_load_client(ROOT)))
        print("已核对现有收件人。旧授权保持不变。")
        return
    if not sys.stdin or not sys.stdin.isatty():
        raise ValueError("interactive_confirmation_required")
    current = load_enrollment(ROOT)
    if current:
        print("本机已有加密绑定，收件人 ID 尾号 " + current["chat_id"][-4:])
        choice = input("输入 KEEP 复用，输入 CHANGE 更换，回车取消：").strip()
        if choice == "KEEP":
            return
        if choice != "CHANGE":
            raise ValueError
    print("收盘任务会将正文和图册发送至指定 Telegram 对话。下一步仅向 Telegram 查询机器人与收件人，不发送测试消息。")
    if input("确认联网核对请输入 CHECK，其他输入取消：").strip() != "CHECK":
        raise ValueError
    token = getpass.getpass("Bot Token（不显示）：").strip()
    chat = getpass.getpass("数字 Chat ID（不显示，群组保留负号）：").strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", token) or not re.fullmatch(r"-?[1-9]\d*", chat):
        raise ValueError
    bot = _telegram(token, "getMe")
    target = _telegram(token, "getChat", chat_id=chat)
    if (bot.get("is_bot") is not True or str(bot.get("id")) != token.split(":")[0]
            or str(target.get("id")) != chat):
        raise ValueError
    name = target.get("title") or target.get("username") or target.get("first_name") or ""
    name = "".join(c for c in str(name) if c.isprintable())[:70]
    print(f"机器人 @{bot.get('username', '')}，目标 {name}，收件人 ID 尾号 {chat[-4:]}")
    if input("确认此收件人并允许以后收盘推送，请输入 SEND，其他输入取消：").strip() != "SEND":
        raise ValueError
    save_enrollment(ROOT, token, chat)
    _verify_authorized_chat(ROOT, _chat_hash(_load_client(ROOT)))
    print("收件人已用当前 Windows 用户加密保存。")


def prepare(mode):
    if len(str(ROOT).encode("utf-16-le")) // 2 > 58:
        print("路径过长，请将整个项目放到短路径，例如 D:\\chan9。")
        return 1
    calendar = TradingCalendar(ROOT / CALENDAR)
    if calendar.status(datetime.now(LOCAL).date()) == "UNKNOWN":
        print("当前日期不在交易日历内，请先更新日历。")
        return 1
    if not any((ROOT / name).is_file() for name in
               (DAILY / "current_universe.csv", Path("var/a_share/daily_buy_universe.csv"))):
        print("缺少股票池。便携版请先运行 00_一键部署.cmd。")
        return 1
    for file in ("seg_runner.exe", "cache_filter.exe", "chan_py.dll"):
        if not (ROOT / "rust_core/target/release" / file).is_file():
            print(f"缺少 {file}，请用完整便携版或先构建原生组件。")
            return 1
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        import pytdx.hq
        import baostock
    if mode in ("daily", "both"):
        _enroll()
    return 0


def execute(mode, now):
    day = now.date().isoformat()
    begin = time(9, 20) if mode == "intraday" else time(16)
    end = time(15) if mode == "intraday" else time(23, 59, 59)
    if now.weekday() >= 5 or not begin <= now.time() < end:
        return dict(ok=True, status="SKIPPED_TIME")
    status = TradingCalendar(ROOT / CALENDAR).status(day)
    if status != "OPEN":
        return dict(ok=status == "CLOSED", status="SKIPPED" if status == "CLOSED" else "UNKNOWN_CALENDAR")
    folder = ROOT / MODES[mode] / day
    if folder.exists():
        return monitor(ROOT, mode, day)
    if mode == "daily":
        if not (ROOT / LEGACY).is_file() and not (ROOT / BINDING).is_file():
            return dict(ok=False, status="RECIPIENT_REQUIRED")
        _verify_authorized_chat(ROOT, _chat_hash(_load_client(ROOT)))
    # The existing launcher owns the atomic per-day reservation. Never retry on error.
    result = subprocess.run(
        [str(PYTHON), "-B", "-E", "-X", "utf8", str(ROOT / "scripts/a_share/run_current_l0.py"),
         "--" + mode], cwd=ROOT, capture_output=True, text=True, encoding="utf8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=240, check=False)
    lines = [line for line in result.stdout.splitlines() if line.startswith("{")]
    outcome = json.loads(lines[-1]).get("status") if lines else None
    if result.returncode == 0 and outcome in ("LAUNCHED", "ALREADY_STARTED"):
        return monitor(ROOT, mode, day)
    if outcome == "SKIPPED" and not result.returncode:
        return dict(ok=True, status="SKIPPED")
    return dict(ok=False, status="NOT_READY" if outcome == "NOT_READY" else "LAUNCH_FAILED")


def main(args):
    if len(args) == 2 and args[0] == "--prepare" and args[1] in (*MODES, "both"):
        try:
            return prepare(args[1])
        except (Exception, KeyboardInterrupt):
            print("准备未完成，未注册新任务。请检查运行环境、网络、机器人和目标对话，或重新确认。")
            return 1
    if len(args) != 1 or args[0] not in MODES:
        return 2
    now = datetime.now(LOCAL)
    mode = args[0]
    try:
        result = execute(mode, now)
    except Exception as exc:
        result = dict(ok=False, status="CHECK_FAILED", error_type=type(exc).__name__)
    result.update(started_at=now.isoformat(), checked_at=datetime.now(LOCAL).isoformat(), mode=mode)
    atomic_write_json(ROOT / "var/output/a_share_current_l0/scheduler" / f"{now.date()}-{mode}.json", result)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
