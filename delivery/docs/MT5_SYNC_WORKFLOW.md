# V71 R4F MT5 同步流程

固定正式入口：`run_mt5_sync_18_once.cmd` 与 `run_mt5_sync_18_half_hourly.cmd`。旧 `.bat` 名称只做兼容委托。入口设置 ver9/legacy_compatible、pending_only 和最近两条 L2 窗口，先运行 `rust_core/scripts/verify_mt5_runtime.py`；预检不通过不会启动同步。

规则指纹改变时，运行时核验已有成功检查点并执行完整历史重基线；新结果必须通过来源、审计、契约和发布事务。失败不会覆盖上一份有效发布。相同规则才冻结已完成走势并重算生成中。

`rust_core/config/mt5_sync.18.json` 是固定 18 品种配置。`mt5_files_dir=AUTO` 会选择最近使用的终端，多终端必须设置 `MT5_FILES_DIR`。品种名必须匹配券商的空格、后缀和语言。

先做只读预检：

```powershell
$env:MT5_PREFLIGHT_ONLY='1'
cmd /c run_mt5_sync_18_once.cmd
Remove-Item Env:\MT5_PREFLIGHT_ONLY
```

通过后运行单轮。输出先进入项目 `artifacts/mt5_sync_v24`，全部验证和发布事务成功后才写目标 `MQL5\Files`。不要手工混入其他机器的状态/回执。

自定义品种应复制配置，设置新的 `output_dir`，再运行：

```powershell
Push-Location rust_core
..\.venv\Scripts\python.exe scripts\run_mt5_periodic_sync.py --config config\mt5_sync.local.json --rust-bin target\release\seg_runner.exe --run-once
Pop-Location
```

指标显式复制：`.\.venv\Scripts\python.exe delivery\scripts\setup_new_machine.py --install-indicator`。随后在 MetaEditor 打开打印的 `indicator_dir`（终端 `MQL5/Indicators/Free Indicators`）里的三份指标源码 `DrawChanLinesv1_v2.mq5`、`DrawChanSidepathCentersL0L4.mq5` 和 `DrawChanBspChart.mq5`，按 F7 编译；确认 `.ex5` 在该终端目录，刷新导航器再加载。只在项目目录编译不会把产物自动安装到终端；核心包不携带旧 `.ex5`。


[新版观察框、连接监控和提醒机制](../../docs/V71_R4F.md) · [Git 同步及回退](../../docs/GIT.md)
