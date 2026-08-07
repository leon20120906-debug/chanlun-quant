# ver5 + Rust 迁移交接包说明

## 1. 包的定位

这不是“Rust 已经完全替代 ver5 的最终交付包”，而是当前阶段的完整交接包。

当前事实：

1. `chan.py_ver5_release_20260511_120936(1)` 仍然是完整交付版。
2. `chan-core-2026-final` 是 Rust 核心重写版，已经完成大部分核心分析能力与本阶段的后半段迁移验证。
3. Rust 版目前还不能单独替代 ver5 的全部交付能力。

## 2. 两个项目当前分工

### ver5 目前承担

- MT5 同步
- JSON 输出
- L0 到 L2 的完整递推流程
- 信号相关逻辑
- 通知与部署脚本
- MQL 文件与 EA / 画线组件
- 新机器部署资料

### Rust 目前承担

- 更工程化的核心分析层
- K 线、笔、线段、中枢、买卖点等高性能计算
- 快照、持久化、多周期等核心能力
- 本阶段已经迁移并验证过的 Version 5 后半段能力

## 3. 当前已经完成的 Rust 迁移

已完成并已对照验证：

1. 线段中枢
2. 买卖点
3. 严格结构标注
4. 中枢间趋势处理
5. 最终输出整理

详见：

- `migration_notes/RUST_VER5_BACK_HALF_STAGE_SUMMARY.md`
- `migration_notes/FULLFLOW_REPORT.md`

## 4. 当前还没有完成的事

1. Rust 还没有单独覆盖 ver5 的全部交付层。
2. `L1/L2` 仍主要依赖 ver5 现有流程。
3. 真实腾讯案例中，仍有一个历史线段确认状态差异需要继续修复。
4. 因此，Rust 目前更适合被看作“正在替换 ver5 的核心实现”，而不是“已经可以完全取代 ver5 的最终版本”。

## 5. 本包包含内容

### `rust_core/`

- `chan-core-2026-final` 完整源码与配套组件
- 保留：
  - `crates`
  - `pychan`
  - `config_sets`
  - `docs`
  - `script`
  - 根目录配置文件

### `ver5_delivery_layer/`

- `chan.py_ver5_release_20260511_120936(1)` 的完整交付层
- 保留：
  - `src`
  - `config`
  - `scripts`
  - `docs`
  - `wheelhouse`
  - `*.mq5`
  - `*.ex5`
  - 根目录启动与部署文件

### `migration_notes/`

- `RUST_VER5_BACK_HALF_STAGE_SUMMARY.md`
- `FULLFLOW_REPORT.md`
- `HANDOFF_PACKAGE_README.md`

### `case_study_tools/`

- 腾讯真实案例相关脚本：
  - `normalize_dukascopy_csv.py`
  - `run_fullflow_compare.py`
  - `render_case_html.py`

## 6. 本包排除内容

为了避免把缓存和大体积生成物一起交付，本包排除了：

- Rust `target`
- Rust `test_data`
- Python `__pycache__`
- `.pyc`
- `.DS_Store`
- 腾讯真实案例的大体积数据文件
- 腾讯真实案例生成出的 JSON / HTML / PNG 结果

## 7. 推荐使用方式

### 如果目标是“继续开发”

先看：

1. `migration_notes/HANDOFF_PACKAGE_README.md`
2. `migration_notes/RUST_VER5_BACK_HALF_STAGE_SUMMARY.md`
3. `migration_notes/FULLFLOW_REPORT.md`

### 如果目标是“继续把 Rust 接回 ver5”

重点看：

1. `rust_core/chan-core-2026-final/crates/chan-tools/src/bin/version5_front_half_runner.rs`
2. `rust_core/chan-core-2026-final/crates/chan-tools/src/bin/version5_back_half_runner.rs`
3. `ver5_delivery_layer/chan.py_ver5_release_20260511_120936(1)/src/chan_recursive_engine`
4. `ver5_delivery_layer/chan.py_ver5_release_20260511_120936(1)/scripts`

### 如果目标是“直接交付使用”

当前仍应以 `ver5_delivery_layer` 为主。

## 8. 一句话结论

当前阶段最准确的表述是：

**ver5 仍是完整交付版，Rust 已经完成核心能力重写和关键迁移验证，但还没有完全替代 ver5 的交付层。**
