use std::ffi::c_char;
use std::ptr;
use std::slice;

use crate::core::{PrefixTable, QueryError, Rect};

pub struct RectSumHandle {
    pub table: PrefixTable,
}

fn write_error(error_buffer: *mut u8, error_len: usize, message: &str) {
    if error_buffer.is_null() || error_len == 0 {
        return;
    }
    let bytes = message.as_bytes();
    let copied = error_len.saturating_sub(1).min(bytes.len());
    unsafe {
        ptr::copy_nonoverlapping(bytes.as_ptr(), error_buffer, copied);
        *error_buffer.add(copied) = 0;
    }
}

fn build_i64(
    data: *const i64,
    len: usize,
    rows: u32,
    cols: u32,
    error_buffer: *mut u8,
    error_len: usize,
) -> *mut RectSumHandle {
    let data = if data.is_null() {
        if len != 0 {
            write_error(error_buffer, error_len, "null input pointer with nonzero length");
            return ptr::null_mut();
        }
        &[][..]
    } else {
        unsafe { slice::from_raw_parts(data, len) }
    };
    match PrefixTable::build_i64(data, rows, cols) {
        Ok(table) => Box::into_raw(Box::new(RectSumHandle { table })),
        Err(error) => {
            write_error(error_buffer, error_len, &error.to_string());
            ptr::null_mut()
        }
    }
}

#[no_mangle]
pub extern "C" fn rectsum_build_i64(
    data: *const i64,
    len: usize,
    rows: u32,
    cols: u32,
    error_buffer: *mut u8,
    error_len: usize,
) -> *mut RectSumHandle {
    build_i64(data, len, rows, cols, error_buffer, error_len)
}

#[no_mangle]
pub extern "C" fn rectsum_build_i32(
    data: *const i32,
    len: usize,
    rows: u32,
    cols: u32,
    error_buffer: *mut u8,
    error_len: usize,
) -> *mut RectSumHandle {
    let data = if data.is_null() {
        if len != 0 {
            write_error(error_buffer, error_len, "null input pointer with nonzero length");
            return ptr::null_mut();
        }
        &[][..]
    } else {
        unsafe { slice::from_raw_parts(data, len) }
    };
    match PrefixTable::build_i32(data, rows, cols) {
        Ok(table) => Box::into_raw(Box::new(RectSumHandle { table })),
        Err(error) => {
            write_error(error_buffer, error_len, &error.to_string());
            ptr::null_mut()
        }
    }
}

#[no_mangle]
pub extern "C" fn rectsum_free(handle: *mut RectSumHandle) {
    if !handle.is_null() {
        unsafe {
            drop(Box::from_raw(handle));
        }
    }
}

#[no_mangle]
pub extern "C" fn rectsum_prefix_bytes(handle: *const RectSumHandle) -> usize {
    if handle.is_null() {
        return 0;
    }
    unsafe { (*handle).table.prefix_bytes() }
}

#[no_mangle]
pub extern "C" fn rectsum_accumulator_width(handle: *const RectSumHandle) -> u32 {
    if handle.is_null() {
        return 0;
    }
    unsafe { (*handle).table.accumulator_width() }
}

#[no_mangle]
pub extern "C" fn rectsum_version() -> *const c_char {
    static VERSION: &[u8] = b"0.1.0\0";
    VERSION.as_ptr() as *const c_char
}

fn query_i64(
    handle: *const RectSumHandle,
    rects: *const Rect,
    count: usize,
    output: *mut i64,
) -> i32 {
    if handle.is_null() || rects.is_null() || output.is_null() {
        return QueryError::InvalidRect.c_code();
    }
    let rects = unsafe { slice::from_raw_parts(rects, count) };
    let output = unsafe { slice::from_raw_parts_mut(output, count) };
    let table = unsafe { &(*handle).table };
    match table.query_batch_i64_parallel(rects, output) {
        Ok(()) => 0,
        Err(error) => error.c_code(),
    }
}

#[no_mangle]
pub extern "C" fn rectsum_query_i64(
    handle: *const RectSumHandle,
    rects: *const Rect,
    count: usize,
    output: *mut i64,
) -> i32 {
    query_i64(handle, rects, count, output)
}

/// Write exact signed 128-bit results as little-endian bytes, 16 per query.
/// This avoids depending on a platform-specific C `__int128` ABI in bindings.
#[no_mangle]
pub extern "C" fn rectsum_query_i128_le(
    handle: *const RectSumHandle,
    rects: *const Rect,
    count: usize,
    output_bytes: *mut u8,
    output_len: usize,
) -> i32 {
    if handle.is_null() || rects.is_null() || output_bytes.is_null() {
        return QueryError::InvalidRect.c_code();
    }
    if output_len < count.saturating_mul(16) {
        return QueryError::LengthMismatch.c_code();
    }
    let rects = unsafe { slice::from_raw_parts(rects, count) };
    let table = unsafe { &(*handle).table };
    let mut wide = vec![0_i128; count];
    if let Err(error) = table.query_batch_i128(rects, &mut wide) {
        return error.c_code();
    }
    for (index, value) in wide.iter().enumerate() {
        let bytes = value.to_le_bytes();
        unsafe {
            ptr::copy_nonoverlapping(bytes.as_ptr(), output_bytes.add(index * 16), 16);
        }
    }
    0
}
