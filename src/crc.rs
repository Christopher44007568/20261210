const CRC32C_POLYNOMIAL_REFLECTED: u32 = 0x82F6_3B78;

const CRC_TABLE: [u32; 256] = {
    let mut table = [0u32; 256];
    let mut index = 0;
    while index < 256 {
        let mut crc = index as u32;
        let mut bit = 0;
        while bit < 8 {
            crc = if crc & 1 != 0 {
                CRC32C_POLYNOMIAL_REFLECTED ^ (crc >> 1)
            } else {
                crc >> 1
            };
            bit += 1;
        }
        table[index] = crc;
        index += 1;
    }
    table
};

#[cfg(target_arch = "x86_64")]
#[target_feature(enable = "sse4.2")]
unsafe fn crc32c_hardware(data: &[u8]) -> u32 {
    use std::arch::x86_64::{_mm_crc32_u64, _mm_crc32_u8};

    let mut crc = u32::MAX as u64;
    let mut position = 0;

    while position + 8 <= data.len() {
        let chunk = u64::from_le_bytes(data[position..position + 8].try_into().unwrap());
        crc = _mm_crc32_u64(crc, chunk);
        position += 8;
    }

    while position < data.len() {
        crc = _mm_crc32_u8(crc as u32, data[position]) as u64;
        position += 1;
    }

    (crc as u32) ^ u32::MAX
}

fn crc32c_table(data: &[u8]) -> u32 {
    let mut crc = u32::MAX;
    for &byte in data {
        let index = ((crc ^ byte as u32) & 0xff) as usize;
        crc = (crc >> 8) ^ CRC_TABLE[index];
    }
    crc ^ u32::MAX
}

/// CRC-32C (Castagnoli), using SSE4.2 when available and a portable table otherwise.
#[inline]
pub fn crc32(data: &[u8]) -> u32 {
    #[cfg(target_arch = "x86_64")]
    {
        if std::is_x86_feature_detected!("sse4.2") {
            return unsafe { crc32c_hardware(data) };
        }
    }
    crc32c_table(data)
}

#[cfg(test)]
mod tests {
    use super::crc32;

    #[test]
    fn known_crc32c_vector() {
        assert_eq!(crc32(b"123456789"), 0xE306_9283);
    }

    #[test]
    fn hardware_and_table_match() {
        let data: Vec<u8> = (0..4097u32).map(|value| (value & 0xff) as u8).collect();
        let table = super::crc32c_table(&data);
        assert_eq!(crc32(&data), table);
    }
}
