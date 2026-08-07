// 分段查找模块根，暴露多种段算法实现
mod eigen;
/// 特征序列结构
pub use eigen::*;

mod eigen_fx;
/// 特征分型结构
pub use eigen_fx::*;

mod seg_list_comm;
/// 线段列表通用逻辑
pub use seg_list_comm::*;

mod seg_list_chan;
/// 缠论线段实现
pub use seg_list_chan::*;

