# V71 R4F 新电脑运行清单

## 1. 安装前置组件

- Windows 10/11 64 位。
- Python 3.11+ 64 位（`python` 或 `py -3.11` 可用）。
- Rust stable、Visual Studio C++ Build Tools/Windows SDK。
- MetaTrader 5 已安装并登录，Market Watch 中已加载目标品种。

首次 pip 安装和 Rust 构建需要网络。

## 2. 初始化与离线自检

```bat
setup_new_machine.cmd
```

成功标准：`verify_clone: PASS`，并存在 `rust_core\target\release\seg_runner.exe` 与 `cache_filter.exe`。此步骤不连接 MT5/broker，不同步，不迁移旧状态。

## 3. 选择正确终端

只有一个终端时可用 `AUTO`。多个终端时：

```powershell
$env:MT5_FILES_DIR = 'C:\...\MetaQuotes\Terminal\<终端ID>\MQL5\Files'
```

固定 18 品种必须与券商 Market Watch 名称完全一致。

## 4. 只做正式启动预检

```powershell
$env:MT5_PREFLIGHT_ONLY = '1'
cmd /c run_mt5_sync_18_once.cmd
Remove-Item Env:\MT5_PREFLIGHT_ONLY
```

## 5. 单轮/周期同步

```bat
run_mt5_sync_18_once.cmd
run_mt5_sync_18_half_hourly.cmd
```

周期运行在前台，按 `Ctrl+C` 停止。新机使用全新输出目录，不复制其他电脑的 state、manifest 或 receipt。

## 6. 安装并编译指标

```powershell
.\.venv\Scripts\python.exe delivery\scripts\setup_new_machine.py --install-indicator
```

用目标机器 MetaEditor 打开上一步打印的 `indicator_dir`（终端 `MQL5\Indicators\Free Indicators`）里的 `DrawChanLinesv1_v2.mq5`、`DrawChanSidepathCentersL0L4.mq5` 和 `DrawChanBspChart.mq5`，按 F7 编译。确认对应 `.ex5` 也在该终端目录，再刷新导航器并加载到品种图表；只编译项目目录会把产物留在项目内。

失败时先看 `artifacts\mt5_sync_v24\logs`。预检通过只代表环境和配置可启动，不代表 broker 历史权限、品种映射或真实同步已经成功。
