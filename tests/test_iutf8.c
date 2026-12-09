#include "iutf8.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int failures = 0;
static int checks = 0;

#define CHECK(condition, message) do { \
    ++checks; \
    if (!(condition)) { \
        ++failures; \
        printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, message); \
    } \
} while (0)

typedef struct event_list {
    iutf8_event *items;
    size_t length;
    size_t capacity;
} event_list;

static int collect_event(void *user_data, const iutf8_event *event) {
    event_list *list = user_data;
    if (list->length == list->capacity) {
        size_t new_capacity = list->capacity == 0 ? 64 : list->capacity * 2;
        iutf8_event *items = realloc(list->items,
                                     new_capacity * sizeof(*items));
        if (items == NULL) {
            return 99;
        }
        list->items = items;
        list->capacity = new_capacity;
    }
    list->items[list->length++] = *event;
    return 0;
}

static void event_list_init(event_list *list) {
    memset(list, 0, sizeof(*list));
}

static void event_list_free(event_list *list) {
    free(list->items);
    memset(list, 0, sizeof(*list));
}

static uint64_t test_xorshift(uint64_t *state) {
    uint64_t value = *state;
    if (value == 0) {
        value = 0x123456789ABCDEF0ULL;
    }
    value ^= value << 13;
    value ^= value >> 7;
    value ^= value << 17;
    *state = value;
    return value;
}

static int run_with_chunk(const uint8_t *data, size_t length, int bom_policy,
                          size_t chunk_size, int random_chunks, uint64_t seed,
                          event_list *output) {
    iutf8_decoder decoder;
    iutf8_decoder_init(&decoder, bom_policy);
    uint64_t state = seed;
    size_t offset = 0;
    int result = 0;

    if (chunk_size == 0 && !random_chunks) {
        result = iutf8_decoder_feed(&decoder, data, length, collect_event,
                                    output);
    } else {
        while (offset < length && result == 0) {
            size_t wanted = chunk_size;
            if (random_chunks) {
                wanted = 1U + (size_t)(test_xorshift(&state) % 17U);
            }
            size_t available = length - offset;
            size_t count = wanted < available ? wanted : available;
            result = iutf8_decoder_feed(&decoder, data + offset, count,
                                        collect_event, output);
            offset += count;
        }
    }
    if (result == 0) {
        result = iutf8_decoder_finish(&decoder, collect_event, output);
    }
    return result;
}

static const iutf8_event *find_event(const event_list *list, uint32_t type,
                                     uint64_t offset) {
    for (size_t index = 0; index < list->length; ++index) {
        if (list->items[index].type == type &&
            list->items[index].offset == offset) {
            return &list->items[index];
        }
    }
    return NULL;
}

static void test_known_vectors(void) {
    const uint8_t input[] = {
        0xEF, 0xBB, 0xBF, 0x41, 0xE2, 0x82, 0xAC, 0x20,
        0x65, 0xCC, 0x81, 0xF0, 0x9F, 0x98, 0x80
    };
    event_list events;
    event_list_init(&events);
    int rc = run_with_chunk(input, sizeof(input), IUTF8_BOM_STRIP_FIRST, 1, 0,
                            1, &events);
    CHECK(rc == 0, "byte-wise known vector feed");
    CHECK(events.length == 7, "BOM event plus six codepoints");
    const iutf8_event *bom = find_event(&events, IUTF8_EVENT_BOM, 0);
    CHECK(bom != NULL && bom->end == 3 && bom->codepoint == 0xFEFFU,
          "stripped BOM event");
    const iutf8_event *a = find_event(&events, IUTF8_EVENT_CODEPOINT, 3);
    CHECK(a != NULL && a->codepoint == 0x41U && a->end == 4, "ASCII A");
    const iutf8_event *euro = find_event(&events, IUTF8_EVENT_CODEPOINT, 4);
    CHECK(euro != NULL && euro->codepoint == 0x20ACU && euro->end == 7,
          "euro sign");
    const iutf8_event *acute = find_event(&events, IUTF8_EVENT_CODEPOINT, 8);
    CHECK(acute != NULL && acute->codepoint == 0x0065U, "NFD base e");
    const iutf8_event *combining = find_event(&events,
                                               IUTF8_EVENT_CODEPOINT, 9);
    CHECK(combining != NULL && combining->codepoint == 0x0301U,
          "combining acute");
    const iutf8_event *smile = find_event(&events,
                                           IUTF8_EVENT_CODEPOINT, 11);
    CHECK(smile != NULL && smile->codepoint == 0x1F600U && smile->end == 15,
          "emoji four-byte sequence");
    event_list_free(&events);

    event_list pass;
    event_list_init(&pass);
    rc = run_with_chunk(input, 3, IUTF8_BOM_PASS_FIRST, 1, 0, 1, &pass);
    CHECK(rc == 0, "pass BOM feed");
    CHECK(pass.length == 1, "pass BOM produces one codepoint");
    CHECK(pass.items[0].type == IUTF8_EVENT_CODEPOINT &&
          pass.items[0].codepoint == 0xFEFFU && pass.items[0].offset == 0 &&
          pass.items[0].end == 3, "BOM passed as U+FEFF");
    event_list_free(&pass);
}

static void test_error_contracts(void) {
    struct case_entry {
        const char *name;
        const uint8_t *bytes;
        size_t length;
        uint32_t code;
        uint64_t offset;
        uint64_t end;
        uint64_t detected;
        uint8_t raw_length;
    } cases[] = {
        {"continuation", (const uint8_t *)"\x80", 1,
         IUTF8_ERROR_UNEXPECTED_CONTINUATION, 0, 1, 0, 1},
        {"invalid ff", (const uint8_t *)"\xff", 1,
         IUTF8_ERROR_INVALID_LEAD, 0, 1, 0, 1},
        {"overlong c0", (const uint8_t *)"\xc0\x80", 2,
         IUTF8_ERROR_OVERLONG, 0, 2, 0, 2},
        {"overlong e0", (const uint8_t *)"\xe0\x80\x80", 3,
         IUTF8_ERROR_OVERLONG, 0, 3, 1, 3},
        {"surrogate", (const uint8_t *)"\xed\xa0\x80", 3,
         IUTF8_ERROR_SURROGATE, 0, 3, 1, 3},
        {"overlong f0", (const uint8_t *)"\xf0\x80\x80\x80", 4,
         IUTF8_ERROR_OVERLONG, 0, 4, 1, 4},
        {"range f4", (const uint8_t *)"\xf4\x90\x80\x80", 4,
         IUTF8_ERROR_OUT_OF_RANGE, 0, 4, 1, 4},
        {"truncated", (const uint8_t *)"\xe2\x82", 2,
         IUTF8_ERROR_TRUNCATED, 0, 2, 2, 2},
        {"bad continuation", (const uint8_t *)"\xe2\x41", 2,
         IUTF8_ERROR_BAD_CONTINUATION, 0, 1, 1, 1},
        {"surrogate interrupted", (const uint8_t *)"\xed\xa0\x41", 3,
         IUTF8_ERROR_SURROGATE, 0, 2, 1, 2}
    };

    for (size_t index = 0; index < sizeof(cases) / sizeof(cases[0]); ++index) {
        const struct case_entry *test = &cases[index];
        event_list events;
        event_list_init(&events);
        int rc = run_with_chunk(test->bytes, test->length,
                                IUTF8_BOM_STRIP_FIRST, 1, 0, 1, &events);
        CHECK(rc == 0, test->name);
        const iutf8_event *error = find_event(&events, IUTF8_EVENT_ERROR,
                                               test->offset);
        CHECK(error != NULL, test->name);
        if (error != NULL) {
            CHECK(error->error_code == test->code, test->name);
            CHECK(error->end == test->end, test->name);
            CHECK(error->detected_offset == test->detected, test->name);
            CHECK(error->byte_len == test->raw_length, test->name);
        }
        event_list_free(&events);
    }

    const uint8_t recovery[] =
        "\xff\x41\x80\x42\xed\xa0\x80\x43\xc0\x80\x44";
    event_list events;
    event_list_init(&events);
    int rc = run_with_chunk(recovery, sizeof(recovery) - 1,
                            IUTF8_BOM_STRIP_FIRST, 1, 0, 1, &events);
    CHECK(rc == 0, "recovery corpus");
    uint32_t expected_cps[] = {0x41U, 0x42U, 0x43U, 0x44U};
    size_t cp_index = 0;
    for (size_t index = 0; index < events.length; ++index) {
        if (events.items[index].type == IUTF8_EVENT_CODEPOINT) {
            CHECK(cp_index < 4, "recovery codepoint count");
            if (cp_index < 4) {
                CHECK(events.items[index].codepoint == expected_cps[cp_index],
                      "recovered legal character");
            }
            ++cp_index;
        }
    }
    CHECK(cp_index == 4, "all legal characters recovered");
    event_list_free(&events);
}

static void test_chunk_equivalence(void) {
    uint8_t corpus[512 * 1024];
    size_t length = 0;
    static const uint8_t edge[] = {
        0xEF, 0xBB, 0xBF, 0x41, 0x80, 0xBF, 0xC0, 0x80, 0xC1, 0xBF,
        0xE0, 0x80, 0x80, 0xE0, 0x9F, 0xBF, 0xE0, 0xA0, 0x80,
        0xED, 0xA0, 0x80, 0xED, 0xBF, 0xBF, 0xF0, 0x80, 0x80, 0x80,
        0xF0, 0x90, 0x80, 0x80, 0xF4, 0x8F, 0xBF, 0xBF,
        0xF4, 0x90, 0x80, 0x80, 0xF5, 0x80, 0x80, 0x80, 0xFF
    };
    for (int repeat = 0; repeat < 400; ++repeat) {
        memcpy(corpus + length, edge, sizeof(edge));
        length += sizeof(edge);
    }
    uint64_t state = 0xABCDEF1234567890ULL;
    while (length < sizeof(corpus) - 4096) {
        size_t block = (size_t)(test_xorshift(&state) % 37);
        for (size_t index = 0; index < block; ++index) {
            corpus[length++] = (uint8_t)(test_xorshift(&state) >> 11);
        }
    }
    static const char text[] =
        "A\u00e9 e\u0301 \u4e2d\u6587 \ud55c\uae00 \U0001f600 "
        "\u0939\u093f \u09ac\u09c7";
    size_t text_length = strlen(text);
    memcpy(corpus + length, text, text_length);
    length += text_length;

    event_list baseline;
    event_list_init(&baseline);
    int rc = run_with_chunk(corpus, length, IUTF8_BOM_STRIP_FIRST, 0, 0, 1,
                            &baseline);
    CHECK(rc == 0, "baseline corpus");

    size_t fixed_chunks[] = {1, 2, 3, 5, 7, 13, 64, 257, 4096};
    for (size_t index = 0; index < sizeof(fixed_chunks) / sizeof(fixed_chunks[0]);
         ++index) {
        event_list current;
        event_list_init(&current);
        rc = run_with_chunk(corpus, length, IUTF8_BOM_STRIP_FIRST,
                            fixed_chunks[index], 0, 1, &current);
        CHECK(rc == 0, "fixed chunk feed");
        CHECK(current.length == baseline.length, "event count invariant");
        if (current.length == baseline.length) {
            CHECK(memcmp(current.items, baseline.items,
                         baseline.length * sizeof(iutf8_event)) == 0,
                  "fixed chunk event bytes");
        }
        event_list_free(&current);
    }

    for (int seed = 1; seed <= 12; ++seed) {
        event_list current;
        event_list_init(&current);
        rc = run_with_chunk(corpus, length, IUTF8_BOM_STRIP_FIRST, 0, 1,
                            (uint64_t)seed * 2654435761ULL, &current);
        CHECK(rc == 0, "random chunk feed");
        CHECK(current.length == baseline.length, "random event count");
        if (current.length == baseline.length) {
            CHECK(memcmp(current.items, baseline.items,
                         baseline.length * sizeof(iutf8_event)) == 0,
                  "random chunk event bytes");
        }
        event_list_free(&current);
    }
    event_list_free(&baseline);
}

static int roundtrip_callback(void *user_data, const iutf8_event *event) {
    uint32_t *last_cp = user_data;
    if (event->type == IUTF8_EVENT_CODEPOINT) {
        *last_cp = event->codepoint;
    }
    return 0;
}

static void test_all_scalar_roundtrip(void) {
    uint8_t encoded[4];
    for (uint32_t codepoint = 0; codepoint <= 0x10FFFFU; ++codepoint) {
        if (codepoint >= 0xD800U && codepoint <= 0xDFFFU) {
            CHECK(iutf8_utf8_encode(codepoint, encoded) == 0,
                  "surrogate encoding rejected");
            continue;
        }
        size_t length = iutf8_utf8_encode(codepoint, encoded);
        CHECK(length >= 1 && length <= 4, "encode length");
        iutf8_decoder decoder;
        iutf8_decoder_init(&decoder, IUTF8_BOM_PASS_FIRST);
        uint32_t decoded = 0;
        int rc = iutf8_decoder_feed(&decoder, encoded, length,
                                    roundtrip_callback, &decoded);
        CHECK(rc == 0, "roundtrip feed");
        rc = iutf8_decoder_finish(&decoder, roundtrip_callback, &decoded);
        CHECK(rc == 0 && decoded == codepoint, "scalar roundtrip");
    }
    CHECK(sizeof(iutf8_decoder) <= 32768U, "decoder resident state budget");
}

static int abort_callback(void *user_data, const iutf8_event *event) {
    (void)user_data;
    (void)event;
    return 42;
}

static void test_callback_propagation(void) {
    const uint8_t input[] = "abc";
    iutf8_decoder decoder;
    iutf8_decoder_init(&decoder, IUTF8_BOM_STRIP_FIRST);
    int rc = iutf8_decoder_feed(&decoder, input, sizeof(input) - 1,
                                abort_callback, NULL);
    CHECK(rc == 42, "callback error propagates");
}

int main(void) {
    test_known_vectors();
    test_error_contracts();
    test_chunk_equivalence();
    test_all_scalar_roundtrip();
    test_callback_propagation();
    printf("IUTF8_UNIT checks=%d failures=%d decoder_size=%zu\n", checks,
           failures, sizeof(iutf8_decoder));
    return failures == 0 ? 0 : 1;
}
