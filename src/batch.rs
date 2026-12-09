use crate::codec::IntegerCodec;
use crate::error::CodecError;
use crate::format::{FrameHeader, ValueKind, MAGIC};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BlockStatus {
    Decoded,
    ChecksumFailed,
    UnsupportedKind,
    Malformed,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BlockReport {
    pub index: usize,
    pub offset: usize,
    pub frame_len: usize,
    pub kind: Option<ValueKind>,
    pub declared_count: Option<u64>,
    pub decoded_count: usize,
    pub status: BlockStatus,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BlockFailure {
    pub index: usize,
    pub offset: usize,
    pub error: CodecError,
}

/// Result of fault-isolated batch decoding.
///
/// `values` contains concatenated values from every successfully decoded
/// block in stream order. Failed blocks are recorded in `failures` and their
/// state is never carried into later blocks because every frame is anchored
/// and checksummed independently.
#[derive(Debug)]
pub struct BatchDecode<C> {
    pub values: Vec<C>,
    pub reports: Vec<BlockReport>,
    pub failures: Vec<BlockFailure>,
    pub declared_count: u64,
    pub decoded_count: usize,
}

impl<C> BatchDecode<C> {
    pub fn is_clean(&self) -> bool {
        self.failures.is_empty()
    }

    pub fn failure_count(&self) -> usize {
        self.failures.len()
    }

    pub fn into_values_or_errors(self) -> Result<Vec<C>, Vec<BlockFailure>> {
        if self.failures.is_empty() {
            Ok(self.values)
        } else {
            Err(self.failures)
        }
    }
}

fn find_magic(input: &[u8], from: usize) -> Option<usize> {
    if from >= input.len() {
        return None;
    }
    input[from..]
        .windows(4)
        .position(|window| window == MAGIC.as_slice())
        .map(|relative| from + relative)
}

fn find_verifiable_frame(input: &[u8], from: usize) -> Option<usize> {
    let mut search_from = from;
    while let Some(candidate) = find_magic(input, search_from) {
        if let Ok(header) = FrameHeader::parse(input, candidate) {
            if header.verify_crc(input) {
                return Some(candidate);
            }
        }
        search_from = candidate + 1;
    }
    None
}

fn report_for_header(
    header: &FrameHeader,
    index: usize,
    status: BlockStatus,
    decoded: usize,
) -> BlockReport {
    BlockReport {
        index,
        offset: header.offset,
        frame_len: header.frame_len,
        kind: Some(header.kind),
        declared_count: Some(header.count),
        decoded_count: decoded,
        status,
    }
}

/// Decode all frames while isolating malformed or corrupted blocks.
pub fn decode_batch<C: IntegerCodec>(input: &[u8]) -> BatchDecode<C> {
    let mut result = BatchDecode {
        values: Vec::new(),
        reports: Vec::new(),
        failures: Vec::new(),
        declared_count: 0,
        decoded_count: 0,
    };

    let mut position = 0usize;
    let mut block_index = 0usize;

    while position < input.len() {
        let magic_position = match find_magic(input, position) {
            Some(position) => position,
            None => {
                result.failures.push(BlockFailure {
                    index: block_index,
                    offset: position,
                    error: CodecError::MissingMagic { offset: position },
                });
                break;
            }
        };

        if magic_position != position {
            result.failures.push(BlockFailure {
                index: block_index,
                offset: position,
                error: CodecError::GarbageBetweenBlocks {
                    offset: position,
                    length: magic_position - position,
                },
            });
            block_index += 1;
            position = magic_position;
            continue;
        }

        let header = match FrameHeader::parse(input, position) {
            Ok(header) => header,
            Err(error) => {
                result.reports.push(BlockReport {
                    index: block_index,
                    offset: position,
                    frame_len: 0,
                    kind: None,
                    declared_count: None,
                    decoded_count: 0,
                    status: BlockStatus::Malformed,
                });
                result.failures.push(BlockFailure {
                    index: block_index,
                    offset: position,
                    error,
                });
                block_index += 1;
                match find_verifiable_frame(input, position + 1) {
                    Some(next) => position = next,
                    None => break,
                }
                continue;
            }
        };

        result.declared_count = result.declared_count.saturating_add(header.count);

        if header.kind != C::KIND {
            result.reports.push(report_for_header(
                &header,
                block_index,
                BlockStatus::UnsupportedKind,
                0,
            ));
            result.failures.push(BlockFailure {
                index: block_index,
                offset: header.offset + 9,
                error: CodecError::UnsupportedKind {
                    offset: header.offset + 9,
                    kind: header.kind as u8,
                },
            });
            block_index += 1;
            position = header.end();
            continue;
        }

        if let Err(error) = header.check_crc(input) {
            result.reports.push(report_for_header(
                &header,
                block_index,
                BlockStatus::ChecksumFailed,
                0,
            ));
            result.failures.push(BlockFailure {
                index: block_index,
                offset: header.offset,
                error,
            });
            block_index += 1;
            position = find_verifiable_frame(input, position + 1).unwrap_or_else(|| header.end());
            continue;
        }

        let output_before = result.values.len();
        match C::decode_frame(&header, input, &mut result.values, block_index) {
            Ok(decoded) => {
                result.decoded_count += decoded;
                result.reports.push(report_for_header(
                    &header,
                    block_index,
                    BlockStatus::Decoded,
                    decoded,
                ));
                block_index += 1;
                position = header.end();
            }
            Err(error) => {
                result.values.truncate(output_before);
                result.reports.push(report_for_header(
                    &header,
                    block_index,
                    BlockStatus::Malformed,
                    0,
                ));
                result.failures.push(BlockFailure {
                    index: block_index,
                    offset: header.offset,
                    error,
                });
                block_index += 1;
                position =
                    find_verifiable_frame(input, position + 1).unwrap_or_else(|| header.end());
            }
        }
    }

    result
}
