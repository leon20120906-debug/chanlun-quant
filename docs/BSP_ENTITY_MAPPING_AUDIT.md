# BSP 实体映射审计

审计版本：`bsp-entity-mapping-audit-v1`  
审计日期：2026-07-28

## 1. 结论

当前能够证明：

1. official L0 是 Rust `chan-core` 从基础 K 线计算出的**缠论线段
   (`ctx.segs`)**；
2. official L1 是 ver7 same-level 引擎把一个已确认 L0 `final walk`
   投影成的下一层原子段；
3. L2、L3、L4 重复相同规则：一个已确认的本层 walk 投影成下一层的一根原子段；
4. official bundle 能证明分区、方向、确认状态、父段边界和 root L0 provenance
   等工程结构事实。

当前不能证明：

> 一根 official L0/L1 segment 等价于缠论原文中的一个“完整次级别走势类型”。

因此 BSP 的 L1→L0 区间套只能称为
`engineering_positioning_evidence`；不得称为已经完全复刻原文区间套。

## 2. L0 的实体来源

生产调用链是：

```text
基础 K 线
→ Rust chan-core K线包含/分型
→ 笔
→ 特征序列线段 ctx.segs
→ mt5_sync_support.runtime.run_rust_l0()
→ official L0
```

证据：

- `rust_core/crates/chan-tools/src/bin/seg_runner.rs`
  - 文件头明确是“缠论 L0 线段计算 CLI”；
  - 输出直接遍历 `ctx.segs`；
  - 每行输出 `idx/t1/t2/p1/p2/high/low/dir/is_sure`。
- `rust_core/README.md`
  - `Seg` 定义为“缠论特征序列 / 1+1 / Break 算法”的线段。
- `rust_core/src/mt5_sync_support/runtime.py::run_rust_l0`
  - 把已收盘 K 线交给 Rust CLI，并读取其 `segments`。
- `rust_core/src/mt5_sync_engine.py`
  - authoritative sidepath 模式只把 Rust L0 传给 L0→L4 引擎，不再混入另一套
    L1/L2 结构源。

**实体判断：** official L0 是“线段”，不是已经被证明完成的低级别“走势类型”。

## 3. L1-L4 的实体来源

`same_level_recursive.py::project_confirmed_walks_to_next_level` 的正式映射是：

```text
one confirmed same-level walk
→ one atomic segment at the next level
```

映射时：

- 只读取 `final_units[unit_type=walk]`；
- `boundary_pending` 不得向上投影；
- 下一层段继承全部 `source_level_local_indices`；
- 下一层段继承全部 `source_root_l0_segment_indices`；
- 声明方向必须与首尾价格几何方向一致；
- 下一层段标记为 `is_sure=true`。

所以：

| official 实体 | 当前代码中的实际含义 |
|---|---|
| L0 segment | Rust 特征序列线段 |
| L1 segment | 一个 confirmed L0 same-level final walk 的工程投影 |
| L2 segment | 一个 confirmed L1 same-level final walk 的工程投影 |
| L3 segment | 一个 confirmed L2 same-level final walk 的工程投影 |
| L4 segment | 一个 confirmed L3 same-level final walk 的工程投影 |

这是一套递归的**同级分解和投影合同**，不是原文走势类型等价定理。

## 4. 当前验证器实际证明了什么

`same_level_recursive.py::_validate_recursive_level` 和
`same_level_delivery.py::build_l0_to_l4_delivery` 当前证明：

1. confirmed walk 与边界 pending 对输入恰好覆盖；
2. 不允许内部 residual 或内部 pending 缺口；
3. confirmed walk 通常为奇数根输入原子，特殊结构允许一根原子转折；
4. 相邻 confirmed walk 方向交替；
5. 投影数量和方向与 final walk 一致；
6. 不可投影结构只能发生在输入边缘；
7. higher-level 结果不得反向改写 lower-level final units；
8. 每根 higher-level segment 都可追溯到 root L0。

`final_walk_audit.py::audit_final_same_level_walks` 还检查：

- 内部是否残留需要继续分解的复杂中枢；
- 首尾方向是否一致；
- 净方向是否一致；
- 段数是否合法；
- 长 walk 的端点是否位于方向极值。

这些验证足以支持 official 工程结构合同，但仍没有验证：

- 一根投影段内部是否满足原文“走势类型”的全部成立和结束语义；
- 一根投影段是否必然含有原文要求的次级别中枢结构；
- `is_sure=true` 是否等价于原文走势类型完成；
- 一根输入原子的特殊转折为什么可以等价于一个完整次级别走势类型。

## 5. 最近 500 根真实 L0 的映射证据

审计输入：

`output/xauusd_online_prefix_replay_20260728/run_1_last_500_l0_class2_dual_ready_v2_final/prefix_review_snapshots.json`

机器可读审计：

`output/bsp_online_acceptance_20260728/entity_mapping_audit_latest500.json`

结果：

| 层级 | 输入段 | 投影段 | 每根投影段包含的输入原子数 |
|---|---:|---:|---|
| L0→L1 | 500 | 112 | 1×2、3×59、5×25、7×19、9×7 |
| L1→L2 | 112 | 22 | 3×11、5×4、7×3、9×3、11×1 |
| L2→L3 | 22 | 6 | 3×5、7×1 |
| L3→L4 | 6 | 0 | 边界 pending，没有构造 L4 |

该样本：

- bundle `status=ok`；
- `structural_validation_passed=true`；
- L0/L1/L2 的 post-repair final walk audit 全部通过；
- 所有投影段都有连续 root L0 provenance；
- 仍出现 2 根由单个 L0 原子投影出的 L1 段。

最后一点直接说明：仅凭“official L1 已确认”不能自动推出“它已经证明是原文完整
次级别走势类型”。

## 6. 对买卖点的约束

### 6.1 一类点

正式 1B/1S 可以使用 official L1 中枢、趋势关系、创新低/高、可比腿 MACD
背驰和 L0 provenance 定位形成**合同内正式结构事件**。

但其 L0 确认仍是工程定位证据，不能宣称已经完成原文语义证明。

### 6.2 正式二类点

正式 2B/2S 继续要求：

- 实时一类锚点；
- 第一根完整反向 L1 离开；
- 第一根 L1 回试；
- 回试内部 L0 当下确认。

其中“完整 L1”目前表示 official confirmed L1，不等价于已经证明的原文完整
次级别走势类型。

### 6.4 三类点

3B/3S 的中枢、离开和首次回试关系可以由 official lifecycle 与 provenance
严格验证；但离开/回试是否等价于原文完整次级别走势，仍受本审计结论限制。

## 7. 升级为“原文完整走势类型”前必须补齐的证据

只有同时完成以下工作，才允许把语义状态从 `engineering_only` 升级：

1. 给出逐条可执行的“完整次级别走势类型”实体资格合同；
2. 明确趋势、盘整、未完成边界和特殊单原子转折的映射；
3. 在连续 prefix 中证明资格只使用当前及之前数据；
4. 对每根被 BSP 使用的离开腿、回试腿和比较腿输出资格证据；
5. 对真实样本进行人工逐段标注，并统计映射 precision/recall；
6. 对边界移动、结构 revision 和重启进行幂等回放；
7. 由人工验收确认该映射与实际分段语义一致。

在这些证据完成以前，保持当前 fail-closed 口径。

这里的 fail-closed 必须区分两件事：

- 项目规则形成的 1B/1S/2B/2S/3B/3S 结构事件仍可进入连续 prefix 的
  `LOCAL_AUDIT_ONLY` 时钟日志，供人工核对误报、漏报和延迟；
- 它们不得取得 EA/交易执行授权。当前固定
  `execution_authorization.status=BLOCKED`、
  `ea_export_allowed=false`，且正式输出必须同时展示
  `semantic_mapping.status=engineering_only`。

因此这里保留“触发”一词只表示**项目结构规则在当时前缀首次满足**，不表示已经
证明为原文完整走势类型，也不表示可下单。

## 8. Official逐腿走势代理资格（v1，只读审计）

为避免把任意一根confirmed L1折线直接称为原文“完整次级别走势类型”，当前增加
`chan_bsp.movement_qualification`。它只输出
`chan_bsp_movement_proxy_qualification_v1`，不设置
`chan_movement_qualified=true`，也不改变正式BSP是否触发。

一根目标腿成为 `QUALIFIED_PROXY` 必须同时满足：

1. 目标腿已确认，且不是 `boundary_pending`；
2. 不是 `single_segment_turn` / `ggdd_single_segment_turn` 工程例外；
3. `source_level` 必须是目标级别的直接子级；
4. `source_level_local_indices` 对应的子腿全部存在、确认、方向交替；
5. 子腿root按原顺序恰好完整覆盖父腿root，不得有缺口、重叠或超过
   `as_of_root_l0_idx`；
6. 子腿数量至少3且为奇数，首尾方向均等于父腿方向；
7. 端点使用official `final_walk_audit` 同口径：
   - 少于5根子腿为 `short_walk_not_required`；
   - 长走势要求双端点方向极值，或通过既有首/末段覆盖全区间例外；
8. 父腿内部至少有一个已确认official子级中枢；该中枢核心和成员必须全部属于
   本父腿，且不得是 `LIVE_TAIL_OPEN`。

代理分类：

- `trend`：至少有两个按父腿方向推进、价格区间不重叠的子级中枢，且末端同向
  子腿继续创新高/低；
- `range`：至少一个已确认子级中枢，但不满足上述趋势代理条件；
- `UNQUALIFIED`：任一结构完整条件失败。

`PARENT_BOUNDARY_NO_LEAVE` 子级中枢可以证明一个**已完成父腿内部**存在盘整
密度，因此可支持 `range` 代理；但它单独不具备leave-based资格。输出另行记录
`leave_qualified_child_center_count`，不得把二者混淆。

无论结果是 `trend` 还是 `range`：

```json
{
  "claims_original_text_equivalence": false,
  "evidence_scope": "official_direct_child_structure_only"
}
```

真实最近500个official L0审计（截止 `2026-07-28 04:01:00`）：

- 正式3B/3S共5个，只有1个所有关键腿通过代理资格；
- 其余8个若把该证据设为硬门槛将被阻断；
- 全部合格腿当前都只是 `range` 代理；
- 不合格主因是 `confirmed_child_center_missing`。

证据：

- `output/bsp_real_event_discovery_20260728/run_last_500_l0_l1_bsp_v7_movement_proxy_v2/movement_proxy_audit.json`
- `output/bsp_real_event_discovery_20260728/run_last_500_l0_l1_bsp_v7_movement_proxy_v2/movement_proxy_audit.md`

该结果证明硬门控会显著减少点位，但尚不能证明被保留的2个事件就是原文语义
正确点。因此当前只展示证据，不改变正式触发；是否升级为硬门槛必须等待人工逐腿
标注。
