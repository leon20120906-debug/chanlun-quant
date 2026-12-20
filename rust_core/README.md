# Rust L0 引擎与 Python 运行适配器

本目录属于 ver9/V71 R4F 完整工程。Python 权威递归规则在 `../delivery/src`；MT5 和 A 股适配器在 `src/`。完整运行步骤见 [工程 README](../README.md)。

## 构建正式命令行工具

在工程根目录执行（需要 Rust 1.85+，Windows 使用 MSVC 与 C++ Build Tools）：

```powershell
cargo build --manifest-path rust_core/Cargo.toml -p chan-core-tools --bins --release --locked --target-dir rust_core/target
```

产物为 `rust_core/target/release/seg_runner.exe` 和 `cache_filter.exe`；保留 Cargo.lock，不能靠复制旧电脑 target 目录完成安装。Linux/macOS 可以编译命令行并做离线分析，MT5 Python 同步面向 Windows。

`crates/chan-core` 是底层 Rust 引擎，`crates/chan-tools` 是正式命令行工具，`crates/chan-py` 是可选 PyO3 桥接，不是 MT5 正式启动前置条件。可在已激活虚拟环境中 `pip install maturin` 后使用 `maturin develop --release --manifest-path rust_core/crates/chan-py/Cargo.toml` 构建桥接。

`config/mt5_sync.18.json` 使用 AUTO 发现终端，支持 `MT5_FILES_DIR` 显式覆盖；多终端应明确选定目标。`run_once.cmd`/`run_half_hourly.cmd` 继续委托根目录当前正式启动器。安装与离线自检不启动同步。

许可证见 LICENSE-APACHE；上游说明见工程 ACKNOWLEDGMENTS.md。
