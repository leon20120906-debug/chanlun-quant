# chanlun-quant V51

当前正式规则：`ver9_legal_whole_priority_v51_cold_recursive_legal_refinement`。

项目包含 Python L0→L4 递归规则/审计/交付核心、Rust 行情与 L0 工具、MT5 同步运行时、MQL5 指标/EA 源码，以及 A 股扫描与研究入口。生成中走势从本层真实 p1/p2 方向极值开始；合法完成证据、来源确认、DD/GG、九成员、角色、BSP、反向破起点和 exact-once 等结构门保留。规则变化时正式运行仍须完整重基线和发布事务，旧切口不会直接复用。

## 目录

| 路径 | 内容 |
|---|---|
| `delivery/src/chan_recursive_engine` | 208 个正式 Python 核心文件 |
| `rust_core/crates` | Rust workspace；`Cargo.lock` 固定依赖 |
| `rust_core/src`、`rust_core/scripts` | MT5/A 股运行时、状态和预检 |
| `delivery/mql` | MT5 指标、公共 include 与 EA 源码 |
| `scripts`、`tests` | 离线工具、A 股入口与测试 |

运行状态、行情、缓存、账户配置和 MT5 用户目录不在源码仓库中；新电脑首次运行会建立自己的状态。

## 新电脑要求

完整 MT5 链路需要 Windows 10/11 64 位、Python 3.11+ 64 位、Rust stable（支持 Rust 1.85/edition 2024）、Visual Studio Build Tools 的“使用 C++ 的桌面开发”和 Windows SDK，以及已安装并登录的 MetaTrader 5。依赖安装与首次 Rust 构建需要网络；本仓库没有 `wheelhouse`，不承诺脱网安装。

MT5 品种名由券商决定。固定 18 品种配置中的中文、空格、后缀必须与 Market Watch 完全一致。

## Windows 安装

在仓库根目录执行：

```bat
setup_new_machine.cmd
```

该命令创建 `.venv`、安装完整 Python 包、按 `Cargo.lock` 构建 `seg_runner.exe` 和 `cache_filter.exe`，最后执行不连接 MT5/broker 的 V51 离线 L0→L4 自检。它不会启动同步，不会迁移旧状态，也不会复制指标到用户终端。

Windows/Python 3.11 默认使用随包 `constraints-windows-py311.txt` 中本次实际安装的依赖版本。其他 Python 版本按 pyproject 重新解析，未在本次验证范围内。

开发依赖可用：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_clone.ps1 -BuildRust -Dev
```

Windows 安装器默认显式使用 MSVC，不修改全局 Rust 默认值。已有完整 MSYS2 MinGW64 的电脑也可在当前窗口把其 `mingw64\bin` 加入 PATH，执行 `setup_new_machine.cmd -RustToolchain stable-x86_64-pc-windows-gnu`；缺少 gcc/dlltool 时会明确拒绝。本次隔离构建实际使用 GNU/MSYS2，MSVC 新机仍需按上述要求安装 C++ Build Tools。

Linux/macOS 只能运行算法侧：`bash scripts/setup_clone.sh --build-rust`。MetaTrader5 Python 包和完整 MT5 链路为 Windows 路径。

## 离线复核

```powershell
.\.venv\Scripts\python.exe scripts\verify_clone.py
```

自检核对必要源码、V51 精确版本、仓库相对路径、公开 API 边界，并以保存小样本跑一次 L0→L4、来源覆盖、真实起点、独立审计和契约。它不会下载行情、登录 broker 或写 MT5。

## MT5 配置与启动

自动发现使用 `%APPDATA%\MetaQuotes\Terminal\*\MQL5\Files` 中最近使用的终端。多终端时先显式设置：

```powershell
$env:MT5_FILES_DIR = 'C:\你的终端数据目录\MQL5\Files'
$env:MT5_PREFLIGHT_ONLY = '1'
cmd /c run_mt5_sync_18_once.cmd
Remove-Item Env:\MT5_PREFLIGHT_ONLY
```

预检通过后再执行单轮或前台周期运行：

```bat
run_mt5_sync_18_once.cmd
run_mt5_sync_18_half_hourly.cmd
```

兼容入口 `run_mt5_sync_once.bat`、`run_mt5_sync_half_hourly.bat` 委托给同一固定 18 品种流程，不接受品种参数。需要其他券商/品种时复制 `rust_core\config\mt5_sync.18.json`，修改 symbols、输出目录和 MT5 路径，再直接使用 `rust_core\scripts\run_mt5_periodic_sync.py`。不要把旧 state/manifest/receipt 混入新输出目录。

指标安装是显式步骤：

```powershell
.\.venv\Scripts\python.exe delivery\scripts\setup_new_machine.py --install-indicator
```

随后在 MetaEditor 打开安装脚本打印的 `indicator_dir`（目标终端 `MQL5\Indicators\Free Indicators`）里的 `DrawChanSidepathL0L4.mq5` 与 `DrawChanSidepathCentersL0L4.mq5`，按 F7 编译。确认同一终端目录出现对应 `.ex5` 后刷新导航器、加载到图表。核心包不携带旧 `.ex5`；只编译项目 `delivery\mql` 目录会把产物留在项目内。

## A 股与更多入口

`run_stock_v24.cmd`、`run_stock_v24_watch.cmd`、`run_stock_v24_web.cmd` 使用仓库 `.venv`；详细配置见 `docs/A_SHARE_PRODUCTION_RUNBOOK.md` 和 `docs/A_SHARE_MAJOR_INDICES_DAILY.md`。API/推送凭据只放环境变量或 `*.local.json`，不要提交。

## 验证边界

V51 已有保存全历史 18 品种隔离验收：93468 根物理 L0、18/18 通过、72 个执行层审计 0 失败、15877 条正式投影 0 错误。正式接入后的恒指 22811、天然气 5.070 以及欧元/纽元/纳指目标切口已做定向复验。该记录不代表新电脑的 broker、券商品种映射、历史数据权限或 MetaEditor 编译已经自动验证。

许可证、上游署名与贡献约定见 `LICENSE`、`ACKNOWLEDGMENTS.md`、`CONTRIBUTING.md`。

完整更新记录见 [V51 发布说明](docs/V51_RELEASE.md)，本次安装/源码核对摘要见 [VALIDATION.json](release/VALIDATION.json)，文件清单见 [CORE_MANIFEST.json](release/CORE_MANIFEST.json)。
