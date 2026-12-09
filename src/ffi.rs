//! Stable C ABI used by the Python `ctypes` batch entry point.

use std::ffi::c_char;
use std::slice;

use crate::alphabet::{Alphabet, DecodeOptions, PaddingPolicy, TailPolicy};
use crate::decode::decode_into;
use crate::encode::{encode_into, encoded_len, EncodeOptions};
use crate::error::ErrorKind;

/// Error/status returned through an out parameter.
#[repr(C)]
#[derive(Debug, Clone, Copy, Default)]
pub struct B64Status {
    pub code: i32,
    pub offset: usize,
}

fn status_from_error(error: crate::error::DecodeError) -> B64Status {
    B64Status {
        code: error.kind.as_code(),
        offset: error.offset,
    }
}

fn parse_options(variant: u32, padding: u32, tail: u32) -> Option<DecodeOptions> {
    Some(DecodeOptions {
        alphabet: Alphabet::from_u8(variant as u8)?,
        padding: PaddingPolicy::from_u8(padding as u8)?,
        tail: TailPolicy::from_u8(tail as u8)?,
    })
}

/// Returns the semantic version string.
#[no_mangle]
pub extern "C" fn b64_version() -> *const c_char {
    static VERSION: &[u8] = b"0.1.0\0";
    VERSION.as_ptr() as *const c_char
}

/// Returns a static human-readable message for an error code.
#[no_mangle]
pub extern "C" fn b64_error_message(code: i32) -> *const c_char {
    let message = match code {
        1 => ErrorKind::InvalidCharacter.message(),
        2 => ErrorKind::InvalidPadding.message(),
        3 => ErrorKind::MissingPadding.message(),
        4 => ErrorKind::UnexpectedDataAfterPadding.message(),
        5 => ErrorKind::TruncatedQuantum.message(),
        6 => ErrorKind::InvalidTrailingBits.message(),
        7 => ErrorKind::OutputTooSmall.message(),
        8 => ErrorKind::InvalidArgument.message(),
        _ => "unknown Base64 codec error",
    };
    static BUFFER: std::sync::OnceLock<Vec<u8>> = std::sync::OnceLock::new();
    let bytes = BUFFER.get_or_init(|| message.as_bytes().to_vec());
    bytes.as_ptr() as *const c_char
}

/// Exact encoded length for an input length and padding choice.
#[no_mangle]
pub extern "C" fn b64_encoded_len(input_len: usize, variant: u32, padded: u8) -> usize {
    let _ = Alphabet::from_u8(variant as u8);
    encoded_len(input_len, padded != 0)
}

/// Upper-bound decoded capacity for an encoded input length.
#[no_mangle]
pub extern "C" fn b64_decoded_capacity(input_len: usize) -> usize {
    crate::decode::decoded_capacity(input_len)
}

/// Encode into a caller-provided buffer.
///
/// Returns the number of written bytes, or `-1` and fills `status` on error.
///
/// # Safety
///
/// When `input_len` is nonzero, `input_ptr` must point to `input_len` readable
/// bytes.  `output_ptr` must point to a writable buffer of at least
/// `output_capacity` bytes, and `status_ptr` must be a valid pointer to a
/// `B64Status`.  Null pointers with zero lengths are accepted.
#[no_mangle]
pub unsafe extern "C" fn b64_encode(
    input_ptr: *const u8,
    input_len: usize,
    variant: u32,
    padded: u8,
    output_ptr: *mut u8,
    output_capacity: usize,
    status_ptr: *mut B64Status,
) -> i64 {
    let Some(status) = (unsafe { status_ptr.as_mut() }) else {
        return -1;
    };
    status.code = 0;
    status.offset = 0;

    let Some(alphabet) = Alphabet::from_u8(variant as u8) else {
        status.code = ErrorKind::InvalidArgument.as_code();
        return -1;
    };
    if input_len != 0 && input_ptr.is_null() {
        status.code = ErrorKind::InvalidArgument.as_code();
        status.offset = 0;
        return -1;
    }
    let required = encoded_len(input_len, padded != 0);
    if output_capacity < required || (required != 0 && output_ptr.is_null()) {
        status.code = ErrorKind::OutputTooSmall.as_code();
        status.offset = required;
        return -1;
    }

    let input = if input_len == 0 {
        &[][..]
    } else {
        unsafe { slice::from_raw_parts(input_ptr, input_len) }
    };
    let output = if required == 0 {
        &mut [][..]
    } else {
        unsafe { slice::from_raw_parts_mut(output_ptr, output_capacity) }
    };
    let options = EncodeOptions {
        alphabet,
        padded: padded != 0,
    };
    match encode_into(input, options, output) {
        Some(written) => written as i64,
        None => {
            status.code = ErrorKind::OutputTooSmall.as_code();
            status.offset = required;
            -1
        }
    }
}

/// Decode into a caller-provided buffer.
///
/// Returns the exact decoded length, or `-1` and fills `status` with the
/// stable error code and global offset.
///
/// # Safety
///
/// When `input_len` is nonzero, `input_ptr` must point to `input_len` readable
/// bytes.  `output_ptr` must point to a writable buffer of at least
/// [`crate::decode::decoded_capacity(input_len)`] bytes, and `status_ptr` must
/// be a valid pointer to a `B64Status`.  Null pointers with zero lengths are
/// accepted.
#[no_mangle]
pub unsafe extern "C" fn b64_decode(
    input_ptr: *const u8,
    input_len: usize,
    variant: u32,
    padding: u32,
    tail: u32,
    output_ptr: *mut u8,
    output_capacity: usize,
    status_ptr: *mut B64Status,
) -> i64 {
    let Some(status) = (unsafe { status_ptr.as_mut() }) else {
        return -1;
    };
    status.code = 0;
    status.offset = 0;

    let Some(options) = parse_options(variant, padding, tail) else {
        status.code = ErrorKind::InvalidArgument.as_code();
        return -1;
    };
    if input_len != 0 && input_ptr.is_null() {
        status.code = ErrorKind::InvalidArgument.as_code();
        return -1;
    }
    let required = crate::decode::decoded_capacity(input_len);
    if output_capacity < required || (required != 0 && output_ptr.is_null()) {
        status.code = ErrorKind::OutputTooSmall.as_code();
        status.offset = required;
        return -1;
    }

    let input = if input_len == 0 {
        &[][..]
    } else {
        unsafe { slice::from_raw_parts(input_ptr, input_len) }
    };
    let output = if required == 0 {
        &mut [][..]
    } else {
        unsafe { slice::from_raw_parts_mut(output_ptr, output_capacity) }
    };
    match decode_into(input, options, output) {
        Ok(written) => {
            status.code = 0;
            status.offset = 0;
            written as i64
        }
        Err(error) => {
            *status = status_from_error(error);
            -1
        }
    }
}
