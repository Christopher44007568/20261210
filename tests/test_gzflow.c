#include "gzflow.h"
#include "gzflow_fixture.h"

#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_checks;
static int g_failures;

#define CHECK(condition, ...)                                                  \
    do {                                                                      \
        ++g_checks;                                                           \
        if (!(condition)) {                                                  \
            ++g_failures;                                                     \
            printf("FAIL %s:%d: ", __FILE__, __LINE__);                       \
            printf(__VA_ARGS__);                                              \
            printf("\n");                                                     \
        }                                                                     \
    } while (0)

#define CHECK_EQ_INT(actual, expected)                                         \
    CHECK((long long)(actual) == (long long)(expected),                        \
          "expected %lld, got %lld", (long long)(expected),                  \
          (long long)(actual))

typedef struct OutputCollector {
    uint8_t *data;
    size_t length;
    size_t capacity;
    size_t writes;
} OutputCollector;

static gzflow_status collector_write(void *context, const uint8_t *data,
                                    size_t size) {
    OutputCollector *output = (OutputCollector *)context;
    if (output->length + size > output->capacity) {
        size_t capacity = output->capacity == 0 ? 64 : output->capacity;
        while (capacity < output->length + size)
            capacity *= 2;
        uint8_t *buffer = realloc(output->data, capacity);
        if (buffer == NULL)
            return GZFLOW_ERR_ALLOC;
        output->data = buffer;
        output->capacity = capacity;
    }
    memcpy(output->data + output->length, data, size);
    output->length += size;
    ++output->writes;
    return GZFLOW_OK;
}

static void collector_reset(OutputCollector *output) {
    free(output->data);
    memset(output, 0, sizeof(*output));
}

static int bytes_equal(const uint8_t *actual, const uint8_t *expected,
                       size_t length) {
    return length == 0 || memcmp(actual, expected, length) == 0;
}

typedef struct RunResult {
    gzflow_status status;
    gzflow_report report;
    OutputCollector output;
    int member_callbacks;
    uint64_t last_callback_index;
} RunResult;

static void member_callback(void *context,
                            const gzflow_member_info *member) {
    RunResult *result = (RunResult *)context;
    ++result->member_callbacks;
    result->last_callback_index = member->index;
}

static void run_buffer(const uint8_t *input, size_t input_length,
                       size_t chunk_size, uint64_t random_seed,
                       int random_chunks, const uint8_t *dictionary,
                       size_t dictionary_length, int strict,
                       RunResult *result) {
    memset(result, 0, sizeof(*result));
    gzflow_memory_source memory_source;
    gzflow_memory_source_init(&memory_source, input, input_length, chunk_size,
                              random_seed, random_chunks);
    gzflow_source source = gzflow_memory_source_as_source(&memory_source);

    gzflow_sink sink;
    memset(&sink, 0, sizeof(sink));
    sink.ctx = &result->output;
    sink.write = collector_write;

    gzflow_options options;
    memset(&options, 0, sizeof(options));
    options.strict_verified_publish = strict;
    options.dictionary = dictionary;
    options.dictionary_size = dictionary_length;
    options.on_member = member_callback;
    options.member_ctx = result;

    gzflow_report_init(&result->report);
    result->status =
        gzflow_decode(&source, &sink, &options, &result->report);
}

static void run_null_sink(const uint8_t *input, size_t input_length,
                          size_t chunk_size, int strict, RunResult *result) {
    memset(result, 0, sizeof(*result));
    gzflow_memory_source memory_source;
    gzflow_memory_source_init(&memory_source, input, input_length, chunk_size,
                             0, 0);
    gzflow_source source = gzflow_memory_source_as_source(&memory_source);
    gzflow_options options;
    memset(&options, 0, sizeof(options));
    options.strict_verified_publish = strict;
    gzflow_report_init(&result->report);
    result->status = gzflow_decode(&source, NULL, &options, &result->report);
}

static void result_cleanup(RunResult *result) {
    gzflow_report_free(&result->report);
    collector_reset(&result->output);
}

static int member_equal(const gzflow_member_info *a,
                        const gzflow_member_info *b) {
    return a->index == b->index && a->header_offset == b->header_offset &&
           a->payload_offset == b->payload_offset &&
           a->trailer_offset == b->trailer_offset &&
           a->member_end_offset == b->member_end_offset &&
           a->deflate_bytes == b->deflate_bytes &&
           a->output_bytes == b->output_bytes &&
           a->expected_checksum == b->expected_checksum &&
           a->actual_checksum == b->actual_checksum &&
           a->dictionary_id == b->dictionary_id &&
           a->format == b->format && a->flags == b->flags &&
           a->has_dictionary == b->has_dictionary;
}

static void fill_deterministic(uint8_t *buffer, size_t length, int kind) {
    uint64_t state = 0x123456789ABCDEF0ULL ^
                     (uint64_t)(unsigned)kind * 0x9E3779B97F4A7C15ULL;
    for (size_t i = 0; i < length; ++i) {
        if (kind == 0) {
            buffer[i] = (uint8_t)(i * 31U + 7U);
        } else if (kind == 1) {
            static const uint8_t phrase[] =
                "the quick brown fox jumps over the lazy dog 0123456789 ";
            buffer[i] = phrase[i % (sizeof(phrase) - 1)];
        } else {
            state = state * 6364136223846793005ULL + 1442695040888963407ULL;
            buffer[i] = (uint8_t)(state >> 33);
        }
    }
}

static void check_chunk_equivalence(const uint8_t *encoded, size_t encoded_length,
                                   const uint8_t *expected,
                                   size_t expected_length,
                                   const char *label) {
    static const size_t chunk_sizes[] = {1, 2, 3, 5, 7, 13, 64, 257, 4096};
    RunResult baseline;
    run_buffer(encoded, encoded_length, 4096, 0, 0, NULL, 0, 1, &baseline);
    CHECK(baseline.status == GZFLOW_OK, "%s baseline status %s: %s", label,
          gzflow_status_name(baseline.status), baseline.report.message);
    CHECK(baseline.output.length == expected_length &&
              bytes_equal(baseline.output.data, expected, expected_length),
          "%s baseline output mismatch", label);
    CHECK(baseline.member_callbacks == (int)baseline.report.member_count,
          "%s member callback count", label);

    for (size_t i = 0; i < sizeof(chunk_sizes) / sizeof(chunk_sizes[0]); ++i) {
        RunResult current;
        run_buffer(encoded, encoded_length, chunk_sizes[i], 0, 0, NULL, 0, 1,
                   &current);
        CHECK(current.status == GZFLOW_OK, "%s chunk %zu status %s: %s", label,
              chunk_sizes[i], gzflow_status_name(current.status),
              current.report.message);
        CHECK(current.output.length == expected_length &&
                  bytes_equal(current.output.data, expected,
                              expected_length),
              "%s chunk %zu output mismatch", label, chunk_sizes[i]);
        CHECK(current.report.member_count == baseline.report.member_count,
              "%s chunk %zu member count", label, chunk_sizes[i]);
        CHECK(current.member_callbacks == baseline.member_callbacks,
              "%s chunk %zu callback count", label, chunk_sizes[i]);
        for (uint64_t m = 0; m < current.report.member_count; ++m) {
            CHECK(member_equal(&current.report.members[m],
                               &baseline.report.members[m]),
                  "%s chunk %zu member %llu division/checksum mismatch", label,
                  chunk_sizes[i], (unsigned long long)m);
        }
        result_cleanup(&current);
    }

    static const uint64_t seeds[] = {1, 2, 3, 42, 0xDEADBEEFULL};
    for (size_t i = 0; i < sizeof(seeds) / sizeof(seeds[0]); ++i) {
        RunResult current;
        run_buffer(encoded, encoded_length, 0, seeds[i], 1, NULL, 0, 1,
                   &current);
        CHECK(current.status == GZFLOW_OK, "%s random seed %llu status %s: %s",
              label, (unsigned long long)seeds[i],
              gzflow_status_name(current.status), current.report.message);
        CHECK(current.output.length == expected_length &&
                  bytes_equal(current.output.data, expected,
                              expected_length),
              "%s random seed %llu output mismatch", label,
              (unsigned long long)seeds[i]);
        CHECK(current.report.member_count == baseline.report.member_count,
              "%s random seed %llu member count", label,
              (unsigned long long)seeds[i]);
        for (uint64_t m = 0; m < current.report.member_count; ++m)
            CHECK(member_equal(&current.report.members[m],
                               &baseline.report.members[m]),
                  "%s random seed %llu member %llu mismatch", label,
                  (unsigned long long)seeds[i], (unsigned long long)m);
        result_cleanup(&current);
    }

    RunResult streaming;
    run_buffer(encoded, encoded_length, 1, 0, 0, NULL, 0, 0, &streaming);
    CHECK(streaming.status == GZFLOW_OK, "%s one-pass status %s: %s", label,
          gzflow_status_name(streaming.status), streaming.report.message);
    CHECK(streaming.output.length == expected_length &&
              bytes_equal(streaming.output.data, expected, expected_length),
          "%s one-pass output mismatch", label);
    result_cleanup(&streaming);
    result_cleanup(&baseline);
}

static void test_single_formats(void) {
    struct Case {
        const char *name;
        size_t size;
        int kind;
        int zlib;
    } cases[] = {
        {"empty", 0, 0, 0},
        {"tiny", 16, 0, 0},
        {"repeated", 8192, 1, 0},
        {"mixed", 24577, 2, 0},
        {"zlib-tiny", 128, 1, 1},
        {"zlib-mixed", 20000, 2, 1},
    };

    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        uint8_t *payload = malloc(cases[i].size == 0 ? 1 : cases[i].size);
        CHECK(payload != NULL, "payload allocation");
        fill_deterministic(payload, cases[i].size, cases[i].kind);

        GzBuffer encoded;
        gz_buffer_init(&encoded);
        int ok = cases[i].zlib
                     ? gz_fixture_make_zlib(payload, cases[i].size, 6, &encoded)
                     : gz_fixture_make_gzip(payload, cases[i].size, 6,
                                           &encoded);
        CHECK(ok, "%s fixture encoding", cases[i].name);
        check_chunk_equivalence(encoded.data, encoded.length, payload,
                                cases[i].size, cases[i].name);

        RunResult info;
        run_null_sink(encoded.data, encoded.length, 4096, 1, &info);
        CHECK(info.status == GZFLOW_OK, "%s null sink decode: %s",
              cases[i].name, info.report.message);
        CHECK(info.report.peak_window_bytes == GZFLOW_WINDOW_BYTES,
              "%s window accounting", cases[i].name);
        CHECK(info.report.peak_decoder_bytes <=
                  6ULL * GZFLOW_WINDOW_BYTES / 5,
              "%s auxiliary state %zu exceeds 1.2 window", cases[i].name,
              info.report.peak_decoder_bytes);
        result_cleanup(&info);

        gz_buffer_free(&encoded);
        free(payload);
    }
}

static void test_concatenated_members(void) {
    uint8_t payload_a[123];
    uint8_t payload_b[9000];
    uint8_t payload_c[30000];
    fill_deterministic(payload_a, sizeof(payload_a), 0);
    fill_deterministic(payload_b, sizeof(payload_b), 1);
    fill_deterministic(payload_c, sizeof(payload_c), 2);

    GzBuffer a, b, c, concatenated, expected;
    gz_buffer_init(&a);
    gz_buffer_init(&b);
    gz_buffer_init(&c);
    gz_buffer_init(&concatenated);
    gz_buffer_init(&expected);
    CHECK(gz_fixture_make_gzip(payload_a, sizeof(payload_a), 6, &a), "gzip a");
    CHECK(gz_fixture_make_zlib(payload_b, sizeof(payload_b), 6, &b), "zlib b");
    CHECK(gz_fixture_make_gzip(payload_c, sizeof(payload_c), 9, &c), "gzip c");
    GzBuffer parts[3] = {a, b, c};
    CHECK(gz_fixture_concat(parts, 3, &concatenated), "concat");
    CHECK(gz_buffer_append(&expected, payload_a, sizeof(payload_a)),
          "expected a");
    CHECK(gz_buffer_append(&expected, payload_b, sizeof(payload_b)),
          "expected b");
    CHECK(gz_buffer_append(&expected, payload_c, sizeof(payload_c)),
          "expected c");

    check_chunk_equivalence(concatenated.data, concatenated.length,
                            expected.data, expected.length, "three-members");

    RunResult result;
    run_buffer(concatenated.data, concatenated.length, 1, 0, 0, NULL, 0, 1,
               &result);
    CHECK(result.status == GZFLOW_OK, "concat byte decode: %s",
          result.report.message);
    CHECK(result.report.member_count == 3, "concat member count");
    CHECK(result.member_callbacks == 3, "concat callbacks");
    CHECK(result.report.members[0].format == 1, "member0 gzip");
    CHECK(result.report.members[1].format == 2, "member1 zlib");
    CHECK(result.report.members[2].format == 1, "member2 gzip");
    for (uint64_t i = 0; i < 2; ++i) {
        CHECK(result.report.members[i].member_end_offset ==
                  result.report.members[i + 1].header_offset,
              "contiguous member boundary %llu", (unsigned long long)i);
    }
    CHECK(result.report.output_bytes == expected.length, "concat output bytes");
    result_cleanup(&result);

    GzBuffer empty_members;
    gz_buffer_init(&empty_members);
    for (int i = 0; i < 64; ++i) {
        GzBuffer empty;
        gz_buffer_init(&empty);
        CHECK(gz_fixture_make_gzip(NULL, 0, 6, &empty), "empty member");
        CHECK(gz_buffer_append(&empty_members, empty.data, empty.length),
              "append empty member");
        gz_buffer_free(&empty);
    }
    RunResult many;
    run_buffer(empty_members.data, empty_members.length, 7, 123, 1, NULL, 0, 1,
               &many);
    CHECK(many.status == GZFLOW_OK, "64 empty members: %s",
          many.report.message);
    CHECK(many.report.member_count == 64, "64 empty member count");
    CHECK(many.output.length == 0, "64 empty output");
    CHECK(many.member_callbacks == 64, "64 empty callbacks");
    result_cleanup(&many);
    gz_buffer_free(&empty_members);

    gz_buffer_free(&expected);
    gz_buffer_free(&concatenated);
    gz_buffer_free(&c);
    gz_buffer_free(&b);
    gz_buffer_free(&a);
}

typedef struct DictionaryProviderContext {
    const uint8_t *dictionary;
    size_t dictionary_size;
    uint32_t wanted_id;
    int calls;
} DictionaryProviderContext;

static gzflow_status dictionary_provider(void *context, uint32_t dictionary_id,
                                        const uint8_t **dictionary,
                                        size_t *dictionary_size) {
    DictionaryProviderContext *provider =
        (DictionaryProviderContext *)context;
    ++provider->calls;
    CHECK(dictionary_id == provider->wanted_id, "provider dict id");
    *dictionary = provider->dictionary;
    *dictionary_size = provider->dictionary_size;
    return GZFLOW_OK;
}

static void test_dictionary_dependency(void) {
    static const uint8_t dictionary[] =
        "preset dictionary for gzflow dependency tests: repeated window "
        "content 0123456789 abcdefghijklmnopqrstuvwxyz. ";
    uint8_t payload[5000];
    for (size_t i = 0; i < sizeof(payload); ++i) {
        size_t dictionary_offset = i % (sizeof(dictionary) - 1);
        payload[i] = dictionary[dictionary_offset];
    }

    GzBuffer encoded;
    gz_buffer_init(&encoded);
    CHECK(gz_fixture_make_zlib_dictionary(payload, sizeof(payload),
                                           dictionary, sizeof(dictionary) - 1,
                                           &encoded),
          "dictionary fixture");
    uint32_t dictionary_id = gz_fixture_adler32(dictionary,
                                                 sizeof(dictionary) - 1);

    RunResult correct;
    run_buffer(encoded.data, encoded.length, 1, 0, 0, dictionary,
               sizeof(dictionary) - 1, 1, &correct);
    CHECK(correct.status == GZFLOW_OK, "correct dictionary: %s",
          correct.report.message);
    CHECK(correct.output.length == sizeof(payload) &&
              bytes_equal(correct.output.data, payload, sizeof(payload)),
          "dictionary output");
    CHECK(correct.report.members[0].has_dictionary == 1, "dict flag");
    CHECK(correct.report.members[0].dictionary_id == dictionary_id,
          "dict id recorded");
    result_cleanup(&correct);

    RunResult missing;
    run_buffer(encoded.data, encoded.length, 7, 0, 0, NULL, 0, 1, &missing);
    CHECK(missing.status == GZFLOW_ERR_DICTIONARY, "missing dictionary status");
    CHECK(missing.output.length == 0 && missing.output.writes == 0,
          "missing dictionary publishes nothing");
    result_cleanup(&missing);

    uint8_t wrong_dictionary[sizeof(dictionary)];
    memcpy(wrong_dictionary, dictionary, sizeof(dictionary));
    wrong_dictionary[0] ^= 0xFF;
    RunResult wrong;
    run_buffer(encoded.data, encoded.length, 7, 0, 0, wrong_dictionary,
               sizeof(dictionary) - 1, 1, &wrong);
    CHECK(wrong.status == GZFLOW_ERR_DICTIONARY, "wrong dictionary status");
    CHECK(wrong.output.length == 0, "wrong dictionary publishes nothing");
    result_cleanup(&wrong);

    gzflow_report provider_report;
    gzflow_report_init(&provider_report);
    gzflow_memory_source memory_source;
    gzflow_memory_source_init(&memory_source, encoded.data, encoded.length, 3,
                              7, 1);
    gzflow_source source = gzflow_memory_source_as_source(&memory_source);
    OutputCollector output;
    memset(&output, 0, sizeof(output));
    gzflow_sink sink = {&output, collector_write};
    DictionaryProviderContext provider_context = {
        dictionary, sizeof(dictionary) - 1, dictionary_id, 0};
    gzflow_options options;
    memset(&options, 0, sizeof(options));
    options.strict_verified_publish = 1;
    options.dictionary_provider = dictionary_provider;
    options.dictionary_ctx = &provider_context;
    gzflow_status status =
        gzflow_decode(&source, &sink, &options, &provider_report);
    CHECK(status == GZFLOW_OK, "provider dictionary: %s",
          provider_report.message);
    CHECK(provider_context.calls >= 1, "provider called");
    CHECK(output.length == sizeof(payload) &&
              bytes_equal(output.data, payload, sizeof(payload)),
          "provider output");
    gzflow_report_free(&provider_report);
    collector_reset(&output);
    gz_buffer_free(&encoded);
}

static void test_truncation(void) {
    uint8_t payload[2048];
    fill_deterministic(payload, sizeof(payload), 1);
    GzBuffer gzip;
    gz_buffer_init(&gzip);
    CHECK(gz_fixture_make_gzip(payload, sizeof(payload), 6, &gzip), "gzip");

    RunResult empty_input;
    run_buffer(NULL, 0, 1, 0, 0, NULL, 0, 1, &empty_input);
    CHECK(empty_input.status == GZFLOW_ERR_NO_MEMBER, "empty input status");
    result_cleanup(&empty_input);

    static const size_t cuts[] = {1, 2, 9, 10, 35, 43};
    for (size_t i = 0; i < sizeof(cuts) / sizeof(cuts[0]); ++i) {
        size_t cut = cuts[i];
        if (cut >= gzip.length)
            continue;
        RunResult cut1, cut7;
        run_buffer(gzip.data, cut, 1, 0, 0, NULL, 0, 1, &cut1);
        run_buffer(gzip.data, cut, 7, 0, 0, NULL, 0, 1, &cut7);
        CHECK(cut1.status != GZFLOW_OK, "gzip prefix %zu must fail", cut);
        CHECK(cut7.status != GZFLOW_OK, "gzip prefix %zu chunk7 must fail",
              cut);
        CHECK(cut1.output.length == 0 && cut1.output.writes == 0,
              "gzip prefix %zu publishes nothing", cut);
        CHECK(cut1.status == cut7.status,
              "prefix %zu status parity: %s vs %s", cut,
              gzflow_status_name(cut1.status),
              gzflow_status_name(cut7.status));
        CHECK(cut1.report.error_offset == cut7.report.error_offset,
              "prefix %zu error offset parity", cut);
        result_cleanup(&cut1);
        result_cleanup(&cut7);
    }

    for (size_t cut = 1; cut < gzip.length; ++cut) {
        RunResult prefix;
        run_buffer(gzip.data, cut, 1, 0, 0, NULL, 0, 1, &prefix);
        CHECK(prefix.status != GZFLOW_OK, "every prefix %zu fails", cut);
        CHECK(prefix.output.length == 0, "prefix %zu no output", cut);
        result_cleanup(&prefix);
    }

    GzBuffer zlib;
    gz_buffer_init(&zlib);
    CHECK(gz_fixture_make_zlib(payload, sizeof(payload), 6, &zlib), "zlib");
    const size_t zcuts[] = {1, 2, 3, zlib.length - 1};
    for (size_t i = 0; i < sizeof(zcuts) / sizeof(zcuts[0]); ++i) {
        size_t cut = zcuts[i];
        if (cut >= zlib.length)
            continue;
        RunResult prefix;
        run_buffer(zlib.data, cut, 3, 99, 1, NULL, 0, 1, &prefix);
        CHECK(prefix.status != GZFLOW_OK, "zlib prefix %zu fails", cut);
        CHECK(prefix.output.length == 0, "zlib prefix %zu no output", cut);
        result_cleanup(&prefix);
    }

    gz_buffer_free(&zlib);
    gz_buffer_free(&gzip);
}

static void test_checksum_and_bad_member_isolation(void) {
    uint8_t payload[4096];
    fill_deterministic(payload, sizeof(payload), 2);

    GzBuffer gzip;
    gz_buffer_init(&gzip);
    CHECK(gz_fixture_make_gzip(payload, sizeof(payload), 6, &gzip), "gzip");

    GzBuffer bad_crc = gzip;
    bad_crc.data = malloc(gzip.length);
    CHECK(bad_crc.data != NULL, "copy gzip");
    memcpy(bad_crc.data, gzip.data, gzip.length);
    bad_crc.data[gzip.length - 8] ^= 0x01;
    RunResult crc_error;
    run_buffer(bad_crc.data, bad_crc.length, 1, 0, 0, NULL, 0, 1, &crc_error);
    CHECK(crc_error.status == GZFLOW_ERR_CHECKSUM, "gzip CRC corruption status");
    CHECK(crc_error.output.length == 0 && crc_error.output.writes == 0,
          "CRC-bad member publishes no bytes");
    CHECK(crc_error.report.expected_checksum !=
              crc_error.report.actual_checksum,
          "CRC report values differ");
    result_cleanup(&crc_error);

    GzBuffer bad_size = gzip;
    bad_size.data = malloc(gzip.length);
    memcpy(bad_size.data, gzip.data, gzip.length);
    bad_size.data[gzip.length - 1] ^= 0xFF;
    RunResult size_error;
    run_buffer(bad_size.data, bad_size.length, 7, 0, 0, NULL, 0, 1,
               &size_error);
    CHECK(size_error.status == GZFLOW_ERR_LENGTH, "ISIZE corruption status");
    CHECK(size_error.output.length == 0, "ISIZE-bad member publishes nothing");
    result_cleanup(&size_error);

    GzBuffer bad_payload = gzip;
    bad_payload.data = malloc(gzip.length);
    memcpy(bad_payload.data, gzip.data, gzip.length);
    bad_payload.data[16] ^= 0x80;
    RunResult payload_error;
    run_buffer(bad_payload.data, bad_payload.length, 5, 0, 0, NULL, 0, 1,
               &payload_error);
    CHECK(payload_error.status != GZFLOW_OK, "corrupt DEFLATE payload fails");
    CHECK(payload_error.output.length == 0, "corrupt payload publishes nothing");
    result_cleanup(&payload_error);

    GzBuffer valid_second;
    gz_buffer_init(&valid_second);
    uint8_t second_payload[777];
    fill_deterministic(second_payload, sizeof(second_payload), 1);
    CHECK(gz_fixture_make_gzip(second_payload, sizeof(second_payload), 9,
                               &valid_second),
          "second valid member");
    GzBuffer bad_then_good;
    gz_buffer_init(&bad_then_good);
    CHECK(gz_buffer_append(&bad_then_good, bad_crc.data, bad_crc.length),
          "append bad member");
    CHECK(gz_buffer_append(&bad_then_good, valid_second.data,
                           valid_second.length),
          "append good member");
    RunResult isolation;
    run_buffer(bad_then_good.data, bad_then_good.length, 1, 0, 0, NULL, 0, 1,
               &isolation);
    CHECK(isolation.status == GZFLOW_ERR_CHECKSUM,
          "bad-first concat reports checksum");
    CHECK(isolation.output.length == 0 && isolation.output.writes == 0,
          "bad-first stream publishes no later valid output");
    CHECK(isolation.report.member_count == 0,
          "bad member is not recorded as completed");
    CHECK(isolation.member_callbacks == 0, "no member callback after bad head");
    CHECK(isolation.report.error_offset == bad_crc.length - 8,
          "error stays at first bad trailer");
    result_cleanup(&isolation);

    GzBuffer bad_magic = gzip;
    bad_magic.data = malloc(gzip.length);
    CHECK(bad_magic.data != NULL, "bad magic copy");
    memcpy(bad_magic.data, gzip.data, gzip.length);
    bad_magic.data[0] = 0x00;
    GzBuffer bad_magic_then_good;
    gz_buffer_init(&bad_magic_then_good);
    CHECK(gz_buffer_append(&bad_magic_then_good, bad_magic.data,
                           bad_magic.length),
          "append bad magic member");
    CHECK(gz_buffer_append(&bad_magic_then_good, valid_second.data,
                           valid_second.length),
          "append valid after bad magic");
    RunResult magic_isolation;
    run_buffer(bad_magic_then_good.data, bad_magic_then_good.length, 3, 0, 0,
               NULL, 0, 1, &magic_isolation);
    CHECK(magic_isolation.status == GZFLOW_ERR_MAGIC, "bad magic status");
    CHECK(magic_isolation.output.length == 0, "bad magic no output");
    CHECK(magic_isolation.report.member_count == 0, "bad magic no members");
    result_cleanup(&magic_isolation);

    GzBuffer zlib;
    gz_buffer_init(&zlib);
    CHECK(gz_fixture_make_zlib(payload, sizeof(payload), 6, &zlib), "zlib");
    GzBuffer bad_zlib = zlib;
    bad_zlib.data = malloc(zlib.length);
    memcpy(bad_zlib.data, zlib.data, zlib.length);
    bad_zlib.data[zlib.length - 4] ^= 0xFF;
    RunResult zlib_crc;
    run_buffer(bad_zlib.data, bad_zlib.length, 11, 0, 0, NULL, 0, 1,
               &zlib_crc);
    CHECK(zlib_crc.status == GZFLOW_ERR_CHECKSUM, "zlib Adler corruption");
    CHECK(zlib_crc.output.length == 0, "bad zlib publishes nothing");
    result_cleanup(&zlib_crc);

    gz_buffer_free(&bad_zlib);
    gz_buffer_free(&bad_magic);
    gz_buffer_free(&bad_magic_then_good);
    gz_buffer_free(&bad_then_good);
    gz_buffer_free(&valid_second);
    gz_buffer_free(&bad_payload);
    gz_buffer_free(&bad_size);
    gz_buffer_free(&bad_crc);
    gz_buffer_free(&zlib);
    gz_buffer_free(&gzip);
}

static gzflow_status failing_sink_write(void *context, const uint8_t *data,
                                         size_t size) {
    (void)context;
    (void)data;
    (void)size;
    return GZFLOW_ERR_SINK;
}

static void test_api_and_sink(void) {
    uint8_t payload[64];
    fill_deterministic(payload, sizeof(payload), 0);
    GzBuffer encoded;
    gz_buffer_init(&encoded);
    CHECK(gz_fixture_make_gzip(payload, sizeof(payload), 6, &encoded), "encode");

    gzflow_report report;
    gzflow_report_init(&report);
    gzflow_status status = gzflow_decode(NULL, NULL, NULL, &report);
    CHECK(status == GZFLOW_ERR_ARGUMENT, "null source");
    gzflow_report_free(&report);

    gzflow_memory_source memory_source;
    gzflow_memory_source_init(&memory_source, encoded.data, encoded.length, 1, 0,
                             0);
    gzflow_source source = gzflow_memory_source_as_source(&memory_source);
    gzflow_sink bad_sink = {NULL, failing_sink_write};
    gzflow_options options;
    memset(&options, 0, sizeof(options));
    options.strict_verified_publish = 1;
    gzflow_report_init(&report);
    status = gzflow_decode(&source, &bad_sink, &options, &report);
    CHECK(status == GZFLOW_ERR_SINK, "sink failure propagated");
    gzflow_report_free(&report);
    gz_buffer_free(&encoded);
}

static void test_gzip_header_options(void) {
    static const uint8_t payload[] = "gzip optional header coverage";
    GzBuffer raw;
    gz_buffer_init(&raw);
    CHECK(gz_fixture_deflate(payload, sizeof(payload) - 1, 6, -15, NULL, 0,
                             &raw),
          "raw deflate for optional header");

    GzBuffer header;
    gz_buffer_init(&header);
    const uint8_t fixed[10] = {0x1F, 0x8B, 0x08, 0x1E, 0x44, 0x33,
                                0x22, 0x11, 0x02, 0x03};
    const uint8_t extra[] = {0xAA, 0xBB, 0xCC};
    CHECK(gz_buffer_append(&header, fixed, sizeof(fixed)), "fixed gzip header");
    CHECK(gz_buffer_append_u8(&header, 3), "FEXTRA length low");
    CHECK(gz_buffer_append_u8(&header, 0), "FEXTRA length high");
    CHECK(gz_buffer_append(&header, extra, sizeof(extra)), "FEXTRA payload");
    CHECK(gz_buffer_append(&header, "gzflow-name", 11), "FNAME");
    CHECK(gz_buffer_append_u8(&header, 0), "FNAME NUL");
    CHECK(gz_buffer_append(&header, "header comment", 14), "FCOMMENT");
    CHECK(gz_buffer_append_u8(&header, 0), "FCOMMENT NUL");

    uint16_t header_crc = (uint16_t)(gz_fixture_crc32(header.data,
                                                      header.length) &
                                     0xFFFFU);
    GzBuffer encoded;
    gz_buffer_init(&encoded);
    CHECK(gz_buffer_append(&encoded, header.data, header.length), "header");
    CHECK(gz_buffer_append_u8(&encoded, (uint8_t)header_crc),
          "header crc low");
    CHECK(gz_buffer_append_u8(&encoded, (uint8_t)(header_crc >> 8)),
          "header crc high");
    CHECK(gz_buffer_append(&encoded, raw.data, raw.length), "raw deflate");
    CHECK(gz_buffer_append_le32(&encoded,
                                gz_fixture_crc32(payload, sizeof(payload) - 1)),
          "payload crc");
    CHECK(gz_buffer_append_le32(&encoded, (uint32_t)(sizeof(payload) - 1)),
          "isize");

    RunResult valid;
    run_buffer(encoded.data, encoded.length, 1, 0, 0, NULL, 0, 1, &valid);
    CHECK(valid.status == GZFLOW_OK, "optional gzip header: %s",
          valid.report.message);
    CHECK(valid.output.length == sizeof(payload) - 1 &&
              bytes_equal(valid.output.data, payload, sizeof(payload) - 1),
          "optional header output");
    CHECK(valid.report.members[0].payload_offset == header.length + 2,
          "optional header payload offset");
    result_cleanup(&valid);

    GzBuffer bad_header_crc = encoded;
    bad_header_crc.data = malloc(encoded.length);
    CHECK(bad_header_crc.data != NULL, "header crc copy");
    memcpy(bad_header_crc.data, encoded.data, encoded.length);
    bad_header_crc.data[header.length] ^= 0xFF;
    RunResult bad_crc;
    run_buffer(bad_header_crc.data, bad_header_crc.length, 3, 0, 0, NULL, 0, 1,
               &bad_crc);
    CHECK(bad_crc.status == GZFLOW_ERR_HEADER_CHECKSUM,
          "gzip FHCRC corruption status");
    CHECK(bad_crc.output.length == 0, "bad FHCRC publishes nothing");
    result_cleanup(&bad_crc);

    gz_buffer_free(&bad_header_crc);
    gz_buffer_free(&encoded);
    gz_buffer_free(&header);
    gz_buffer_free(&raw);
}

static int write_report_file(const char *path) {
    if (path == NULL)
        return 0;
    FILE *file = fopen(path, "w");
    if (file == NULL)
        return 1;
    fprintf(file,
            "{\n  \"ok\": %s,\n  \"checks\": %d,\n  \"failures\": %d\n}\n",
            g_failures == 0 ? "true" : "false", g_checks, g_failures);
    fclose(file);
    return 0;
}

int main(int argc, char **argv) {
    const char *report_path = NULL;
    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--report") == 0 && i + 1 < argc)
            report_path = argv[++i];
        else if (strcmp(argv[i], "-h") == 0 || strcmp(argv[i], "--help") == 0) {
            printf("usage: %s [--report PATH]\n", argv[0]);
            return 0;
        }
    }

    test_single_formats();
    test_concatenated_members();
    test_dictionary_dependency();
    test_truncation();
    test_checksum_and_bad_member_isolation();
    test_gzip_header_options();
    test_api_and_sink();

    printf("gzflow tests: %d checks, %d failures\n", g_checks, g_failures);
    if (write_report_file(report_path) != 0) {
        fprintf(stderr, "cannot write report %s\n", report_path);
        return 2;
    }
    return g_failures == 0 ? 0 : 1;
}
