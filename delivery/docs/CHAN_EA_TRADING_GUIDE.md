# ChanAutoTraderEA 使用指南

## 结论

`ChanAutoTraderEA` 是当前项目的 MT5 自动交易执行端。它不计算缠论结构，只读取 Python 同步流程写入 `MQL5\Files` 的 `*_ea_signal.json`，然后做风控、dry-run、下单和持仓管理。

默认参数是 dry-run；实盘必须手动把 `AllowLiveTrading=true`：

- `AllowLiveTrading=false`，新挂载 EA 默认不真实下单
- `UseMinimumLot=true`，所有品种默认按 MT5 可下单最小手数交易
- `MaxMarginUsagePercent=15.00`，当前账户总保证金 + 新单预估保证金不能超过 equity 的 15%
- live 模式下默认不允许从 `bsp_flow.json` 回退下单
- 默认要求信号品种与当前图表品种一致
- 默认限制当前报价与信号入场价偏离不超过 `MaxEntryDeviationPoints`

---

## 1. 交易链路

```text
MT5 K线
  -> python scripts/run_mt5_periodic_sync.py
  -> L0/L1/L2 + bsp_flow
  -> *_ea_signal.json
  -> MQL5\Files
  -> ChanAutoTraderEA
  -> dry-run 或 live 下单
```

EA 读取的默认文件名：

```text
SignalLevelToken=KL_TYPE_K_1M
SignalFileName={SYMBOL}_{SIGNAL_LEVEL}_ea_signal.json
BspFlowFileName={SYMBOL}_{SIGNAL_LEVEL}_bsp_flow.json
```

默认会解析为：

```text
XAUUSD_KL_TYPE_K_1M_ea_signal.json
```

这意味着：**你可以把 EA 挂在任意图表周期上看盘，EA 默认仍然读取 1M 信号。**

只有你把 `SignalLevelToken` 改成其他值，EA 才会读取其他周期文件。

---

## 2. 安装 EA

在项目根目录执行：

```powershell
python scripts\install_chan_ea.py
```

它会读取：

```text
config\mt5_sync.local.json
```

并复制到当前 MT5 终端的：

```text
MQL5\Experts\Chan\ChanAutoTraderEA.mq5
MQL5\Experts\Chan\ChanAutoTraderEA.ex5
```

如果目标目录已有同名 EA，安装脚本会先备份到：

```text
artifacts\ea_install_backups\
```

只查看目标路径，不写入：

```powershell
python scripts\install_chan_ea.py --dry-run
```

如果要尝试用 MetaEditor 编译安装后的源码：

```powershell
python scripts\install_chan_ea.py --compile
```

编译日志默认写到：

```text
artifacts\ea_compile\install_chan_ea.log
```

如果自动找不到 MetaEditor：

```powershell
python scripts\install_chan_ea.py --compile --metaeditor "C:\Program Files\MT5 by FOREX.com Global CN\MetaEditor64.exe"
```

---

## 3. 先跑 Python 同步

单次同步：

```powershell
run_mt5_sync_once.cmd --symbols XAUUSD
```

常驻同步：

```powershell
run_mt5_sync_half_hourly.cmd --symbols XAUUSD
```

确认 MT5 Files 里至少存在：

```text
XAUUSD_KL_TYPE_K_1M_ea_signal.json
XAUUSD_KL_TYPE_K_1M_bsp_flow.json
XAUUSD_KL_TYPE_K_1M_L0.json
XAUUSD_KL_TYPE_K_1M_L1.json
XAUUSD_KL_TYPE_K_1M_L2.json
```

---

## 4. MT5 图表加载

1. 打开 MT5。
2. 打开目标品种图表，例如 `XAUUSD`。
3. 图表周期可任意选择，默认 EA 仍读取 1M 信号；建议第一次排查时用 M1。
4. 从导航器加载：

```text
Expert Advisors\Chan\ChanAutoTraderEA
```

5. 当前 EA 默认是 dry-run；只有确认信号和风控后才手动改 `AllowLiveTrading=true`。

---

## 5. 推荐实盘默认参数

```text
AllowLiveTrading=true
SignalLevelToken=KL_TYPE_K_1M
SignalFileName={SYMBOL}_{SIGNAL_LEVEL}_ea_signal.json
UseBspFlowFallback=true
AllowBspFlowFallbackLive=false
BspFlowFileName={SYMBOL}_{SIGNAL_LEVEL}_bsp_flow.json
PollSeconds=5
RequireSignalSymbolMatch=true
MaxEntryDeviationPoints=200
MinQualityMultiplier=0.50
UseMinimumLot=true
MaxMarginUsagePercent=15.00
RiskPercent=0.50
MaxSpreadPoints=50
MaxPositionsPerSymbol=1
CloseOppositePosition=true
```

LIVE 下，EA 会在满足信号和风控条件时真实下单。日志示例：

```text
[ChanEA] signal=... live=true
```

图表面板应显示：

```text
mode: LIVE
status: order submitted ticket=...
source: ea_signal
```

---

## 6. smoke 信号验收

smoke 信号只用于测试。EA 默认 `AllowLiveTrading=false`；不要在已手动开启 LIVE 的 EA 挂图时写 smoke 信号。

```text
AllowLiveTrading=false
```

然后写一个当前时间的测试信号：

```powershell
python scripts\write_ea_smoke_signal.py --symbol XAUUSD --side buy --entry-price 3300.00 --risk-points 500 --confirm-ea-dry-run
```

如果只想看目标文件，不写入真实 MT5 Files：

```powershell
python scripts\write_ea_smoke_signal.py --symbol XAUUSD --side buy --entry-price 3300.00 --risk-points 500 --dry-run
```

注意：smoke 信号是合法 `enter` 信号。不要在 `AllowLiveTrading=true` 时写 smoke 信号。

---

## 7. live 前必须确认

live 不是改一个开关就结束。至少确认：

1. EA dry-run 能稳定读到 `ea_signal`。
2. 图表品种和 JSON 信号品种一致。
3. MT5 Algo Trading 已开启。
4. EA 参数已手动改成 `AllowLiveTrading=true`；新挂载默认是 `false`。
5. `AllowedAccountLogin` 已设置为当前账户登录号，或明确保持 `0`。
6. `UseMinimumLot=true`，确认所有品种都只按最小可交易手数下单。
7. `MaxMarginUsagePercent=15.00`，确认总保证金占 equity 上限为 15%。
8. `MaxEntryDeviationPoints` 对该品种合理。
9. `MaxSpreadPoints` 对该品种合理。
10. 先用 demo 或最小手数验证部分平仓、保本、移动止损。

建议 live 初始参数：

```text
AllowLiveTrading=true
UseBspFlowFallback=true
AllowBspFlowFallbackLive=false
RequireSignalSymbolMatch=true
AllowedAccountLogin=<你的MT5账户号>
UseMinimumLot=true
MaxMarginUsagePercent=15.00
UseRiskPercent=false
FixedLot=0.01
MaxPositionsTotal=1
MaxPositionsPerSymbol=1
MaxEntryDeviationPoints=200
```

稳定后再切回风险百分比模型：

```text
UseMinimumLot=false
UseRiskPercent=true
RiskPercent=0.25 或 0.50
```

如果你的硬约束是“永远最小手数”，不要执行这一段。

---

## 8. 主要风控参数

| 参数 | 作用 |
|---|---|
| `AllowLiveTrading` | 是否允许真实下单 |
| `AllowedAccountLogin` | 非 0 时只允许指定 MT5 账户交易 |
| `RequireSignalSymbolMatch` | 信号品种必须等于当前图表品种 |
| `MaxEntryDeviationPoints` | 当前报价与信号入场价最大偏离，0 表示关闭 |
| `MinQualityMultiplier` | 过滤低质量信号 |
| `MaxSpreadPoints` | 最大允许点差 |
| `RiskPercent` | `UseMinimumLot=false` 且 `UseRiskPercent=true` 时，每笔按权益百分比承担风险 |
| `UseMinimumLot` | 为 true 时忽略 `UseRiskPercent` / `FixedLot`，始终用当前品种最小可交易手数 |
| `MaxMarginUsagePercent` | 新单提交前检查 `ACCOUNT_MARGIN + OrderCalcMargin(new order) <= ACCOUNT_EQUITY * 百分比` |
| `FixedLot` | `UseMinimumLot=false` 且 `UseRiskPercent=false` 时使用固定手数 |
| `MaxPositionsTotal` | EA 总持仓上限 |
| `MaxPositionsPerSymbol` | 单品种持仓上限 |
| `CloseOppositePosition` | 新信号反向时是否先平旧方向 |
| `Tp1ClosePercent` | 达到 TP1 后部分平仓比例 |
| `UseBreakEven` | 达到 TP1 后是否推到保本 |
| `UseTrailingStop` | 是否启用移动止损 |

---

## 9. 常见状态

| 状态 | 含义 | 处理 |
|---|---|---|
| `ea signal file missing/unreadable` | EA 读不到 `*_ea_signal.json` | 检查 Python 同步是否运行、MT5 Files 路径、`SignalLevelToken` 和文件名 |
| `ea signal file has no valid enter` | `*_ea_signal.json` 存在，但不是有效 `enter` 信号 | 打开 JSON 看 `status/reason/signal.action` |
| `bsp fallback disabled in live` | live 模式不允许从 `bsp_flow.json` 回退交易 | 正常保护；实盘默认只交易 `ea_signal.json` |
| `bsp flow missing/unreadable` | 回退模式下读不到 `*_bsp_flow.json` | 检查同步输出和文件名 |
| `bsp flow has no valid enter` | `bsp_flow.json` 存在，但没有可交易 `enter` | 当前 BSP 无进场信号 |
| `signal loaded` | 已从 `ea_signal.json` 读到有效信号 | 后续仍可能被过期、点差、价格偏离、保证金等风控阻断 |
| `fallback signal loaded` | 已从 `bsp_flow.json` 回退读到有效信号 | live 默认不会出现，除非 `AllowBspFlowFallbackLive=true` |
| `signal expired` | 信号过期 | 检查同步频率、服务器时间、`expire_minutes` |
| `symbol mismatch` | JSON 品种与图表品种不一致 | 换图表或修正 symbol |
| `spread blocked` | 点差超过限制 | 调大 `MaxSpreadPoints` 或等待 |
| `entry deviation blocked` | 当前价格离信号价太远 | 等新信号，或按品种调大限制 |
| `margin blocked` | 新单会导致总保证金超过 equity 上限 | 减少品种/仓位，或调整 `MaxMarginUsagePercent` |
| `same side position exists` | 同方向已有仓位 | 等仓位结束或手动处理 |
| `already executed` | 同一 `signal_id` 已执行 | 正常去重 |
| `order failed retcode=...` | MT5 下单失败 | 查 Experts 日志和券商限制 |

---

## 10. 事实边界

这套 EA 只解决“按项目信号执行交易”的工程链路，不证明策略盈利。

盈利能力要通过：

- 固定样本回测
- walk-forward
- demo 实盘跟踪
- 滑点/点差/成交失败统计

单独验证。
