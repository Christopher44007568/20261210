use crate::error::CodecError;

#[inline]
pub fn encoded_len(value: u128) -> usize {
    if value == 0 {
        return 1;
    }
    let bit_length = u128::BITS - value.leading_zeros();
    ((bit_length as usize) + 6) / 7
}

#[inline]
pub fn encode(value: u128, output: &mut Vec<u8>) {
    let mut remaining = value;
    if remaining < 0x80 {
        output.push(remaining as u8);
        return;
    }
    while remaining >= 0x80 {
        output.push((remaining as u8) | 0x80);
        remaining >>= 7;
    }
    output.push(remaining as u8);
}

#[inline]
pub fn read_tagged(
    payload: &[u8],
    position: &mut usize,
    base_offset: usize,
) -> Result<u128, CodecError> {
    let mut value = 0u128;
    let mut shift = 0u32;

    for byte_index in 0..10 {
        if *position >= payload.len() {
            return Err(CodecError::TruncatedVarint {
                offset: base_offset + *position,
            });
        }

        let byte = payload[*position];
        *position += 1;
        value |= ((byte & 0x7f) as u128) << shift;

        if byte & 0x80 == 0 {
            if byte_index == 9 && byte & 0x7c != 0 {
                return Err(CodecError::InvalidVarint {
                    offset: base_offset + *position - 1,
                    reason: "signed delta tag exceeds 65 bits",
                });
            }
            return Ok(value);
        }

        shift += 7;
        if byte_index == 9 {
            return Err(CodecError::InvalidVarint {
                offset: base_offset + *position - 1,
                reason: "varint is longer than ten bytes",
            });
        }
    }

    unreachable!("the loop above always returns")
}
