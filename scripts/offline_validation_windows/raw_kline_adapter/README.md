# Windows 分钟线离线复算与启动前检查

归档中每个品种有两份分钟线。CSV 是原运行按日期和闭合证明选出的完整分析输入。合并 JSON 保留更早的行和末根行情，用于复原正式来源的全局坐标。适配脚本用归档记录的 Windows Rust 二进制逐次重算 CSV，用冻结工程现有的两项来源预处理复原正式输入，并核对未经删减的 Rust 来源数组、规范化 JSON 类型及字节。只有这些检查通过，递归入口才会读取本次重建的文件。

## 从保存分钟线重建正式来源

以下命令只复算德国40这份归档的分钟线和正式来源。每次使用一个新输出目录。其他品种使用归档清单中的原始 `symbol`。

```powershell
$session = 'D:/example/acceptance/sample'
$p9 = "$session/work/frozen/chan.py_ver9"
$py312 = 'python'
$rustRunner = "$p9/rust_core/target/release/seg_runner.exe"
$archive = 'D:/example/acceptance/sample'
$rawArgs = @(
    '--archive', $archive,
    '--archive-sha256', '22734a675b611ae450ada2e8aa2c6ce5f1a6b9aa58741b1f2e360c7fa4b1ca25',
    '--source-root', $p9,
    '--source-manifest', "$p9/V66_PERF9_SOURCE_MANIFEST.json",
    '--dataset-manifest', "$p9/validation_inputs/manifest.json",
    '--rust-bin', $rustRunner,
    '--symbol', '德国40指数'
)
& $py312 -P -s -B -u -X utf8 "$session/work/raw_kline_adapter/raw_kline_to_l4.py" @rawArgs `
    --output "$session/artifacts/raw_kline_adapter/de40-native-attempt-01"
```

得到 `raw_run_manifest.json`、`rust_process.json`、`raw_to_l0_receipt.json` 及 `validation_inputs` 下本次重建的输入。Rust 输出与失败日志按尝试留档。

## 从保存分钟线一路计算到 L4

保持上述相同材料绑定，另给一个新输出目录，并附加 `--profile`、`--profile-sha256`、`--tools`。分别使用该源码的 Windows profile 文件、已记录的 profile SHA 和交接工具包的 `multisymbol_intake/comparison_tools` 路径。若使用性能候选，`--source-root` 和 `--source-manifest` 指向候选的隔离工程及清单。

可以再指定 `--recursive-output "$session/artifacts/runs/span-candidate-native-gc7000"`，将同一次计算写进性能批次。目标品种目录必须没有任何尝试子目录。入口会在原生计算前和发起递归前检查，并要求结果只有一个新尝试。`recursive_launch.json` 保存递归启动前的父进程实际内存及重建输入路径。

`raw_to_l4_receipt.json` 单列 Rust 子进程实际创建至递归子进程退出的 Win32 时间。该范围包含原生复算、来源重建、检查、递归预检和保存。归档提取和递归退出后的独立核对分别计时。直接以现成规范化来源启动的进程计时独立列出。分钟线采集和原 CSV 生成耗时缺少此次数据，范围从保存的完整 CSV 开始。

## Windows MT5 静态检查

无冻结已打包的 Rust 可执行文件时，原入口预检返回 2。使用本机已有二进制路径做静态可用性检查，结果单独记录。选择已安装 MT5 Python 包的解释器。

```powershell
python -B -X utf8 "$session/work/raw_kline_adapter/verify_mt5_static.py" `
    --source-root $p9 --rust-bin $rustRunner `
    --expected-revision 'sha256:74a6ac8ce72bb5a4c53e6b3a605ae2a681719ef5361ebae92ff1f9b779dfa713' `
    --output "$session/artifacts/raw_kline_adapter/mt5_static_preflight_repeat.json"
```

预检子进程禁止载入终端客户端、连接网络、启动进程和写入文件。PowerShell 只解析启动脚本语法。两个 Rust 可执行文件以路径存在性及哈希记录。
