# 自动化工具使用边界（V51）

权威入口是 `chan_recursive_engine.production_api`；当前正式规则必须精确等于 `ver9_legal_whole_priority_v51_cold_recursive_legal_refinement`。不要从 `rust_core` 直接导入 `chan_recursive_engine.pipeline`。

源包包含 Python/Rust/MQL5 核心、配置模板、固定 18 品种配置、安装器和自检。它不包含行情、运行状态、生产回执、个人 MT5 路径、凭据、缓存或离线依赖 wheelhouse。

新机安装需要网络。`setup_new_machine.cmd` 只安装、构建和离线自检；不连接 broker、不启动同步、不复制指标。指标复制必须显式运行 `delivery/scripts/setup_new_machine.py --install-indicator`，随后用 MetaEditor 编译源码。

任何规则版本变化都必须重新执行完整来源重基线、独立审计和发布事务。不得把已有切口、测试标签或图片标注注入求解器，也不得把小样本自检描述成 18 品种或实时 broker 验收。

指标编译位置必须是安装脚本打印的 `indicator_dir`，即目标终端的 `MQL5/Indicators/Free Indicators`。在 MetaEditor 打开此处的 `.mq5` 按 F7，确认 `.ex5` 也在此处后刷新终端导航器。
