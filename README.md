# chan.py_ver8

缠论结构分析工程：**Rust** 负责行情/L0 主链路，**Python** `chan_recursive_engine` 是 L0→L4 同级别规则与交付层的正式源。

适合：本地研究、MT5 画线同步、A 股扫描实验。默认高层级引擎为 `sidepath`（L0→L4）。

> Clone 后请先跑安装脚本与 `verify_clone`，不要假设本机已有行情缓存或 MT5 路径。

---

## 致谢与上游依赖

本仓库的**底层缠论结构实现**建立在开源项目 **[chan.py](https://github.com/Vespa314/chan.py)**（作者 [Vespa314](https://github.com/Vespa314)）之上。

| 说明 | 内容 |
|------|------|
| 上游项目 | [https://github.com/Vespa314/chan.py](https://github.com/Vespa314/chan.py) |
| 关系 | 笔 / 段 / 中枢 / K 线合并等经典结构层，源自或大量参考该项目的设计与实现 |
| 本仓库增量 | L0→L4 同级别递推、Rust 加速与 MT5/A 股交付链路、sidepath 规则与工程化脚本等 |

**特别感谢 Vespa314 与 chan.py 社区** 将缠论工程化并开源，使后续研究与改造成为可能。  
使用或二次开发时，请同时尊重上游项目的许可证与署名要求；本仓库的改动与扩展并不代表上游作者观点。

若你从本仓库受益，也请考虑给上游点星、阅读其文档，或按上游 LICENSE 履行义务：

```text
https://github.com/Vespa314/chan.py
```

---

## 30 秒了解结构

```text
delivery/          Python 包 chan_recursive_engine + MQL (delivery/mql)
rust_core/         Rust workspace + Python 桥 (mt5_sync_engine 等)
scripts/           编排入口 (_paths.py 为路径中枢)
tests/             跨层集成测试
docs/              架构与操作说明
var/ output/       运行时（gitignore，需本地生成）
```

| 能力 | 最低依赖 |
|------|----------|
| Python 规则 / 单测 / 离线分析 | Python 3.11+ |
| L0 高速计算 + MT5 同步 | + Rust toolchain + MetaTrader5 (Windows) |
| A 股日频扫描 | + 数据源配置与缓存 |

---

## 快速开始（推荐）

### Windows

```powershell
git clone <YOUR_REPO_URL> chan.py_ver8
cd chan.py_ver8

# 安装 Python 依赖、生成 local 配置模板、创建运行时目录
powershell -ExecutionPolicy Bypass -File scripts\setup_clone.ps1

# 自检（不需要 MT5）
python scripts\verify_clone.py

# 可选：编译 Rust 二进制（MT5 / L0 runner 需要）
powershell -ExecutionPolicy Bypass -File scripts\setup_clone.ps1 -BuildRust

# 可选：离线聚焦测试
powershell -ExecutionPolicy Bypass -File scripts\setup_clone.ps1 -RunTests
```

### Linux / macOS

```bash
git clone <YOUR_REPO_URL> chan.py_ver8
cd chan.py_ver8
bash scripts/setup_clone.sh
python3 scripts/verify_clone.py
# MT5 同步链路以 Windows 为主；Linux 可做 Python/Rust 算法侧开发
```

手动等价步骤：

```powershell
python -m pip install -r requirements.txt
# 从 *.template.json 复制并编辑 local 配置（setup 脚本会自动做）
cargo build --manifest-path rust_core\Cargo.toml --workspace --bins --release
```

---

## MT5 最小烟雾测试（Windows）

前置：本机安装 MetaTrader 5、已登录、Python 包 `MetaTrader5` 可用。

```powershell
# 1) 编译
cargo build --manifest-path rust_core\Cargo.toml --workspace --bins --release

# 2) 编辑本地配置（勿提交）
#    rust_core\config\mt5_sync.local.json
#    将 mt5_files_dir 设为 AUTO 或你的 MQL5\Files 路径

# 3) 单品种 smoke（默认写临时目录，不污染真实终端 Files）
python scripts\mt5\smoke_sync_once.py --symbol EURUSD --base-level 1M --days 3
```

成功时大致应看到 `status=ok`、非零 bars、以及 L0/L1/… 显示用 JSON。

周期同步入口：

```powershell
python rust_core\scripts\run_mt5_periodic_sync.py --help
# 或 delivery 包装 cmd（相对路径）
delivery\run_once.cmd
```

---

## 路径约定（贡献代码必读）

**禁止**硬编码 `D:\trading\...`、嵌套 legacy release 目录或时间戳 release 路径；生产代码统一使用 flat V8 `delivery/src`。

```python
from _paths import REPO_ROOT, DELIVERY_SRC, RUST_CORE_ROOT, add_project_paths
add_project_paths()
```

`scripts/_paths.py` 是唯一路径中枢。`pytest.ini` 已注入：

```text
pythonpath = delivery/src ; rust_core/src ; scripts
```

包名稳定（勿为了目录美观改名）：

- `chan_recursive_engine`
- `mt5_sync_engine` / `mt5_sync_support`

---

## 配置与密钥

| 文件 | 是否入库 | 说明 |
|------|----------|------|
| `*.defaults.json` / `*.template.json` | 是 | 安全模板 |
| `*.local.json` / `config/telegram.local.json` | **否** | 本机路径、Telegram token |
| `.env` | **否** | 环境密钥 |

模板：

- `rust_core/config/mt5_sync.local.template.json`
- `rust_core/config/a_share_production.local.template.json`
- `delivery/config/mt5_sync.local.template.json`
- `config/telegram.local.template.json`

Telegram 等凭据请用环境变量或 local 文件，**不要 push**。

---

## 常用脚本

```text
scripts/sidepath/     L0→L4 sidepath job / 校验
scripts/audit/        复盘 HTML、规则审计
scripts/a_share/      A 股日频 / 督导任务
scripts/mt5/          MT5 smoke
```

顶层 `scripts/*.py` 多为兼容 shim，旧命令仍可运行。

---

## 文档

- [docs/QUICKSTART.md](docs/QUICKSTART.md) — clone 后逐步验收
- [docs/ARCHITECTURE_BOUNDARIES.md](docs/ARCHITECTURE_BOUNDARIES.md) — 模块边界
- [docs/VER7_MIGRATION.md](docs/VER7_MIGRATION.md) — 历史迁移审计（只读参考）
- [docs/SIDEPATH_OPERATIONS.md](docs/SIDEPATH_OPERATIONS.md) — sidepath 运维

---

## 开发自检

```powershell
python scripts\verify_clone.py
pytest -q delivery/tests/test_json_contract.py delivery/tests/test_sidepath_mt5_indicator.py
# 全量较慢，且部分用例需要 fixtures / MT5 / 已编译 seg_runner
```

---

## 许可证

见 [LICENSE](LICENSE)。第三方依赖遵循各自许可证。

底层结构相关代码与思路依赖 **[Vespa314/chan.py](https://github.com/Vespa314/chan.py)**，请一并遵守该上游项目的开源许可与致谢要求。

---

## 免责声明

本项目仅供技术研究与结构分析，**不构成投资建议**。实盘交易风险自负。
