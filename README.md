# chanlun-quant · V71 R4F

从行情生成分级走势、中枢和买卖点观察结果。固定 18 品种入口使用 MT5 的 M1 数据，Rust 生成底层结构，Python 负责递归、审核和发布，MQL5 负责画线和看板。另含独立的 A 股扫描工具。

| 使用场景 | 对应版本或入口 |
| --- | --- |
| MT5 固定 18 品种 | `chan.py_ver9_V71_R4F`，规则 `ver9_v71_r4f_guarded_chronological` |
| 默认 Python 调用 | 未启用 MT5 专用配置时沿用 V70.0.1 |
| 规则与更新 | [规则说明](VER9_RULES.md) · [本次更新](docs/V71_R4F.md) · [变更记录](CHANGELOG_VER9.md) |
| 协作与升级 | [Git 操作与回退](docs/GIT.md) · [贡献说明](CONTRIBUTING.md) |

## 从 GitHub 一键更新

已安装便携版时，双击 `03_从GitHub更新.cmd` 获取最新正式版。保留配置、数据和 Windows 任务。旧版没有 03 时，只需加一次 [更新入口补丁](https://github.com/leon20120906-debug/chanlun-quant/releases/latest/download/Chan9_Updater.zip)。[升级、恢复与发布说明](docs/PORTABLE_UPDATE.md)

## Windows 便携包与 A 股自动任务

**[下载 Windows x64 便携包](https://github.com/leon20120906-debug/chanlun-quant/releases/latest/download/Chan9_Win64_Ashare.zip)** · [查看一键部署和停用说明](docs/A_SHARE_AUTOMATION.md)

完整解压到短路径，例如 `D:\chan9`。先运行 `00_一键部署.cmd` 做离线自检，需要定时运行时再打开 `02_管理A股自动任务.cmd`。便携包内置运行环境，使用 A 股功能不需要 MT5。以下源码安装步骤只供自行构建时使用。

自动任务默认关闭。可分别启用北京时间工作日 09:20 的盘中静默跟踪和 16:00 的收盘选股与 Telegram 推送。收盘推送需要在本机核实收件人。不要让两台电脑同时发送相同报告。内置交易日历覆盖 2026 年。

## 获取和验证

在 Windows PowerShell 中执行。需要 64 位 Python 3.11 或以上版本。首次安装依赖需要联网。

```powershell
git clone https://github.com/leon20120906-debug/chanlun-quant.git
cd chanlun-quant
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e "./delivery[dev]"
.\.venv\Scripts\python.exe scripts\verify_clone.py --require-tracked
```

自检用随仓库的短样本从 L0 计算到 L2，核对确认来源、正式投影和交付契约。成功时输出 `verify_clone: PASS`。从 ZIP 解压运行时去掉 `--require-tracked`。自检不会启动 MT5、下载行情或发送提醒。

## Windows 完整安装

准备 Rust stable（1.85+）、MSVC、Windows SDK 及 Visual Studio Build Tools 的“使用 C++ 的桌面开发”组件。可直接用根目录的 `setup_new_machine.cmd` 完成 Python 环境、Rust 构建和离线自检。已有 Python 环境时也可以单独构建。

```powershell
cargo build --manifest-path rust_core/Cargo.toml -p chan-core-tools --bins --release --locked --target-dir rust_core/target
```

应生成 `rust_core/target/release/seg_runner.exe` 和 `cache_filter.exe`。可选的 PyO3 源码位于 `rust_core/crates/chan-py` 和 `native_binding`。固定 V71 入口关闭候选图原生替换，沿用验收的 Python 逻辑。

## MT5 配置与启动

1. 在已登录的目标终端核对 [固定配置](rust_core/config/mt5_sync.18.json) 的 18 个品种名、中文标点、空格及后缀。多个终端时将 `MT5_FILES_DIR` 显式指向目标终端数据目录下的 `MQL5\Files`。
2. 先执行下方预检。预检只核对启动条件，行情权限和可取历史仍需在实际同步时确认。
3. 预检通过后按需选择单轮或前台周期入口。不要在同一台电脑并行启动多个正式实例。

```powershell
$env:MT5_PREFLIGHT_ONLY = '1'
try { .\run_mt5_sync_18_once.cmd } finally { Remove-Item Env:\MT5_PREFLIGHT_ONLY }
```

| 任务 | 根目录命令 |
| --- | --- |
| 单轮同步 | `run_mt5_sync_18_once.cmd` |
| 周期同步及分钟监控 | `run_mt5_sync_18_half_hourly.cmd` |
| 使用已归档的完整输入离线复核 | `run_v71_r4f_18_offline.cmd --workers 2` |

周期入口保留旧文件名。完整轮次间隔由配置和启动参数决定，收盘分钟检查有独立进程。日志在 `artifacts/mt5_sync/logs`，整轮清单在 `artifacts/mt5_sync_v24/logs/cycles`。离线整轮要求 `var/v71_r4f/inputs` 具备与 `scripts/v71_r4f/inputs.sha256` 一致的清单和 18 份输入。仓库不含该行情归档。

## 图表与提醒

将 [delivery/mql](delivery/mql) 中下列指标和依赖放在目标终端同一指标目录，例如 `MQL5\Indicators\Chan`。保留已有模板及自定义标注。用 MetaEditor 分别打开三个 MQ5 文件，按 F7 编译，刷新导航器后加载指标。

| 文件 | 功能 | 依赖 |
| --- | --- | --- |
| `DrawChanLinesv1_v2.mq5` | L0 至 L2 走势线，自动线从默认对象列表收起，图上仍保留 | `ChanFractalBsp.mqh` |
| `DrawChanSidepathCentersL0L4.mq5` | L1 黄色、L2 白色，L0 由原开关控制 | `ChanMt5Common.mqh` |
| `DrawChanBspChart.mq5` | 当前买卖点及 18 品种状态看板 | `ChanMt5Common.mqh`、`ChanBspBoard.mqh`、`ChanBspFocus.mqh` |

新增虚线框只供观察，后续划分变化时可以撤下。手工切口和候选框都不能代替正式确认证据。看板分别显示行情与完整结构的时效，连接正常时休市品种也可能等待数据。当前配置启用本地桌面提醒，外部推送默认关闭。仅使用指标无需启用 EA 或自动交易。

## 其他入口与目录

- `run_a_share_l0.cmd --help` 查看 A 股命令。指定 `--offline` 时仅使用本机缓存。日常扫描与推送需独立配置，旧版已停用入口不作为安装步骤。
- `delivery/src/chan_recursive_engine` 提供递归规则和审核，`rust_core/src`、`rust_core/scripts` 提供同步、监控与扫描。历史工具在 `scripts`、`tools` 和 `review`，部分脚本依赖未公开的本地样本。
- [安装清单](docs/QUICKSTART.md) · [Git 使用说明](docs/GIT.md) · [本版验证记录](release/VALIDATION.json) · [源码清单](release/CORE_MANIFEST.json)

上游与许可证见 [ACKNOWLEDGMENTS](ACKNOWLEDGMENTS.md)、[LICENSE](LICENSE) 和 [Rust 许可证](rust_core/LICENSE-APACHE)。
