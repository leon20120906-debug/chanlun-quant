# MT5 同步与画线流程（chan.py_ver8）

## 1. 目标

这套流程用于：

- 从 MT5 拉取 K 线
- 生成 sidepath `L0 / L1 / L2 / L3 / L4` 与各层 centers JSON
- 把 JSON 写到 MT5 的 `MQL5\Files`
- 在 MT5 图表上用 `DrawChanSidepathL0L4` / `DrawChanSidepathCentersL0L4` 画线（旧指标仅兼容）

---

## 2. 固定入口

### 初始化新电脑

```bat
setup_new_machine.cmd
```

### 单次同步

```bat
run_mt5_sync_once.bat --symbols XAUUSD
```

### 每 30 分钟常驻同步

```bat
run_mt5_sync_half_hourly.bat --symbols XAUUSD
```

### 停止常驻同步

```bat
stop_mt5_sync_half_hourly.bat
```

---

## 3. 真正执行的脚本

- `scripts\run_mt5_periodic_sync.py`
- `scripts\run_mt5_sync_once.cmd`
- `scripts\run_mt5_sync_half_hourly.cmd`
- `scripts\setup_new_machine.py`

其中：

- bat 会优先使用 `.venv\Scripts\python.exe`
- bat 会优先读取：
  - `rust_core\config\mt5_sync.local.json`
- 如果本地配置不存在，则退回：
  - `rust_core\config\mt5_sync.defaults.json`

---

## 4. 默认配置

默认配置文件：

- `rust_core\config\mt5_sync.defaults.json`

当前默认值：

- `symbols = ["XAUUSD"]`
- `base_levels = ["1M"]`
- `max_depth = 2`
- `run_interval_seconds = 1800`
- `mt5_files_dir = "AUTO"`
- `recursive_refinement_enabled = true`

说明：

- `AUTO` 会自动尝试识别：
  - `%APPDATA%\MetaQuotes\Terminal\*\MQL5\Files`
- 如果检测失败：
  - 运行 `setup_new_machine.cmd`
  - 或手工写 `rust_core\config\mt5_sync.local.json`

---

## 5. 输出文件

每个品种 / 周期会生成：

- `*_L0.json`
- `*_L1.json`
- `*_L2.json`
- `*_L3.json`
- `*_L4.json`
- `*_L0_full.json`
- `*_L1_full.json`
- `*_combined.json`
- `*_combined_full.json`
- `*_sync_manifest.json`

输出位置：

### 本地项目目录

`artifacts\mt5_periodic_sync\<SYMBOL>_KL_TYPE_K_1M\`

### MT5 读取目录

自动识别或本地配置指定的：

`...\MQL5\Files\`

---

## 6. MT5 画线指标

项目自带：

- `DrawChanSidepathL0L4.mq5`
- `DrawChanSidepathCentersL0L4.ex5`

`setup_new_machine.cmd` 默认会把它们复制到：

`...\MQL5\Indicators\Free Indicators\`

在 MT5 图表中加载 `DrawChanSegments.ex5` 后，线段指标会读取：

- `*_L0.json`
- `*_L1.json`
- `*_L2.json`
- `*_L3.json`
- `*_L4.json`

加载 `DrawChanCenters.ex5` 后，中枢指标会读取：

- `*_L1_centers.json`
- `*_L2_centers.json`
- `*_L3_centers.json`
- `*_L4_centers.json`

加载 `DrawChanSignals.ex5` 后，信号可视化指标会读取：

- `*_bsp_flow.json`
- `*_ea_signal.json`

`DrawChanLinesv1.ex5` 保留为旧兼容指标；V8 默认使用 sidepath L0→L4 与 centers 指标。

如果启用 `UseFullHistoryL0L1=true`，则：

- `L0` 读取 `*_L0_full.json`
- `L1` 读取 `*_L1_full.json`
- `L2` 仍读取 `*_L2.json`；L3/L4 使用同一 sidepath profile

---

## 7. 增量同步与自动修复

当前 MT5 同步不是每次都全量重算。

默认策略：

1. 读取上一次 `combined_klines`
2. 读取上一次 `L2`
3. 从最近 `3` 条 `L2` 向前回溯
4. 加上 `15` 天 warm-up
5. 只重算尾部
6. 再把 full JSON 拼接起来

### 递归拆分开关（默认开启）

- 配置项：`recursive_refinement_enabled`
  - `true`：启用复杂 group 递归拆分（默认）
  - `false`：退回单轮拆分
- CLI 覆盖：
  - `--recursive-refinement-enabled true|false`

### 已固化的安全修复

如果 stitched 之后发现：

- `L0` 断口
- `L1` 断口
- `L2` 断口

则本轮会自动：

- 放弃 incremental 结果
- 立即回退到 `full rebuild`
- 再输出新的 JSON

所以不会继续把带断口的 JSON 写给 MT5。

---

## 8. 常用命令

### 单次生成 XAUUSD

```bat
run_mt5_sync_once.bat --symbols XAUUSD
```

### 单次生成多个品种

```bat
run_mt5_sync_once.bat --symbols XAUUSD XAGUSD EURUSD USDJPY
```

### 改时间窗口

```bat
run_mt5_sync_once.bat --symbols XAUUSD --start-date 2026-03-01 --end-date 2026-04-13
```

### 后台长期刷新

```bat
run_mt5_sync_half_hourly.bat --symbols XAUUSD
```

---

## 9. 验证是否成功

成功后至少能看到：

### 本地

- `artifacts\mt5_periodic_sync\XAUUSD_KL_TYPE_K_1M\XAUUSD_KL_TYPE_K_1M_L0.json`
- `..._L1.json`
- `..._L2.json`

### MT5 Files

- `...\MQL5\Files\XAUUSD_KL_TYPE_K_1M_L0.json`
- `...\MQL5\Files\XAUUSD_KL_TYPE_K_1M_L1.json`
- `...\MQL5\Files\XAUUSD_KL_TYPE_K_1M_L2.json`

并且 `*_sync_manifest.json` 里会有：

- `update_mode`
- `continuity`
- `recovery`

---

## 10. 建议使用顺序

新电脑第一次部署，直接按这个顺序：

1. 安装并登录 MT5
2. 进入项目根目录
3. 运行：
   - `setup_new_machine.cmd`
4. 运行：
   - `run_mt5_sync_once.bat --symbols XAUUSD`
5. 打开 MT5 图表并加载：
   - `DrawChanSidepathCentersL0L4.ex5`
