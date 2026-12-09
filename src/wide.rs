use crate::error::{Error, Result};
use crate::matrix::{CsrMatrix, Index, Scalar};
use crate::options::TransposeOptions;

/// CSR-like result for a transposed matrix whose logical row count is too
/// large for a dense `row_ptr` vector.
///
/// Only non-empty output rows (active input columns) are listed in
/// `active_rows`. `row_ptr` has `active_rows.len() + 1` entries and describes
/// the compact `col_idx`/`values` arrays. Empty logical rows are implicit
/// gaps between active row IDs.
#[derive(Clone, Debug, PartialEq)]
pub struct WideCsrMatrix {
    pub logical_rows: Index,
    pub logical_cols: Index,
    pub active_rows: Vec<Index>,
    pub row_ptr: Vec<u64>,
    pub col_idx: Vec<Index>,
    pub values: Vec<Scalar>,
}

impl WideCsrMatrix {
    pub fn validate(&self) -> Result<()> {
        if self.row_ptr.len() != self.active_rows.len() + 1 {
            return Err(Error::InvalidCsr(
                "wide row_ptr length does not match active_rows + 1".into(),
            ));
        }
        if self.values.len() != self.col_idx.len() {
            return Err(Error::InvalidCsr(
                "wide col_idx and values lengths differ".into(),
            ));
        }
        if self.row_ptr.first().copied() != Some(0) {
            return Err(Error::InvalidCsr("wide row_ptr[0] must be zero".into()));
        }
        let mut previous_active = None;
        let mut previous_offset = 0_u64;
        for (index, &active_row) in self.active_rows.iter().enumerate() {
            if let Some(previous) = previous_active {
                if active_row <= previous {
                    return Err(Error::InvalidCsr(format!(
                        "active_rows[{index}] is not strictly ascending"
                    )));
                }
            }
            let start = self.row_ptr[index];
            let end = self.row_ptr[index + 1];
            if end < start || end > self.col_idx.len() as u64 {
                return Err(Error::InvalidCsr(format!(
                    "wide row pointer segment {index} is invalid"
                )));
            }
            previous_active = Some(active_row);
            previous_offset = end;
        }
        if self.row_ptr.last().copied() != Some(self.col_idx.len() as u64) {
            return Err(Error::InvalidCsr(
                "wide row_ptr last value must equal col_idx.len()".into(),
            ));
        }
        let _ = previous_offset;
        for &row in &self.col_idx {
            if row >= self.logical_cols {
                return Err(Error::InvalidCsr(format!(
                    "wide column index {row} is outside logical columns {}",
                    self.logical_cols
                )));
            }
        }
        Ok(())
    }

    /// Expand the sparse active-row representation into an ordinary dense CSR.
    ///
    /// This requires `logical_rows + 1` pointer entries and is therefore only
    /// suitable for widths that can be allocated.
    pub fn to_dense(&self) -> Result<CsrMatrix<Scalar>> {
        self.validate()?;
        if self.logical_rows > isize::MAX as Index - 1 {
            return Err(Error::DimensionTooLarge {
                dimension: "wide logical rows",
                value: self.logical_rows,
            });
        }
        let row_count = self.logical_rows as usize;
        let mut row_ptr = vec![0_u64; row_count + 1];
        for (active_index, &active_row) in self.active_rows.iter().enumerate() {
            if active_row as usize > row_count {
                return Err(Error::InvalidCsr("active row outside logical rows".into()));
            }
            let segment_len = self.row_ptr[active_index + 1] - self.row_ptr[active_index];
            row_ptr[active_row as usize + 1] = segment_len;
        }
        for index in 1..=row_count {
            row_ptr[index] += row_ptr[index - 1];
        }
        CsrMatrix::new(
            self.logical_rows,
            self.logical_cols,
            row_ptr,
            self.col_idx.clone(),
            self.values.clone(),
        )
    }
}

#[derive(Clone, Copy, Debug)]
struct WideRecord {
    column: Index,
    row: Index,
    value: Scalar,
    order: u64,
}

/// Transpose a matrix with an extremely large or sparse column domain.
///
/// A bounded set of coordinate records is sorted by `(column, row, input
/// order)`. The explicit input-order tie breaker makes duplicate summation use
/// the same left fold as the dictionary reference.
pub fn transpose_wide(
    matrix: &CsrMatrix<Scalar>,
    options: TransposeOptions,
) -> Result<WideCsrMatrix> {
    matrix.validate()?;
    let mut records = Vec::with_capacity(matrix.nnz());
    let mut order = 0_u64;

    for row in 0..matrix.rows {
        let start = matrix.row_ptr[row as usize] as usize;
        let end = matrix.row_ptr[(row + 1) as usize] as usize;
        for position in start..end {
            let value = matrix.values[position];
            if options.zero_policy.keeps_input(value) {
                records.push(WideRecord {
                    column: matrix.col_idx[position],
                    row,
                    value,
                    order,
                });
            }
            order += 1;
        }
    }

    records.sort_unstable_by(|left, right| {
        (left.column, left.row, left.order).cmp(&(right.column, right.row, right.order))
    });

    let mut coalesced: Vec<(Index, Index, Scalar)> = Vec::with_capacity(records.len());
    for record in records {
        if let Some(last) = coalesced.last_mut() {
            if last.0 == record.column && last.1 == record.row {
                last.2 += record.value;
                continue;
            }
        }
        coalesced.push((record.column, record.row, record.value));
    }

    let mut active_rows = Vec::new();
    let mut row_ptr = vec![0_u64];
    let mut col_idx = Vec::new();
    let mut values = Vec::new();
    let mut current_column: Option<Index> = None;

    for (column, row, value) in coalesced {
        if options.zero_policy.filters_aggregated_zero() && value == 0.0 {
            continue;
        }
        if current_column != Some(column) {
            if current_column.is_some() {
                row_ptr.push(col_idx.len() as u64);
            }
            active_rows.push(column);
            current_column = Some(column);
        }
        col_idx.push(row);
        values.push(value);
    }
    if current_column.is_some() {
        row_ptr.push(col_idx.len() as u64);
    }

    let result = WideCsrMatrix {
        logical_rows: matrix.cols,
        logical_cols: matrix.rows,
        active_rows,
        row_ptr,
        col_idx,
        values,
    };
    result.validate()?;
    Ok(result)
}

/// Dense transpose for ordinary widths and wide/sparse transpose above the
/// conservative dense-pointer threshold.
pub enum Transposed {
    Dense(CsrMatrix<Scalar>),
    Wide(WideCsrMatrix),
}

pub const DENSE_POINTER_LIMIT: u64 = 64_000_000;

pub fn transpose_auto(matrix: &CsrMatrix<Scalar>, options: TransposeOptions) -> Result<Transposed> {
    if matrix.cols <= DENSE_POINTER_LIMIT {
        Ok(Transposed::Dense(crate::transpose::transpose_with_options(
            matrix, options,
        )?))
    } else {
        Ok(Transposed::Wide(transpose_wide(matrix, options)?))
    }
}
