use crate::alphabet::{Alphabet, DecodeOptions, PaddingPolicy, TailPolicy};
use crate::error::{DecodeError, ErrorKind, Result};

/// Maximum number of decoded bytes for an input of `input_len` bytes.
///
/// Every accepted Base64 quantum produces at most three bytes per four input
/// bytes, so this is the exact upper bound and only a few bytes can be unused
/// for padded tails.
#[must_use]
pub const fn decoded_capacity(input_len: usize) -> usize {
    (input_len / 4) * 3 + (input_len % 4) * 3 / 4
}

/// Decode standard Base64 with full character validation and strict tail bits.
///
/// The default accepts both canonical padded input and canonical unpadded
/// length-2/3 tails. Use [`DecodeOptions::strict_standard`] to require `=`.
pub fn decode(input: &[u8]) -> Result<Vec<u8>> {
    decode_with_options(input, DecodeOptions::default())
}

/// Decode URL-safe Base64 using the default missing-padding and strict-tail policy.
pub fn decode_url(input: &[u8]) -> Result<Vec<u8>> {
    decode_with_options(
        input,
        DecodeOptions {
            alphabet: Alphabet::UrlSafe,
            ..DecodeOptions::default()
        },
    )
}

/// Decode with explicit variant, padding and trailing-bit policy.
pub fn decode_with_options(input: &[u8], options: DecodeOptions) -> Result<Vec<u8>> {
    let capacity = decoded_capacity(input.len());
    let mut output = Vec::with_capacity(capacity);
    // The decoder initializes exactly the returned prefix; set_len makes only
    // that initialized prefix visible.
    let written = unsafe {
        let buffer = std::slice::from_raw_parts_mut(output.as_mut_ptr(), capacity);
        decode_into(input, options, buffer)?
    };
    unsafe { output.set_len(written) };
    Ok(output)
}

/// Decode into a caller-owned output slice.
///
/// `output` must have at least [`decoded_capacity(input.len())`] bytes.
/// Returns the exact decoded length.  Every input byte is checked against the
/// selected alphabet; no character is discarded.
pub fn decode_into(input: &[u8], options: DecodeOptions, output: &mut [u8]) -> Result<usize> {
    let required_capacity = decoded_capacity(input.len());
    if output.len() < required_capacity {
        return Err(DecodeError::new(ErrorKind::OutputTooSmall, input.len()));
    }

    let map = options.alphabet.decode_map();
    let full_quads = input.len() / 4;

    // Fast path for streams made entirely of data quanta.  A padding byte is
    // reported as InvalidPadding and the complete scalar state-machine path
    // handles canonical terminal padding and all malformed padding shapes.
    match decode_data_quads_fast(input, 0, full_quads, map, output, 0) {
        Ok(written) => {
            let mut out_pos = written;
            let tail_base = full_quads * 4;
            let tail = &input[tail_base..];
            if !tail.is_empty() {
                out_pos += decode_tail(tail, tail_base, options, map, output, out_pos)?;
            }
            Ok(out_pos)
        }
        Err(error) if error.kind == ErrorKind::InvalidPadding => {
            decode_into_scalar(input, options, output)
        }
        Err(error) => Err(error),
    }
}

fn decode_into_scalar(input: &[u8], options: DecodeOptions, output: &mut [u8]) -> Result<usize> {
    let map = options.alphabet.decode_map();
    let full_quads = input.len() / 4;
    let mut out_pos = 0usize;

    for quad_index in 0..full_quads {
        let base = quad_index * 4;
        let quad = &input[base..base + 4];
        let outcome = decode_quad(quad, base, options, map, output, out_pos)?;
        out_pos += outcome.written;

        if outcome.terminal {
            let consumed = base + 4;
            if consumed < input.len() {
                return Err(DecodeError::new(
                    ErrorKind::UnexpectedDataAfterPadding,
                    consumed,
                ));
            }
            return Ok(out_pos);
        }
    }

    let tail_base = full_quads * 4;
    let tail = &input[tail_base..];
    if !tail.is_empty() {
        out_pos += decode_tail(tail, tail_base, options, map, output, out_pos)?;
    }

    Ok(out_pos)
}

/// Unrolled contiguous data-quantum kernel.
///
/// Every input byte is mapped through the alphabet table and checked before a
/// result byte is emitted for that quantum.  The kernel only handles quads
/// without padding; callers route padding through [`decode_quad`].
fn decode_data_quads_fast(
    input: &[u8],
    base: usize,
    quad_count: usize,
    map: &[u8; 256],
    output: &mut [u8],
    out_pos: usize,
) -> Result<usize> {
    unsafe {
        let src = input.as_ptr();
        let dst = output.as_mut_ptr().add(out_pos);
        let mut quad = 0usize;

        while quad + 8 <= quad_count {
            for lane in 0..8usize {
                let quad_index = quad + lane;
                let in_offset = quad_index * 4;
                let out_offset = quad_index * 3;

                let c0 = *src.add(in_offset);
                let c1 = *src.add(in_offset + 1);
                let c2 = *src.add(in_offset + 2);
                let c3 = *src.add(in_offset + 3);

                let v0 = *map.get_unchecked(c0 as usize);
                let v1 = *map.get_unchecked(c1 as usize);
                let v2 = *map.get_unchecked(c2 as usize);
                let v3 = *map.get_unchecked(c3 as usize);

                if v0 == 255 {
                    let kind = if c0 == b'=' {
                        ErrorKind::InvalidPadding
                    } else {
                        ErrorKind::InvalidCharacter
                    };
                    return Err(DecodeError::new(kind, base + in_offset));
                }
                if v1 == 255 {
                    let kind = if c1 == b'=' {
                        ErrorKind::InvalidPadding
                    } else {
                        ErrorKind::InvalidCharacter
                    };
                    return Err(DecodeError::new(kind, base + in_offset + 1));
                }
                if v2 == 255 {
                    let kind = if c2 == b'=' {
                        ErrorKind::InvalidPadding
                    } else {
                        ErrorKind::InvalidCharacter
                    };
                    return Err(DecodeError::new(kind, base + in_offset + 2));
                }
                if v3 == 255 {
                    let kind = if c3 == b'=' {
                        ErrorKind::InvalidPadding
                    } else {
                        ErrorKind::InvalidCharacter
                    };
                    return Err(DecodeError::new(kind, base + in_offset + 3));
                }

                *dst.add(out_offset) = (v0 << 2) | (v1 >> 4);
                *dst.add(out_offset + 1) = ((v1 & 0x0F) << 4) | (v2 >> 2);
                *dst.add(out_offset + 2) = ((v2 & 0x03) << 6) | v3;
            }
            quad += 8;
        }

        while quad < quad_count {
            let in_offset = quad * 4;
            let out_offset = quad * 3;
            let c0 = *src.add(in_offset);
            let c1 = *src.add(in_offset + 1);
            let c2 = *src.add(in_offset + 2);
            let c3 = *src.add(in_offset + 3);
            let v0 = *map.get_unchecked(c0 as usize);
            let v1 = *map.get_unchecked(c1 as usize);
            let v2 = *map.get_unchecked(c2 as usize);
            let v3 = *map.get_unchecked(c3 as usize);

            if v0 == 255 {
                return Err(DecodeError::new(
                    if c0 == b'=' {
                        ErrorKind::InvalidPadding
                    } else {
                        ErrorKind::InvalidCharacter
                    },
                    base + in_offset,
                ));
            }
            if v1 == 255 {
                return Err(DecodeError::new(
                    if c1 == b'=' {
                        ErrorKind::InvalidPadding
                    } else {
                        ErrorKind::InvalidCharacter
                    },
                    base + in_offset + 1,
                ));
            }
            if v2 == 255 {
                return Err(DecodeError::new(
                    if c2 == b'=' {
                        ErrorKind::InvalidPadding
                    } else {
                        ErrorKind::InvalidCharacter
                    },
                    base + in_offset + 2,
                ));
            }
            if v3 == 255 {
                return Err(DecodeError::new(
                    if c3 == b'=' {
                        ErrorKind::InvalidPadding
                    } else {
                        ErrorKind::InvalidCharacter
                    },
                    base + in_offset + 3,
                ));
            }

            *dst.add(out_offset) = (v0 << 2) | (v1 >> 4);
            *dst.add(out_offset + 1) = ((v1 & 0x0F) << 4) | (v2 >> 2);
            *dst.add(out_offset + 2) = ((v2 & 0x03) << 6) | v3;
            quad += 1;
        }
    }

    Ok(quad_count * 3)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct QuadOutcome {
    pub written: usize,
    pub terminal: bool,
}

/// Decode one aligned four-byte quantum.
///
/// Padding is only legal in the final quantum.  This helper itself reports the
/// precise structural position; the caller decides whether a terminal quantum
/// has trailing bytes.
pub(crate) fn decode_quad(
    quad: &[u8],
    base: usize,
    options: DecodeOptions,
    map: &[u8; 256],
    output: &mut [u8],
    out_pos: usize,
) -> Result<QuadOutcome> {
    debug_assert_eq!(quad.len(), 4);

    if quad[3] == b'=' {
        if quad[2] == b'=' {
            // Canonical one-byte tail: `XX==`.
            if quad[0] == b'=' || quad[1] == b'=' {
                let offset = if quad[0] == b'=' { base } else { base + 1 };
                return Err(DecodeError::new(ErrorKind::InvalidPadding, offset));
            }
            let v0 = map[quad[0] as usize];
            let v1 = map[quad[1] as usize];
            if let Some(error) = invalid_data_values(&[quad[0], quad[1]], base, &[v0, v1], map) {
                return Err(error);
            }
            if options.tail == TailPolicy::Strict && (v1 & 0x0F) != 0 {
                return Err(DecodeError::new(ErrorKind::InvalidTrailingBits, base + 1));
            }
            output[out_pos] = (v0 << 2) | (v1 >> 4);
            return Ok(QuadOutcome {
                written: 1,
                terminal: true,
            });
        }

        // Canonical two-byte tail: `XXX=`.
        if quad[0] == b'=' || quad[1] == b'=' || quad[2] == b'=' {
            let offset = if quad[0] == b'=' {
                base
            } else if quad[1] == b'=' {
                base + 1
            } else {
                base + 2
            };
            return Err(DecodeError::new(ErrorKind::InvalidPadding, offset));
        }
        let values = [
            map[quad[0] as usize],
            map[quad[1] as usize],
            map[quad[2] as usize],
        ];
        if let Some(error) = invalid_data_values(&quad[0..3], base, &values, map) {
            return Err(error);
        }
        if options.tail == TailPolicy::Strict && (values[2] & 0x03) != 0 {
            return Err(DecodeError::new(ErrorKind::InvalidTrailingBits, base + 2));
        }
        output[out_pos] = (values[0] << 2) | (values[1] >> 4);
        output[out_pos + 1] = ((values[1] & 0x0F) << 4) | (values[2] >> 2);
        return Ok(QuadOutcome {
            written: 2,
            terminal: true,
        });
    }

    if quad[0] == b'=' || quad[1] == b'=' || quad[2] == b'=' {
        let offset = if quad[0] == b'=' {
            base
        } else if quad[1] == b'=' {
            base + 1
        } else {
            base + 2
        };
        return Err(DecodeError::new(ErrorKind::InvalidPadding, offset));
    }

    let values = [
        map[quad[0] as usize],
        map[quad[1] as usize],
        map[quad[2] as usize],
        map[quad[3] as usize],
    ];
    if let Some(error) = invalid_data_values(quad, base, &values, map) {
        return Err(error);
    }
    output[out_pos] = (values[0] << 2) | (values[1] >> 4);
    output[out_pos + 1] = ((values[1] & 0x0F) << 4) | (values[2] >> 2);
    output[out_pos + 2] = ((values[2] & 0x03) << 6) | values[3];
    Ok(QuadOutcome {
        written: 3,
        terminal: false,
    })
}

#[inline(always)]
fn invalid_data_values(
    bytes: &[u8],
    base: usize,
    values: &[u8],
    _map: &[u8; 256],
) -> Option<DecodeError> {
    for (index, value) in values.iter().enumerate() {
        if *value == 255 {
            let kind = if bytes[index] == b'=' {
                ErrorKind::InvalidPadding
            } else {
                ErrorKind::InvalidCharacter
            };
            return Some(DecodeError::new(kind, base + index));
        }
    }
    None
}

/// Decode the 0–3 byte remainder after complete four-byte quanta.
pub(crate) fn decode_tail(
    tail: &[u8],
    base: usize,
    options: DecodeOptions,
    map: &[u8; 256],
    output: &mut [u8],
    out_pos: usize,
) -> Result<usize> {
    match tail.len() {
        2 => {
            if tail[0] == b'=' || tail[1] == b'=' {
                let offset = if tail[0] == b'=' { base } else { base + 1 };
                return Err(DecodeError::new(ErrorKind::InvalidPadding, offset));
            }
            let v0 = map[tail[0] as usize];
            let v1 = map[tail[1] as usize];
            if v0 == 255 {
                return Err(DecodeError::new(ErrorKind::InvalidCharacter, base));
            }
            if v1 == 255 {
                return Err(DecodeError::new(ErrorKind::InvalidCharacter, base + 1));
            }
            if options.padding == PaddingPolicy::Required {
                return Err(DecodeError::new(ErrorKind::MissingPadding, base + 2));
            }
            if options.tail == TailPolicy::Strict && (v1 & 0x0F) != 0 {
                return Err(DecodeError::new(ErrorKind::InvalidTrailingBits, base + 1));
            }
            output[out_pos] = (v0 << 2) | (v1 >> 4);
            Ok(1)
        }
        3 => {
            if tail[0] == b'=' || tail[1] == b'=' || tail[2] == b'=' {
                let offset = if tail[0] == b'=' {
                    base
                } else if tail[1] == b'=' {
                    base + 1
                } else {
                    base + 2
                };
                return Err(DecodeError::new(ErrorKind::InvalidPadding, offset));
            }
            let v0 = map[tail[0] as usize];
            let v1 = map[tail[1] as usize];
            let v2 = map[tail[2] as usize];
            if v0 == 255 {
                return Err(DecodeError::new(ErrorKind::InvalidCharacter, base));
            }
            if v1 == 255 {
                return Err(DecodeError::new(ErrorKind::InvalidCharacter, base + 1));
            }
            if v2 == 255 {
                return Err(DecodeError::new(ErrorKind::InvalidCharacter, base + 2));
            }
            if options.padding == PaddingPolicy::Required {
                return Err(DecodeError::new(ErrorKind::MissingPadding, base + 3));
            }
            if options.tail == TailPolicy::Strict && (v2 & 0x03) != 0 {
                return Err(DecodeError::new(ErrorKind::InvalidTrailingBits, base + 2));
            }
            output[out_pos] = (v0 << 2) | (v1 >> 4);
            output[out_pos + 1] = ((v1 & 0x0F) << 4) | (v2 >> 2);
            Ok(2)
        }
        1 => {
            if tail[0] == b'=' {
                return Err(DecodeError::new(ErrorKind::InvalidPadding, base));
            }
            if map[tail[0] as usize] == 255 {
                return Err(DecodeError::new(ErrorKind::InvalidCharacter, base));
            }
            Err(DecodeError::new(ErrorKind::TruncatedQuantum, base + 1))
        }
        _ => unreachable!("tail length is modulo four"),
    }
}

/// Compatibility helper for callers that only need the alphabet.
#[must_use]
pub const fn options_for_alphabet(alphabet: Alphabet) -> DecodeOptions {
    DecodeOptions {
        alphabet,
        padding: PaddingPolicy::AllowMissing,
        tail: TailPolicy::Strict,
    }
}
