#include "lz4frame.h"
#include "../tools/lz4_fixture.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_checks = 0;
static int g_failures = 0;

#define CHECK(condition)                                                     \
    do {                                                                    \
        ++g_checks;                                                         \
        if (!(condition)) {                                                \
            printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #condition);    \
            ++g_failures;                                                    \
        }                                                                   \
    } while (0)

#define CHECK_STATUS(actual, expected)                                      \
    do {                                                                    \
        lz4f_status check_status_ = (actual);                                \
        ++g_checks;                                                         \
        if (check_status_ != (expected)) {                                   \
            printf("FAIL %s:%d: status=%d expected=%d (%s)\n",             \
                   __FILE__, __LINE__, (int)check_status_, (int)(expected),  \
                   lz4f_strerror(check_status_));                            \
            ++g_failures;                                                   \
        }                                                                   \
    } while (0)

static uint8_t *read_file(const char *path, size_t *length) {
    FILE *file = fopen(path, "rb");
    if (file == NULL)
        return NULL;
    if (fseek(file, 0, SEEK_END) != 0) {
        fclose(file);
        return NULL;
    }
    long size = ftell(file);
    if (size < 0) {
        fclose(file);
        return NULL;
    }
    rewind(file);
    uint8_t *data = (uint8_t *)malloc((size_t)size ? (size_t)size : 1);
    if (data == NULL) {
        fclose(file);
        return NULL;
    }
    size_t read_count = fread(data, 1, (size_t)size, file);
    fclose(file);
    if (read_count != (size_t)size) {
        free(data);
        return NULL;
    }
    *length = (size_t)size;
    return data;
}

typedef struct {
    const uint8_t *data;
    size_t length;
    size_t position;
    size_t chunk_size;
} ChunkSource;

static lz4f_status chunk_source_read(void *context, uint8_t *destination,
                                     size_t capacity, size_t *read_count) {
    ChunkSource *source = (ChunkSource *)context;
    size_t wanted = capacity;
    if (source->chunk_size != 0 && source->chunk_size < wanted)
        wanted = source->chunk_size;
    size_t available = source->length - source->position;
    size_t count = wanted < available ? wanted : available;
    memcpy(destination, source->data + source->position, count);
    source->position += count;
    *read_count = count;
    return LZ4F_OK;
}

static lz4f_status memory_sink_write(void *context, const uint8_t *data,
                                     size_t size) {
    ByteBuffer *sink = (ByteBuffer *)context;
    return bb_append(sink, data, size) ? LZ4F_OK : LZ4F_ERR_ALLOC;
}

typedef struct {
    lz4f_block_event events[256];
    size_t count;
} BlockRecorder;

static lz4f_status record_block(void *context,
                                 const lz4f_block_event *event) {
    BlockRecorder *recorder = (BlockRecorder *)context;
    if (recorder->count < sizeof(recorder->events) / sizeof(recorder->events[0]))
        recorder->events[recorder->count++] = *event;
    return LZ4F_OK;
}

static lz4f_status decode_with_chunk(const uint8_t *data, size_t length,
                                    size_t chunk_size, ByteBuffer *output,
                                    BlockRecorder *recorder,
                                    lz4f_report *report,
                                    int require_lz4_frame) {
    ChunkSource source_context = {data, length, 0, chunk_size};
    lz4f_source source = {&source_context, chunk_source_read};
    lz4f_sink sink = {output, memory_sink_write};
    lz4f_options options;
    memset(&options, 0, sizeof(options));
    options.on_block = record_block;
    options.block_ctx = recorder;
    options.require_lz4_frame = require_lz4_frame;
    return lz4f_decode(&source, &sink, &options, report);
}

static int events_equal(const BlockRecorder *left,
                        const BlockRecorder *right) {
    if (left->count != right->count)
        return 0;
    for (size_t i = 0; i < left->count; ++i) {
        if (memcmp(&left->events[i], &right->events[i],
                   sizeof(left->events[i])) != 0)
            return 0;
    }
    return 1;
}

static void test_xxh32_vectors(void) {
    CHECK(xxh32("", 0, 0) == 0x02CC5D05U);
    CHECK(xxh32("a", 1, 0) == 0x550D7456U);
    CHECK(xxh32("abc", 3, 0) == 0x32D153FFU);

    uint8_t header[] = {0x7C, 0x40, 0x40, 0x06, 0, 0, 0, 0, 0, 0};
    CHECK((xxh32(header, sizeof(header), 0) >> 8 & 0xFFU) == 0xCEU);
}

static const char *CORPUS_PAIRS[][2] = {
    {"corpus/frames/empty-size-bx-crc.lz4", "corpus/raw/empty.bin"},
    {"corpus/frames/tiny-default.lz4", "corpus/raw/tiny.bin"},
    {"corpus/frames/det-ind-b4-size-bx.lz4", "corpus/raw/deterministic.bin"},
    {"corpus/frames/det-link-b4-bx.lz4", "corpus/raw/deterministic.bin"},
    {"corpus/frames/det-ind-b5-size-crc.lz4", "corpus/raw/deterministic.bin"},
    {"corpus/frames/det-link-b5-nocrc.lz4", "corpus/raw/deterministic.bin"},
    {"corpus/frames/det-ind-b6-bx.lz4", "corpus/raw/deterministic.bin"},
    {"corpus/frames/det-link-b6-size-crc.lz4", "corpus/raw/deterministic.bin"},
    {"corpus/frames/det-ind-b7-bx.lz4", "corpus/raw/deterministic.bin"},
    {"corpus/frames/det-link-b7-crc.lz4", "corpus/raw/deterministic.bin"},
    {"corpus/frames/large-ind-b7-bx.lz4",
     "corpus/raw/deterministic-large.bin"},
    {"corpus/frames/large-link-b7-bx-crc.lz4",
     "corpus/raw/deterministic-large.bin"},
    {"corpus/frames/skippable-around.lz4", "corpus/raw/deterministic.bin"},
};

static void test_corpus_chunk_invariance(void) {
    const size_t chunks[] = {1, 2, 3, 7, 16, 64, 257, 4096, 65536};

    for (size_t pair_index = 0;
         pair_index < sizeof(CORPUS_PAIRS) / sizeof(CORPUS_PAIRS[0]);
         ++pair_index) {
        const char *frame_path = CORPUS_PAIRS[pair_index][0];
        const char *raw_path = CORPUS_PAIRS[pair_index][1];
        size_t frame_length = 0;
        size_t raw_length = 0;
        uint8_t *frame = read_file(frame_path, &frame_length);
        uint8_t *expected = read_file(raw_path, &raw_length);
        CHECK(frame != NULL);
        CHECK(expected != NULL);
        if (frame == NULL || expected == NULL)
            continue;

        ByteBuffer reference_output = {0};
        BlockRecorder reference_events;
        memset(&reference_events, 0, sizeof(reference_events));
        lz4f_report reference_report;
        CHECK_STATUS(decode_with_chunk(frame, frame_length, 1U << 30,
                                       &reference_output, &reference_events,
                                       &reference_report, 1),
                     LZ4F_OK);
        CHECK(reference_output.length == raw_length);
        CHECK(raw_length == 0 ||
              (reference_output.length == raw_length &&
               memcmp(reference_output.data, expected, raw_length) == 0));
        CHECK(reference_report.bytes_consumed == frame_length);
        CHECK(reference_report.blocks == reference_events.count);
        bb_free(&reference_output);

        for (size_t chunk_index = 0;
             chunk_index < sizeof(chunks) / sizeof(chunks[0]);
             ++chunk_index) {
            ByteBuffer output = {0};
            BlockRecorder recorder;
            memset(&recorder, 0, sizeof(recorder));
            lz4f_report report;
            lz4f_status status = decode_with_chunk(
                frame, frame_length, chunks[chunk_index], &output, &recorder,
                &report, 1);
            CHECK_STATUS(status, LZ4F_OK);
            CHECK(output.length == raw_length);
            CHECK(raw_length == 0 ||
                  (output.length == raw_length &&
                   memcmp(output.data, expected, raw_length) == 0));
            CHECK(events_equal(&recorder, &reference_events));
            CHECK(report.bytes_consumed == frame_length);
            bb_free(&output);
        }

        free(frame);
        free(expected);
    }

    size_t multi_length = 0;
    uint8_t *multi = read_file("corpus/frames/multi-frame.lz4", &multi_length);
    size_t det_length = 0;
    size_t tiny_length = 0;
    uint8_t *det = read_file("corpus/raw/deterministic.bin", &det_length);
    uint8_t *tiny = read_file("corpus/raw/tiny.bin", &tiny_length);
    CHECK(multi != NULL && det != NULL && tiny != NULL);
    if (multi && det && tiny) {
        ByteBuffer expected = {0};
        bb_append(&expected, det, det_length);
        bb_append(&expected, tiny, tiny_length);
        for (size_t chunk = 1; chunk <= 4096; chunk *= 7) {
            ByteBuffer output = {0};
            BlockRecorder recorder;
            memset(&recorder, 0, sizeof(recorder));
            lz4f_report report;
            CHECK_STATUS(decode_with_chunk(multi, multi_length, chunk, &output,
                                           &recorder, &report, 1),
                         LZ4F_OK);
            CHECK(output.length == expected.length);
            CHECK(memcmp(output.data, expected.data, expected.length) == 0);
            CHECK(report.frames == 2);
            bb_free(&output);
        }
        bb_free(&expected);
    }
    free(multi);
    free(det);
    free(tiny);
}

static void test_linked_cross_block(void) {
    uint8_t first[100];
    for (size_t i = 0; i < sizeof(first); ++i)
        first[i] = (uint8_t)i;

    uint8_t second_expected[23];
    for (size_t i = 0; i < 20; ++i)
        second_expected[i] = first[80 + i];
    memcpy(second_expected + 20, "XYZ", 3);

    uint8_t second_compressed[8] = {
        0x0F, 0x14, 0x00, 0x01, 0x30, 'X', 'Y', 'Z'};

    FrameWriter writer;
    frame_writer_begin(&writer, 4, 0, 1, 1, 0, 0);
    CHECK(frame_writer_add_raw_block(&writer, first, sizeof(first)));
    frame_writer_write_block_payload(&writer, second_compressed,
                                     sizeof(second_compressed), 0,
                                     second_expected, sizeof(second_expected));
    frame_writer_finish(&writer);

    uint8_t expected[123];
    memcpy(expected, first, sizeof(first));
    memcpy(expected + sizeof(first), second_expected, sizeof(second_expected));

    const size_t chunks[] = {1, 7, 4096};
    for (size_t i = 0; i < sizeof(chunks) / sizeof(chunks[0]); ++i) {
        ByteBuffer output = {0};
        BlockRecorder recorder;
        memset(&recorder, 0, sizeof(recorder));
        lz4f_report report;
        CHECK_STATUS(decode_with_chunk(writer.output.data,
                                       writer.output.length, chunks[i],
                                       &output, &recorder, &report, 1),
                     LZ4F_OK);
        CHECK(output.length == sizeof(expected));
        CHECK(memcmp(output.data, expected, sizeof(expected)) == 0);
        CHECK(recorder.count == 2);
        CHECK(recorder.events[0].decoded_size == 100);
        CHECK(recorder.events[1].decoded_size == 23);
        CHECK(recorder.events[1].compressed_size == sizeof(second_compressed));
        CHECK(recorder.events[1].block_index == 1);
        bb_free(&output);
    }
    bb_free(&writer.output);
}

static void test_linked_overlap_across_boundary(void) {
    uint8_t first[100];
    for (size_t i = 0; i < sizeof(first); ++i)
        first[i] = (uint8_t)i;

    uint8_t second_expected[101];
    for (size_t i = 0; i < 100; ++i)
        second_expected[i] = first[80 + (i % 20)];
    second_expected[100] = 'Q';

    ByteBuffer second_compressed = {0};
    CHECK(bb_u8(&second_compressed, 0x0F));
    CHECK(bb_u16le(&second_compressed, 20));
    CHECK(bb_u8(&second_compressed, 81));
    CHECK(bb_u8(&second_compressed, 0x10));
    CHECK(bb_u8(&second_compressed, 'Q'));

    FrameWriter writer;
    frame_writer_begin(&writer, 4, 0, 0, 1, 0, 0);
    CHECK(frame_writer_add_raw_block(&writer, first, sizeof(first)));
    frame_writer_write_block_payload(&writer, second_compressed.data,
                                     second_compressed.length, 0,
                                     second_expected, sizeof(second_expected));
    frame_writer_finish(&writer);

    ByteBuffer expected = {0};
    CHECK(bb_append(&expected, first, sizeof(first)));
    CHECK(bb_append(&expected, second_expected, sizeof(second_expected)));

    ByteBuffer output = {0};
    BlockRecorder recorder;
    memset(&recorder, 0, sizeof(recorder));
    lz4f_report report;
    CHECK_STATUS(decode_with_chunk(writer.output.data, writer.output.length, 3,
                                  &output, &recorder, &report, 1),
                 LZ4F_OK);
    CHECK(output.length == expected.length);
    CHECK(memcmp(output.data, expected.data, expected.length) == 0);

    bb_free(&output);
    bb_free(&expected);
    bb_free(&second_compressed);
    bb_free(&writer.output);
}

static void test_external_dictionary(void) {
    uint8_t dictionary[100];
    for (size_t i = 0; i < sizeof(dictionary); ++i)
        dictionary[i] = (uint8_t)i;

    uint8_t expected[24];
    for (size_t i = 0; i < 20; ++i)
        expected[i] = dictionary[80 + i];
    memcpy(expected + 20, "DICT", 4);

    /* token=0x0F, offset=20, match extension=1 => length 20; final "DICT". */
    uint8_t compressed[9] = {
        0x0F, 0x14, 0x00, 0x01, 0x40, 'D', 'I', 'C', 'T'};

    FrameWriter writer;
    frame_writer_begin(&writer, 4, 1, 0, 1, 0, 0);
    frame_writer_write_block_payload(&writer, compressed, sizeof(compressed),
                                     0, expected, sizeof(expected));
    frame_writer_finish(&writer);

    ChunkSource source_context = {writer.output.data, writer.output.length, 0, 3};
    lz4f_source source = {&source_context, chunk_source_read};
    ByteBuffer output = {0};
    lz4f_sink sink = {&output, memory_sink_write};
    BlockRecorder recorder;
    memset(&recorder, 0, sizeof(recorder));
    lz4f_options options;
    memset(&options, 0, sizeof(options));
    options.on_block = record_block;
    options.block_ctx = &recorder;
    options.require_lz4_frame = 1;
    options.dictionary = dictionary;
    options.dictionary_size = sizeof(dictionary);

    lz4f_report report;
    CHECK_STATUS(lz4f_decode(&source, &sink, &options, &report), LZ4F_OK);
    CHECK(output.length == 24);
    CHECK(memcmp(output.data, expected, sizeof(expected)) == 0);
    CHECK(recorder.count == 1);
    bb_free(&output);
    bb_free(&writer.output);
}

static void test_skippable_and_duplicate_blocks(void) {
    uint8_t payload[64];
    for (size_t i = 0; i < sizeof(payload); ++i)
        payload[i] = (uint8_t)(i * 7 + 1);

    ByteBuffer stream = {0};
    CHECK(frame_writer_skippable(&stream, 0, "metadata", 8));
    CHECK(frame_writer_skippable(&stream, 15, payload, sizeof(payload)));

    FrameWriter frame;
    uint8_t raw[1000];
    for (size_t i = 0; i < sizeof(raw); ++i)
        raw[i] = (uint8_t)(i * 13 + 5);
    ByteBuffer encoded = {0};
    CHECK(lz4_fixture_encode_block(raw, sizeof(raw), &encoded));

    frame_writer_begin(&frame, 7, 1, 0, 1, 0, 0);
    frame_writer_write_block_payload(&frame, encoded.data, encoded.length, 0,
                                     raw, sizeof(raw));
    frame_writer_write_block_payload(&frame, encoded.data, encoded.length, 0,
                                     raw, sizeof(raw));
    frame_writer_finish(&frame);
    CHECK(bb_append(&stream, frame.output.data, frame.output.length));

    ByteBuffer output = {0};
    BlockRecorder recorder;
    memset(&recorder, 0, sizeof(recorder));
    lz4f_report report;
    CHECK_STATUS(decode_with_chunk(stream.data, stream.length, 5, &output,
                                   &recorder, &report, 1),
                 LZ4F_OK);
    CHECK(report.skippable_frames == 2);
    CHECK(recorder.count == 2);
    CHECK(recorder.events[0].compressed_size == encoded.length);
    CHECK(recorder.events[1].compressed_size == encoded.length);
    CHECK(recorder.events[0].header_offset !=
          recorder.events[1].header_offset);
    CHECK(output.length == 2U * sizeof(raw));
    CHECK(memcmp(output.data, raw, sizeof(raw)) == 0);
    CHECK(memcmp(output.data + sizeof(raw), raw, sizeof(raw)) == 0);

    ByteBuffer skip_only = {0};
    CHECK(frame_writer_skippable(&skip_only, 3, payload, sizeof(payload)));
    ByteBuffer empty_output = {0};
    BlockRecorder empty_recorder;
    memset(&empty_recorder, 0, sizeof(empty_recorder));
    lz4f_report skip_report;
    CHECK_STATUS(decode_with_chunk(skip_only.data, skip_only.length, 11,
                                   &empty_output, &empty_recorder,
                                   &skip_report, 0),
                 LZ4F_OK);
    CHECK(skip_report.frames == 0);
    CHECK(skip_report.skippable_frames == 1);

    bb_free(&output);
    bb_free(&stream);
    bb_free(&skip_only);
    bb_free(&encoded);
    bb_free(&frame.output);
}

static void test_output_limit(void) {
    uint8_t raw[100000];
    memset(raw, 'A', sizeof(raw));
    ByteBuffer encoded = {0};
    CHECK(lz4_fixture_encode_block(raw, sizeof(raw), &encoded));

    FrameWriter writer;
    frame_writer_begin(&writer, 4, 1, 0, 0, 0, 0);
    frame_writer_write_block_payload(&writer, encoded.data, encoded.length, 0,
                                     raw, sizeof(raw));
    frame_writer_finish(&writer);

    ByteBuffer output = {0};
    BlockRecorder recorder;
    memset(&recorder, 0, sizeof(recorder));
    lz4f_report report;
    CHECK_STATUS(decode_with_chunk(writer.output.data, writer.output.length,
                                   64, &output, &recorder, &report, 1),
                 LZ4F_ERR_OUTPUT_LIMIT);
    CHECK(recorder.count == 0);

    bb_free(&output);
    bb_free(&encoded);
    bb_free(&writer.output);
}

static void test_truncation_and_failure_offsets(void) {
    const char *paths[] = {
        "corpus/frames/det-link-b4-bx.lz4",
        "corpus/frames/large-link-b7-bx-crc.lz4",
        "corpus/frames/det-ind-b7-bx.lz4",
        "corpus/frames/tiny-default.lz4",
        "corpus/frames/det-link-b5-nocrc.lz4",
    };
    const size_t chunk_sizes[] = {1, 7, 4096};

    for (size_t path_index = 0;
         path_index < sizeof(paths) / sizeof(paths[0]); ++path_index) {
        size_t frame_length = 0;
        uint8_t *frame = read_file(paths[path_index], &frame_length);
        CHECK(frame != NULL);
        if (frame == NULL)
            continue;

        ByteBuffer reference_output = {0};
        BlockRecorder reference_events;
        memset(&reference_events, 0, sizeof(reference_events));
        lz4f_report reference_report;
        CHECK_STATUS(decode_with_chunk(frame, frame_length, 65536,
                                       &reference_output, &reference_events,
                                       &reference_report, 1),
                     LZ4F_OK);
        bb_free(&reference_output);

        for (size_t event_index = 0;
             event_index < reference_events.count; ++event_index) {
            const lz4f_block_event *event = &reference_events.events[event_index];
            size_t payload_end =
                event->header_offset + 4U + event->compressed_size;
            size_t after_checksum =
                payload_end + (event->block_checksum_present ? 4U : 0U);
            size_t cuts[2] = {payload_end, after_checksum};

            for (size_t cut_index = 0; cut_index < 2; ++cut_index) {
                size_t cut = cuts[cut_index];
                lz4f_status first_status = LZ4F_OK;
                uint64_t first_offset = 0;
                lz4f_status first_error = LZ4F_OK;
                for (size_t chunk_index = 0;
                     chunk_index < sizeof(chunk_sizes) / sizeof(chunk_sizes[0]);
                     ++chunk_index) {
                    ByteBuffer output = {0};
                    BlockRecorder recorder;
                    memset(&recorder, 0, sizeof(recorder));
                    lz4f_report report;
                    lz4f_status status = decode_with_chunk(
                        frame, cut, chunk_sizes[chunk_index], &output,
                        &recorder, &report, 1);
                    CHECK(status != LZ4F_OK);
                    if (chunk_index == 0) {
                        first_status = status;
                        first_offset = report.error_offset;
                        first_error = report.status;
                    } else {
                        CHECK(status == first_status);
                        CHECK(report.error_offset == first_offset);
                        CHECK(report.status == first_error);
                    }
                    bb_free(&output);
                }

                if (event_index + 1 == reference_events.count &&
                    cut_index == 1) {
                    CHECK(first_status == LZ4F_ERR_TRUNCATED);
                    CHECK(first_offset == cut);
                }
            }
        }

        if (reference_report.content_checksums) {
            size_t cut = frame_length - 4;
            uint64_t first_offset = 0;
            lz4f_status first_status = LZ4F_OK;
            for (size_t chunk_index = 0;
                 chunk_index < sizeof(chunk_sizes) / sizeof(chunk_sizes[0]);
                 ++chunk_index) {
                ByteBuffer output = {0};
                BlockRecorder recorder;
                memset(&recorder, 0, sizeof(recorder));
                lz4f_report report;
                lz4f_status status = decode_with_chunk(
                    frame, cut, chunk_sizes[chunk_index], &output, &recorder,
                    &report, 1);
                CHECK_STATUS(status, LZ4F_ERR_TRUNCATED);
                CHECK(report.error_offset == cut);
                if (chunk_index == 0) {
                    first_offset = report.error_offset;
                    first_status = status;
                } else {
                    CHECK(report.error_offset == first_offset);
                    CHECK(status == first_status);
                }
                bb_free(&output);
            }

            uint8_t *corrupt = (uint8_t *)malloc(frame_length);
            CHECK(corrupt != NULL);
            if (corrupt != NULL) {
                memcpy(corrupt, frame, frame_length);
                corrupt[frame_length - 1] ^= 0xFFU;
                ByteBuffer output = {0};
                BlockRecorder recorder;
                memset(&recorder, 0, sizeof(recorder));
                lz4f_report report;
                CHECK_STATUS(decode_with_chunk(corrupt, frame_length, 7,
                                               &output, &recorder, &report,
                                               1),
                             LZ4F_ERR_CONTENT_CHECKSUM);
                CHECK(report.error_offset == frame_length - 4);
                bb_free(&output);
                free(corrupt);
            }
        }

        free(frame);
    }
}

static void test_memory_bounds(void) {
    const char *paths[] = {
        "corpus/frames/large-ind-b7-bx.lz4",
        "corpus/frames/large-link-b7-bx-crc.lz4",
    };
    for (size_t i = 0; i < sizeof(paths) / sizeof(paths[0]); ++i) {
        size_t length = 0;
        uint8_t *data = read_file(paths[i], &length);
        CHECK(data != NULL);
        if (data == NULL)
            continue;
        ByteBuffer output = {0};
        BlockRecorder recorder;
        memset(&recorder, 0, sizeof(recorder));
        lz4f_report report;
        CHECK_STATUS(decode_with_chunk(data, length, 65536, &output, &recorder,
                                       &report, 1),
                     LZ4F_OK);
        CHECK(report.max_block_size == 4U * 1024U * 1024U);
        double ratio = (double)report.peak_buffer_bytes /
                       (double)report.max_block_size;
        printf("memory %s peak=%llu max_block=%u ratio=%.4f\n", paths[i],
               (unsigned long long)report.peak_buffer_bytes,
               report.max_block_size, ratio);
        CHECK(ratio <= 1.2);
        bb_free(&output);
        free(data);
    }
}

static void test_arguments(void) {
    lz4f_report report;
    lz4f_report_init(&report);
    CHECK(lz4f_decode(NULL, NULL, NULL, &report) == LZ4F_ERR_ARGUMENT);

    uint8_t data[4] = {0};
    ChunkSource source_context = {data, sizeof(data), 0, 1};
    lz4f_source source = {&source_context, chunk_source_read};
    CHECK(lz4f_decode(&source, NULL, NULL, NULL) == LZ4F_ERR_ARGUMENT);
}

int main(int argc, char **argv) {
    const char *report_path = NULL;
    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--report") == 0 && i + 1 < argc)
            report_path = argv[++i];
    }

    test_xxh32_vectors();
    test_corpus_chunk_invariance();
    test_linked_cross_block();
    test_linked_overlap_across_boundary();
    test_external_dictionary();
    test_skippable_and_duplicate_blocks();
    test_output_limit();
    test_truncation_and_failure_offsets();
    test_memory_bounds();
    test_arguments();

    printf("lz4frame tests: %d checks, %d failures\n", g_checks, g_failures);
    if (report_path != NULL) {
        FILE *file = fopen(report_path, "w");
        if (file != NULL) {
            fprintf(file,
                    "{\"checks\":%d,\"failures\":%d,\"ok\":%s}\n",
                    g_checks, g_failures, g_failures == 0 ? "true" : "false");
            fclose(file);
        }
    }
    return g_failures == 0 ? 0 : 1;
}
