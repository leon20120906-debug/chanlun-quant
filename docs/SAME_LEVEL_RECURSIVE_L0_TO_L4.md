# 同级别递归：L0 → L4

## 稳定公共入口

```python
from chan_recursive_engine.pipeline.same_level_recursive import classify_l0_to_l4

report = classify_l0_to_l4(l0_segments, symbol="EURUSD")
```

项目只支持并验证 `L0 → L4`。底层兼容入口 `classify_same_level_recursive()` 的
`max_level` 只允许 `1..4`，禁止意外递归到 L5 以上。

## 每层固定流程

```text
当前层 segment
→ 原同级别走势分类
→ 最终兜底审计
→ A类（中枢≥9段）拆分
→ B类（相邻中枢 GG/DD 重叠）拆分
→ 必要时使用 5+1+3 单段转折例外
→ 端点极值局部重分
→ 每个确认走势投影成下一层的一根 segment
```

`ggdd_single_segment_turn=true` 的单段转折组是确认走势，会独立投影为下一层
segment，并保留根 L0 映射。普通场景仍禁止单段走势。

## 不变量

1. 每层相邻确认走势方向必须相反。
2. 普通走势至少3段且为奇数；单段只允许 GG/DD 的受控 `5+1+3` 例外。
3. 每个高层 segment 保留：
   - `source_level_local_indices`
   - `source_root_l0_segment_indices`
   - `source_final_unit_id`
   - `source_is_ggdd_single_segment_turn`
4. 高层结果不反向修改低层边界。
5. 输入不足时允许在 L1、L2 或 L3 停止，不伪造 L4。
6. `boundary_pending` 不投影到更高层。

## 验证

```powershell
python scripts\generate_same_level_recursive.py
python scripts\validate_same_level_recursive_full_inputs.py
```

默认产物位于：

```text
artifacts/l0_trend_visualization/l0_to_l4_recursive_500.json
artifacts/l0_trend_visualization/l0_to_l4_recursive_500.html
artifacts/l0_trend_visualization/same_level_recursive_full_input_validation.json
```


## 最终异常兜底

1. 先按既有 A 类（9 段扩展）和 B 类（GG/DD 波动区间重叠）规则拆分。
2. 局部方案失败时，可完整重开结构子块，但保持重开窗口外边界与全部 L0 覆盖不变。
3. 名义反向块实际仍沿前后同方向运行时，将“同向 + 假反向 + 同向”合成为一个走势，再重新审计复杂中枢。
4. L1 以上端点极值统一使用可见 `p1/p2`，不使用下层内部影线否决视觉极值。
5. 只有输入首尾的方向不确定块允许不投影；中间方向错配属于严重异常。
6. 每根高层线段必须满足：几何方向与来源走势一致、相邻方向交替、索引连续、根 L0 映射完整。
