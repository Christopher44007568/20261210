//! `csr-transpose` is a zero-dependency Rust component for deterministic
//! batch transposition of 64-bit-indexed CSR sparse matrices.
//!
//! The fast path is a stable counting transpose followed by in-place duplicate
//! coalescing. It does not require sorted input rows and handles repeated
//! coordinates, empty rows/columns, `u64` coordinates and wide column
//! dimensions that fit a dense pointer vector.

pub mod batch;
pub mod error;
pub mod generate;
pub mod matrix;
pub mod memory;
pub mod options;
pub mod reference;
pub mod transpose;
pub mod wide;

pub use batch::{
    transpose_batch, transpose_batch_parallel, transpose_batch_parallel_with_options,
    transpose_batch_with_options,
};
pub use error::{Error, Result};
pub use matrix::{CsrMatrix, Index, Scalar};
pub use options::{TransposeOptions, ZeroPolicy};
pub use reference::{
    assert_same_csr, canonical_dictionary_transpose, elementwise_dictionary_transpose,
};
pub use transpose::{
    input_output_structure_bytes, logical_structure_bytes, transpose, transpose_with_options,
};
pub use wide::{transpose_auto, transpose_wide, Transposed, WideCsrMatrix, DENSE_POINTER_LIMIT};
