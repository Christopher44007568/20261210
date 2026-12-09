use std::marker::PhantomData;

use crate::codec::{DeltaStats, IntegerCodec};
use crate::crc::crc32;
use crate::error::CodecError;
use crate::format::{PayloadEncoding, HEADER_LEN, MAGIC, MIN_FRAME_LEN};
use crate::varint;

/// Default number of elements per independently checksummed block.
pub const DEFAULT_BLOCK_ELEMENTS: usize = 1 << 20;

/// Payload encoding policy for multi-block encoding.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum EncodingMode {
    /// Choose the narrowest fixed signed width that covers the encoded deltas.
    ///
    /// This is the high-throughput path: deltas are written as native
    /// little-endian integers and never wrap. Chunked encoding scans all
    /// chunks first and uses one selected width for the resulting frames.
    #[default]
    Fast,
    /// Use canonical signed-magnitude LEB128 deltas for compact output.
    Varint,
}

#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct EncodeStats {
    pub element_count: u64,
    pub block_count: u64,
    pub encoded_bytes: u64,
    pub transitions: u64,
    pub duplicates: u64,
    pub increases: u64,
    pub decreases: u64,
    pub max_delta_magnitude: u64,
}

#[derive(Debug)]
pub struct Encoded<C> {
    pub bytes: Vec<u8>,
    pub stats: EncodeStats,
    pub _marker: PhantomData<C>,
}

impl EncodeStats {
    fn add_delta_stats(&mut self, stats: DeltaStats) {
        self.transitions += stats.transitions;
        self.duplicates += stats.duplicates;
        self.increases += stats.increases;
        self.decreases += stats.decreases;
        self.max_delta_magnitude = self.max_delta_magnitude.max(stats.max_magnitude);
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct ChunkPlan {
    frame_len: usize,
    stats: DeltaStats,
    wire: PayloadEncoding,
}

fn fixed_width_for_delta(delta: i128) -> usize {
    if (-128..=127).contains(&delta) {
        1
    } else if (-32_768..=32_767).contains(&delta) {
        2
    } else if (-2_147_483_648..=2_147_483_647).contains(&delta) {
        4
    } else if (i64::MIN as i128..=i64::MAX as i128).contains(&delta) {
        8
    } else if (-(1i128 << 71)..=(1i128 << 71) - 1).contains(&delta) {
        9
    } else {
        16
    }
}

fn plan_chunk<C: IntegerCodec>(values: &[C], mode: EncodingMode) -> Result<ChunkPlan, CodecError> {
    let mut varint_payload_len = 0usize;
    let mut fixed_width = 1usize;
    let mut stats = DeltaStats::default();

    for pair in values.windows(2) {
        let info = C::delta(pair[0], pair[1]);
        varint_payload_len = varint_payload_len
            .checked_add(varint::encoded_len(info.tag))
            .ok_or(CodecError::Overflow {
                what: "payload length",
            })?;
        fixed_width = fixed_width.max(fixed_width_for_delta(info.signed));
        stats.observe(info);
    }

    let wire = match mode {
        EncodingMode::Varint => PayloadEncoding::Varint,
        EncodingMode::Fast => PayloadEncoding::Fixed { width: fixed_width },
    };

    let delta_count = values.len().saturating_sub(1);
    let payload_len = match wire {
        PayloadEncoding::Varint => varint_payload_len,
        PayloadEncoding::Fixed { width } => {
            delta_count.checked_mul(width).ok_or(CodecError::Overflow {
                what: "fixed payload length",
            })?
        }
    };

    let frame_len = HEADER_LEN + crate::format::CRC_LEN + payload_len;
    if frame_len > u32::MAX as usize {
        return Err(CodecError::FrameTooLarge {
            offset: 0,
            frame_len,
        });
    }

    Ok(ChunkPlan {
        frame_len,
        stats,
        wire,
    })
}

#[inline]
fn write_fixed_signed(delta: i128, width: usize, output: &mut Vec<u8>) {
    match width {
        1 => output.extend_from_slice(&(delta as i8).to_le_bytes()),
        2 => output.extend_from_slice(&(delta as i16).to_le_bytes()),
        4 => output.extend_from_slice(&(delta as i32).to_le_bytes()),
        8 => output.extend_from_slice(&(delta as i64).to_le_bytes()),
        9 => output.extend_from_slice(&delta.to_le_bytes()[..9]),
        16 => output.extend_from_slice(&delta.to_le_bytes()),
        _ => unreachable!("fixed delta width was validated during planning"),
    }
}

/// Write one self-contained frame using the supplied wire encoding.
pub fn write_frame_with_encoding<C: IntegerCodec>(
    values: &[C],
    output: &mut Vec<u8>,
    wire: PayloadEncoding,
) -> Result<(), CodecError> {
    let start = output.len();

    output.extend_from_slice(MAGIC);
    output.extend_from_slice(&0u32.to_le_bytes());
    output.push(wire.flags());
    output.push(C::KIND as u8);
    output.extend_from_slice(&(values.len() as u64).to_le_bytes());

    let anchor = values.first().copied().map(C::anchor_word).unwrap_or(0);
    output.extend_from_slice(&anchor.to_le_bytes());

    match wire {
        PayloadEncoding::Varint => {
            for pair in values.windows(2) {
                let info = C::delta(pair[0], pair[1]);
                varint::encode(info.tag, output);
            }
        }
        PayloadEncoding::Fixed { width } => {
            for pair in values.windows(2) {
                let delta = C::signed_delta(pair[0], pair[1]);
                write_fixed_signed(delta, width, output);
            }
        }
    }

    let payload_end = output.len();
    let frame_len = (payload_end - start) + crate::format::CRC_LEN;
    if frame_len > u32::MAX as usize {
        return Err(CodecError::FrameTooLarge {
            offset: start,
            frame_len,
        });
    }

    output[start + 4..start + 8].copy_from_slice(&(frame_len as u32).to_le_bytes());
    let crc = crc32(&output[start..payload_end]);
    output.extend_from_slice(&crc.to_le_bytes());

    debug_assert_eq!(output.len() - start, frame_len);
    Ok(())
}

/// Write one frame using canonical compact varint deltas.
pub fn write_frame<C: IntegerCodec>(values: &[C], output: &mut Vec<u8>) -> Result<(), CodecError> {
    write_frame_with_encoding(values, output, PayloadEncoding::Varint)
}

/// Encode exactly one compact varint block/frame. Empty slices produce a valid empty block.
pub fn encode_block<C: IntegerCodec>(values: &[C]) -> Result<Vec<u8>, CodecError> {
    encode_block_with_mode(values, EncodingMode::Varint)
}

/// Encode exactly one block using the requested encoding policy.
pub fn encode_block_with_mode<C: IntegerCodec>(
    values: &[C],
    mode: EncodingMode,
) -> Result<Vec<u8>, CodecError> {
    let plan = plan_chunk::<C>(values, mode)?;
    let mut output = Vec::with_capacity(plan.frame_len);
    write_frame_with_encoding::<C>(values, &mut output, plan.wire)?;
    debug_assert_eq!(output.len(), plan.frame_len);
    Ok(output)
}

/// Encode each supplied slice as one independent compact varint frame and concatenate them.
pub fn encode_blocks<C: IntegerCodec>(blocks: &[&[C]]) -> Result<Vec<u8>, CodecError> {
    let mut total_len = 0usize;
    for block in blocks {
        let plan = plan_chunk::<C>(block, EncodingMode::Varint)?;
        total_len = total_len
            .checked_add(plan.frame_len)
            .ok_or(CodecError::Overflow {
                what: "encoded length",
            })?;
    }

    let mut output = Vec::with_capacity(total_len);
    for block in blocks {
        write_frame::<C>(block, &mut output)?;
    }
    debug_assert_eq!(output.len(), total_len);
    Ok(output)
}

/// Split a sequence into fixed-size independent blocks and encode all frames
/// with the high-throughput adaptive fixed-width policy.
pub fn encode_chunked_with_stats<C: IntegerCodec>(
    values: &[C],
    block_size: usize,
) -> Result<Encoded<C>, CodecError> {
    encode_chunked_with_stats_mode(values, block_size, EncodingMode::Fast)
}

/// Split a sequence into blocks and use the supplied encoding policy.
pub fn encode_chunked_with_stats_mode<C: IntegerCodec>(
    values: &[C],
    block_size: usize,
    mode: EncodingMode,
) -> Result<Encoded<C>, CodecError> {
    if block_size == 0 {
        return Err(CodecError::InvalidBlockSize { block_size });
    }

    if values.is_empty() {
        let mut bytes = Vec::new();
        write_frame_with_encoding::<C>(values, &mut bytes, PayloadEncoding::Varint)?;
        let stats = EncodeStats {
            element_count: 0,
            block_count: 1,
            encoded_bytes: bytes.len() as u64,
            ..EncodeStats::default()
        };
        return Ok(Encoded {
            bytes,
            stats,
            _marker: PhantomData,
        });
    }

    let mut total_len = 0usize;
    let mut stats = EncodeStats {
        element_count: values.len() as u64,
        ..EncodeStats::default()
    };

    let bytes = match mode {
        EncodingMode::Fast => {
            let mut fixed_width = 1usize;
            for chunk in values.chunks(block_size) {
                stats.block_count += 1;
                let mut chunk_stats = DeltaStats::default();
                for pair in chunk.windows(2) {
                    let delta = C::signed_delta(pair[0], pair[1]);
                    chunk_stats.observe_signed(delta);
                    fixed_width = fixed_width.max(fixed_width_for_delta(delta));
                }
                stats.add_delta_stats(chunk_stats);
            }

            let block_count = stats.block_count as usize;
            let delta_element_count = values.len() - block_count;
            let payload_len =
                delta_element_count
                    .checked_mul(fixed_width)
                    .ok_or(CodecError::Overflow {
                        what: "fixed payload length",
                    })?;
            total_len = block_count
                .checked_mul(MIN_FRAME_LEN)
                .and_then(|headers| headers.checked_add(payload_len))
                .ok_or(CodecError::Overflow {
                    what: "encoded length",
                })?;

            let wire = PayloadEncoding::Fixed { width: fixed_width };
            let mut output = Vec::with_capacity(total_len);
            for chunk in values.chunks(block_size) {
                write_frame_with_encoding::<C>(chunk, &mut output, wire)?;
            }
            output
        }
        EncodingMode::Varint => {
            for chunk in values.chunks(block_size) {
                let plan = plan_chunk::<C>(chunk, EncodingMode::Varint)?;
                total_len = total_len
                    .checked_add(plan.frame_len)
                    .ok_or(CodecError::Overflow {
                        what: "encoded length",
                    })?;

                stats.block_count += 1;
                stats.add_delta_stats(plan.stats);
            }

            let mut output = Vec::with_capacity(total_len);
            for chunk in values.chunks(block_size) {
                write_frame::<C>(chunk, &mut output)?;
            }
            output
        }
    };

    debug_assert_eq!(bytes.len(), total_len);
    stats.encoded_bytes = bytes.len() as u64;

    Ok(Encoded {
        bytes,
        stats,
        _marker: PhantomData,
    })
}

pub fn encode_chunked<C: IntegerCodec>(
    values: &[C],
    block_size: usize,
) -> Result<Vec<u8>, CodecError> {
    Ok(encode_chunked_with_stats::<C>(values, block_size)?.bytes)
}

/// Encode a complete sequence using the default block granularity and Fast policy.
pub fn encode<C: IntegerCodec>(values: &[C]) -> Result<Vec<u8>, CodecError> {
    encode_chunked::<C>(values, DEFAULT_BLOCK_ELEMENTS)
}
