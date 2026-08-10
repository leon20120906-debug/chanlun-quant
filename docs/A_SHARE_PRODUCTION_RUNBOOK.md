# A股 V8 无人值守生产运行手册

## 1. 生产入口与目录

只注册 `scripts/a_share/run_daily_supervised.py`。Task Scheduler 计划默认为禁用；先在测试机用 `--no-send` 验证。生产状态不写入任何 legacy 输出：

```text
var/a_share/runtime/<YYYY-MM-DD>/<run-id>/
var/a_share/state/                 # lock, Telegram delivery state
var/output/a_share_daily/<YYYY-MM-DD>/<run-id>/  # V8 report output
```

Telegram credentials 只从仓库根目录推导的 `config/telegram.local.json` 读取；日志和 manifest 只记录路径、状态、哈希，不记录 token/chat secret。PowerShell 中使用 `$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path`，不要写死机器路径。

先复制 `rust_core/config/a_share_production.local.template.json` 为同目录下被 gitignore 的 `a_share_production.local.json`，再按实际迁移结果核对 `var/a_share/cache`、`var/a_share/state`、`var/a_share/runtime` 与 `var/output/a_share_daily`。

生产任务必须显式传入 `--production-local rust_core/config/a_share_production.local.json`；入口不会因仓库中存在该文件而自动加载。省略该参数仅用于隔离的 CLI/测试运行。

## 2. 每日流程

1. supervisor 校验 2026 白名单。`CLOSED` 记录 `SKIPPED`；`UNKNOWN` 记录失败并停止，不猜节假日。
2. 获取 Windows `RunLock`。已有运行时返回冲突，不启动第二个扫描。
3. 创建不可复用的 run-id/run-dir，写 `STARTED` manifest，启动 child `run_daily_recommendation.py --no-send`。
4. child 每只股票写 progress/attempt history；只对 transient 错误重试，确定性数据错误不重试。
5. 4 小时硬超时终止整个进程树。崩溃或超时不生成成功指针；下次启动会把陈旧的 STARTED/HEARTBEAT 标记为 `ABANDONED`。
6. supervisor 校验 coverage gate、六个报告存在且 SHA256 可读；先写唯一 run-scoped pending pointer，进入 `COMPLETING`，再把 manifest 原子落为 `SUCCEEDED`，最后只将该 `SUCCEEDED` pending pointer 提升为 canonical `latest_success.json`。崩溃恢复只提升 manifest 已为 `SUCCEEDED` 的 pending pointer。
7. 通过持久化 Telegram delivery state 发送稳定 chunk。`IN_FLIGHT`/`UNCERTAIN` 不自动重发，人工核对后再处理。

PowerShell 查看 JSON/manifest 时必须显式指定 UTF-8，避免 Windows PowerShell
默认代码页破坏中文字段：

```powershell
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Get-Content -LiteralPath (Join-Path $RepoRoot 'var/a_share/runtime/<date>/<run-id>/manifest.json') -Encoding UTF8 -Raw
```

## 3. 2B/2S 因果边界

日报允许保留历史形态统计，但必须显示 `causal_observer_capability=disabled` 与 `current_second_class_publishable=false`。不能把回放终态或一次性快照写入实时账本。需要在线观察时单独运行 `scripts/a_share/observe_causal_prefix.py`，输入真实、连续、已闭合的 5M prefix、clock、snapshot revision；缺口会 fail-closed。该入口不发送 Telegram。

## 4. 迁移与回滚

使用 `scripts/a_share/migrate_production_data.py` 做普通文件复制和 SHA256 inventory；禁止 hardlink，源文件在复制前后必须保持同一 digest。迁移股票池后核对 inventory。安装任务前可用 `install_windows_tasks.ps1 -BackupTaskName <old>` 导出旧任务；脚本不会启停旧 live task。新任务无 `-Enable` 参数时保持禁用。

## 5. 故障判定

- `UNKNOWN` 日历、缺少 Rust binary/universe/cache、覆盖率不足、报告缺失/哈希不符：失败，不投递。
- child 非零退出、硬超时：`FAILED`；监督器异常：`ABANDONED`。
- Telegram `UNCERTAIN` 只表示投递状态不确定，不得当作扫描失败，也不得自动重复发送。

## 6. 文件安全威胁边界

repair manifest 的 `threat_model` 明确采用可信本机账户/ACL 边界：修复流程拒绝现存
symlink、junction 或其他 reparse component，并在每次读、移动、删除系统调用紧前复核
lexical containment、文件 identity 与 SHA256。该流程**不**声称能够防御拥有同一账户或
管理员权限的恶意并发进程；Windows/Python 没有可移植的 no-follow rename 原语，因此这类
竞态仍记录为 P2 残余风险。生产部署必须限制 `var/a_share`、`var/ops` 及 state lock 的
写权限，使用独立服务账户和 ACL，禁止在真实 TDX/canary/apply 前绕过锁或替换 canonical
roots。
