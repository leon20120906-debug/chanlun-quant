// 结构体子模块入口，汇总各领域对象（精简版：仅 K线/笔/线段）
pub mod bi;
pub mod context;
pub mod element;
pub mod error;
pub mod kline;
pub mod seg;

/// 笔相关结构
pub use bi::*;
/// 分析上下文
pub use context::*;
/// 统一元素接口与访问
pub use element::*;
/// 配置错误类型
pub use error::ConfigError;
/// K 线结构与工具
pub use kline::*;
/// 线段结构
pub use seg::*;
