# AI 使用说明：chan.py_ver8 delivery 包

## 结论
这是 Windows/MT5 可迁移发布包。目标是让新系统在无项目历史数据、无过程产物的情况下初始化环境并运行 MT5 同步流程。

## 包内包含
- src/：核心 Python 包 chan_recursive_engine（正式 production_api，L0→L4 sidepath）
- scripts/：生产运行和安装脚本
- config/：默认配置与示例配置；权威运行配置在 rust_core/config；已排除 *.local.json
- docs/：项目说明文档
- wheelhouse/：离线 Python 依赖 wheel 缓存
- DrawChanSidepathL0L4/DrawChanSidepathCentersL0L4：MT5 sidepath 指标（含兼容旧指标）
- ChanAutoTraderEA.mq5/.ex5：MT5 EA 文件
- setup_new_machine.cmd：新机器初始化入口
-
un_once.cmd：单次同步入口
-
un_half_hourly.cmd：半小时循环同步入口

## 已排除
- data/：数据文件
- rtifacts/、output/：运行结果和过程产物
- rchive/：历史归档
- .pytest_cache/、__pycache__/、*.pyc：缓存
- 大部分 generate_*、预览、walkforward、临时研究脚本：试验/过程代码
- config/*.local.json：本机路径或潜在敏感配置

## 新系统前置条件
1. Windows。
2. Python 3.11+ 已安装，并且 py -3.11 或 python 可用。
3. MetaTrader 5 已安装并登录。
4. MT5 中能正常看到目标品种，例如 XAUUSD。

## 初始化
在项目根目录执行：

`at
setup_new_machine.cmd --symbols XAUUSD
`

此命令会：
1. 创建 .venv。
2. 从 wheelhouse/ 离线安装依赖。
3. 以 editable 方式安装当前项目。
4. 自动定位 MT5 的 MQL5\Files 目录。
5. 生成 config\mt5_sync.local.json。
6. 尝试把 sidepath 指标与公共 include 复制到 MT5 Indicators\Free Indicators。

如果自动定位 MT5 失败，显式传入：

`at
setup_new_machine.cmd --mt5-files-dir "C:\Users\<USER>\AppData\Roaming\MetaQuotes\Terminal\<TERMINAL_ID>\MQL5\Files" --symbols XAUUSD
`

## 运行
单次生成：

`at
run_once.cmd --symbols XAUUSD
`

半小时循环：

`at
run_half_hourly.cmd --symbols XAUUSD
`

底层入口等价于：

`at
scripts\run_mt5_sync_once.cmd --symbols XAUUSD
scripts\run_mt5_sync_half_hourly.cmd --symbols XAUUSD
`

## 输出位置
默认输出到：

- 项目内：rtifacts\mt5_periodic_sync\...
- MT5 读取目录：初始化时写入 config\mt5_sync.local.json 的 mt5_files_dir

典型文件：

- *_L0.json
- *_L1.json
- *_L2.json、*_L3.json、*_L4.json
- *_L0_centers.json … *_L4_centers.json、*_mt5_display.json
- *_sync_manifest.json

## AI 接手检查清单
1. 先读 pyproject.toml 和 rust_core\config\mt5_sync.defaults.json。
2. 生产入口是 rust_core\scripts\run_mt5_periodic_sync.py；delivery CLI 仅委托它。
3. 如 MT5 路径失败，检查
esolve_mt5_files_dir 的路径发现逻辑。
4. 如果依赖安装失败，检查 wheelhouse/ 是否缺少对应 Python/Windows 版本 wheel。
5. 不要把 data/、rtifacts/、output/ 当成必须文件；它们在此发布包中应为空或不存在。

## 风险
- MetaTrader5 Python 包依赖本机 MT5 终端和账户状态；离线 wheel 只解决 Python 包安装，不保证券商服务器、品种名、登录状态正确。
- Python 主版本不匹配可能导致 wheel 无法安装。此包按当前机器 Python 3.11 下载依赖。
- config\mt5_sync.local.json 是新机器生成的，不应跨机器复用。
