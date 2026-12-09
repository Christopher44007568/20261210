#include "gzflow.h"
#include "gzflow_zlib.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define GZFLOW_CURSOR_SIZE 4096U
#define GZFLOW_OUTPUT_SIZE 4096U

#define GZFLOW_FORMAT_GZIP 1
#define GZFLOW_FORMAT_ZLIB 2

static const char *format_name(uint8_t format) {
    return format == GZFLOW_FORMAT_GZIP ? "gzip" : "zlib";
}

const char *gzflow_status_name(gzflow_status status) {
    switch (status) {
    case GZFLOW_OK: return "ok";
    case GZFLOW_ERR_ARGUMENT: return "invalid argument";
    case GZFLOW_ERR_IO: return "input/output failure";
    case GZFLOW_ERR_TRUNCATED: return "truncated compressed stream";
    case GZFLOW_ERR_MAGIC: return "invalid member magic or header";
    case GZFLOW_ERR_HEADER: return "invalid compression header";
    case GZFLOW_ERR_HEADER_CHECKSUM: return "invalid gzip header checksum";
    case GZFLOW_ERR_DICTIONARY: return "dictionary missing or mismatch";
    case GZFLOW_ERR_DEFLATE: return "invalid DEFLATE data";
    case GZFLOW_ERR_CHECKSUM: return "member checksum mismatch";
    case GZFLOW_ERR_LENGTH: return "decoded length mismatch";
    case GZFLOW_ERR_TRAILER: return "invalid member trailer";
    case GZFLOW_ERR_SINK: return "output sink failure";
    case GZFLOW_ERR_ALLOC: return "memory allocation failure";
    case GZFLOW_ERR_ZLIB: return "zlib decoder failure";
    case GZFLOW_ERR_NOT_SEEKABLE: return "strict mode requires a rewindable source";
    case GZFLOW_ERR_NO_MEMBER: return "no gzip or zlib member";
    default: return "unknown gzflow error";
    }
}

void gzflow_report_free(gzflow_report *report) {
    if (report == NULL)
        return;
    free(report->members);
    memset(report, 0, sizeof(*report));
}

void gzflow_report_init(gzflow_report *report) {
    if (report == NULL)
        return;
    memset(report, 0, sizeof(*report));
    report->status = GZFLOW_OK;
}

static gzflow_status report_set(gzflow_report *report, gzflow_status status,
                                uint64_t offset, const char *format, ...) {
    if (report != NULL) {
        report->status = status;
        report->error_offset = offset;
        report->message[0] = '\0';
        if (format != NULL) {
            va_list args;
            va_start(args, format);
            vsnprintf(report->message, sizeof(report->message), format, args);
            va_end(args);
        }
    }
    return status;
}

static gzflow_status report_append_member(gzflow_report *report,
                                         const gzflow_member_info *member) {
    if (report->member_count == report->member_capacity) {
        size_t new_capacity = report->member_capacity == 0
                                  ? 8
                                  : report->member_capacity * 2;
        if (new_capacity < report->member_capacity)
            return GZFLOW_ERR_ALLOC;
        gzflow_member_info *members = realloc(
            report->members, new_capacity * sizeof(*members));
        if (members == NULL)
            return GZFLOW_ERR_ALLOC;
        report->members = members;
        report->member_capacity = new_capacity;
    }
    report->members[report->member_count] = *member;
    report->member_count += 1;
    return GZFLOW_OK;
}

static uint32_t crc_table[256];
static int crc_table_ready;

static void crc_build_table(void) {
    for (uint32_t i = 0; i < 256; ++i) {
        uint32_t value = i;
        for (int bit = 0; bit < 8; ++bit)
            value = (value & 1U) ? (0xEDB88320U ^ (value >> 1))
                                 : (value >> 1);
        crc_table[i] = value;
    }
    crc_table_ready = 1;
}

static uint32_t crc32_step(uint32_t crc, const uint8_t *data, size_t length) {
    if (!crc_table_ready)
        crc_build_table();
    for (size_t i = 0; i < length; ++i)
        crc = crc_table[(crc ^ data[i]) & 0xFFU] ^ (crc >> 8);
    return crc;
}

static uint32_t adler32_step(uint32_t adler, const uint8_t *data,
                             size_t length) {
    uint32_t a = adler & 0xFFFFU;
    uint32_t b = (adler >> 16) & 0xFFFFU;
    size_t offset = 0;

    while (offset < length) {
        size_t block = length - offset;
        if (block > 5552U)
            block = 5552U;
        for (size_t i = 0; i < block; ++i) {
            a += data[offset + i];
            b += a;
        }
        a %= 65521U;
        b %= 65521U;
        offset += block;
    }
    return (b << 16) | a;
}

static uint32_t read_le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint32_t read_be32(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

typedef struct gzflow_memory_source_impl {
    const uint8_t *data;
    size_t size;
    size_t position;
    size_t chunk_size;
    uint64_t rng_seed;
    uint64_t rng_state;
    int random_chunks;
} MemorySourceImpl;

static uint64_t memory_lcg_next(uint64_t *state) {
    *state = *state * 6364136223846793005ULL + 1442695040888963407ULL;
    return *state;
}

static gzflow_status memory_source_read(void *ctx, uint8_t *destination,
                                       size_t capacity, size_t *read_count) {
    MemorySourceImpl *source = (MemorySourceImpl *)ctx;
    *read_count = 0;
    if (source->position >= source->size)
        return GZFLOW_OK;

    size_t wanted = capacity;
    if (source->random_chunks) {
        size_t cut = 1U + (size_t)(memory_lcg_next(&source->rng_state) % 37U);
        if (cut < wanted)
            wanted = cut;
    } else if (source->chunk_size != 0 && source->chunk_size < wanted) {
        wanted = source->chunk_size;
    }

    size_t count = source->size - source->position;
    if (count > wanted)
        count = wanted;
    memcpy(destination, source->data + source->position, count);
    source->position += count;
    *read_count = count;
    return GZFLOW_OK;
}

static gzflow_status memory_source_rewind(void *ctx, uint64_t offset) {
    MemorySourceImpl *source = (MemorySourceImpl *)ctx;
    if (offset > source->size)
        return GZFLOW_ERR_ARGUMENT;
    source->position = (size_t)offset;
    source->rng_state = source->rng_seed;
    return GZFLOW_OK;
}

void gzflow_memory_source_init(gzflow_memory_source *public_source,
                               const uint8_t *data, size_t size,
                               size_t chunk_size, uint64_t rng_seed,
                               int random_chunks) {
    MemorySourceImpl *impl = (MemorySourceImpl *)public_source;
    memset(public_source, 0, sizeof(*public_source));
    impl->data = data;
    impl->size = size;
    impl->chunk_size = chunk_size;
    impl->rng_seed = rng_seed;
    impl->rng_state = rng_seed;
    impl->random_chunks = random_chunks;
}

gzflow_source gzflow_memory_source_as_source(
    gzflow_memory_source *public_source) {
    gzflow_source source;
    memset(&source, 0, sizeof(source));
    source.ctx = public_source;
    source.read = memory_source_read;
    source.rewind = memory_source_rewind;
    return source;
}

typedef struct Cursor {
    const gzflow_source *source;
    uint8_t buffer[GZFLOW_CURSOR_SIZE];
    size_t position;
    size_t length;
    uint64_t absolute;
    int eof;
} Cursor;

static gzflow_status cursor_refill(Cursor *cursor) {
    if (cursor->position < cursor->length)
        return GZFLOW_OK;

    cursor->position = 0;
    cursor->length = 0;
    size_t read_count = 0;
    gzflow_status status = cursor->source->read(
        cursor->source->ctx, cursor->buffer, sizeof(cursor->buffer),
        &read_count);
    if (status != GZFLOW_OK)
        return status;
    if (read_count > sizeof(cursor->buffer))
        return GZFLOW_ERR_IO;
    cursor->length = read_count;
    if (read_count == 0)
        cursor->eof = 1;
    return GZFLOW_OK;
}

static gzflow_status cursor_read(Cursor *cursor, void *destination,
                                 size_t size) {
    uint8_t *out = (uint8_t *)destination;
    while (size > 0) {
        if (cursor->position == cursor->length) {
            gzflow_status status = cursor_refill(cursor);
            if (status != GZFLOW_OK)
                return status;
            if (cursor->length == 0)
                return GZFLOW_ERR_TRUNCATED;
        }
        size_t available = cursor->length - cursor->position;
        size_t take = size < available ? size : available;
        memcpy(out, cursor->buffer + cursor->position, take);
        cursor->position += take;
        cursor->absolute += take;
        out += take;
        size -= take;
    }
    return GZFLOW_OK;
}

static gzflow_status cursor_read_u8(Cursor *cursor, uint8_t *value) {
    return cursor_read(cursor, value, 1);
}

static void cursor_rewind(Cursor *cursor, uint64_t offset) {
    cursor->position = 0;
    cursor->length = 0;
    cursor->absolute = offset;
    cursor->eof = 0;
}

typedef struct AllocAccount {
    size_t live;
    size_t peak;
    size_t window_bytes;
} AllocAccount;

static void *account_alloc(void *opaque, gz_zlib_u_int items,
                           gz_zlib_u_int size) {
    AllocAccount *account = (AllocAccount *)opaque;
    size_t bytes = (size_t)items * (size_t)size;
    if (bytes > (size_t)-1 - sizeof(size_t))
        return NULL;

    size_t *block = malloc(bytes + sizeof(size_t));
    if (block == NULL)
        return NULL;
    *block = bytes;
    void *pointer = block + 1;

    account->live += bytes;
    if (account->live > account->peak)
        account->peak = account->live;
    if (bytes == GZFLOW_WINDOW_BYTES)
        account->window_bytes += bytes;
    return pointer;
}

static void account_free(void *opaque, void *pointer) {
    if (pointer == NULL)
        return;
    AllocAccount *account = (AllocAccount *)opaque;
    size_t *block = ((size_t *)pointer) - 1;
    size_t bytes = *block;
    free(block);
    if (account->live >= bytes)
        account->live -= bytes;
}

typedef struct Codec {
    gz_zlib_stream zstream;
    uint8_t output[GZFLOW_OUTPUT_SIZE];
    AllocAccount account;
    int initialized;
} Codec;

static gzflow_status codec_init(Codec *codec, const uint8_t *dictionary,
                                size_t dictionary_size) {
    memset(codec, 0, sizeof(*codec));
    codec->zstream.zalloc = account_alloc;
    codec->zstream.zfree = account_free;
    codec->zstream.opaque = &codec->account;

    int zlib_status = inflateInit2_(&codec->zstream, -15, "1.3.0",
                                    (int)sizeof(gz_zlib_stream));
    if (zlib_status != GZ_ZLIB_OK)
        return GZFLOW_ERR_ZLIB;
    codec->initialized = 1;

    if (dictionary != NULL && dictionary_size > 0) {
        if (dictionary_size > (size_t)UINT32_MAX)
            return GZFLOW_ERR_ARGUMENT;
        zlib_status = inflateSetDictionary(
            &codec->zstream, dictionary,
            (gz_zlib_u_int)dictionary_size);
        if (zlib_status != GZ_ZLIB_OK) {
            inflateEnd(&codec->zstream);
            codec->initialized = 0;
            return GZFLOW_ERR_DICTIONARY;
        }
    }
    return GZFLOW_OK;
}

static void codec_end(Codec *codec) {
    if (codec->initialized) {
        inflateEnd(&codec->zstream);
        codec->initialized = 0;
    }
}

static gzflow_status codec_run(Cursor *cursor, Codec *codec,
                               const gzflow_sink *sink, uint8_t format,
                               uint32_t *checksum, uint64_t *output_bytes,
                               uint64_t max_output_bytes) {
    gz_zlib_stream *zstream = &codec->zstream;

    for (;;) {
        if (cursor->position == cursor->length) {
            gzflow_status status = cursor_refill(cursor);
            if (status != GZFLOW_OK)
                return status;
        }

        zstream->next_in = cursor->buffer + cursor->position;
        zstream->avail_in =
            (gz_zlib_u_int)(cursor->length - cursor->position);
        zstream->next_out = codec->output;
        zstream->avail_out = (gz_zlib_u_int)sizeof(codec->output);

        gz_zlib_u_int input_before = zstream->avail_in;
        gz_zlib_u_int output_before = zstream->avail_out;
        int zlib_status = inflate(zstream, GZ_ZLIB_NO_FLUSH);

        size_t consumed = (size_t)input_before - zstream->avail_in;
        size_t produced = (size_t)output_before - zstream->avail_out;
        cursor->position += consumed;
        cursor->absolute += consumed;

        if (produced > 0) {
            if (checksum != NULL) {
                if (format == GZFLOW_FORMAT_GZIP)
                    *checksum = crc32_step(*checksum, codec->output, produced);
                else
                    *checksum = adler32_step(*checksum, codec->output, produced);
            }

            *output_bytes += produced;
            if (max_output_bytes != 0 && *output_bytes > max_output_bytes)
                return GZFLOW_ERR_LENGTH;

            if (sink != NULL && sink->write != NULL) {
                gzflow_status status =
                    sink->write(sink->ctx, codec->output, produced);
                if (status != GZFLOW_OK)
                    return GZFLOW_ERR_SINK;
            }
        }

        if (zlib_status == GZ_ZLIB_STREAM_END)
            return GZFLOW_OK;
        if (zlib_status == GZ_ZLIB_DATA_ERROR)
            return GZFLOW_ERR_DEFLATE;
        if (zlib_status == GZ_ZLIB_NEED_DICT)
            return GZFLOW_ERR_DICTIONARY;
        if (zlib_status == GZ_ZLIB_MEM_ERROR)
            return GZFLOW_ERR_ALLOC;
        if (zlib_status == GZ_ZLIB_BUF_ERROR)
            return GZFLOW_ERR_TRUNCATED;
        if (zlib_status != GZ_ZLIB_OK)
            return GZFLOW_ERR_ZLIB;

        if (consumed == 0 && produced == 0 && cursor->eof)
            return GZFLOW_ERR_TRUNCATED;
        if (consumed == 0 && produced == 0 && zstream->avail_in == 0)
            return GZFLOW_ERR_TRUNCATED;
    }
}

typedef struct MemberHeader {
    uint64_t offset;
    uint64_t payload_offset;
    uint8_t format;
    uint8_t flags;
    uint32_t dictionary_id;
    int has_dictionary;
} MemberHeader;

static gzflow_status parse_gzip_header(Cursor *cursor, uint8_t first,
                                       uint8_t second, uint64_t start,
                                       MemberHeader *header,
                                       gzflow_report *report) {
    uint32_t header_crc = 0xFFFFFFFFU;
    header_crc = crc32_step(header_crc, &first, 1);
    header_crc = crc32_step(header_crc, &second, 1);

    uint8_t compression_method;
    gzflow_status status = cursor_read_u8(cursor, &compression_method);
    if (status == GZFLOW_ERR_TRUNCATED)
        return report_set(report, GZFLOW_ERR_TRUNCATED, start,
                          "truncated gzip compression method");
    if (status != GZFLOW_OK)
        return status;
    header_crc = crc32_step(header_crc, &compression_method, 1);
    if (compression_method != 8)
        return report_set(report, GZFLOW_ERR_HEADER, start + 2,
                          "gzip compression method %u is not DEFLATE",
                          compression_method);

    uint8_t flags;
    status = cursor_read_u8(cursor, &flags);
    if (status == GZFLOW_ERR_TRUNCATED)
        return report_set(report, GZFLOW_ERR_TRUNCATED, start + 3,
                          "truncated gzip flags");
    if (status != GZFLOW_OK)
        return status;
    header_crc = crc32_step(header_crc, &flags, 1);
    if ((flags & 0xE0U) != 0)
        return report_set(report, GZFLOW_ERR_HEADER, start + 3,
                          "gzip flags contain reserved bits 0x%02x", flags);

    for (int i = 0; i < 4; ++i) {
        uint8_t byte;
        status = cursor_read_u8(cursor, &byte);
        if (status == GZFLOW_ERR_TRUNCATED)
            return report_set(report, GZFLOW_ERR_TRUNCATED,
                              cursor->absolute, "truncated gzip mtime");
        if (status != GZFLOW_OK)
            return status;
        header_crc = crc32_step(header_crc, &byte, 1);
    }

    uint8_t xfl, operating_system;
    status = cursor_read_u8(cursor, &xfl);
    if (status == GZFLOW_ERR_TRUNCATED)
        return report_set(report, GZFLOW_ERR_TRUNCATED, cursor->absolute,
                          "truncated gzip XFL");
    if (status != GZFLOW_OK)
        return status;
    header_crc = crc32_step(header_crc, &xfl, 1);

    status = cursor_read_u8(cursor, &operating_system);
    if (status == GZFLOW_ERR_TRUNCATED)
        return report_set(report, GZFLOW_ERR_TRUNCATED, cursor->absolute,
                          "truncated gzip OS field");
    if (status != GZFLOW_OK)
        return status;
    header_crc = crc32_step(header_crc, &operating_system, 1);

    if ((flags & 0x04U) != 0) {
        uint8_t length_bytes[2];
        status = cursor_read(cursor, length_bytes, sizeof(length_bytes));
        if (status == GZFLOW_ERR_TRUNCATED)
            return report_set(report, GZFLOW_ERR_TRUNCATED, cursor->absolute,
                              "truncated gzip FEXTRA length");
        if (status != GZFLOW_OK)
            return status;
        header_crc = crc32_step(header_crc, length_bytes, sizeof(length_bytes));
        uint16_t extra_length = (uint16_t)read_le32(
            (uint8_t[4]){length_bytes[0], length_bytes[1], 0, 0});
        for (uint16_t i = 0; i < extra_length; ++i) {
            uint8_t byte;
            status = cursor_read_u8(cursor, &byte);
            if (status == GZFLOW_ERR_TRUNCATED)
                return report_set(report, GZFLOW_ERR_TRUNCATED,
                                  cursor->absolute,
                                  "truncated gzip FEXTRA payload");
            if (status != GZFLOW_OK)
                return status;
            header_crc = crc32_step(header_crc, &byte, 1);
        }
    }

    if ((flags & 0x08U) != 0) {
        for (;;) {
            uint8_t byte;
            status = cursor_read_u8(cursor, &byte);
            if (status == GZFLOW_ERR_TRUNCATED)
                return report_set(report, GZFLOW_ERR_TRUNCATED,
                                  cursor->absolute, "truncated gzip FNAME");
            if (status != GZFLOW_OK)
                return status;
            header_crc = crc32_step(header_crc, &byte, 1);
            if (byte == 0)
                break;
        }
    }

    if ((flags & 0x10U) != 0) {
        for (;;) {
            uint8_t byte;
            status = cursor_read_u8(cursor, &byte);
            if (status == GZFLOW_ERR_TRUNCATED)
                return report_set(report, GZFLOW_ERR_TRUNCATED,
                                  cursor->absolute, "truncated gzip FCOMMENT");
            if (status != GZFLOW_OK)
                return status;
            header_crc = crc32_step(header_crc, &byte, 1);
            if (byte == 0)
                break;
        }
    }

    if ((flags & 0x02U) != 0) {
        uint8_t header_checksum[2];
        status = cursor_read(cursor, header_checksum,
                             sizeof(header_checksum));
        if (status == GZFLOW_ERR_TRUNCATED)
            return report_set(report, GZFLOW_ERR_TRUNCATED, cursor->absolute,
                              "truncated gzip FHCRC");
        if (status != GZFLOW_OK)
            return status;
        uint32_t actual = header_crc ^ 0xFFFFFFFFU;
        uint16_t expected = (uint16_t)((uint16_t)header_checksum[0] |
                                        ((uint16_t)header_checksum[1] << 8));
        if ((actual & 0xFFFFU) != expected)
            return report_set(report, GZFLOW_ERR_HEADER_CHECKSUM,
                              cursor->absolute - 2,
                              "gzip header CRC mismatch: expected 0x%04x, "
                              "got 0x%04x", expected, actual & 0xFFFFU);
    }

    header->offset = start;
    header->payload_offset = cursor->absolute;
    header->format = GZFLOW_FORMAT_GZIP;
    header->flags = flags;
    header->has_dictionary = 0;
    header->dictionary_id = 0;
    return GZFLOW_OK;
}

static gzflow_status parse_zlib_header(Cursor *cursor, uint8_t first,
                                       uint64_t start, MemberHeader *header,
                                       gzflow_report *report) {
    uint8_t flags;
    gzflow_status status = cursor_read_u8(cursor, &flags);
    if (status == GZFLOW_ERR_TRUNCATED)
        return report_set(report, GZFLOW_ERR_TRUNCATED, start + 1,
                          "truncated zlib FLG");
    if (status != GZFLOW_OK)
        return status;

    if ((first & 0x0FU) != 8 || (first >> 4) > 7 ||
        ((uint32_t)first * 256U + flags) % 31U != 0) {
        return report_set(report, GZFLOW_ERR_MAGIC, start,
                          "invalid zlib header bytes 0x%02x 0x%02x",
                          first, flags);
    }

    header->offset = start;
    header->format = GZFLOW_FORMAT_ZLIB;
    header->flags = flags;
    header->has_dictionary = (flags & 0x20U) != 0;
    header->dictionary_id = 0;

    if (header->has_dictionary) {
        uint8_t dictionary_id_bytes[4];
        status = cursor_read(cursor, dictionary_id_bytes,
                             sizeof(dictionary_id_bytes));
        if (status == GZFLOW_ERR_TRUNCATED)
            return report_set(report, GZFLOW_ERR_TRUNCATED, cursor->absolute,
                              "truncated zlib DICTID");
        if (status != GZFLOW_OK)
            return status;
        header->dictionary_id = read_be32(dictionary_id_bytes);
    }

    header->payload_offset = cursor->absolute;
    return GZFLOW_OK;
}

static gzflow_status resolve_dictionary(const gzflow_options *options,
                                        const MemberHeader *header,
                                        const uint8_t **dictionary,
                                        size_t *dictionary_size,
                                        gzflow_report *report) {
    *dictionary = options->dictionary;
    *dictionary_size = options->dictionary_size;

    if (options->dictionary_provider != NULL) {
        const uint8_t *provided = NULL;
        size_t provided_size = 0;
        gzflow_status status = options->dictionary_provider(
            options->dictionary_ctx, header->dictionary_id, &provided,
            &provided_size);
        if (status != GZFLOW_OK)
            return report_set(report, status, header->offset,
                              "dictionary provider failed for id 0x%08x",
                              header->dictionary_id);
        if (provided != NULL && provided_size != 0) {
            *dictionary = provided;
            *dictionary_size = provided_size;
        }
    }

    if (!header->has_dictionary)
        return GZFLOW_OK;
    if (*dictionary == NULL || *dictionary_size == 0)
        return report_set(report, GZFLOW_ERR_DICTIONARY, header->offset + 2,
                          "zlib member requires preset dictionary id "
                          "0x%08x", header->dictionary_id);

    uint32_t actual_id = adler32_step(1U, *dictionary, *dictionary_size);
    if (actual_id != header->dictionary_id)
        return report_set(report, GZFLOW_ERR_DICTIONARY, header->offset + 2,
                          "dictionary Adler-32 0x%08x does not match DICTID "
                          "0x%08x", actual_id, header->dictionary_id);
    return GZFLOW_OK;
}

static gzflow_status verify_trailer(Cursor *cursor,
                                   const MemberHeader *header,
                                   uint32_t checksum, uint64_t output_bytes,
                                   gzflow_member_info *member,
                                   gzflow_report *report) {
    uint64_t trailer_offset = cursor->absolute;
    member->trailer_offset = trailer_offset;

    if (header->format == GZFLOW_FORMAT_GZIP) {
        uint8_t trailer[8];
        gzflow_status status = cursor_read(cursor, trailer, sizeof(trailer));
        if (status == GZFLOW_ERR_TRUNCATED)
            return report_set(report, GZFLOW_ERR_TRUNCATED, trailer_offset,
                              "truncated gzip CRC32/ISIZE trailer");
        if (status != GZFLOW_OK)
            return status;

        uint32_t expected_crc = read_le32(trailer);
        uint32_t expected_size = read_le32(trailer + 4);
        uint32_t actual_crc = checksum ^ 0xFFFFFFFFU;
        member->expected_checksum = expected_crc;
        member->actual_checksum = actual_crc;

        if (expected_crc != actual_crc) {
            report->expected_checksum = expected_crc;
            report->actual_checksum = actual_crc;
            return report_set(report, GZFLOW_ERR_CHECKSUM, trailer_offset,
                              "gzip CRC32 mismatch at offset %llu: expected "
                              "0x%08x, got 0x%08x",
                              (unsigned long long)trailer_offset,
                              expected_crc, actual_crc);
        }
        if (expected_size != (uint32_t)output_bytes) {
            report->expected_checksum = expected_size;
            report->actual_checksum = (uint32_t)output_bytes;
            return report_set(report, GZFLOW_ERR_LENGTH, trailer_offset + 4,
                              "gzip ISIZE mismatch: trailer says %u bytes, "
                              "decoded %llu", expected_size,
                              (unsigned long long)output_bytes);
        }
    } else {
        uint8_t trailer[4];
        gzflow_status status = cursor_read(cursor, trailer, sizeof(trailer));
        if (status == GZFLOW_ERR_TRUNCATED)
            return report_set(report, GZFLOW_ERR_TRUNCATED, trailer_offset,
                              "truncated zlib Adler-32 trailer");
        if (status != GZFLOW_OK)
            return status;

        uint32_t expected = read_be32(trailer);
        uint32_t actual = checksum;
        member->expected_checksum = expected;
        member->actual_checksum = actual;
        if (expected != actual) {
            report->expected_checksum = expected;
            report->actual_checksum = actual;
            return report_set(report, GZFLOW_ERR_CHECKSUM, trailer_offset,
                              "zlib Adler-32 mismatch at offset %llu: "
                              "expected 0x%08x, got 0x%08x",
                              (unsigned long long)trailer_offset, expected,
                              actual);
        }
    }

    member->member_end_offset = cursor->absolute;
    return GZFLOW_OK;
}

typedef struct DecodeContext {
    const gzflow_source *source;
    const gzflow_sink *sink;
    const gzflow_options *options;
    gzflow_report *report;
    Cursor cursor;
    uint32_t current_member_index;
} DecodeContext;

static gzflow_status read_member_header(Cursor *cursor,
                                        MemberHeader *header,
                                        gzflow_report *report) {
    uint64_t start = cursor->absolute;
    uint8_t first;
    gzflow_status status = cursor_read_u8(cursor, &first);
    if (status == GZFLOW_ERR_TRUNCATED)
        return GZFLOW_ERR_TRUNCATED;
    if (status != GZFLOW_OK)
        return status;

    memset(header, 0, sizeof(*header));
    if (first == 0x1F) {
        uint8_t second;
        status = cursor_read_u8(cursor, &second);
        if (status == GZFLOW_ERR_TRUNCATED)
            return report_set(report, GZFLOW_ERR_TRUNCATED, start,
                              "truncated gzip magic");
        if (status != GZFLOW_OK)
            return status;
        if (second != 0x8B)
            return report_set(report, GZFLOW_ERR_MAGIC, start,
                              "unexpected bytes after gzip magic: "
                              "0x1f 0x%02x", second);
        return parse_gzip_header(cursor, first, second, start, header,
                                 report);
    }
    return parse_zlib_header(cursor, first, start, header, report);
}

static void update_peak_state(gzflow_report *report, const Codec *codec) {
    size_t auxiliary_zlib = codec->account.peak > codec->account.window_bytes
                                ? codec->account.peak -
                                      codec->account.window_bytes
                                : 0;
    size_t auxiliary_total = auxiliary_zlib + GZFLOW_CURSOR_SIZE +
                              GZFLOW_OUTPUT_SIZE + sizeof(gz_zlib_stream);
    if (auxiliary_total > report->peak_decoder_bytes)
        report->peak_decoder_bytes = auxiliary_total;
    if (codec->account.window_bytes > report->peak_window_bytes)
        report->peak_window_bytes = codec->account.window_bytes;
    if (report->peak_window_bytes < GZFLOW_WINDOW_BYTES)
        report->peak_window_bytes = GZFLOW_WINDOW_BYTES;
}

static gzflow_status report_codec_failure(DecodeContext *context,
                                          gzflow_status status,
                                          const MemberHeader *header,
                                          const Codec *codec) {
    gzflow_report *report = context->report;
    uint64_t offset = context->cursor.absolute;
    const char *zlib_message =
        codec->zstream.msg != NULL ? codec->zstream.msg : "unknown";

    if (status == GZFLOW_ERR_TRUNCATED)
        return report_set(report, status, offset,
                          "truncated %s DEFLATE member near offset %llu",
                          format_name(header->format),
                          (unsigned long long)header->payload_offset);
    if (status == GZFLOW_ERR_DICTIONARY)
        return report_set(report, status, offset,
                          "%s dictionary dependency failed: %s",
                          format_name(header->format), zlib_message);
    if (status == GZFLOW_ERR_ALLOC)
        return report_set(report, status, offset,
                          "out of memory while decoding %s member",
                          format_name(header->format));
    if (status == GZFLOW_ERR_DEFLATE)
        return report_set(report, status, offset,
                          "invalid %s DEFLATE data at offset %llu: %s",
                          format_name(header->format),
                          (unsigned long long)offset, zlib_message);
    return report_set(report, GZFLOW_ERR_ZLIB, offset,
                      "%s decoder failed: %s", format_name(header->format),
                      zlib_message);
}

static gzflow_status process_member(DecodeContext *context,
                                     const MemberHeader *parsed_header) {
    Cursor *cursor = &context->cursor;
    gzflow_report *report = context->report;
    const gzflow_options *options = context->options;
    MemberHeader header = *parsed_header;
    uint64_t start = header.offset;

    const uint8_t *dictionary = options->dictionary;
    size_t dictionary_size = options->dictionary_size;
    gzflow_status status = resolve_dictionary(options, &header, &dictionary,
                                              &dictionary_size, report);
    if (status != GZFLOW_OK)
        return status;

    gzflow_member_info member;
    memset(&member, 0, sizeof(member));
    member.index = report->member_count;
    member.header_offset = start;
    member.payload_offset = header.payload_offset;
    member.format = header.format;
    member.flags = header.flags;
    member.dictionary_id = header.dictionary_id;
    member.has_dictionary = (uint8_t)header.has_dictionary;

    int strict = options->strict_verified_publish != 0;
    if (strict && context->source->rewind == NULL) {
        return report_set(report, GZFLOW_ERR_NOT_SEEKABLE, start,
                          "strict verified publication requires a rewindable "
                          "source; set strict_verified_publish=0 for a "
                          "one-pass streaming source");
    }

    if (strict) {
        Codec verifier;
        status = codec_init(&verifier, dictionary, dictionary_size);
        if (status != GZFLOW_OK)
            return report_set(report, status, start,
                              "cannot initialize DEFLATE verifier");

        uint32_t checksum = header.format == GZFLOW_FORMAT_GZIP
                                ? 0xFFFFFFFFU
                                : 1U;
        uint64_t decoded_size = 0;
        status = codec_run(cursor, &verifier, NULL, header.format, &checksum,
                           &decoded_size, options->max_output_bytes);
        update_peak_state(report, &verifier);
        if (status != GZFLOW_OK) {
            gzflow_status reported =
                report_codec_failure(context, status, &header, &verifier);
            codec_end(&verifier);
            return reported;
        }

        status = verify_trailer(cursor, &header, checksum, decoded_size,
                                &member, report);
        codec_end(&verifier);
        if (status != GZFLOW_OK)
            return status;
        member.output_bytes = decoded_size;
        member.deflate_bytes = member.trailer_offset - header.payload_offset;

        status = report_append_member(report, &member);
        if (status != GZFLOW_OK)
            return report_set(report, status, start,
                              "cannot record member report");

        status = context->source->rewind(context->source->ctx, start);
        if (status != GZFLOW_OK)
            return report_set(report, GZFLOW_ERR_IO, start,
                              "source rewind failed before publication");
        cursor_rewind(cursor, start);

        MemberHeader publish_header;
        status = read_member_header(cursor, &publish_header, report);
        if (status != GZFLOW_OK)
            return status;

        Codec publisher;
        status = codec_init(&publisher, dictionary, dictionary_size);
        if (status != GZFLOW_OK)
            return report_set(report, status, start,
                              "cannot initialize DEFLATE publisher");

        uint64_t publish_size = 0;
        status = codec_run(cursor, &publisher, context->sink, header.format,
                           NULL, &publish_size, options->max_output_bytes);
        update_peak_state(report, &publisher);
        if (status != GZFLOW_OK) {
            if (status == GZFLOW_ERR_SINK)
            {
                codec_end(&publisher);
                return report_set(report, status, cursor->absolute,
                                  "output sink failed during publication");
            }
            gzflow_status reported =
                report_codec_failure(context, status, &header, &publisher);
            codec_end(&publisher);
            return reported;
        }

        codec_end(&publisher);
        if (publish_size != member.output_bytes) {
            return report_set(report, GZFLOW_ERR_LENGTH, start,
                              "verified replay produced %llu bytes but first "
                              "pass produced %llu",
                              (unsigned long long)publish_size,
                              (unsigned long long)member.output_bytes);
        }

        uint8_t trailer_scratch[8];
        size_t trailer_length =
            header.format == GZFLOW_FORMAT_GZIP ? sizeof(trailer_scratch)
                                               : 4U;
        status = cursor_read(cursor, trailer_scratch, trailer_length);
        if (status == GZFLOW_ERR_TRUNCATED)
            return report_set(report, GZFLOW_ERR_TRUNCATED,
                              member.trailer_offset,
                              "truncated trailer during verified replay");
        if (status != GZFLOW_OK)
            return status;

        report->output_bytes += publish_size;

        if (options->on_member != NULL)
            options->on_member(options->member_ctx,
                               &report->members[member.index]);
        return GZFLOW_OK;
    }

    Codec codec;
    status = codec_init(&codec, dictionary, dictionary_size);
    if (status != GZFLOW_OK)
        return report_set(report, status, start,
                          "cannot initialize DEFLATE decoder");

    uint32_t checksum = header.format == GZFLOW_FORMAT_GZIP
                            ? 0xFFFFFFFFU
                            : 1U;
    uint64_t decoded_size = 0;
    status = codec_run(cursor, &codec, context->sink, header.format,
                       &checksum, &decoded_size, options->max_output_bytes);
    update_peak_state(report, &codec);
    if (status != GZFLOW_OK) {
        if (status == GZFLOW_ERR_SINK) {
            codec_end(&codec);
            return report_set(report, status, cursor->absolute,
                              "output sink failed");
        }
        gzflow_status reported =
            report_codec_failure(context, status, &header, &codec);
        codec_end(&codec);
        return reported;
    }

    status = verify_trailer(cursor, &header, checksum, decoded_size, &member,
                            report);
    codec_end(&codec);
    if (status != GZFLOW_OK)
        return status;

    member.output_bytes = decoded_size;
    member.deflate_bytes = member.trailer_offset - header.payload_offset;
    status = report_append_member(report, &member);
    if (status != GZFLOW_OK)
        return report_set(report, status, start, "cannot record member report");
    report->output_bytes += decoded_size;

    if (options->on_member != NULL)
        options->on_member(options->member_ctx,
                          &report->members[report->member_count - 1]);
    return GZFLOW_OK;
}

gzflow_status gzflow_decode(const gzflow_source *source,
                           const gzflow_sink *sink,
                           const gzflow_options *options,
                           gzflow_report *report) {
    if (report == NULL || source == NULL || source->read == NULL)
        return GZFLOW_ERR_ARGUMENT;
    if (sink != NULL && sink->write == NULL)
        return GZFLOW_ERR_ARGUMENT;

    gzflow_options default_options;
    const gzflow_options *effective_options = options;
    if (options == NULL) {
        memset(&default_options, 0, sizeof(default_options));
        default_options.strict_verified_publish = 1;
        effective_options = &default_options;
    }

    gzflow_report_free(report);
    report->status = GZFLOW_OK;

    DecodeContext context;
    memset(&context, 0, sizeof(context));
    context.source = source;
    context.sink = sink;
    context.options = effective_options;
    context.report = report;
    context.cursor.source = source;

    for (;;) {
        uint64_t member_start = context.cursor.absolute;
        MemberHeader header;
        gzflow_status status =
            read_member_header(&context.cursor, &header, report);
        if (status == GZFLOW_ERR_TRUNCATED) {
            if (report->member_count > 0 &&
                context.cursor.absolute == member_start) {
                report->status = GZFLOW_OK;
                report->input_bytes = context.cursor.absolute;
                snprintf(report->message, sizeof(report->message), "ok");
                return GZFLOW_OK;
            }
            return report_set(report, GZFLOW_ERR_NO_MEMBER, member_start,
                              "input ended before a complete gzip or zlib "
                              "member");
        }
        if (status != GZFLOW_OK)
            return status;

        context.current_member_index = (uint32_t)report->member_count;
        status = process_member(&context, &header);
        if (status != GZFLOW_OK) {
            report->input_bytes = context.cursor.absolute;
            report->error_member_index = context.current_member_index;
            return status;
        }
    }
}
