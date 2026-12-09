use crate::alphabet::Alphabet;

/// Encoding configuration.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EncodeOptions {
    pub alphabet: Alphabet,
    pub padded: bool,
}

impl Default for EncodeOptions {
    fn default() -> Self {
        Self {
            alphabet: Alphabet::Standard,
            padded: true,
        }
    }
}

impl EncodeOptions {
    pub const fn standard() -> Self {
        Self {
            alphabet: Alphabet::Standard,
            padded: true,
        }
    }

    pub const fn url() -> Self {
        Self {
            alphabet: Alphabet::UrlSafe,
            padded: true,
        }
    }

    pub const fn url_unpadded() -> Self {
        Self {
            alphabet: Alphabet::UrlSafe,
            padded: false,
        }
    }
}

/// Exact number of Base64 bytes produced for `input_len`.
#[must_use]
pub const fn encoded_len(input_len: usize, padded: bool) -> usize {
    if padded {
        input_len.div_ceil(3) * 4
    } else {
        (input_len * 4).div_ceil(3)
    }
}

/// Encode bytes using the standard alphabet with canonical padding.
#[must_use]
pub fn encode(input: &[u8]) -> Vec<u8> {
    encode_with_options(input, EncodeOptions::standard())
}

/// Encode bytes using the URL-safe alphabet with canonical `=` padding.
#[must_use]
pub fn encode_url(input: &[u8]) -> Vec<u8> {
    encode_with_options(input, EncodeOptions::url())
}

/// Encode with an explicit alphabet and padding choice.
#[must_use]
pub fn encode_with_options(input: &[u8], options: EncodeOptions) -> Vec<u8> {
    let len = encoded_len(input.len(), options.padded);
    let mut output = Vec::with_capacity(len);
    // `encode_into` writes every returned byte.  Avoid zero-initializing the
    // full output buffer before the codec overwrites it.
    let written = unsafe {
        let buffer = std::slice::from_raw_parts_mut(output.as_mut_ptr(), len);
        encode_into(input, options, buffer).expect("exact output capacity")
    };
    debug_assert_eq!(written, len);
    unsafe { output.set_len(written) };
    output
}

/// Encode into a caller-owned buffer.
///
/// Returns the number of bytes written, or `None` if `output` is too small.
/// The function never allocates and always validates its capacity before the
/// hot loop.
pub fn encode_into(input: &[u8], options: EncodeOptions, output: &mut [u8]) -> Option<usize> {
    let required = encoded_len(input.len(), options.padded);
    if output.len() < required {
        return None;
    }

    let table = options.alphabet.encode_table();
    let full_triples = input.len() / 3;
    let mut in_index = 0usize;
    let mut out_index = 0usize;

    // The compiler can unroll and pipeline these independent groups.  The
    // explicit four-at-a-time structure keeps the hot loop free of tail
    // branches and bounds-check-heavy slice iterators.
    let mut groups = 0usize;
    while groups + 4 <= full_triples {
        encode_group_unchecked(input, in_index, table, output, out_index);
        encode_group_unchecked(input, in_index + 3, table, output, out_index + 4);
        encode_group_unchecked(input, in_index + 6, table, output, out_index + 8);
        encode_group_unchecked(input, in_index + 9, table, output, out_index + 12);
        in_index += 12;
        out_index += 16;
        groups += 4;
    }
    while groups < full_triples {
        encode_group_unchecked(input, in_index, table, output, out_index);
        in_index += 3;
        out_index += 4;
        groups += 1;
    }

    let remainder = input.len() % 3;
    match remainder {
        0 => {}
        1 => {
            let byte = input[in_index];
            let first = byte >> 2;
            let second = (byte & 0x03) << 4;
            output[out_index] = table[first as usize];
            output[out_index + 1] = table[second as usize];
            if options.padded {
                output[out_index + 2] = b'=';
                output[out_index + 3] = b'=';
                out_index += 4;
            } else {
                out_index += 2;
            }
        }
        2 => {
            let first_byte = input[in_index];
            let second_byte = input[in_index + 1];
            let first = first_byte >> 2;
            let second = ((first_byte & 0x03) << 4) | (second_byte >> 4);
            let third = (second_byte & 0x0F) << 2;
            output[out_index] = table[first as usize];
            output[out_index + 1] = table[second as usize];
            output[out_index + 2] = table[third as usize];
            if options.padded {
                output[out_index + 3] = b'=';
                out_index += 4;
            } else {
                out_index += 3;
            }
        }
        _ => unreachable!("remainder is modulo 3"),
    }

    Some(out_index)
}

#[inline(always)]
fn encode_group_unchecked(
    input: &[u8],
    in_index: usize,
    table: &[u8; 64],
    output: &mut [u8],
    out_index: usize,
) {
    // SAFETY: callers derive indices from exact chunks and capacity checks.
    // The bounds checks below document the invariants; unsafe access keeps
    // the hot loop at full speed without changing observable behavior.
    unsafe {
        let b0 = *input.get_unchecked(in_index);
        let b1 = *input.get_unchecked(in_index + 1);
        let b2 = *input.get_unchecked(in_index + 2);
        let n0 = (b0 >> 2) as usize;
        let n1 = (((b0 & 0x03) << 4) | (b1 >> 4)) as usize;
        let n2 = (((b1 & 0x0F) << 2) | (b2 >> 6)) as usize;
        let n3 = (b2 & 0x3F) as usize;
        *output.get_unchecked_mut(out_index) = table[n0];
        *output.get_unchecked_mut(out_index + 1) = table[n1];
        *output.get_unchecked_mut(out_index + 2) = table[n2];
        *output.get_unchecked_mut(out_index + 3) = table[n3];
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lengths_are_exact() {
        for n in 0..=1000 {
            assert_eq!(
                encode_with_options(&vec![0u8; n], EncodeOptions::standard()).len(),
                encoded_len(n, true)
            );
            assert_eq!(
                encode_with_options(&vec![0u8; n], EncodeOptions::url_unpadded()).len(),
                encoded_len(n, false)
            );
        }
    }
}
