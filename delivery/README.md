# V51 Python 交付核心

`src/chan_recursive_engine` 是正式 L0→L4 sidepath 规则、递归、审计、契约与交付边界，当前精确规则为 `ver9_legal_whole_priority_v51_cold_recursive_legal_refinement`。生产调用方只应导入 `chan_recursive_engine.production_api`，不能直接依赖 `pipeline` 私有实现。

在仓库根目录安装：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .\delivery
.\.venv\Scripts\python.exe scripts\verify_clone.py
```

完整 Windows/Rust 初始化使用根目录 `setup_new_machine.cmd`。兼容入口 `run_mt5_sync_once.bat`、`run_mt5_sync_half_hourly.bat` 指向固定 18 品种正式配置；不接受 `--symbols`。新券商或新品种应复制配置并使用通用 Python runner。

指标源码在 `mql/`。只有显式执行下面命令才复制到 MT5，复制后仍需用目标机器 MetaEditor 编译 `.mq5`：

```powershell
.\.venv\Scripts\python.exe delivery\scripts\setup_new_machine.py --install-indicator
```

完整新机说明见根 `README.md` 与 `docs/QUICKSTART.md`。安装会联网解析依赖；包内没有离线 wheelhouse。运行状态、行情、账户信息与本机 `*.local.json` 不属于交付核心。

指标编译位置必须是安装脚本打印的 `indicator_dir`，即目标终端的 `MQL5/Indicators/Free Indicators`。在 MetaEditor 打开此处的 `.mq5` 按 F7，确认 `.ex5` 也在此处后刷新终端导航器。
