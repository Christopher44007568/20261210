use crate::error::Result;
use crate::matrix::CsrMatrix;

/// Deterministic workload generator for tests and benchmarks.
///
/// Raw entry `k` maps to one of `unique_coords` coordinate IDs via
/// `k % unique_coords`. When `nnz > unique_coords`, the first coordinates are
/// repeated in a far-apart flat position, producing duplicate coordinates
/// without storing a large coordinate table. Coordinates inside each CSR row
/// are deliberately placed in hash order rather than sorted order.
#[derive(Clone, Debug)]
pub struct GeneratorConfig {
    pub nnz: usize,
    pub rows: u64,
    pub cols: u64,
    pub unique_coords: usize,
    /// Coordinate IDs divisible by this value receive exactly zero.
    /// `0` disables explicit zero generation.
    pub zero_every: u64,
    pub seed: u64,
}

impl Default for GeneratorConfig {
    fn default() -> Self {
        Self {
            nnz: 1_000_000,
            rows: 100_000,
            cols: 100_000,
            unique_coords: 920_000,
            zero_every: 251,
            seed: 0x517cc1b727220a95,
        }
    }
}

pub fn splitmix64(mut value: u64) -> u64 {
    value = value.wrapping_add(0x9e3779b97f4a7c15);
    let mut z = value;
    z = (z ^ (z >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94d049bb133111eb);
    z ^ (z >> 31)
}

impl GeneratorConfig {
    fn coordinate_id(&self, position: usize) -> u64 {
        let unique = self.unique_coords.clamp(1, self.nnz.max(1)) as u64;
        position as u64 % unique
    }

    pub fn coordinate(&self, position: usize) -> (u64, u64, f64) {
        let id = self.coordinate_id(position);
        let row = splitmix64(self.seed ^ id.wrapping_mul(0x9e3779b97f4a7c15)) % self.rows.max(1);
        let column = splitmix64(
            self.seed
                .wrapping_add(0xbf58476d1ce4e5b9)
                .wrapping_add(id.wrapping_mul(0x94d049bb133111eb)),
        ) % self.cols.max(1);

        let value = if self.zero_every > 0 && id % self.zero_every == 0 {
            0.0
        } else {
            let bits = splitmix64(self.seed ^ id.wrapping_add(0x000000009e3779b9));
            let unit = (bits >> 11) as f64 / ((1_u64 << 53) as f64);
            unit * 2.0 - 1.0
        };
        (row, column, value)
    }

    pub fn build(&self) -> Result<CsrMatrix<f64>> {
        if self.rows > usize::MAX as u64 || self.cols > usize::MAX as u64 {
            return Err(crate::error::Error::DimensionTooLarge {
                dimension: "generated matrix",
                value: self.rows.max(self.cols),
            });
        }
        let row_count = self.rows as usize;
        let mut row_ptr = vec![0_u64; row_count + 1];

        for position in 0..self.nnz {
            let (row, _, _) = self.coordinate(position);
            row_ptr[row as usize + 1] += 1;
        }
        for index in 1..=row_count {
            row_ptr[index] += row_ptr[index - 1];
        }

        let mut cursor = row_ptr[..row_count].to_vec();
        let mut col_idx = vec![0_u64; self.nnz];
        let mut values = vec![0.0_f64; self.nnz];
        for position in 0..self.nnz {
            let (row, column, value) = self.coordinate(position);
            let destination = cursor[row as usize] as usize;
            cursor[row as usize] += 1;
            col_idx[destination] = column;
            values[destination] = value;
        }

        CsrMatrix::new(self.rows, self.cols, row_ptr, col_idx, values)
    }
}

/// Build a small matrix with deliberately nasty duplicate summation order and
/// a column ID near `u64::MAX`. Use with [`crate::wide::transpose_wide`].
pub fn adversarial_matrix() -> CsrMatrix<f64> {
    let mut triplets = Vec::new();
    // Same coordinate, many occurrences in non-adjacent storage positions.
    for index in 0..257_u64 {
        triplets.push((0, 2, if index % 3 == 0 { 0.1 } else { 0.2 }));
    }
    triplets.push((0, 0, 0.1));
    triplets.push((0, 0, 0.2));
    triplets.push((0, 0, 0.3));
    triplets.push((1, 0, 0.0));
    triplets.push((1, 1, -0.1));
    triplets.push((1, 1, 0.1));
    triplets.push((2, u64::MAX - 1, 1.5));
    CsrMatrix::from_triplets(3, u64::MAX, triplets).expect("valid dense construction would fail")
}
