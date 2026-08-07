// 笔相关配置结构
//! 笔配置相关类型定义

use crate::FxCheckMethod;
use serde::{Deserialize, Serialize};

/// 笔算法类型枚举
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, Default)]
pub enum BiAlgo {
    /// 普通笔算法
    #[serde(alias = "normal", alias = "Normal")]
    #[default]
    Normal,
    /// 分型笔算法
    #[serde(alias = "fx", alias = "Fx")]
    Fx,
}

/// 笔配置结构体
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct BiConfig {
    /// 笔算法类型
    pub bi_algo: BiAlgo,
    /// 是否使用严格模式
    pub is_strict: bool,
    /// 分型检查方法
    pub bi_fx_check: FxCheckMethod,
    /// 是否将缺口当作K线处理
    pub gap_as_kl: bool,
    /// 笔结束点是否必须是峰值
    pub bi_end_is_peak: bool,
    /// 是否允许次级峰值
    pub bi_allow_sub_peak: bool,
}

impl Default for BiConfig {
    fn default() -> Self {
        Self {
            bi_algo: BiAlgo::Normal,
            is_strict: true,
            bi_fx_check: FxCheckMethod::Strict,
            gap_as_kl: false,
            bi_end_is_peak: true,
            bi_allow_sub_peak: true,
        }
    }
}

impl BiConfig {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn validate(&self) -> Result<(), crate::ConfigError> {
        Ok(())
    }

    pub fn is_default(&self) -> bool {
        *self == Self::default()
    }
}
