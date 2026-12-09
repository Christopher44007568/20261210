/* Native acceleration for the pure-Python Avro reader.
 *
 * Built as a plain shared object and loaded through ctypes, so no CPython
 * development headers are required.  Every routine works on raw byte spans
 * and returns the number of bytes consumed; a negative return value signals
 * that the span ends in the middle of an encoded value.
 */

#include <stddef.h>
#include <stdint.h>
#include <string.h>

#if defined(_MSC_VER)
#define AVRO_EXPORT __declspec(dllexport)
#else
#define AVRO_EXPORT __attribute__((visibility("default")))
#endif

/* Decode one Avro zig-zag varint.  Returns bytes consumed, or -1 if short. */
AVRO_EXPORT int avro_read_long(const uint8_t *buf, size_t len, int64_t *out) {
    uint64_t raw = 0;
    unsigned shift = 0;
    size_t pos = 0;
    while (pos < 10) {
        if (pos >= len) {
            return -1;
        }
        uint8_t byte = buf[pos++];
        raw |= (uint64_t)(byte & 0x7F) << shift;
        if ((byte & 0x80) == 0) {
            *out = (int64_t)((raw >> 1) ^ (~(raw & 1) + 1));
            return (int)pos;
        }
        shift += 7;
    }
    return -2;
}

/* Decode a run of varints into a preallocated int64 array. */
AVRO_EXPORT int avro_read_longs(
    const uint8_t *buf, size_t len, int64_t *out, size_t count, size_t *used
) {
    size_t pos = 0;
    for (size_t i = 0; i < count; ++i) {
        int64_t value;
        int step = avro_read_long(buf + pos, len - pos, &value);
        if (step < 0) {
            *used = pos;
            return step;
        }
        pos += (size_t)step;
        out[i] = value;
    }
    *used = pos;
    return 0;
}

/* Locate the 16-byte sync marker at or after start; returns absolute index
 * of the marker, or -1 if not present within the span. */
AVRO_EXPORT long avro_find_sync(
    const uint8_t *buf, size_t len, const uint8_t sync[16], size_t start
) {
    if (len < 16 || start > len - 16) {
        return -1;
    }
    const uint8_t *first = memchr(buf + start, sync[0], len - start - 15);
    while (first != NULL) {
        const uint8_t *candidate = first;
        if (memcmp(candidate, sync, 16) == 0) {
            return (long)(candidate - buf);
        }
        size_t offset = (size_t)(candidate - buf) + 1;
        if (offset > len - 16) {
            break;
        }
        first = memchr(buf + offset, sync[0], len - offset - 15);
    }
    return -1;
}

/* Validate that a block payload of `size` bytes decodes exactly `count`
 * records for a flat, fixed-layout schema.  The schema is described by a
 * column-type byte array (0=long,1=double,2=float,3=boolean,4=bytes,
 * 5=string).  Returns bytes consumed (== size) on success, negative on error
 * or shortage.  Output offsets/values are returned through caller arrays for
 * the scalar columns; variable columns are counted but not materialized here.
 */
AVRO_EXPORT int avro_scan_flat(
    const uint8_t *buf,
    size_t len,
    const uint8_t *columns,
    size_t column_count,
    size_t record_count,
    size_t *ends
) {
    size_t pos = 0;
    for (size_t rec = 0; rec < record_count; ++rec) {
        for (size_t col = 0; col < column_count; ++col) {
            uint8_t kind = columns[col];
            if (kind <= 0 || kind == 3) {
                if (pos >= len) {
                    return -1;
                }
                pos += 1;
            } else if (kind == 1) {
                if (pos + 8 > len) {
                    return -1;
                }
                pos += 8;
            } else if (kind == 2) {
                if (pos + 4 > len) {
                    return -1;
                }
                pos += 4;
            } else if (kind == 4 || kind == 5) {
                int64_t length;
                int step = avro_read_long(buf + pos, len - pos, &length);
                if (step < 0) {
                    return step;
                }
                pos += (size_t)step;
                if (length < 0 || pos + (size_t)length > len) {
                    return -1;
                }
                pos += (size_t)length;
            }
        }
    }
    if (ends != NULL) {
        *ends = pos;
    }
    return pos == len ? 0 : -3;
}

/* Decode a full block of flat (non-nested) records.
 *
 * Column kinds:
 *   0 = long/int (zigzag varint, emitted into i64_out)
 *   1 = double (8 LE bytes)
 *   2 = float (4 LE bytes)
 *   3 = boolean (1 byte)
 *   4 = bytes / string (varint length + raw bytes)
 *
 * Numeric/boolean columns are written in record order into i64_out (booleans
 * as 0/1; floats/doubles are bit-cast through the provided f64/f32 slots by
 * the caller using their raw 64/32 bit patterns, also stored in i64_out).
 * For variable columns, each value's (start, length) is appended to
 * var_offsets as two size_t entries.  Returns 0 on full consumption,
 * negative on shortage/error, and writes total consumed bytes to *used.
 */
AVRO_EXPORT int avro_decode_flat_block(
    const uint8_t *buf,
    size_t len,
    const uint8_t *columns,
    size_t column_count,
    size_t record_count,
    int64_t *i64_out,
    size_t i64_cap,
    size_t *var_offsets,
    size_t var_cap_entries,
    size_t *used
) {
    size_t pos = 0;
    size_t i64_index = 0;
    size_t var_index = 0;
    for (size_t rec = 0; rec < record_count; ++rec) {
        for (size_t col = 0; col < column_count; ++col) {
            uint8_t kind = columns[col];
            if (kind == 0) {
                int64_t value;
                int step = avro_read_long(buf + pos, len - pos, &value);
                if (step < 0) {
                    *used = pos;
                    return step;
                }
                pos += (size_t)step;
                if (i64_index >= i64_cap) {
                    return -4;
                }
                i64_out[i64_index++] = value;
            } else if (kind == 1) {
                if (pos + 8 > len) {
                    *used = pos;
                    return -1;
                }
                uint64_t bits;
                memcpy(&bits, buf + pos, 8);
                pos += 8;
                if (i64_index >= i64_cap) {
                    return -4;
                }
                i64_out[i64_index++] = (int64_t)bits;
            } else if (kind == 2) {
                if (pos + 4 > len) {
                    *used = pos;
                    return -1;
                }
                uint32_t bits;
                memcpy(&bits, buf + pos, 4);
                pos += 4;
                if (i64_index >= i64_cap) {
                    return -4;
                }
                i64_out[i64_index++] = (int64_t)bits;
            } else if (kind == 3) {
                if (pos >= len) {
                    *used = pos;
                    return -1;
                }
                if (i64_index >= i64_cap) {
                    return -4;
                }
                i64_out[i64_index++] = buf[pos++] ? 1 : 0;
            } else {
                int64_t length;
                int step = avro_read_long(buf + pos, len - pos, &length);
                if (step < 0) {
                    *used = pos;
                    return step;
                }
                pos += (size_t)step;
                if (length < 0 || pos + (size_t)length > len) {
                    *used = pos;
                    return -1;
                }
                if (var_index + 2 > var_cap_entries) {
                    return -5;
                }
                var_offsets[var_index++] = pos;
                var_offsets[var_index++] = (size_t)length;
                pos += (size_t)length;
            }
        }
    }
    *used = pos;
    return 0;
}
