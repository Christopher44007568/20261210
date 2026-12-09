//! Mergeable exact Spearman rank correlation with average ties.
//!
//! The core type is [`RankSummary`]. It accepts paired observations in any
//! shard, merges additive frequency summaries, and computes the Pearson
//! correlation of average ranks using integer-scaled rank moments.

mod hash;
mod result;
mod summary;
mod value;

pub use hash::FxMap;
pub use result::{RankResult, RankStatus};
pub use summary::RankSummary;
pub use value::OrderedF64;

/// A convenience alias for binary64 observations.
pub type F64RankSummary = RankSummary<OrderedF64>;
