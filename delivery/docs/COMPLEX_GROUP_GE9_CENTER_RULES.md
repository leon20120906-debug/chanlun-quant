# 复杂组合分段：9 段及以上中枢规则整理

## 结论

当前项目里，复杂组合分段对“大中枢”的口径，**现已统一为 `segment_count >= 9`**，不是严格 `> 9`。

也就是说：
- Stage1 的直接拆分门槛：`max_overlap_center_length >= 9`
- Stage2 的大中枢分类门槛：存在 `segment_count >= 9` 的 center
- ge9 专属拆分主流程：也是按 `segment_count >= 9` 收集 center

当前仍保留一个**历史命名**：
- `detect_center_expansion_gt9()` 名字未改
- 但它的实际门槛已经按 `segment_count >= 9` 执行

也就是说，现在仓库里的规则语义已经收口到：

> **9 段及以上** 就算 ge9 大中枢。

---

## 1. 当前规则所在位置

### 1.1 文档口径

`docs/CURRENT_SPLIT_RULES_AND_FLOW_FREEZE.md`

当前冻结文档已经把“大中枢”定义写成：
- review 入口：`segment_count >= 9`
- Stage1 S1：`max_overlap_center_length >= 9`
- Stage2：只要存在 `segment_count >= 9` 的 center，即归入 `has_center_ge9`
- ge9 case：存在 ge9 center 时，走专门 ge9 拆分逻辑

### 1.2 Stage1 分类器

`src/chan_recursive_engine/analysis/complex_group_split_classifier.py`

Stage1 当前三条规则里，和大中枢直接相关的是：
- S1：`max_overlap_center_length >= 9` → 直接 `split`

这一步只是“要不要拆”的入口，不负责切块方式。

### 1.3 Stage2 分类与切块

`src/chan_recursive_engine/analysis/complex_group_stage2.py`

Stage2 当前分三类：
- `has_center_ge9`
- `has_center_without_gt9`
- `no_center`

其中：
- `classify_stage2_case()`：只要存在 `segment_count >= 9` 的 center，就进 `has_center_ge9`
- `build_stage2_flags()`：`has_ge9_center` 也是按 `segment_count >= 9`
- `_build_ge9_center_extreme_signals()`：ge9 专拆也是按 `segment_count >= 9`
- `_split_has_center_ge9_case()`：只收集 `segment_count >= 9` 的 center 来走 ge9 骨架拆分
- `detect_center_expansion_gt9()` 保留旧名字，但实际语义已按 `segment_count >= 9`

---

## 2. 当前 ge9（9 段及以上）规则的真实执行顺序

### 2.1 先决定是否进入 split 审查

group 先经过 review：
- 只有 `segment_count >= 9` 的 group 才会进入 split review
- 且组内需要能检测到 overlap center，才继续进入 Stage1/Stage2

### 2.2 Stage1：大中枢可直接判 split

如果组内最大 overlap center 长度达到 9：
- 命中 S1
- `predicted_decision = split`

### 2.3 Stage2：只要有 `>=9` center，直接归入 ge9 专属路径

Stage2 不再把它当成普通 short-center group：
- 不走 `has_center_without_gt9` 的“前段整体保留 + suffix 再切”主语义
- 优先走 `has_center_ge9`

### 2.4 ge9 专属拆分骨架

当前 ge9 path 的骨架是：
1. 按时间顺序找出所有 `segment_count >= 9` 的 center
2. 在每个 ge9 center 内部生成 `ge9_center_extreme_swing` 信号
3. 相邻 ge9 center 之间的区间并成连接段：`ge9_center_connection_merge`
4. 最后剩余尾段记为 `open_end`
5. 再统一做 block 合法化（至少 3 段、奇数长度）

### 2.5 ge9 center 内部怎么切

当前内部切法不是普通 `first_bs_point` 主导，而是“极值 swing”优先：
- 若 core 结束段方向是 `UP`：先把 `core_end_seg_idx` 当第一个边界，再尝试找反向极值
- 若 core 结束段方向是 `DOWN`：先找向下离开中枢后的极值，再找反向确认极值
- 边界会继续用 `_extend_ge9_boundary_with_innovation()` 向创新高/新低方向扩展

因此 ge9 case 的含义不是“看见 9 段中枢就直接整段砍开”，而是：
- **先确认这是大中枢主导的复杂组**
- **再按大中枢内部 swing 结构切**

---

## 3. 当前实现里的关键不一致

### 3.1 名字叫 gt9，但语义已经统一成 ge9

当前代码里：
- case 名字：`has_center_ge9`
- 另一个 case 名字：`has_center_without_gt9`
- 信号名字：`center_expansion_gt9`

当前它们对应的真实门槛已经统一：
- 分类、flags、主拆分路径：**`>= 9`**
- `detect_center_expansion_gt9()`：**`>= 9`**

因此之前“9 段中枢进入 ge9 case 但打不到 expansion signal”的不一致已经消除。

### 3.2 文档“9 个 seg 以上”容易被理解成 `> 9`

如果按中文直觉：
- “9 个 seg 以上” 常被理解为 `> 9`
- 但当前文档和主实现实际上更接近“9 段及以上”=`>= 9`

如果这次要调整规则，建议把措辞也一起统一，不然以后还会反复混淆。

---

## 4. 当时的备选方案

### 方案 A：统一成 `>= 9`（低风险）

含义：
- 9 段本身就算大中枢
- 当前主流程保持不变
- 只修正那一个不一致的函数/命名

本次已执行：
- `detect_center_expansion_gt9()` 中 `segment_count <= 9: continue` 改成 `< 9: continue`
- 文档统一写成“9 段及以上”
- 保留旧函数名，并补充“历史命名、当前语义按 ge9”说明

优点：
- 与当前大多数实现一致
- 回归风险最小
- 测试改动最少

缺点：
- 和“9 个 seg 以上”的字面表达不完全一致

### 方案 B：统一成 `> 9`（语义最严格）

含义：
- 只有 10 段及以上才算大中枢
- 9 段中枢不再走 ge9 专拆，而回落到普通 center 流程

需要改的点：
- `classify_stage2_case()`：`>= 9` 改成 `> 9`
- `build_stage2_flags()`：`has_ge9_center` 改成 `> 9`
- `_build_ge9_center_extreme_signals()`：筛选条件改成 `> 9`
- `_split_has_center_ge9_case()`：ge9 center 收集条件改成 `> 9`
- Stage1 S1 若也要严格一致，需要从 `>= 9` 改成 `>= 10`
- 文档中的 ge9/ge10+ 命名需要一起重写
- 相关测试用例全部要按新门槛重做

优点：
- 和“9 个 seg 以上”的字面表述严格一致
- 大中枢定义更保守

缺点：
- 行为变化最大
- 9 段中枢样本会整体改道
- Stage1 / Stage2 / HTML / tests 都要同步调整

### 方案 C：保留 Stage1 `>=9`，但 Stage2 ge9 专拆改成 `>9`（不推荐）

含义：
- 9 段中枢仍会触发 split 审查
- 但 Stage2 不走 ge9 专拆，只走普通 split 路径

优点：
- 比方案 B 改动小
- 比方案 A 更贴近“9 个以上才算大中枢专拆”

缺点：
- Stage1 与 Stage2 语义分裂
- 维护成本高
- 以后继续读代码时最容易误判

---

## 5. 最终采用

本次最终采用 **方案 A**：

> **统一为 `>=9`，即 9 段及以上就是 ge9 大中枢。**

原因：
- 当前文档、Stage1、Stage2 主拆分路径、tests 的主口径本来就偏向 `>=9`
- 这样改动最小，且能消除唯一的门槛不一致点
- 不会把现有 9 段中枢样本整体改道到另一条拆分路径

---

## 6. 这次真正要改代码时，最少要同步检查的文件

- `docs/CURRENT_SPLIT_RULES_AND_FLOW_FREEZE.md`
- `src/chan_recursive_engine/analysis/complex_group_split_classifier.py`
- `src/chan_recursive_engine/analysis/complex_group_stage2.py`
- `tests/test_complex_group_stage2.py`
- `tests/test_complex_group_refinement_flow.py`
- 如有 HTML/报表标签依赖，也要检查：
  - `src/chan_recursive_engine/reporting/complex_group_stage2_html.py`

---

## 7. 后续注意点

- `has_center_without_gt9`、`center_expansion_gt9` 这些名字仍然是历史命名
- 当前应按“是否 `<9`”来理解，而不是按字面 `gt9` 理解
- 如果后续要彻底清理语义，可再做一轮命名重构，但那属于兼容性改动，不是本次规则统一的必要条件
