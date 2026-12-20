# 离线验证单品种完整分析用时

在项目根目录运行下面这一条命令，把路径换成已经保存好的完整品种数据：

```bat
run_full_analysis_benchmark.cmd "D:\data\德国40指数_KL_TYPE_K_1M_combined_klines.json"
```

脚本默认使用本项目 `rust_core\target\release\seg_runner.exe`。如果可执行文件在其他位置：

```bat
run_full_analysis_benchmark.cmd "D:\data\德国40指数_KL_TYPE_K_1M_combined_klines.json" --rust-bin "D:\current_project\rust_core\target\release\seg_runner.exe"
```

如果输入是生产分析阶段保存的、**全部已经收盘**的 CSV，明确传入品种名和收盘声明。CSV 需要 `time,open,high,low,close` 列，可带 `volume` 列：

```bat
run_full_analysis_benchmark.cmd "D:\data\德国40指数_KL_TYPE_K_1M_klines.csv" --symbol 德国40指数 --all-bars-closed
```

也可以直接运行 Python，适用于 Windows、Linux 和 macOS：

```sh
python scripts/benchmark_mt5_full_pipeline.py /path/to/combined_klines.json --rust-bin /path/to/seg_runner
```

## 计时包含什么

入口复用当前源码的生产流程，包含：完整输入读取和校验、Rust K 线转 L0、L0 索引规范化、生产完整 L0–L4 分析、MACD/买卖点与观察状态、完整审计、落盘发布，以及发布文件一致性校验。它不访问 MT5 获取行情，所有发布文件放到新建的离线目录，不写入真实终端。

每次运行都是新目录、`force_full=True`、`update_mode=full`、没有旧分析状态。它不按日期或数量裁剪数据，也不改生产规则。默认沿用生产的收盘证明：最后一条 K 线没有后一条记录来证明已收盘，所以排除这条尾部未证明 K 线。`--all-bars-closed` 只用于调用者确认全部已收盘的分析输入。输出同时记录输入总条数、实际分析条数及首尾时间，可直接核对是否完整。

如果 `_combined_klines.json` 旁边存在生产缓存的 generation 文件，会先严格校验并读取其引用的全部增量，避免只分析旧 base 文件。缓存不完整就报错，不会悄悄退回旧数据。请使用一份稳定的数据副本，并把缓存伴随目录一起复制。

**20 分钟是完成后的验收标准，不是中止时限。** 超过 20 分钟仍会继续完整计算并保存结果。Rust 调用沿用生产的 300 秒超时，Python 全量分析不另设截止时间。原有买卖点历史锚点补建预算等生产参数保持原样，已有的环境变量也会记录在结果中。

## 到哪里看结果

默认输出目录是 `artifacts/offline_full_analysis/<时间戳>/`，也可用 `--output` 指定一个全新或空目录。现有非空目录会被拒绝，避免复用旧结果。每 15 秒会输出当前阶段，过程中可以打开 `progress.json` 看进度。

| 文件或目录 | 内容 |
| --- | --- |
| `summary.json` | 总秒数、总分钟数、分阶段秒数、条数、生产质量门、买卖点状态、20 分钟验收结论 |
| `run_manifest.json` | 输入、源码和 Rust 二进制标识、运行参数；哈希自动计算，不需要手填 |
| `events.jsonl`、`progress.json` | 阶段进度和时间点 |
| `recursive_l0_input.json` | 本次 Rust 结果经过生产规范化后的全部 L0 输入 |
| `contract_validation.json` | MT5 发布文件的一致性校验结果 |
| `local/` | 生产流程生成的本地完整审计、状态和发布结果 |
| `mt5_preview/` | 本次离线生成的 MT5 文件，不进入真实终端目录 |

`summary.json` 中 `pipeline_validation_passed=true` 表示生产完整审计、结构校验、信号阶段和输出合同均通过；`acceptance_passed=true` 还要求完整流程在 1200 秒内完成。失败后很快退出不算达到 20 分钟目标。退出码 `0` 表示两项都通过，`3` 表示完整流程通过但超过目标，`2` 表示未通过，`130` 表示用户中断。

`stage_seconds` 是入口的主要阶段用时，`sidepath_stage_seconds` 是生产分析内部已有的细分计时，`progress_intervals` 提供相邻进度事件之间的实际耗时。这三个视角有包含关系，不能相加当作总用时；总用时以 `total_wall_seconds` 为准。历史锚点补建仍按现有生产预算运行，其状态另存为 `first_class_anchor_replay_status`。

## 如何做前后对照

使用同一台机器、同一个稳定输入文件、同一个 Rust 二进制，分别在原源码目录和优化源码目录运行。每次使用新输出目录，并尽量避免同时运行其他全量分析。输入、源码版本和二进制标识都在结果中，可核对测量口径。它没有旧离线验收脚本中的 V66 版本锁。

这个入口自带的 stub 测试验证参数传递、全量输入、收盘边界、失败处理和离线输出路径。**stub 测试不代表真实 Rust 端到端速度**；只有上述命令使用实际 `seg_runner` 跑出的完整结果，才能用于判断某台机器是否达到 20 分钟。
