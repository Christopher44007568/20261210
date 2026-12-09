pub mod c_api;
pub mod core;
pub mod reference;
pub mod benchmark;

pub use core::{BuildError, PrefixStorage, PrefixTable, QueryError, Rect};
pub use reference::{naive_batch, naive_rect_sum};
