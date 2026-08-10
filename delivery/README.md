# chan.py_ver8 delivery

这是当前可直接交付的新机器定稿版。目标是：

- 在新电脑上完成环境初始化
- 从 MT5 获取 1 分钟数据
- 跑通 Rust L0 → Python L1→L4 正式 sidepath 全流程
- 直接生成 MT5 可读的 L0→L4、各层 centers、display/generation JSON（sidepath profile）
- 可选把 `DrawChanSegments` / `DrawChanCenters` 指标复制到 MT5 指标目录

---

## 目录结构

- `src/`：核心算法
- `scripts/`：命令行入口与 setup 脚本
- `config/`：MT5 sync 配置
- `docs/`：使用文档
- `tests/`：测试
- `DrawChanSegments.mq5` / `DrawChanCenters.mq5` / `DrawChanSignals.mq5`：MT5 线段/中枢/信号可视化指标；`DrawChanLinesv1` 保留为旧兼容指标

---

## 新电脑最短上手流程

### 1. 前置条件

- 已安装 **Python 3.11+**
- 已安装并登录 **MetaTrader 5**
- MT5 至少能在图表里正常查看你要同步的品种

### 2. 一键初始化

在仓库根目录执行（delivery 入口只做兼容委托）：

```bat
setup_new_machine.cmd
```

这一步会完成：

- 创建 `.venv`
- 安装项目依赖
- 自动识别 `MQL5\Files`
- 只生成权威 `rust_core\config\mt5_sync.local.json`（已存在时不覆盖）
- 默认把 `DrawChanSegments` / `DrawChanCenters` / `DrawChanSignals` / `ChanMt5Common.mqh` 复制到 MT5 的 `Indicators\Free Indicators`

### 3. 单次生成 JSON

```bat
run_mt5_sync_once.bat --symbols XAUUSD
```

### 4. 常驻每 30 分钟刷新一次

```bat
run_mt5_sync_half_hourly.bat --symbols XAUUSD
```

停止常驻：

```bat
在运行窗口按 `Ctrl+C` 停止前台 half-hourly runner（没有独立的 stop 脚本）。
```

---

## 生成结果

默认输出到：

- 本地项目目录：
  - `artifacts\mt5_periodic_sync\<SYMBOL>_KL_TYPE_K_1M\`
- MT5 读取目录：
  - 自动识别后的 `MQL5\Files`

关键文件：

- `*_L0.json` … `*_L4.json`
- `*_L0_centers.json` … `*_L4_centers.json`
- `*_mt5_display.json`
- `*_generation.json`

---

## 默认配置说明

默认配置文件：

- `config\mt5_sync.defaults.json`

设计原则：

- 默认只放 `XAUUSD`
  - 这是为了提高新机器首次跑通的成功率
- `mt5_files_dir = AUTO`
  - 如果 MT5 安装在标准目录下，会自动识别
- `recursive_refinement_enabled = true`
  - 默认启用复杂 group 递归拆分（可在 local config 关闭）
- 如果自动识别失败：
  - 运行 `setup_new_machine.cmd`
  - 或手工编辑 `config\mt5_sync.local.json`

---

## 当前已固化的分析主链

1. MT5 K 线抓取
2. L0 segments
3. Step1 alternating grouping
4. Step2 boxed merge
5. Step3 review center detection
6. Step4 split / refinement
7. Step5 投影到 L1
8. 再递推到 L2

当前规则已经固化到本项目中，不依赖外部仓库。

---

## 快速前半段模式

当需要对大量 K 线反复回测时，可以把“K 线到线段”这一段交给 `chan-core-2026-final` 先算，再把结果交回本项目继续计算中枢和买卖点。

1. 在 `chan-core-2026-final` 中生成前半段快照：

```bash
cargo run -p chan-core-tools --bin version5_front_half_runner --release -- \
  --input /path/to/bars.csv \
  --output /path/to/front_half.json
```

2. 在本项目中继续完成 L0 计算：

```python
import json

from chan_recursive_engine import compute_level0_from_front_half_snapshot

with open("/path/to/front_half.json", "r", encoding="utf-8") as fh:
    snapshot = json.load(fh)

level0 = compute_level0_from_front_half_snapshot(
    symbol="XAUUSD",
    base_level="1M",
    klines=klines,
    snapshot=snapshot,
)
```

这条路径只替换 K 线到线段的计算，中枢和买卖点仍沿用本项目原来的规则。

---

## 文档

- 新机器部署：
  - `docs\NEW_MACHINE_QUICKSTART.md`
- MT5 同步与画线：
  - `docs\MT5_SYNC_WORKFLOW.md`

---

## 备注

- 当前 V8 MT5 增量同步已经内置连续性修复：
  - 如果 stitched sidepath 的 L0→L4 中任意一层出现断口
  - 会自动回退到 `full rebuild`
  - 避免把带断口的 JSON 继续写给 MT5
