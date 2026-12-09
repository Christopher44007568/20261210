/// Base64 alphabet variant.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
#[repr(u8)]
pub enum Alphabet {
    /// RFC 4648 standard alphabet: `A-Z a-z 0-9 + /`.
    #[default]
    Standard = 0,
    /// RFC 4648 URL-safe alphabet: `A-Z a-z 0-9 - _`.
    UrlSafe = 1,
}

impl Alphabet {
    pub const fn from_u8(value: u8) -> Option<Self> {
        match value {
            0 => Some(Self::Standard),
            1 => Some(Self::UrlSafe),
            _ => None,
        }
    }

    pub const fn encode_table(self) -> &'static [u8; 64] {
        match self {
            Self::Standard => &STANDARD_ENCODE_TABLE,
            Self::UrlSafe => &URL_ENCODE_TABLE,
        }
    }

    pub const fn decode_map(self) -> &'static [u8; 256] {
        match self {
            Self::Standard => &STANDARD_DECODE_MAP,
            Self::UrlSafe => &URL_DECODE_MAP,
        }
    }

    pub const fn name(self) -> &'static str {
        match self {
            Self::Standard => "standard",
            Self::UrlSafe => "url",
        }
    }
}

/// Whether a partial final quantum must carry canonical `=` padding.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
#[repr(u8)]
pub enum PaddingPolicy {
    /// Require canonical padding for one- and two-byte final groups.
    Required,
    /// Accept unpadded length-2 and length-3 tails as produced by URL encoders.
    #[default]
    AllowMissing,
}

impl PaddingPolicy {
    pub const fn from_u8(value: u8) -> Option<Self> {
        match value {
            0 => Some(Self::Required),
            1 => Some(Self::AllowMissing),
            _ => None,
        }
    }
}

/// Strictness for unused bits in the final partial quantum.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
#[repr(u8)]
pub enum TailPolicy {
    /// Reject nonzero bits that are not part of the decoded bytes.
    #[default]
    Strict,
    /// Ignore unused tail bits (compatibility with lenient decoders).
    Lenient,
}

impl TailPolicy {
    pub const fn from_u8(value: u8) -> Option<Self> {
        match value {
            0 => Some(Self::Strict),
            1 => Some(Self::Lenient),
            _ => None,
        }
    }
}

/// Complete decode configuration.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct DecodeOptions {
    pub alphabet: Alphabet,
    pub padding: PaddingPolicy,
    pub tail: TailPolicy,
}

impl DecodeOptions {
    pub const fn strict_standard() -> Self {
        Self {
            alphabet: Alphabet::Standard,
            padding: PaddingPolicy::Required,
            tail: TailPolicy::Strict,
        }
    }

    pub const fn strict_url() -> Self {
        Self {
            alphabet: Alphabet::UrlSafe,
            padding: PaddingPolicy::Required,
            tail: TailPolicy::Strict,
        }
    }

    /// URL-safe options that accept canonical missing padding.
    pub const fn url_allow_missing() -> Self {
        Self {
            alphabet: Alphabet::UrlSafe,
            padding: PaddingPolicy::AllowMissing,
            tail: TailPolicy::Strict,
        }
    }
}

const fn build_decode_map(alphabet: &[u8; 64]) -> [u8; 256] {
    let mut map = [255u8; 256];
    let mut index = 0usize;
    while index < 64 {
        map[alphabet[index] as usize] = index as u8;
        index += 1;
    }
    map
}

pub static STANDARD_ENCODE_TABLE: [u8; 64] =
    *b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

pub static URL_ENCODE_TABLE: [u8; 64] =
    *b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

pub static STANDARD_DECODE_MAP: [u8; 256] = build_decode_map(&STANDARD_ENCODE_TABLE);

pub static URL_DECODE_MAP: [u8; 256] = build_decode_map(&URL_ENCODE_TABLE);

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tables_are_bijections() {
        for (alphabet, map) in [
            (Alphabet::Standard, Alphabet::Standard.decode_map()),
            (Alphabet::UrlSafe, Alphabet::UrlSafe.decode_map()),
        ] {
            let table = alphabet.encode_table();
            for (value, &byte) in table.iter().enumerate() {
                assert_eq!(map[byte as usize], value as u8);
            }
            assert_eq!(map[b'=' as usize], 255);
            assert_eq!(map[b'\n' as usize], 255);
            assert_eq!(map[b' ' as usize], 255);
        }
        assert_eq!(STANDARD_DECODE_MAP[b'-' as usize], 255);
        assert_eq!(STANDARD_DECODE_MAP[b'_' as usize], 255);
        assert_eq!(URL_DECODE_MAP[b'+' as usize], 255);
        assert_eq!(URL_DECODE_MAP[b'/' as usize], 255);
    }
}
