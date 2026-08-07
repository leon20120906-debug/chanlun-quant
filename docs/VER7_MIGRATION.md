# chan.py_ver7 迁移与运行架构

## 唯一事实源

- 行情/K线、L0 原子线段：Rust 主流程。
- L0 同级别走势与 L1-L4：`same_level` 引擎。
- L1-L4 中枢：从同级别引擎各层正式线段重新计算。
- legacy L1/L2 只能作为 shadow 比较，不得与 sidepath 正式结果混发。

## 引擎模式

- `legacy`：保留 ver6 L1/L2，旁路不运行。只用于回退。
- `shadow`：legacy 正式发布；旁路在每个 symbol job 内运行但只写隔离目录。
- `sidepath`：旁路 L0→L4 是唯一正式高层级结果；失败即 job 失败，不静默回退。

ver7 默认使用 `sidepath`：同级别引擎已经通过独立 500 段真实样本、输出合同和主任务集成测试，
因此 L0→L4 现在直接作为正式结果。`shadow` 与 `legacy` 只保留为诊断和紧急回退开关，
不得在同一个 symbol job 中混发两套正式 L1/L2。

## 数据流

```text
MT5行情 → K线缓存/增量计划 → Rust L0尾部计算 → L0拼接
  → higher_level_engine
      legacy: 旧 L1/L2
      shadow: 旧 L1/L2正式 + L0→L4隔离审计
      sidepath: L0→L4契约验证 + 原子正式发布
  → MT5 JSON / manifest / health
```

## sidepath 增量语义

行情抓取、K线缓存和 Rust L0 仍按增量调度。L0→L4 当前对完整 L0 重新计算；这是为了允许尾部边界变化，不能谎称为递归增量。输入与算法 revision 未变化时允许 cache hit。

## 发布纪律

1. 完整 bundle 先通过 `validate_l0_to_l4_sidepath_bundle`。
2. 所有目标文件先写同卷 stage。
3. 再替换 canonical 文件。
4. 失败时不回退到 legacy；保留上一代可用文件和错误状态。
5. `pending` 只用于显示，不得投影为正式高层级 segment。

## 切换验收

- 全部配置品种均有 L0 输入，无 symbol/stub skip。
- severe anomaly = 0。
- L0-L4 方向交替、来源索引连续、无越界。
- 固定 XAUUSD/EURUSD/NZDUSD 500 段 golden 通过。
- MT5 segment/center 文件合同通过。
- shadow 连续运行后，人工确认 HTML 与认可规则一致。

## 当前状态

- 默认 `higher_level_engine=sidepath`。
- 行情抓取、K线缓存、Rust L0 和增量计划仍由原稳定主流程负责。
- 每轮在完整拼接后的 L0 上重新计算 L1-L4，避免尾部变化污染历史边界。
- 正式发布前执行同级别 bundle 契约；失败时 symbol job 失败且禁止静默回退 legacy。
- 旧 `chan_bsp.live` / `*_bsp_live.json` / MT5 EA 接入已退役。当前只用 official L0-L4 bundle 生成本地 `bsp_events` 供人工与规则验收；不向 MT5 发布 BSP/EA 数据。待新BSP系统验收后另行设计MT5合同。
