use crate::error::Result;
use crate::matrix::CsrMatrix;
use crate::options::TransposeOptions;
use crate::transpose::transpose_with_options;

/// Transpose a batch sequentially in deterministic batch order.
pub fn transpose_batch(matrices: &[CsrMatrix]) -> Result<Vec<CsrMatrix>> {
    transpose_batch_with_options(matrices, TransposeOptions::default())
}

/// Transpose a batch with one shared zero policy.
pub fn transpose_batch_with_options(
    matrices: &[CsrMatrix],
    options: TransposeOptions,
) -> Result<Vec<CsrMatrix>> {
    if matrices.is_empty() {
        return Err(crate::error::Error::BatchEmpty);
    }
    matrices
        .iter()
        .map(|matrix| transpose_with_options(matrix, options))
        .collect()
}

/// Transpose independent matrices on a small scoped thread pool.
///
/// Output order follows input order. Each matrix owns its temporary working
/// buffers; call this only when the combined per-matrix memory budget is
/// acceptable.
pub fn transpose_batch_parallel(matrices: &[CsrMatrix]) -> Result<Vec<CsrMatrix>> {
    transpose_batch_parallel_with_options(matrices, TransposeOptions::default())
}

pub fn transpose_batch_parallel_with_options(
    matrices: &[CsrMatrix],
    options: TransposeOptions,
) -> Result<Vec<CsrMatrix>> {
    if matrices.is_empty() {
        return Err(crate::error::Error::BatchEmpty);
    }

    let thread_count = std::thread::available_parallelism()
        .map(std::num::NonZeroUsize::get)
        .unwrap_or(1)
        .min(matrices.len())
        .max(1);

    if thread_count == 1 {
        return transpose_batch_with_options(matrices, options);
    }

    let chunk_size = matrices.len().div_ceil(thread_count);
    let mut chunks: Vec<Result<Vec<CsrMatrix>>> = Vec::with_capacity(thread_count);
    std::thread::scope(|scope| {
        let mut handles = Vec::new();
        for chunk in matrices.chunks(chunk_size) {
            handles.push(scope.spawn(move || {
                chunk
                    .iter()
                    .map(|matrix| transpose_with_options(matrix, options))
                    .collect::<Result<Vec<_>>>()
            }));
        }
        for handle in handles {
            chunks.push(handle.join().expect("transpose worker panicked"));
        }
    });

    let mut output = Vec::with_capacity(matrices.len());
    for chunk in chunks {
        output.extend(chunk?);
    }
    Ok(output)
}
