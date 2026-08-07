// pipeline 模块根，串联笔/段查找器（精简版：移除 ZS/BSP）
mod bi_finder;
/// 笔查找与 K 线处理
pub use bi_finder::*;

mod seg_finder;
/// 线段查找
pub use seg_finder::*;

/// K 线合成器
pub mod bar_generator;
