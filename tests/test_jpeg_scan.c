#include "jpegscan/jpeg_scan.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_failures;

#define CHECK(condition)                                                      \
    do {                                                                     \
        if (!(condition)) {                                                 \
            printf("  CHECK failed %s:%d: %s\n", __FILE__, __LINE__,        \
                   #condition);                                             \
            ++g_failures;                                                    \
        }                                                                    \
    } while (0)

#define CHECK_U64(actual, expected)                                          \
    do {                                                                     \
        uint64_t actual_value = (uint64_t)(actual);                           \
        uint64_t expected_value = (uint64_t)(expected);                       \
        if (actual_value != expected_value) {                                \
            printf("  CHECK_U64 failed %s:%d: %llu != %llu (%s)\n",         \
                   __FILE__, __LINE__,                                      \
                   (unsigned long long)actual_value,                        \
                   (unsigned long long)expected_value, #actual);            \
            ++g_failures;                                                    \
        }                                                                    \
    } while (0)

typedef struct {
    uint8_t *data;
    size_t length;
    size_t capacity;
} ByteBuffer;

static void buffer_init(ByteBuffer *buffer) {
    memset(buffer, 0, sizeof(*buffer));
}

static void buffer_free(ByteBuffer *buffer) {
    free(buffer->data);
    memset(buffer, 0, sizeof(*buffer));
}

static void buffer_reserve(ByteBuffer *buffer, size_t extra) {
    if (buffer->length + extra <= buffer->capacity) {
        return;
    }
    size_t capacity = buffer->capacity ? buffer->capacity : 128;
    while (capacity < buffer->length + extra) {
        capacity *= 2;
    }
    uint8_t *next = realloc(buffer->data, capacity);
    if (next == NULL) {
        fprintf(stderr, "out of memory building fixture\n");
        exit(2);
    }
    buffer->data = next;
    buffer->capacity = capacity;
}

static void buffer_bytes(ByteBuffer *buffer, const void *bytes, size_t length) {
    buffer_reserve(buffer, length);
    memcpy(buffer->data + buffer->length, bytes, length);
    buffer->length += length;
}

static void buffer_u8(ByteBuffer *buffer, uint8_t value) {
    buffer_bytes(buffer, &value, 1);
}

static void buffer_u16(ByteBuffer *buffer, uint16_t value) {
    uint8_t bytes[2] = {(uint8_t)(value >> 8), (uint8_t)value};
    buffer_bytes(buffer, bytes, sizeof(bytes));
}

static void buffer_marker(ByteBuffer *buffer, uint8_t code) {
    buffer_u8(buffer, 0xFF);
    buffer_u8(buffer, code);
}

static size_t buffer_start_length(ByteBuffer *buffer, uint8_t code) {
    buffer_marker(buffer, code);
    size_t length_offset = buffer->length;
    buffer_u16(buffer, 0);
    return length_offset;
}

static void buffer_end_length(ByteBuffer *buffer, size_t length_offset) {
    uint16_t length = (uint16_t)(buffer->length - length_offset);
    buffer->data[length_offset] = (uint8_t)(length >> 8);
    buffer->data[length_offset + 1] = (uint8_t)length;
}

static void add_dqt_8(ByteBuffer *buffer, uint8_t table_id, uint8_t first) {
    size_t offset = buffer_start_length(buffer, 0xDB);
    buffer_u8(buffer, table_id); /* precision 0, table id. */
    for (size_t index = 0; index < JPEGSCAN_QUANT_VALUES; ++index) {
        buffer_u8(buffer, (uint8_t)(first + index));
    }
    buffer_end_length(buffer, offset);
}

typedef struct {
    uint8_t id;
    uint8_t horizontal;
    uint8_t vertical;
    uint8_t quant_id;
} ComponentSpec;

static void add_sof(ByteBuffer *buffer, uint8_t code, uint8_t precision,
                    uint16_t height, uint16_t width, uint8_t component_count,
                    const ComponentSpec *components) {
    size_t offset = buffer_start_length(buffer, code);
    buffer_u8(buffer, precision);
    buffer_u16(buffer, height);
    buffer_u16(buffer, width);
    buffer_u8(buffer, component_count);
    for (uint8_t index = 0; index < component_count; ++index) {
        buffer_u8(buffer, components[index].id);
        buffer_u8(buffer, (uint8_t)((components[index].horizontal << 4) |
                                    components[index].vertical));
        buffer_u8(buffer, components[index].quant_id);
    }
    buffer_end_length(buffer, offset);
}

static void add_sos(ByteBuffer *buffer, uint8_t component_count,
                    const uint8_t *component_ids, const uint8_t *table_bytes,
                    uint8_t spectral_start, uint8_t spectral_end,
                    uint8_t approximation) {
    size_t offset = buffer_start_length(buffer, 0xDA);
    buffer_u8(buffer, component_count);
    for (uint8_t index = 0; index < component_count; ++index) {
        buffer_u8(buffer, component_ids[index]);
        buffer_u8(buffer, table_bytes[index]);
    }
    buffer_u8(buffer, spectral_start);
    buffer_u8(buffer, spectral_end);
    buffer_u8(buffer, approximation);
    buffer_end_length(buffer, offset);
}

static void add_dri(ByteBuffer *buffer, uint16_t interval) {
    size_t offset = buffer_start_length(buffer, 0xDD);
    buffer_u16(buffer, interval);
    buffer_end_length(buffer, offset);
}

static void add_dnl(ByteBuffer *buffer, uint16_t lines) {
    size_t offset = buffer_start_length(buffer, 0xDC);
    buffer_u16(buffer, lines);
    buffer_end_length(buffer, offset);
}

typedef struct {
    size_t data_offset;
    size_t eoi_offset;
    size_t total_length;
} KnownLayout;

static void build_known_fixture(ByteBuffer *buffer, KnownLayout *layout) {
    static const ComponentSpec frame_components[3] = {
        {1, 2, 2, 0},
        {2, 1, 1, 0},
        {3, 1, 1, 0}
    };
    static const uint8_t scan_ids[3] = {1, 2, 3};
    static const uint8_t scan_tables[3] = {0x00, 0x11, 0x22};
    uint8_t entropy[48];

    buffer_marker(buffer, 0xD8);
    add_dqt_8(buffer, 0, 1);
    add_sof(buffer, 0xC0, 8, 8, 16, 3, frame_components);
    add_sos(buffer, 3, scan_ids, scan_tables, 0, 63, 0x00);

    layout->data_offset = buffer->length;
    for (size_t index = 0; index < sizeof(entropy); ++index) {
        entropy[index] = (uint8_t)(1 + (index * 17u) % 250u);
    }
    entropy[4] = 0xFF;
    entropy[5] = 0x00;
    entropy[8] = 0xFF;
    entropy[9] = 0x00;
    entropy[10] = 0xC0;
    entropy[16] = 0xFF;
    entropy[17] = 0xD0;
    entropy[20] = 0xFF;
    entropy[21] = 0x00;
    entropy[24] = 0xFF;
    entropy[25] = 0xFF;
    entropy[26] = 0x00;
    entropy[30] = 0xFF;
    entropy[31] = 0x00;
    entropy[32] = 0xDA;
    entropy[36] = 0xFF;
    entropy[37] = 0xD7;
    buffer_bytes(buffer, entropy, sizeof(entropy));

    layout->eoi_offset = buffer->length;
    buffer_marker(buffer, 0xD9);
    layout->total_length = buffer->length;
}

typedef struct {
    jpegscan_scanner *scanner;
    jpegscan_status status;
} ChunkResult;

static ChunkResult scan_chunks(const uint8_t *data, size_t length,
                               size_t chunk_size) {
    jpegscan_scanner *scanner = jpegscan_scanner_create(NULL);
    jpegscan_status status = JPEGSCAN_OK;
    ChunkResult result;

    if (scanner == NULL) {
        result.scanner = NULL;
        result.status = JPEGSCAN_E_ALLOCATION;
        return result;
    }
    if (chunk_size == 0) {
        chunk_size = length == 0 ? 1 : length;
    }
    for (size_t offset = 0; offset < length; offset += chunk_size) {
        size_t take = length - offset;
        if (take > chunk_size) {
            take = chunk_size;
        }
        status = jpegscan_scanner_feed(scanner, data + offset, take);
        if (status != JPEGSCAN_OK) {
            break;
        }
    }
    if (status == JPEGSCAN_OK) {
        status = jpegscan_scanner_finish(scanner);
    } else {
        (void)jpegscan_scanner_finish(scanner);
    }
    result.scanner = scanner;
    result.status = status;
    return result;
}

static int reports_equal(const jpegscan_report *a,
                         const jpegscan_report *b,
                         const char *context) {
    int equal = 1;
    size_t i;

    #define COMPARE_SCALAR(field)                                               \
        do {                                                                     \
            if ((a)->field != (b)->field) {                                      \
                printf("  report mismatch %s: %s %llu != %llu\n", context,      \
                       #field, (unsigned long long)(a)->field,                  \
                       (unsigned long long)(b)->field);                         \
                equal = 0;                                                       \
            }                                                                    \
        } while (0)

    if (a->ok != b->ok || a->status != b->status ||
        strcmp(a->reason, b->reason) != 0) {
        printf("  report status mismatch %s: %s/%s ok=%d != %s/%s ok=%d\n",
               context, a->reason, jpegscan_status_name(a->status), a->ok,
               b->reason, jpegscan_status_name(b->status), b->ok);
        equal = 0;
    }
    COMPARE_SCALAR(error_offset);
    COMPARE_SCALAR(error_end_offset);
    COMPARE_SCALAR(bytes_processed);
    COMPARE_SCALAR(stream_end);
    COMPARE_SCALAR(soi_offset);
    COMPARE_SCALAR(eoi_offset);
    COMPARE_SCALAR(has_dri);
    COMPARE_SCALAR(restart_interval);
    COMPARE_SCALAR(dri_offset);
    COMPARE_SCALAR(has_dnl);
    COMPARE_SCALAR(dnl_height);
    COMPARE_SCALAR(dnl_offset);
    COMPARE_SCALAR(segment_count);
    COMPARE_SCALAR(quant_table_count);
    COMPARE_SCALAR(frame_count);
    COMPARE_SCALAR(scan_count);

    for (i = 0; i < a->segment_count; ++i) {
        const jpegscan_segment *x = &a->segments[i];
        const jpegscan_segment *y = &b->segments[i];
        if (x->code != y->code || x->marker != y->marker ||
            x->run_start_offset != y->run_start_offset ||
            x->offset != y->offset ||
            x->length_offset != y->length_offset ||
            x->declared_length != y->declared_length ||
            x->payload_length != y->payload_length ||
            x->payload_offset != y->payload_offset ||
            x->end_offset != y->end_offset || x->standalone != y->standalone) {
            printf("  segment mismatch %s[%zu]\n", context, i);
            equal = 0;
        }
    }
    for (i = 0; i < a->quant_table_count; ++i) {
        const jpegscan_quant_table *x = &a->quant_tables[i];
        const jpegscan_quant_table *y = &b->quant_tables[i];
        if (x->table_id != y->table_id || x->precision != y->precision ||
            x->value_bytes != y->value_bytes ||
            x->header_offset != y->header_offset ||
            memcmp(x->values, y->values, sizeof(x->values)) != 0) {
            printf("  quant table mismatch %s[%zu]\n", context, i);
            equal = 0;
        }
    }
    for (i = 0; i < a->frame_count; ++i) {
        const jpegscan_frame *x = &a->frames[i];
        const jpegscan_frame *y = &b->frames[i];
        if (memcmp(x, y, offsetof(jpegscan_frame, components)) != 0 ||
            memcmp(x->components, y->components,
                   x->component_count * sizeof(x->components[0])) != 0) {
            printf("  frame mismatch %s[%zu]\n", context, i);
            equal = 0;
        }
    }
    for (i = 0; i < a->scan_count; ++i) {
        const jpegscan_scan *x = &a->scans[i];
        const jpegscan_scan *y = &b->scans[i];
        size_t j;
        if (x->ordinal != y->ordinal || x->marker_code != y->marker_code ||
            x->component_count != y->component_count ||
            x->spectral_start != y->spectral_start ||
            x->spectral_end != y->spectral_end ||
            x->approximation != y->approximation ||
            x->sos_offset != y->sos_offset ||
            x->run_start_offset != y->run_start_offset ||
            x->declared_length != y->declared_length ||
            x->header_end != y->header_end ||
            x->data_offset != y->data_offset ||
            x->terminator_offset != y->terminator_offset ||
            x->terminator_run_start != y->terminator_run_start ||
            x->terminator_code != y->terminator_code ||
            x->data_end != y->data_end ||
            x->raw_data_length != y->raw_data_length ||
            x->stuffing_count != y->stuffing_count ||
            x->fill_ff_count != y->fill_ff_count ||
            x->restart_total != y->restart_total ||
            x->restart_count != y->restart_count ||
            x->escape_count != y->escape_count ||
            memcmp(x->components, y->components,
                   x->component_count * sizeof(x->components[0])) != 0) {
            printf("  scan mismatch %s[%zu]\n", context, i);
            equal = 0;
        }
        for (j = 0; j < x->restart_count; ++j) {
            if (memcmp(&x->restarts[j], &y->restarts[j],
                       sizeof(x->restarts[j])) != 0) {
                printf("  restart mismatch %s scan=%zu restart=%zu\n",
                       context, i, j);
                equal = 0;
            }
        }
        for (j = 0; j < x->escape_count; ++j) {
            if (x->escapes[j].offset != y->escapes[j].offset) {
                printf("  escape mismatch %s scan=%zu escape=%zu\n",
                       context, i, j);
                equal = 0;
            }
        }
    }
    #undef COMPARE_SCALAR
    return equal;
}

static void test_known_layout_and_chunk_matrix(void) {
    ByteBuffer buffer;
    KnownLayout layout;
    ChunkResult whole;
    const jpegscan_report *report;
    static const size_t chunk_sizes[] = {
        1, 2, 3, 5, 7, 8, 13, 16, 31, 64, 127, 257, 4096
    };
    size_t chunk_index;
    size_t escape_index;
    static const uint64_t expected_escapes[5] = {
        108, 112, 124, 129, 134
    };

    buffer_init(&buffer);
    build_known_fixture(&buffer, &layout);
    whole = scan_chunks(buffer.data, buffer.length, buffer.length);
    report = jpegscan_scanner_report(whole.scanner);

    CHECK(whole.status == JPEGSCAN_OK);
    if (whole.status != JPEGSCAN_OK) {
        printf("    whole scan failed: %s at %llu\n", report->reason,
               (unsigned long long)report->error_offset);
    }
    CHECK(report->ok);
    CHECK_U64(layout.data_offset, 104);
    CHECK_U64(layout.eoi_offset, 152);
    CHECK_U64(layout.total_length, 154);
    CHECK_U64(report->soi_offset, 0);
    CHECK_U64(report->eoi_offset, 152);
    CHECK(report->segment_count == 5);
    CHECK(report->quant_table_count == 1);
    CHECK(report->frame_count == 1);
    CHECK(report->scan_count == 1);

    if (report->segment_count == 5) {
        CHECK(report->segments[0].code == 0xD8);
        CHECK_U64(report->segments[1].offset, 2);
        CHECK(report->segments[1].code == 0xDB);
        CHECK_U64(report->segments[1].declared_length, 67);
        CHECK_U64(report->segments[1].payload_length, 65);
        CHECK_U64(report->segments[1].payload_offset, 6);
        CHECK_U64(report->segments[1].end_offset, 71);

        CHECK_U64(report->segments[2].offset, 71);
        CHECK(report->segments[2].code == 0xC0);
        CHECK_U64(report->segments[2].declared_length, 17);
        CHECK_U64(report->segments[2].payload_offset, 75);
        CHECK_U64(report->segments[2].end_offset, 90);

        CHECK_U64(report->segments[3].offset, 90);
        CHECK(report->segments[3].code == 0xDA);
        CHECK_U64(report->segments[3].declared_length, 12);
        CHECK_U64(report->segments[3].payload_offset, 94);
        CHECK_U64(report->segments[3].end_offset, 104);

        CHECK_U64(report->segments[4].offset, 152);
        CHECK(report->segments[4].code == 0xD9);
    }

    if (report->frame_count == 1) {
        const jpegscan_frame *frame = &report->frames[0];
        CHECK(frame->precision == 8);
        CHECK(frame->width == 16);
        CHECK(frame->height == 8);
        CHECK(frame->dimensions_resolved);
        CHECK(frame->component_count == 3);
        CHECK_U64(frame->components[0].offset, 81);
        CHECK(frame->components[0].horizontal_sampling == 2);
        CHECK(frame->components[0].vertical_sampling == 2);
    }

    if (report->scan_count == 1) {
        const jpegscan_scan *scan = &report->scans[0];
        CHECK_U64(scan->data_offset, 104);
        CHECK_U64(scan->header_end, 104);
        CHECK_U64(scan->terminator_offset, 152);
        CHECK(scan->terminator_code == 0xD9);
        CHECK_U64(scan->data_end, 152);
        CHECK_U64(scan->raw_data_length, 48);
        CHECK(scan->restart_count == 2);
        if (scan->restart_count == 2) {
            CHECK(scan->restarts[0].sequence == 0);
            CHECK(scan->restarts[0].code == 0xD0);
            CHECK_U64(scan->restarts[0].offset, 120);
            CHECK(scan->restarts[1].sequence == 7);
            CHECK(scan->restarts[1].code == 0xD7);
            CHECK_U64(scan->restarts[1].offset, 140);
        }
        CHECK(scan->escape_count == 5);
        for (escape_index = 0;
             escape_index < scan->escape_count && escape_index < 5;
             ++escape_index) {
            CHECK_U64(scan->escapes[escape_index].offset,
                      expected_escapes[escape_index]);
        }
        CHECK_U64(scan->stuffing_count, 5);
        CHECK_U64(scan->fill_ff_count, 1);
    }
    CHECK(jpegscan_scanner_heap_bytes(whole.scanner) < 1024u * 1024u);

    for (chunk_index = 0;
         chunk_index < sizeof(chunk_sizes) / sizeof(chunk_sizes[0]);
         ++chunk_index) {
        ChunkResult chunked =
            scan_chunks(buffer.data, buffer.length, chunk_sizes[chunk_index]);
        const jpegscan_report *chunk_report =
            jpegscan_scanner_report(chunked.scanner);
        char context[32];
        snprintf(context, sizeof(context), "chunk=%zu",
                 chunk_sizes[chunk_index]);
        CHECK(chunked.status == JPEGSCAN_OK);
        CHECK(reports_equal(report, chunk_report, context));
        jpegscan_scanner_destroy(chunked.scanner);
    }
    jpegscan_scanner_destroy(whole.scanner);
    buffer_free(&buffer);
}

static void test_all_truncations_have_stable_rejection(void) {
    ByteBuffer buffer;
    KnownLayout layout;
    static const size_t chunk_sizes[] = {1, 3, 17, 64};
    size_t cut;
    size_t index;

    buffer_init(&buffer);
    build_known_fixture(&buffer, &layout);
    for (cut = 0; cut <= buffer.length; ++cut) {
        ChunkResult whole = scan_chunks(buffer.data, cut, cut == 0 ? 1 : cut);
        const jpegscan_report *whole_report =
            jpegscan_scanner_report(whole.scanner);

        if (cut == buffer.length) {
            CHECK(whole.status == JPEGSCAN_OK);
            jpegscan_scanner_destroy(whole.scanner);
            continue;
        }
        CHECK(whole.status != JPEGSCAN_OK);
        for (index = 0; index < sizeof(chunk_sizes) / sizeof(chunk_sizes[0]);
             ++index) {
            ChunkResult chunked =
                scan_chunks(buffer.data, cut, chunk_sizes[index]);
            const jpegscan_report *chunk_report =
                jpegscan_scanner_report(chunked.scanner);
            char context[64];
            snprintf(context, sizeof(context), "cut=%zu chunk=%zu", cut,
                     chunk_sizes[index]);
            CHECK(chunked.status != JPEGSCAN_OK);
            CHECK(chunked.status == whole.status);
            CHECK(strcmp(whole_report->reason, chunk_report->reason) == 0);
            CHECK_U64(whole_report->error_offset, chunk_report->error_offset);
            CHECK_U64(whole_report->error_end_offset,
                      chunk_report->error_end_offset);
            (void)context;
            jpegscan_scanner_destroy(chunked.scanner);
        }
        jpegscan_scanner_destroy(whole.scanner);
    }
    buffer_free(&buffer);
}

static void expect_rejection_bytes(const uint8_t *data, size_t length,
                                  jpegscan_status expected_status,
                                  const char *expected_reason) {
    ChunkResult whole = scan_chunks(data, length, length == 0 ? 1 : length);
    const jpegscan_report *report = jpegscan_scanner_report(whole.scanner);
    ChunkResult one_byte = scan_chunks(data, length, 1);
    const jpegscan_report *one_report =
        jpegscan_scanner_report(one_byte.scanner);

    if (whole.status != expected_status) {
        printf("    rejection mismatch: expected %s/%s got %s/%s at %llu\n",
               jpegscan_status_name(expected_status), expected_reason,
               jpegscan_status_name(whole.status), report->reason,
               (unsigned long long)report->error_offset);
    }
    CHECK(whole.status == expected_status);
    CHECK(strcmp(report->reason, expected_reason) == 0);
    if (one_byte.status != expected_status) {
        printf("    one-byte rejection mismatch: expected %s/%s got %s/%s at %llu\n",
               jpegscan_status_name(expected_status), expected_reason,
               jpegscan_status_name(one_byte.status), one_report->reason,
               (unsigned long long)one_report->error_offset);
    }
    CHECK(one_byte.status == expected_status);
    CHECK(strcmp(one_report->reason, expected_reason) == 0);
    CHECK_U64(report->error_offset, one_report->error_offset);
    CHECK_U64(report->error_end_offset, one_report->error_end_offset);
    jpegscan_scanner_destroy(one_byte.scanner);
    jpegscan_scanner_destroy(whole.scanner);
}

static void test_corrupt_and_duplicate_structures(void) {
    ByteBuffer buffer;
    KnownLayout layout;
    static const uint8_t bad_soi_first[] = {0x00, 0xD8};
    static const uint8_t bad_soi_second[] = {0xFF, 0x00};

    expect_rejection_bytes(bad_soi_first, sizeof(bad_soi_first),
                           JPEGSCAN_E_INVALID_SOI, "invalid_soi");
    expect_rejection_bytes(bad_soi_second, sizeof(bad_soi_second),
                           JPEGSCAN_E_INVALID_SOI, "invalid_soi");

    buffer_init(&buffer);
    buffer_marker(&buffer, 0xD8);
    buffer_marker(&buffer, 0xDB);
    buffer_u16(&buffer, 1);
    expect_rejection_bytes(buffer.data, buffer.length,
                           JPEGSCAN_E_INVALID_SEGMENT_LENGTH,
                           "segment_length_below_two");
    buffer_free(&buffer);

    buffer_init(&buffer);
    buffer_marker(&buffer, 0xD8);
    buffer_marker(&buffer, 0xDB);
    buffer_u8(&buffer, 0x00);
    expect_rejection_bytes(buffer.data, buffer.length,
                           JPEGSCAN_E_TRUNCATED_STREAM,
                           "truncated_segment_length");
    buffer_free(&buffer);

    buffer_init(&buffer);
    buffer_marker(&buffer, 0xD8);
    buffer_marker(&buffer, 0xDB);
    buffer_u16(&buffer, 67);
    buffer_u8(&buffer, 0);
    for (size_t i = 0; i < 5; ++i) {
        buffer_u8(&buffer, (uint8_t)i);
    }
    expect_rejection_bytes(buffer.data, buffer.length,
                           JPEGSCAN_E_TRUNCATED_STREAM,
                           "truncated_segment_payload");
    buffer_free(&buffer);

    buffer_init(&buffer);
    build_known_fixture(&buffer, &layout);
    buffer.data[79] = 0; /* Width low byte: 16 -> 0. */
    expect_rejection_bytes(buffer.data, buffer.length,
                           JPEGSCAN_E_INVALID_FRAME_HEADER,
                           "invalid_frame_width");
    buffer_free(&buffer);

    buffer_init(&buffer);
    build_known_fixture(&buffer, &layout);
    buffer.data[93] = 13; /* SOS declared length 12 -> 13. */
    expect_rejection_bytes(buffer.data, buffer.length,
                           JPEGSCAN_E_INVALID_SCAN_HEADER,
                           "invalid_scan_header_length");
    buffer_free(&buffer);

    buffer_init(&buffer);
    build_known_fixture(&buffer, &layout);
    buffer_u8(&buffer, 0x00);
    expect_rejection_bytes(buffer.data, buffer.length,
                           JPEGSCAN_E_TRAILING_DATA,
                           "trailing_data_after_eoi");
    buffer_free(&buffer);

    buffer_init(&buffer);
    buffer_marker(&buffer, 0xD8);
    add_dqt_8(&buffer, 0, 1);
    add_dqt_8(&buffer, 0, 2);
    expect_rejection_bytes(buffer.data, buffer.length,
                           JPEGSCAN_E_DUPLICATE_STRUCTURE,
                           "duplicate_quantization_table");
    buffer_free(&buffer);

    buffer_init(&buffer);
    {
        const ComponentSpec components[3] = {
            {1, 1, 1, 0}, {2, 1, 1, 0}, {3, 1, 1, 0}
        };
        buffer_marker(&buffer, 0xD8);
        add_dqt_8(&buffer, 0, 1);
        add_sof(&buffer, 0xC0, 8, 8, 8, 3, components);
        add_sof(&buffer, 0xC0, 8, 8, 8, 3, components);
    }
    expect_rejection_bytes(buffer.data, buffer.length,
                           JPEGSCAN_E_DUPLICATE_STRUCTURE,
                           "duplicate_frame_header");
    buffer_free(&buffer);

    buffer_init(&buffer);
    {
        const ComponentSpec components[3] = {
            {1, 1, 1, 1}, {2, 1, 1, 1}, {3, 1, 1, 1}
        };
        const uint8_t ids[3] = {1, 2, 3};
        const uint8_t tables[3] = {0x00, 0x00, 0x00};
        buffer_marker(&buffer, 0xD8);
        add_sof(&buffer, 0xC0, 8, 8, 8, 3, components);
        add_sos(&buffer, 3, ids, tables, 0, 63, 0);
        buffer_u8(&buffer, 0x11);
        buffer_u8(&buffer, 0x22);
        buffer_marker(&buffer, 0xD9);
    }
    expect_rejection_bytes(buffer.data, buffer.length,
                           JPEGSCAN_E_MISSING_QUANT_TABLE,
                           "missing_quantization_table");
    buffer_free(&buffer);

    buffer_init(&buffer);
    {
        const ComponentSpec components[3] = {
            {1, 1, 1, 0}, {2, 1, 1, 0}, {3, 1, 1, 0}
        };
        const uint8_t ids[3] = {1, 2, 3};
        const uint8_t tables[3] = {0x00, 0x00, 0x00};
        buffer_marker(&buffer, 0xD8);
        add_dqt_8(&buffer, 0, 1);
        add_sof(&buffer, 0xC0, 8, 0, 16, 3, components);
        add_sos(&buffer, 3, ids, tables, 0, 63, 0);
        buffer_u8(&buffer, 0x11);
        buffer_marker(&buffer, 0xD9);
    }
    expect_rejection_bytes(buffer.data, buffer.length,
                           JPEGSCAN_E_DIMENSIONS_PENDING,
                           "dimensions_not_resolved");
    buffer_free(&buffer);
}

static void test_dnl_defers_height(void) {
    ByteBuffer buffer;
    ChunkResult result;
    const jpegscan_report *report;
    const jpegscan_frame *frame;

    buffer_init(&buffer);
    {
        const ComponentSpec components[3] = {
            {1, 1, 1, 0}, {2, 1, 1, 0}, {3, 1, 1, 0}
        };
        const uint8_t ids[3] = {1, 2, 3};
        const uint8_t tables[3] = {0x00, 0x00, 0x00};
        buffer_marker(&buffer, 0xD8);
        add_dqt_8(&buffer, 0, 1);
        add_sof(&buffer, 0xC0, 8, 0, 16, 3, components);
        add_sos(&buffer, 3, ids, tables, 0, 63, 0);
        buffer_u8(&buffer, 0x01);
        buffer_u8(&buffer, 0x02);
        add_dnl(&buffer, 8);
        buffer_marker(&buffer, 0xD9);
    }
    result = scan_chunks(buffer.data, buffer.length, 1);
    report = jpegscan_scanner_report(result.scanner);
    CHECK(result.status == JPEGSCAN_OK);
    if (result.status != JPEGSCAN_OK) {
        printf("    DNL failure: %s at %llu\n", report->reason,
               (unsigned long long)report->error_offset);
    }
    CHECK(report->frame_count == 1);
    if (report->frame_count == 1) {
        frame = &report->frames[0];
        CHECK(frame->header_height == 0);
        CHECK(frame->height == 8);
        CHECK(frame->dimensions_resolved);
        CHECK_U64(frame->dnl_offset, report->dnl_offset);
    }
    jpegscan_scanner_destroy(result.scanner);
    buffer_free(&buffer);
}

static void test_multiple_scans_and_unknown_segments(void) {
    ByteBuffer buffer;
    ChunkResult whole;
    const jpegscan_report *report;
    size_t chunk_size;

    buffer_init(&buffer);
    {
        const ComponentSpec components[1] = {{1, 1, 1, 0}};
        const uint8_t ids[1] = {1};
        const uint8_t tables[1] = {0x00};
        size_t first_data;
        size_t second_sos;
        size_t second_data;

        buffer_marker(&buffer, 0xD8);
        buffer_marker(&buffer, 0xE0); /* APP0 */
        buffer_u16(&buffer, 4);
        buffer_u8(&buffer, 'A');
        buffer_u8(&buffer, 'B');
        add_dqt_8(&buffer, 0, 1);
        add_dri(&buffer, 4);
        add_sof(&buffer, 0xC0, 8, 4, 4, 1, components);

        add_sos(&buffer, 1, ids, tables, 0, 63, 0);
        first_data = buffer.length;
        buffer_u8(&buffer, 0x01);
        buffer_u8(&buffer, 0xFF);
        buffer_u8(&buffer, 0x00);
        buffer_marker(&buffer, 0xD0);
        buffer_u8(&buffer, 0x09);

        second_sos = buffer.length;
        add_sos(&buffer, 1, ids, tables, 0, 63, 0);
        second_data = buffer.length;
        buffer_u8(&buffer, 0xFF);
        buffer_u8(&buffer, 0x00);
        buffer_u8(&buffer, 0x77);
        buffer_marker(&buffer, 0xD7);
        buffer_marker(&buffer, 0xD9);

        whole = scan_chunks(buffer.data, buffer.length, buffer.length);
        report = jpegscan_scanner_report(whole.scanner);
        CHECK(whole.status == JPEGSCAN_OK);
        if (whole.status != JPEGSCAN_OK) {
            printf("    multi-scan failure: %s at %llu\n", report->reason,
                   (unsigned long long)report->error_offset);
        }
        CHECK(report->scan_count == 2);
        if (report->scan_count == 2) {
            CHECK_U64(report->scans[0].data_offset, first_data);
            CHECK(report->scans[0].terminator_code == 0xDA);
            CHECK_U64(report->scans[0].terminator_offset, second_sos);
            CHECK(report->scans[0].restart_count == 1);
            CHECK(report->scans[0].escape_count == 1);
            CHECK_U64(report->scans[1].sos_offset, second_sos);
            CHECK_U64(report->scans[1].data_offset, second_data);
            CHECK(report->scans[1].terminator_code == 0xD9);
            CHECK(report->scans[1].restart_count == 1);
            CHECK(report->scans[1].escape_count == 1);
        }
        for (chunk_size = 1; chunk_size <= 64; chunk_size += 1 + chunk_size / 7) {
            ChunkResult chunked =
                scan_chunks(buffer.data, buffer.length, chunk_size);
            const jpegscan_report *chunk_report =
                jpegscan_scanner_report(chunked.scanner);
            CHECK(chunked.status == JPEGSCAN_OK);
            CHECK(reports_equal(report, chunk_report, "multi-scan"));
            jpegscan_scanner_destroy(chunked.scanner);
        }
        jpegscan_scanner_destroy(whole.scanner);
    }
    buffer_free(&buffer);
}

static uint8_t *read_file_all(const char *path, size_t *length) {
    FILE *file = fopen(path, "rb");
    long size;
    uint8_t *data;
    if (file == NULL) {
        return NULL;
    }
    if (fseek(file, 0, SEEK_END) != 0) {
        fclose(file);
        return NULL;
    }
    size = ftell(file);
    if (size < 0) {
        fclose(file);
        return NULL;
    }
    rewind(file);
    data = malloc((size_t)size ? (size_t)size : 1);
    if (data == NULL) {
        fclose(file);
        return NULL;
    }
    if (fread(data, 1, (size_t)size, file) != (size_t)size) {
        free(data);
        fclose(file);
        return NULL;
    }
    fclose(file);
    *length = (size_t)size;
    return data;
}

static void test_real_jpeg_fixtures(void) {
    static const char *paths[] = {
        "tests/fixtures/real-baseline-color.jpg",
        "tests/fixtures/real-baseline-gray.jpg",
        "tests/fixtures/real-high-quality.jpg"
    };
    size_t path_index;
    for (path_index = 0; path_index < sizeof(paths) / sizeof(paths[0]);
         ++path_index) {
        size_t length = 0;
        uint8_t *data = read_file_all(paths[path_index], &length);
        ChunkResult whole;
        const jpegscan_report *report;
        static const size_t chunk_sizes[] = {1, 7, 64, 4096};
        size_t index;
        if (data == NULL) {
            printf("  skip real fixture %s (not generated)\n", paths[path_index]);
            continue;
        }
        whole = scan_chunks(data, length, length);
        report = jpegscan_scanner_report(whole.scanner);
        CHECK(whole.status == JPEGSCAN_OK);
        if (whole.status != JPEGSCAN_OK) {
            printf("    real fixture %s failed: %s at %llu\n", paths[path_index],
                   report->reason, (unsigned long long)report->error_offset);
        }
        CHECK(report->frame_count >= 1);
        CHECK(report->scan_count >= 1);
        for (index = 0; index < sizeof(chunk_sizes) / sizeof(chunk_sizes[0]);
             ++index) {
            ChunkResult chunked =
                scan_chunks(data, length, chunk_sizes[index]);
            const jpegscan_report *chunk_report =
                jpegscan_scanner_report(chunked.scanner);
            char context[128];
            snprintf(context, sizeof(context), "%s chunk=%zu",
                     paths[path_index], chunk_sizes[index]);
            CHECK(chunked.status == JPEGSCAN_OK);
            CHECK(reports_equal(report, chunk_report, context));
            jpegscan_scanner_destroy(chunked.scanner);
        }
        jpegscan_scanner_destroy(whole.scanner);
        free(data);
    }
}

static void test_bounded_memory_with_dense_events(void) {
    ByteBuffer buffer;
    jpegscan_options options;
    jpegscan_scanner *scanner;
    const jpegscan_report *report;
    const jpegscan_scan *scan;
    const size_t entropy_length = 4u * 1024u * 1024u;
    size_t position;
    size_t offset;
    jpegscan_status status = JPEGSCAN_OK;

    buffer_init(&buffer);
    buffer_marker(&buffer, 0xD8);
    add_dqt_8(&buffer, 0, 1);
    {
        const ComponentSpec components[1] = {{1, 1, 1, 0}};
        const uint8_t ids[1] = {1};
        const uint8_t tables[1] = {0x00};
        add_sof(&buffer, 0xC0, 8, 8, 8, 1, components);
        add_sos(&buffer, 1, ids, tables, 0, 63, 0);
    }

    buffer_reserve(&buffer, entropy_length + 2);
    uint8_t *entropy = buffer.data + buffer.length;
    for (position = 0; position < entropy_length; ++position) {
        entropy[position] = (uint8_t)(position & 0xFE);
    }
    buffer.length += entropy_length;

    for (position = 0; position + 1 < entropy_length; position += 64) {
        entropy[position] = 0xFF;
        entropy[position + 1] = 0x00;
    }
    for (position = 33; position + 1 < entropy_length;
         position += 1024u * 1024u) {
        entropy[position] = 0xFF;
        entropy[position + 1] =
            (uint8_t)(0xD0u + ((position / (1024u * 1024u)) & 7u));
    }
    buffer_marker(&buffer, 0xD9);

    options = *jpegscan_options_default();
    options.collect_restart_offsets = 0;
    options.collect_escape_offsets = 0;
    scanner = jpegscan_scanner_create(&options);
    CHECK(scanner != NULL);
    if (scanner == NULL) {
        buffer_free(&buffer);
        return;
    }
    for (offset = 0; offset < buffer.length; offset += 4096) {
        size_t take = buffer.length - offset;
        if (take > 4096) {
            take = 4096;
        }
        status = jpegscan_scanner_feed(scanner, buffer.data + offset, take);
        if (status != JPEGSCAN_OK) {
            break;
        }
    }
    if (status == JPEGSCAN_OK) {
        status = jpegscan_scanner_finish(scanner);
    } else {
        (void)jpegscan_scanner_finish(scanner);
    }
    report = jpegscan_scanner_report(scanner);
    CHECK(status == JPEGSCAN_OK);
    if (status != JPEGSCAN_OK) {
        printf("    dense memory scan failed: %s at %llu\n", report->reason,
               (unsigned long long)report->error_offset);
    }
    CHECK(report->scan_count == 1);
    if (report->scan_count == 1) {
        scan = &report->scans[0];
        CHECK_U64(scan->stuffing_count, entropy_length / 64);
        CHECK_U64(scan->restart_total, 4);
        CHECK(scan->escape_count == 0);
        CHECK(scan->restart_count == 0);
        CHECK(scan->escapes == NULL);
        CHECK(scan->restarts == NULL);
    }
    CHECK(jpegscan_scanner_heap_bytes(scanner) < 1024u * 1024u);
    jpegscan_scanner_destroy(scanner);
    buffer_free(&buffer);
}

int main(void) {
    test_known_layout_and_chunk_matrix();
    test_all_truncations_have_stable_rejection();
    test_corrupt_and_duplicate_structures();
    test_dnl_defers_height();
    test_multiple_scans_and_unknown_segments();
    test_real_jpeg_fixtures();
    test_bounded_memory_with_dense_events();
    if (g_failures == 0) {
        printf("test_jpeg_scan: all checks passed\n");
        return 0;
    }
    printf("test_jpeg_scan: %d check(s) failed\n", g_failures);
    return 1;
}
