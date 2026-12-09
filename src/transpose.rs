use crate::error::{Error, Result};
use crate::matrix::{CsrMatrix, Index, Scalar};
use crate::options::TransposeOptions;

/// Transpose a CSR matrix using the default canonical zero rule.
pub fn transpose(matrix: &CsrMatrix<Scalar>) -> Result<CsrMatrix<Scalar>> {
    transpose_with_options(matrix, TransposeOptions::default())
}

/// Transpose with an explicit zero-filter policy.
///
/// The output is canonical CSR:
/// * output row `c` corresponds to input column `c`;
/// * output column indices are input row IDs in ascending order;
/// * repeated `(row, column)` coordinates are summed in the original CSR
///   traversal order, matching a left-fold dictionary accumulation;
/// * output rows are dense, including empty columns represented by equal
///   adjacent row pointers.
pub fn transpose_with_options(
    matrix: &CsrMatrix<Scalar>,
    options: TransposeOptions,
) -> Result<CsrMatrix<Scalar>> {
    matrix.validate()?;

    let input_rows = matrix.rows as usize;
    let output_rows = matrix.cols as usize;
    let input_nnz = matrix.col_idx.len();

    if matrix.cols > isize::MAX as u64 - 2 {
        return Err(Error::DimensionTooLarge {
            dimension: "columns",
            value: matrix.cols,
        });
    }

    // Count retained occurrences per destination row. One extra slot lets the
    // same vector serve first as count/cursor state and then as the dense
    // output row-pointer array.
    let mut pointer = vec![0_u64; output_rows + 2];
    let mut retained = 0_u64;

    for row in 0..input_rows {
        let start = matrix.row_ptr[row] as usize;
        let end = matrix.row_ptr[row + 1] as usize;
        for position in start..end {
            if options.zero_policy.keeps_input(matrix.values[position]) {
                let column = matrix.col_idx[position] as usize;
                pointer[column] += 1;
                retained += 1;
            }
        }
    }

    if retained as usize > input_nnz || retained > usize::MAX as u64 {
        return Err(Error::Overflow {
            operation: "retained entry count",
        });
    }

    // Turn per-column counts into starting cursors:
    // pointer[c] = start of destination column c; pointer[output_rows] = total.
    let mut prefix = 0_u64;
    for slot in pointer.iter_mut().take(output_rows) {
        let count = *slot;
        *slot = prefix;
        prefix = prefix.checked_add(count).ok_or(Error::Overflow {
            operation: "row offset",
        })?;
    }
    pointer[output_rows] = prefix;

    let raw_len = retained as usize;
    let mut transposed_index = vec![0_u64; raw_len];
    let mut transposed_value = vec![0.0_f64; raw_len];

    // Stable counting placement. Scanning input rows in ascending order and
    // each CSR segment in storage order makes every destination column's
    // sequence sorted by original row and preserves occurrence order inside
    // a repeated coordinate.
    for row in 0..input_rows {
        let start = matrix.row_ptr[row] as usize;
        let end = matrix.row_ptr[row + 1] as usize;
        for position in start..end {
            let value = matrix.values[position];
            if !options.zero_policy.keeps_input(value) {
                continue;
            }
            let column = matrix.col_idx[position] as usize;
            let destination = pointer[column] as usize;

            debug_assert!(destination < raw_len);
            transposed_index[destination] = row as Index;
            transposed_value[destination] = value;
            pointer[column] += 1;
        }
    }

    // Cursors now contain raw end offsets. Shift them right to obtain the
    // conventional dense pointer array [0, end_0, ..., end_{C-1}].
    for index in (0..=output_rows).rev() {
        pointer[index + 1] = pointer[index];
    }
    pointer[0] = 0;
    pointer.truncate(output_rows + 1);

    // Coalesce adjacent equal output column indices (equal original rows in
    // this destination row) and compact the raw segmented buffers in place.
    let mut write = 0_usize;
    let mut raw_start = 0_usize;

    for column in 0..output_rows {
        let raw_end = pointer[column + 1] as usize;
        let compact_start = write;

        for position in raw_start..raw_end {
            let row = transposed_index[position];
            let value = transposed_value[position];

            if write > compact_start && transposed_index[write - 1] == row {
                transposed_value[write - 1] += value;
            } else {
                transposed_index[write] = row;
                transposed_value[write] = value;
                write += 1;
            }
        }

        if options.zero_policy.filters_aggregated_zero() {
            let mut filtered_end = compact_start;
            for position in compact_start..write {
                if transposed_value[position] != 0.0 {
                    if filtered_end != position {
                        transposed_index[filtered_end] = transposed_index[position];
                        transposed_value[filtered_end] = transposed_value[position];
                    }
                    filtered_end += 1;
                }
            }
            write = filtered_end;
        }

        pointer[column + 1] = write as Index;
        raw_start = raw_end;
    }

    transposed_index.truncate(write);
    transposed_value.truncate(write);

    let result = CsrMatrix {
        rows: matrix.cols,
        cols: matrix.rows,
        row_ptr: pointer,
        col_idx: transposed_index,
        values: transposed_value,
    };
    result.validate()?;
    Ok(result)
}

/// Number of bytes occupied by the six logical CSR arrays.
pub fn logical_structure_bytes(matrix: &CsrMatrix<Scalar>) -> u64 {
    let pointer_bytes = (matrix.row_ptr.len() as u64) * std::mem::size_of::<Index>() as u64;
    let index_bytes = (matrix.col_idx.len() as u64) * std::mem::size_of::<Index>() as u64;
    let value_bytes = (matrix.values.len() as u64) * std::mem::size_of::<Scalar>() as u64;
    pointer_bytes + index_bytes + value_bytes
}

/// Input plus output logical CSR structure size, using final lengths.
pub fn input_output_structure_bytes(input: &CsrMatrix<Scalar>, output: &CsrMatrix<Scalar>) -> u64 {
    logical_structure_bytes(input) + logical_structure_bytes(output)
}
