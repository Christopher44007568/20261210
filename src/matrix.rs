use std::ops::Range;

use crate::error::{Error, Result};

pub type Index = u64;
pub type Scalar = f64;

/// A row-oriented CSR matrix with explicit 64-bit coordinate and offset indices.
///
/// `row_ptr[r]..row_ptr[r + 1]` is the storage range of row `r`. Entries inside
/// a row are not required to be sorted by column and may contain repeated
/// coordinates or explicit zero values.
#[derive(Clone, Debug, PartialEq)]
pub struct CsrMatrix<V = Scalar> {
    pub rows: Index,
    pub cols: Index,
    pub row_ptr: Vec<Index>,
    pub col_idx: Vec<Index>,
    pub values: Vec<V>,
}

impl<V: Copy> CsrMatrix<V> {
    pub fn new(
        rows: Index,
        cols: Index,
        row_ptr: Vec<Index>,
        col_idx: Vec<Index>,
        values: Vec<V>,
    ) -> Result<Self> {
        let matrix = Self {
            rows,
            cols,
            row_ptr,
            col_idx,
            values,
        };
        matrix.validate()?;
        Ok(matrix)
    }

    pub fn validate(&self) -> Result<()> {
        if self.rows > usize::MAX as Index || self.cols > usize::MAX as Index {
            return Err(Error::DimensionTooLarge {
                dimension: "matrix",
                value: self.rows.max(self.cols),
            });
        }

        let expected_ptr_len = self.rows as usize + 1;
        if self.row_ptr.len() != expected_ptr_len {
            return Err(Error::InvalidCsr(format!(
                "row_ptr length {} does not match rows + 1 = {expected_ptr_len}",
                self.row_ptr.len()
            )));
        }

        let nnz = self.col_idx.len();
        if self.values.len() != nnz {
            return Err(Error::InvalidCsr(format!(
                "col_idx and values lengths differ: {} vs {}",
                nnz,
                self.values.len()
            )));
        }

        if self.row_ptr.first().copied() != Some(0) {
            return Err(Error::InvalidCsr("row_ptr[0] must be zero".into()));
        }

        let mut previous = 0_u64;
        for (row, &offset) in self.row_ptr.iter().enumerate() {
            if offset < previous {
                return Err(Error::InvalidCsr(format!(
                    "row_ptr is not non-decreasing at index {row}"
                )));
            }
            if offset > nnz as u64 {
                return Err(Error::InvalidCsr(format!(
                    "row_ptr[{row}] = {offset} exceeds nnz = {nnz}"
                )));
            }
            previous = offset;
        }

        if self.row_ptr.last().copied() != Some(nnz as u64) {
            return Err(Error::InvalidCsr(
                "row_ptr last value must equal col_idx.len()".into(),
            ));
        }

        for (position, &column) in self.col_idx.iter().enumerate() {
            if column >= self.cols {
                return Err(Error::InvalidCsr(format!(
                    "col_idx[{position}] = {column} is outside column count {}",
                    self.cols
                )));
            }
        }

        Ok(())
    }

    pub fn nnz(&self) -> usize {
        self.col_idx.len()
    }

    pub fn row_range(&self, row: Index) -> Range<usize> {
        let row = row as usize;
        let start = self.row_ptr[row] as usize;
        let end = self.row_ptr[row + 1] as usize;
        start..end
    }

    /// Iterate entries in stored flat order as `(row, column, value)`.
    pub fn entries(&self) -> impl Iterator<Item = (Index, Index, V)> + '_ {
        let mut row = 0_u64;
        self.col_idx
            .iter()
            .enumerate()
            .map(move |(position, &column)| {
                while position >= self.row_ptr[(row + 1) as usize] as usize {
                    row += 1;
                }
                (row, column, self.values[position])
            })
    }
}

impl CsrMatrix<Scalar> {
    pub fn empty(rows: Index, cols: Index) -> Result<Self> {
        if rows > usize::MAX as Index {
            return Err(Error::DimensionTooLarge {
                dimension: "rows",
                value: rows,
            });
        }
        Ok(Self {
            rows,
            cols,
            row_ptr: vec![0; rows as usize + 1],
            col_idx: Vec::new(),
            values: Vec::new(),
        })
    }

    /// Build a valid CSR matrix from coordinate triples.
    ///
    /// Triples are placed in their input order inside each row. This constructor
    /// does not sort coordinates or coalesce duplicates.
    pub fn from_triplets(
        rows: Index,
        cols: Index,
        triplets: Vec<(Index, Index, Scalar)>,
    ) -> Result<Self> {
        if rows > usize::MAX as Index {
            return Err(Error::DimensionTooLarge {
                dimension: "rows",
                value: rows,
            });
        }
        for (_, column, _) in &triplets {
            if *column >= cols {
                return Err(Error::InvalidCsr(format!(
                    "triplet column {column} is outside column count {cols}"
                )));
            }
        }

        let row_count = rows as usize;
        let mut row_ptr = vec![0_u64; row_count + 1];
        for (row, _, _) in &triplets {
            if *row >= rows {
                return Err(Error::InvalidCsr(format!(
                    "triplet row {row} is outside row count {rows}"
                )));
            }
            row_ptr[*row as usize + 1] += 1;
        }

        for index in 1..=row_count {
            row_ptr[index] += row_ptr[index - 1];
        }

        let mut cursor: Vec<u64> = row_ptr[..row_count].to_vec();
        let mut col_idx = vec![0_u64; triplets.len()];
        let mut values = vec![0.0_f64; triplets.len()];
        for (row, column, value) in triplets {
            let position = cursor[row as usize] as usize;
            cursor[row as usize] += 1;
            col_idx[position] = column;
            values[position] = value;
        }

        Self::new(rows, cols, row_ptr, col_idx, values)
    }
}
