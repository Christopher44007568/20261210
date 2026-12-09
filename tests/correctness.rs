use std::collections::BTreeMap;

use csr_transpose::generate::{adversarial_matrix, GeneratorConfig};
use csr_transpose::reference::{assert_same_csr, elementwise_dictionary_transpose};
use csr_transpose::wide::transpose_wide;
use csr_transpose::{
    transpose, transpose_batch, transpose_batch_parallel, transpose_with_options, CsrMatrix,
    TransposeOptions, WideCsrMatrix, ZeroPolicy,
};

fn handcrafted_matrix() -> CsrMatrix<f64> {
    let row_ptr = vec![0_u64, 5, 5, 9];
    let col_idx = vec![2, 0, 2, 3, 0, 0, 2, 1, 2];
    let values = vec![0.1_f64, 0.2, 0.3, 0.0, -0.2, 1.0, 2.0, 0.0, 3.0];
    CsrMatrix::new(3, 4, row_ptr, col_idx, values).unwrap()
}

#[test]
fn handcrafted_duplicates_empty_rows_and_zero_rules_match_reference() {
    let input = handcrafted_matrix();
    let summed_c2_row0 = 0.1_f64 + 0.3;

    let canonical_expected = CsrMatrix::new(
        4,
        3,
        vec![0, 1, 1, 3, 3],
        vec![2, 0, 2],
        vec![1.0, summed_c2_row0, 5.0],
    )
    .unwrap();
    let actual = transpose(&input).unwrap();
    assert_same_csr(&actual, &canonical_expected);
    assert_same_csr(
        &actual,
        &elementwise_dictionary_transpose(&input, TransposeOptions::canonical()),
    );

    let skip_input_expected = CsrMatrix::new(
        4,
        3,
        vec![0, 2, 2, 4, 4],
        vec![0, 2, 0, 2],
        vec![0.2 + -0.2, 1.0, summed_c2_row0, 5.0],
    )
    .unwrap();
    let skip_options = TransposeOptions {
        zero_policy: ZeroPolicy::SkipInputOnly,
    };
    let actual_skip = transpose_with_options(&input, skip_options).unwrap();
    assert_same_csr(&actual_skip, &skip_input_expected);
    assert_same_csr(
        &actual_skip,
        &elementwise_dictionary_transpose(&input, skip_options),
    );

    let preserve_options = TransposeOptions {
        zero_policy: ZeroPolicy::Preserve,
    };
    let actual_preserve = transpose_with_options(&input, preserve_options).unwrap();
    let expected_preserve = elementwise_dictionary_transpose(&input, preserve_options);
    assert_same_csr(&actual_preserve, &expected_preserve);
    assert_eq!(actual_preserve.row_ptr, vec![0, 2, 3, 5, 6]);
    assert_eq!(actual_preserve.col_idx, vec![0, 2, 2, 0, 2, 0]);
}

#[test]
fn empty_matrix_transposes_to_dense_empty_rows() {
    let input = CsrMatrix::empty(5, 7).unwrap();
    let output = transpose(&input).unwrap();
    assert_eq!(output.rows, 7);
    assert_eq!(output.cols, 5);
    assert_eq!(output.row_ptr, vec![0_u64; 8]);
    assert!(output.col_idx.is_empty());
    assert!(output.values.is_empty());
}

#[test]
fn dense_extreme_column_width_uses_u64_coordinates() {
    let columns = 20_000_000_u64;
    let row_ptr = vec![0_u64, 2, 4];
    let col_idx = vec![0, columns - 1, columns - 1, 1_234_567];
    let values = vec![1.0, 2.0, 3.0, 4.0];
    let input = CsrMatrix::new(2, columns, row_ptr, col_idx, values).unwrap();

    let output = transpose(&input).unwrap();
    output.validate().unwrap();
    assert_eq!(output.rows, columns);
    assert_eq!(output.cols, 2);
    assert_eq!(output.row_ptr.len(), (columns + 1) as usize);
    let expected = elementwise_dictionary_transpose(&input, TransposeOptions::canonical());
    assert_same_csr(&output, &expected);

    let first_end = output.row_ptr[1] as usize;
    assert_eq!(&output.col_idx[..first_end], &[0]);
    assert_eq!(&output.values[..first_end], &[1.0]);

    let extreme_start = output.row_ptr[(columns - 1) as usize] as usize;
    let extreme_end = output.row_ptr[columns as usize] as usize;
    assert_eq!(extreme_end - extreme_start, 2);
    assert_eq!(&output.col_idx[extreme_start..extreme_end], &[0, 1]);
}

fn wide_dictionary_oracle(matrix: &CsrMatrix<f64>, options: TransposeOptions) -> WideCsrMatrix {
    let mut columns: BTreeMap<u64, BTreeMap<u64, f64>> = BTreeMap::new();
    for row in 0..matrix.rows {
        let start = matrix.row_ptr[row as usize] as usize;
        let end = matrix.row_ptr[(row + 1) as usize] as usize;
        for position in start..end {
            let value = matrix.values[position];
            if !options.zero_policy.keeps_input(value) {
                continue;
            }
            columns
                .entry(matrix.col_idx[position])
                .or_default()
                .entry(row)
                .and_modify(|sum| *sum += value)
                .or_insert(value);
        }
    }

    let mut active_rows = Vec::new();
    let mut row_ptr = vec![0_u64];
    let mut col_idx = Vec::new();
    let mut values = Vec::new();
    for (column, row_map) in columns {
        let entries: Vec<(u64, f64)> = row_map.into_iter().collect();
        let mut appended = false;
        for (row, value) in entries {
            if options.zero_policy.filters_aggregated_zero() && value == 0.0 {
                continue;
            }
            if !appended {
                active_rows.push(column);
                appended = true;
            }
            col_idx.push(row);
            values.push(value);
        }
        if appended {
            row_ptr.push(col_idx.len() as u64);
        }
    }

    WideCsrMatrix {
        logical_rows: matrix.cols,
        logical_cols: matrix.rows,
        active_rows,
        row_ptr,
        col_idx,
        values,
    }
}

fn assert_wide_same(actual: &WideCsrMatrix, expected: &WideCsrMatrix) {
    assert_eq!(actual.logical_rows, expected.logical_rows);
    assert_eq!(actual.logical_cols, expected.logical_cols);
    assert_eq!(actual.active_rows, expected.active_rows);
    assert_eq!(actual.row_ptr, expected.row_ptr);
    assert_eq!(actual.col_idx, expected.col_idx);
    assert_eq!(actual.values.len(), expected.values.len());
    for (index, (actual_value, expected_value)) in
        actual.values.iter().zip(expected.values.iter()).enumerate()
    {
        assert_eq!(
            actual_value.to_bits(),
            expected_value.to_bits(),
            "wide value {index} differs"
        );
    }
}

#[test]
fn wide_transpose_supports_u64_max_column_id() {
    let input = adversarial_matrix();
    assert_eq!(input.cols, u64::MAX);

    for policy in [
        ZeroPolicy::Canonical,
        ZeroPolicy::SkipInputOnly,
        ZeroPolicy::Preserve,
    ] {
        let options = TransposeOptions {
            zero_policy: policy,
        };
        let actual = transpose_wide(&input, options).unwrap();
        actual.validate().unwrap();
        let expected = wide_dictionary_oracle(&input, options);
        assert_wide_same(&actual, &expected);
    }

    let canonical = transpose_wide(&input, TransposeOptions::canonical()).unwrap();
    assert!(canonical.active_rows.contains(&(u64::MAX - 1)));
    assert!(!canonical.active_rows.contains(&1));
    assert!(canonical.to_dense().is_err());
}

#[test]
fn randomized_matrices_match_dictionary_and_are_stable_across_transposes() {
    for seed in 0..96_u64 {
        let nnz = 240 + (seed as usize * 37) % 900;
        let rows = 18 + (seed % 29);
        let cols = 24 + (seed % 41);
        let config = GeneratorConfig {
            nnz,
            rows,
            cols,
            unique_coords: (nnz * 2 / 3).max(1),
            zero_every: 11 + (seed % 19),
            seed: 0x1234_5678_9abc_def0 ^ seed.wrapping_mul(0x9e3779b97f4a7c15),
        };
        let input = config.build().unwrap();

        for policy in [
            ZeroPolicy::Canonical,
            ZeroPolicy::SkipInputOnly,
            ZeroPolicy::Preserve,
        ] {
            let options = TransposeOptions {
                zero_policy: policy,
            };
            let actual = transpose_with_options(&input, options).unwrap();
            let expected = elementwise_dictionary_transpose(&input, options);
            assert_same_csr(&actual, &expected);
        }

        let once = transpose(&input).unwrap();
        let twice = transpose(&once).unwrap();
        let thrice = transpose(&twice).unwrap();
        assert_same_csr(&once, &thrice);
        assert_eq!(twice.rows, input.rows);
        assert_eq!(twice.cols, input.cols);
    }
}

#[test]
fn duplicate_float_left_fold_order_is_bit_exact() {
    let mut triplets = Vec::new();
    for index in 0..512 {
        let value = if index % 4 == 0 {
            0.1_f64
        } else if index % 4 == 1 {
            0.2
        } else if index % 4 == 2 {
            0.3
        } else {
            -0.15
        };
        triplets.push((7_u64, 11_u64, value));
    }
    let input = CsrMatrix::from_triplets(8, 12, triplets).unwrap();
    let actual = transpose(&input).unwrap();
    let expected = canonical_dictionary(&input);
    assert_same_csr(&actual, &expected);

    let mut reference_sum = 0.0_f64;
    for index in 0..512 {
        reference_sum += if index % 4 == 0 {
            0.1
        } else if index % 4 == 1 {
            0.2
        } else if index % 4 == 2 {
            0.3
        } else {
            -0.15
        };
    }
    let row_start = actual.row_ptr[11] as usize;
    let row_end = actual.row_ptr[12] as usize;
    assert_eq!(row_end - row_start, 1);
    assert_eq!(actual.col_idx[row_start], 7);
    assert_eq!(actual.values[row_start].to_bits(), reference_sum.to_bits());
}

fn canonical_dictionary(input: &CsrMatrix<f64>) -> CsrMatrix<f64> {
    elementwise_dictionary_transpose(input, TransposeOptions::canonical())
}

#[test]
fn batch_sequential_and_parallel_preserve_order() {
    let matrices = vec![
        handcrafted_matrix(),
        GeneratorConfig::default()
            .clone()
            .with_nnz(300)
            .build()
            .unwrap(),
        CsrMatrix::empty(3, 9).unwrap(),
    ];
    let sequential = transpose_batch(&matrices).unwrap();
    let parallel = transpose_batch_parallel(&matrices).unwrap();
    assert_eq!(sequential.len(), matrices.len());
    assert_eq!(parallel, sequential);
    assert!(transpose_batch(&[]).is_err());
}

trait GeneratorExt {
    fn with_nnz(self, nnz: usize) -> Self;
}

impl GeneratorExt for GeneratorConfig {
    fn with_nnz(mut self, nnz: usize) -> Self {
        self.nnz = nnz;
        self.unique_coords = nnz * 2 / 3;
        self
    }
}

#[test]
fn invalid_csr_inputs_are_rejected() {
    let valid = handcrafted_matrix();
    let mut bad_pointer_length = valid.clone();
    bad_pointer_length.row_ptr.pop();
    assert!(CsrMatrix::new(
        bad_pointer_length.rows,
        bad_pointer_length.cols,
        bad_pointer_length.row_ptr,
        bad_pointer_length.col_idx,
        bad_pointer_length.values,
    )
    .is_err());

    let mut non_monotonic = valid.clone();
    non_monotonic.row_ptr[2] = non_monotonic.row_ptr[1] + 10;
    assert!(non_monotonic.validate().is_err());

    let mut out_of_range_column = valid.clone();
    out_of_range_column.col_idx[0] = 100;
    assert!(out_of_range_column.validate().is_err());

    let mut mismatched_values = valid.clone();
    mismatched_values.values.pop();
    assert!(CsrMatrix::new(
        mismatched_values.rows,
        mismatched_values.cols,
        mismatched_values.row_ptr,
        mismatched_values.col_idx,
        mismatched_values.values,
    )
    .is_err());
}
