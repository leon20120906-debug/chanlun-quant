# 新电脑快速部署（V71 R4F）

在仓库根目录执行 `setup_new_machine.cmd`。它检查 Python 3.11+ 64 位，创建 `.venv`，联网安装完整依赖，按锁文件构建两个 Rust 二进制，并运行 V71 R4F 离线 L0→L2 自检。它不会连接 broker、同步数据或覆盖 MT5 用户文件。

完整链路还需要 Rust stable MSVC、Visual Studio C++ Build Tools/Windows SDK，以及已安装并登录的 MT5。多终端时设置 `MT5_FILES_DIR` 指向所选终端的 `MQL5\Files`。

先执行预检：

```powershell
$env:MT5_PREFLIGHT_ONLY='1'
cmd /c run_mt5_sync_once.bat
Remove-Item Env:\MT5_PREFLIGHT_ONLY
```

然后运行 `run_mt5_sync_once.bat` 或 `run_mt5_sync_half_hourly.bat`。两者是固定 18 品种兼容入口，不接受品种覆盖参数；券商品种名不匹配时应复制配置，使用通用 runner。

指标不会自动复制。确认终端后显式执行：

```powershell
.\.venv\Scripts\python.exe delivery\scripts\setup_new_machine.py --install-indicator
```

最后在 MetaEditor 中编译 `.mq5`。包内不含行情、旧状态、账户凭据或离线 wheelhouse；新机不能在完全断网状态完成首次安装。

指标编译位置必须是安装脚本打印的 `indicator_dir`，即目标终端的 `MQL5/Indicators/Free Indicators`。在 MetaEditor 打开此处的 `.mq5` 按 F7，确认 `.ex5` 也在此处后刷新终端导航器。
