# L1 最终线段标准

## 目的

把 `K线 -> L0 -> L1` 全流程的最终输出固定成一组可继续递归的标准线段。

## 固定规则

- `begin_idx / end_idx`：底层 K 线范围
- `t1 / t2`：与底层 K 线范围对应的最左/最右时间
- `source_begin_idx / source_end_idx`：上一层线段范围
- `final_l1_segments.json` 的正式线段数组使用 `segments`
- 每根最终 L1 线段使用与 L0 相同的 `SegmentRecord` 结构

## 正式字段

- `idx`
- `begin_idx`
- `end_idx`
- `t1`
- `t2`
- `p1`
- `p2`
- `high`
- `low`
- `dir`
- `is_sure`
- `source_begin_idx`
- `source_end_idx`

## 说明

- 灰色中枢会被替换成 1 根正式 L1 线段
- 紫色中枢会被替换成 2 根或 3 根正式 L1 线段
- 极值修正与断口闭合已经进入统一主流程
- HTML 只负责展示，不再定义最终 L1 数据

## 当前统一出口

- 核心构建函数：`src/chan_recursive_engine/recursive/final_level1.py`
- 对外接口：`chan_recursive_engine.api.compute_final_level1_from_klines`
- 冻结产物：`scripts/freeze_current_workflow_bundle.py`
