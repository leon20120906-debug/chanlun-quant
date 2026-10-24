# A股8个主要指数 1分钟结构日报

唯一入口：

```powershell
python scripts/run_a_share_major_indices_daily_analysis.py `
  --trade-date 2026-08-03
```

省略 `--trade-date` 时，入口按 Asia/Shanghai 当前时刻和交易日历解析最近已闭合的 OPEN 日；显式未来日期或当日 15:00 前的 OPEN 日会 fail-closed。

严格离线复查：

```powershell
python scripts/run_a_share_major_indices_daily_analysis.py `
  --trade-date 2026-08-03 --no-refresh
```

## 固定口径

日报固定覆盖 `sh.000001` 上证指数、`sz.399001` 深证成指、`sz.399006` 创业板指、
`sh.000688` 科创50、`sh.000300` 沪深300、`sh.000905` 中证500、`sh.000852` 中证1000、
`sh.000016` 上证50。数据入口是 TDX `instrument=index`，基础级别为 1M；不经过股票
`normalize_stock_meta`，不调用 5018 只股票 supervisor。

每个指数只使用请求交易日 15:00 前已经闭合的 1 分钟K线。结构链固定为：Rust L0 →
`build_l0_to_l4_delivery` → `prepare_official_same_level_bundle` →
`validate_l0_to_l4_sidepath_bundle` → official BSP。日报不移植 Ver5 把 L1 端点当买卖点的旧规则。

## 产物

成功运行的产物位于：

```text
var/a_share/major_indices/runtime/<trade-date>/<run-id>/
├─ manifest.json
├─ analysis.json
├─ report.md
├─ report.html
├─ overview.png                 # 2×4 总图
├─ charts/*_official.png        # 8 张独立图
└─ structures/*_official_bundle.json
```

只有 8/8 指数成功、交易日历状态为 `OPEN` 时，才原子更新
`var/a_share/major_indices/latest_success.json`（并保留
`state/latest_success.json` 镜像）。`CLOSED` 写 `SKIPPED`；`UNKNOWN`
按 fail-closed 写 `FAILED_PREFLIGHT`；失败运行不会提升成功指针。入口不发送 Telegram。

`analysis.json` 只保存摘要、结构文件路径/哈希和闸门结果，不嵌入原始K线或完整结构，避免失败运行产生超大文件。绘图、报告、复制或校验异常会落为 `FAILED_ARTIFACTS`，不会留下 `STARTED`。

图例中 L0 为细线，L1-L4 分色；confirmed 使用实线，`boundary_pending` 使用灰色虚线，
`LIVE_TAIL_OPEN` 使用半透明虚框；BSP 事件按 confirmed/watch/history 分区。
图片中文使用楷体（KaiTi）设定，英文和数字使用 Times New Roman 设定。

## 限制

当前 daily snapshot 不发布未经 causal outbox 验证的实时 2B/2S；历史形态不等价于实时
因果信号。日报是结构审计和下一交易日观察资料，不是自动下单指令。
