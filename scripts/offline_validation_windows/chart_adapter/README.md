# V66 Windows 离线图区

`build_charts.py` 读取 Windows 验收目录，生成可离线打开的单文件 HTML。浏览器按品种解压原始数据，五层共享 L0 来源编号和价格坐标。正式线段、本级完成线段和实际生成范围分别设开关。L4 只显示真实的终端正式投影，空投影的面板留空。

每个入图品种都需具备本机冷全量运行、内置检查、保存结果独立核验及完整进程计时的绑定证据。图内显示独立核验状态、绝对时长和实际层级数量。若已有适用的严格字段比较，可将同一结果的 `equivalence.json` 按品种目录传入，比较状态单列。历次尝试状态留在清单 JSON 中。

图形计算复用交接包 `gc7000_geometry.py` 的价格、时间、来源边界、确认和逐层投影检查。原 Viewer 的 Canvas/SVG 几何、交互与本地解压代码按固定 SHA 核用。数据读取逐个加载已独立核验的 GZIP 结果，宜在主引擎空闲时运行。历史恒生科技预览使用交接包已核验的五层图形，使用独立的历史标签和证据口径。

## 生成本机结果

```powershell
$acceptanceTask = 'D:/example/acceptance/sample'
$frozenP9 = "$acceptanceTask/work/frozen/chan.py_ver9"
$chartAdapter = "$acceptanceTask/work/chart_adapter"
$chartOutput = "$chartAdapter/windows_p9_chart_next"
python -B -X utf8 "$chartAdapter/build_charts.py" `
  --handoff "$acceptanceTask/work/handoff/multisymbol_intake" `
  --runs-root "$acceptanceTask/artifacts/runs/p9-native-gc7000" `
  --dataset-manifest "$frozenP9/validation_inputs/manifest.json" `
  --source-manifest "$frozenP9/V66_PERF9_SOURCE_MANIFEST.json" `
  --profile "$acceptanceTask/artifacts/profiles/p9-v1/gc7000.json" `
  --expected-profile-sha256 d90428f55e6e7aa0e1e3a5e9cf12e93dca7704b4232fb63a8bdfbc3764503437 `
  --output "$chartOutput.html" --report "$chartOutput.json"
```

同一命令只读取所选版本与运行配置。用 `--require-all` 要求 18 个品种全部可绘图。用 `--comparisons-root` 传入含 `<stub>/equivalence.json` 的严格比较结果。输出名称每次选新路径，旧阶段的 HTML 和结果清单保留。

## 浏览器核验与 PNG

```powershell
$env:TEMP = "$acceptanceTask/tmp"
$env:TMP = $env:TEMP
$env:TMPDIR = $env:TEMP
python -B -X utf8 "$chartAdapter/browser_check.py" `
  --html "$chartOutput.html" --png "$chartOutput.png" --report "$chartOutput.browser_qa.json"
```

浏览器核验使用本机 Microsoft Edge 和 Python Playwright，逐品种切换图形并检查五层数量、缩到末 20%、虚线开关、末根真实来源、L4 空画布与离线加载。PNG 对应下拉列表的第一个品种，HTML 保留所有已绘制品种的交互图。

## 已保存预览

- `historical_hktech.html` 展示已核验的历史恒生科技结果。来源 2,369 根，L0–L4 正式数量 2,362 / 333 / 54 / 7 / 0。
- `historical_hktech_browser_qa.json` 与 `historical_hktech.png` 保存已执行的浏览器证据。
- `windows_p9_progress.html` 是本次 Windows 德国40冷全量运行期间的 18 品种状态快照。
