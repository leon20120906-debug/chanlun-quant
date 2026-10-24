// 线段模块根：只保留共享依赖、模块接线和对外导出。
mod calculations;
mod constructor;
mod model;
mod reason;
mod traits;

use std::marker::PhantomData;

use crate::{
    AnalysisContext, CBi, KLineUnit,
    common::{Direction, ErrCode, Result},
};

use super::element::{Element, ElementProvider};

pub use model::{
    CSeg, FeatureSequenceElementEvidence, FeatureSequenceNodeEvidence,
    SegmentFeatureSequenceEvidence,
};
pub(crate) use model::CSegEndpoint;
pub use reason::SegReason;
