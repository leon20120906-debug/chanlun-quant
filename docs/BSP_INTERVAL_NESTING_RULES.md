# BSP 与区间套正式规则合同

## 1. 事实源与术语

- 结构唯一事实源是 V8 official same-level bundle：`levels`、`centers_by_level`、`provenance`、`manifest`。
- BSP 模块不得另算一套正式中枢后再与 official 中枢混用。
- `target_level`：买卖点所属级别，该级别定义 BSP 类型。
- `context_level`：目标级别之上的结构背景，只用于解释与风险分级。
- `locator_level`：区间套最终定位级别，当前为 L0。
- 盘整背驰与趋势一类买卖点分开；盘整背驰不得伪装成原始一买/一卖。
- 实体映射审计结论：`official L0 segment` 是输入原子线段；`official L1
  segment` 是一个 confirmed L0 walk 的工程投影。当前尚无证据证明两者天然
  等价于原文“完整次级别走势类型”。
- 完整实体来源、验证边界和真实 500 根 L0 证据见
  `docs/BSP_ENTITY_MAPPING_AUDIT.md`。
- 因此一、二、三类 detector 当前输出的是**合同内正式结构事件**，其低级别
  定位统一标记为 `engineering_positioning_evidence`。在另行通过语义资格
  审计前，不得宣称“完全复刻原文区间套”。

## 2. 一类买卖点

目标级别必须先形成趋势：同一最终父段 provenance 内至少两个同方向、价格区间
不重叠的中枢。滚动 `parent_trend_id` 只能作为旧产物兼容字段，不能作为持久身份。
最后离开段需要：

1. 买侧创新低、卖侧创新高；
2. 与可比的前一同向走势段发生力度背驰；
3. 比较对象、方向、价格极值和力度证据均可追溯；
4. 低级别区间套确认最后关键段结束。

在 official 固定重叠中枢合同下，可比前段取**当前中枢核心开始前、
与趋势同向的完整 L1 段**，当前段取当前中枢最后一个同向成员段。
两个不重叠中枢之间允许存在完整连接走势，因此可比前段不要求等于
前一中枢的 `end_seg_idx`；但两段必须仍在同一最终父段 provenance 内，
不得跨父段借段。

MACD 是力度证据，不替代趋势、中枢和可比走势段前提。

另有独立 `macd_early_warning` 预警层：它只比较同一 prospective L1 hypothesis
内部前一根已确认同向 L0 腿 A 与当前活动同向 L0 腿 C 的 MACD 面积/峰值。
显示码继承结构 hypothesis，可为 `1B?/1S?/2B?/2S?/3B?/3S?`，但不得当作正式点。
当前 MACD 参数为 `24/52/18`；只有价格先创新低/新高、严格满足
`2 * C_directional_area < A_directional_area`、C 的方向柱峰严格小于 A 的方向柱峰，
且当前已收盘柱已从 C 峰值回落时，才生成 `status=READY` 的预警 observation。

## 3. 二类买卖点

正式二类点只有两条合法锚路径：

A. **同级实时锚**：引用此前已经写入
`realtime_first_class_anchor_ledger` 的同级 L1 一类点；

B. **小转大工程锚**：引用前一 prefix 已确认、`ACTIVE` 且
`is_backfilled=false` 的 `realtime_l0_trend_turn_anchor_ledger` 记录，且
`anchor_kind=causal_l0_trend_turn_evidence`。这条锚是 L0 在已确认 L1 腿内部的
工程定位证据，不是低级别一类点，不得写入一类账本，也不得独立发信号。

无论使用哪条锚，后续都必须满足同一结构：锚之后出现相邻、已确认的反向
departure，随后是第一次相邻、已确认的次级别 return，并由其内部 L0 证据确认
回试结束。二买/二卖相对锚点极值可以更高、相等或更低；这只改变质量、止损和
仓位风险，不否定二类结构。第二次、第三次回试不得替代第一次回试。

MACD 面积×2 只属于独立的 `PREWATCH/WATCH` 预警层。它可以帮助定位当前
L0 末端力度减弱，但不能替代上述任何正式锚，不能单独生成正式二类点，也不能
把没有合法锚的形态升级为二类点。

## 4. 三类买卖点

1. 目标级别已有正式中枢 `[ZD, ZG]`；
2. official 相邻走势段离开中枢；只有 `chan_movement_qualified=true` 时才可
   进一步称为原文语义的完整次级别走势；
3. 随后形成 official 首次回抽段；同样必须通过上述资格检查，才可宣称原文
   完整次级别回抽；
4. 三买回抽低点不跌破 `ZG`（`>= ZG`）；三卖反抽高点不升破 `ZD`（`<= ZD`）；
5. 低级别区间套确认回抽结束。

“离开段不得背驰”可以作为质量标签，不能作为三类点定义的硬条件。

独立面积×2预警只能辅助 return 内部的 L0 末端定位；center、departure、first return、边界接触与
重入失败判定仍只由正式 L1 结构决定。

在本项目 official center 合同中，成员资格按整段价格区间是否与固定 `[ZD,ZG]` 重叠判断。因此真正从中枢内起步并在端点离开的段，仍是最后一根中枢成员段 `end_seg_idx`；紧随其后的第一根非成员段 `leave_seg_idx` 已是反向回抽。正式三类 detector 使用：

```text
departure_leg = center.end_seg_idx
return_leg    = center.leave_seg_idx
```

要求 `departure_leg` 与 `return_leg` 在目标级别序列中严格相邻、端点连续且方向相反；`center.segment_indices` 全部成员必须连续、已确认，最后一项必须是 `end_seg_idx`。若把 `leave_seg_idx` 再当离开段并取下一段回抽，会系统性晚一段并漏掉正式三类点。边界接触属于原文“不跌破/不升破”，结构仍成立；更严格的不接触条件只能作为交易质量过滤，不能改写三类点定义。

正式三类点之外允许独立显示活动首次回试的 `PROVISIONAL_L0_READY` 工程定位：

- 只在当前prefix的 `prospective_tail`，或仍由official
  L2 `boundary_pending`父单元拥有的当前confirmed L1首次回试
  (`projection_layer=live_center_confirmed_first_return`)内部检查L0严格背驰；
- pending父单元内的中枢仍来自同一个official center scanner和同一
  `centers_by_level`；必须强制 `LIVE_TAIL_OPEN`、`parent_pending=true`、
  `is_sure=false`、`eligible_for_leave_based_bsp=false`，即使当时已经能看到
  `leave_seg_idx`也不得升级为正式中枢；
- 稳定假设身份冻结父段首个L0原子内容、中枢核心L0原子内容、`ZD/ZG`、
  离开段source fingerprint和首次回试起点；完整父段全文指纹只作审计，
  不绑定会持续延伸的父段尾部或回试尾端；
- 固定 `formal_bsp=false`、`RESEARCH_ONLY`、`trigger/delivery=BLOCKED`；
- 不得把 `LIVE_TAIL_OPEN` 或 `PARENT_BOUNDARY_NO_LEAVE` 提升成正式三类点；
- 后来正式 `LEFT_INSIDE_PARENT` 结构只能按连续prefix因果对账，不能借早期定位
  回填或补发。

## 5. 区间套

区间套不是多级别方向投票。目标级别定义 BSP 类型，低级别只负责证明目标关键末段结束：

### 5.1 逐腿official走势代理证据

正式和研究事件必须在 `semantic_mapping.legs[*]` 输出
`movement_proxy_qualification`：

- `QUALIFIED_PROXY/trend`：direct children完整闭合，至少两个同向推进且
  不重叠的已确认子级中枢，末端继续创新高/低；
- `QUALIFIED_PROXY/range`：direct children完整闭合，至少一个已确认子级
  中枢，但不满足趋势代理；
- `UNQUALIFIED`：缺失子级中枢、provenance不闭合、成员未确认、活动尾部、
  单段工程例外或其它合同失败。

该字段当前是**只读审计标签**，不改变1B/1S/2B/2S/3B/3S是否成立；否则最近
500个L0样本中的10个正式/研究事件将有8个被直接阻断，而目前没有人工标签证明
这种阻断能提高与原文的一致率。只有人工逐腿验收完成后才能讨论升级为硬门槛。

`QUALIFIED_PROXY`不等于 `chan_movement_qualified=true`，也不改变
`semantic_mapping.status=engineering_only`。

```text
目标级别关键段
→ official provenance 中的末端直接子段
→ 在该父段内部证明末端同向子段相对前一同向子段发生力度背驰
→ 继续选择该背驰子段的末端直接子段
→ 每一级重复“直接子段 provenance + 同向可比腿背驰”
→ 递归至 L0
→ 以目标关键L1段内部的L0末端走势背驰完成确认
```

硬约束：

- 父子关系以 `source_level_local_indices` 和 `source_root_l0_segment_indices` 为准；
- 子级根 L0 来源必须是父关键段来源的连续子集；
- 时间包含只用于一致性检查，或在旧数据完全没有 provenance 时显式降级；
- 买点定位链的末端关键段方向应向下，卖点定位链应向上；
- 低级别不要求与目标级别出现同一种 BSP，但每一级末端子段必须有本级可比同向腿的严格力度背驰证据；
- L0 确认证据必须完全包含在产生该 BSP 的 L1 关键段 `source_root_l0_segment_indices` 内；L1 段之后的新 L0 线段不得用于确认或推迟该 BSP；
- `boundary_pending`、显式未确认段、来源断裂不得进入确认链。
- 历史 `as-of` 判断必须使用按 cutoff 重新计算的 prefix bundle；最终快照中的来源索引截止时间不能证明该段当时已经确认。实时判断必须声明 current-live snapshot，且其最大根 L0 索引等于 cutoff。

### 5.2 独立 MACD 面积×2 实时预警层

该层是独立 `research/watch` lane，不属于正式 1/2/3 类 BSP 状态机。

- 只使用当前已收盘 prefix；
- A 腿必须是同一 critical provenance 内上一段已确认、同方向、可比较的完整腿；
- C 腿必须是当前 prefix 中仍在活动的同方向末端腿；
- 先满足价格创新低/新高，再检查 `2 * abs(C.macd_area) < abs(A.macd_area)`；
- 同时要求 C 腿方向柱峰严格小于 A 腿方向柱峰，并且最新已收盘方向柱严格小于 C 腿此前峰值；
- A/C 指标必须绑定同一个 `macd_revision`；observation 同时绑定当前
  `snapshot_revision`、prospective L1 hypothesis ID 和稳定 A/C 起点内容；
- MACD 参数当前固定 `24/52/18`；
- observation 满足规则时为 `READY`；独立 journal 只记录
  `PREDICTION_VISIBLE -> PREDICTION_REVOKED | PREDICTION_EXPIRED`；
- 首个回放 prefix 已存在的 warning 只作为 `is_backfilled=true` 的左截断观察，不生成 alert；
- `READY/PREDICTION_VISIBLE` 仍然是 `formal_bsp=false`、`trigger/delivery=BLOCKED`
  的本地可撤销预警，不得进入 outbox、ledger、EA、MT5；
- 当它出现在二类/三类上下文中时，只能作为 L0 定位辅助证据，不改变二类/三类的结构定义。

## 6. L1 交易系统与高级别职责

- 生产交易目标固定为 `L1`：一、二、三类买卖点只由 L1 结构定义；L2/L3 不再作为生产交易目标级别。
- L0：只在产生 BSP 的 L1 临界段 provenance 内比较末端同向走势力度；内部严格背驰即完成定位，不等待 L1 段之外的反向 L0 线段。
- L2：走势背景层。趋势只由同一 official parent 下至少两个已确认 L2 中枢的关系确定：后中枢 `ZD >` 前中枢 `ZG` 为上涨趋势；后中枢 `ZG <` 前中枢 `ZD` 为下跌趋势；单中枢或区间重叠为盘整；无确认中枢为未确认。
- L2 当前线段方向只定义阶段：上涨趋势中的向下段为回调、向上段为推进；下跌趋势中的向上段为反抽、向下段为下行。线段方向不得单独改写为趋势。
- L2 趋势与信号同向/反向分别调整 `+15/-15`；同向趋势中的回调或反抽阶段额外 `+5`；盘整和未确认保持中性。
- L3：战略推进/回撤背景，包含事件的同级段方向一致/相反分别调整 `+10/-10`。
- L4：战略结构与风险预算，包含事件的同级段方向一致/相反分别调整 `+15/-15`。
- L2/L3/L4 均不得改写 L1 BSP 是否成立；它们只改变评分、等级和风险倍率。

高级别缺失必须降级到最高可用级别，不得解释为反向，也不得导致系统无条件无信号。EA/执行适配器必须拒绝任何 `target_level != L1` 的事件。

## 7. 状态与发布

```text
STRUCTURAL_CANDIDATE
→ NESTING_CONFIRMED
→ TRIGGERED
→ EMITTED
```

失效状态包括 `INVALIDATED`、`BOUNDARY_PENDING`、`SUPERSEDED`、`EXPIRED`。

结构 revision 改写、来源断裂或三类回抽重入中枢时，未发布候选必须失效。二类回抽突破一类极值不使二类结构失效，只降低质量并改用二类回抽自身极值作为交易失效位。推送只能消费已提交 generation 下的 `TRIGGERED` 事件，并通过稳定事件 ID 和 outbox 保证幂等。

在线实现必须物理隔离为：

```text
current_decision
open_setups
signal_journal
outbox
historical_annotations
realtime_first_class_anchor_ledger
realtime_l0_trend_turn_anchor_ledger
```

首次加载、规则升级或最终对账中新出现的旧点只能进入
`BACKFILLED_HISTORICAL_ANCHOR`；该状态没有到 `READY_NOW/TRIGGERED/EMITTED`
的迁移。当前阶段 `outbox` 是本地人工审计 outbox，不是 EA 或 MT5 发布合同。

正式在线状态额外遵守：

- formal events 与 prospective/research lane 物理隔离，只有有效
  `chan_bsp_event_v1`、事件revision及规则revision匹配的formal事件可发布；
- `CANCELLED`、`SUPERSEDED`、`BACKFILLED_HISTORICAL_ANCHOR`、`EMITTED`
  是永久墓碑，同一hypothesis不得在正式状态机重开；
- 规则revision变化必须先取消旧setup并强制新规则首prefix warmup；
- locator嵌套时间不得晚于闭合K线cutoff；所有暴露的root provenance不得超过
  bundle cutoff，current-tail确认root必须等于cutoff；
- L0腿只有显式 `is_sure=true` 才是已确认；当前活动末端只能作为可撤销定位证据。

## 7.1 本轮一、二类规则修订与 revision 决策

一类力度门槛改为已完成同向腿的方向 MACD 面积严格缩小代理：
`strength_method=completed_leg_directional_macd_area_proxy`；DIF、DEA 和柱峰
只保留为辅助诊断，不能单独否决一类点。二类保留同级实时一类锚路径，新增
小转大工程路径；小转大锚不是低级别一类点，且明确
`claims_lower_level_first_class=false`。上述语义由事件字段和
`chan_bsp_realtime_l0_trend_turn_anchor_v1` schema 绑定，不能解释为已证明的
原文实体等价。

运行时 `BSP_RULES_REVISION` 已升为
`chan-l1-bsp-history-all-families-current-nesting-l0-movement-v10`。v10 明确使 v9
在线状态失效：重启时旧 setup、一类账本和 L0 转折账本会被取消或忽略，并强制
warmup；最终快照补出的历史点不得回填成实时信号。

## 8. 验证要求

- 逐前缀重算，证明确认时点不使用未来结构；
- provenance 干扰样本不得进入父级窗口；
- 对比完整回看与当时可见结果；
- 验证尾部重算后的候选撤销和稳定事件 ID；
- 一、二、三类六种事件分别有确定性测试；
- 真实样本需要同时冻结 K 线、official bundle、人工审定事件和算法 revision。


## 8.1 Production fail-closed additions

- A formal first-class trend scope must be keyed by final-parent root
  provenance. Missing parent provenance rejects the candidate; a rolling
  `parent_trend_id` is not a production identity.
- Normal current-growth 2B/2S requires an ACTIVE envelope already persisted in
  `realtime_first_class_anchor_ledger`; a current/final-snapshot first-class
  event cannot be merged into that ledger by the offline bundle builder.
- The additive small-to-large 2B/2S path may instead consume only an ACTIVE,
  non-backfilled envelope from the prior prefix's
  `realtime_l0_trend_turn_anchor_ledger`. Its event must carry
  `anchor_kind=causal_l0_trend_turn_evidence`,
  `schema=chan_bsp_realtime_l0_trend_turn_anchor_v1`,
  `claims_lower_level_first_class=false`, and
  `evidence_semantics=engineering_l0_trend_divergence_inside_confirmed_l1_leg`.
  The candidate produced by the current prefix is appended only after formal
  event detection and cannot feed that same prefix's 2B/2S detector. It never
  enters the first-class ledger or emits an independent signal.
- In `strict-bar`, every closed-bar prefix rebuilds the BSP/MACD evidence even
  if the official L0 structure did not change. The opt-in `causal-hybrid`
  path retains the same causal observation clock but may use `LIGHT` only after
  a successful `FULL` bundle has proven absolute idle; active/pending evidence
  forces the next prefix through `FULL`.
- The realtime ledger accepts only its versioned envelope with a matching
  emitted signal proof; a naked event is not an anchor.
- Stable third-class setup identity contains level, final-parent content
  fingerprint, center core roots, ZD, and ZG.

## 9. 原文核对来源

- 第20课：三类买卖点的完备性与趋势/盘整基础：https://blog.sina.com.cn/s/blog_486e105c010007zw.html
- 第24课：MACD 对背驰的辅助判断：https://blog.sina.com.cn/s/blog_486e105c0100087y.html
- 第32课：走势必完美与多级别联立：https://blog.sina.com.cn/s/blog_486e105c010008vo.html
- 第45课：背驰后的区间套定位：https://blog.sina.com.cn/s/blog_486e105c010009q2.html
- 第53、58、61课：三类点、区间套与当下判断：https://blog.sina.com.cn/s/blog_486e105c01000aqw.html 、https://blog.sina.com.cn/s/blog_486e105c01000az8.html 、https://blog.sina.com.cn/s/blog_486e105c01000b9n.html
- 第101课：第二买卖点可高于、等于或低于/高于第一买卖点：https://blog.sina.com.cn/s/blog_486e105c01008l97.html

实现口径与原文的关系：结构成立条件按上述原文收紧；MACD 用作力度证据和 L0 定位证据；L3/L4 风险权重、事件状态机、稳定 ID、revision 和 freshness 属于工程交易层，不冒充原文定义。


## 10. MACD 面积×2双层预判合同（2026-07-31）

实时预判分成两个物理隔离的层级，不得混用：

1. `PREWATCH` 弱预判，显示为 `1B~/1S~/2B~/2S~/3B~/3S~`。
   - 只接受 `watch_stage_eligibility.status=PREWATCH`；
   - 唯一允许原因是 `official_l0_movement_not_formed`；
   - 表示 L1 假设和活动 L0 的 MACD 面积×2条件已经满足，但正式 L0 走势尚未形成；
   - 其身份、observer、state、journal、alerts 与 `WATCH` 预判完全分离。
2. `WATCH` 预判，显示为 `1B?/1S?/2B?/2S?/3B?/3S?`。
   - 只消费已经通过正式 L0 走势门槛的 `prospective_tail_setups`；
   - 不得为了增加数量而把 `PREWATCH` 塞入公开 `WATCH` 集合。

两个层级共用同一组因果硬条件：A/B 已确认，C 是当前活动尾腿；方向为
`d,-d,d`；C 先创新低/新高；A/C MACD 聚合与原始已收盘柱逐项核对；
`2*C_area < A_area` 严格成立；C 柱峰小于 A 柱峰；最新方向柱已从 C 峰值回落。
DIF/DEA 只作质量标签，不替代硬条件。

`PREWATCH -> WATCH` 时，同一 `source_hypothesis_id` 的弱预判必须以
`graduated_to_watch_stage` 撤销；两个层级的 `prediction_id` 和 `alert_id`
不得相同。两层始终 `formal_bsp=false`，不得写入正式状态机、outbox、
一类点账本、EA 或 MT5。

### 10.1 六类点的独立结构前置条件

共享 MACD 估算器只负责活动 L0 尾腿的提前定位；它消费的 hypothesis 必须严格属于以下映射，任何 family/side/code 错配都直接 `BLOCKED`：

| 预判码 | 上游结构 hypothesis | MACD 只判断什么 |
|---|---|---|
| `1B~/1B?`、`1S~/1S?` | 同一 L2 父范围内至少两个同向推进、区间不重叠的 L1 中枢，末端 L1 趋势腿已创新低/新高 | 末端 L1 趋势腿内部活动 L0 的力度衰减 |
| `2B~/2B?`、`2S~/2S?` | realtime first-class anchor ledger 中已有正式一类锚；第一段离开已确认；当前只能是第一次反向回试 | 第一次回试内部活动 L0 的末端衰减 |
| `3B~/3B?`、`3S~/3S?` | 已冻结正式 L1 中枢；离开方向、首次返回方向与中枢边界关系已经满足三类点结构候选 | 首次 return 内部活动 L0 的末端衰减 |

因此，六类点共享 estimator，但不共享也不放松结构定义。尤其 `2B/2S` 不得绕过实时一类锚点账本。
## Replay scheduling does not relax interval-nesting rules

The hybrid replay path is a performance optimisation only. It never creates a
second center source, never promotes a live tail, and never changes the
requirements for L1 first/second/third class points. A structural revision,
tail change, active candidate, anchor-ledger change, restart/recovery barrier,
terminal prefix, or activity/pending diagnostics retained by the last
successful `FULL` bundle requires a full official bundle rebuild before
observers consume the prefix. `strict-bar` remains `FULL` on every closed-bar
observation; `causal-hybrid` may use `LIGHT` only after a `FULL` bundle has
explicitly proven idle. Both modes retain the same one-observation-per-closed-
bar causal clock, and equivalence is checked with normalized semantic
fingerprints rather than final counts alone.
