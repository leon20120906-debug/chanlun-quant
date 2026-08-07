# 腾讯 0700.HK 真实案例全流程对照报告

## 1. 测试对象

| 项目 | 内容 |
|---|---|
| 标的 | 腾讯控股 `0700.HK` |
| 基础周期 | `1M` |
| 数据来源 | Dukascopy `0700hkhkd` 1 分钟历史数据 |
| 原始数据范围 | `2018-01-02 01:30:00` 到 `2026-05-14 23:59:00` |
| 原始分钟线数量 | `3,523,590` 根 |
| 正式测试样本 | 仅保留港股正常交易时段 |
| 正式测试样本数量 | `578,676` 根 |

说明：

- 原始下载数据是全天连续报价。
- 为了更接近港股真实交易场景，正式对照只保留港股正常交易时段。

## 2. 测试流程

### Version 5 原版

1. 直接由 1 分钟 K 线生成 `L0`
2. 再由 `L0` 递推 `L1`
3. 再由 `L1` 递推 `L2`
4. 输出 `L0/L1/L2` 与全部买卖点

### Rust 版

1. 由 Rust 生成 `L0`
2. 再接回 Version 5 已有的 `L1/L2` 递推规则
3. 输出 `L0/L1/L2` 与全部买卖点

说明：

- 当前 Rust 已完成的是 `L0` 这一层。
- `L1/L2` 仍复用 Version 5 的递推规则。
- 当前项目里，买卖点只在 `L0` 输出，`L1/L2` 输出的是递推后的结构结果。

## 3. 正式测试结果

### 3.1 默认规则

| 项目 | Version 5 | Rust |
|---|---:|---:|
| L0 线段数 | 3,822 | 3,822 |
| L0 中枢数 | 476 | 476 |
| L0 买卖点数 | 0 | 0 |
| L1 线段数 | 620 | 620 |
| L2 线段数 | 102 | 102 |
| 总耗时 | 15.384 秒 | 2.358 秒 |

结论：

- 默认规则下，两边买卖点一致，均为 `0`。
- 两边的主要数量结果一致。
- 但完整产物还不是逐字段完全一致。

### 3.2 放宽买卖点规则

| 项目 | Version 5 | Rust |
|---|---:|---:|
| L0 线段数 | 3,822 | 3,822 |
| L0 中枢数 | 476 | 476 |
| L0 买卖点数 | 567 | 567 |
| L1 线段数 | 620 | 620 |
| L2 线段数 | 102 | 102 |
| 总耗时 | 15.411 秒 | 2.410 秒 |

结论：

- 两边输出 `567` 个买卖点。
- 两边买卖点清单逐项完全一致。
- 这是当前最适合查看“买卖点产物”的结果。

## 4. 买卖点一致性

买卖点对照结果：

| 配置 | 结果 |
|---|---|
| 默认规则 | 一致，双方均为 `0` |
| 放宽买卖点规则 | 一致，双方均为 `567` |

放宽规则下，买卖点文件：

- `artifacts_hk_session_relaxed/version5_bsps.json`
- `artifacts_hk_session_relaxed/rust_bsps.json`

样例：

```json
{
  "idx": 0,
  "segment_idx": 10,
  "bar_idx": 1998,
  "t": "2018-01-10 01:36",
  "p": 446.113,
  "type": "s2",
  "is_buy": false,
  "is_seg": true,
  "is_sure": true
}
```

## 5. 效率提升

### 默认规则

| 版本 | 耗时 |
|---|---:|
| Version 5 | 15.384 秒 |
| Rust | 2.358 秒 |

提升：

- Rust 约快 `6.52` 倍

### 放宽买卖点规则

| 版本 | 耗时 |
|---|---:|
| Version 5 | 15.411 秒 |
| Rust | 2.410 秒 |

提升：

- Rust 约快 `6.40` 倍

说明：

- 这次测的是“真实全流程”，不只是 L0。
- 因为 L1/L2 仍然走 Version 5 的 Python 流程，所以总提升低于此前单测 L0 时的 `15 到 18` 倍。

## 6. 当前仍然存在的差异

正式测试样本里，双方主要数量已经一致，但完整产物还不是完全一致。

当前发现的首个差异：

| 项目 | 位置 | Version 5 | Rust |
|---|---|---|---|
| 线段确认状态 | segment `1607` | `is_sure = true` | `is_sure = false` |

这会继续影响：

- `L0` 完整 JSON 是否完全一致
- `L1` 线段明细是否完全一致
- `L2` 线段明细是否完全一致

因此，当前可以确认的是：

1. 买卖点已经一致。
2. 主要结构数量已经一致。
3. 但 Rust 版还不能被视为“整个 L0 到 L2 完全可替换 Version 5”。

## 7. 产物清单

### 数据

- `tencent_0700hkhkd_m1_normalized.csv`
- `tencent_0700hkhkd_m1_hk_session.csv`

### 默认规则产物

- `artifacts_hk_session/version5_L0.json`
- `artifacts_hk_session/version5_L1.json`
- `artifacts_hk_session/version5_L2.json`
- `artifacts_hk_session/version5_bsps.json`
- `artifacts_hk_session/rust_L0.json`
- `artifacts_hk_session/rust_L1.json`
- `artifacts_hk_session/rust_L2.json`
- `artifacts_hk_session/rust_bsps.json`
- `artifacts_hk_session/comparison.json`

### 放宽买卖点规则产物

- `artifacts_hk_session_relaxed/version5_L0.json`
- `artifacts_hk_session_relaxed/version5_L1.json`
- `artifacts_hk_session_relaxed/version5_L2.json`
- `artifacts_hk_session_relaxed/version5_bsps.json`
- `artifacts_hk_session_relaxed/rust_L0.json`
- `artifacts_hk_session_relaxed/rust_L1.json`
- `artifacts_hk_session_relaxed/rust_L2.json`
- `artifacts_hk_session_relaxed/rust_bsps.json`
- `artifacts_hk_session_relaxed/comparison.json`

## 8. 当前阶段判断

### 已经成立

1. 用真实腾讯案例跑全流程是可行的。
2. Rust 版在真实案例里已经能保持买卖点一致。
3. Rust 版在真实全流程里已经有约 `6.4 到 6.5` 倍的整体加速。

### 还没有成立

1. Rust 版还没有做到整个 `L0/L1/L2` 产物逐字段完全一致。
2. 当前还有一个历史线段的确认状态差异需要继续查清。

## 9. 建议的下一步

推荐顺序：

1. 优先修掉 `segment 1607` 的 `is_sure` 差异。
2. 再重新跑腾讯正式样本，确认：
   - `L0 JSON` 完全一致
   - `L1 segments` 完全一致
   - `L2 segments` 完全一致
3. 之后再把这套真实案例纳入固定回归样本。

## 10. 一句话结论

这次真实案例已经证明：  
**Rust 版在腾讯多年分钟线样本上，买卖点可以与 Version 5 保持一致，并把真实全流程速度提升约 6.4 到 6.5 倍；但要想把 Rust 当作完整替代版，还需要先修掉一个线段确认状态差异。**
