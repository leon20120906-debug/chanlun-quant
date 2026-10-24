# L0-L4 旁路运行维护

## 边界

旁路使用自己的已认可切分规则。主流程只提供原始 L0 输入和周期调度能力，主流程输出与旁路输出不做一致性验收。

正式主流程目录、正式指标对象和旁路目录相互隔离：

```text
output/l0_to_l4_sidepath/                 旁路生产结果
rust_core/artifacts/mt5_sync_sidepath/    旁路影子副本
MQL5/Indicators/ChanSidepath/             独立旁路线段指标与L0～L4中枢指标
MQL5/Files/*_sidepath_*.json              旁路实时显示文件
```

## 每轮处理

1. 主流程产生新的 `L0_full.json`。
2. 旁路独立递归到 L4。
3. 执行结构、映射、复杂中枢和端点异常门禁。
4. 门禁通过后先在 generation 临时目录完整写入并校验，再提交生产文件；manifest 最后提交，失败时清理临时代际并保留上一份有效 manifest。
5. 再原子发布 12 个轻量 MT5 文件；generation 提交标记最后发布。MT5 指标只有在L0～L4文件revision全部匹配同一generation时才开始分层绘制，正式MT5文件不被覆盖。
6. 输入及算法 revision 未变化且全部缓存文件通过 JSON、revision 和结构门禁时才使用缓存；仍重新发布 MT5 文件以修复终端侧缺失。

## 健康标准

`sidepath_health.json` 同时满足以下条件才是 `healthy`：

- 至少有一个完成或缓存命中的任务；
- 每个任务 `sidepath_core_stable=true`；
- 严重中间异常为 0；
- 开启 MT5 发布时，每个任务完整发布 12 个文件；
- 本轮没有任务异常。

边缘数据不足和已接受的一段端点轻微偏移继续记录，但不冒充严重结构错误。

## 手工检查

```powershell
python scripts\check_l0_to_l4_sidepath_mt5_runtime.py `
  --terminal-root C:\Users\lenovo\AppData\Roaming\MetaQuotes\Terminal\9D63A70C6FC86A19F92608348F3E6BB8 `
  --symbols EURUSD NZDUSD `
  --base-level 1M
```

该命令检查指标安装、JSON 可读性、revision、五层线段/中枢文件、组合显示文件和遗留临时文件。

## 故障恢复

- 终端 JSON 缺失：重新执行旁路批任务即可；缓存命中也会恢复。
- 旁路计算失败：旧的有效 manifest 和 MT5 文件保留，不发布半成品。
- 本地缓存损坏或缺少任一线段/中枢文件：自动放弃缓存并完整重算。
- 请求的品种输入缺失：批任务标记 `partial/degraded`；strict 模式返回失败，不得伪报 healthy。
- 锁文件残留：超过 `stale_lock_seconds` 自动清理；未超时则拒绝并发覆盖。
- 算法代码变化：algorithm revision 自动变化，缓存失效并完整重算。
- 正式主流程异常：旁路失败只记录在独立 manifest；非 strict 模式不阻断正式同步，但主周期 manifest 会写入 `l0_to_l4_sidepath.status` 和 `alert_required=true`，不能静默伪装为健康。

当前全量规则回归覆盖现有 18 个真实 M1 输入，包括外汇、贵金属、能源、加密资产和主要指数；18/18 达到严重异常 0、结构门禁通过。生产发布批次另外验证每个任务原子发布 12 个 MT5 文件。

## 补充回归

除18份真实M1输入外，还使用20组不同长度和振幅的确定性生成L0线段执行L0→L4递归，检查覆盖守恒、奇数段、方向交替、pending边界和完整交付契约。

## 总体验收

```powershell
python scripts\audit_l0_to_l4_sidepath_readiness.py `
  --all-inputs-report output\l0_to_l4_sidepath\all_inputs_validation_generation.json `
  --batch-manifest output\l0_to_l4_sidepath\sidepath_batch_manifest.json `
  --runtime-report output\l0_to_l4_sidepath\mt5_runtime_audit.json `
  --compile-log <DrawChanSidepathL0L4.mq5.log> <DrawChanSidepathCentersL0L4.mq5.log> `
  --output output\l0_to_l4_sidepath\sidepath_readiness_audit.json
```

`core_ready=true` 证明规则、契约、生产批次、generation发布、MT5文件和编译均通过；只有实际挂图并出现最新 `DRAW_COMPLETE` 后，状态才升级为 `active`。
