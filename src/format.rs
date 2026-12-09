use crate::crc::crc32;
use crate::error::CodecError;

pub const MAGIC: &[u8; 4] = b"IDB1";
pub const HEADER_LEN: usize = 26;
pub const CRC_LEN: usize = 4;
pub const MIN_FRAME_LEN: usize = HEADER_LEN + CRC_LEN;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ValueKind {
    I64 = 0,
    U64 = 1,
}

impl ValueKind {
    pub fn from_u8(value: u8) -> Option<Self> {
        match value {
            0 => Some(Self::I64),
            1 => Some(Self::U64),
            _ => None,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PayloadEncoding {
    /// Canonical signed-magnitude LEB128 tagged deltas.
    Varint,
    /// Signed two's-complement deltas with a width of 1, 2, 4, 8, 9 or 16 bytes.
    Fixed { width: usize },
}

impl PayloadEncoding {
    pub fn flags(self) -> u8 {
        match self {
            Self::Varint => 0,
            Self::Fixed { width } => {
                let code = match width {
                    1 => 1u8,
                    2 => 2,
                    4 => 3,
                    8 => 4,
                    9 => 6,
                    16 => 5,
                    _ => unreachable!("fixed delta widths are restricted"),
                };
                1 | (code << 1)
            }
        }
    }

    pub fn from_flags(flags: u8) -> Option<Self> {
        if flags & 0x01 == 0 {
            return if flags == 0 { Some(Self::Varint) } else { None };
        }

        let code = (flags >> 1) & 0x0f;
        let width = match code {
            1 => 1,
            2 => 2,
            3 => 4,
            4 => 8,
            5 => 16,
            6 => 9,
            _ => return None,
        };

        if flags & 0xe0 != 0 {
            return None;
        }
        Some(Self::Fixed { width })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FrameHeader {
    pub offset: usize,
    pub frame_len: usize,
    pub kind: ValueKind,
    pub count: u64,
    pub anchor: u64,
    pub encoding: PayloadEncoding,
    pub payload_start: usize,
    pub crc_offset: usize,
    pub stored_crc: u32,
}

impl FrameHeader {
    pub fn parse(input: &[u8], offset: usize) -> Result<Self, CodecError> {
        if input.len() < offset + 4 {
            return Err(CodecError::TruncatedHeader {
                offset,
                needed: 4,
                available: input.len().saturating_sub(offset),
            });
        }

        let mut found_magic = [0u8; 4];
        found_magic.copy_from_slice(&input[offset..offset + 4]);
        if &found_magic != MAGIC {
            return Err(CodecError::BadMagic {
                offset,
                found: found_magic,
            });
        }

        if input.len() < offset + 8 {
            return Err(CodecError::TruncatedHeader {
                offset,
                needed: 8,
                available: input.len() - offset,
            });
        }

        let length_bytes: [u8; 4] = input[offset + 4..offset + 8].try_into().unwrap();
        let frame_len = u32::from_le_bytes(length_bytes) as usize;
        if frame_len < MIN_FRAME_LEN {
            return Err(CodecError::InvalidFrameLength {
                offset,
                length: frame_len as u32,
            });
        }

        let end = offset
            .checked_add(frame_len)
            .ok_or(CodecError::Overflow { what: "frame end" })?;
        if end > input.len() {
            return Err(CodecError::FrameBeyondInput {
                offset,
                end,
                input_len: input.len(),
            });
        }

        let flags = input[offset + 8];
        let encoding = PayloadEncoding::from_flags(flags)
            .ok_or(CodecError::UnsupportedFlags { offset, flags })?;

        let kind_byte = input[offset + 9];
        let kind = ValueKind::from_u8(kind_byte).ok_or(CodecError::UnsupportedKind {
            offset,
            kind: kind_byte,
        })?;

        let count_bytes: [u8; 8] = input[offset + 10..offset + 18].try_into().unwrap();
        let count = u64::from_le_bytes(count_bytes);
        let anchor_bytes: [u8; 8] = input[offset + 18..offset + 26].try_into().unwrap();
        let anchor = u64::from_le_bytes(anchor_bytes);

        let payload_start = offset + HEADER_LEN;
        let crc_offset = end - CRC_LEN;
        let stored_crc_bytes: [u8; 4] = input[crc_offset..end].try_into().unwrap();
        let stored_crc = u32::from_le_bytes(stored_crc_bytes);
        let payload_len = crc_offset - payload_start;
        let delta_count = count.saturating_sub(1);
        if (payload_len as u64) < delta_count {
            return Err(CodecError::CountPayloadMismatch {
                offset,
                count,
                payload_len,
            });
        }

        Ok(Self {
            offset,
            frame_len,
            kind,
            count,
            anchor,
            encoding,
            payload_start,
            crc_offset,
            stored_crc,
        })
    }

    #[inline]
    pub fn end(&self) -> usize {
        self.offset + self.frame_len
    }

    #[inline]
    pub fn payload<'a>(&self, input: &'a [u8]) -> &'a [u8] {
        &input[self.payload_start..self.crc_offset]
    }

    pub fn verify_crc(&self, input: &[u8]) -> bool {
        crc32(&input[self.offset..self.crc_offset]) == self.stored_crc
    }

    pub fn check_crc(&self, input: &[u8]) -> Result<(), CodecError> {
        let actual = crc32(&input[self.offset..self.crc_offset]);
        if actual == self.stored_crc {
            Ok(())
        } else {
            Err(CodecError::ChecksumMismatch {
                offset: self.offset,
                expected: self.stored_crc,
                actual,
            })
        }
    }
}
