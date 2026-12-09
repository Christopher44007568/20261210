//! `bitbatch` is a dependency-free Rust bitmap set component for large batches
//! of 64-bit integer IDs.
//!
//! IDs are partitioned into fixed 65,536-ID blocks. Sparse blocks use sorted
//! `u16` arrays and dense blocks use 1,024 `u64` words. All set operations
//! merge block keys and use scalar sorted merges for array containers or
//! word-parallel bit operations for bitset containers.

#![deny(unsafe_code)]

pub mod benchmark;
pub mod block;
pub mod error;
pub mod ops;
pub mod serialize;

mod bitmap;

pub use bitmap::{Bitmap, BitmapIter, Chunk, ContainerIter};
pub use block::{Container, BLOCK_BITS, BLOCK_SIZE, BLOCK_WORDS, SPARSE_LIMIT};
pub use error::{Error, Result};
pub use serialize::{crc32, decode, encode, encoded_len};

pub mod reference {
    use std::collections::HashSet;

    use crate::Bitmap;

    /// Exact element-wise reference used by tests and the benchmark gate.
    pub fn hash_set(ids: &[u64]) -> HashSet<u64> {
        ids.iter().copied().collect()
    }

    pub fn intersection_ids(left: &[u64], right: &[u64]) -> Vec<u64> {
        let left_set = hash_set(left);
        let right_set = hash_set(right);
        let (small, large) = if left_set.len() <= right_set.len() {
            (&left_set, &right_set)
        } else {
            (&right_set, &left_set)
        };
        let mut result: Vec<u64> = small
            .iter()
            .filter(|id| large.contains(id))
            .copied()
            .collect();
        result.sort_unstable();
        result.dedup();
        result
    }

    pub fn union_ids(left: &[u64], right: &[u64]) -> Vec<u64> {
        let mut result = left.to_vec();
        result.extend_from_slice(right);
        result.sort_unstable();
        result.dedup();
        result
    }

    pub fn difference_ids(left: &[u64], right: &[u64]) -> Vec<u64> {
        let right_set = hash_set(right);
        let mut result: Vec<u64> = left
            .iter()
            .copied()
            .filter(|id| !right_set.contains(id))
            .collect();
        result.sort_unstable();
        result.dedup();
        result
    }

    pub fn assert_bitmap_matches(bitmap: &Bitmap, expected: &[u64]) {
        let mut actual = bitmap.to_ids();
        actual.sort_unstable();
        actual.dedup();
        let mut expected = expected.to_vec();
        expected.sort_unstable();
        expected.dedup();
        assert_eq!(actual, expected);
    }
}
