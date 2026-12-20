# 沪深 A 股 5 分钟当下选股

当前入口为项目根目录的 `run_a_share_l0.cmd`。普通手动运行只写本地报告。[可选的 Windows 定时任务](A_SHARE_AUTOMATION.md) 在工作日 16:00（北京时间）通过专用参数 `--daily` 启动自动选股，并向已核验的 Telegram 收件人发送当日买点正文和图册。

## 自动收盘任务

交易日先核验日历、封存代码和原生组件，再从通达信更新沪深股票池。只分析 15:00 已收盘的 5 分钟数据。非交易日跳过，未知日期阻断。收盘任务不读取持仓，不扫描卖点。正文与图册只收录同一份确认买点名单，缺少实际一类点记录时不回溯补二类点。个股失败单列，零成功时不发送选股结果。有效数据下无买点也会发空名单。

每日目录为 `var/output/a_share_current_l0/daily/YYYY-MM-DD`。程序保留当日股票池、逐股结果、`body.txt`、`daily_buy_charts.html` 和回执。首次启动即预留当日目录，重复启动只返回已有状态。查看 `run_receipt.json` 和 `progress-*.json` 跟踪任务。发送不确定时不得重复启动、重发或删除目录。仅在成功后用 `request.json` 绑定的冻结脚本复核。

```powershell
python -B -E -X utf8 "<bundle_root>\scripts\a_share\current_daily.py" --verify-only "<当日目录>"
```

## 通达信异常回包保留期

Windows 下，盘中、收盘和手动联网扫描在默认的 `diagnostics/tdx_rejected` 目录启用 NTFS 压缩。文件仍为原路径的完整 JSON。压缩不可用时沿用原写入流程。手动指定的诊断位置和离线扫描不做调整。

每次盘中任务正常结束并写完回执后，检查 `var/output/a_share_current_l0/intraday/YYYY-MM-DD/diagnostics/tdx_rejected`。仅清理采集和最后写入均已满 7 天的 13:00 异常回包。原任务须已完成至 15:00，启动记录和回执一致，且原进程确认退出。占用、关联恢复记录、来源不明或校验失败时保留。未成功运行的日期不触发清理，下次成功时再检查。

各日期的 `diagnostics/tdx_retention.json` 记录移除数量和原始字节数。`partial` 表示仍有保留项，后续复查。若清理中断停在 `started`，保留现场供核查。收盘、手动和旧版运行目录不自动删除。运行回执、报告、行情缓存和跟踪状态不在清理范围内。

## 手动查看

```powershell
.\run_a_share_l0.cmd
.\run_a_share_l0.cmd --offline --symbols 600000 000001
.\run_a_share_l0.cmd --positions "D:\自己的目录\positions.json"
```

- 缺省优先使用最近一次收盘任务的沪深股票池并刷新行情。`--symbols` 限定股票，`--offline` 只读缓存。仅使用交易日历对应的最新已收盘 5 分钟行情，至少 800 根。缺数据或行情滞后会单列失败。
- 只判当前 L0 走势，检查末段内部笔背驰及分型和 MACD。只推荐确认点，单中枢盘整背驰只观察。二类点依赖本入口此前实际确认的一类点，首次运行不回溯补点。
- 未指定真实持仓账本时只查买点。持仓文件格式见 [示例](../config/a_share_positions.example.json)。请填入实际持仓、可卖数量和有效期，成交后及时更新。只有该股在判定前已持有、当前仍可卖、账本在判定及出报告时都有效，才会列出持仓卖点。
- 本地结果见 `var/output/a_share_current_l0/latest.md` 和 `latest.json`，`state` 只保留识别二类点所需的一类点证据。可用 `--output-dir` 隔离报告和状态。跨越新收盘时复核入选股票，已过时的结果不推荐。全池初筛期间新出现的点可能要等下次扫描。

## 旧版每日扫描记录（入口已停用）

下文仅供核对旧报告。旧配置和命令不适用于当前手动选股。

```powershell
python scripts\a_share\run_daily_recommendation.py `
  --trade-date 2026-07-30 `
  --no-send
```

离线复查已有缓存：

```powershell
python scripts\a_share\run_daily_recommendation.py `
  --trade-date 2026-05-22 `
  --no-refresh `
  --no-send `
  --limit 10 `
  --max-workers 2
```

`--no-refresh` 是严格离线模式；缓存缺失时该股票失败，不会暗中访问网络。

## 唯一分析链

```text
沪深股票池 / TDX / 本地 K 线缓存
  → 当前 workspace target/release/seg_runner.exe 生成 L0
  → build_l0_to_l4_delivery
  → prepare_official_same_level_bundle
  → validate_l0_to_l4_sidepath_bundle（失败即该股票失败）
  → build_sidepath_signal_payloads / chan_bsp
  → 历史形态事件 / 当下区间套事件 / L0走势成形后的可撤销尾部观察
```

旧 A 股模块只保留股票池、TDX 和缓存适配。扫描器不调用：

- `a_share.batch_runner`
- `run_alternating_group_flow_from_l0_segments`
- `evaluate_buy_points`
- 旧 A 股评分器

## 交易日与闭合 K 线

- 请求日期必须等于每只股票最新闭合 K 线的日期；否则该股票以
  `requested_trade_date_not_available` 失败。
- 周末或节假日不会用上一个交易日的数据伪造当天结果。
- TDX 5 分钟 K 线按收盘时间戳处理，15:00 后立即包含 15:00 收盘条，不再额外加 5 分钟。
- 5 分钟默认要求最新数据时间达到 15:00；只有半天或停留在盘中快照的数据以
  `market_session_not_closed_in_data` 失败。
- K 线按本地 A 股时间判断闭合，未闭合尾条不进入 Rust、走势或买卖点分析。
- 股票池目前是沪深市场，不含北交所；报告不再称“全 A”。

## 候选口径

- `historical_morphology_events`：历史一、二、三类形态学买卖点，与当下交易判断物理分离。
  一类保留目标级别两中枢趋势及严格 MACD 背驰；二类保留一类形态锚点后的第一次
  同级别回试；三类保留中枢第一次离开后的第一次回抽且不回中枢。三类历史形态都不要求
  用当下 L0 区间套重新确认，也永不回填为实时信号。
- `confirmed`：仅来自 official `events` 中满足
  `TRIGGERED + trigger.status=TRIGGERED + freshness.fresh=true` 的事件；
  `actionability.status` 只允许 `ACTIVE` 或 `LOCAL_AUDIT_ONLY`。
- `watch`：仅来自 official `prospective_tail_setups`，且
  `watch_stage_eligibility.status=READY`。READY 必须由当前 tail 内 official
  L0 movement center core 证明；单根 L0 线段只能进入 `prewatch_tail_setups`，
  不得进入日报候选。
- 当下 `watch/events` 仍必须使用 L1→L0 区间套排查；历史形态事件不得进入
  这条实时确认链。
- 当前日快照适配 `1B/2B/3B/1S/2S/3S`、事件 ID、事件 revision、就绪状态、
  trigger、invalidation 和规则 revision；报告适配层不重新定义买卖点。
- “结构确认”只接受 `TRIGGERED + trigger.status=TRIGGERED + freshness.fresh=true`；
  当日历史 `NESTING_CONFIRMED` 不回填为候选。
- 候选不是自动下单信号。

## 二买 / 二卖历史与当下边界

- 历史 `2B/2S` 可以引用同一正式快照中的历史一类形态锚点，按第一次同级别回试记录为
  `historical_morphology`；它不要求区间套，且不可执行。
- 当下 `2B/2S` 仍要求此前真实闭合前缀已经持久化的一类实时锚点，并对当前关键腿完成
  区间套。单次每日快照不得把历史形态锚点伪装成实时锚点。
- 因此 coverage 同时声明
  `historical_second_class_morphology=true` 与
  `current_second_class_requires_realtime_first_anchor=true`；
  `current_second_class_once_daily_available=false` 明确表示扫描器没有实时锚点账本输入；
  `second_class_complete=false` 仅表示单次每日快照不能独立覆盖当下二类实时因果链，
  不再表示历史二类缺失。

## 覆盖与发布门槛

- 默认要求至少 95% 股票分析成功；低于门槛时状态为 `blocked`，退出非零且禁止发送正常 Telegram。
- 覆盖门槛通过但仍有少量单股失败时写入 `scan_failures.csv`。
- 覆盖门槛未通过时不生成或覆盖正式日报，只在运行日志目录写
  `blocked_scan_diagnostics.json` 和 `latest_error.json`。
- 有缓存时只重抓最新缓存点前 5 个日历日起的重叠尾部；不再每天对每只股票重拉 183 天全历史。
- 当前只完成 11 只本地缓存样本与 2 只多进程 smoke，尚未完成 5018 只全市场耗时验收。

## 输出

```text
output/a_share_daily/<交易日>/
├─ daily_candidates.json
├─ daily_candidates.csv
├─ daily_candidates.html
├─ scan_summary.json
├─ scan_results.json
└─ scan_failures.csv
```

HTML 中文使用楷体，英文、数字和代码字段使用 Times New Roman。

## 自动运行状态

本机旧计划任务 `ChanPy_CN_Nightly_FullScan` 仍指向已不存在的 ver3 路径。
本次没有迁移该外部计划任务：先完成 repo 内单票、样本池和全池验收，再单独迁移任务，
避免把未完成全池验收的新入口直接投入无人值守运行。

## V8 production supervisor (2026)

Use `scripts/a_share/run_daily_supervised.py` as the only unattended entrypoint. Production invocations must pass `--production-local` explicitly; the entrypoint does not auto-discover a repository-local overlay. It reads the explicit `config/a_share_trading_calendar_2026.json` whitelist (Asia/Shanghai); `UNKNOWN` is a hard failure and `CLOSED` creates a `SKIPPED` manifest. The child scanner is always invoked with `--no-send` and a unique `--run-id/--runtime-dir`. Telegram delivery belongs to the supervisor and is durable/idempotent.

Each successful run is isolated under `var/a_share/runtime/<YYYY-MM-DD>/<run-id>/` and contains `manifest.json`, `child_manifest.json`, heartbeat/progress, child stdout/stderr, and six reports (`daily_candidates.json`, `.csv`, `.html`, `scan_summary.json`, `scan_results.json`, `scan_failures.csv`). After SHA256 and publish-gate validation, a unique pending pointer is written while the manifest is `COMPLETING`; once the manifest is `SUCCEEDED`, that pending pointer is atomically promoted to canonical `latest_success.json`. Recovery promotes only pending pointers whose referenced manifest is already `SUCCEEDED`. The old same-day latest artifacts are never deleted.

Production report files are written under `var/output/a_share_daily/<YYYY-MM-DD>/<run-id>/`; the run manifest stores their absolute paths and hashes.

The snapshot coverage explicitly reports `causal_observer_capability=disabled` and `current_second_class_publishable=false`; historical 2B/2S morphology must not be described as a live causal signal. Prefix observation is available only through the independent observe-only causal entrypoint.
