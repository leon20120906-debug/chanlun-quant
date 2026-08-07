# 严格流程固化说明

目的：把当前这套三步流程（先非中枢、再中枢、后分类）稳定输出成固定文件，便于复盘和对比。

> 当前固化版本已内置“极值断口处理”：相邻直线若出现断口，会按高/低极值把两边端点统一到同一价格。

## 一键固化命令

```bash
python D:\trading\chan_recursive_engine\scripts\freeze_current_workflow_bundle.py ^
  --input D:\trading\chan_recursive_engine\artifacts\xauusd_1m_mt5_30d.json ^
  --days 20 ^
  --symbol XAUUSD ^
  --base-level 1M ^
  --max-depth 2 ^
  --output-dir D:\trading\chan_recursive_engine\artifacts ^
  --prefix xauusd_1m_20d_frozen
```

## 固化后文件

- `xauusd_1m_20d_frozen_input_snapshot.json`：本次使用的输入快照  
- `xauusd_1m_20d_frozen_l1_boundary_line_chart.html`：线段+边界线+左右分配标记  
- `xauusd_1m_20d_frozen_l1_boundary_line_chart.json`：边界与分配明细  
- `xauusd_1m_20d_frozen_l1_simplified_trend_center.html`：简化图（趋势=直线，中枢=矩形）  
- `xauusd_1m_20d_frozen_l1_simplified_trend_center.json`：简化图对应数据  
- `xauusd_1m_20d_frozen_l1_final_segments.json`：最终 L1 级别线段清单（用于程序消费）  
- `xauusd_1m_20d_frozen_freeze_manifest.json`：本次固化清单与摘要

其中关键字段：

- `joint_link_adjusted_trend_count`：极值断口处理生效次数  
- `adjacent_line_gap_count`：相邻直线断口数（目标为 0）  
- `continuity_check_passed`：断口检查是否通过（目标为 true）

## 解释规则（和图一致）

- 趋势段：用起止点画直线（上升/下降）
- 中枢段：用矩形表示（矩形上边=中枢最高，矩形下边=中枢最低）
- 走势边界：黄色虚线
- 左右分配标记：  
  - `L` 分给左侧走势  
  - `R` 分给右侧走势  
  - `L* / R*` 回退分配  
  - `O` 孤立分配
- 极值断口处理（J）：  
  - 左降右升：两边端点统一到低点  
  - 左升右降：两边端点统一到高点  
  - 同方向：上上取高、下下取低

## 验收标准（固化门槛）

- `adjacent_line_gap_count == 0`
- `continuity_check_passed == true`
- 同一输入重复执行，三份结果（HTML/简化JSON/最终L1 JSON）保持一致
