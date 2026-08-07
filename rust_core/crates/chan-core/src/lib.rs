// chan-core 库根模块（精简版：仅 K线/笔/线段）
#[global_allocator]
static GLOBAL: mimalloc::MiMalloc = mimalloc::MiMalloc;

pub mod common;
pub mod config;
pub mod domain;
pub mod engine;
pub mod infra;
pub mod pipeline;
pub use crate::engine::ChanEngine;
pub use crate::pipeline::bar_generator::BarData;

pub mod prelude {
    pub use crate::common::{CFreq, ChanError, ErrCode, Result};
    pub use crate::config::ChanConfig;
    pub use crate::engine::ChanEngine;
    pub use crate::pipeline::bar_generator::BarData;
}

pub(crate) use common::*;
pub(crate) use domain::*;

pub use config::{BiConfig, CSegConfig, ChanConfig, GlobalConfig};
