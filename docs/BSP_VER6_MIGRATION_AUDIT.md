# ver6 → ver7 买卖点迁移审计

## 结论

ver6 当前周期任务实际使用 `src/chan_bsp` 的 `bsp_live` 链路，不是 legacy
`pychan.CBSPointList/SegBSP`。ver7 只迁移其可复用的力度比较、L1 候选/L0
定位和渐进 WATCH 思想；不复制 ver6 的自建中枢、时间包含父子关系、L2 硬否决
或 EA 输出。

## 已迁移的规则原则

1. 目标级别固定为 L1；L0 只定位关键 L1 走势内部的结束证据。
2. MACD 严格比较同向完整腿的柱面积及 DIF/DEA 极值，不替代趋势、中枢和价格
   新高/新低。
3. 一、二、三类点不等待关键回试/末端 L1 之后的额外一根 L1。
4. 当前 closed-bar prefix 每次重新计算 BSP/MACD；official 结构没有变化时只允许
   复用 validated L0-L4 bundle。
5. 活动 L1 尾部提前进入 WATCH，但 `boundary_pending` 不得独立完成正式信号。

## 明确拒绝照搬的 ver6 行为

| ver6 行为 | ver7 处理 |
|---|---|
| 在 BSP 模块内重新计算/合并 L1 中枢 | 禁止；只读 validated `centers_by_level` |
| 按时间包含关系选择 L0/L1/L2 | 改用 official direct-child/root provenance |
| 单中枢盘整背驰归入正式一类点 | 只能是“类一”研究语义 |
| 二类点等待 `leave → return → confirm` 三根 L1 | 删除额外 confirm；return 内 L0 完成即具备正式确认资格 |
| 二买必须高于一买、二卖必须低于一卖 | 只作为质量/风险，不否定结构 |
| 三类边界必须严格 `>`/`<` | 边界接触成立；重新进入才失败 |
| “离开段不背驰”作为三类硬条件 | 只作为质量标签 |
| L2 方向直接否决 L1 买卖点 | L2 定义背景；L3/L4 只调风险 |
| `fresh=30min` 代替因果首次可见 | 使用 prefix journal、双时钟、回填隔离和稳定 signal ID |
| 直接输出 EA | 人工验收前禁止 |

## ver6 二类点缺陷

ver6 `l1_second_class_events._second_class_event_from_anchor` 要等 return 后的
confirm L1 才建立事件，但事件仍绑定 return 段；生产 `l1_candidates` 又只提升
绑定最新 L1 段的事件。因此真实 `bsp_live` 二类点基本不可达。ver7 不把该行为
当作正确基线。

正式 ver7 2B/2S 仍必须引用
`realtime_first_class_anchor_ledger`，也不是 ver6 `T2/T2S` 的逐项复刻。

## 当前在线时点

- `prospective_tail`：只从最后 confirmed L1 边界之后的 official L0 suffix
  `boundary_pending` 构造。
- `WATCH_L1`：一类使用冻结的两中枢核心上下文；二类使用实时一类锚点；三类
  使用稳定中枢内容指纹。
- `WAIT_L0_CONFIRM/READY_NOW`：必须由正式 detector 和 official L1→L0
  provenance 接管。
- `TRIGGERED/EMITTED`：只在当前闭合 K 前缀首次 READY 时进入本地 audit outbox。
- 最终结构后来新增的旧点固定为 `BACKFILLED_HISTORICAL_ANCHOR`。

## 未完成的语义证明

official L1 segment 尚未被证明总是等价于原文“完整次级别走势类型”；
official L0 segment 也未被证明等价于更低级别完整走势。因此当前 L0 结束确认
必须标为“工程定位证据”，不能宣称已完全复刻原文区间套。

## ver6实体补充审计

ver6生产链路中的一、二、三类点同样没有独立的“完整走势类型”对象：

- L0是Rust `CSeg<CBi>`线段；
- L1由 `run_alternating_group_flow_from_l0_segments` 将若干L0线段分组投影；
- 一类的previous/current leg、二类的leave/pullback/confirm、三类的
  departure/return都是一个或多个L1工程segment；
- ver6没有对这些腿执行 `movement_type`、`end_reason` 或完整走势类型资格检查。

因此，ver6能迁移的是位置关系、首次回试、力度比较及L0定位思想，不能把
“一根L1 segment等于原文完整次级别走势类型”这一隐含假设迁入ver7。

ver7新增逐腿 `movement_proxy_qualification` 只证明official direct-child闭合、
内部中枢密度及趋势/盘整代理类型。它保持
`claims_original_text_equivalence=false`，当前只读审计，不用来重开或补发历史
信号。
