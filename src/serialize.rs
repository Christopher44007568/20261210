use std::fs::File;
use std::io::{Cursor, Read, Write};
use std::path::Path;

use crate::bitmap::{Bitmap, Chunk};
use crate::block::{Container, BLOCK_WORDS};
use crate::error::{Error, Result};

pub const MAGIC: &[u8; 4] = b"BBM1";
pub const FORMAT_VERSION: u16 = 1;

const KIND_ARRAY: u8 = 1;
const KIND_BITS: u8 = 2;

const CRC_TABLE: [u32; 256] = make_crc_table();

const fn make_crc_table() -> [u32; 256] {
    let mut table = [0u32; 256];
    let mut index = 0;
    while index < 256 {
        let mut value = index as u32;
        let mut bit = 0;
        while bit < 8 {
            if value & 1 != 0 {
                value = 0xedb8_8320 ^ (value >> 1);
            } else {
                value >>= 1;
            }
            bit += 1;
        }
        table[index] = value;
        index += 1;
    }
    table
}

pub fn crc32(data: &[u8]) -> u32 {
    let mut crc = 0xffff_ffffu32;
    for byte in data {
        let table_index = ((crc ^ u32::from(*byte)) & 0xff) as usize;
        crc = CRC_TABLE[table_index] ^ (crc >> 8);
    }
    crc ^ 0xffff_ffff
}

pub fn encoded_len(bitmap: &Bitmap) -> usize {
    let mut length = MAGIC.len()
        + std::mem::size_of::<u16>()
        + std::mem::size_of::<u16>()
        + std::mem::size_of::<u64>()
        + std::mem::size_of::<u64>()
        + std::mem::size_of::<u32>();

    for chunk in &bitmap.chunks {
        length +=
            std::mem::size_of::<u64>() + std::mem::size_of::<u8>() + std::mem::size_of::<u32>();
        match &chunk.container {
            Container::Array(values) => length += values.len() * std::mem::size_of::<u16>(),
            Container::Bits(_) => length += BLOCK_WORDS * std::mem::size_of::<u64>(),
        }
    }
    length
}

pub fn encode(bitmap: &Bitmap) -> Vec<u8> {
    let mut output = Vec::with_capacity(encoded_len(bitmap));
    output.extend_from_slice(MAGIC);
    output.extend_from_slice(&FORMAT_VERSION.to_le_bytes());
    output.extend_from_slice(&0u16.to_le_bytes());
    output.extend_from_slice(&bitmap.count.to_le_bytes());
    output.extend_from_slice(&(bitmap.chunks.len() as u64).to_le_bytes());

    for chunk in &bitmap.chunks {
        output.extend_from_slice(&chunk.key.to_le_bytes());
        match &chunk.container {
            Container::Array(values) => {
                output.push(KIND_ARRAY);
                output.extend_from_slice(&(values.len() as u32).to_le_bytes());
                for value in values {
                    output.extend_from_slice(&value.to_le_bytes());
                }
            }
            Container::Bits(words) => {
                output.push(KIND_BITS);
                output.extend_from_slice(&(BLOCK_WORDS as u32).to_le_bytes());
                for word in words.iter() {
                    output.extend_from_slice(&word.to_le_bytes());
                }
            }
        }
    }

    let checksum = crc32(&output);
    output.extend_from_slice(&checksum.to_le_bytes());
    output
}

pub fn decode(bytes: &[u8]) -> Result<Bitmap> {
    if bytes.len() < 28 {
        return Err(Error::Format(
            "input is shorter than the fixed header".into(),
        ));
    }

    let checksum_offset = bytes.len() - 4;
    let payload = &bytes[..checksum_offset];
    let stored_checksum = u32::from_le_bytes([
        bytes[checksum_offset],
        bytes[checksum_offset + 1],
        bytes[checksum_offset + 2],
        bytes[checksum_offset + 3],
    ]);
    let actual_checksum = crc32(payload);
    if stored_checksum != actual_checksum {
        return Err(Error::Checksum {
            expected: stored_checksum,
            actual: actual_checksum,
        });
    }

    let mut cursor = Cursor::new(payload);
    let magic = read_bytes::<4>(&mut cursor)?;
    if &magic != MAGIC {
        return Err(Error::Format("bad magic".into()));
    }
    let version = read_u16(&mut cursor)?;
    if version != FORMAT_VERSION {
        return Err(Error::Format(format!(
            "unsupported format version {version}"
        )));
    }
    let _flags = read_u16(&mut cursor)?;
    let declared_count = read_u64(&mut cursor)?;
    let chunk_count = read_u64(&mut cursor)? as usize;
    if chunk_count > payload.len() {
        return Err(Error::Format("chunk count exceeds available bytes".into()));
    }

    let mut chunks = Vec::with_capacity(chunk_count);
    for _ in 0..chunk_count {
        let key = read_u64(&mut cursor)?;
        let kind = read_u8(&mut cursor)?;
        let container = match kind {
            KIND_ARRAY => {
                let value_count = read_u32(&mut cursor)? as usize;
                if value_count > u16::MAX as usize + 1 {
                    return Err(Error::Format(
                        "array container exceeds 65536 entries".into(),
                    ));
                }
                let mut values = Vec::with_capacity(value_count);
                for _ in 0..value_count {
                    values.push(read_u16(&mut cursor)?);
                }
                Container::Array(values)
            }
            KIND_BITS => {
                let word_count = read_u32(&mut cursor)? as usize;
                if word_count != BLOCK_WORDS {
                    return Err(Error::Format(format!(
                        "bitset word count is {word_count}, expected {BLOCK_WORDS}"
                    )));
                }
                let mut words = Box::new([0u64; BLOCK_WORDS]);
                for word in words.iter_mut() {
                    *word = read_u64(&mut cursor)?;
                }
                Container::Bits(words)
            }
            other => {
                return Err(Error::Format(format!("unknown container kind {other}")));
            }
        };
        chunks.push(Chunk { key, container });
    }

    if cursor.position() != payload.len() as u64 {
        return Err(Error::Format("trailing bytes after declared chunks".into()));
    }

    let bitmap = Bitmap::from_chunks(chunks)?;
    if bitmap.len() != declared_count {
        return Err(Error::Format(format!(
            "declared count {declared_count} does not match decoded count {}",
            bitmap.len()
        )));
    }
    Ok(bitmap)
}

pub fn write_to<W: Write>(bitmap: &Bitmap, writer: &mut W) -> Result<()> {
    writer.write_all(&encode(bitmap))?;
    Ok(())
}

pub fn read_from<R: Read>(reader: &mut R) -> Result<Bitmap> {
    let mut bytes = Vec::new();
    reader.read_to_end(&mut bytes)?;
    decode(&bytes)
}

impl Bitmap {
    pub fn encode(&self) -> Vec<u8> {
        crate::serialize::encode(self)
    }

    pub fn decode(bytes: &[u8]) -> Result<Bitmap> {
        crate::serialize::decode(bytes)
    }

    pub fn write_to<W: Write>(&self, writer: &mut W) -> Result<()> {
        crate::serialize::write_to(self, writer)
    }

    pub fn read_from<R: Read>(reader: &mut R) -> Result<Bitmap> {
        crate::serialize::read_from(reader)
    }

    pub fn save<P: AsRef<Path>>(&self, path: P) -> Result<()> {
        let path = path.as_ref();
        let bytes = self.encode();
        if let Some(parent) = path.parent() {
            if !parent.as_os_str().is_empty() {
                std::fs::create_dir_all(parent)?;
            }
        }
        let file_name = path
            .file_name()
            .map(|name| name.to_string_lossy().into_owned())
            .unwrap_or_else(|| "bitmap".to_owned());
        let temporary = path.with_file_name(format!(".{file_name}.{}.tmp", std::process::id()));

        let write_result = (|| -> Result<()> {
            let mut file = File::create(&temporary)?;
            file.write_all(&bytes)?;
            file.sync_all()?;
            Ok(())
        })();
        if let Err(error) = write_result {
            let _ = std::fs::remove_file(&temporary);
            return Err(error);
        }
        std::fs::rename(&temporary, path)?;
        Ok(())
    }

    pub fn load<P: AsRef<Path>>(path: P) -> Result<Bitmap> {
        let bytes = std::fs::read(path)?;
        decode(&bytes)
    }
}

fn read_bytes<const N: usize>(cursor: &mut Cursor<&[u8]>) -> Result<[u8; N]> {
    let mut buffer = [0u8; N];
    cursor.read_exact(&mut buffer).map_err(|error| {
        if error.kind() == std::io::ErrorKind::UnexpectedEof {
            Error::Format("truncated bitmap stream".into())
        } else {
            Error::Io(error.to_string())
        }
    })?;
    Ok(buffer)
}

fn read_u8(cursor: &mut Cursor<&[u8]>) -> Result<u8> {
    Ok(read_bytes::<1>(cursor)?[0])
}

fn read_u16(cursor: &mut Cursor<&[u8]>) -> Result<u16> {
    Ok(u16::from_le_bytes(read_bytes::<2>(cursor)?))
}

fn read_u32(cursor: &mut Cursor<&[u8]>) -> Result<u32> {
    Ok(u32::from_le_bytes(read_bytes::<4>(cursor)?))
}

fn read_u64(cursor: &mut Cursor<&[u8]>) -> Result<u64> {
    Ok(u64::from_le_bytes(read_bytes::<8>(cursor)?))
}
