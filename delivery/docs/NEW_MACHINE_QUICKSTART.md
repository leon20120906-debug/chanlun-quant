# 新电脑 10 分钟快速部署

## 1. 先安装

- Python 3.11+
- MetaTrader 5

并确保：

- MT5 已经能正常启动
- 至少登录过一次账号
- `XAUUSD` 在 MT5 中可见

---

## 2. 打开项目根目录

进入：

`chan.py_ver8`

---

## 3. 执行初始化

```bat
setup_new_machine.cmd
```

完成后会得到：

- `.venv`
- `rust_core\config\mt5_sync.local.json`（权威配置，已存在时不覆盖）
- MT5 指标已复制到 `Indicators\Free Indicators`

---

## 4. 跑第一次同步

```bat
run_mt5_sync_once.bat --symbols XAUUSD
```

---

## 5. 查看结果

本地目录：

`artifacts\mt5_periodic_sync\XAUUSD_KL_TYPE_K_1M\`

至少应出现：

- `XAUUSD_KL_TYPE_K_1M_L0.json`
- `XAUUSD_KL_TYPE_K_1M_L1.json`
- `XAUUSD_KL_TYPE_K_1M_L2.json`、`XAUUSD_KL_TYPE_K_1M_L3.json`、`XAUUSD_KL_TYPE_K_1M_L4.json`

---

## 6. 在 MT5 画线

打开 MT5 图表，加载：

- `DrawChanSidepathL0L4.ex5`、`DrawChanSidepathCentersL0L4.ex5`（`DrawChanLinesv1` 仅兼容）

即可读取刚生成的 JSON 画线。

---

## 7. 启动常驻同步

```bat
run_mt5_sync_half_hourly.bat --symbols XAUUSD
```

停止：

```bat
在运行窗口按 `Ctrl+C` 停止前台 half-hourly runner（没有独立的 stop 脚本）。
```

---

## 8. 如果自动识别 MT5 失败

手工编辑：

`rust_core\config\mt5_sync.local.json`

把：

- `mt5_files_dir`

改成你自己机器上的：

`C:\Users\<用户名>\AppData\Roaming\MetaQuotes\Terminal\<终端目录>\MQL5\Files`
