# Windows 已保存结果对照

入口接受 Windows supervisor 产生的运行目录、同级按品种目录保存的归档，或明确指定的单次尝试。运行目录模式选择每个清单品种最新的完整计算尝试，跳过预检记录。即使最新计算失败或仍在运行，它也保留此次状态。需要用更早一次结果时，显式指定该次尝试。

```powershell
$session = 'D:/example/acceptance/sample'
$py312 = 'python'
$p9 = "$session/work/frozen/chan.py_ver9"
$intake = "$session/work/handoff/multisymbol_intake"
$params = @(
    '--before-runs', "$session/artifacts/runs/p8-native-gc7000",
    '--after-runs', "$session/artifacts/runs/p9-native-gc7000",
    '--before-source-manifest', "$intake/source_PERF8/frozen_source_manifest.json",
    '--after-source-manifest', "$p9/V66_PERF9_SOURCE_MANIFEST.json",
    '--dataset-manifest', "$p9/validation_inputs/manifest.json",
    '--tools', $intake,
    '--symbol', '德国40指数',
    '--output', "$session/artifacts/comparison_adapter/results"
)
& $py312 -P -s -B -u -X utf8 "$session/work/comparison_adapter/compare_windows_runs.py" @params --plan-only
```

`--plan-only` 核对输入、源码和工具清单，选定原始回执，只读取小文件。处理完真实结果后去掉该选项。全品种用 `--all` 代替 `--symbol`。单品种可以将一侧或两侧的 `--*-runs` 换成 `--*-attempt`，参数值可用确切尝试目录、其 `run` 目录或完整 outcome 文件。替换源码时同步给对应冻结清单，P8 原源码副本可通过 `--before-source-root` 显式提供。命令中的 runs roots 应替换成实际批次路径。

每一批创建独立目录并持续保存 `batch.json`。每品种的 `receipt.json` 记录运行选择、输入 SHA、原结果状态、分步命令、耗时和证据哈希。工具、日志和 SQLite 同步留档。严格对照使用冻结的原比较 policy，前后均需要原内置检查和独立保存结果核对通过，且全部适用业务字段相等。

旧版完整输出若仅遭到已复核的固定中枢成员重叠误报，原纠正工具将独立重验已保存内容。通过后对原始 outcome 运行诊断比较，保留旧错误和诊断回执的 `passed=false`。源码清单、独立纠正结果和业务字段差异分别可核对。旧版缺少完整输出时，只记录新版独立核验和缺少基线。

实际全量对照中，只有所有请求都严格对照通过时入口才返回 0。计划模式返回 0 仅表示材料和选择检查成功。完整结果比对顺序执行，在 D 盘尝试目录保存临时文件和指标。
