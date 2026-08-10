# L1 BSP 当下决策合同

## 1. 目标与非目标

本合同只回答一个问题：

> 每根基础 K 线收盘时，只使用该 K 线及以前的数据，系统当下是否首次形成可执行的 L1 买卖点信号？

目标交易级别固定为 L1：

- L1：定义一、二、三类买卖点及其当前观察窗口；
- L0：在当前 L1 关键走势内部完成区间套定位；
- L2：提供中枢关系定义的趋势背景与当前阶段；
- L3/L4：只调整风险，不改写 L1 买卖点是否成立；
- 基础 K 线：知识时间和决策时钟。

以下内容不是实时交易信号：

- 最终快照后来新增的历史买卖点；
- 仅在最终 L1/L2 重划后才能成立的历史结构；
- 当前处理前缀中从未进入观察或确认状态的回标点；
- 离线补算、首次启动和规则升级时扫描得到的旧事件。

这些内容只能进入 `historical_annotations`，永久不得进入推送或 EA。

## 2. 结构事实与活动假设必须分离

### 2.1 Official confirmed structure

本层在在线输出中的固定名称为 `official_confirmed`。

`official L0-L4 + centers_by_level + provenance + revisions` 仍是唯一正式结构源。

当前递归合同是：一个已确认的本级 `walk` 投影为高一级的一根原子 `segment`；
`boundary_pending` 不进入更高一级。该事实源负责：

- 已完成结构；
- 中枢和走势背景；
- 父子级 provenance；
- 最终结构审计。

当前项目实体映射必须明确区分：

| 项目实体 | 工程含义 | 是否自动等于原文完整走势类型 |
|---|---|---|
| official L0 segment | 输入根原子线段，一段只对应一个 root L0 idx | 否 |
| L0 confirmed walk | `final_units[unit_type=walk]`，通常由奇数个 L0 segment 和重叠结构组成 | 不能无条件认定 |
| official L1 segment | 一个 L0 confirmed walk 的直接投影，保留完整 root provenance | 仅在通过原文语义资格检查后可作为完整次级别走势 |
| L0 boundary_pending | 尚未形成合法 confirmed walk 的活动边界 | 否，只能作为实时尾部假设来源 |

原因是当前 classifier 仍存在受控单段转折等工程例外；这些输出可以满足 official
递归合同，但未必满足原文“至少含中枢的完整次级别走势类型”语义。

### 2.2 Provisional active-tail hypothesis

本层在在线输出中的固定名称为 `prospective_tail`。

实时判断必须另有一个只读前瞻层：

- 从最后一个 official confirmed 边界开始；
- 只读取当前已收盘前缀中的 L0 尾部；
- 临界范围只能由最后一个 confirmed L1 边界之后、且不超过当前 decision cutoff 的 `boundary_pending`/活动 L0 构成；
- 构造可撤销的当前 L1 走势假设；
- 只输出 `WATCH/WAIT_L0_CONFIRM/PROVISIONAL_L0_READY/CANCELLED` 等候选状态；
- `PROVISIONAL_L0_READY` 只表示当前活动尾部内部已出现严格 L0 定位证据，
  固定为 `formal_bsp=false`、`RESEARCH_ONLY`、`trigger/delivery=BLOCKED`，
  不得映射为正式状态机的 `READY_NOW`；
- 禁止写回 official levels、centers 或 provenance。

这个前瞻层不是第二套正式 L1 划分。它只是模拟人工面对未完成走势时维护的当下假设。

`prospective_tail` 本身还不是公开的买卖点观察。公开观察必须经过
`watch_stage_eligibility`：

- `PREWATCH`：L0 尾部尚未形成 official L0 中枢核心，只保留在
  `prewatch_tail_setups`，不得进入日报 `watch`；
- `READY`：当前 tail 内已经存在由本项目 same-level classifier 产出的
  official L0 movement center core，才可进入 `prospective_tail_setups`；
- 单根或仅若干尚未形成 L0 中枢核心的 L0 线段，不得提示“可能出现买卖点”。

进入 `prospective_tail_setups` 后仍只是生长态。它必须继续经过 L1→L0
区间套和严格 L0 定位证据检查，不能因为通过观察门槛而成为正式买卖点。

每个被当作“完整次级别走势”的输入还必须显式携带：

```text
chan_movement_qualified
chan_movement_qualification_reasons
```

`chan_movement_qualified=true` 至少要求：

- 不是单段转折例外；
- 满足本级最小段数与连续性；
- 存在对应中枢/走势类型证据；
- 来源和结束证据在当前 cutoff 已完整；
- strict audit 没有失败。

未通过资格检查的 walk/segment 可以作为结构背景或 WATCH 证据，但不得单独完成一、二、三类买卖点的“完整次级别走势”条件。

### 2.3 独立 MACD 面积×2 实时预警层

本层固定名称为 `macd_early_warning`，它是**独立于正式 BSP 状态机**的本地实时预警层，不改写
`official_confirmed`、`prospective_tail`、正式 1/2/3 类点或 interval nesting 的定义。

它当前只做两件事：

- 在活动 C 腿尚未形成正式点时，给出
  `1B?/1S?/2B?/2S?/3B?/3S?` 型的可撤销预警；
- 当上下文属于正式二类点或三类点时，只作为 **L0 末端定位辅助证据**，不得改变二类/三类的结构定义、
  leave/return 资格、首次回试资格或中枢资格。

统一约束：

- 只允许使用**已收盘 prefix** 的 MACD 与价格数据；
- 当前 MACD 参数固定为 `24 / 52 / 18`；
- A 腿与活动 C 腿必须位于同一 prospective L1 hypothesis 的 critical provenance
  下；A/C 指标必须绑定同一个 `macd_revision`，observation 绑定当前
  `snapshot_revision` 和独立 warning rules revision；
- 价格侧必须先满足：买侧活动 C 腿创新低，卖侧活动 C 腿创新高；
- 力度侧必须同时满足：
  - `2 * abs(C.macd_area) < abs(A.macd_area)`；
  - C 的同方向柱峰严格小于 A 的同方向柱峰；
  - 当前最新已收盘方向柱严格低于 C 腿此前柱峰，即
    `histogram_peak_rolled_over=true`；
- 活动 C 腿允许仍处于当前 prefix 尾部，因此本层天然 `revocable=true`；
- 任一后续 prefix 只要 provenance、revision、价格创新高低关系、面积关系或峰值关系被改写，
  预警就必须撤销；同一稳定 prediction 后来重新满足时，以新的
  `episode_seq` 重开并生成不同的幂等本地 alert ID。

本层状态机与正式 BSP 物理隔离：

```text
observation.status = READY
-> PREDICTION_VISIBLE
-> PREDICTION_REVOKED | PREDICTION_EXPIRED
```

其中：

- `READY/PREDICTION_VISIBLE` 只表示**活动 C 腿在当前已收盘 prefix 下满足面积×2预警条件**；
- 首个回放 prefix 已存在的 warning 记为 `is_backfilled=true`，不生成 alert；
- 它不得映射为正式 `WATCH_L1 / WAIT_L0_CONFIRM / READY_NOW / TRIGGERED / EMITTED`；
- 它不得进入正式 `current_decision`、`outbox`、`realtime_first_class_anchor_ledger`、
  EA、MT5 执行适配器或任何正式下单通道；
- 它只能作为本地人工审计与可撤销定位证据。

## 3. 双时钟与因果约束

### 3.1 决策时钟

实时决策以最后一根**已收盘基础 K 线**为时钟，不能只使用 `root_l0_idx`。

每次观察必须携带：

- `as_of_bar_seq`
- `as_of_bar_close_time`
- `generation_seq`
- `snapshot_revision`
- `rules_revision`

任何证据的来源 K 线都必须满足：

```text
source_bar_seq <= as_of_bar_seq
```

### 3.2 结构时间与知识时间

每个候选或信号至少记录：

- `anchor_time`：结构极值或回试位置；
- `first_seen_time`：第一次进入观察状态；
- `evidence_complete_time`：最低层证据完成时间；
- `signal_time`：真正发出信号的时间；
- `decision_cutoff_time`：本次决策的数据截止时间；
- `first_seen_generation`；
- `is_backfilled`。

只允许在下列条件同时成立时发出交易信号：

```text
is_backfilled == false
signal_time == decision_cutoff_time
previous_state != READY_NOW
current_state == READY_NOW
```

`anchor_time` 可以早于 `signal_time`，但不得冒充 `signal_time`。

## 4. 实时状态机

每个独立 setup 使用追加式状态变化：

```text
IDLE
-> WATCH_L1
-> WAIT_L0_CONFIRM
-> READY_NOW
-> TRIGGERED
-> EMITTED
-> ACTIVE
-> EXPIRED | INVALIDATED
```

信号发出前：

- L1 前提被破坏：`CANCELLED`；
- 当前力度超过可比段，背驰假设被否定：`CANCELLED`；
- 三类回试重新进入中枢：`CANCELLED`；
- 候选被新结构替代：`SUPERSEDED`。

信号发出后不得删除或改写“当时确实发出”的事实。后续只能追加：

- `STRUCTURE_REVISED`
- `INVALIDATED`
- `EXPIRED`

最终快照新增但实时 journal 中从未出现的结构，标记为：

```text
BACKFILLED_HISTORICAL_ANCHOR
```

该状态没有到 `READY_NOW` 的转换。

首次启动或规则升级的 warmup 只能把**仍位于当前闭合 prefix 尾部**的未完成候选
恢复为在线 setup。具体要求 `analysis_state=STRUCTURAL_CANDIDATE`、
L0 尚未确认且 `locator_confirmation.is_current_snapshot_tail=true`。
最终快照中已经远离当前尾部的旧 `STRUCTURAL_CANDIDATE` 必须直接进入
`BACKFILLED_HISTORICAL_ANCHOR`，不得以 `WAIT_L0_CONFIRM` 进入开放 setup；
即使后续 revision 把它改成 READY，也不得产生实时信号。
该约束不是只在 warmup 检查：任何已经开放的正式 setup，只要后续prefix仍返回
未确认结构、但 `is_current_snapshot_tail` 不再为 true，就必须立即
`CANCELLED` 并转入历史注释；禁止让已经离开当前决策尾部的旧候选继续等待。

### 4.1 正式发布门与规则升级迁移

当前正式规则版本为
`chan-l1-bsp-history-all-families-current-nesting-l0-movement-v10`。v10 使 v9 持久化
状态失效：旧 setup、一类账本和 L0 转折账本在重启时取消或忽略，并强制 warmup；
不允许用最终快照补发旧信号。v10 固化以下不可绕过的在线约束：

1. `bsp_events.events` 与 `prospective_tail_setups` 必须保留物理 source lane；
   只有 formal lane 中通过 `chan_bsp_event_v1`、有效 `event_revision`、匹配
   `bsp_rules_revision` 的事件才可能进入 `READY_NOW`；
2. `is_prospective=true`、`formal_bsp=false`、观察候选、`trigger=BLOCKED`
   或 `delivery=BLOCKED` 永远不能进入正式发布分支；
3. 正式 `CANCELLED`、`SUPERSEDED`、`BACKFILLED_HISTORICAL_ANCHOR` 和
   `EMITTED` 都是永久 tombstone；同一 hypothesis 后来重新出现不得重开。
4. `rules_revision` 变化时，所有未完成旧 setup 先追加
   `CANCELLED(reason=rules_revision_changed)`；新规则第一根prefix强制warmup。
   已经READY的旧结构只能进入 `BACKFILLED_HISTORICAL_ANCHOR`，不得补发；
5. `locator_confirmation.confirmed_at`、`trigger.triggered_at` 必须
   `<= decision_cutoff_time`；关键腿、中心核心、locator及顶层暴露的全部
   root provenance 必须 `<= bundle.as_of_root_l0_idx`；
6. 当 `locator_confirmation.is_current_snapshot_tail=true` 且状态已确认时，
   `evidence_complete_at_root_l0_idx` 必须等于当前bundle cutoff。单独把历史点的
   `is_current_snapshot_tail` 改成true不能通过发布门；
7. L0确认必须显式 `is_sure=true`；缺失 `is_sure` 不得按已确认处理。唯一例外是
   正好位于当前cutoff的活动末端腿，它只能按
   `ACTIVE_CURRENT_PREFIX/revocable=true` 提供工程定位证据。
8. `macd_early_warning` 是独立预警 lane。即使 observation 达到 `READY`，也固定
   `formal_bsp=false`、`trigger=BLOCKED`、`delivery=BLOCKED`、
   `execution_authorization.status=BLOCKED`，不得混入正式发布分支。
9. 历史一、二、三类买卖点统一进入 `historical_morphology`。形态检测阶段不得
   调用区间套；历史事件固定 `interval_nesting.status=NOT_REQUIRED`，不得补发。
10. 历史二类可以引用历史一类形态锚点；当下二类必须引用持久化的实时一类锚点，
    或引用前一 prefix 已验证的 `causal_l0_trend_turn_evidence` 工程锚，并继续
    经过当前关键腿的区间套和 L0 定位确认。
11. 当下一、二、三类结构候选统一进入 `current_growth` 后才允许评估区间套；
    单个尚未形成 official L0 走势的活动尾段只能进入 `PREWATCH`。

### 4.2 official 合同失败前缀是因果屏障

某根基础K线已经收盘，但该prefix的official结构或BSP合同未通过时，不能跳过该
prefix并在下一根恢复旧setup。系统必须：

1. 将该闭合bar写入 `blocked_observations`，保存clock、失败原因、验证错误和结构
   revision；`last_clock`仍须推进；
2. 正式层所有未终结setup立即
   `CANCELLED(reason=blocked_official_bundle_contract_failure)`，形成永久
   tombstone；
3. 下一根合同通过的prefix强制warmup。已经READY或已经完成的结构只能进入历史
   注释；只有该恢复prefix上全新的、仍未完成且位于当前尾部的hypothesis可以重新
   建立WATCH；
4. 正式outbox和实时一类锚点台账均不得跨该gap补写；
5. official结构缓存的revision与payload必须原子绑定。合同失败的revision也是一次
   已观察revision，必须成为当前缓存键；不得让失败payload覆盖内存bundle却保留上一个
   成功revision作为缓存键，否则结构恢复到旧revision时会错误复用失败payload；
6. `bsp_events.status != ok`，或其 `input_validation.passed != true`时，
   replay层必须在调用observer前写入
   blocked observation。不得依赖observer抛异常来终止整个连续回放；
7. 若最后一个闭合prefix被阻断，最终对账必须停在该屏障时钟。禁止拿屏障之前的旧
   bundle在合成的终点时钟上执行`reconcile_final`。

原因是失败prefix内结构可能已经消失、修订、完成或失效；保留旧setup等同于把
“没有观测到变化”误当成“结构没有变化”，不满足无未来函数合同。

## 5. 三类 L1 setup 的当下合同

### 5.1 一类买卖点

严格 L1 一买的观察前提：

1. 已确认的 L1 历史结构构成下跌趋势；
2. 至少有两个同级别、同一父走势下、价格区间不重叠的正式中枢；
3. 当前活动尾部是末端向下走势假设；
4. 当前尾部已经创新低；
5. 当前尾部相对前一同向可比走势出现力度衰竭候选；
6. 进入该尾部内部，在 L0 寻找当下完成的背驰定位。

一卖完全镜像。

MACD 只提供力度证据，不替代趋势、中枢、创新高低和可比走势范围。

#### 5.1.1 一类点的 boundary-pending 提前观察

正式一类点仍只能使用 `final_parent_provenance`；未定稿父段不得完成
`1B/1S`。但是，为避免等到 L2 父段定稿后才第一次提示，online observer 可以在
当时 prefix 的 official `boundary_pending` 父单元内输出隔离的
`PROSPECTIVE_TAIL_WATCH`：

1. 只接受 delivery 生成并可按内容重新验算的
   `parent_scope_fingerprint`，同时核对父级别、连续子段、完整 root provenance、
   父方向和 suffix/both 边界；不得按滚动 `parent_segment_idx` 或
   `parent_trend_id` 绑定；
2. pending 父单元内的两个中枢均可能被强制标记为
   `LIVE_TAIL_OPEN`；它们可以共同构成可撤销的趋势观察上下文，但不能成为正式趋势
   中枢证据；
3. 第二中枢之后的活动尾部必须方向与两个不重叠中枢的推进方向一致、端点及 root
   连续，并已创新高/低；
4. 活动尾部内部若最后两根同向可比 L0 腿已创新高/低并出现严格 MACD 力度背驰，
   且末端 root 正好等于当前 cutoff，可以标记
   `readiness=PROVISIONAL_L0_READY`；这只是当下的工程定位，活动 L0
   `is_sure=false` 时固定 `revocable=true`；
5. 输出固定 `formal_bsp=false`、`WATCH_ONLY/RESEARCH_ONLY`、
   `trigger=BLOCKED`、`delivery=BLOCKED`。父段、中枢或活动 L0
   在下一 prefix 改写时，journal 必须取消或替代该 WATCH，禁止补发；
6. 只有后续 prefix 的 official 结构转为稳定 final parent，且正式中枢、完整关键
   L1 腿及当下 L0 证据全部满足正式合同，才允许走正式一类点路径。pending WATCH
   本身不提供 realtime 一类锚点。

### 5.2 二类买卖点

历史二买是目标级别形态事实：它可以引用同一正式快照内已经确认的一买形态锚点，
记录一买后的第一次同级别离开及第一次同级别回试，不要求 L0 区间套，且只能进入
`historical_morphology`。

当下二买优先引用 `realtime_first_class_anchor_ledger` 中此前当时真实识别的 L1 一买：

1. 一买后第一个完整次级别上行；
2. 随后的第一个完整次级别向下回试；
3. 在该回试内部由 L0 确认结束；
4. 二买低于、等于或高于一买只改变质量和风险，不改变二买结构定义。

当没有同级一类锚时，允许保守的小转大工程路径，但正式观察锚只能来自**前一
prefix 已入账且仍为 ACTIVE、`is_backfilled=false` 的
`realtime_l0_trend_turn_anchor_v1`**。当前结构必须重新按稳定 source
fingerprint 唯一绑定到 confirmed、同方向且仍为
`qualify_official_leg()=QUALIFIED_PROXY/trend` 的 L1 腿；旧 locator 在新
prefix 中不再是 current tail、或无关全局 revision 增长，都不能单独使该锚失效。
随后只取该锚之后相邻的完整反向 departure 与**第一次**相邻 return，且 departure
必须是当前最后一个 confirmed L1 腿。该锚的
`anchor_kind=causal_l0_trend_turn_evidence`，不是低级别一类点，不得写入一类
账本或独立信号。最终快照后来补出的一类点或小转大锚均不得反向补发实时二类。
一卖完全镜像。

小转大 observer 先经过同一 `prospective_tail` 的 L0 movement gate：没有
official L0 center core 时只进入 `PREWATCH`，`readiness.status` 固定为
`WAIT_L0_MOVEMENT_CORE`；形成 core 后才进入 `WATCH`，并复用当前 L0 locator
readiness。MACD 面积乘二的 PREWATCH/WATCH 预警不能替代上述任一正式锚。

同一 prospective tail 同时出现两种锚时，validated realtime first-class
anchor 优先；小转大 setup 必须追加 `SUPERSEDED`（原因
`same_level_realtime_anchor_replaced_causal_setup`），而不是伪装成新的同一
候选。候选从后续 prefix 消失则追加 `CANCELLED`；独立 MACD warning 的撤销仍
使用其 warning journal 的 `PREDICTION_REVOKED`，不得混入正式 BSP 状态机。

正式二类锚点规则不变。对于已经存在实时正式一类锚、且第一个反向离开 L1
已经确认、第一次回试仍为活动 L1 尾段的情况，online observer 可以使用与一类/三类
相同的活动 L0 严格背驰定位，输出
`PROVISIONAL_L0_READY`。该记录固定 `formal_bsp=false`、
`RESEARCH_ONLY`、`trigger=BLOCKED`，直到第一次回试正式成为已确认 official L1
结构；它不能替代正式二类点，也不能选择第二次、第三次回试。

职责边界必须固定：`chan_bsp.online.second_class_observer` 只负责上述活动回试
WATCH/工程提前定位；当第一次回试在当前 prefix 直接成为 confirmed official L1
时，正式 2B/2S 必须由 `chan_bsp.second_class.detect_second_class_events` 在
`chan_bsp.bundle` 的同一 prefix 构建过程中检出。调用方不得只运行 prospective
observer 并据此宣称覆盖了正式二类点，否则会把完整回试看晚一拍。

### 5.3 三类买卖点

三买观察前提：

1. 冻结当时已经确认的最近 L1 中枢 `[ZD, ZG]`；
2. 一个完整次级别走势向上离开中枢；
3. 跟踪第一次完整次级别回试；
4. 回试低点不跌破 `ZG`；
5. 回试内部 L0 当下确认结束。

三卖完全镜像。

不得依赖未来才写入的最终 `center.leave_seg_idx` 回填历史离开/回试关系。离开和回试都必须证明为完整次级别走势，不能退化为任意两根折线。

### 5.3.1 三类点活动回试的工程提前定位

当 official 中枢尚处于 `LIVE_TAIL_OPEN` 或
`PARENT_BOUNDARY_NO_LEAVE`，正式三类点仍不成立；但可以在物理隔离的
`prospective_tail` 中观察第一次活动回试：

1. official L1→L2 递归结果若把当前尾部标为 suffix/both
   `boundary_pending`，delivery允许在这个**当时prefix内可见的官方父单元**中用同一
   center scanner重扫，并把结果放入唯一 `centers_by_level`，但强制
   `LIVE_TAIL_OPEN`、`parent_pending=true`、`is_sure=false`、
   `eligible_for_leave_based_bsp=false`；不得使用后来prefix改写后的L1边界回填；
2. 中枢核心成员、末端离开段必须已确认，且活动回试与离开段方向相反、端点及
   root provenance 连续；
3. 三买活动回试全过程低点必须 `>= ZG`；三卖全过程高点必须 `<= ZD`，
   任一当前prefix重新进入中枢立即取消；
4. 活动回试内部只使用不超过当前闭合K线cutoff的L0段，要求最后两根同向可比腿
   创新低/高并出现严格MACD力度背驰；
5. 若回试尚未形成official L1，`projection_layer=prospective_tail`；若回试已经是
   当前cutoff结束的confirmed L1、但所属L2父单元仍
   `boundary_pending`，使用
   `projection_layer=live_center_confirmed_first_return`。后者仍然可撤销，
   不能解释为正式L1父结构已完成；
6. 满足时只标记 `PROVISIONAL_L0_READY`，同时记录
   `readiness_basis=STRICT_L0_DIVERGENCE`、`first_return_ordinal=1`、
   `projection_layer`、`revocable`、MACD/snapshot/rules
   revisions；
7. 该事件固定 `formal_bsp=false`、`semantic_mapping.status=engineering_only`、
   `actionability=RESEARCH_ONLY`、`trigger/delivery=BLOCKED`。

三类在线 hypothesis 不使用会增长的未确认父段全文作为身份。它冻结：

- 父段首个L0原子的内容指纹；
- 中枢核心L0原子的内容指纹；
- 中枢级别、父级别、`ZD/ZG`；
- 离开段source fingerprint和首次回试起点。

父段尾部继续增长只更新完整 `parent_fingerprint` 审计字段，不改变 hypothesis；
父段起点或中枢核心发生revision才产生新身份。正式 `LEFT_INSIDE_PARENT` 事件使用同一
冻结身份与早期prospective setup对账，同时保留最终父段全文指纹供结构审计。

原因是活动 `boundary_pending` 尚不是已确认完整L1首次回试，且official L0/L1实体与
原文完整次级别走势类型的等价性尚未证明。只有后来中枢成为
`LEFT_INSIDE_PARENT`、首次回试成为已确认official L1段、正式third detector及L0
确认均在当前prefix通过，才能进入正式 `READY_NOW`；早期定位不得补发历史信号。

真实连续prefix验收已覆盖父段改写：在
`2026-07-14 01:01` 的当时prefix中，L1 101–106仍属于official
L2 suffix `boundary_pending`，系统可见一个
`LIVE_TAIL_OPEN` 3S WATCH；`01:08`新增L0后L1边界被改写，该WATCH按新prefix
进入`CANCELLED`，正式结构后来出现但仍只作历史回填。该回放为0次未来函数违规、
0次发布，证明提前WATCH没有被升级成补发信号。

## 6. L0 最低层确认口径

当前第一阶段采用保守口径：

- 决策只在基础 K 线收盘后运行；
- L0 确认证据必须完全位于当前 L1 关键走势来源范围内；
- L0 末端同向可比走势的力度背驰必须绑定具体 provenance 和 MACD revision；
- 只有证据在当前 `as_of_bar_seq` 首次完成，才能从 `WAIT_L0_CONFIRM` 进入 `READY_NOW`；
- 不等待 L1 关键走势范围以外的新 L0 反转段。

限制：项目当前尚未证明“一根 official L0 segment 等价于原文中的完整次级别走势类型”。在完成实体映射审计前，本合同把 L0 末端背驰称为**工程定位证据**，不得宣称其已与原文区间套完全等价。

如果需要进一步压缩延迟，后续只能增加更细粒度结构（子周期或 tick），不能读取未来 K 线。

## 7. 输出隔离

### 7.0 当前验收阶段的执行授权

正式结构事件、当下触发时钟审计和交易执行是三个不同层次。当前允许
`chan_bsp_event_v1` 在真实连续 prefix 中进入
`READY_NOW -> TRIGGERED -> EMITTED`，目的仅是记录首次观察、证据完成和信号
延迟；这条 `outbox` 固定为 `LOCAL_AUDIT_ONLY`，不是下单队列。

在以下两项同时完成以前，事件必须携带：

```text
actionability.status = LOCAL_AUDIT_ONLY
execution_authorization.status = BLOCKED
execution_authorization.local_audit_allowed = true
execution_authorization.ea_export_allowed = false
delivery.status = LOCAL_AUDIT_PENDING
```

阻断条件为：

1. 人工 HTML 验收尚未记录为通过；
2. official segment 与原文完整次级别走势类型的实体等价性仍为
   `engineering_only`。

因此 `TRIGGERED/EMITTED` 在当前阶段只描述**当时前缀中的项目规则检测时钟**，
不得解释为可执行交易指令。`latest_triggered_event` 只保留给真正取得执行授权的
事件；当前新鲜结构触发另放在 `latest_local_audit_triggered_event`。
EA adapter 必须同时验证顶层 `execution_policy`、事件
`execution_authorization`、人工验收状态和语义等价状态；任何字段缺失均 fail
closed。

在线系统的输出必须分成：

```text
current_decision
market_structure_snapshot
open_setups
signal_journal
outbox
historical_annotations
macd_early_warning_state
macd_early_warning_journal
macd_early_warning_alerts
```

- `current_decision`：只回答当前收盘 K 线是否首次产生信号；
- `market_structure_snapshot`：连续回答当前已收盘价相对最后一个已确认正式
  L1 中枢的位置，以及与该中枢稳定身份绑定的项目三买/三卖事件状态；
- `open_setups`：供人工审核当前 WATCH；
- `signal_journal`：追加式保存当时实际状态变化；
- `outbox`：只接收首次 `READY_NOW -> EMITTED`；
- `historical_annotations`：最终结构回标，物理隔离于交易发布。
- `macd_early_warning_state`：独立状态、开放 predictions、阻断屏障与重启幂等信息；
- `macd_early_warning_journal`：`VISIBLE/REVOKED/EXPIRED` 的追加式状态变更；
- `macd_early_warning_alerts`：只保存观察起点之后首次出现或重新出现的本地预警；
  warmup/backfilled warning 不补发。

MT5 重新接入前，只允许消费 `outbox`，不得读取当前 `bsp_events` 历史审计集合。
`macd_early_warning_*` 全部属于本地审计产物，永远不得被解释为正式信号、不得进入 ledger、不得进入
EA 或 MT5。

### 7.1 当下结构快照的原文分类口径

`market_structure_snapshot` 固定使用
`chan_market_structure_snapshot_v1`，并严格区分三件事：

1. **价格位置事实**：最新一根项目已证明收盘的基础 K 线 close，与最后一个
   已确认正式 L1 中枢 `[ZD,ZG]` 比较；
2. **项目事件事实**：项目 detector 是否产生了与该中枢稳定内容指纹绑定的
   3B/3S 结构事件，或只有可撤销 WATCH；
3. **原文资格与执行权限**：项目事件是否已经证明等价于原文完整次级别走势，
   以及当前是否允许执行。

三者不得合并。位置边界固定为：

```text
close > ZG       -> ABOVE_CENTER
ZD <= close <= ZG -> INSIDE_CENTER
close < ZD       -> BELOW_CENTER
```

因此 `close == ZD` 或 `close == ZG` 都是 `INSIDE_CENTER`。这不改变第20课
三类点的等号口径：三买回试低点可以等于 `ZG`，三卖回抽高点可以等于 `ZD`。
价格位置与三类点事件必须独立保存。

按第49课，项目快照输出五种当下状态：

```text
INSIDE_CENTER_EXTENSION
BELOW_CENTER_WITHOUT_THIRD_SELL
BELOW_CENTER_AFTER_THIRD_SELL
ABOVE_CENTER_WITHOUT_THIRD_BUY
ABOVE_CENTER_AFTER_THIRD_BUY
```

其中“有/无三买三卖”只表示当前项目正式/历史形态事件中，是否存在绑定到同一
参考中枢的项目证据；`prospective_tail` 永远只能产生 `WATCH`，不能把状态推进到
`AFTER_THIRD_*`。事件若绑定旧中枢、滚动 `center_id`、未来 root 或未来时间，必须
忽略。若历史上同一参考中枢先后出现两个方向的项目事件，仍不增加第六种状态：
价格在中枢上方只读取 3B，价格在中枢下方只读取 3S，价格在中枢内仍按延伸；
两个方向的事件历史都保留供审计。

参考中枢保留 `LEFT_INSIDE_PARENT` 与已确认的
`PARENT_BOUNDARY_NO_LEAVE`，排除 `LIVE_TAIL_OPEN`。后者虽然不能作为
leave-based 三类点参考，仍是正式中枢，必须用于当下价格位置判断。

快照不得直接下单。所有状态下都固定：

```text
decision.entry_authorized = false
decision.ea_export_allowed = false
```

当前 official segment 与原文完整次级别走势类型的实体等价性仍为
`engineering_only`，所以项目确认事件默认标记
`original_text_qualification=UNPROVEN_ENGINEERING_MAPPING`。这是明确的
fail-closed 边界，不得用“严格遵循原文”的措辞掩盖尚未完成的实体等价证明。

## 8. 实现边界

保留现有最终结构 detector 作为审计层：

- `chan_bsp.first_class`
- `chan_bsp.second_class`
- `chan_bsp.third_class`
- `chan_bsp.bundle`

新增而不改写 official 递归：

- `chan_bsp.online.clock`：已收盘 K 线观察时钟；
- `chan_bsp.market_structure_snapshot`：只读正式结构、已收盘价与 BSP
  事件，构造连续 L1 当下结构快照；
- `chan_bsp.online.tail_projection`：活动 L1 尾部假设；
- `chan_bsp.online.first_class_observer`；
- `chan_bsp.online.second_class_observer`；
- `chan_bsp.online.third_class_observer`；
- `chan_bsp.online.l0_confirmer`；
- `chan_bsp.online.journal`；
- `chan_bsp.online.orchestrator`。

当前实现采用**正式事件快照观察器 + 只读活动尾部观察器**：每根闭合基础 K 线
先独立重算 official bundle 和离线结构事件，再从 official classifier 已输出的
L0 suffix `boundary_pending` 构造 `prospective_tail`。observer 不重建中枢、
不写回 official 结构。

已落地模块：

- `chan_bsp.online.clock`：严格递增的基础 K 线/代际双时钟；
- `chan_bsp.online.identity`：冻结上下文 hypothesis ID、稳定 signal ID 和中枢内容指纹；
- `chan_bsp.online.first_class_observer` / `second_class_observer` /
  `third_class_observer`：在正式事件出现前，根据冻结的 official 中枢/实时一类
  锚点与 `prospective_tail` 提前建立可撤销 WATCH；
- `chan_bsp.online.macd_early_warning`：构造活动 C 腿面积×2 observation；
- `chan_bsp.online.macd_early_warning_observer`：维护独立可撤销 journal、blocked
  gap recovery 和 episode 幂等；二者只读同一 prefix
  的 closed-bar MACD(24/52/18) 与 provenance/revision，不写回正式 state machine；
- `chan_bsp.online.tail_projection`：只读取 official L0 classifier 的 suffix
  `boundary_pending`，要求它严格从最后一个 confirmed L1 root 之后开始；
- `chan_bsp.online.journal`：追加式迁移和原子持久化；
- `chan_bsp.online.anchor_ledger`：只接收实时 EMITTED 的一类点；
- `chan_bsp.online.orchestrator`：回填隔离、撤销/替代、幂等 outbox 和最终对账；
- `chan_bsp.online.orchestrator` 同时验证快照的 symbol/base level、L1 作用域、
  root cutoff、结构 revision 和 closed-bar clock，并在 bad prefix 时用
  `status=blocked` 替换旧快照；
- `mt5_sync_support.closed_bars`：生产默认要求输入中存在严格更晚一行，因而
  固定排除无法证明已收盘的最后一行；只有明确验证为 UTC 时钟域的调用才允许
  使用 bar-open + 配置周期证明最后一行闭合。L0、MACD 和在线时钟共用同一
  闭合 K 集合；
- `mt5_sync_support.higher_level.run_sidepath_high_level`：实际周期 sync 从持久化
  online state 读取实时一类锚点、逐闭合 K 调用 orchestrator，并把状态保存在
  `{stub}_bsp_online_state.json`；同时独立写
  `{stub}_market_structure_snapshot.json`。该文件不进入 `signal_payloads`，
  不发布到 MT5/EA。

限制：正式 1B/1S、2B/2S、3B/3S 的 `prospective_tail` 只允许把首次观察提前到
WATCH。由于 `boundary_pending` 不是完整 L1 走势，它不得独立进入正式
READY/TRIGGERED；正式 READY 仍要求 official L1 关键走势和其内部 L0 定位证据
在当前闭合前缀完成。

实时 hypothesis ID 必须基于冻结上下文、方向、观察起点和规则版本；不得直接复用包含活动临界腿完整指纹的最终 `event_id`，否则尾部延伸会造成 ID 漂移和重复信号。

## 9. 第一批验收测试

### 9.1 必须失败后再实现

1. 每根原始闭合 K 线逐前缀运行，信号只能出现在首次满足条件的当前步；
2. 两条数据拥有相同前缀、不同未来后缀时，分叉前的 `current_decision/outbox` 完全相同；
3. 最终快照首次加载只能进入 warmup/audit，旧点不得推送；
4. 实时 journal 中从未出现的最终回标点必须是 `BACKFILLED_HISTORICAL_ANCHOR`；
5. 二类点不得引用历史补出的一类点；
6. 同一 L0 root 下出现多根新 K 线时，每根 K 线仍有独立 observation，且不得重复推送；
7. 重启后按 signal ID 幂等恢复，不补发旧信号；
8. 候选出现后被延伸破坏时只产生 `CANCELLED`，不得留下交易信号。

### 9.2 真实数据验收

对 XAUUSD 最近 1000 根 L0 来源数据逐**原始 K 线**回放：

- 之前最终快照中的 4 个历史点如果当时不可见，必须不进入 `signal_journal/outbox`；
- 必须至少有一个确定性 fixture 证明 `READY_NOW -> EMITTED` 能实际发生；
- 分别统计 `anchor -> first_seen -> evidence_complete -> signal -> delivery` 延迟；
- HTML 人工审核必须展示当时前缀结构，禁止用最终 L0-L4 覆盖当时视图。

### 9.3 Production invariants added by the online implementation

- In `strict-bar`, the offline BSP/MACD event bundle is rebuilt on every
  closed base bar even when the official L0 content revision is unchanged.
  In opt-in `causal-hybrid`, the same one-observation-per-bar clock remains,
  but a validated idle prefix may use `LIGHT` only after the last successful
  `FULL` bundle proved that no activity or pending diagnostics remain. Only
  the official L0-L4 structural bundle may otherwise be reused.
- A frozen replay input may precompute the deterministic MACD series once, but
  each observation may receive only an exact current-prefix slice. Row count,
  timestamp order, endpoint timestamp/close alignment, and the prefix-only
  MACD revision must validate; extra future rows are rejected rather than
  truncated.
- The formal BSP builder consumes the validated MACD prefix object. A
  cross-prefix structural cache is legal only for a pure solver with
  a complete segment-geometry/profile key and byte-equivalent cold-cache
  output; it cannot reuse a rolling center ID or assume that only the tail
  changed.
- The replay cache key and cached official payload are one atomic observation.
  Invalid revisions are cached as invalid observations too. A failed payload
  must never replace the in-memory bundle while leaving an earlier successful
  revision as the cache key.
- A non-`ok` formal downstream bundle is consumed as a causal barrier before
  `observe`. A blocked terminal prefix is not reconciled
  against a stale pre-gap bundle.
- Missing closed rows and same/older-bar structure-revision conflicts are
  non-advancing causal barriers: they invalidate the market snapshot, cancel
  open setups, and force recovery warmup without inventing a new bar clock.
- Final reconciliation uses a synthetic annotation clock only for historical
  backfill bookkeeping. It records that value in
  `last_reconciliation_clock`; it neither replaces `last_clock` nor re-times
  the last real closed-bar market-structure snapshot.
- Live/periodic operation persists every observed prefix. An offline acceptance
  replay may use an explicit periodic runtime-state checkpoint cadence to avoid
  rewriting a multi-megabyte audit state tens of thousands of times; this may
  change durability only, never per-prefix observation, event decisions, or
  clocks. The first prefix, configured restart prefix, and terminal state are
  mandatory checkpoints, and the report must disclose the cadence/mode.
- Runtime checkpoint replacement retries only transient `PermissionError`
  failures with bounded exponential backoff. Other write/serialization errors
  fail immediately, and an exhausted retry budget still fails closed.
- Normal second-class detection reads anchors only from the observer's
  persisted `realtime_first_class_anchor_ledger`. First-class events newly
  calculated in the same current/final snapshot cannot seed that ledger.
- A separate small-to-large path reads only the prior-prefix
  `realtime_l0_trend_turn_anchor_ledger`. Each accepted record is an ACTIVE,
  non-backfilled `realtime_l0_trend_turn_anchor_v1` envelope with
  `anchor_kind=causal_l0_trend_turn_evidence`,
  `claims_lower_level_first_class=false`, and the engineering-only evidence
  semantics. The current prefix appends its new candidate after detection, so
  same-prefix causal feedback is impossible; the record never writes the first
  class ledger or formal outbox.
- Formal first-class detection fails closed when a stable final-parent root
  provenance cannot be resolved. Rolling `parent_trend_id` is test-fixture
  compatibility only.
- Acceptance replay must reconstruct the persisted observer in-process,
  compare journal/outbox/ledger state before and after restart, run explicit
  cutoff/provenance causal checks, and report their counts.
- The ledger input is an envelope with schema
  `realtime_first_class_anchor_v1`; naked first-class events are rejected.
  Its event identity/revision, realtime signal ID, non-backfill flag, and equal
  signal/cutoff clocks must all validate before second-class detection.
- A live-updated kline file's final row is unproven and excluded. Replay accepts
  a bar only when a strictly later source row exists in the same frozen input.
- Third-class online setup identity uses level, final-parent content
  fingerprint, core root provenance, ZD, and ZG. Formal bundle detection fails
  closed if this full center identity cannot be built.
- A prospective setup and its later formal event share one hypothesis identity:
  first-class uses the frozen two-center core context, second-class uses the
  realtime first anchor ID, and third-class uses the stable center content
  fingerprint. Evidence revisions append to revision history and never reset
  hypothesis-level `first_seen_time`.

## 10. 第一阶段完成标准

在开始实现 detector 前，必须同时满足：

1. 本合同通过人工确认；
2. 完成 official segment / walk / 原文走势类型的实体映射审计；
3. 第一批因果测试已写出并在当前实现上出现预期红灯；
4. 红灯原因确实是缺少 online observer/journal，而不是 fixture 或时钟错误。


## 11. PREWATCH 与 WATCH 预判状态合同（2026-07-31）

正式 BSP observer 之外有两套独立、可撤销、只供本地审核的 MACD sidecar：

```text
PREWATCH lane: READY -> PREDICTION_VISIBLE -> PREDICTION_REVOKED|EXPIRED
WATCH lane:    READY -> PREDICTION_VISIBLE -> PREDICTION_REVOKED|EXPIRED
```

- `PREWATCH` schema 为 `chan_bsp_macd_prewatch_warning_v1`，显示后缀 `~`；
- `WATCH` schema 为 `chan_bsp_macd_early_warning_v1`，显示后缀 `?`；
- 两者使用不同 rules revision、prediction namespace、state schema、runtime
  state path、journal 和 alerts；
- 两者共用正式 closed-bar clock、当前 bundle `snapshot_revision`、当前
  root cutoff 和同一条 MACD prefix revision；
- 首个回放前缀已有的 prediction 只作为 backfilled warmup，不补发 alert；
- blocked prefix 对两套 sidecar 都建立连续性屏障，恢复后的首个有效前缀
  强制 warmup；
- 重启必须分别核对两套 sidecar 的 alerts、journal、open predictions 和
  emitted alert IDs，任何差异都使验收失败；
- PREWATCH 同一 hypothesis 升级到 WATCH 时，以
  `graduated_to_watch_stage` 撤销 PREWATCH episode，不把弱预判伪装成正式确认。

任何层级都固定：`formal_bsp=false`、`trigger/delivery=BLOCKED`、
`ea_export_allowed=false`。它们不进入正式 outbox、实时一类点账本、
EA、MT5，也不改变一/二/三类点的结构成立条件。

### 11.1 六类 sidecar 覆盖矩阵

`bsp_family/side/bsp_code` 只允许以下六种组合：

```text
first  + buy  -> 1B     first  + sell -> 1S
second + buy  -> 2B     second + sell -> 2S
third  + buy  -> 3B     third  + sell -> 3S
```

builder 和 observer 都必须验证该映射。任何错配不得生成 observation；诊断原因为 `warning_hypothesis_contract_mismatch`。回放报告必须分别统计六类 `WATCH/PREWATCH` alert 数量，不能再以单个 `3B` 案例代表全覆盖。

## 12. Prefix replay evaluation paths (additive)

The online clock remains one observation per proven closed base bar. Replay may
select an evaluation path, but the path never changes the closed-bar selector
or BSP semantics:

| mode | path | contract |
|---|---|---|
| `strict-bar` | `FULL` | golden baseline; rebuild the official BSP bundle for every prefix |
| `causal-hybrid` | `FULL` | warmup, active candidate, L0 revision/tail change, ledger change, restart/recovery, blocked recovery, terminal prefix, or activity/pending diagnostics retained by the last successful `FULL` bundle |
| `causal-hybrid` | `LIGHT` | only a validated idle prefix with unchanged official revision, no active candidate, and an explicitly idle last `FULL` bundle |
| `final-segment` | `NON_CAUSAL` | final-snapshot historical audit only; no online observer, outbox, or realtime ledger |

`LIGHT` must still advance the clock and refresh the current closed-bar market
snapshot. It supplies an empty activity bundle to all three online observers,
so first-seen, cancellation, and warning revocation are not delayed. Any
missing or ambiguous scheduler fact is fail-closed to `FULL`.

The cadence is intentionally different from the semantic clock: `strict-bar`
evaluates `FULL` on every closed-bar observation; `causal-hybrid` still records
one observation per closed bar, but may choose `LIGHT` only after a successful
`FULL` has proven that events, prospective/prewatch setups, warning
observations, and pending diagnostics are all empty. A later `FULL` that exposes
any of those fields keeps the next prefixes on `FULL` until another `FULL`
proves idle. Report counts are derived from observation paths rather than
duplicated local counters.
