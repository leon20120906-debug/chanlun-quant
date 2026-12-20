"""Local-only deployment and indicator copy. Does not start a terminal or a scan."""
import csv
import hashlib
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import warnings
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "deploy"
PY = Path(sys.executable).resolve()
PIN = HERE / "mt5-files.txt"
os.chdir(ROOT)


def need(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify():
    need(os.name == "nt" and struct.calcsize("P") == 8 and PY == ROOT/"runtime/python.exe",
         "请用包内的 00_一键部署.cmd 在 64 位 Windows 上运行。")
    need(all(Path(p).resolve().is_relative_to(ROOT/"runtime") for p in sys.path),
         "检测到外部 Python 目录，请重新解压到空目录。")
    paths = json.loads((HERE / "sha256.json").read_bytes())
    for rel, expected in paths.items():
        # These files belong to the installation after the first deployment.
        if rel.startswith(("config/", "delivery/config/", "rust_core/config/")):
            continue
        p = ROOT / rel
        need(p.resolve() == p and p.is_relative_to(ROOT) and p.is_file() and digest(p) == expected,
             f"文件缺失或已改动：{rel}。请在空目录重新解压，不要覆盖原数据。")
    print("  程序文件校验通过，本机配置单独保留。")


def run_py(*args, env=None):
    p = subprocess.run([str(PY), "-B", "-E", "-X", "utf8", *args], capture_output=True,
                       encoding="utf-8", errors="replace", timeout=150, env=env)
    if p.returncode:
        raise RuntimeError(f"{args[0]} 检查失败\n" + (p.stderr or p.stdout)[-1900:])
    return p.stdout


def mt_preflight(folder):
    env = dict(os.environ, MT5_FILES_DIR=str(folder), CHAN_MT5_R4F="1",
               CHAN_L0_RULESET="ver9", CHAN_L0_ENDPOINT_POLICY="legacy_compatible",
               CHAN_INCREMENTAL_SCOPE="pending_only", CHAN_PENDING_WINDOW_L2_COUNT="2")
    result = json.loads(run_py("rust_core/scripts/verify_mt5_runtime.py",
                              "--config", "config/mt5_sync.18.json", env=env))
    need(result["passed"] and result["symbol_count"] == 18
         and result["project_version"] == "chan.py_ver9_V71_R4F"
         and Path(result["mt5_files_dir"]).resolve() == folder.resolve(), "MT5 预检未通过。")


def setup(*, check_only=False):
    print("[1/4] 校验安装包，首次读取需要一些时间。", flush=True)
    verify()
    if len(str(ROOT).encode("utf-16-le")) // 2 > 58:
        print("注意：当前解压路径过长，A 股定时任务可能无法封存代码。请将整个 chan9 放在 D:\\chan9 等短路径下。")
    print("[2/4] 检查 Python、行情组件与本地计算程序。", flush=True)
    for k in ("CHAN_MT5_CYCLE_DELIVERY_SRC", "CHAN_MT5_R4F", "CHAN_L0_RULESET", "CHAN_L0_ENDPOINT_POLICY"):
        os.environ.pop(k, None)
    sys.path[:0] = [str(ROOT / p) for p in ("delivery/src", "rust_core/src", "scripts")]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        import MetaTrader5, pandas, numpy, pytdx.hq, baostock, yfinance, chan_py
        from chan_recursive_engine.pipeline import _candidate_binding
        from a_share import current_daily, current_intraday, current_diagnostics
        from a_share_scanner.production_runtime import TradingCalendar
        from mt5_sync_support.runtime import run_rust_l0, run_cache_filter
    need(hasattr(chan_py, "run_l0_snapshot_json"), "缺少原生计算接口")
    if not check_only:
        _prepare_folders()
    with tempfile.TemporaryDirectory(dir=ROOT if check_only else ROOT/"var/tmp", prefix="check_") as s:
        scratch = Path(s)
        binary = str(ROOT/"rust_core/target/release/seg_runner.exe")
        rows = []
        for i in range(820):
            price = round(100 + 8*math.sin(i/11) + 1.8*math.sin(i/2.3), 4)
            rows.append(dict(time=str(datetime(2025, 1, 6) + timedelta(minutes=i)),
                             open=price, high=price+0.3, low=price-0.2, close=price+0.1, volume=200))
        inp = scratch/"input.json"
        inp.write_text(json.dumps(rows), encoding="utf8")
        need(len(run_cache_filter(inp, binary, scratch, since_dt=datetime(2025, 1, 6, 0, 10))) == len(rows)-10, "缓存过滤器检查失败")
        for mode in ("1", "0"):
            os.environ["CHAN_DISABLE_PYO3_L0"] = mode
            r = run_rust_l0(rows, scratch/"bars.csv", binary, "1M", 60)
            need(r.get("bar_count") == len(rows) and r.get("segments"), "行情计算检查失败")
        os.environ.pop("CHAN_DISABLE_PYO3_L0", None)
        print("[3/4] 离线复核样本、A 股入口和 MT5 固定 18 品种配置。", flush=True)
        run_py("scripts/run_ver9_review.py", "--output-dir", str(scratch/"review"))
        summary = json.loads((scratch/"review/summary.json").read_bytes())
        need(summary["exact_once_coverage"] and summary["input_segment_count"] == 20, "样本复核失败")
        run_py("scripts/a_share/run_current_l0.py", "--help")
        mt_preflight(scratch)
    if check_only:
        return
    print("[4/4] 准备初始股票池，已有文件保持不变。", flush=True)
    seed = HERE/"universe-20261218.csv"
    with seed.open(encoding="utf-8-sig") as f:
        need(len(list(csv.DictReader(f))) == 5033, "初始股票池不完整")
    target = ROOT/"var/a_share/daily_buy_universe.csv"
    if not target.exists() and not (ROOT/"var/output/a_share_current_l0/daily/current_universe.csv").exists():
        with target.open("xb") as f:
            f.write(seed.read_bytes())
    cal = TradingCalendar(ROOT/current_daily.CALENDAR)
    if cal.status(datetime.now(ZoneInfo("Asia/Shanghai")).date()) == "UNKNOWN":
        print("注意：当前日期超出内置的 2026 年交易日历，A 股扫描需先更新日历。")
    print("\n部署完成。离线自检通过，未联网拉行情、发送消息或启动交易终端。")
    print("手动扫描用 run_a_share_l0.cmd，安装指标用 01，管理任务用 02，以后更新用 03。")


def _prepare_folders():
    for sub in ("var/a_share/cache/5M", "var/a_share/state", "var/a_share/runtime",
                "var/output/a_share_current_l0/scheduler", "var/output/a_share_current_l0/intraday", "var/output/a_share_current_l0/daily",
                "artifacts/mt5_sync/logs", "artifacts/mt5_sync_v24", "output", "var/tmp"):
        (ROOT / sub).mkdir(parents=True, exist_ok=True)


def install():
    verify()
    directory = Path(os.environ["APPDATA"])/"MetaQuotes/Terminal"
    choices = sorted(d/"MQL5/Files" for d in directory.glob("*") if (d/"MQL5/Files").is_dir())
    print("在 MT5 中选择“文件 → 打开数据文件夹”，确认目标终端。")
    for n, path in enumerate(choices, 1):
        print(f"  {n}. {path.parent.parent}")
    selected = input("输入终端编号，或粘贴数据文件夹的完整路径。直接回车取消：").strip().strip('"')
    if not selected:
        print("已取消。")
        return
    if selected.isdecimal():
        need(1 <= int(selected) <= len(choices), "没有这个编号。")
        files = choices[int(selected)-1]
    else:
        p = Path(selected)
        need(p.is_absolute(), "请输入完整路径。")
        files = p if p.name.lower()=="files" else p/"MQL5/Files"
    files = files.resolve(strict=True)
    need(files.name.lower()=="files" and files.parent.name.lower()=="mql5" and files.is_dir()
         and (files.parent/"Indicators").is_dir(), "找不到 MQL5 下的 Files 和 Indicators。")
    mt_preflight(files)
    target = files.parent/"Indicators/Free Indicators"
    need(target.resolve()==target, "指标目录是重定向路径，请手动安装。")
    src=ROOT/"delivery/mql"
    items=sorted(src.glob("*.mqh")) + sorted(src.glob("Draw*.mq5")) + sorted(src.glob("Draw*.ex5"))
    conflicts=[p.name for p in items if os.path.lexists(target/p.name) and
               (not (target/p.name).is_file() or digest(target/p.name)!=digest(p))]
    need(not conflicts, "以下同名指标内容不同，已停止且不会覆盖。请先备份并移开旧文件：" + "、".join(conflicts))
    print(f"目标目录：{target}\n只复制指标和头文件，不安装 EA。将本包的 MT5 启动入口绑定到所选 Files 目录。")
    if input("确认请输入 YES，其他输入取消：").strip().upper()!="YES":
        print("已取消。")
        return
    target.mkdir(exist_ok=True)
    for p in items:
        q = target/p.name
        if not q.exists():
            with q.open("xb") as f:
                f.write(p.read_bytes())
        need(digest(q)==digest(p), f"指标校验失败：{p.name}")
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=HERE, delete=False) as f:
        f.write(str(files)+"\n")
    os.replace(f.name, PIN)
    print("指标已就绪。请在 MT5 导航器刷新指标，手动加载所需指标，随后运行 run_mt5_sync_18_once.cmd。")


if __name__ == "__main__":
    try:
        if sys.argv[1:]==["setup"]:
            setup()
        elif sys.argv[1:] == ["check-update"]:
            setup(check_only=True)
        elif sys.argv[1:]==["indicators"]:
            install()
        else:
            raise ValueError("使用部署包根目录的 CMD 入口。")
    except Exception as exc:
        print(f"\n未完成：{type(exc).__name__} {exc}")
        sys.exit(1)
