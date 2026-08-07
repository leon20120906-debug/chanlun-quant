# chan-core

chan.py的rust版

## 快速开始

```bash
# 构建
cargo build --release

# 运行测试
cargo test

# 示例
cargo run --example getting_started
cargo run --example multi_chan
cargo run --example multi_chan_perf --release
```

## 快速示例

```rust
use chan_core::prelude::*;
use chrono::TimeZone;

fn main() -> anyhow::Result<()> {
    // 单周期引擎
    let mut engine = ChanEngine::new(ChanConfig::default());
    let dt = chrono::Utc.with_ymd_and_hms(2024, 10, 1, 9, 30, 0).unwrap();
    let bar = BarData::new(dt, 1.0, 1.1, 0.9, 1.05, 0.0);
    engine.push_bar(CFreq::parse("1m")?, &bar)?;
    println!("KLU: {}", engine.context().kline_units_len());

    // 多周期引擎
    let freqs = CFreq::from_str_list("1m,5m,15m")?;
    let mut multi = CMultiChan::builder(freqs[0])
        .with_shared_config(freqs.iter().copied(), ChanConfig::default())
        .build()?;
    multi.push_bar(&bar)?;
    for view in multi.iter_views() {
        println!("{} -> KLU: {}", view.freq(), view.context().kline_units_len());
    }
    Ok(())
}
```

## 核心能力

| 层级 | 描述 |
|------|------|
| K 线处理 | 合并 K 线(包含), 分型, 缺口处理 |
| 笔(Bi) | Normal / Fx 算法, 虚笔逐步计算 |
| 线段(Seg) | 缠论特征序列 / 1+1 / Break 算法 |
| 中枢(ZS) | 笔中枢 / 段中枢, 延伸与合并 |
| 买卖点(BSP) | 1/2/3 类买卖点, 笔级 + 段级 |
| 多周期 | 单周期驱动多父级, 自动对齐与快照 |
| 持久化 | 全状态快照, 时间线回放, 断点续算 |

## 数据格式

CSV 样例数据位于 `test_data/klu_1m.csv`，列约定:

```
time,open,high,low,close,idx
```

时间格式 `YYYY-MM-DD HH:MM:SS`。

## 环境

- Rust 1.85+ (edition 2024)
- Apache 2.0 许可

## 文档

- [API 指南](docs/API_GUIDE.md) — 公开 API 参考
- [架构与数据模型](docs/ARCHITECTURE.md) — 内部架构与数据流
- [配置指南](docs/CONFIGURATION_GUIDE.md) — 配置系统
- [开发者指南](docs/DEVELOPER_GUIDE.md) — 贡献与调试
