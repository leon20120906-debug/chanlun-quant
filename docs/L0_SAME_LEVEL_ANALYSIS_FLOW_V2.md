# L0 同级别走势分析流程 V2

## 目标

输入时间有序的 L0 seg，输出：

```text
L0 结构事实 → L0 同级别 final_units → L1 范围
```

前半段负责发现结构，后半段只负责在已确定的连续窗口中选择合法分段。禁止让 L1 反向修改 L0。

## 一、结构事实层（不重写）

1. **父走势脚手架**：现有 stateful 4-seg 规则仅用于确定父走势观察范围，不等同于正式 L0 中枢。
2. **正式 L0 中枢**：父走势内部按连续 3 seg 重叠识别，`ZD/ZG` 为重叠区；中枢成员由显式 member indices 定义。
3. **中枢包络**：每个中枢的 `DD/GG` 只由自身完整 member 计算；中枢之间任意 pair 的 member `[DD, GG]` 重叠或边界接触都非法。中枢之间的 connector seg 与 leave seg 均不属于 member，不能参与 `DD/GG`。
4. **走势长度与复杂中枢**：最终走势允许任意连续 odd seg 数且 `>= 3`，不设 `3/5/7/9` 白名单；内部中枢 member 数 `>= 9` 即非法。不存在“合法 9 段保留”或其他长度豁免；能拆则拆，不能拆则阻断投影。
5. **复杂中枢关系**：不得只检查相邻中枢，也不得用同向逃逸走势保留非法整体；所有中枢 pair 都按自身 member 的 `DD/GG` 重新判断。
6. **mixed / 三买三卖**：只生成后续重组范围与结构标签，不重扫父走势。

父走势边界是硬边界，任何最终分段不得跨越。

## 二、统一 simple walk 合法性

一个最终 L0 同级别走势必须同时满足：

```text
- 连续 L0 seg，segment indices 必须逐一相邻（后一项 = 前一项 + 1）；
- seg 数 >= 3，且为任意奇数，不限制为 3/5/7/9；
- 第一、最后一条 seg 同方向；
- 每个内部中枢的 member 数 < 9；
- 任意两个中枢的 member `[DD, GG]` 不重叠、不接触；connector/leave 不参与该计算；
- 与相邻最终走势方向交替；
- 覆盖完整、无重复、无 1seg / 偶数残留；无法合法拆分的走势标记 blocked，不进入正式 L1。
```

## 三、端点规则

对 `>= 5 seg` 的走势：

```text
普通情况：真实起点和终点必须分别是该方向的低/高极值。
up   ：起点 p1 为最低，终点 p2 为最高。
down ：起点 p1 为最高，终点 p2 为最低。
```

唯一例外：

```text
首段同时覆盖该 block 的最高与最低价格，
且起点 p1 仍是方向应有的极值，
则允许终点不是极值。
```

该例外只能在“异常长走势 + 正后方一组”组成的最终窗口中使用，最多重切为两组。它是候选合法性规则，不是绘图端点修正。

## 四、最终窗口求解

统一求解器位于：

```text
src/chan_recursive_engine/pipeline/l0_same_level_partition_solver.py
```

接口：

```python
solve_partition_window(segment_indices, candidate_factory, profile)
```

前置阶段只提供：连续 seg 窗口、结构来源、父边界与候选范围。求解器执行：

1. 枚举合法 simple walk 候选；
2. 过滤硬约束；
3. 按端点质量、中心证据、有效运动、分段数量进行词典序评分；
4. 输出候选 blocks、使用的端点规则、评分与原因。

求解器的 `RuleProfile` 至少记录：允许长度、是否强制长段极值、是否允许首段吞没例外、最大输出块数、方向交替与正向运动要求。

### 最终装配的固定顺序

这不是“发现中枢后反复打补丁”。前置结构事实完成后，最终层只按下面的固定次序处理连续窗口：

1. **短缺口归属**：仅把 1–2 seg 的未覆盖缺口并入相邻、且并入后仍是合法 simple walk 的走势；
2. **同向残片归属**：仅合并相邻且同向、并入后仍合法的非冻结残片；
3. **1-seg 残留重分段**：把该残留和有限相邻非冻结单元组成窗口，使用 `one_segment_residual_repartition` 统一求解；
4. **长走势端点重分段**：只在异常长走势的有限窗口内使用 `terminal_real_extreme` 统一求解；
5. **首段吞没例外**：只在“异常长走势 + 紧随的一组”窗口内使用 `forward_one_group_endpoint_exception` 统一求解，最多输出两组。
6. **冻结子块边界缺口**：前面步骤结束后，若仍有 1–2 seg 的内部缺口紧贴同一 Stage1 父走势的 GG/DD 冻结子块，则只打开该一个父走势的子块，以共享求解器重分段；不得跨两个父走势。
7. **内部非走势残片**：若单个内部 final unit 本身为偶数或其他非 walk 形态、但其原始范围已有完整合法 simple-walk 覆盖，则只在该原始范围内用共享求解器拆分；不触碰相邻单元。
8. **输入边界待定**：首段或末段若仍无法构成合法 simple walk，标记为 `boundary_pending`，保留给下一批 L0 数据续算，禁止伪造 L1。

每一步都只能完整覆盖原窗口、保留来源 unit/stage1 id，并且不得越过父走势硬边界。第 3–7 步都复用同一个 `solve_partition_window()`，区别只在 `RuleProfile`，不再各自维护 DP。第 6–7 步只改变最终 `final_units`，不回写 GG/DD 或 Stage1 结构事实。

## 五、边界冻结口径

```text
父走势边界：硬冻结。
A / GGDD 子块：前置结构事实冻结，但 final_units 层允许在相邻窗口内重组；
               必须保留来源 unit 与 stage1 id，不回写前置结构记录。
```

因此，最终单元要保存 `source_final_unit_ids`、`source_stage1_trend_ids`、`applied_rule` 等可追溯信息。

## 六、L1 映射

每个 final_unit 直接映射一个 L1 范围：

```text
begin_l0_seg_idx = final_unit.start_seg_idx
end_l0_seg_idx   = final_unit.end_seg_idx
```

不允许 visual endpoint、共享转折点或 L1 层重组改变 L0 的真实范围。

只有 `unit_type=walk` 的 final unit 可以映射为 L1。`boundary_pending` 和任何内部 unresolved 单元必须保留在 `unconfirmed_final_units`，不能为了连续性强行生成 L1。

## 七、验收

必须同时满足：

```text
- full cover；
- no duplicate；
- no 1seg；
- no even segment block；
- no adjacent same direction；
- 无 visual-only endpoint；
- L1 范围与 final_unit 范围逐条一致；
- 每条最终走势可追溯至结构来源与分段规则。
```

真实 500 seg golden 样本与 P21/GAP 首段吞没例外，见：

```text
tests/test_l0_same_level_real_500_golden.py
tests/test_l0_same_level_endpoint_exception.py
scripts/validate_l0_same_level_full_inputs.py
```
