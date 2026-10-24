# L0 → L4 稳定性规划

## 当前架构判断

生产分析应固定在 `same_level_recursive.py` 的 `classify_l0_to_l4()`。旁路 HTML、
审计脚本和历史实验模块不能成为新的规则真源。

当前最大风险不是递归深度，而是 `l0_movement_classifier.py` 同时承载大量历史阶段，
文件已接近 474 KB。现在直接大拆该文件会造成规则回归，因此暂不做广泛重构。

## 已完成

1. 递归上限硬限制为 L4。
2. 每一级复用同一分类、审计、A/B复杂中枢拆分和端点规则。
3. GG/DD 单段转折组可独立投影到高一级。
4. 高层 segment 保留根 L0 来源。
5. 兜底修复不再深拷贝整份大型分类结果，只读取 `segments/final_units`。
6. 相关脚本通过 `scripts/_paths.py` 定位版本，避免时间戳路径漂移。
7. 新增原子写入的旁路交付包：每级 segment、完整包、manifest 和根L0溯源表。
8. manifest 内置质量门：仍有审计失败时标记 `degraded`，禁止误认为可替换主流程。
9. 新增逐层异常清单，明确区分 `head/tail/middle`；只有中间失败会阻止影子对比准入。
10. 新增旁路与主流程 L1/L2 的只读端点、转折点和数量差异报告。
11. 主流程对比仅用于发现异常，不作为旁路正确性的判定标准；旁路允许形成不同且更细的结果。
12. 高层端点合法性按可见 segment 顶点 `p1/p2` 判断，不再被其内部嵌套低级别波动误报。
13. 新增可恢复生产任务：单实例锁、进度文件、输入 revision 缓存、追加识别、错误文件和原子影子输出。
14. 缓存命中改为完整代际校验：25个旁路产物必须可读、revision正确，并与full bundle逐项一致；损坏后自动重算。
15. 每级新增覆盖守恒：walk与boundary pending必须完整、无重复覆盖输入，pending只能位于首尾。
16. 单段转折必须有合法来源、处于内部且与左右方向构成反向转折；所有MT5记录改为全量契约检查。
17. 作业锁改为原子抢占，旧锁只有在持有进程已退出时才可回收。
18. 写入先生成完整generation，再以manifest最后提交；周期manifest显式输出sidepath健康状态和alert_required。
19. 当前18份真实M1输入全部通过旁路生产门禁，Python全量331项测试通过。
20. MT5发布新增generation一致性握手：提交标记最后发布，指标逐层绘制前核对L0～L4 revision，跨代期间保留上一代对象并等待完整新代。

## 下一阶段优先级

### P0：稳定生产契约

- 为递归 JSON 增加独立契约测试和 schema 示例。
- MT5 主流程接入前保持旁路输出，不覆盖现有 L1/L2 文件。
- 每次规则修改必须跑500段黄金样本、EURUSD/NZDUSD完整输入和可视化对比。

旁路交付命令：

```powershell
python scripts\generate_l0_to_l4_sidepath_bundle.py `
  --input-json <L0_full.json> --symbol EURUSD --base-level 1M `
  --stub EURUSD_1M --output-dir artifacts\l0_to_l4_sidepath
```

输出文件全部带 `_sidepath`，不会覆盖主流程 MT5 文件。

主流程影子对比：

```powershell
python scripts\compare_l0_to_l4_sidepath_with_main.py `
  --sidepath-full <sidepath_full.json> --main-l1 <L1_full.json> `
  --main-l2 <L2_full.json> --output-json <compare.json>
```

旁路自身的严重异常定义为：中间位置仍有未解决结构/端点错误、非法段数、相邻同向、
内部残留或投影数量不一致。首尾数据不足单独记录，不计入 `severe_anomaly_count`。

生产式单次任务：

```powershell
python scripts\run_l0_to_l4_sidepath_job.py `
  --input-json <L0_full.json> --symbol EURUSD --base-level 1M `
  --stub EURUSD_KL_TYPE_K_1M `
  --output-dir output\l0_to_l4_sidepath\EURUSD_KL_TYPE_K_1M `
  --mt5-shadow-dir rust_core\artifacts\mt5_sync_sidepath\EURUSD_KL_TYPE_K_1M
```

当前只识别追加输入，仍执行安全的完整重算，并在 manifest 中记录
`append_detected_full_recompute`。真正的尾部增量重算尚未启用，因为新增尾段可能改变前一走势边界。

周期同步已通过独立子进程接入：

- 默认配置保持关闭；本机 `mt5_sync.local.json` 已开启。
- 旁路失败默认只记录到主周期 manifest，不导致原 L0/L1/L2 同步失败。
- `sidepath_l0_to_l4_strict=true` 时才把旁路失败升级为周期失败。
- 子进程有独立1800秒超时，输出仍位于 `mt5_sync_sidepath`，不会覆盖主MT5文件。
- 同一输入在后续周期直接缓存命中，真实EURUSD批次耗时约0.02秒。

交付前现在执行独立契约验证：L0～L4 schema、revision、连续索引、方向交替、
根L0溯源、中枢范围和严重异常门禁。验证失败时不覆盖上一份有效输出。

每次输入revision变化前，会把旧manifest、progress和anomalies保存到
`history/<timestamp>_<revision>/`，默认保留最近10版。批处理同时生成
`sidepath_health.json`，汇总稳定任务数、严重异常、轻微端点偏差、首尾待确认和错误数。

影子目录现在同时输出MT5兼容的L0～L4线段与中枢文件。单层文件使用现有
`revision/combined_date/segment_count/segments`和`mt5_centers_v1`契约；组合显示文件
使用`mt5_sidepath_display_v1`，默认只携带最近L0=500、L1=300、L2=100、L3=50、L4=20
以及每层最近20个中枢，避免MT5每次解析完整历史。

### P1：性能

- 为每层记录分类、审计、修复、投影耗时。
- 只在审计发现 A/B 或端点异常时运行对应修复阶段。
- 对中心重扫增加按 final-unit 范围的缓存；缓存键必须包含输入 revision。

### P2：安全拆分巨型模块

- 先把最终装配、审计、递归的公共数据结构固化成类型。
- 再从 `l0_movement_classifier.py` 提取纯读取的中心扫描器。
- 最后才考虑移动带有边界修改的 Stage1/Stage3/Stage5 逻辑。
- 每次只移动一个职责，并以黄金签名证明行为不变。

## 明确不做

- 不递归到 L5 以上。
- 不用高层结果反向修正低层。
- 不把 GG/DD 单段例外推广到普通走势。
- 不为追求文件变小而重写已验证的主分类器。
- 不直接替换现有 MT5 L1/L2 生产输出，直到旁路稳定性验证完成。
