# Clone 后验收清单（GitHub 用户）

目标：别人 `git clone` 后按本文能完成 **环境就绪** 与 **离线自检**；有 MT5 时再跑通烟雾同步。

## 0. 系统要求

| 组件 | 建议 |
|------|------|
| OS | Windows 10/11（完整 MT5 链路）；Linux/macOS 可做 Python/Rust 算法 |
| Python | 3.11+ |
| Rust | stable（[rustup](https://rustup.rs)），需要 L0 runner / MT5 时 |
| MT5 | 可选；`MetaTrader5` Python 包仅 Windows 常见 |

## 1. 安装

```powershell
cd chan.py_ver8
powershell -ExecutionPolicy Bypass -File scripts\setup_clone.ps1
python scripts\verify_clone.py
```

期望：`verify_clone: PASS`。

## 2. 离线测试（不依赖 MT5）

```powershell
pytest -q ^
  tests/test_mt5_indicator_startup_contract.py ^
  delivery/tests/test_json_contract.py ^
  delivery/tests/test_sidepath_periodic_integration.py ^
  delivery/tests/test_sidepath_mt5_indicator.py ^
  delivery/tests/test_same_level_sidepath_contracts.py
```

`test_same_level_sidepath_contracts` 依赖仓库内 `artifacts/l0_trend_visualization/*.json` 黄金样例。

## 3. 编译 Rust

```powershell
cargo build --manifest-path rust_core\Cargo.toml --workspace --bins --release
```

产物：`rust_core/target/release/seg_runner.exe`（Windows）。

若默认 toolchain 链接失败，可参考 `rust_core/.cargo/config.toml.example`（MSYS2 GNU），复制为 `config.toml` 并改路径。**不要提交你的本机 config.toml。**

## 4. MT5 烟雾（可选）

1. 编辑 `rust_core/config/mt5_sync.local.json`（由 template 生成）
2. `mt5_files_dir` 用 `AUTO` 或真实 `MQL5\Files`
3. 运行：

```powershell
python scripts\mt5\smoke_sync_once.py --symbol EURUSD --base-level 1M --days 3
```

## 5. 常见问题

### `ModuleNotFoundError: chan_recursive_engine`

```powershell
python -m pip install -e delivery/
# 或确保 PYTHONPATH / pytest.ini 的 pythonpath 生效
```

### 导入到了错误版本的包

卸载可编辑旧安装或保证本仓库 `delivery/src` 在 `sys.path` 最前（`add_project_paths()` / `pytest.ini`）。

### 测试找不着 golden JSON

确认 `artifacts/l0_trend_visualization/` 下有 `l0_four_center_*.json` 等文件；若你 clone 时被 LFS/忽略规则丢掉，从发布方重新获取 fixtures。

### 不想用本机绝对路径

所有脚本应通过 `scripts/_paths.py` 解析仓库根；贡献代码时不要写死盘符路径。

## 6. 不要提交的内容

- `**/*.local.json`、`config/telegram.local.json`、`.env`
- `var/`、`output/`、`rust_core/target/`
- 个人 MT5 terminal 路径、bot token
