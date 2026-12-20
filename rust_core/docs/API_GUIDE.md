# API 指南

## 导入

```rust
// 快速上手
use chan_core::prelude::*;

// 或按需导入
use chan_core::config::ChanConfig;
use chan_core::engine::ChanEngine;
use chan_core::multi_chan::{CMultiChan, CMultiChanBuilder, EngineView, MultiTimeframeAligner, AlignedBar};
use chan_core::pipeline::bar_generator::BarData;
use chan_core::common::CFreq;
use chan_core::persist::{PersistError, RestoreError};
```

## 频率 (CFreq)

```rust
use chan_core::common::CFreq;

let f1 = CFreq::parse("1m")?;       // 1 分钟
let f5 = CFreq::parse("5m")?;       // 5 分钟
let f15 = CFreq::parse("15m")?;     // 15 分钟
let all = CFreq::from_str_list("1m,5m,15m")?;
```

## 单周期 API (ChanEngine)

### 创建与初始化

```rust
let engine = ChanEngine::new(ChanConfig::default());
```

### 推进 K 线

```rust
// 方式 1: KLineUnit 推进入口
engine.on_bar(&klu)?;

// 方式 2: BarData 推进入口
engine.push_bar(CFreq::parse("1m")?, &bar)?;

// 底层入口
engine.apply_bar(&freq, &bar)?;
```

### 读取结果

```rust
let ctx = engine.context();             // &AnalysisContext

// 结构数量
ctx.kline_units_len()                   // K 线单元数
ctx.bis.len()                           // 笔数
ctx.segs.len()                          // 线段数
ctx.bzs.len()                           // 笔中枢数
ctx.szs.len()                           // 段中枢数

// 买卖点 (从旧到新)
engine.bi_bsp_infos()                   // Vec<BspInfo> 笔级
engine.seg_bsp_infos()                  // Vec<BspInfo> 段级

// 买卖点 (从新到旧)
engine.bi_bsp_infos_latest_first()
engine.seg_bsp_infos_latest_first()

// 最新买卖点 (避免全量构造)
engine.latest_bi_bsp_info()             // Option<BspInfo>
engine.latest_seg_bsp_info()            // Option<BspInfo>

// 买卖点数量
engine.bi_bsp_count()
engine.seg_bsp_count()

// 按索引查询买卖点
engine.bi_bsp_info_at(index)            // Option<BspInfo>
engine.seg_bsp_info_at(index)           // Option<BspInfo>
engine.bi_bsp_info_for_element(idx)     // 按元素索引查询
engine.seg_bsp_info_for_element(idx)

// 最后稳定 KLU 索引
engine.bi_bsp_last_stable_klu_index()
```

### 快照与恢复

```rust
let snapshot = engine.capture_snapshot();
engine.restore_snapshot(&snapshot);
engine.rollback_uncommitted();
```

### 其他方法

```rust
engine.cal_seg_and_zs()?;                    // 手动触发全量派生计算
engine.last_sure_seg_start_bi_idx()          // 最后确定线段起始笔索引
engine.last_sure_segseg_start_bi_idx()       // 最后确定段线段起始笔索引
engine.kline_processor_state()               // KLineProcessor 内部状态
engine.refresh_local_bi_level_structures_from_current_bis(false)?;
```

## 多周期 API

### CMultiChanBuilder

```rust
let freqs = CFreq::from_str_list("1m,5m,15m,30m")?;
let base = freqs.iter().min_by_key(|f| f.to_seconds()).copied().unwrap();

let multi = CMultiChan::builder(base)
    .with_level(CFreq::parse("5m")?, config_5m)    // 单周期配置
    .with_shared_config(freqs.iter().copied(), ChanConfig::default())  // 批量同名配置
    .enable_auto_snapshot(true)                     // 启用自动快照 (默认)
    .with_trigger_step(true)                        // 覆盖 trigger_step
    .with_timeline_stride(1440)                     // 时间线步长 (基础 bar 数)
    .build()?;
```

### CMultiChan

```rust
// 推进
multi.push_bar(&bar)?;

// 读取视图
let view = multi.view(CFreq::parse("5m")?)?;
for view in multi.iter_views() {
    println!("{}", view.freq());
    println!("{}", view.context().kline_units_len());
    println!("{:?}", view.config());
    println!("{:?}", view.engine().bi_bsp_count());
}

// 引擎访问
multi.get_engine(index)                       // Option<&ChanEngine>
multi.get_engine_by_freq(&freq)               // Option<&ChanEngine>
multi.get_engine_mut_by_freq(&freq)           // Option<&mut ChanEngine>
multi.get_freqs()                             // &[CFreq] (从小到大)
multi.base_freq()                             // CFreq
```

### EngineView

```rust
view.freq()                  // CFreq
view.context()               // &AnalysisContext
view.config()                // &ChanConfig
view.engine()                // &ChanEngine
```

### 快照控制

```rust
multi.set_auto_snapshot_enabled(false);
multi.set_timeline_stride(0)?;       // 0 = 关闭时间线
multi.timeline_stride()              // usize
multi.rollback_uncommitted();        // 丢弃非基础周期未确认尾部
```

## 持久化 API

### 序列化

```rust
// 到 Vec<u8>
let bytes: Vec<u8> = multi.persist_state_to_bytes()?;

// 到 writer
multi.persist_state(&mut writer)?;
```

### 恢复

```rust
// 恢复到持久化尾部
let restored = CMultiChan::restore_state(reader, None)?;

// 恢复到指定 bar_id
let restored = CMultiChan::restore_state(reader, Some(target_bar_id))?;

// 按时间戳恢复
let (restored, anchor_ts) = CMultiChan::restore_state_at_ts(reader, target_ts)?;

// 按时间戳恢复并回放
let restored = CMultiChan::restore_state_with_replay_ts(
    reader,
    target_ts,
    replay_bars,
)?;
```

## 数据结构

### BarData

```rust
let bar = BarData::new(dt, open, high, low, close, volume);
// dt: DateTime<Utc>
// open/high/low/close/volume: f64
```

### AlignedBar

```rust
aligned.freq       // CFreq — 目标周期
aligned.bar        // BarData — 对齐后的 K 线
aligned.is_final   // bool — 该窗口是否已完成
```

## 独立对齐器

无需完整多周期引擎时可直接使用:

```rust
let freqs = CFreq::from_str_list("1m,5m,15m")?;
let base = freqs.iter().min_by_key(|f| f.to_seconds()).copied().unwrap();
let mut aligner = MultiTimeframeAligner::new(freqs, Some(base))?;

let aligned = aligner.on_bar(&bar)?;
for item in &aligned {
    // item.freq, item.bar, item.is_final
}
```

## 运行示例

```bash
cargo run --example getting_started
cargo run --example multi_chan
cargo run --example multi_chan_perf --release
cargo run --example config_demo
cargo run --example perf_test -- --input test_data/klu_1m.csv --limit 500000
```
