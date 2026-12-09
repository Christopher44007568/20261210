use crate::codec::IntegerCodec;
use crate::error::CodecError;
use crate::format::FrameHeader;

/// Decode a complete concatenated stream. Every frame must have valid magic,
/// bounds, CRC, kind, varints, count and reconstructed value range.
pub fn decode<C: IntegerCodec>(input: &[u8]) -> Result<Vec<C>, CodecError> {
    let mut output = Vec::new();
    let mut position = 0usize;
    let mut block_index = 0usize;

    while position < input.len() {
        let header = FrameHeader::parse(input, position)?;
        header.check_crc(input)?;
        C::decode_frame(&header, input, &mut output, block_index)?;
        position = header.end();
        block_index += 1;
    }

    Ok(output)
}

/// Sum the declared element counts after validating framing and checksums.
/// The returned value is the exact length produced by [`decode`] for a clean
/// stream.
pub fn original_count(input: &[u8]) -> Result<u64, CodecError> {
    let mut total = 0u64;
    let mut position = 0usize;

    while position < input.len() {
        let header = FrameHeader::parse(input, position)?;
        header.check_crc(input)?;
        total = total
            .checked_add(header.count)
            .ok_or(CodecError::Overflow {
                what: "original count",
            })?;
        position = header.end();
    }

    Ok(total)
}
