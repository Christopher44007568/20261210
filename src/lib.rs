//! Stable chunked multi-way ordered stream merger.
//!
//! The crate is zero-dependency and supports one hundred sources, empty
//! sources, independently ending sources, block-by-block consumption and exact
//! `(key, source-priority, source-local-order)` ordering.

mod baseline;
mod item;
mod merge;
mod parallel;
mod reference;
mod runheap;
mod source;

pub use baseline::HeapChunkMerger;
pub use item::{MergeItem, MergedItem, Record};
pub use merge::{MergeOptions, MultiWayMerger};
pub use parallel::{ParallelMergeOptions, ParallelMultiWayMerger};
pub use reference::{checksum, full_reference};
pub use runheap::RunHeapMerger;
pub use source::{one_block, BlockSource, FnBlockSource, VecBlockSource};
