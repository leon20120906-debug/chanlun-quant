# ver7 正式输出合同

每个 `stub` 的 symbol 目录与 MT5 文件目录使用同一 canonical 命名：

- `{stub}_L0.json` ... `{stub}_L4.json`
- `{stub}_L0_full.json` ... `{stub}_L4_full.json`
- `{stub}_L0_centers.json` ... `{stub}_L4_centers.json`
- `{stub}_combined.json` / `{stub}_combined_full.json`（兼容旧消费者，指向正式 L1）
- `{stub}_mt5_display.json`
- `{stub}_generation.json`
- `{stub}_L0_to_L4_manifest.json`
- `{stub}_L0_to_L4_provenance.json`
- `{stub}_L0_to_L4_anomalies.json`
- `{stub}_L0_to_L4_full.json`

`manifest.official_engine` 必须明确为 `legacy` 或 `sidepath_same_level`。正式文件名中不出现 `sidepath`；带 `sidepath` 的文件只属于隔离审计输出。
