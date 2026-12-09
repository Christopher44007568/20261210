use crate::error::CodecError;
use crate::format::ValueKind;
use crate::varint;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct DeltaInfo {
    pub tag: u128,
    pub negative: bool,
    pub magnitude: u64,
    pub signed: i128,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct DeltaStats {
    pub transitions: u64,
    pub duplicates: u64,
    pub increases: u64,
    pub decreases: u64,
    pub max_magnitude: u64,
}

impl DeltaStats {
    #[inline]
    pub fn observe(&mut self, info: DeltaInfo) {
        self.transitions += 1;
        if info.magnitude == 0 {
            self.duplicates += 1;
        } else if info.negative {
            self.decreases += 1;
        } else {
            self.increases += 1;
        }
        self.max_magnitude = self.max_magnitude.max(info.magnitude);
    }

    #[inline]
    pub fn observe_signed(&mut self, delta: i128) {
        self.transitions += 1;
        if delta == 0 {
            self.duplicates += 1;
        } else if delta < 0 {
            self.decreases += 1;
        } else {
            self.increases += 1;
        }
        let magnitude = delta.unsigned_abs() as u64;
        self.max_magnitude = self.max_magnitude.max(magnitude);
    }

    pub fn add(&mut self, other: Self) {
        self.transitions += other.transitions;
        self.duplicates += other.duplicates;
        self.increases += other.increases;
        self.decreases += other.decreases;
        self.max_magnitude = self.max_magnitude.max(other.max_magnitude);
    }
}

fn read_fixed_signed(bytes: &[u8], width: usize, offset: usize) -> Result<i128, CodecError> {
    match width {
        1 => Ok(i8::from_le_bytes(bytes.try_into().unwrap()) as i128),
        2 => Ok(i16::from_le_bytes(bytes.try_into().unwrap()) as i128),
        4 => Ok(i32::from_le_bytes(bytes.try_into().unwrap()) as i128),
        8 => Ok(i64::from_le_bytes(bytes.try_into().unwrap()) as i128),
        9 => {
            let mut extended = [0u8; 16];
            extended[..9].copy_from_slice(bytes);
            if bytes[8] & 0x80 != 0 {
                extended[9..].fill(0xff);
            }
            Ok(i128::from_le_bytes(extended))
        }
        16 => Ok(i128::from_le_bytes(bytes.try_into().unwrap())),
        _ => Err(CodecError::InvalidVarint {
            offset,
            reason: "unsupported fixed delta width",
        }),
    }
}

/// Supported integer element types. Differences are represented as a sign bit
/// plus an unsigned 64-bit magnitude, so the full `i64` endpoint span is exact
/// and no subtraction or reconstruction can wrap.
pub trait IntegerCodec: Copy + std::fmt::Debug + Send + Sync + 'static {
    const KIND: ValueKind;

    fn anchor_word(value: Self) -> u64;
    fn from_anchor_word(word: u64) -> Self;
    fn delta(previous: Self, current: Self) -> DeltaInfo;
    fn signed_delta(previous: Self, current: Self) -> i128;
    fn apply(
        previous: Self,
        tag: u128,
        block_index: usize,
        element_index: usize,
    ) -> Result<Self, CodecError>;
    fn apply_signed(
        previous: Self,
        delta: i128,
        block_index: usize,
        element_index: usize,
    ) -> Result<Self, CodecError>;

    #[inline]
    fn decode_frame(
        header: &crate::format::FrameHeader,
        input: &[u8],
        output: &mut Vec<Self>,
        block_index: usize,
    ) -> Result<usize, CodecError> {
        if header.kind != Self::KIND {
            return Err(CodecError::UnsupportedKind {
                offset: header.offset + 9,
                kind: header.kind as u8,
            });
        }

        output
            .try_reserve(header.count as usize)
            .map_err(|_| CodecError::Allocation {
                count: header.count,
            })?;

        let payload = header.payload(input);
        let mut position = 0usize;
        let mut decoded = 0usize;

        if header.count > 0 {
            let first = Self::from_anchor_word(header.anchor);
            output.push(first);
            decoded = 1;
            let mut previous = first;

            for _ in 0..header.count - 1 {
                let next = match header.encoding {
                    crate::format::PayloadEncoding::Varint => {
                        let tag =
                            varint::read_tagged(payload, &mut position, header.payload_start)?;
                        Self::apply(previous, tag, block_index, decoded)?
                    }
                    crate::format::PayloadEncoding::Fixed { width } => {
                        if position + width > payload.len() {
                            return Err(CodecError::TruncatedVarint {
                                offset: header.payload_start + position,
                            });
                        }
                        let bytes = &payload[position..position + width];
                        position += width;
                        let delta = read_fixed_signed(
                            bytes,
                            width,
                            header.payload_start + position - width,
                        )?;
                        Self::apply_signed(previous, delta, block_index, decoded)?
                    }
                };
                output.push(next);
                previous = next;
                decoded += 1;
            }
        }

        if position != payload.len() {
            return Err(CodecError::PayloadNotConsumed {
                offset: header.payload_start + position,
                leftover: payload.len() - position,
            });
        }

        Ok(decoded)
    }
}

impl IntegerCodec for i64 {
    const KIND: ValueKind = ValueKind::I64;

    #[inline]
    fn anchor_word(value: i64) -> u64 {
        value as u64
    }

    #[inline]
    fn from_anchor_word(word: u64) -> i64 {
        word as i64
    }

    #[inline]
    fn delta(previous: i64, current: i64) -> DeltaInfo {
        let signed = Self::signed_delta(previous, current);
        if signed >= 0 {
            let magnitude = signed as u64;
            let tag = (magnitude as u128) << 1;
            DeltaInfo {
                tag,
                negative: false,
                magnitude,
                signed,
            }
        } else {
            let magnitude = (-signed) as u64;
            let tag = ((magnitude as u128) << 1) | 1;
            DeltaInfo {
                tag,
                negative: true,
                magnitude,
                signed,
            }
        }
    }

    #[inline]
    fn signed_delta(previous: i64, current: i64) -> i128 {
        current as i128 - previous as i128
    }

    #[inline]
    fn apply(
        previous: i64,
        tag: u128,
        block_index: usize,
        element_index: usize,
    ) -> Result<i64, CodecError> {
        let negative = tag & 1 == 1;
        let magnitude = (tag >> 1) as u64;
        let delta = if negative {
            -(magnitude as i128)
        } else {
            magnitude as i128
        };
        let result = previous as i128 + delta;
        i64::try_from(result).map_err(|_| CodecError::ValueOutOfRange {
            block: block_index,
            index: element_index,
        })
    }

    #[inline]
    fn apply_signed(
        previous: i64,
        delta: i128,
        block_index: usize,
        element_index: usize,
    ) -> Result<i64, CodecError> {
        let result = previous as i128 + delta;
        i64::try_from(result).map_err(|_| CodecError::ValueOutOfRange {
            block: block_index,
            index: element_index,
        })
    }
}

impl IntegerCodec for u64 {
    const KIND: ValueKind = ValueKind::U64;

    #[inline]
    fn anchor_word(value: u64) -> u64 {
        value
    }

    #[inline]
    fn from_anchor_word(word: u64) -> u64 {
        word
    }

    #[inline]
    fn delta(previous: u64, current: u64) -> DeltaInfo {
        let signed = Self::signed_delta(previous, current);
        if signed >= 0 {
            let magnitude = signed as u64;
            let tag = (magnitude as u128) << 1;
            DeltaInfo {
                tag,
                negative: false,
                magnitude,
                signed,
            }
        } else {
            let magnitude = (-signed) as u64;
            let tag = ((magnitude as u128) << 1) | 1;
            DeltaInfo {
                tag,
                negative: true,
                magnitude,
                signed,
            }
        }
    }

    #[inline]
    fn signed_delta(previous: u64, current: u64) -> i128 {
        if current >= previous {
            (current - previous) as i128
        } else {
            -((previous - current) as i128)
        }
    }

    #[inline]
    fn apply(
        previous: u64,
        tag: u128,
        block_index: usize,
        element_index: usize,
    ) -> Result<u64, CodecError> {
        let negative = tag & 1 == 1;
        let magnitude = (tag >> 1) as u64;
        let result = if negative {
            previous.checked_sub(magnitude)
        } else {
            previous.checked_add(magnitude)
        };
        result.ok_or(CodecError::ValueOutOfRange {
            block: block_index,
            index: element_index,
        })
    }

    #[inline]
    fn apply_signed(
        previous: u64,
        delta: i128,
        block_index: usize,
        element_index: usize,
    ) -> Result<u64, CodecError> {
        let result = if delta >= 0 {
            u64::try_from(delta)
                .ok()
                .and_then(|magnitude| previous.checked_add(magnitude))
        } else {
            delta
                .checked_neg()
                .and_then(|magnitude| u64::try_from(magnitude).ok())
                .and_then(|magnitude| previous.checked_sub(magnitude))
        };
        result.ok_or(CodecError::ValueOutOfRange {
            block: block_index,
            index: element_index,
        })
    }
}
