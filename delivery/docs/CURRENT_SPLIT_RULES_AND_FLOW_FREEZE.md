# CURRENT SPLIT RULES AND FLOW FREEZE

## 1. 固化范围

这份文档固化当前项目中 **split 组处理规则** 与 **MT5 1 分钟数据到 L0/L1/L2 输出** 的完整流程口径。

适用范围：
- `group_box_flow` review / split 判断
- `complex_group_split_classifier` Stage1 规则
- `complex_group_stage2` Stage2 分段规则
- `refined_groups_for_l1` 与 `L1/L2 segment projection`
- 线段类 HTML / JSON 输出链

本文件描述的是 **当前项目已采用的实际规则**，不是历史版本，也不是候选方案。

---

## 2. split 组当前规则（固化口径）

### 2.1 review 入口

不是所有 group 都进入 split。

只有满足：
- `segment_count >= 9`

才进入 review 候选。

进入 review 后，只有内部检测到 overlap centers 的 group，才会继续参与下一步 split 分析。

---

### 2.2 中枢识别口径

中枢检测以 group 自身方向作为 anchor。

核心三段窗口要求：
- 第 1 段方向 ≠ anchor
- 第 2 段方向 = anchor
- 第 3 段方向 ≠ anchor

三段窗口先形成 core center。

之后如果后续窗口仍与当前 core overlap，则 center 会继续扩展，形成：
- `core_start_seg_idx / core_end_seg_idx`
- `evolution_end_seg_idx`
- `segment_indices / segment_count`
- `center_low / center_high`
- `full_low / full_high`

因此：
- **3 段只是 core 起点**
- **center 最终可以扩展成更长的 evolution 区间**

---

### 2.3 Stage1：是否 split

当前 Stage1 规则固定为三条：

#### S1：大中枢直接拆
条件：
- `max_overlap_center_length >= 9`

#### S2：中心密集则拆
条件：
- `overlap_center_count >= 5`
- 且：
  - `segment_count >= 20`
  - 或 `max_overlap_center_length >= 8`

#### S3：长 overlap 链则拆
条件：
- `full_overlap_chain_length >= 4`
- `overlap_center_count >= 4`
- `segment_count >= 13`
- `max_overlap_center_length <= 6`

Stage1 输出：
- 命中任一条：`split`
- 否则：`no_split`

---

### 2.4 Stage2 分类

Stage2 先把 group 分成三类：

1. `has_center_ge9`
2. `has_center_without_gt9`
3. `no_center`

其中：
- 只要存在 `segment_count >= 9` 的 center → `has_center_ge9`
- 有 center 但没有 ge9 center → `has_center_without_gt9`
- 没有可用 center → `no_center`

---

### 2.5 `no_center` 当前规则

当前项目口径：
- 如果 Stage1 已经是 `split`，但 Stage2 结果是 `no_center`
- 则 **整段保留**
- 返回单个 block：`completion_reason = open_end`

也就是说：
- `no_center` 不再继续切
- 不再进入 completion signal 逐段切分

---

### 2.6 `has_center_without_gt9` 当前规则

这是当前项目最重要的规则。

当前口径是：

#### A. 没有 overlap
- 整段保留
- 返回单个 `open_end`
- 不再默认走 `first_bs_point` 逐段切

#### B. 有 overlap
- 先找一个 `split_start`
- `split_start` 前面的走势，整体并成一个 block：
  - `completion_reason = overlap_preceding_trend`
- 只有 `split_start` 后面的 suffix，才继续进入 completion signal partition

因此当前实际语义是：
- **overlap 前走势优先整体保留**
- **只从 overlap 后面开始继续分段**

这就是 G9 这类案例从“连续小切”变成“前段整体 + 后段再切”的原因。

---

### 2.7 `has_center_ge9` 当前规则

存在 ge9 center 时，走专门的 ge9 拆分逻辑：

- 先找 ge9 center
- 再生成 ge9 center extreme signals
- 按 signal 切块
- ge9 center 之间补连接段：
  - `completion_reason = ge9_center_connection_merge`
- 最后保留尾段：
  - `completion_reason = open_end`
- 最终统一合法化

这条路径是当前最强 split 路径。

---

### 2.8 completion signal 当前角色

当前 completion signal 不再是 short-center split 的主切法。

它现在主要负责：
- `has_center_without_gt9` 中 **split_start 之后的 suffix**
- `has_center_ge9` 无法直接落块时的 fallback
- 最后的统一 fallback 分段

completion signal 顺序仍然是：
1. `first_bs_point`
2. `inter_center_full_range_overlap_then_balance`
3. `center_expansion_gt9`

其中：
- `center_expansion_gt9` 是历史命名
- 当前实际门槛已统一按 **`segment_count >= 9`**

但它已经不是“整个 short-center group 默认逐段切”的主路径。

---

### 2.9 overlap 判定当前口径

当前项目里，overlap 相关口径分两层：

#### 严格 overlap
用于 stage2 flags / tags：
- 看 center 的 `full_low / full_high`
- 且要求 center pair 的 `segment_indices` 互斥

#### relaxed overlap
用于 `has_center_without_gt9` 的 split_start 识别：
- 允许更宽的 center 组合参与 split 起点识别
- 用于支持“前段整体保留，后段再切”的现行语义

因此当前项目里：
- **flags 层 overlap** 和 **实际 split 层 overlap** 不是完全同一口径
- 这是当前实现有意保留的双层结构

---

### 2.10 最终合法化规则

所有 Stage2 block 最后都要经过合法化：
- 每段至少 3 根
- 每段必须为奇数长度

不满足时，会调整 block 边界。

---

## 3. 整个流程总结（MT5 1m -> L0/L1/L2 -> HTML）

### Step 0. 取数
- 从 MT5 拉取 1 分钟 K 线
- 做 chunk merge、时间裁剪、去重、排序

### Step 1. 生成 L0
- 原始 K 线进入 Chan 内核
- 生成 L0 segments / zs / bsps
- L0 是整个后续 L1/L2 分析的基础输入

### Step 2. 生成 alternating render marks
- 在 L0 segments 上做 alternating chain
- 做 AB confirmation
- 输出 render marks

### Step 3. 生成 group
- render marks -> initial groups
- singleton merge
- adjacent same-direction merge
- 得到 `groups_final`

### Step 4. review 候选
- 只有 `segment_count >= 9` 的 group 才进入 review
- 组内检测 overlap centers
- 形成 split 候选特征：
  - `overlap_center_count`
  - `max_overlap_center_length`
  - `full_overlap_chain_length`

### Step 5. Stage1
- 用 S1 / S2 / S3 判断：
  - `split`
  - `no_split`

### Step 6. Stage2
- 对 `split` 组继续分成：
  - `has_center_ge9`
  - `has_center_without_gt9`
  - `no_center`
- 按当前规则生成 blocks

### Step 7. refined_groups_for_l1
- Stage2 blocks 会被转成 refined groups
- 如果某个 group 被拆成多段，会变成：
  - `Gx_P1`
  - `Gx_P2`
  - `Gx_P3`
  - ...

### Step 8. 投影成 L1 segments
- 每个 refined group 投影成一条 L1 segment
- 时间取首尾 source segment
- 价格端点取首尾 `p1 / p2`
- `high / low` 取整个 group 的价格包络

### Step 9. L1 -> L2 重复同一流程
- 以 L1 segments 为输入
- 再走：
  - alternating render marks
  - groups
  - review
  - Stage1
  - Stage2
  - refined groups
  - projection
- 输出 L2 segments

### Step 10. 输出
- 可输出：
  - L0 / L1 / L2 JSON
  - step walkthrough HTML
  - overlay HTML
  - MT5 文件目录 JSON

---

## 4. 当前应当如何理解整条链

一句话总结：

> **L0 是原始结构层；L1 是按当前 split 规则对 L0 组块后的投影层；L2 是在 L1 上重复同一组块逻辑后得到的更高层走势层。**

再压缩成最核心的判断：

- **没有中心证据：整段保留**
- **有中心但没有大中心：只有 overlap 才拆，而且 overlap 前先整体保留**
- **有大中心：走 ge9 专拆**
- **completion signal 只负责后段，不再主导整组切分**
