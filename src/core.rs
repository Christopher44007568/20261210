use std::fmt;
use std::thread;
use std::num::NonZeroUsize;

/// Half-open rectangle in row-major coordinates:
/// `[y0, y1) × [x0, x1)`.  Swapped endpoints are canonicalized by the query
/// kernel, so `(top, left, bottom, right)` and `(bottom, right, top, left)`
/// address exactly the same cells.
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Rect {
    pub y0: i32,
    pub x0: i32,
    pub y1: i32,
    pub x1: i32,
}

impl Rect {
    #[inline]
    pub fn new(y0: i32, x0: i32, y1: i32, x1: i32) -> Self {
        Self { y0, x0, y1, x1 }
    }

    #[inline]
    pub fn canonical_half_open(self) -> Rect {
        let (y0, y1) = if self.y0 <= self.y1 {
            (self.y0, self.y1)
        } else {
            (self.y1, self.y0)
        };
        let (x0, x1) = if self.x0 <= self.x1 {
            (self.x0, self.x1)
        } else {
            (self.x1, self.x0)
        };
        Rect { y0, x0, y1, x1 }
    }

    /// Convert inclusive cell indices `[y0, y1] × [x0, x1]` to the
    /// component's half-open boundary form `[y0, y1 + 1) × [x0, x1 + 1)`.
    pub fn inclusive_cells(self) -> Result<Rect, QueryError> {
        let canonical = self.canonical_half_open();
        if canonical.y0 < 0 || canonical.x0 < 0 {
            return Err(QueryError::InvalidRect);
        }
        let y1 = canonical
            .y1
            .checked_add(1)
            .ok_or(QueryError::InvalidRect)?;
        let x1 = canonical
            .x1
            .checked_add(1)
            .ok_or(QueryError::InvalidRect)?;
        Ok(Rect {
            y0: canonical.y0,
            x0: canonical.x0,
            y1,
            x1,
        })
    }

    #[inline]
    pub fn validate_half_open(self, rows: u32, cols: u32) -> Result<Rect, QueryError> {
        let rect = self.canonical_half_open();
        if rect.y0 < 0
            || rect.x0 < 0
            || rect.y1 < rect.y0
            || rect.x1 < rect.x0
            || rect.y1 as u32 > rows
            || rect.x1 as u32 > cols
        {
            return Err(QueryError::InvalidRect);
        }
        Ok(rect)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum QueryError {
    InvalidRect,
    LengthMismatch,
    Overflow,
}

impl QueryError {
    pub fn c_code(self) -> i32 {
        match self {
            QueryError::InvalidRect => -1,
            QueryError::LengthMismatch => -3,
            QueryError::Overflow => -2,
        }
    }
}

impl fmt::Display for QueryError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            QueryError::InvalidRect => write!(f, "rectangle coordinates are outside the matrix"),
            QueryError::LengthMismatch => write!(f, "query and output lengths differ"),
            QueryError::Overflow => write!(f, "result does not fit in i64; use i128 output"),
        }
    }
}

impl std::error::Error for QueryError {}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BuildError {
    DimensionsTooLarge,
    LengthMismatch,
}

impl fmt::Display for BuildError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            BuildError::DimensionsTooLarge => {
                write!(f, "matrix dimensions exceed supported i32 coordinate range")
            }
            BuildError::LengthMismatch => write!(f, "input length does not match rows * cols"),
        }
    }
}

impl std::error::Error for BuildError {}

#[inline]
fn align_up(value: usize, alignment: usize) -> usize {
    debug_assert!(alignment.is_power_of_two());
    (value + alignment - 1) & !(alignment - 1)
}

const MAX_DIMENSION: u32 = i32::MAX as u32;
const ROW_ENTRY_ALIGNMENT: usize = 8;
const PREFETCH_DISTANCE: usize = 24;
const PARALLEL_MIN_QUERIES: usize = 131_072;
const PARALLEL_MAX_THREADS: usize = 8;

#[inline(always)]
fn prefetch_address(address: *const i64) {
    #[cfg(target_arch = "x86_64")]
    unsafe {
        use std::arch::x86_64::{_mm_prefetch, _MM_HINT_T0};
        _mm_prefetch(address as *const i8, _MM_HINT_T0);
    }
    #[cfg(not(target_arch = "x86_64"))]
    let _ = address;
}

#[inline(always)]
unsafe fn prefetch_corners_i64(prefix: *const i64, stride: usize, rect: Rect) {
    let y0 = rect.y0 as usize;
    let y1 = rect.y1 as usize;
    let x0 = rect.x0 as usize;
    let x1 = rect.x1 as usize;
    prefetch_address(prefix.add(y1 * stride + x1));
    prefetch_address(prefix.add(y0 * stride + x1));
    prefetch_address(prefix.add(y1 * stride + x0));
    prefetch_address(prefix.add(y0 * stride + x0));
}

#[inline(always)]
unsafe fn prefetch_corners_i128(prefix: *const i128, stride: usize, rect: Rect) {
    let y0 = rect.y0 as usize;
    let y1 = rect.y1 as usize;
    let x0 = rect.x0 as usize;
    let x1 = rect.x1 as usize;
    let base = prefix as *const i64;
    prefetch_address(base.add((y1 * stride + x1) * 2));
    prefetch_address(base.add((y0 * stride + x1) * 2));
    prefetch_address(base.add((y1 * stride + x0) * 2));
    prefetch_address(base.add((y0 * stride + x0) * 2));
}

#[derive(Debug)]
pub enum PrefixStorage {
    /// Narrow fast path.  Every cumulative corner fits signed 64 bits.
    I64(Vec<i64>),
    /// Exact widened path for extreme signed inputs or totals beyond i64.
    I128(Vec<i128>),
}

#[derive(Debug)]
pub struct PrefixTable {
    pub rows: u32,
    pub cols: u32,
    pub stride: usize,
    pub storage: PrefixStorage,
}

fn validate_dimensions(rows: u32, cols: u32, input_len: usize) -> Result<(), BuildError> {
    if rows > MAX_DIMENSION || cols > MAX_DIMENSION {
        return Err(BuildError::DimensionsTooLarge);
    }
    let expected = (rows as usize)
        .checked_mul(cols as usize)
        .ok_or(BuildError::DimensionsTooLarge)?;
    if input_len != expected {
        return Err(BuildError::LengthMismatch);
    }
    Ok(())
}

fn build_fast_i64<T>(data: &[T], rows: u32, cols: u32, stride: usize) -> Option<Vec<i64>>
where
    T: Copy + Into<i128>,
{
    let mut prefix = vec![0_i64; (rows as usize + 1) * stride];
    for row in 1..=rows {
        let input_base = (row as usize - 1) * cols as usize;
        let previous_base = (row as usize - 1) * stride;
        let current_base = row as usize * stride;
        let mut row_cumulative: i128 = 0;
        for col in 1..=cols {
            row_cumulative += data[input_base + col as usize - 1].into();
            let above = prefix[previous_base + col as usize] as i128;
            let value = above + row_cumulative;
            prefix[current_base + col as usize] = i64::try_from(value).ok()?;
        }
    }
    Some(prefix)
}

fn build_exact_i128<T>(data: &[T], rows: u32, cols: u32, stride: usize) -> Vec<i128>
where
    T: Copy + Into<i128>,
{
    let mut prefix = vec![0_i128; (rows as usize + 1) * stride];
    for row in 1..=rows {
        let input_base = (row as usize - 1) * cols as usize;
        let previous_base = (row as usize - 1) * stride;
        let current_base = row as usize * stride;
        let mut row_cumulative: i128 = 0;
        for col in 1..=cols {
            row_cumulative += data[input_base + col as usize - 1].into();
            prefix[current_base + col as usize] =
                prefix[previous_base + col as usize] + row_cumulative;
        }
    }
    prefix
}

impl PrefixTable {
    pub fn build_i64(data: &[i64], rows: u32, cols: u32) -> Result<Self, BuildError> {
        Self::build_from(data, rows, cols)
    }

    pub fn build_i32(data: &[i32], rows: u32, cols: u32) -> Result<Self, BuildError> {
        Self::build_from(data, rows, cols)
    }

    fn build_from<T>(data: &[T], rows: u32, cols: u32) -> Result<Self, BuildError>
    where
        T: Copy + Into<i128>,
    {
        validate_dimensions(rows, cols, data.len())?;
        // The extra boundary column is included in the stride.  Rounding the
        // stride to eight accumulator entries gives 64-byte row alignment for
        // i64 and 128-byte alignment for i128 without changing coordinates.
        let stride = align_up(cols as usize + 1, ROW_ENTRY_ALIGNMENT);
        let storage = if let Some(prefix) = build_fast_i64(data, rows, cols, stride) {
            PrefixStorage::I64(prefix)
        } else {
            PrefixStorage::I128(build_exact_i128(data, rows, cols, stride))
        };
        Ok(Self {
            rows,
            cols,
            stride,
            storage,
        })
    }

    #[inline]
    pub fn prefix_bytes(&self) -> usize {
        match &self.storage {
            PrefixStorage::I64(values) => values.len() * std::mem::size_of::<i64>(),
            PrefixStorage::I128(values) => values.len() * std::mem::size_of::<i128>(),
        }
    }

    #[inline]
    pub fn accumulator_width(&self) -> u32 {
        match &self.storage {
            PrefixStorage::I64(_) => 8,
            PrefixStorage::I128(_) => 16,
        }
    }

    #[inline(always)]
    unsafe fn corners_i64(prefix: *const i64, stride: usize, rect: Rect) -> i128 {
        let y0 = rect.y0 as usize;
        let y1 = rect.y1 as usize;
        let x0 = rect.x0 as usize;
        let x1 = rect.x1 as usize;
        let corner_y1_x1 = y1 * stride + x1;
        let corner_y0_x1 = y0 * stride + x1;
        let corner_y1_x0 = y1 * stride + x0;
        let corner_y0_x0 = y0 * stride + x0;
        let p11 = *prefix.add(corner_y1_x1) as i128;
        let p01 = *prefix.add(corner_y0_x1) as i128;
        let p10 = *prefix.add(corner_y1_x0) as i128;
        let p00 = *prefix.add(corner_y0_x0) as i128;
        p11 - p01 - p10 + p00
    }

    #[inline(always)]
    unsafe fn corners_i128(prefix: *const i128, stride: usize, rect: Rect) -> i128 {
        let y0 = rect.y0 as usize;
        let y1 = rect.y1 as usize;
        let x0 = rect.x0 as usize;
        let x1 = rect.x1 as usize;
        let corner_y1_x1 = y1 * stride + x1;
        let corner_y0_x1 = y0 * stride + x1;
        let corner_y1_x0 = y1 * stride + x0;
        let corner_y0_x0 = y0 * stride + x0;
        let p11 = *prefix.add(corner_y1_x1);
        let p01 = *prefix.add(corner_y0_x1);
        let p10 = *prefix.add(corner_y1_x0);
        let p00 = *prefix.add(corner_y0_x0);
        p11 - p01 - p10 + p00
    }

    #[inline(always)]
    fn prefetch_future_i64(
        prefix: *const i64,
        stride: usize,
        rects: &[Rect],
        index: usize,
    ) {
        if let Some(future) = rects.get(index + PREFETCH_DISTANCE) {
            let future = future.canonical_half_open();
            unsafe { prefetch_corners_i64(prefix, stride, future) };
        }
    }

    #[inline(always)]
    fn prefetch_future_i128(
        prefix: *const i128,
        stride: usize,
        rects: &[Rect],
        index: usize,
    ) {
        if let Some(future) = rects.get(index + PREFETCH_DISTANCE) {
            let future = future.canonical_half_open();
            unsafe { prefetch_corners_i128(prefix, stride, future) };
        }
    }

    pub fn query_one_i128(&self, rect: Rect) -> Result<i128, QueryError> {
        let rect = rect.validate_half_open(self.rows, self.cols)?;
        Ok(match &self.storage {
            PrefixStorage::I64(prefix) => unsafe {
                Self::corners_i64(prefix.as_ptr(), self.stride, rect)
            },
            PrefixStorage::I128(prefix) => unsafe {
                Self::corners_i128(prefix.as_ptr(), self.stride, rect)
            },
        })
    }

    /// Batch query returning exact widened totals.  The output order is always
    /// the input order; duplicate rectangles therefore produce duplicate
    /// identical results without shared-state side effects.
    pub fn query_batch_i128(
        &self,
        rects: &[Rect],
        output: &mut [i128],
    ) -> Result<(), QueryError> {
        if rects.len() != output.len() {
            return Err(QueryError::LengthMismatch);
        }
        match &self.storage {
            PrefixStorage::I64(prefix) => {
                let base = prefix.as_ptr();
                for (index, (rect, destination)) in
                    rects.iter().zip(output.iter_mut()).enumerate()
                {
                    let rect = rect.validate_half_open(self.rows, self.cols)?;
                    Self::prefetch_future_i64(base, self.stride, rects, index);
                    *destination = unsafe { Self::corners_i64(base, self.stride, rect) };
                }
            }
            PrefixStorage::I128(prefix) => {
                let base = prefix.as_ptr();
                for (index, (rect, destination)) in
                    rects.iter().zip(output.iter_mut()).enumerate()
                {
                    let rect = rect.validate_half_open(self.rows, self.cols)?;
                    Self::prefetch_future_i128(base, self.stride, rects, index);
                    *destination = unsafe { Self::corners_i128(base, self.stride, rect) };
                }
            }
        }
        Ok(())
    }

    /// Batch query into signed 64-bit results.  The four-corner formula is
    /// evaluated in i128 and every result is range-checked before narrowing.
    pub fn query_batch_i64(
        &self,
        rects: &[Rect],
        output: &mut [i64],
    ) -> Result<(), QueryError> {
        if rects.len() != output.len() {
            return Err(QueryError::LengthMismatch);
        }
        let min_i64 = i64::MIN as i128;
        let max_i64 = i64::MAX as i128;
        match &self.storage {
            PrefixStorage::I64(prefix) => {
                let base = prefix.as_ptr();
                for (index, (rect, destination)) in
                    rects.iter().zip(output.iter_mut()).enumerate()
                {
                    let rect = rect.validate_half_open(self.rows, self.cols)?;
                    Self::prefetch_future_i64(base, self.stride, rects, index);
                    let value = unsafe { Self::corners_i64(base, self.stride, rect) };
                    if value < min_i64 || value > max_i64 {
                        return Err(QueryError::Overflow);
                    }
                    *destination = value as i64;
                }
            }
            PrefixStorage::I128(prefix) => {
                let base = prefix.as_ptr();
                for (index, (rect, destination)) in
                    rects.iter().zip(output.iter_mut()).enumerate()
                {
                    let rect = rect.validate_half_open(self.rows, self.cols)?;
                    Self::prefetch_future_i128(base, self.stride, rects, index);
                    let value = unsafe { Self::corners_i128(base, self.stride, rect) };
                    if value < min_i64 || value > max_i64 {
                        return Err(QueryError::Overflow);
                    }
                    *destination = value as i64;
                }
            }
        }
        Ok(())
    }

    /// Parallel batch kernel for large batches.  Work is split by contiguous
    /// query/output ranges; output order is preserved and each worker uses the
    /// same exact serial kernel.
    pub fn query_batch_i64_parallel(
        &self,
        rects: &[Rect],
        output: &mut [i64],
    ) -> Result<(), QueryError> {
        if rects.len() != output.len() {
            return Err(QueryError::LengthMismatch);
        }
        if rects.len() < PARALLEL_MIN_QUERIES {
            return self.query_batch_i64(rects, output);
        }
        let available = thread::available_parallelism()
            .map(NonZeroUsize::get)
            .unwrap_or(1);
        let threads = available.clamp(1, PARALLEL_MAX_THREADS);
        if threads == 1 {
            return self.query_batch_i64(rects, output);
        }
        let chunk_size = rects.len().div_ceil(threads);
        thread::scope(|scope| {
            let mut handles = Vec::new();
            for (rect_chunk, output_chunk) in rects
                .chunks(chunk_size)
                .zip(output.chunks_mut(chunk_size))
            {
                handles.push(scope.spawn(move || {
                    self.query_batch_i64(rect_chunk, output_chunk)
                }));
            }
            for handle in handles {
                handle
                    .join()
                    .expect("rectsum worker thread must not panic")?;
            }
            Ok(())
        })
    }
}
