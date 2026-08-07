// 全局配置项定义
//! 全局配置相关类型定义

use serde::{Deserialize, Serialize};

/// 平台类型枚举
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, Default)]
pub enum PlatformType {
    #[serde(rename = "crypto")]
    Crypto,
    #[serde(rename = "stock")]
    #[default]
    Stock,
    #[serde(rename = "futures")]
    Futures,
}

/// 全局配置结构体
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct GlobalConfig {
    /// 是否触发步骤
    pub trigger_step: bool,
    /// 跳过步骤数
    pub skip_step: usize,
    /// K线数据检查
    pub kl_data_check: bool,
    /// 最大K线不对齐数量
    pub max_kl_misalign_cnt: usize,
    /// 最大K线不一致数量
    pub max_kl_inconsistent_cnt: usize,
    /// 自动跳过非法子级别
    pub auto_skip_illegal_sub_lv: bool,
    /// 打印警告
    pub print_warning: bool,
    /// 打印错误时间
    pub print_err_time: bool,
    /// 均值指标
    pub mean_metrics: Vec<usize>,
    /// 趋势指标
    pub trend_metrics: Vec<usize>,
}

impl Default for GlobalConfig {
    fn default() -> Self {
        Self {
            trigger_step: true,
            skip_step: 0,
            kl_data_check: true,
            max_kl_misalign_cnt: 0,
            max_kl_inconsistent_cnt: 0,
            auto_skip_illegal_sub_lv: false,
            print_warning: true,
            print_err_time: false,
            mean_metrics: Vec::new(),
            trend_metrics: Vec::new(),
        }
    }
}

impl GlobalConfig {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn validate(&self) -> Result<(), crate::ConfigError> {
        // 验证均值指标和趋势指标的有效性
        for &metric in &self.mean_metrics {
            if metric == 0 {
                return Err(crate::ConfigError::LogicError(
                    "Mean metric periods must be greater than 0".to_string(),
                ));
            }
        }

        for &metric in &self.trend_metrics {
            if metric == 0 {
                return Err(crate::ConfigError::LogicError(
                    "Trend metric periods must be greater than 0".to_string(),
                ));
            }
        }

        Ok(())
    }
}
