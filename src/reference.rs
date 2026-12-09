use std::collections::HashMap;

use crate::matrix::{CsrMatrix, Scalar};
use crate::options::TransposeOptions;

/// Straightforward per-element dictionary reference.
///
/// This is the semantic baseline used by correctness tests and the speed
/// gate. Outer and inner maps model the explicitly named "element-wise
/// dictionary" implementation: every input coordinate performs two map
/// lookups and duplicate accumulation follows CSR traversal order.
pub fn elementwise_dictionary_transpose(
    matrix: &CsrMatrix<Scalar>,
    options: TransposeOptions,
) -> CsrMatrix<Scalar> {
    let width = matrix.cols as usize;
    let mut columns: HashMap<u64, HashMap<u64, f64>> = HashMap::new();

    for row in 0..matrix.rows as usize {
        let start = matrix.row_ptr[row] as usize;
        let end = matrix.row_ptr[row + 1] as usize;
        for position in start..end {
            let value = matrix.values[position];
            if !options.zero_policy.keeps_input(value) {
                continue;
            }
            let column = matrix.col_idx[position];
            let row_map = columns.entry(column).or_default();
            *row_map.entry(row as u64).or_insert(0.0) += value;
        }
    }

    let mut active_columns: Vec<u64> = columns.keys().copied().collect();
    active_columns.sort_unstable();

    let mut row_ptr = vec![0_u64; width + 1];
    let mut col_idx = Vec::new();
    let mut values = Vec::new();

    for column in 0..width as u64 {
        if let Some(row_map) = columns.get_mut(&column) {
            let mut entries: Vec<(u64, f64)> = row_map.drain().collect();
            entries.sort_by_key(|(row, _)| *row);
            for (row, value) in entries {
                if options.zero_policy.filters_aggregated_zero() && value == 0.0 {
                    continue;
                }
                col_idx.push(row);
                values.push(value);
            }
        }
        row_ptr[column as usize + 1] = col_idx.len() as u64;
    }

    CsrMatrix {
        rows: matrix.cols,
        cols: matrix.rows,
        row_ptr,
        col_idx,
        values,
    }
}

pub fn canonical_dictionary_transpose(matrix: &CsrMatrix<Scalar>) -> CsrMatrix<Scalar> {
    elementwise_dictionary_transpose(matrix, TransposeOptions::canonical())
}

/// Compare two CSR results exactly, including signed zero and NaN patterns
/// only where tests deliberately use ordinary finite values.
pub fn assert_same_csr(actual: &CsrMatrix<Scalar>, expected: &CsrMatrix<Scalar>) {
    assert_eq!(actual.rows, expected.rows, "transposed row count");
    assert_eq!(actual.cols, expected.cols, "transposed column count");
    assert_eq!(actual.row_ptr, expected.row_ptr, "row pointers differ");
    assert_eq!(
        actual.col_idx, expected.col_idx,
        "column indices/order differ"
    );
    assert_eq!(
        actual.values.len(),
        expected.values.len(),
        "value length differs"
    );
    for (index, (actual_value, expected_value)) in
        actual.values.iter().zip(expected.values.iter()).enumerate()
    {
        assert!(
            actual_value.to_bits() == expected_value.to_bits(),
            "value[{index}] bit pattern differs: {actual_value} ({:016x}) vs {expected_value} ({:016x})",
            actual_value.to_bits(),
            expected_value.to_bits()
        );
    }
}
